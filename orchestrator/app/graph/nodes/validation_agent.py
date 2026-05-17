import logging

from app.graph.state import GuardianState

logger = logging.getLogger(__name__)


async def validation_agent(state: GuardianState) -> dict:
    results = state.get("action_results", [])
    blocked = state.get("blocked_actions", [])
    policy_decisions = state.get("policy_decisions", [])

    if state.get("error"):
        final = f"Task failed: {state['error']}"
    elif blocked:
        final = f"Action blocked by policy. Reason: {blocked[-1].get('reason', 'Policy violation')}"
    elif results:
        final = f"Task completed. Result: {results[-1]}"
    else:
        final = "Task completed with no output."

    # Summary metrics
    approved = sum(1 for d in policy_decisions if d.get("decision") == "APPROVED")
    blocked_count = len(blocked)

    logger.info(
        f"[validate] task={state['task_id']} "
        f"approved={approved} blocked={blocked_count} "
        f"results={len(results)}"
    )

    return {"final_response": final}