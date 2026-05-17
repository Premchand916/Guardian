"""
Multi-tenant RAG wrapper.

Isolation strategy: one Qdrant collection per tenant.
Collection name: guardian_tenant_{safe_tenant_id}

WHY collection-per-tenant (not filter-per-tenant):
- Filter approach: single collection + tenant_id filter on every query.
  One missing filter parameter → cross-tenant data leak. Logic bug in one place
  leaks everything. Hard to prove filter applied on every query in audit.
- Collection approach: physically separate. Wrong collection returns zero results.
  Cannot accidentally cross collections without using wrong collection name string.
  Isolation holds even if Qdrant has a filter evaluation bug.
  Tradeoff: more collections overhead at 1000+ tenants — irrelevant for enterprise agent governance.
"""
import logging
import re

from app.governance.sanitizer import ContentSanitizer
from app.rag.hybrid_retriever import HybridRetriever, RetrievedDoc

logger = logging.getLogger(__name__)

COLLECTION_PREFIX = "guardian_tenant_"


class TenantRAG:
    def __init__(self, retriever: HybridRetriever, sanitizer: ContentSanitizer) -> None:
        self.retriever = retriever
        self.sanitizer = sanitizer

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _collection_name(self, tenant_id: str) -> str:
        """
        Convert tenant_id to safe Qdrant collection name.
        Replaces non-alphanumeric chars with underscore.
        Deterministic: same tenant_id always maps to same collection.
        """
        safe_id = re.sub(r"[^a-zA-Z0-9]", "_", tenant_id).lower()
        return f"{COLLECTION_PREFIX}{safe_id}"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def ingest(self, tenant_id: str, docs: list[dict]) -> int:
        """
        Ingest documents into tenant-specific collection.
        Returns count of documents ingested.
        doc format: {"id": str, "content": str, "metadata": dict}
        """
        collection = self._collection_name(tenant_id)
        await self.retriever.ingest(collection, docs)
        logger.info("Tenant %s: ingested %d docs into %s", tenant_id, len(docs), collection)
        return len(docs)

    async def retrieve(
        self,
        query: str,
        tenant_id: str,
        top_k: int = 5,
    ) -> list[RetrievedDoc]:
        """
        Retrieve from tenant-specific collection only.
        Applies content sanitization (bypass defense 2) on every retrieved doc.
        Docs with injection patterns are sanitized and flagged in metadata.
        """
        collection = self._collection_name(tenant_id)
        docs = await self.retriever.retrieve(
            query=query,
            collection_name=collection,
            top_k=top_k * 2,      # retrieve extra before rerank
            rerank_top_n=top_k,
        )

        sanitized_docs: list[RetrievedDoc] = []
        for doc in docs:
            result = self.sanitizer.sanitize(doc.content)

            if result.was_modified:
                logger.warning(
                    "Injection pattern detected in doc %s (tenant=%s): patterns=%s",
                    doc.id, tenant_id, result.matched_patterns,
                )

            sanitized_docs.append(
                RetrievedDoc(
                    id=doc.id,
                    content=result.content,
                    metadata={
                        **doc.metadata,
                        "sanitized": result.was_modified,
                        "matched_injection_patterns": result.matched_patterns,
                    },
                    score=doc.score,
                    sanitized=result.was_modified,
                )
            )

        return sanitized_docs

    async def ensure_tenant_collection(self, tenant_id: str) -> str:
        """
        Pre-create tenant collection. Returns collection name.
        Call during tenant onboarding — not required before ingest (ingest auto-creates).
        """
        collection = self._collection_name(tenant_id)
        await self.retriever.ensure_collection(collection)
        return collection

    def get_collection_name(self, tenant_id: str) -> str:
        """Return collection name without creating it. Useful for tests."""
        return self._collection_name(tenant_id)