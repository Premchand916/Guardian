"""
evals/test_hitl.py — HITL eval suite. 100% pass rate required.

Session 7: tests 1-3 (pause, resume-approve, resume-reject).
Session 8: tests 4-5 (expiry, reconciliation) — skipped for now.

Architecture under test:
  - Minimal 2-node StateGraph (govern → END) with MemorySaver
  - No real DB: HITLManager=None → stdout stub
  - Tests confirm interrupt() behavior with MemorySaver mirrors PostgresSaver in production.
  - Pause: graph.ainvoke() returns before completion, graph state checkpointed.
  - Resume: graph.ainvoke(Command(resume=...), config) continues from after interrupt().

Tests use MemorySaver (in-memory, no DB).
Production uses AsyncPostgresSaver (PostgreSQL, durable).
Behavior with interrupt() is identical — same LangGraph checkpoint protocol.
"""
from __future__ import annotations

import pytest
import pytest_asyncio
from typing import Any
from unittest.mock import AsyncMock

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph
from langgraph.types import Command

from app.governance.engine import GovernanceEngine
from app.governance.policy_store import YAMLPolicyStore, PolicyDecision, PolicyResult
from app.graph.nodes.governance_node import make_governance_node, route_by_policy


# ── Minimal GuardianState for these tests ─────────────────────────────────────
# Import from app.graph.state if available; define here as fallback.
try:
    from app.graph.state import GuardianState
    _IMPORT_OK = True
except ImportError:
    from typing import TypedDict, Annotated
    import operator

    class GuardianState(TypedDict, total=False):
        task_id: str
        task_description: str
        tenant_id: str
        risk_level: str
        triage_result: dict
        research_context: list
        planned_actions: list
        action_results: Annotated[list, operator.add]
        policy_decisions: Annotated[list, operator.add]
        blocked_actions: list
        pending_approvals: list
        action_history: Annotated[list, operator.add]
        awaiting_human: bool
        human_decision: str | None
        approval_token: str
        final_response: str
        error: str | None

    _IMPORT_OK = False


# ── Fake audit logger (no DB) ─────────────────────────────────────────────────

class _NoopAuditLogger:
    async def log(self, *args, **kwargs) -> None:
        pass

    async def log_event(self, *args, **kwargs) -> None:
        pass


# ── Test graph builder ────────────────────────────────────────────────────────

def _build_hitl_graph(policy_store: YAMLPolicyStore) -> Any:
    """
    Minimal graph: govern → conditional_edges → END.
    No real DB, no HITLManager. Uses MemorySaver for HITL state.
    Sufficient to test interrupt() pause/resume behavior.
    """
    engine = GovernanceEngine(policy_store, _NoopAuditLogger())
    govern = make_governance_node(engine, hitl_manager=None)

    graph = StateGraph(GuardianState)
    graph.add_node("govern", govern)
    graph.set_entry_point("govern")
    graph.add_conditional_edges(
        "govern",
        route_by_policy,
        {
            "execute": END,
            "blocked": END,
            "await_human": END,
        },
    )
    return graph.compile(checkpointer=MemorySaver())


def _delete_policy_rules_yaml(tmp_path):
    """Write test YAML rules to temp dir."""
    rules_dir = tmp_path / "policies"
    rules_dir.mkdir()
    (rules_dir / "rules.yaml").write_text("""\
version: "1.0"
rules:
  - name: review_file_deletion
    priority: 1
    condition:
      tool_name: delete_file
    action: NEEDS_HUMAN
    reason: "File deletion requires human approval"

  - name: allow_read_operations
    priority: 10
    condition:
      tool_name_in: ["read_file", "search_docs"]
    action: APPROVE
    reason: "Read operations always permitted"
""")
    return str(rules_dir)


