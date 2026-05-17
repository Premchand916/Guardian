"""
LLMRouter — routes each task to the cheapest model that can handle it.

Design rules:
  1. Classifier uses NO LLM call — heuristics only (O(1), zero cost).
     An LLM-based classifier would be circular: pay inference to decide
     how much inference to spend.
  2. Routing table is a priority list, not a single target.
     First available model wins. Fallback is expected behavior, not edge case.
  3. Cost is tracked per request via Langfuse custom metrics.
     No separate DB table — Langfuse already has trace context.
     Two sources of truth for cost would drift.

Complexity levels and their model lists (cheapest first):
  SIMPLE   → Ollama (free) > Gemini Flash
  MODERATE → Gemini Pro   > GPT-4o-mini
  COMPLEX  → Gemini 1.5 Pro > Claude Sonnet
  CRITICAL → Claude Opus    > GPT-4
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ── Enums and constants ───────────────────────────────────────────────────────

class TaskComplexity(Enum):
    SIMPLE   = "simple"
    MODERATE = "moderate"
    COMPLEX  = "complex"
    CRITICAL = "critical"


# Cost per 1k tokens in USD (output tokens; input is roughly half).
# Kept here as reference for cost estimation — real cost comes from provider.
COST_PER_1K_TOKENS: dict[str, float] = {
    "ollama/llama3.2":    0.000,
    "gemini/flash":       0.0001,
    "gpt-4o-mini":        0.0006,
    "gemini/pro":         0.001,
    "gemini/1.5-pro":     0.002,
    "claude/sonnet":      0.003,
    "gpt-4":              0.030,
    "claude/opus":        0.075,
}

ROUTING_TABLE: dict[TaskComplexity, list[str]] = {
    TaskComplexity.SIMPLE:   ["ollama/llama3.2", "gemini/flash"],
    TaskComplexity.MODERATE: ["gemini/pro",       "gpt-4o-mini"],
    TaskComplexity.COMPLEX:  ["gemini/1.5-pro",   "claude/sonnet"],
    TaskComplexity.CRITICAL: ["claude/opus",       "gpt-4"],
}

# Keywords that signal a complex task regardless of word count
_COMPLEX_SIGNALS = frozenset({
    "analyze", "analyse", "compare", "synthesize", "evaluate",
    "design", "architect", "investigate", "diagnose", "recommend",
})


# ── Result dataclass ──────────────────────────────────────────────────────────

@dataclass
class RouteResult:
    model_id: str
    complexity: TaskComplexity
    estimated_cost_usd: float = 0.0
    fallback_used: bool = False
    latency_ms: int = 0


# ── Router ────────────────────────────────────────────────────────────────────

class LLMRouter:
    """
    Stateless router. Classify complexity → select cheapest available model.
    No caching at this layer — Langfuse handles result caching upstream.
    """

    def __init__(
        self,
        routing_table: dict[TaskComplexity, list[str]] | None = None,
        langfuse_client: Any | None = None,
    ) -> None:
        self._routing_table = routing_table or ROUTING_TABLE
        self._langfuse = langfuse_client   # None in tests

    # ── Public API ────────────────────────────────────────────────────────────

    def classify(self, task_description: str, risk_level: str) -> TaskComplexity:
        """
        Heuristic-only complexity classification. No LLM call.

        Priority:
          1. Risk level from triage (already computed — use it)
          2. Word count + keyword signals for LOW/MED risk
        """
        risk_upper = risk_level.upper()

        # Risk level overrides everything
        if risk_upper == "CRITICAL":
            return TaskComplexity.CRITICAL
        if risk_upper == "HIGH":
            return TaskComplexity.COMPLEX

        # Heuristics for LOW / MED risk
        words = task_description.lower().split()
        word_count = len(words)
        has_complex_signal = bool(_COMPLEX_SIGNALS.intersection(words))

        if word_count < 20 and not has_complex_signal:
            return TaskComplexity.SIMPLE
        if has_complex_signal or word_count > 100:
            return TaskComplexity.MODERATE
        return TaskComplexity.SIMPLE

    async def route(
        self,
        task_description: str,
        risk_level: str,
        estimated_tokens: int = 500,
    ) -> RouteResult:
        """
        Classify + select cheapest available model.
        Tries models in priority order; returns first that passes health check.
        Raises NoModelAvailableError if all models in tier fail.
        """
        complexity = self.classify(task_description, risk_level)
        models = self._routing_table[complexity]

        start = time.monotonic()
        fallback_used = False

        for i, model_id in enumerate(models):
            if i > 0:
                fallback_used = True
                logger.warning("LLMRouter: %s unavailable, trying %s", models[i - 1], model_id)

            available = await self._check_available(model_id)
            if not available:
                continue

            latency_ms = int((time.monotonic() - start) * 1000)
            cost = _estimate_cost(model_id, estimated_tokens)

            result = RouteResult(
                model_id=model_id,
                complexity=complexity,
                estimated_cost_usd=cost,
                fallback_used=fallback_used,
                latency_ms=latency_ms,
            )

            self._track(task_description, result)
            logger.info(
                "LLMRouter: task_complexity=%s model=%s cost_est=$%.5f fallback=%s",
                complexity.value, model_id, cost, fallback_used,
            )
            return result

        raise NoModelAvailableError(
            f"All models exhausted for complexity={complexity.value}: {models}"
        )

    # ── Availability check ────────────────────────────────────────────────────

    async def _check_available(self, model_id: str) -> bool:
        """
        Lightweight availability probe per provider.
        Returns True if model is reachable. Never raises.
        Production: real HTTP head/ping. Tests: override with mock.
        """
        provider = model_id.split("/")[0]

        try:
            if provider == "ollama":
                return await _probe_ollama()
            if provider in ("gemini", "claude", "gpt-4o-mini", "gpt-4"):
                return _has_api_key(provider)
            # Unknown provider — assume available (fail fast at actual call time)
            return True
        except Exception as exc:
            logger.debug("LLMRouter: availability check failed for %s: %s", model_id, exc)
            return False

    # ── Cost tracking via Langfuse ────────────────────────────────────────────

    def _track(self, task_description: str, result: RouteResult) -> None:
        """
        Emit routing decision as Langfuse custom event.
        Noop if Langfuse not configured (tests, dev without token).
        """
        if self._langfuse is None:
            return
        try:
            self._langfuse.event(
                name="llm_router_decision",
                metadata={
                    "model_id":       result.model_id,
                    "complexity":     result.complexity.value,
                    "estimated_cost": result.estimated_cost_usd,
                    "fallback_used":  result.fallback_used,
                    "task_preview":   task_description[:100],
                },
            )
        except Exception as exc:
            # Tracking failure must never break routing
            logger.debug("LLMRouter: Langfuse tracking failed: %s", exc)


# ── Exceptions ────────────────────────────────────────────────────────────────

class NoModelAvailableError(RuntimeError):
    pass


# ── Provider probes ───────────────────────────────────────────────────────────

async def _probe_ollama() -> bool:
    """Check if Ollama is reachable at OLLAMA_BASE_URL."""
    import httpx
    base = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.get(f"{base}/api/tags")
            return r.status_code == 200
    except Exception:
        return False


def _has_api_key(provider: str) -> bool:
    """Check env vars for cloud provider API keys."""
    key_map = {
        "gemini":    "GEMINI_API_KEY",
        "claude":    "ANTHROPIC_API_KEY",
        "gpt-4o-mini": "OPENAI_API_KEY",
        "gpt-4":     "OPENAI_API_KEY",
    }
    env_var = key_map.get(provider, "")
    return bool(os.getenv(env_var, "").strip())


def _estimate_cost(model_id: str, tokens: int) -> float:
    rate = COST_PER_1K_TOKENS.get(model_id, 0.001)   # default: moderate
    return round(rate * tokens / 1000, 6)


# ── Module singleton ──────────────────────────────────────────────────────────

_router: LLMRouter | None = None


def init_router(langfuse_client: Any | None = None) -> None:
    global _router
    _router = LLMRouter(langfuse_client=langfuse_client)


def get_router() -> LLMRouter:
    if _router is None:
        raise RuntimeError("LLMRouter not initialized. Call init_router() at startup.")
    return _router