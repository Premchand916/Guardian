-- Migration 002: hitl_approvals table
-- Run as guardian_admin after migration 001.

-- ── hitl_approvals ────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS hitl_approvals (
    token           VARCHAR(64)  PRIMARY KEY,
    task_id         VARCHAR(255) NOT NULL,          -- matches audit_logs.task_id type
    action_json     JSONB        NOT NULL DEFAULT '{}',
    reason          TEXT         NOT NULL DEFAULT '',
    status          VARCHAR(20)  NOT NULL DEFAULT 'PENDING',
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    decided_at      TIMESTAMPTZ,
    expires_at      TIMESTAMPTZ  NOT NULL
);

-- Partial index used by ReconciliationJob (Session 8)
-- Scans only PENDING rows — keeps expiry query O(pending_count), not O(all_approvals)
CREATE INDEX IF NOT EXISTS idx_hitl_status_expires
    ON hitl_approvals(status, expires_at)
    WHERE status = 'PENDING';

CREATE INDEX IF NOT EXISTS idx_hitl_task_id ON hitl_approvals(task_id);

-- Status must be one of these values
ALTER TABLE hitl_approvals DROP CONSTRAINT IF EXISTS hitl_status_check;
ALTER TABLE hitl_approvals ADD CONSTRAINT hitl_status_check
    CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED', 'EXPIRED'));

-- ── Grant privileges ──────────────────────────────────────────────────────────
GRANT SELECT, INSERT, UPDATE ON hitl_approvals TO guardian_app;
-- DELETE not granted — expired rows marked EXPIRED, not deleted.
-- ReconciliationJob (Session 8) uses UPDATE to mark EXPIRED.

-- ── Verification ─────────────────────────────────────────────────────────────
-- Confirm partial index exists:
--   SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'hitl_approvals';
--
-- Confirm constraint works:
--   INSERT INTO hitl_approvals (token, task_id, status, expires_at)
--     VALUES ('x', 'task-1', 'INVALID', NOW());
--   -- must fail: ERROR: new row for relation violates check constraint