
markdown# GUARDIAN: Enterprise AI Agent Governance Platform

> The missing infrastructure layer that turns AI agent pilots into production deployments.

[![Build Status](https://github.com/Premchand916/guardian/workflows/CI/badge.svg)](https://github.com/Premchand916/guardian/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

## The Problem

**88% of enterprise AI agents never reach production.** The #1 blocker: no governance.

Companies deploy AI agents that can email customers, delete files, update databases — but have no way to enforce what they're *allowed* to do. Observability tools like Langfuse record what happened. GUARDIAN **prevents** what shouldn't happen.

## What GUARDIAN Does

GUARDIAN enforces policy at runtime by **intercepting every agent action before execution**:
Agent wants to: send_email(to="external@competitor.com")
↓
[GOVERNANCE ENGINE INTERCEPTS]
↓
YAML Policy: "Block external email"
↓
ACTION BLOCKED
↓
Audit log: violation recorded

## Key Features

- ✅ **Runtime Policy Enforcement** — YAML-driven rules, no code execution
- ✅ **Human-in-the-Loop** — Pause workflows for approval, resume with zero state loss
- ✅ **Adversarial Defense** — Blocks code injection, prompt injection, action splitting
- ✅ **Immutable Audit** — Tamper-proof logs for compliance (SOC2, GDPR)
- ✅ **Multi-Tenant RAG** — Tenant-isolated knowledge with content sanitization
- ✅ **Cost Optimization** — LLM routing: 73% cost reduction vs GPT-4-only
- ✅ **Enterprise Integration** — Spring Boot gateway for Java infrastructure

## Architecture
┌──────────────────────────────────────────────────────────┐
│  Spring Boot Gateway (Java 21)                            │
│  JWT Auth • RBAC • Rate Limiting                          │
└─────────────────┬────────────────────────────────────────┘
│
┌─────────────────▼────────────────────────────────────────┐
│  FastAPI Orchestrator (Python)                            │
│                                                            │
│  ┌──────────────────────────────────────────────────┐   │
│  │  LangGraph StateGraph                              │   │
│  │  Triage → Research → Plan → [GOVERN] → Execute    │   │
│  └──────────────────────────────────────────────────┘   │
│                                                            │
│  ┌──────────────────────────────────────────────────┐   │
│  │  Governance Engine (YAML Policy DSL)              │   │
│  │  • Approve • Block • NEEDS_HUMAN                   │   │
│  │  • Full state context evaluation                   │   │
│  └──────────────────────────────────────────────────┘   │
│                                                            │
│  ┌──────────────────────────────────────────────────┐   │
│  │  Security Layer                                    │   │
│  │  • Code execution sandbox                          │   │
│  │  • Prompt injection sanitization                   │   │
│  │  • Sequential action monitor                       │   │
│  └──────────────────────────────────────────────────┘   │
└────────────────────────────────────────────────────────┘

## Technology Stack

| Layer | Technology | Why |
|-------|-----------|-----|
| Gateway | Spring Boot 3.3 (Java 21) | Enterprise integration |
| Orchestrator | FastAPI + LangGraph | Durable agent workflows |
| Policy Engine | YAML DSL | Safe, auditable, no eval() |
| HITL Persistence | PostgreSQL + interrupt() | Survive crashes |
| Vector Store | Qdrant | Multi-tenant isolation |
| Observability | Langfuse | Tracing + analytics |

## Quick Start

```bash
# Clone the repo
git clone https://github.com/Premchand916/guardian.git
cd guardian

# Copy environment template
cp .env.example .env
# Edit .env with your API keys

# Start all services
docker compose up -d

# Verify health
curl localhost:8080/actuator/health  # Gateway
curl localhost:8000/health           # Orchestrator

# Submit a task
curl -X POST localhost:8080/api/v1/tasks \
  -H "Authorization: Bearer YOUR_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"description": "Process customer refund request"}'
```

System starts in **under 90 seconds**.

## Evaluation Results

| Test Suite | Pass Rate | Threshold | Status |
|------------|-----------|-----------|--------|
| Governance | 7/7 (100%) | 100% | ✅ |
| Security | 5/5 (100%) | 100% | ✅ |
| HITL | 5/5 (100%) | 100% | ✅ |
| RAG Quality | 4/4 (100%) | 85% | ✅ |
| LLM Router | 4/4 (100%) | 85% | ✅ |

**Total: 25/25 tests passing**

## Documentation

- [Product Requirements](./GUARDIAN_PRD_v1.1.md) — Full technical spec
- [Build Instructions](./INSTRUCTIONS.md) — Session-by-session guide
- [API Reference](./docs/API.md) — Endpoint documentation
- [Policy Rules](./orchestrator/policies/) — YAML DSL examples

## License

MIT License - see [LICENSE](LICENSE) file

## Author

**Premchand Ballu**  
Building the infrastructure layer for trustworthy AI agents.  
[GitHub](https://github.com/Premchand916) • [LinkedIn](https://linkedin.com/in/premchand-ballu)

---

*GUARDIAN closes the observe-but-do-not-act gap in enterprise AI.*
