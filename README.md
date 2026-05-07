# Guardian
Enterprise AI Agent Governance Platform — Runtime policy enforcement for LangGraph agents with YAML rules, human-in-the-loop persistence, and adversarial defense
# GUARDIAN: Enterprise AI Agent Governance Platform

> The missing infrastructure layer that turns AI agent pilots into production deployments.

[![Build Status](https://github.com/Premchand916/guardian/workflows/CI/badge.svg)](https://github.com/Premchand916/guardian/actions)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

## The Problem

**88% of enterprise AI agents never reach production.** The #1 blocker: no governance.

Companies deploy AI agents that can email customers, delete files, update databases — but have no way to enforce what they're *allowed* to do. Observability tools like Langfuse record what happened. GUARDIAN **prevents** what shouldn't happen.

## What GUARDIAN Does

GUARDIAN enforces policy at runtime by **intercepting every agent action before execution**:
