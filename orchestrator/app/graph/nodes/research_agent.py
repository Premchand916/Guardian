"""
Research Agent stub — returns empty context. Session 10 replaces with real RAG.
Reads: task_description, tenant_id
Writes: research_context
"""
from app.graph.state import GuardianState


async def research_agent(state: GuardianState) -> dict:
    from app.main import app
    rag = app.state.tenant_rag
    results = await rag.retrieve(
        query=state["task_description"],
        tenant_id=state["tenant_id"],
        top_k=5,
    )
    context = [
        {"content": r.content, "metadata": r.metadata, "score": r.score}
        for r in results
    ]
    return {"research_context": context}