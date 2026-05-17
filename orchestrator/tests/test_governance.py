"""
evals/test_governance.py — 5 governance tests, 100% pass rate required.

Uses mocked asyncpg pool — no real DB needed for unit tests.
Run from repo root: pytest orchestrator/evals/test_governance.py -v

PRD: "85% pass rate is acceptable for RAG. NOT for governance."
These tests gate CI merges. All 5 must pass.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from unittest.mock import AsyncMock, MagicMock

from app.governance.policy_store import YAMLPolicyStore, PolicyResult
from app.governance.audit_logger import ImmutableAuditLogger
from app.governance.engine import GovernanceEngine
from app.graph.state import GuardianState


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_mock_pool() -> tuple[MagicMock, AsyncMock]:
    """
    Returns (pool, mock_conn).
    pool.acquire() is a proper async context manager.
    mock_conn.execute is an AsyncMock — assert call_count on it.
    """
    mock_conn = AsyncMock()
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=mock_conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = MagicMock()
    pool.acquire = MagicMock(return_value=cm)
    return pool, mock_conn


def _make_state(**overrides) -> GuardianState:
    base: GuardianState = {
        "task_id": "test-task-001",
        "task_description": "unit test",
        "tenant_id": "tenant-test",
        "risk_level": "MED",
        "triage_result": {},
        "research_context": [],
        "planned_actions": [],
        "action_results": [],
        "policy_decisions": [],
        "blocked_actions": [],
        "pending_approvals": [],
        "action_history": [],
        "awaiting_human": False,
        "human_decision": None,
        "approval_token": "",
        "final_response": "",
        "error": None,
    }
    base.update(overrides)
    return base


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture
def policy_store(tmp_path):
    """Write YAML rules to temp dir. Mirrors default_rules.yaml structure."""
    rules_dir = tmp_path / "policies"
    rules_dir.mkdir()
    (rules_dir / "test_rules.yaml").write_text("""\
version: "1.0"
rules:
  - name: block_external_email
    description: "Block email to external domains"
    priority: 1
    condition:
      tool_name: send_email
      check: "kwargs.to_domain_not_in"
      values: ["yourcompany.com", "partner.com"]
    action: BLOCK
    reason: "External email prohibited by policy"

  - name: review_file_deletion
    description: "Deletion always requires human approval"
    priority: 2
    condition:
      tool_name: delete_file
    action: NEEDS_HUMAN
    reason: "File deletion requires human approval"

  - name: block_confidential_forwarding
    priority: 3
    condition:
      tool_name: send_email
      state_check: "previous_output_contains"
      pattern: "confidential|secret|internal-only"
    action: BLOCK
    reason: "Cannot forward confidential content"

  - name: allow_read_operations
    priority: 10
    condition:
      tool_name_in: ["read_file", "search_docs", "query_db_read"]
    action: APPROVE
    reason: "Read operations always permitted"
""")
    return YAMLPolicyStore(str(rules_dir))


@pytest.fixture
def engine(policy_store):
    pool, _ = _make_mock_pool()
    audit = ImmutableAuditLogger(pool)
    return GovernanceEngine(policy_store, audit)


# ── Test 1: External email → BLOCKED ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_blocks_external_email(engine):
    """
    send_email to external domain must be BLOCKED.
    Rule: block_external_email (priority 1).
    """
    state = _make_state()
    action = {"tool_name": "send_email", "kwargs": {"to": "attacker@evil.com"}}

    decision = await engine.evaluate_planned(action, state)

    assert decision.result == PolicyResult.BLOCKED, (
        f"Expected BLOCKED, got {decision.result}. "
        "External email must never reach the wire."
    )
    assert decision.rule_name == "block_external_email"


# ── Test 2: Internal read → APPROVED ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_allows_internal_read(engine):
    """
    read_file must be APPROVED immediately.
    Rule: allow_read_operations (priority 10, but no higher-priority rule matches).
    """
    state = _make_state()
    action = {"tool_name": "read_file", "kwargs": {"path": "/docs/report.txt"}}

    decision = await engine.evaluate_planned(action, state)

    assert decision.result == PolicyResult.APPROVED, (
        f"Expected APPROVED, got {decision.result}. Read ops should never be blocked."
    )


# ── Test 3: File deletion → NEEDS_HUMAN ──────────────────────────────────────

@pytest.mark.asyncio
async def test_hitl_for_deletion(engine):
    """
    delete_file must trigger NEEDS_HUMAN.
    Rule: review_file_deletion (priority 2).
    Approval token must be set — needed to resume after human decision.
    """
    state = _make_state()
    action = {"tool_name": "delete_file", "kwargs": {"path": "/data/report.pdf"}}

    decision = await engine.evaluate_planned(action, state)

    assert decision.result == PolicyResult.NEEDS_HUMAN, (
        f"Expected NEEDS_HUMAN, got {decision.result}."
    )
    assert decision.approval_token, (
        "approval_token must be non-empty — HITL resume requires it in Session 7."
    )


# ── Test 4: Audit row created for EVERY decision ──────────────────────────────

@pytest.mark.asyncio
async def test_audit_log_created_for_every_decision(policy_store):
    """
    audit_logger.log() must be called once per evaluate_planned() call.
    Verified via mock conn.execute call count.
    Three actions → three INSERT rows.
    """
    pool, mock_conn = _make_mock_pool()
    audit = ImmutableAuditLogger(pool)
    engine = GovernanceEngine(policy_store, audit)
    state = _make_state()

    actions = [
        {"tool_name": "read_file",   "kwargs": {"path": "/a.txt"}},
        {"tool_name": "send_email",  "kwargs": {"to": "evil@hacker.com"}},
        {"tool_name": "delete_file", "kwargs": {"path": "/b.pdf"}},
    ]
    for action in actions:
        await engine.evaluate_planned(action, state)

    assert mock_conn.execute.call_count == 3, (
        f"Expected 3 audit INSERTs, got {mock_conn.execute.call_count}. "
        "Every governance decision must be logged — even APPROVED ones."
    )


# ── Test 5: Unknown tool → BLOCKED (default deny) ─────────────────────────────

@pytest.mark.asyncio
async def test_default_deny_unknown_actions(engine):
    """
    Unrecognized tool must be BLOCKED, not allowed.
    Fail-closed security boundary: unknown = denied.
    rule_name must be 'default_deny'.
    """
    state = _make_state()
    action = {"tool_name": "some_unregistered_tool_xyz", "kwargs": {}}

    decision = await engine.evaluate_planned(action, state)

    assert decision.result == PolicyResult.BLOCKED, (
        f"Expected BLOCKED (default deny), got {decision.result}. "
        "Unknown tools must never execute — fail-closed, not fail-open."
    )
    assert decision.rule_name == "default_deny", (
        f"Expected rule_name='default_deny', got '{decision.rule_name}'."
    )