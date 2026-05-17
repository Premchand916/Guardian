"""
Hybrid retriever: BM25 (keyword) + dense (semantic) -> RRF fusion -> FlashRank rerank.

Design decisions:
- BM25 corpus loaded from Qdrant via scroll, cached per collection in memory.
  Cache invalidated on ingest. KNOWN LIMITATION: not suitable for >50K docs per
  tenant without moving to Elasticsearch or pre-computed BM25 index.
- Dense search via Qdrant native vector search.
- RRF ignores raw scores, uses only rank positions. Stable across score-scale mismatches.
- FlashRank cross-encoder rerank is final quality gate (runs locally, no API cost).
"""
import asyncio
import logging
from dataclasses import dataclass, field

import numpy as np
from flashrank import Ranker, RerankRequest
from qdrant_client import AsyncQdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "all-MiniLM-L6-v2"
VECTOR_DIM = 384  # all-MiniLM-L6-v2 output dimension
FLASHRANK_MODEL = "ms-marco-MiniLM-L-12-v2"
RRF_K = 60  # empirically tuned constant; dampens top-rank dominance


@dataclass
class RetrievedDoc:
    id: str
    content: str
    metadata: dict = field(default_factory=dict)
    score: float = 0.0
    sanitized: bool = False


class HybridRetriever:
    def __init__(self, qdrant_url: str) -> None:
        self.qdrant = AsyncQdrantClient(url=qdrant_url)
        self.encoder = SentenceTransformer(EMBEDDING_MODEL)
        self.reranker = Ranker(model_name=FLASHRANK_MODEL, cache_dir="/tmp/flashrank")
        # collection_name -> (contents: list[str], payloads: list[dict])
        # Invalidated on ingest. Not thread-safe across processes (acceptable: single-process FastAPI).
        self._corpus_cache: dict[str, tuple[list[str], list[dict]]] = {}

    # ------------------------------------------------------------------
    # Collection lifecycle
    # ------------------------------------------------------------------

    async def ensure_collection(self, collection_name: str) -> None:
        """Create collection if it does not exist."""
        collections = await self.qdrant.get_collections()
        existing = {c.name for c in collections.collections}
        if collection_name not in existing:
            await self.qdrant.create_collection(
                collection_name=collection_name,
                vectors_config=VectorParams(size=VECTOR_DIM, distance=Distance.COSINE),
            )
            logger.info("Created collection: %s", collection_name)

    async def ingest(self, collection_name: str, docs: list[dict]) -> None:
        """
        Ingest documents into collection.
        Each doc: {"id": str, "content": str, "metadata": dict}
        """
        await self.ensure_collection(collection_name)

        contents = [d["content"] for d in docs]
        embeddings = self.encoder.encode(contents, show_progress_bar=False, batch_size=32)

        points = [
            PointStruct(
                id=idx,
                vector=embedding.tolist(),
                payload={
                    "doc_id": doc.get("id", str(idx)),
                    "content": doc["content"],
                    "metadata": doc.get("metadata", {}),
                },
            )
            for idx, (doc, embedding) in enumerate(zip(docs, embeddings))
        ]

        await self.qdrant.upsert(collection_name=collection_name, points=points)

        # Invalidate BM25 corpus cache for this collection
        self._corpus_cache.pop(collection_name, None)
        logger.info("Ingested %d docs into %s", len(docs), collection_name)

    # ------------------------------------------------------------------
    # BM25 retrieval (in-memory, corpus loaded from Qdrant)
    # ------------------------------------------------------------------

    async def _load_corpus(self, collection_name: str) -> tuple[list[str], list[dict]]:
        """
        Load all documents from collection for BM25 index.
        Cached per collection. Invalidated on ingest.
        """
        if collection_name in self._corpus_cache:
            return self._corpus_cache[collection_name]

        all_points = []
        offset = None
        while True:
            results, offset = await self.qdrant.scroll(
                collection_name=collection_name,
                limit=200,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            all_points.extend(results)
            if offset is None:
                break

        contents = [p.payload["content"] for p in all_points]
        payloads = [
            {
                "id": p.payload.get("doc_id", str(p.id)),
                "content": p.payload["content"],
                "metadata": p.payload.get("metadata", {}),
            }
            for p in all_points
        ]

        self._corpus_cache[collection_name] = (contents, payloads)
        return contents, payloads

    def _bm25_search(
        self,
        query: str,
        contents: list[str],
        payloads: list[dict],
        top_k: int,
    ) -> list[tuple[dict, int]]:
        """
        BM25Okapi search. Returns list of (payload, 1-based rank) sorted by rank.
        Only returns docs with score > 0 (i.e., at least one query term matched).
        """
        if not contents:
            return []

        tokenized_corpus = [c.lower().split() for c in contents]
        bm25 = BM25Okapi(tokenized_corpus)
        scores = bm25.get_scores(query.lower().split())

        top_indices = np.argsort(scores)[::-1][:top_k]
        results = []
        for rank, idx in enumerate(top_indices):
            if scores[idx] > 0:
                results.append((payloads[idx], rank + 1))

        return results

    # ------------------------------------------------------------------
    # Dense retrieval
    # ------------------------------------------------------------------

    async def _dense_search(
        self,
        query: str,
        collection_name: str,
        top_k: int,
    ) -> list[tuple[dict, int]]:
        """
        Qdrant vector search. Returns list of (payload, 1-based rank).
        """
        query_embedding = self.encoder.encode([query])[0]

        results = await self.qdrant.search(
            collection_name=collection_name,
            query_vector=query_embedding.tolist(),
            limit=top_k,
            with_payload=True,
        )

        return [
            (
                {
                    "id": r.payload.get("doc_id", str(r.id)),
                    "content": r.payload["content"],
                    "metadata": r.payload.get("metadata", {}),
                },
                rank + 1,
            )
            for rank, r in enumerate(results)
        ]

    # ------------------------------------------------------------------
    # RRF fusion
    # ------------------------------------------------------------------

    def _rrf_fusion(
        self,
        bm25_results: list[tuple[dict, int]],
        dense_results: list[tuple[dict, int]],
        k: int = RRF_K,
    ) -> list[dict]:
        """
        Reciprocal Rank Fusion: score(doc) = Σ 1/(k + rank_i)
        k=60 dampens advantage of top ranks. Docs appearing in both lists
        accumulate scores from both — effectively: fusion agreement = boost.
        """
        scores: dict[str, float] = {}
        doc_map: dict[str, dict] = {}

        for payload, rank in bm25_results:
            doc_id = payload["id"]
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
            doc_map[doc_id] = payload

        for payload, rank in dense_results:
            doc_id = payload["id"]
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
            doc_map[doc_id] = payload

        sorted_ids = sorted(scores, key=lambda x: scores[x], reverse=True)
        return [{"score": scores[did], **doc_map[did]} for did in sorted_ids]

    # ------------------------------------------------------------------
    # FlashRank rerank
    # ------------------------------------------------------------------

    def _flashrank_rerank(self, query: str, docs: list[dict], top_n: int) -> list[dict]:
        """
        Cross-encoder reranking. Runs locally — no API call, no cost.
        FlashRank MiniLM model: ~2ms per passage on CPU.
        """
        if not docs:
            return []

        passages = [
            {"id": i, "text": d["content"], "meta": d.get("metadata", {})}
            for i, d in enumerate(docs)
        ]
        request = RerankRequest(query=query, passages=passages)
        reranked = self.reranker.rerank(request)

        results = []
        for r in reranked[:top_n]:
            original = docs[r.id]
            results.append({**original, "rerank_score": r.score})

        return results

    # ------------------------------------------------------------------
    # Public: full hybrid retrieve pipeline
    # ------------------------------------------------------------------

    async def retrieve(
        self,
        query: str,
        collection_name: str,
        top_k: int = 10,
        rerank_top_n: int = 5,
    ) -> list[RetrievedDoc]:
        """
        Full pipeline: BM25 + dense (parallel) -> RRF -> FlashRank.
        Returns top_n docs sorted by rerank score.
        """
        contents, payloads = await self._load_corpus(collection_name)

        if not contents:
            logger.warning("Empty collection: %s", collection_name)
            return []

        loop = asyncio.get_event_loop()

        # BM25 is sync (CPU-bound). Run in thread pool to not block event loop.
        bm25_task = loop.run_in_executor(
            None, self._bm25_search, query, contents, payloads, top_k
        )
        dense_task = self._dense_search(query, collection_name, top_k)

        bm25_results, dense_results = await asyncio.gather(bm25_task, dense_task)

        fused = self._rrf_fusion(bm25_results, dense_results)

        # FlashRank is sync (CPU-bound). Run in thread pool.
        reranked = await loop.run_in_executor(
            None, self._flashrank_rerank, query, fused, rerank_top_n
        )

        return [
            RetrievedDoc(
                id=doc["id"],
                content=doc["content"],
                metadata=doc.get("metadata", {}),
                score=doc.get("rerank_score", doc.get("score", 0.0)),
            )
            for doc in reranked
        ]