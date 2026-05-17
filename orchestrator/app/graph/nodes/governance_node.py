"""
governance_node — Session 7.
Key change: interrupt() replaces the Session 6 stub for NEEDS_HUMAN.

interrupt() mechanics (LangGraph 0.2.x):
  - First invocation:  interrupt(value) stores value in checkpoint, pauses graph.
  - Resume invocation: interrupt(value) finds pending Command(resume=x), returns x immediately.
    The node re-runs from the TOP, so ALL code before interrupt() executes again.

Consequence: request_approval() fires twice (once per invocation).
Fix: HITLManager.request_approval() is idempotent — noop if PENDING record exists.

Data during pause:
  - Graph state              → PostgreSQL (PostgresSaver checkpoint table)
  - hitl_approvals record    → PostgreSQL (hitl_approvals table)
  - Task status              → PostgreSQL (tasks.status = AWAITING_HUMAN)
  - Nothing                  → Redis / process memory
"""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from langgraph.types import interrupt

from app.governance.engine import GovernanceEngine
from app.governance.policy_store import PolicyResult
from app.graph.state import GuardianState
from app.hitl.manager import HITLManager
from app.models.action import ActionDescriptor

def make_governance_node(engine: GovernanceEngine, hitl_manager: HITLManager | None = None):
    """
    Factory: returns governance_node coroutine bound to engine + hitl_manager.

    hitl_manager=None → HITL requests logged to stdout only (safe for tests).
    hitl_manager=<real> → DB record + Slack notification (production).

    Usage in build_guardian_graph():
        graph.add_node("govern", make_governance_node(engine, hitl_manager))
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
        action = ActionDescriptor(
            tool_name=raw_action.get("tool_name", "unknown"),
            kwargs=raw_action.get("kwargs", {}),
            args=raw_action.get("args", []),
            timestamp=datetime.utcnow(),
        )

        decision = await engine.evaluate_planned(raw_action, state)

        # ── APPROVED ──────────────────────────────────────────────────────────
        if decision.result == PolicyResult.APPROVED:
            return {
                "policy_decisions": [{
                    "action": raw_action,
                    "decision": "APPROVED",
                    "rule_name": decision.rule_name,
                    "reason": decision.reason,
                }],
                "action_history": [{
                    "tool_name": raw_action["tool_name"],
                    "resource_path": raw_action.get("kwargs", {}).get(
                        "path", raw_action.get("kwargs", {}).get("file", "unknown")
                    ),
                }],
            }

        # ── BLOCKED ───────────────────────────────────────────────────────────
        if decision.result == PolicyResult.BLOCKED:
            return {
                "policy_decisions": [{
                    "action": raw_action,
                    "decision": "BLOCKED",
                    "rule_name": decision.rule_name,
                    "reason": decision.reason,
                }],
                "blocked_actions": [raw_action],
                "error": f"Policy blocked: {decision.reason}",
                "action_history": [{
                    "tool_name": raw_action["tool_name"],
                    "resource_path": raw_action.get("kwargs", {}).get(
                        "path", raw_action.get("kwargs", {}).get("file", "unknown")
                    ),
                }],
            }

        # ── NEEDS_HUMAN ───────────────────────────────────────────────────────
        # Phase 1 (both invocations): notify human and request approval.
        # HITLManager.request_approval() is IDEMPOTENT: noop if PENDING already exists.
        # This safety guard matters because this block runs on BOTH:
        #   - First invocation  (graph pauses here after request_approval)
        #   - Resume invocation (interrupt() returns immediately with human_response)
        token = decision.approval_token or ""

        if hitl_manager is not None:
            token = await hitl_manager.request_approval(
                task_id=state.get("task_id", "unknown"),
                action_dict=raw_action,
                reason=decision.reason,
                approval_token=token,
            )
        else:
            # No HITLManager (tests) — log to stdout
            print(
                f"[HITL-STUB] task={state.get('task_id')} "
                f"action={raw_action.get('tool_name')} "
                f"reason={decision.reason} token={token}"
            )

        # Phase 2: pause and wait for human.
        # interrupt() on first call → raises GraphInterrupt → state checkpointed.
        # interrupt() on resume call → returns Command(resume=...).value immediately.
        human_response = interrupt({
            "action": raw_action,
            "reason": decision.reason,
            "approval_token": token,
        })

        # Phase 3: resume — human has responded.
        human_decision = human_response.get("decision", "rejected").upper()
        # Normalize: accept "approved"/"rejected" or "APPROVED"/"REJECTED"

        base = {
            "policy_decisions": [{
                "action": raw_action,
                "decision": human_decision,
                "rule_name": decision.rule_name,
                "reason": f"Human {human_decision.lower()}",
            }],
            "human_decision": human_decision,
            "awaiting_human": False,
            "action_history": [{
                "tool_name": raw_action["tool_name"],
                "resource_path": raw_action.get("kwargs", {}).get(
                    "path", raw_action.get("kwargs", {}).get("file", "unknown")
                ),
            }],
        }

        if human_decision == "REJECTED":
            base["blocked_actions"] = [raw_action]
            base["error"] = "Action rejected by human reviewer"

        return base

    return governance_node


def route_by_policy(state: GuardianState) -> str:
    """
    Conditional edge after governance_node.

    Session 7 routing table:
      APPROVED        → "execute"
      BLOCKED         → "blocked"  (END)
      REJECTED        → "blocked"  (END)  ← new in S7 (post-HITL reject)
      NEEDS_HUMAN     → "await_human"     ← safety fallback; interrupt() means
                                            this path is normally unreachable
    """
    decisions = state.get("policy_decisions", [])
    if not decisions:
        return "execute"

    last = decisions[-1].get("decision", "APPROVED").upper()

    if last in ("BLOCKED", "REJECTED"):
        return "blocked"
    if last == "NEEDS_HUMAN":
        # Fallback for when interrupt() is not configured (no checkpointer)
        return "await_human"
    return "execute"
