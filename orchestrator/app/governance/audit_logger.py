"""
ImmutableAuditLogger — INSERT only. No UPDATE. No DELETE. Ever.

DB-level enforcement (see migration 001):
  REVOKE UPDATE, DELETE ON audit_logs FROM guardian_app;

Even if application code has a bug, the DB rejects tampering.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime

import asyncpg

from app.governance.policy_store import PolicyDecision, PolicyResult
from app.models.action import ActionDescriptor

_RESULT_TO_EVENT: dict[PolicyResult, str] = {
    PolicyResult.APPROVED: "POLICY_APPROVED",
    PolicyResult.BLOCKED: "POLICY_BLOCKED",
    PolicyResult.NEEDS_HUMAN: "HITL_REQUESTED",
}

_INSERT_SQL = """
    INSERT INTO audit_logs
        (id, task_id, event_type, actor, action_json, decision_json, created_at)
    VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb, $7)
"""


class ImmutableAuditLogger:

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def log(
        self,
        action: ActionDescriptor,
        decision: PolicyDecision,
        task_id: str = "unknown",
    ) -> None:
        """
        Log governance decision. Called for every action — approved, blocked, HITL.
        No UPDATE path. By design.
        """
        event_type = _RESULT_TO_EVENT.get(decision.result, "UNKNOWN")

        action_payload = json.dumps({
            "tool_name": action.tool_name,
            "kwargs": action.kwargs,
            "timestamp": action.timestamp.isoformat(),
        })
        decision_payload = json.dumps({
            "result": decision.result.value,
            "rule_name": decision.rule_name,
            "reason": decision.reason,
        })

        async with self._pool.acquire() as conn:
            await conn.execute(
                _INSERT_SQL,
                str(uuid.uuid4()),
                task_id,
                event_type,
                action.tool_name,
                action_payload,
                decision_payload,
                datetime.utcnow(),
            )

    async def log_event(
        self,
        task_id: str,
        event_type: str,
        reason: str = "",
        actor: str = "system",
    ) -> None:
        """
        Log system events: HITL_EXPIRED, BYPASS_ATTEMPT_DETECTED, etc.
        Used by reconciliation job (Session 8).
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                _INSERT_SQL,
                str(uuid.uuid4()),
                task_id,
                event_type,
                actor,
                json.dumps({}),
                json.dumps({"reason": reason}),
                datetime.utcnow(),
            )