"""
Research Agent stub — returns empty context. Session 10 replaces with real RAG.
Reads: task_description, tenant_id
Writes: research_context
"""
from app.graph.state import GuardianState


def research_agent(state: GuardianState) -> dict:
    # Stub: no retrieval yet. Session 10 wires in hybrid RAG.
    return {
        "research_context": [
            f"[STUB] No documents retrieved for tenant={state['tenant_id']}"
        ]
    }