from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import psycopg
from fastapi import FastAPI, HTTPException, Request
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from redis.asyncio import Redis

from app.dependencies import init_dependencies
from app.governance.audit_logger import ImmutableAuditLogger
from app.governance.engine import get_engine, init_engine
from app.governance.policy_store import YAMLPolicyStore
from app.governance.sanitizer import ContentSanitizer
from app.graph import ensure_reducer_lists, initial_state
from app.graph.guardian_graph import build_guardian_graph
from app.hitl.manager import get_hitl_manager, init_hitl_manager
from app.models.task import OrchestrationRequest, ResumeRequest
from app.rag.hybrid_retriever import HybridRetriever
from app.rag.tenant_rag import TenantRAG
from app.router.llm_router import LLMRouter

try:
    from langfuse.callback import CallbackHandler as _LangfuseCallbackHandler
except ImportError:
    _LangfuseCallbackHandler = None


def _project_root() -> Path:
    return Path(__file__).resolve().parents[1]


async def _run_migrations(pool: asyncpg.Pool) -> None:
    migrations_dir = _project_root() / "migrations"
    async with pool.acquire() as conn:
        for migration_path in sorted(migrations_dir.glob("*.sql")):
            await conn.execute(migration_path.read_text())


async def _fetch_task(conn: asyncpg.Connection, task_id: str) -> asyncpg.Record | None:
    return await conn.fetchrow(
        """
        SELECT id::text AS id, task_description, tenant_id, risk_level, status, created_at, completed_at
        FROM tasks
        WHERE id::text = $1
        """,
        task_id,
    )


async def _update_task_status(
    conn: asyncpg.Connection,
    task_id: str,
    status: str,
    risk_level: str | None = None,
) -> None:
    await conn.execute(
        """
        UPDATE tasks
        SET status = $2::varchar,
            risk_level = COALESCE($3, risk_level),
            completed_at = CASE WHEN $2::varchar IN ('DONE', 'BLOCKED', 'FAILED') THEN NOW() ELSE NULL END
        WHERE id::text = $1
        """,
        task_id,
        status,
        risk_level,
    )


