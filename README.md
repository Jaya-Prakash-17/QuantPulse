# QuantPulse — Local Quantitative Trading Workstation (v2.0)

**Spec Version:** `2.0.0` (Audited & Refactored `2026-11-26`) | **Repo Workspace:** `d:\QuantPulse\QuantPluse`
**V1 Execution Boundary:** **PAPER-ONLY ORDER EXECUTION** (`EXECUTION_MODE=PAPER_ONLY`; live market-data ingestion and opt-in alerts only; real-money broker order endpoints raise `PaperOnlyGuardError`).

QuantPulse is a local-first, white-box quantitative trading workstation for a single-user Windows laptop (target hardware: HP Victus, 8 GB RAM, constrained SSD with `2.0 GB` `data/` cap) powered by **Groww Trade APIs** (behind `BaseBrokerAdapter`), **TradingView Lightweight Charts v5**, **DuckDB/Zstd Parquet + SQLite WAL**, **Sahil Rohmehtra's 5-Parameter Multi-Timeframe Strategy (Long + Short)**, a **13-tier statistical loss-streak risk state machine**, a **TradingView-style backtesting and seeded 10,000-run Monte Carlo lab**, and an **automated SQLite/Excel Trade Journal**.

## Shared AI Workflow (Antigravity + Claude Code)
This repository is shared across **Antigravity** and **Claude Code**. Every agent and subagent must follow the canonical repo rules:
1. **Canonical Rules:** [`AGENTS.md`](./AGENTS.md) (`AGENT-001`–`AGENT-015`) — [`CLAUDE.md`](./CLAUDE.md) imports and enforces it for Claude Code.
2. **Project Memory & Session Handoff:** Read [`docs/MEMORY_CONTEXT.md`](./docs/MEMORY_CONTEXT.md) and [`docs/SESSION_STATE.md`](./docs/SESSION_STATE.md) before starting work.
3. **Mandatory Standards:** All code must follow **SOLID** principles (`AGENT-013`), update [`CHANGELOG.md`](./CHANGELOG.md) + affected `docs/` + [`docs/CHANGELOG.md`](./docs/CHANGELOG.md) (`AGENT-014`), and explicitly instruct any subagents to do the same (`AGENT-015`).

## Key References
- **Documentation Map:** [`docs/INDEX.md`](./docs/INDEX.md)
- **Owner Decisions Required (`DEC-01`–`DEC-08`):** [`docs/OPEN_DECISIONS.md`](./docs/OPEN_DECISIONS.md)
- **P0–P3 Audit Register:** [`docs/DOCUMENTATION_AUDIT.md`](./docs/DOCUMENTATION_AUDIT.md)
- **External Facts & Regulations (Verified `2026-11-26`):** [`docs/SOURCE_REGISTER.md`](./docs/SOURCE_REGISTER.md)
- **Master Spec Book PDF:** `..\Documentation&Prompts\QuantPulseMasterProductSpecBookv2.pdf` (generated from this v2.0 canonical Markdown suite).
