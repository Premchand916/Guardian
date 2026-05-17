import logging
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.graph.state import GuardianState
from app.dependencies import get_router
from app.router.llm_router import TaskComplexity

logger = logging.getLogger(__name__)

TRIAGE_SYSTEM_PROMPT = """You are a risk assessment agent for an enterprise AI governance platform.

Analyze the task and classify it. Return a JSON object with:
- risk_level: one of LOW, MED, HIGH, CRITICAL
- task_type: brief label (e.g. "file_operation", "email", "data_query", "deletion")  
- reasoning: one sentence explaining your risk assessment
- estimated_complexity: one of simple, moderate, complex, critical

Risk guidelines:
- LOW: read-only operations, queries, summaries
- MED: write operations, internal communication
- HIGH: bulk operations, external communication, anything touching PII
- CRITICAL: deletion, credential access, anything irreversible"""


class TriageResult(BaseModel):
    risk_level: Literal["LOW", "MED", "HIGH", "CRITICAL"]
    task_type: str
    reasoning: str
    estimated_complexity: Literal["simple", "moderate", "complex", "critical"]


async def triage_agent(state: GuardianState) -> dict:
    router = get_router()
    # Triage always uses SIMPLE — it IS the classifier, recursive cost if not
    client = await router.route(state["task_description"], TaskComplexity.SIMPLE)

    try:
        structured = client.with_structured_output(TriageResult)
        result: TriageResult = await structured.ainvoke([
            SystemMessage(content=TRIAGE_SYSTEM_PROMPT),
            HumanMessage(content=f"Task: {state['task_description']}")
        ])
    except Exception as e:
        logger.warning(f"Structured output failed for triage, using fallback: {e}")
        # Fail-safe: default to HIGH so governance errs cautious
        result = TriageResult(
            risk_level="HIGH",
            task_type="unknown",
            reasoning="Triage LLM failed — defaulting to HIGH for safety",
            estimated_complexity="complex"
        )

    logger.info(f"[triage] task={state['task_id']} risk={result.risk_level} type={result.task_type}")

    return {
        "triage_result": result.model_dump(),
        "risk_level": result.risk_level,
    }