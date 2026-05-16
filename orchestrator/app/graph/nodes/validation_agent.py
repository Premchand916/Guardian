"""
Validation Agent stub — passthrough. Session 11 adds output quality checks.
Reads: action_results
Writes: final_response
"""
from app.graph.state import GuardianState


def validation_agent(state: GuardianState) -> dict:
    results = state.get("action_results", [])
    blocked = state.get("blocked_actions", [])
    decisions = state.get("policy_decisions", [])

    summary_parts = []
    if results:
        summary_parts.append(f"Executed {len(results)} action(s).")
    if blocked:
        summary_parts.append(f"Blocked {len(blocked)} action(s) by policy.")
    if decisions:
        summary_parts.append(f"Policy decisions recorded: {len(decisions)}.")

    return {
        "final_response": " ".join(summary_parts) or "[STUB] No actions taken."
    }