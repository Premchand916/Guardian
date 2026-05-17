"""
ReconciliationJob — background cleanup for expired HITL approvals and orphaned workflows.

Runs every RECONCILIATION_INTERVAL_SECONDS (default: 300 = 5 minutes).
Started in FastAPI lifespan via asyncio.create_task().

Two jobs:
  1. _expire_stale_approvals()
     Finds hitl_approvals WHERE status='PENDING' AND expires_at < NOW().
     For each: marks EXPIRED, marks task FAILED, logs HITL_EXPIRED, terminates checkpoint.

  2. _recover_orphaned_workflows()
     Finds tasks WHERE status='RUNNING' AND created_at < NOW() - ORPHAN_THRESHOLD.
     These are workflows whose orchestrator process crashed mid-execution.
     Marks FAILED, logs ACTION_FAILED.

Checkpoint termination contract:
  graph.ainvoke(Command(resume={"decision": "rejected", "reason": "expired"}))
  This honors the LangGraph checkpoint contract — tells LangGraph the workflow ended.
  Deleting the checkpoint row directly would leave LangGraph in inconsistent state.

  BUT: ainvoke() raises if the checkpoint isn't currently paused at an interrupt().
  Wrap in try/except. Treat exception as acceptable — DB records are source of truth.
  The checkpoint will be garbage-collected by LangGraph's own cleanup eventually.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta
from typing import Any

import asyncpg

logger = logging.getLogger(__name__)


class ReconciliationJob:

    def __init__(
        self,
        pool: asyncpg.Pool,
        audit_logger: Any,                      # ImmutableAuditLogger
        graph: Any | None = None,               # CompiledGraph — None in tests
        interval_seconds: int = 300,
        orphan_threshold_hours: int = 1,
    ) -> None:
        self._pool = pool
        self._audit = audit_logger
        self._graph = graph
        self._interval = interval_seconds
        self._orphan_threshold = orphan_threshold_hours
        self._running = False
        self._task: asyncio.Task | None = None

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Start background loop. Call from FastAPI lifespan."""
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="reconciliation-job")
        logger.info(
            "ReconciliationJob started (interval=%ds, orphan_threshold=%dh)",
            self._interval,
            self._orphan_threshold,
        )

    async def stop(self) -> None:
        """Graceful shutdown. Call from FastAPI lifespan shutdown."""
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("ReconciliationJob stopped")

    async def run_once(self) -> dict[str, int]:
        """
        Run both jobs once. Returns counts for observability.
        Used directly in tests — no background loop needed.
        """
        expired_count = await self._expire_stale_approvals()
        orphan_count = await self._recover_orphaned_workflows()
        return {"expired": expired_count, "orphans": orphan_count}

    # ── Background loop ───────────────────────────────────────────────────────

    async def _loop(self) -> None:
        while self._running:
            try:
                counts = await self.run_once()
                if counts["expired"] or counts["orphans"]:
                    logger.info(
                        "Reconciliation: expired=%d orphans=%d",
                        counts["expired"],
                        counts["orphans"],
                    )
            except Exception as exc:
                # Never let a reconciliation crash kill the background task
                logger.error("Reconciliation error (will retry): %s", exc)
            await asyncio.sleep(self._interval)

    # ── Job 1: Expire stale HITL approvals ───────────────────────────────────

    async def _expire_stale_approvals(self) -> int:
        """
        Scan for PENDING approvals past expires_at.
        Uses the partial index: idx_hitl_status_expires (status='PENDING') — O(pending_count).
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT token, task_id, action_json
                FROM hitl_approvals
                WHERE status = 'PENDING' AND expires_at < NOW()
                """
            )

        count = 0
        for row in rows:
            token = row["token"]
            task_id = row["task_id"]
            await self._expire_one(conn_pool=self._pool, token=token, task_id=task_id)
            count += 1

        return count

    async def _expire_one(self, conn_pool: asyncpg.Pool, token: str, task_id: str) -> None:
        """Expire a single PENDING approval. Each step is independent — partial failure logged."""
        # 1. Mark approval EXPIRED
        async with conn_pool.acquire() as conn:
            updated = await conn.fetchval(
                """
                UPDATE hitl_approvals SET status = 'EXPIRED'
                WHERE token = $1 AND status = 'PENDING'
                RETURNING token
                """,
                token,
            )
        if not updated:
            # Already decided by someone else between SELECT and UPDATE — skip
            return

        # 2. Mark task FAILED
        async with conn_pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE tasks SET status = 'FAILED', completed_at = NOW()
                WHERE id = $1 AND status = 'AWAITING_HUMAN'
                """,
                task_id,
            )

        # 3. Immutable audit event
        await self._audit.log_event(
            task_id=task_id,
            event_type="HITL_EXPIRED",
            reason=f"Human approval expired after timeout. Token: {token[:12]}...",
            actor="reconciliation_job",
        )

        # 4. Terminate LangGraph checkpoint cleanly.
        # graph.ainvoke(Command(resume=...)) honors checkpoint contract.
        # Raises if checkpoint isn't paused at interrupt() — acceptable, catch + log.
        if self._graph is not None:
            await self._terminate_checkpoint(task_id)

        logger.info("Expired HITL approval: task=%s token=%s...", task_id, token[:12])

    async def _terminate_checkpoint(self, task_id: str) -> None:
        """
        Tell LangGraph the workflow ended. Does not delete the checkpoint.
        Raises if workflow is not currently paused — catch and log, never re-raise.
        """
        from langgraph.types import Command
        config = {"configurable": {"thread_id": task_id}}
        try:
            await self._graph.ainvoke(
                Command(resume={"decision": "rejected", "reason": "expired"}),
                config=config,
            )
        except Exception as exc:
            # Checkpoint may already be cleaned up, or not paused at interrupt().
            # Both are acceptable — DB records are source of truth.
            logger.debug(
                "Checkpoint termination for task=%s raised (acceptable): %s",
                task_id, exc,
            )

    # ── Job 2: Recover orphaned workflows ────────────────────────────────────

    async def _recover_orphaned_workflows(self) -> int:
        """
        Scan for tasks stuck in RUNNING for > orphan_threshold_hours.
        These are workflows whose orchestrator process crashed mid-execution.
        PostgreSQL checkpoint survived — but no process is running them.
        Mark FAILED. Human can retry via POST /api/v1/tasks (create new task).
        """
        threshold_ago = datetime.utcnow() - timedelta(hours=self._orphan_threshold)

        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT id FROM tasks
                WHERE status = 'RUNNING' AND created_at < $1
                """,
                threshold_ago,
            )

        count = 0
        for row in rows:
            task_id = str(row["id"])
            async with self._pool.acquire() as conn:
                await conn.execute(
                    """
                    UPDATE tasks SET status = 'FAILED', completed_at = NOW()
                    WHERE id = $1 AND status = 'RUNNING'
                    """,
                    task_id,
                )
            await self._audit.log_event(
                task_id=task_id,
                event_type="ACTION_FAILED",
                reason=f"Orphaned workflow detected (RUNNING > {self._orphan_threshold}h). "
                       "Marked FAILED by reconciliation job.",
                actor="reconciliation_job",
            )
            logger.warning("Orphaned workflow marked FAILED: task=%s", task_id)
            count += 1

        return count