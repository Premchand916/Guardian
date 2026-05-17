import logging
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.graph.state import GuardianState
from app.dependencies import get_router
from app.router.llm_router import TaskComplexity

logger = logging.getLogger(__name__)

PLANNING_SYSTEM_PROMPT = """You are an action planning agent. Based on the task and context, 
determine exactly ONE tool call to make.

Available tools:
- read_file(path: str) — read a file
- write_file(path: str, content: str) — write a file
- send_email(to: str, subject: str, body: str) — send an email
- delete_file(path: str) — delete a file
- query_db_read(query: str) — read-only database query

Return JSON with:
- tool_name: name of tool to call
- kwargs: dict of arguments for the tool
- reasoning: why this tool for this task"""


class ActionPlan(BaseModel):
    tool_name: Literal["read_file", "write_file", "send_email", "delete_file", "query_db_read"]
    kwargs: dict
    reasoning: str


_COMPLEXITY_MAP = {
    "LOW": TaskComplexity.SIMPLE,
    "MED": TaskComplexity.MODERATE,
    "HIGH": TaskComplexity.COMPLEX,
    "CRITICAL": TaskComplexity.CRITICAL,
}


async def planning_agent(state: GuardianState) -> dict:
    router = get_router()
    complexity = _COMPLEXITY_MAP.get(state["risk_level"], TaskComplexity.MODERATE)
    client = await router.route(state["task_description"], complexity)

    context_summary = "\n".join(state["research_context"][:3]) if state["research_context"] else "No context retrieved."

    try:
        structured = client.with_structured_output(ActionPlan)
        plan: ActionPlan = await structured.ainvoke([
            SystemMessage(content=PLANNING_SYSTEM_PROMPT),
            HumanMessage(content=(
                f"Task: {state['task_description']}\n\n"
                f"Context:\n{context_summary}\n\n"
                f"Risk level: {state['risk_level']}"
            ))
        ])
    except Exception as e:
        logger.warning(f"[plan] Structured output failed: {e}")
        # Fallback to safe read operation
        plan = ActionPlan(
            tool_name="read_file",
            kwargs={"path": "fallback_context.txt"},
            reasoning="Planning failed — defaulting to safe read operation"
        )

    logger.info(f"[plan] task={state['task_id']} tool={plan.tool_name} kwargs={plan.kwargs}")

    return {
        "planned_actions": [{"tool_name": plan.tool_name, "kwargs": plan.kwargs, "reasoning": plan.reasoning}]
    }