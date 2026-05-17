import logging

from app.graph.state import GuardianState
from app.dependencies import get_tenant_rag

logger = logging.getLogger(__name__)


async def research_agent(state: GuardianState) -> dict:
    tenant_rag = get_tenant_rag()

    try:
        context_docs = await tenant_rag.retrieve(
            query=state["task_description"],
            tenant_id=state["tenant_id"],
            top_k=5
        )
        # Extract content strings from doc dicts
        context = [doc["content"] for doc in context_docs]
    except Exception as e:
        logger.warning(f"[research] RAG failed for task={state['task_id']}: {e}")
        context = []  # empty context, not a fatal error — agent proceeds without it

    logger.info(f"[research] task={state['task_id']} retrieved={len(context)} docs")

    return {"research_context": context}