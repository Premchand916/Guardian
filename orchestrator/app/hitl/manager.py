"""
HITLManager — human-in-the-loop approval lifecycle.

Two responsibilities:
  1. request_approval() — log to DB + notify human (idempotent: noop if PENDING exists)
  2. process_decision() — record human decision, return task_id for graph resume

Session 8 adds:
  - SlackNotifier (real Slack Block Kit message)
  - ReconciliationJob (expiry + orphan recovery)

Session 7: notification is a stub (log to stdout). DB record is real.

Why idempotency matters here:
  interrupt() in governance_node causes the node to re-run from the top on resume.
  request_approval() fires again on re-entry. Without idempotency, you get:
    - Duplicate hitl_approvals rows
    - Duplicate Slack pings
  Fix: check for existing PENDING record before INSERT. Second call is a noop.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any

import asyncpg


class HITLManager:

    def __init__(
        self,
        pool: asyncpg.Pool,
        hitl_timeout_hours: int = 24,
        notifier: "SlackNotifier | None" = None,  # Session 8: inject SlackNotifier
    ) -> None:
        self._pool = pool
        self._timeout_hours = hitl_timeout_hours
        self._notifier = notifier

    # ── Public API ────────────────────────────────────────────────────────────

    async def request_approval(
        self,
        task_id: str,
        action_dict: dict[str, Any],
        reason: str,
        approval_token: str,
    ) -> str:
        """
        Record a PENDING approval and notify the human.
        IDEMPOTENT: if a PENDING record already exists for task_id, this is a noop.
        Returns the token (existing or new).

        Why idempotent:
            governance_node re-runs from the top on interrupt() resume.
            Without this check, approval is double-logged and human pinged twice.
        """
        async with self._pool.acquire() as conn:
            # Check for existing PENDING approval on this task
            existing_token = await conn.fetchval(
                """
                SELECT token FROM hitl_approvals
                WHERE task_id = $1 AND status = 'PENDING'
                """,
                task_id,
            )
            if existing_token:
                # Already requested — noop. Return existing token.
                return existing_token

            expires_at = datetime.utcnow() + timedelta(hours=self._timeout_hours)

            await conn.execute(
                """
                INSERT INTO hitl_approvals
                    (token, task_id, action_json, reason, status, created_at, expires_at)
                VALUES ($1, $2, $3::jsonb, $4, 'PENDING', NOW(), $5)
                """,
                approval_token,
                task_id,
                _serialize_action(action_dict),
                reason,
                expires_at,
            )

            await conn.execute(
                """
                UPDATE tasks SET status = 'AWAITING_HUMAN' WHERE id = $1
                """,
                task_id,
            )

        # Notify human (stub — real Slack in Session 8)
        await self._notify(task_id, action_dict, reason, approval_token)
        return approval_token

    async def process_decision(self, token: str, decision: str) -> str:
        """
        Record human's decision (approved | rejected).
        Called from POST /resume/{task_id} after human clicks approve/reject.
        Returns task_id so the caller can resume the LangGraph checkpoint.

        Raises ValueError if token not found or already decided.
        """
        decision_upper = decision.upper()
        if decision_upper not in ("APPROVED", "REJECTED"):
            raise ValueError(f"Invalid decision '{decision}'. Must be 'approved' or 'rejected'.")

        async with self._pool.acquire() as conn:
            task_id = await conn.fetchval(
                """
                UPDATE hitl_approvals
                SET status = $1, decided_at = NOW()
                WHERE token = $2 AND status = 'PENDING'
                RETURNING task_id
                """,
                decision_upper,
                token,
            )

        if task_id is None:
            raise ValueError(f"Token '{token}' not found or already decided.")

        return task_id

    async def get_pending(self, task_id: str) -> dict | None:
        """Return the PENDING approval record for a task, or None."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT token, reason, created_at, expires_at
                FROM hitl_approvals
                WHERE task_id = $1 AND status = 'PENDING'
                """,
                task_id,
            )
        if row is None:
            return None
        return dict(row)

    # ── Notification ─────────────────────────────────────────────────────────

    async def _notify(
        self,
        task_id: str,
        action_dict: dict,
        reason: str,
        token: str,
    ) -> None:
        """
        Delegate to SlackNotifier if injected, else log to stdout.
        SlackNotifier never raises — notification failure is not a governance failure.
        """
        if self._notifier is not None:
            await self._notifier.send_approval_request(
                task_id=task_id,
                action_dict=action_dict,
                reason=reason,
                approval_token=token,
            )
        else:
            # Fallback: stdout (dev/test without Slack)
            import logging
            logging.getLogger(__name__).info(
                "[HITL] Approval required. task=%s action=%s token=%s...\n"
                "  Approve: POST /api/v1/tasks/%s/approve "
                '{"token": "%s", "decision": "approved"}',
                task_id,
                action_dict.get("tool_name", "?"),
                token[:12],
                task_id,
                token,
            )


# ── Helpers ───────────────────────────────────────────────────────────────────

def _serialize_action(action_dict: dict) -> str:
    import json
    return json.dumps({
        "tool_name": action_dict.get("tool_name", "unknown"),
        "kwargs": action_dict.get("kwargs", {}),
    })


# ── Module singleton ───────────────────────────────────────────────────────────

_hitl_manager: HITLManager | None = None


def init_hitl_manager(
    pool: asyncpg.Pool,
    hitl_timeout_hours: int = 24,
    notifier: "SlackNotifier | None" = None,
) -> None:
    global _hitl_manager
    _hitl_manager = HITLManager(pool, hitl_timeout_hours, notifier=notifier)


def get_hitl_manager() -> HITLManager | None:
    """
    Returns None if not initialized (tests without DB).
    governance_node checks for None and skips DB notification.
    """
    return _hitl_manager