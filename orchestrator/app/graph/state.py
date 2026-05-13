from typing import Annotated, TypedDict, cast

import operator


class GuardianState(TypedDict):
    # --- Input ---
    task_id: str
    task_description: str
    tenant_id: str
    risk_level: str  # LOW | MED | HIGH | CRITICAL

    # --- Agent outputs ---
    triage_result: dict
    research_context: list[str]
    planned_actions: list[dict]
    action_results: Annotated[list, operator.add]  # reducer: appends across nodes

    # --- Governance (full history for stateful policy evaluation) ---
    policy_decisions: Annotated[list, operator.add]  # reducer: appends
    blocked_actions: list[dict]
    pending_approvals: list[str]
    action_history: Annotated[list, operator.add]  # sequential pattern tracking

    # --- HITL state ---
    awaiting_human: bool
    human_decision: str | None  # "approved" | "rejected" | None
    approval_token: str | None

    # --- Output ---
    final_response: str
    error: str | None


def initial_state(task_id: str, description: str, tenant_id: str) -> GuardianState:
    """Factory: returns zeroed state. Reducer list fields must be [], never None."""
    return cast(
        GuardianState,
        {
            "task_id": task_id,
            "task_description": description,
            "tenant_id": tenant_id,
            "risk_level": "LOW",
            "triage_result": {},
            "research_context": [],
            "planned_actions": [],
            "action_results": [],
            "policy_decisions": [],
            "blocked_actions": [],
            "pending_approvals": [],
            "action_history": [],
            "awaiting_human": False,
            "human_decision": None,
            "approval_token": None,
            "final_response": "",
            "error": None,
        },
    )


def ensure_reducer_lists(state: dict) -> dict:
    """API safety net: reducer-backed fields must serialize as [], not null."""
    out = dict(state)
    for key in ("action_results", "policy_decisions", "action_history"):
        if out.get(key) is None:
            out[key] = []
    return out