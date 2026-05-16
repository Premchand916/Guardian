"""
GUARDIAN LangGraph — Session 4.
Nodes: triage → research → plan → govern → [execute|blocked|await_human]
govern routes conditionally based on policy_decisions[-1].result
"""
from typing import Literal
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from app.graph.state import GuardianState
from app.graph.nodes.triage_agent import triage_agent
from app.graph.nodes.research_agent import research_agent
from app.graph.nodes.action_agent import action_agent
from app.graph.nodes.validation_agent import validation_agent
from app.graph.nodes.governance_stub import governance_node


def execute_node(state: GuardianState) -> dict:
    """
    Execute stub — Session 11 replaces with real tool execution.
    """
    actions = state.get("planned_actions", [])
    executed = [{"tool": a.get("tool_name"), "status": "executed_stub"} for a in actions]
    return {"action_results": executed}


def route_from_govern(state: GuardianState) -> Literal["execute", "blocked", "await_human"]:
    """
    Conditional edge function. Reads last policy decision.
    """
    decisions = state.get("policy_decisions", [])
    if not decisions:
        return "blocked"  # default deny if no decision recorded

    last = decisions[-1]
    result = last.get("result", "BLOCKED")

    if result == "APPROVED":
        return "execute"
    elif result == "NEEDS_HUMAN":
        return "await_human"
    else:
        return "blocked"


def await_human_node(state: GuardianState) -> dict:
    """
    HITL placeholder — Session 7 replaces with interrupt() + PostgresSaver.
    For now: logs that human approval is needed, returns stub decision.
    """
    action = state.get("planned_actions", [{}])[-1]
    print(f"[STUB HITL] Approval needed for: {action.get('tool_name')}")
    return {
        "awaiting_human": False,
        "human_decision": "approved",  # stub always approves for flow testing
        "final_response": f"[STUB HITL] Approval requested for {action.get('tool_name')}. Auto-approved (stub)."
    }


def blocked_node(state: GuardianState) -> dict:
    """
    Blocked terminal node — logs violation, sets final_response.
    """
    decisions = state.get("policy_decisions", [])
    last = decisions[-1] if decisions else {}
    return {
        "final_response": f"[BLOCKED] Policy: {last.get('rule', 'unknown')} — {last.get('reason', 'no reason')}"
    }


def build_guardian_graph(checkpointer=None) -> object:
    graph = StateGraph(GuardianState)

    # Register nodes
    graph.add_node("triage", triage_agent)
    graph.add_node("research", research_agent)
    graph.add_node("plan", action_agent)
    graph.add_node("govern", governance_node)
    graph.add_node("execute", execute_node)
    graph.add_node("validate", validation_agent)
    graph.add_node("blocked", blocked_node)
    graph.add_node("await_human", await_human_node)

    # Linear edges up to govern
    graph.set_entry_point("triage")
    graph.add_edge("triage", "research")
    graph.add_edge("research", "plan")
    graph.add_edge("plan", "govern")

    # Conditional routing from govern
    graph.add_conditional_edges(
        "govern",
        route_from_govern,
        {
            "execute": "execute",
            "blocked": "blocked",
            "await_human": "await_human",
        }
    )

    # Downstream edges
    graph.add_edge("execute", "validate")
    graph.add_edge("validate", END)
    graph.add_edge("blocked", END)
    graph.add_edge("await_human", END)

    cp = checkpointer or MemorySaver()
    return graph.compile(checkpointer=cp)


guardian_graph = build_guardian_graph()
