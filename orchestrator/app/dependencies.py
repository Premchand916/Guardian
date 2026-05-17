from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.router.llm_router import LLMRouter
    from app.rag.tenant_rag import TenantRAG
    from app.governance.engine import GovernanceEngine

_router: "LLMRouter | None" = None
_tenant_rag: "TenantRAG | None" = None
_governance: "GovernanceEngine | None" = None


def init_dependencies(
    router: "LLMRouter",
    tenant_rag: "TenantRAG",
    governance: "GovernanceEngine",
) -> None:
    global _router, _tenant_rag, _governance
    _router = router
    _tenant_rag = tenant_rag
    _governance = governance


def get_router() -> "LLMRouter":
    if _router is None:
        raise RuntimeError("Dependencies not initialized — call init_dependencies() in lifespan")
    return _router


def get_tenant_rag() -> "TenantRAG":
    if _tenant_rag is None:
        raise RuntimeError("Dependencies not initialized")
    return _tenant_rag


def get_governance() -> "GovernanceEngine":
    if _governance is None:
        raise RuntimeError("Dependencies not initialized")
    return _governance