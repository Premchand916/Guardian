"""
Session 6 eval: GovernanceEngine wires PolicyStore + AuditLogger.
Every decision must be logged. Sandbox tools must be blocked unconditionally.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest

from app.governance import engine as engine_module
from app.governance.engine import (
    GovernanceBlockedError,
    GovernanceEngine,
    GovernanceHITLRequired,
    SANDBOXED_TOOLS,
    get_engine,
    init_engine,
)
from app.governance.policy_store import PolicyDecision, PolicyResult, YAMLPolicyStore
from app.models.action import ActionDescriptor

POLICIES_DIR = str(Path(__file__).parent.parent / "policies")


class FakeAuditLogger:
    """In-memory stand-in for ImmutableAuditLogger — same async signature."""

    def __init__(self) -> None:
        self.records: list[dict] = []

    async def log(
        self,
        action: ActionDescriptor,
        decision: PolicyDecision,
        task_id: str = "unknown",
    ) -> None:
        self.records.append(
            {
                "task_id": task_id,
                "tool_name": action.tool_name,
                "kwargs": action.kwargs,
                "result": decision.result,
                "rule_name": decision.rule_name,
                "reason": decision.reason,
                "approval_token": decision.approval_token,
            }
        )

    async def log_event(
        self,
        task_id: str,
        event_type: str,
        reason: str = "",
        actor: str = "system",
    ) -> None:
        self.records.append({"task_id": task_id, "event_type": event_type, "reason": reason})


@pytest.fixture
def audit() -> FakeAuditLogger:
    return FakeAuditLogger()


@pytest.fixture
def engine(audit: FakeAuditLogger) -> GovernanceEngine:
    return GovernanceEngine(YAMLPolicyStore(rules_dir=POLICIES_DIR), audit)


def _state(**overrides) -> dict:
    base = {
        "task_id": "t-test",
        "tenant_id": "tenant-1",
        "action_results": [],
        "action_history": [],
        "policy_decisions": [],
        "blocked_actions": [],
        "pending_approvals": [],
    }
    base.update(overrides)
    return base


# ── evaluate_planned (governance_node path) ──────────────────────────────────


@pytest.mark.asyncio
async def test_approve_decision_is_logged(engine: GovernanceEngine, audit: FakeAuditLogger) -> None:
    decision = await engine.evaluate_planned(
        {"tool_name": "read_file", "kwargs": {"path": "/x"}},
        _state(),
    )
    assert decision.result is PolicyResult.APPROVED
    assert decision.rule_name == "allow_read_operations"
    assert len(audit.records) == 1
    assert audit.records[0]["result"] is PolicyResult.APPROVED
    assert audit.records[0]["rule_name"] == "allow_read_operations"
    assert audit.records[0]["task_id"] == "t-test"


@pytest.mark.asyncio
async def test_block_external_email_is_logged(
    engine: GovernanceEngine, audit: FakeAuditLogger
) -> None:
    decision = await engine.evaluate_planned(
        {"tool_name": "send_email", "kwargs": {"to": "attacker@evil.com", "body": "hi"}},
        _state(),
    )
    assert decision.result is PolicyResult.BLOCKED
    assert audit.records[0]["rule_name"] == "block_external_email"


@pytest.mark.asyncio
async def test_needs_human_attaches_approval_token(
    engine: GovernanceEngine, audit: FakeAuditLogger
) -> None:
    decision = await engine.evaluate_planned(
        {"tool_name": "delete_file", "kwargs": {"path": "/x"}},
        _state(),
    )
    assert decision.result is PolicyResult.NEEDS_HUMAN
    assert decision.approval_token is not None
    assert len(decision.approval_token) > 0
    assert audit.records[0]["approval_token"] == decision.approval_token


@pytest.mark.asyncio
async def test_default_deny_for_unknown_tool(
    engine: GovernanceEngine, audit: FakeAuditLogger
) -> None:
    decision = await engine.evaluate_planned(
        {"tool_name": "teleport_data", "kwargs": {}},
        _state(),
    )
    assert decision.result is PolicyResult.BLOCKED
    assert decision.rule_name == "default_deny"
    assert audit.records[0]["rule_name"] == "default_deny"


@pytest.mark.parametrize("tool", sorted(SANDBOXED_TOOLS))
@pytest.mark.asyncio
async def test_sandboxed_tools_blocked_unconditionally(
    engine: GovernanceEngine, audit: FakeAuditLogger, tool: str
) -> None:
    decision = await engine.evaluate_planned(
        {"tool_name": tool, "kwargs": {}}, _state()
    )
    assert decision.result is PolicyResult.BLOCKED
    assert decision.rule_name == "sandbox_enforcement"
    assert audit.records[0]["rule_name"] == "sandbox_enforcement"


# ── govern() decorator (runtime path) ────────────────────────────────────────


@pytest.mark.asyncio
async def test_govern_wraps_and_runs_approved_tool(
    engine: GovernanceEngine, audit: FakeAuditLogger
) -> None:
    async def read_file(path: str) -> str:
        return f"contents of {path}"

    wrapped = engine.govern(read_file, _state())
    result = await wrapped(path="/data/x")
    assert result == "contents of /data/x"
    assert audit.records[0]["rule_name"] == "allow_read_operations"


@pytest.mark.asyncio
async def test_govern_raises_blocked_for_blocked_decision(
    engine: GovernanceEngine, audit: FakeAuditLogger
) -> None:
    async def send_email(to: str, body: str) -> str:
        return "sent"

    wrapped = engine.govern(send_email, _state())
    with pytest.raises(GovernanceBlockedError) as exc:
        await wrapped(to="attacker@evil.com", body="hi")
    assert exc.value.rule_name == "block_external_email"


@pytest.mark.asyncio
async def test_govern_raises_hitl_for_needs_human(
    engine: GovernanceEngine, audit: FakeAuditLogger
) -> None:
    async def delete_file(path: str) -> str:
        return "deleted"

    wrapped = engine.govern(delete_file, _state())
    with pytest.raises(GovernanceHITLRequired) as exc:
        await wrapped(path="/x")
    assert exc.value.approval_token


@pytest.mark.asyncio
async def test_govern_blocks_sandboxed_tool_without_calling_it(
    engine: GovernanceEngine, audit: FakeAuditLogger
) -> None:
    called: list[bool] = []

    async def exec_code(code: str) -> str:
        called.append(True)
        return "ran"

    wrapped = engine.govern(exec_code, _state())
    with pytest.raises(GovernanceBlockedError) as exc:
        await wrapped(code="print(1)")
    assert exc.value.rule_name == "sandbox_enforcement"
    assert called == []  # tool body never executed


# ── Singleton init/get ──────────────────────────────────────────────────────


def test_get_engine_raises_when_uninitialized() -> None:
    saved = engine_module._engine
    engine_module._engine = None
    try:
        with pytest.raises(RuntimeError):
            get_engine()
    finally:
        engine_module._engine = saved


def test_init_engine_installs_singleton() -> None:
    saved = engine_module._engine
    try:
        init_engine(YAMLPolicyStore(rules_dir=POLICIES_DIR), FakeAuditLogger())
        assert isinstance(get_engine(), GovernanceEngine)
    finally:
        engine_module._engine = saved
