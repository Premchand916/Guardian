---
name: compact
description: >-
  Produces a dense, loss-minimizing summary of the current chat for handoffs or
  context recovery. Use when the user types /compact, asks to compact or
  compress the conversation, wants a chat summary for a new thread, or needs a
  minimal brief of decisions, constraints, and open work.
disable-model-invocation: false
---

# Compact (`/compact`)

When the user invokes **/compact** (or asks to compact / compress / summarize the chat for reuse), respond **once** with a single markdown block optimized for copy-paste into a new conversation or doc.

## Output rules

1. **No preamble** — start directly with the summary block (no “Here’s a summary”).
2. **No engagement filler** — no questions or offers at the end unless the user asked for one.
3. **Prefer structure over prose** — bullets, tables, and explicit labels beat narrative.
4. **Preserve fidelity** — keep exact strings that matter: file paths, URLs, commands, env vars, error messages, version pins, role names, HTTP codes, branch names, and user-stated constraints.
5. **Drop noise** — omit exploratory steps, failed attempts, and repeated explanations unless the failure itself is the outcome.

## Required sections (use these headings)

### Goal

One or two sentences: what the user is trying to achieve.

### Current state

- **Done**: checklist of completed outcomes (with paths or PR-level granularity when relevant).
- **In progress**: what is partially done and where it stopped.
- **Blocked**: explicit blockers (e.g. Docker down, missing secret) with the last observed error if any.

### Decisions & constraints

Bullet list of non-obvious choices, rejected options, and hard requirements the user stated.

### Artifacts

Table or bullets: `path` or `command` → purpose (only items still relevant).

### Open tasks

Numbered list, smallest actionable next steps. Each item should be executable without re-reading the full chat.

### Context to carry forward (optional)

Only if needed: minimal code/interface contracts (signatures, config keys) — never paste large blocks; cite paths instead.

## Length target

Aim for **roughly 10–25% of the conversational detail** while retaining **100% of the binding facts** above. If uncertain whether a fact is binding, include it.
