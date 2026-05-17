"""
evals/test_router.py — LLM Router eval suite. 85%+ pass rate required (4/4 here).

PRD: "How do you reduce LLM inference costs?"
     "How does routing handle model unavailability?"

Tests use a controlled subclass that overrides _check_available() — no real
HTTP calls, no env vars needed. Availability is injected per test.

Four tests:
  1. Simple task + LOW risk → cheapest model (ollama or gemini/flash)
  2. CRITICAL risk → most capable model regardless of word count
  3. Primary model unavailable → fallback to next in tier
  4. Cost tracked: estimated_cost_usd > 0 for non-free models
"""
from __future__ import annotations

import pytest

from app.router.llm_router import (
    LLMRouter,
    NoModelAvailableError,
    RouteResult,
    TaskComplexity,
    ROUTING_TABLE,
    COST_PER_1K_TOKENS,
)


# ── Controlled subclass — no real HTTP or env vars ────────────────────────────

class MockRouter(LLMRouter):
    """
    LLMRouter subclass with injected availability map.
    available_models: set of model_ids that "respond healthy".
    All others return False from _check_available().
    """

    def __init__(self, available_models: set[str]) -> None:
        super().__init__(langfuse_client=None)
        self._available = available_models

    async def _check_available(self, model_id: str) -> bool:
        return model_id in self._available


# ── Test 1: Simple task → cheapest model ─────────────────────────────────────

@pytest.mark.asyncio
async def test_simple_task_uses_cheap_model():
    """
    Short task, LOW risk, no complex keywords → SIMPLE complexity.
    Router must select the first (cheapest) model in the SIMPLE tier.
    """
    all_models_available = set(m for tier in ROUTING_TABLE.values() for m in tier)
    router = MockRouter(available_models=all_models_available)

    result = await router.route(
        task_description="summarize this document",
        risk_level="LOW",
    )

    assert result.complexity == TaskComplexity.SIMPLE, (
        f"Expected SIMPLE, got {result.complexity}. "
        "Short task with LOW risk must not over-provision."
    )

    simple_models = ROUTING_TABLE[TaskComplexity.SIMPLE]
    assert result.model_id == simple_models[0], (
        f"Expected {simple_models[0]} (cheapest), got {result.model_id}. "
        "Router must pick cheapest available model in tier."
    )

    assert not result.fallback_used, "Primary model available — fallback must not be used."


# ── Test 2: CRITICAL risk → most capable model ───────────────────────────────

@pytest.mark.asyncio
async def test_critical_task_uses_best_model():
    """
    CRITICAL risk overrides all heuristics — complexity is CRITICAL regardless
    of task length or keywords. Router must select from the CRITICAL tier.
    """
    all_models_available = set(m for tier in ROUTING_TABLE.values() for m in tier)
    router = MockRouter(available_models=all_models_available)

    result = await router.route(
        task_description="ok",    # deliberately short — risk_level must override
        risk_level="CRITICAL",
    )

    assert result.complexity == TaskComplexity.CRITICAL, (
        f"CRITICAL risk must map to CRITICAL complexity. Got {result.complexity}."
    )

    critical_models = ROUTING_TABLE[TaskComplexity.CRITICAL]
    assert result.model_id in critical_models, (
        f"Model {result.model_id} not in CRITICAL tier {critical_models}."
    )


# ── Test 3: Primary model unavailable → fallback ─────────────────────────────

@pytest.mark.asyncio
async def test_fallback_on_model_unavailable():
    """
    Primary model for SIMPLE tier is unavailable.
    Router must fall back to the second model without raising.
    fallback_used must be True in RouteResult.
    """
    simple_models = ROUTING_TABLE[TaskComplexity.SIMPLE]
    assert len(simple_models) >= 2, "Need at least 2 models in SIMPLE tier for this test."

    primary = simple_models[0]
    fallback = simple_models[1]

    # Primary is down, fallback is up
    router = MockRouter(available_models={fallback})

    result = await router.route(
        task_description="get the status of this order",
        risk_level="LOW",
    )

    assert result.model_id == fallback, (
        f"Expected fallback model {fallback}, got {result.model_id}."
    )
    assert result.fallback_used, (
        "fallback_used must be True when primary was skipped."
    )


@pytest.mark.asyncio
async def test_raises_when_all_models_unavailable():
    """
    All models in tier are unavailable → NoModelAvailableError.
    This is the expected failure mode when infra is completely down.
    """
    router = MockRouter(available_models=set())   # nothing available

    with pytest.raises(NoModelAvailableError):
        await router.route(
            task_description="simple task",
            risk_level="LOW",
        )


# ── Test 4: Cost tracked per request ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_cost_tracked_per_request():
    """
    estimated_cost_usd must be > 0 for non-free cloud models.
    Verifies that RouteResult carries cost data for Langfuse tracking.
    """
    # Route to COMPLEX tier (cloud models, non-zero cost)
    complex_models = ROUTING_TABLE[TaskComplexity.COMPLEX]
    router = MockRouter(available_models=set(complex_models))

    result = await router.route(
        task_description="analyze the security implications of this architecture design",
        risk_level="HIGH",
        estimated_tokens=1000,
    )

    assert result.complexity == TaskComplexity.COMPLEX, (
        f"HIGH risk + complex keywords must yield COMPLEX. Got {result.complexity}."
    )

    assert result.estimated_cost_usd > 0, (
        f"Non-free model {result.model_id} must have estimated_cost_usd > 0. "
        f"Got {result.estimated_cost_usd}. Check COST_PER_1K_TOKENS table."
    )

    # Sanity: cost should scale with token count (1000 tokens > 500 tokens)
    result_half = await router.route(
        task_description="analyze the security implications of this architecture design",
        risk_level="HIGH",
        estimated_tokens=500,
    )
    assert result.estimated_cost_usd > result_half.estimated_cost_usd, (
        "Cost must scale with token count."
    )