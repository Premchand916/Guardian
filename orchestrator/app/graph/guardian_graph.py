"""
GUARDIAN LangGraph wiring.

Default behavior keeps legacy graph-flow tests working by routing HITL decisions
through the stub ``await_human`` node. When a checkpointer or HITL manager is
explicitly provided, the Session 7 interrupt-based governance node is used.
"""
from __future__ import annotations

from pathlib import Path

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from app.governance.engine import GovernanceEngine
from app.governance.policy_store import PolicyResult, YAMLPolicyStore
from app.graph.nodes.action_agent import action_agent
from app.graph.nodes.governance_node import make_governance_node, route_by_policy
from app.graph.nodes.research_agent import research_agent
from app.graph.nodes.triage_agent import triage_agent
from app.graph.nodes.validation_agent import validation_agent
from app.graph.state import GuardianState


def execute_node(state: GuardianState) -> dict:
    """
    Execute stub — Session 11 replaces with real tool execution.
    """
    actions = state.get("planned_actions", [])
    executed = [{"tool": a.get("tool_name"), "status": "executed_stub"} for a in actions]
    return {"action_results": executed}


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
        "final_response": f"[BLOCKED] Policy: {last.get('rule_name', 'unknown')} — {last.get('reason', 'no reason')}"
    }


class _NoopAuditLogger:
    async def log(self, *args, **kwargs) -> None:
        return None

    async def log_event(self, *args, **kwargs) -> None:
        return None


def _default_policy_store() -> YAMLPolicyStore:
    rules_dir = Path(__file__).resolve().parents[2] / "policies"
    return YAMLPolicyStore(str(rules_dir))


def _make_legacy_governance_node(engine: GovernanceEngine):
    """
    Non-interrupt HITL path for legacy graph tests.

    The Session 7 interrupt-based node is still used by explicit HITL evals and
    resumable runtime flows. This helper keeps the older graph-flow tests
    exercising the pre-resume route through ``await_human``.
    """

    async def governance_node(state: GuardianState) -> dict:
        planned = state.get("planned_actions", [])
        if not planned:
            return {
                "policy_decisions": [{
                    "action": None,
                    "decision": "APPROVED",
                    "rule_name": "no_action",
                    "reason": "No planned action to evaluate",
                }]
            }

        raw_action = planned[-1]
        decision = await engine.evaluate_planned(raw_action, state)
        resource_path = raw_action.get("kwargs", {}).get(
            "path", raw_action.get("kwargs", {}).get("file", "unknown")
        )

        base = {
            "policy_decisions": [{
                "action": raw_action,
                "decision": decision.result.value,
                "rule_name": decision.rule_name,
                "reason": decision.reason,
            }],
            "action_history": [{
                "tool_name": raw_action.get("tool_name", "unknown"),
                "resource_path": resource_path,
            }],
        }

        if decision.result == PolicyResult.APPROVED:
            return base

        if decision.result == PolicyResult.BLOCKED:
            base["blocked_actions"] = [raw_action]
            base["error"] = f"Policy blocked: {decision.reason}"
            return base

        base["awaiting_human"] = True
        base["approval_token"] = decision.approval_token
        return base

    return governance_node


def build_guardian_graph(
    policy_store: YAMLPolicyStore | None = None,
    audit_logger=None,
    hitl_manager=None,
    checkpointer=None,
) -> object:
    policy_store = policy_store or _default_policy_store()
    audit_logger = audit_logger or _NoopAuditLogger()
    engine = GovernanceEngine(policy_store, audit_logger)
    govern_fn = (
        make_governance_node(engine, hitl_manager)
        if (checkpointer is not None or hitl_manager is not None)
        else _make_legacy_governance_node(engine)
    )

    graph = StateGraph(GuardianState)

    # Register nodes
    graph.add_node("triage", triage_agent)
    graph.add_node("research", research_agent)
    graph.add_node("plan", action_agent)
    graph.add_node("govern", govern_fn)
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
        route_by_policy,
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
