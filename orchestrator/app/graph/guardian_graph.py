from langgraph.graph import END, StateGraph
from langgraph.checkpoint.memory import MemorySaver

from app.graph.state import GuardianState


def passthrough_node(state: GuardianState) -> dict:
    """
    Session 3 stub. Proves graph runs and state flows.
    Returns partial update: only sets final_response and triage_result.
    Reducer-backed list fields are unchanged (carry over from initial_state).
    """
    return {
        "final_response": f"[STUB] Processed task: {state['task_description']}",
        "triage_result": {"status": "stub", "risk_level": "LOW"},
    }


def build_graph():
    graph = StateGraph(GuardianState)

    graph.add_node("passthrough", passthrough_node)
    graph.set_entry_point("passthrough")
    graph.add_edge("passthrough", END)

    checkpointer = MemorySaver()
    return graph.compile(checkpointer=checkpointer)


# Module-level compiled graph (singleton, loaded once at import)
guardian_graph = build_graph()
