import asyncio
from contextlib import asynccontextmanager

import httpx
import redis.asyncio as redis_async
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from app.config import settings
from app.graph.guardian_graph import guardian_graph
from app.graph.state import ensure_reducer_lists, initial_state
from app.models.task import OrchestrationRequest, OrchestrationResponse, ResumeRequest


# ── Lifespan (replaces deprecated @app.on_event) ──────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup checks
    print("GUARDIAN Orchestrator starting...")
    yield
    # Shutdown
    print("GUARDIAN Orchestrator stopping...")


app = FastAPI(title="GUARDIAN Orchestrator", version="1.1.0", lifespan=lifespan)


# ── Health ─────────────────────────────────────────────────────────────────────

async def _check_postgres() -> bool:
    if not settings.postgres_url:
        return False
    try:
        import asyncpg

        dsn = settings.postgres_url.replace("postgresql+asyncpg://", "postgresql://", 1)
        conn = await asyncpg.connect(dsn, timeout=2)
        await conn.close()
        return True
    except Exception:
        return False


async def _check_redis() -> bool:
    if not settings.redis_url:
        return False
    try:
        client = redis_async.from_url(settings.redis_url, socket_connect_timeout=2)
        await client.ping()
        await client.aclose()
        return True
    except Exception:
        return False


async def _check_qdrant() -> bool:
    if not settings.qdrant_url:
        return False
    try:
        async with httpx.AsyncClient(timeout=2) as client:
            resp = await client.get(f"{settings.qdrant_url}/healthz")
            return resp.status_code == 200
    except Exception:
        return False


@app.get("/health")
async def health():
    pg, rd, qd = await asyncio.gather(
        _check_postgres(),
        _check_redis(),
        _check_qdrant(),
    )
    all_ok = pg and rd and qd
    return JSONResponse(
        status_code=200 if all_ok else 503,
        content={
            "status": "ok" if all_ok else "degraded",
            "dependencies": {
                "postgres": "up" if pg else "down",
                "redis": "up" if rd else "down",
                "qdrant": "up" if qd else "down",
            },
        },
    )


# ── Orchestrate ────────────────────────────────────────────────────────────────

@app.post("/orchestrate", response_model=OrchestrationResponse)
async def orchestrate(req: OrchestrationRequest):
    state = initial_state(
        task_id=req.task_id,
        description=req.description,
        tenant_id=req.tenant_id,
    )

    config = {"configurable": {"thread_id": req.task_id}}

    try:
        result = await asyncio.to_thread(
            guardian_graph.invoke, state, config
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    normalized = ensure_reducer_lists(dict(result))

    return OrchestrationResponse(
        task_id=req.task_id,
        status="completed",
        state=normalized,
    )


# ── Resume (HITL) ──────────────────────────────────────────────────────────────

@app.post("/resume/{task_id}")
async def resume(task_id: str, req: ResumeRequest):
    """
    Session 7 will implement real resume logic (LangGraph Command + PostgresSaver).
    Session 3: stub that returns 202.
    """
    return JSONResponse(
        status_code=202,
        content={
            "task_id": task_id,
            "decision": req.decision,
            "status": "resume_not_yet_implemented",
        },
    )
def initial_state(task_id: str, description: str, tenant_id: str) -> GuardianState:
    return GuardianState(
        task_id=task_id,
        task_description=description,
        tenant_id=tenant_id,
        risk_level="",
        triage_result={},
        research_context=[],
        planned_actions=[],
        action_results=[],
        policy_decisions=[],
        blocked_actions=[],
        pending_approvals=[],
        action_history=[],       # added in v1.1
        awaiting_human=False,
        human_decision=None,
        approval_token="",
        final_response="",
        error=None,
    )