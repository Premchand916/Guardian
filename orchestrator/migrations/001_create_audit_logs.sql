-- Migration 001: audit_logs table + append-only enforcement
-- Run as DB superuser (guardian_admin), not as guardian_app

-- ── Roles ────────────────────────────────────────────────────────────────────
-- guardian_app  : application user (limited privileges)
-- guardian_admin: migration user (full privileges)
-- Create if they don't exist yet.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'guardian_app') THEN
        CREATE ROLE guardian_app LOGIN PASSWORD 'guardian_pass';
    END IF;
END $$;

-- ── Tasks (stub — full schema in Session 9 with HITL columns) ────────────────
CREATE TABLE IF NOT EXISTS tasks (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_description TEXT NOT NULL DEFAULT '',
    tenant_id       VARCHAR(100) NOT NULL DEFAULT 'default',
    risk_level      VARCHAR(20)  NOT NULL DEFAULT 'MED',
    status          VARCHAR(30)  NOT NULL DEFAULT 'PENDING',
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    completed_at    TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_tasks_tenant ON tasks(tenant_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);

-- ── Audit logs — APPEND ONLY ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS audit_logs (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    task_id         VARCHAR(255) NOT NULL DEFAULT 'unknown',  -- VARCHAR for now;
                                                              -- UUID FK added in migration 002
                                                              -- after tasks table is stable
    event_type      VARCHAR(50)  NOT NULL,
    actor           VARCHAR(100) NOT NULL,
    action_json     JSONB        NOT NULL DEFAULT '{}',
    decision_json   JSONB        NOT NULL DEFAULT '{}',
    metadata_json   JSONB,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW()
    -- NO updated_at. Intentional. Immutable.
);

CREATE INDEX IF NOT EXISTS idx_audit_task_id    ON audit_logs(task_id);
CREATE INDEX IF NOT EXISTS idx_audit_created    ON audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_event_type ON audit_logs(event_type);

-- ── Grant minimum privileges to guardian_app ──────────────────────────────────
GRANT CONNECT ON DATABASE guardian TO guardian_app;
GRANT USAGE   ON SCHEMA public TO guardian_app;

-- audit_logs: INSERT only — no UPDATE, no DELETE
GRANT INSERT ON audit_logs TO guardian_app;
REVOKE UPDATE, DELETE ON audit_logs FROM guardian_app;

-- tasks: full CRUD (status updates, completed_at)
GRANT SELECT, INSERT, UPDATE, DELETE ON tasks TO guardian_app;

-- Sequence grants for UUID generation (if using serial fallback)
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO guardian_app;

-- ── Verification (run manually to confirm) ────────────────────────────────────
-- Connect as guardian_app and run:
--   INSERT INTO audit_logs (task_id, event_type, actor, action_json, decision_json)
--     VALUES ('test', 'POLICY_APPROVED', 'test', '{}', '{}');  -- must succeed
--
--   UPDATE audit_logs SET event_type = 'TAMPERED' WHERE task_id = 'test';
--   -- must fail: ERROR: permission denied for table audit_logs