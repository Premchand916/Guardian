# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Architecture

GUARDIAN is a two-service system that gates agentic tool calls through a governance layer.

- **gateway** (Java 21 / Spring Boot 3.5, WebFlux reactive) — public edge on `:8080`. Stateless JWT auth (HS256, no `ThreadLocal`/session repo — `NoOpServerSecurityContextRepository`), RBAC (`ADMIN`/`OPERATOR`/`VIEWER`), Bucket4j in-process rate limiting keyed by SHA-256 of the bearer token (fallback to remote IP). Forwards `/api/v1/tasks*` to the orchestrator.
- **orchestrator** (Python 3.11 / FastAPI / LangGraph) — internal on `:8000` (mapped to `:8001` on host). Runs the agent graph and policy engine.

The graph in [orchestrator/app/graph/guardian_graph.py](orchestrator/app/graph/guardian_graph.py) is the spine:

```
triage → research → plan → govern → { execute → validate → END | blocked → END | await_human → END }
```

`govern` routes via the **last** entry in `policy_decisions`. `route_from_govern` defaults to `blocked` if no decisions are recorded — this enforces default-deny at the routing layer as well as inside the policy store.

### State invariants ([orchestrator/app/graph/state.py](orchestrator/app/graph/state.py))

`GuardianState` is a `TypedDict`. Three fields use `operator.add` as a reducer and **must** be lists, never `None`: `action_results`, `policy_decisions`, `action_history`. Always seed them via `initial_state(...)`. When returning a `GuardianState` from the API, run it through `ensure_reducer_lists` so JSON serializes `[]` rather than `null`. New nodes appending to these fields should return a list (e.g. `{"policy_decisions": [decision]}`); LangGraph concatenates, it does not overwrite.

### Governance ([orchestrator/app/governance/policy_store.py](orchestrator/app/governance/policy_store.py))

`YAMLPolicyStore` loads every `*.yaml` under `orchestrator/policies/`, sorts rules by `priority` (lower = earlier), validates the schema at load time (raises `ValueError`), and returns the first match. No match → `default_deny` BLOCK. `NEEDS_HUMAN` decisions generate a 64-char hex `approval_token` via `secrets.token_hex(32)`.

Supported condition keys: `tool_name`, `tool_name_in`, `check: kwargs.to_domain_not_in` (with `values`), `state_check: previous_output_contains` (with `pattern`, regex over `action_results`), `state_check: sequential_writes_on_same_resource` (with `threshold`, scans `action_history` for `WRITE_TOOLS`). Valid actions: `APPROVE` | `BLOCK` | `NEEDS_HUMAN`.

The `govern` node in the graph currently uses [governance_stub.py](orchestrator/app/graph/nodes/governance_stub.py), **not** `YAMLPolicyStore` — wiring them together is a future session. The stub's behavior is controlled by the `GOVERN_STUB_MODE` env var (`approve` | `block` | `hitl` | `auto`, default `auto` — auto classifies by tool name).

### "Session N" markers

Many files note `Session N replaces this` — that's the roadmap. Triage/research/action/validation agents and the resume endpoint are intentional stubs. Don't replace them as cleanup; replace them when implementing that session.

## Common commands

### Whole stack (docker-compose)

```bash
cp .env.example .env                          # required: postgres password, JWT secret
docker compose up -d                          # postgres, redis, qdrant, gateway:8080, orchestrator:8001
docker compose logs -f orchestrator           # tail one service
docker compose down -v                        # nuke volumes (postgres_data, qdrant_data)
```

The orchestrator Dockerfile runs `pytest tests/ -x -q` during the image build (line 17). The build does **not** fail on test failure (`|| true`) but the output appears in `docker compose build` logs.

### Orchestrator (Python)

```bash
cd orchestrator
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000     # dev server

pytest tests/ -v                              # graph flow tests
pytest evals/ -v                              # policy store eval suite
pytest tests/test_graph_flow.py::test_blocked_node_sets_final_response -v   # single test
GOVERN_STUB_MODE=block pytest tests/ -v       # exercise alternate routing paths
```

Tests must be run from `orchestrator/` so `PYTHONPATH=.` resolves `app.*` imports. `tests/conftest.py` does this for pytest; ad-hoc scripts need `PYTHONPATH=orchestrator`.

### Gateway (Java)

```bash
cd gateway
./mvnw spring-boot:run                        # dev server on :8080 (dev profile via SPRING_PROFILES_ACTIVE=dev)
./mvnw test                                   # full test suite
./mvnw -Dtest=GatewayApplicationTests test    # single test class
./mvnw package -DskipTests                    # build jar (target/gateway-0.0.1-SNAPSHOT.jar)
```

### Dev JWT (only when `dev` profile is active)

```bash
curl "http://localhost:8080/dev/token?role=ADMIN&tenantId=tenant-1"
# returns { token, role, tenantId, usage } — use the token as `Authorization: Bearer <token>`
```

`/dev/**` and `/actuator/**` are the only unauthenticated paths. The `DevTokenController` is `@Profile("dev")` — it does not exist in prod builds.

## Things that bite

- **Don't mock the reducer-backed list fields with `None`** in tests or fixtures. `operator.add` will raise. Use `[]`.
- **Don't add an `APPROVE` rule for `send_email`** without considering the existing `block_confidential_forwarding` rule — it relies on default-deny catching internal email so that `previous_output_contains` runs against `action_results` in priority order. The `test_allows_internal_email` eval explicitly documents this.
- **JWT secret must be ≥ 32 bytes** (HS256 via `Keys.hmacShaKeyFor`). The default in `application.yml` is padded for that reason; shorter secrets throw at startup.
- **`policy_decisions` is appended, not replaced.** A node returning `{"policy_decisions": [...]}` concatenates onto prior decisions across the whole run. The conditional edge reads `decisions[-1]`.