def _build_langfuse_callback(task_id: str, tenant_id: str) -> Any | None:
    """
    Construct a per-task Langfuse CallbackHandler if the package is installed
    and credentials are configured. Returns None otherwise — callers must
    tolerate a missing handler.
    """
    if _LangfuseCallbackHandler is None:
        return None
    if not (os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")):
        return None
    try:
        return _LangfuseCallbackHandler(
            trace_id=task_id,
            session_id=tenant_id,
            user_id=tenant_id,
            metadata={"service": "guardian-orchestrator"},
        )
    except Exception:
        # Never let observability block the request path.
        return None


def _status_from_result(result: dict[str, Any], paused: bool) -> str:
    if paused or result.get("awaiting_human"):
        return "AWAITING_HUMAN"
    if result.get("blocked_actions") or result.get("human_decision") == "REJECTED":
        return "BLOCKED"
    if result.get("error"):
        return "FAILED"
    return "DONE"


async def _graph_state_payload(graph: Any, task_id: str) -> dict[str, Any]:
    config = {"configurable": {"thread_id": task_id}}
    state = await graph.aget_state(config)
    values = ensure_reducer_lists(state.values or {})
    return {
        "values": values,
        "next": list(state.next or []),
    }


@asynccontextmanager
async def lifespan(app: FastAPI):
    postgres_url = os.getenv("POSTGRES_URL", "postgresql://guardian:password@localhost:5432/guardian")
    policy_dir = os.getenv("POLICY_DIR", str(_project_root() / "policies"))
    hitl_timeout = int(os.getenv("HITL_TIMEOUT_HOURS", "24"))

    pool = await asyncpg.create_pool(postgres_url, min_size=2, max_size=10)
    await _run_migrations(pool)

    policy_store = YAMLPolicyStore(policy_dir)
    audit_logger = ImmutableAuditLogger(pool)
    init_engine(policy_store, audit_logger)
    init_hitl_manager(pool, hitl_timeout_hours=hitl_timeout)

    psycopg_conn = await psycopg.AsyncConnection.connect(postgres_url, autocommit=True)
    checkpointer = AsyncPostgresSaver(psycopg_conn)
    await checkpointer.setup()

    graph = build_guardian_graph(
        policy_store=policy_store,
        audit_logger=audit_logger,
        hitl_manager=get_hitl_manager(),
        checkpointer=checkpointer,
    )

    retriever = HybridRetriever(qdrant_url=os.getenv("QDRANT_URL", "http://qdrant:6333"))
    tenant_rag = TenantRAG(retriever=retriever, sanitizer=ContentSanitizer())
    init_dependencies(
        router=LLMRouter(),
        tenant_rag=tenant_rag,
        governance=get_engine(),
    )

    app.state.tenant_rag = tenant_rag
    app.state.pool = pool
    app.state.graph = graph
    app.state.checkpointer = checkpointer
    app.state.postgres_url = postgres_url
    yield

    await pool.close()
    await psycopg_conn.close()


app = FastAPI(title="Guardian Orchestrator", lifespan=lifespan)


@app.get("/health")
async def health(request: Request) -> dict[str, Any]:
    deps = {"postgres": "down", "redis": "down", "qdrant": "down"}

    try:
        async with request.app.state.pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
        deps["postgres"] = "up"
    except Exception:
        pass

    redis_url = os.getenv("REDIS_URL", "")
    if redis_url:
        try:
            redis = Redis.from_url(redis_url)
            await redis.ping()
            await redis.aclose()
            deps["redis"] = "up"
        except Exception:
            pass

    qdrant_url = os.getenv("QDRANT_URL", "")
    if qdrant_url:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                response = await client.get(f"{qdrant_url.rstrip('/')}/")
                if response.status_code < 500:
                    deps["qdrant"] = "up"
        except Exception:
            pass

    status = "ok" if all(value == "up" for value in deps.values()) else "degraded"
    return {"status": status, "dependencies": deps}


@app.post("/tasks")
async def create_task(payload: OrchestrationRequest, request: Request) -> dict[str, Any]:
    graph = request.app.state.graph
    task_id = payload.task_id
    config: dict[str, Any] = {"configurable": {"thread_id": task_id}}

    handler = _build_langfuse_callback(task_id, payload.tenant_id)
    if handler is not None:
        config["callbacks"] = [handler]

    async with request.app.state.pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO tasks (id, task_description, tenant_id, risk_level, status)
            VALUES ($1::uuid, $2, $3, 'MED', 'RUNNING')
            ON CONFLICT (id) DO UPDATE SET
                task_description = EXCLUDED.task_description,
                tenant_id = EXCLUDED.tenant_id,
                status = 'RUNNING',
                completed_at = NULL
            """,
            task_id,
            payload.description,
            payload.tenant_id,
        )

    result = await graph.ainvoke(
        initial_state(task_id, payload.description, payload.tenant_id),
        config=config,
    )
    graph_state = await graph.aget_state(config)
    values = ensure_reducer_lists(result)
    paused = bool(graph_state.next)
    status = _status_from_result(values, paused)
    risk_level = values.get("risk_level")

    async with request.app.state.pool.acquire() as conn:
        await _update_task_status(conn, task_id, status, risk_level)

    return {
        "task_id": task_id,
        "status": status,
        "state": values,
    }


@app.get("/tasks/{task_id}")
async def get_task(task_id: str, request: Request) -> dict[str, Any]:
    async with request.app.state.pool.acquire() as conn:
        row = await _fetch_task(conn, task_id)

    if row is None:
        raise HTTPException(status_code=404, detail=f"Task '{task_id}' not found.")

    state = await _graph_state_payload(request.app.state.graph, task_id)
    pending = get_hitl_manager()
    pending_record = await pending.get_pending(task_id) if pending is not None else None

    return {
        "task_id": row["id"],
        "status": row["status"],
        "risk_level": row["risk_level"],
        "tenant_id": row["tenant_id"],
        "description": row["task_description"],
        "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        "completed_at": row["completed_at"].isoformat() if row["completed_at"] else None,
        "state": state["values"],
        "next": state["next"],
        "pending_approval": pending_record,
    }


@app.post("/resume/{task_id}")
async def resume_task(task_id: str, body: ResumeRequest, request: Request) -> dict[str, Any]:
    hitl = get_hitl_manager()
    if hitl is None:
        raise HTTPException(status_code=503, detail="HITLManager not initialized.")

    pending = await hitl.get_pending(task_id)
    if pending is None:
        raise HTTPException(status_code=404, detail=f"No pending approval found for task '{task_id}'.")

    token = pending["token"]
    if body.token and body.token != token:
        raise HTTPException(status_code=400, detail="Approval token does not match pending request.")

    try:
        resolved_task_id = await hitl.process_decision(token, body.decision)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if resolved_task_id != task_id:
        raise HTTPException(status_code=400, detail="Approval token does not match requested task.")

    graph = request.app.state.graph
    config: dict[str, Any] = {"configurable": {"thread_id": task_id}}

    handler = _build_langfuse_callback(task_id, pending.get("tenant_id", ""))
    if handler is not None:
        config["callbacks"] = [handler]

    result = await graph.ainvoke(Command(resume={"decision": body.decision}), config=config)
    graph_state = await graph.aget_state(config)
    values = ensure_reducer_lists(result)
    status = _status_from_result(values, bool(graph_state.next))

    async with request.app.state.pool.acquire() as conn:
        await _update_task_status(conn, task_id, status, values.get("risk_level"))

    return {
        "task_id": task_id,
        "status": status,
        "state": values,
    }
