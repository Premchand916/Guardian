import logging

from app.graph.state import GuardianState
from app.tools.base_tools import TOOL_REGISTRY

logger = logging.getLogger(__name__)


async def action_agent(state: GuardianState) -> dict:
    if not state["planned_actions"]:
        logger.warning(f"[execute] No planned actions for task={state['task_id']}")
        return {"action_results": ["No action planned"], "final_response": "No action was required."}

    last_action = state["planned_actions"][-1]
    tool_name = last_action["tool_name"]
    kwargs = last_action.get("kwargs", {})

    tool_fn = TOOL_REGISTRY.get(tool_name)
    if tool_fn is None:
        logger.error(f"[execute] Unknown tool: {tool_name}")
        return {"action_results": [f"ERROR: unknown tool {tool_name}"], "error": f"Unknown tool: {tool_name}"}

    try:
        result = await tool_fn(**kwargs)
        logger.info(f"[execute] task={state['task_id']} tool={tool_name} success")
        return {"action_results": [result]}
    except Exception as e:
        logger.error(f"[execute] task={state['task_id']} tool={tool_name} failed: {e}")
        return {"action_results": [f"ERROR: {str(e)}"], "error": str(e)}