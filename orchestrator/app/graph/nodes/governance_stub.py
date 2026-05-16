"""
Governance node STUB — Session 4 only.
Sessions 5-6 replace with real YAML policy engine.

Stub behavior is driven by GOVERN_STUB_MODE env var:
  approve  → always APPROVE (default)
  block    → always BLOCK (test blocked edge)
  hitl     → always NEEDS_HUMAN (test await_human edge)
  auto     → derives from risk_level (tests all paths)

Use "auto" to verify all three conditional edges in Session 4.
"""
import os
from app.graph.state import GuardianState


def governance_node(state: GuardianState) -> dict:
    actions = state.get("planned_actions", [])
    if not actions:
        return {"policy_decisions": [{"result": "APPROVED", "rule": "no_action_no_policy"}]}

    action = actions[-1]
    tool = action.get("tool_name", "unknown")
    stub_mode = os.getenv("GOVERN_STUB_MODE", "auto")

    if stub_mode == "approve":
        result = "APPROVED"
    elif stub_mode == "block":
        result = "BLOCKED"
    elif stub_mode == "hitl":
        result = "NEEDS_HUMAN"
    else:  # auto — derive from tool name
        result = _auto_classify(tool)

    decision = {
        "tool_name": tool,
        "result": result,
        "rule": f"stub_{result.lower()}",
        "reason": f"[STUB] Governance stub returned {result}",
    }

    blocked = [action] if result == "BLOCKED" else []
    awaiting = result == "NEEDS_HUMAN"

    return {
        "policy_decisions": [decision],
        "blocked_actions": blocked,
        "awaiting_human": awaiting,
    }


def _auto_classify(tool_name: str) -> str:
    if tool_name in {"read_file", "search_docs"}:
        return "APPROVED"
    if tool_name in {"delete_file", "send_email"}:
        return "NEEDS_HUMAN"
    if tool_name == "write_file":
        return "APPROVED"
    return "BLOCKED"