def _base_state(task_id: str = "hitl-test") -> dict:
    return {
        "task_id": task_id,
        "task_description": "test",
        "tenant_id": "tenant-test",
        "risk_level": "MED",
        "triage_result": {},
        "research_context": [],
        "planned_actions": [{"tool_name": "delete_file", "kwargs": {"path": "/x.pdf"}}],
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


# ── Test 1: Workflow pauses on HITL request ───────────────────────────────────

@pytest.mark.asyncio
async def test_workflow_pauses_on_hitl_request(tmp_path):
    """
    delete_file triggers NEEDS_HUMAN → interrupt() → graph pauses.
    graph.ainvoke() returns early (graph not finished).
    graph.aget_state().next is non-empty (still has pending nodes).
    """
    policy_store = YAMLPolicyStore(_delete_policy_rules_yaml(tmp_path))
    graph = _build_hitl_graph(policy_store)

    task_id = "hitl-pause-001"
    config = {"configurable": {"thread_id": task_id}}

    result = await graph.ainvoke(_base_state(task_id), config)

    # Graph is paused — check state has pending next steps
    graph_state = await graph.aget_state(config)

    assert graph_state.next, (
        "graph.next must be non-empty when interrupted. "
        "If empty, graph completed without pausing — interrupt() not triggered."
    )

    # final_response should NOT be set (validation_node never ran)
    assert not result.get("final_response"), (
        "final_response must be empty: graph paused before completion."
    )

    # No error (pause ≠ error)
    assert result.get("error") is None or "HITL-STUB" not in str(result.get("error", "")), \
        "Pause should not produce an error state."


# ── Test 2: Workflow resumes and completes after approval ─────────────────────

@pytest.mark.asyncio
async def test_workflow_resumes_after_approval(tmp_path):
    """
    After pause: Command(resume={"decision": "approved"}) resumes graph.
    governance_node returns APPROVED → route_by_policy → "execute" → END.
    Final policy_decisions contains the human's APPROVED decision.
    """
    policy_store = YAMLPolicyStore(_delete_policy_rules_yaml(tmp_path))
    graph = _build_hitl_graph(policy_store)

    task_id = "hitl-resume-approve-001"
    config = {"configurable": {"thread_id": task_id}}

    # Step 1: pause
    await graph.ainvoke(_base_state(task_id), config)
    state = await graph.aget_state(config)
    assert state.next, "Must be paused before resume test is meaningful."

    # Step 2: resume with approval
    result = await graph.ainvoke(
        Command(resume={"decision": "approved"}),
        config=config,
    )

    # Graph must now be complete
    final_state = await graph.aget_state(config)
    assert not final_state.next, (
        "graph.next must be empty after approved resume — graph should complete."
    )

    # policy_decisions must contain human's decision
    decisions = result.get("policy_decisions", [])
    human_decisions = [d for d in decisions if d.get("decision") in ("APPROVED", "approved")]
    assert human_decisions, (
        f"Expected at least one APPROVED decision after human resume. "
        f"Got: {decisions}"
    )

    # human_decision field must be set
    assert result.get("human_decision", "").upper() == "APPROVED", (
        f"human_decision must be 'APPROVED'. Got: {result.get('human_decision')}"
    )

    # awaiting_human must be cleared
    assert not result.get("awaiting_human"), (
        "awaiting_human must be False after resume."
    )


# ── Test 3: Workflow cancelled after rejection ────────────────────────────────

@pytest.mark.asyncio
async def test_workflow_cancels_after_rejection(tmp_path):
    """
    After pause: Command(resume={"decision": "rejected"}) cancels workflow.
    governance_node returns REJECTED → route_by_policy → "blocked" → END.
    blocked_actions contains the rejected action.
    """
    policy_store = YAMLPolicyStore(_delete_policy_rules_yaml(tmp_path))
    graph = _build_hitl_graph(policy_store)

    task_id = "hitl-reject-001"
    config = {"configurable": {"thread_id": task_id}}

    # Step 1: pause
    await graph.ainvoke(_base_state(task_id), config)
    state = await graph.aget_state(config)
    assert state.next, "Must be paused before rejection test."

    # Step 2: resume with rejection
    result = await graph.ainvoke(
        Command(resume={"decision": "rejected"}),
        config=config,
    )

    # policy_decisions must contain REJECTED
    decisions = result.get("policy_decisions", [])
    rejected = [d for d in decisions if d.get("decision") in ("REJECTED", "rejected")]
    assert rejected, (
        f"Expected REJECTED in policy_decisions. Got: {decisions}"
    )

    # human_decision must be REJECTED
    assert result.get("human_decision", "").upper() == "REJECTED", (
        f"human_decision must be 'REJECTED'. Got: {result.get('human_decision')}"
    )

    # blocked_actions must contain the rejected action
    assert result.get("blocked_actions"), (
        "blocked_actions must be non-empty after rejection."
    )
    assert result["blocked_actions"][0].get("tool_name") == "delete_file"

    # error field should describe the rejection
    assert result.get("error"), "error field must be set when action is rejected."


# ── Test 4: HITL expires after timeout — Session 8 ───────────────────────────

@pytest.mark.asyncio
async def test_hitl_expires_after_timeout():
    """
    ReconciliationJob._expire_stale_approvals():
      Finds PENDING approvals past expires_at.
      Marks EXPIRED, marks task FAILED, logs HITL_EXPIRED.

    Mock pool: conn.fetch returns one expired row.
    graph=None: checkpoint termination skipped (would need live graph).
    Verifies: audit HITL_EXPIRED logged, execute called for UPDATE tasks.
    """
    from unittest.mock import AsyncMock, MagicMock
    from app.hitl.reconciliation import ReconciliationJob

    fake_audit = AsyncMock()
    fake_audit.log_event = AsyncMock()

    mock_conn = AsyncMock()
    # run_once() calls conn.fetch exactly twice:
    #   call 1 (_expire_stale_approvals): return the expired approval row
    #   call 2 (_recover_orphaned_workflows): return [] — no orphans in this test
    # AsyncMock(side_effect=[...]) pops one value per await — the correct API
    # for per-call returns. The closure + nonlocal approach fails because
    # assigning a plain coroutine to an AsyncMock attribute bypasses side_effect.
    mock_conn.fetch = AsyncMock(side_effect=[
        [{"token": "expired-tok-abc", "task_id": "task-exp-001", "action_json": "{}"}],
        [],
    ])
    mock_conn.fetchval = AsyncMock(return_value="expired-tok-abc")
    mock_conn.execute = AsyncMock(return_value=None)

    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=mock_conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = MagicMock()
    pool.acquire = MagicMock(return_value=cm)

    job = ReconciliationJob(pool=pool, audit_logger=fake_audit, graph=None)
    counts = await job.run_once()

    assert counts["expired"] == 1, f"Expected 1 expired, got {counts}"

    # Audit must record HITL_EXPIRED
    assert fake_audit.log_event.called, "log_event must be called for expiry"
    call = fake_audit.log_event.call_args
    event_type = call.kwargs.get("event_type") or (call.args[1] if len(call.args) > 1 else "")
    assert event_type == "HITL_EXPIRED", f"Expected HITL_EXPIRED, got {event_type!r}"

    # UPDATE tasks must have been called
    assert mock_conn.execute.called, "UPDATE tasks (status=FAILED) must be called"


# ── Test 5: Reconciliation cleans orphaned workflows — Session 8 ──────────────

@pytest.mark.asyncio
async def test_reconciliation_cleans_orphaned_workflows():
    """
    ReconciliationJob._recover_orphaned_workflows():
      Finds tasks WHERE status=RUNNING AND created_at < NOW() - threshold.
      Marks FAILED. Logs ACTION_FAILED.

    Mock pool returns one orphaned task row.
    Verifies: execute called (UPDATE tasks), audit ACTION_FAILED logged.
    """
    from unittest.mock import AsyncMock, MagicMock
    from app.hitl.reconciliation import ReconciliationJob

    fake_audit = AsyncMock()
    fake_audit.log_event = AsyncMock()

    mock_conn = AsyncMock()
    # call 1 (_expire_stale_approvals): [] — no expired approvals
    # call 2 (_recover_orphaned_workflows): one orphaned task row
    mock_conn.fetch = AsyncMock(side_effect=[
        [],
        [{"id": "task-orphan-001"}],
    ])
    mock_conn.fetchval = AsyncMock(return_value=None)
    mock_conn.execute = AsyncMock(return_value=None)

    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=mock_conn)
    cm.__aexit__ = AsyncMock(return_value=False)
    pool = MagicMock()
    pool.acquire = MagicMock(return_value=cm)

    job = ReconciliationJob(pool=pool, audit_logger=fake_audit, graph=None, orphan_threshold_hours=1)
    counts = await job.run_once()

    assert counts["orphans"] == 1, f"Expected 1 orphan, got {counts}"

    # Audit must record ACTION_FAILED
    assert fake_audit.log_event.called, "log_event must be called for orphan"
    call = fake_audit.log_event.call_args
    event_type = call.kwargs.get("event_type") or (call.args[1] if len(call.args) > 1 else "")
    assert event_type == "ACTION_FAILED", f"Expected ACTION_FAILED, got {event_type!r}"

    # UPDATE tasks must have been called
    assert mock_conn.execute.called, "UPDATE tasks (status=FAILED) must be called"