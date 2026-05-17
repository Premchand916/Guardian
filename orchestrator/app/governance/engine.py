"""
GovernanceEngine — two interception points:
  1. evaluate_planned() → called by governance_node (plan-time, pre-execute)
  2. govern()           → decorates tool callables in execute_node (runtime)

Both use same PolicyStore + AuditLogger.
"""
from __future__ import annotations

import secrets
from datetime import datetime
from functools import wraps
from typing import TYPE_CHECKING, Any, Callable

from app.governance.policy_store import PolicyDecision, PolicyResult, YAMLPolicyStore
from app.models.action import ActionDescriptor

if TYPE_CHECKING:
    from app.governance.audit_logger import ImmutableAuditLogger
    from app.graph.state import GuardianState


# Tools that can never run — sandbox enforcement (bypass defense 1)
SANDBOXED_TOOLS: frozenset[str] = frozenset({
    "exec_code",
    "subprocess_run",
    "eval_expression",
    "shell_command",
})


class GovernanceBlockedError(Exception):
    def __init__(self, message: str, rule_name: str = "") -> None:
        super().__init__(message)
        self.rule_name = rule_name


class GovernanceHITLRequired(Exception):
    def __init__(
        self,
        action: ActionDescriptor,
        reason: str,
        approval_token: str,
    ) -> None:
        super().__init__(reason)
        self.action = action
        self.reason = reason
        self.approval_token = approval_token


# ── Module-level singleton ──────────────────────────────────────────────────────
_engine: GovernanceEngine | None = None


def init_engine(policy_store: YAMLPolicyStore, audit_logger: "ImmutableAuditLogger") -> None:
    global _engine
    _engine = GovernanceEngine(policy_store, audit_logger)


def get_engine() -> "GovernanceEngine":
    if _engine is None:
        raise RuntimeError("GovernanceEngine not initialized. Call init_engine() at startup.")
    return _engine


# ── Core class ─────────────────────────────────────────────────────────────────
class GovernanceEngine:

    def __init__(
        self,
        policy_store: YAMLPolicyStore,
        audit_logger: "ImmutableAuditLogger",
    ) -> None:
        self.policy_store = policy_store
        self.audit_logger = audit_logger

    # ── Plan-time interception (governance_node) ──────────────────────────────

    async def evaluate_planned(
        self,
        action_dict: dict,
        state: "GuardianState",
    ) -> PolicyDecision:
        """
        Evaluate a planned action dict from state["planned_actions"].
        Called INSIDE governance_node — before execute_node runs.
        Returns PolicyDecision. governance_node uses result to route graph.
        """
        task_id: str = state.get("task_id", "unknown")
        action = ActionDescriptor(
            tool_name=action_dict["tool_name"],
            args=[],
            kwargs=action_dict.get("kwargs", {}),
            timestamp=datetime.utcnow(),
        )

        # Sandbox check first
        if action.tool_name in SANDBOXED_TOOLS:
            decision = PolicyDecision(
                result=PolicyResult.BLOCKED,
                rule_name="sandbox_enforcement",
                reason="Code execution tools are sandboxed",
            )
            await self.audit_logger.log(action, decision, task_id)
            return decision

        # YAML policy evaluation with full state context
        decision = self.policy_store.evaluate(action, state)

        # Attach approval token if HITL required
        if decision.result == PolicyResult.NEEDS_HUMAN and not decision.approval_token:
            decision = PolicyDecision(
                result=decision.result,
                rule_name=decision.rule_name,
                reason=decision.reason,
                approval_token=secrets.token_urlsafe(32),
            )

        await self.audit_logger.log(action, decision, task_id)
        return decision

    # ── Runtime interception (execute_node tool wrapper) ──────────────────────

    def govern(self, tool_fn: Callable, state: "GuardianState") -> Callable:
        """
        Wrap a tool callable with governance. Agent never sees the wrapper.
        Usage in execute_node:
            governed_send = engine.govern(send_email, state)
            result = await governed_send(to="user@company.com", ...)

        NOTE: Do NOT mutate state here. LangGraph only propagates state via
        node return values. action_history tracking lives in governance_node.
        """
        @wraps(tool_fn)
        async def governed_tool(*args: Any, **kwargs: Any) -> Any:
            task_id: str = state.get("task_id", "unknown")
            action = ActionDescriptor(
                tool_name=tool_fn.__name__,
                args=list(args),
                kwargs=dict(kwargs),
                timestamp=datetime.utcnow(),
            )

            # Bypass defense 1: sandbox
            if action.tool_name in SANDBOXED_TOOLS:
                sandbox_block = PolicyDecision(
                    result=PolicyResult.BLOCKED,
                    rule_name="sandbox_enforcement",
                    reason="Code execution tools are sandboxed",
                )
                await self.audit_logger.log(action, sandbox_block, task_id)
                raise GovernanceBlockedError(
                    "Code execution not permitted",
                    rule_name="sandbox_enforcement",
                )

            decision = self.policy_store.evaluate(action, state)
            await self.audit_logger.log(action, decision, task_id)

            if decision.result == PolicyResult.APPROVED:
                return await tool_fn(*args, **kwargs)

            elif decision.result == PolicyResult.BLOCKED:
                raise GovernanceBlockedError(
                    f"Blocked by '{decision.rule_name}': {decision.reason}",
                    rule_name=decision.rule_name,
                )

            else:  # NEEDS_HUMAN
                token = decision.approval_token or secrets.token_urlsafe(32)
                raise GovernanceHITLRequired(
                    action=action,
                    reason=decision.reason,
                    approval_token=token,
                )

        return governed_tool