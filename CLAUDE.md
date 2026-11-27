# Claude Code Entry Point — QuantPulse

> **Shared Repository Rule:** This repository (`d:\QuantPulse\QuantPluse`) is shared between **Claude Code** and **Antigravity**. Follow every safety, SOLID, changelog, documentation, and verification rule in [`AGENTS.md`](./AGENTS.md) as the single canonical policy.

@AGENTS.md

## Mandatory Claude Code Session Checklist
1. **Orient from Shared Memory:** Read [`docs/MEMORY_CONTEXT.md`](./docs/MEMORY_CONTEXT.md) and [`docs/SESSION_STATE.md`](./docs/SESSION_STATE.md) before starting work. Use [`docs/INDEX.md`](./docs/INDEX.md) to load only the 1–2 spec volumes needed for your active phase (`docs/08_AI_AGENT_BUILD_PROMPTS_AND_SAFETY.md`), and check [`docs/OPEN_DECISIONS.md`](./docs/OPEN_DECISIONS.md) before gated phases.
2. **Build in a SOLID Way (`AGENT-013`):** Respect single responsibility, open/closed extensibility, Liskov substitutability, narrow interfaces, and dependency inversion (`growwapi` isolated to `backend/app/brokers/groww_adapter.py`; `EXECUTION_MODE=PAPER_ONLY` enforced).
3. **Update Changelogs & Docs (`AGENT-014` & `AGENT-011`):** Every completed task MUST update [`CHANGELOG.md`](./CHANGELOG.md) (tagged `[Claude Code]`), update affected files in `docs/` + [`docs/CHANGELOG.md`](./docs/CHANGELOG.md) whenever behavior/schemas/APIs/specs change, update [`docs/MEMORY_CONTEXT.md`](./docs/MEMORY_CONTEXT.md) if core state/decisions change, and append a concise handoff note to [`docs/SESSION_STATE.md`](./docs/SESSION_STATE.md).
4. **Prompt Subagents Explicitly (`AGENT-015`):** Any subagent or background agent you spawn MUST be explicitly instructed to implement changes in a SOLID way, update changelogs and documentation, and report only directly observed verification output.
