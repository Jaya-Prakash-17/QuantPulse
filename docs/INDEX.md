# QuantPulse Documentation Index & Source-of-Truth Map

**Documentation Version:** `2.0.0` | **Last Verified:** `2026-11-26` | **Canonical Format:** Markdown (`/docs`)

## File Directory & Ownership
| File | Audience | Canonical Source For | Required By Build Phases |
| :--- | :--- | :--- | :--- |
| [`AGENTS.md`](../AGENTS.md) | All AI Agents | Laptop safety, install gate, V1 paper-only lock, SOLID, changelog/docs & subagent rules (`AGENT-001`–`015`) | All Phases (0–10) |
| [`CLAUDE.md`](../CLAUDE.md) | Claude Code | Entry point importing `AGENTS.md` and shared Antigravity ↔ Claude Code checklist | All Phases (0–10) |
| [`CHANGELOG.md`](../CHANGELOG.md) | Humans & Agents | Root engineering & code changelog (`[Unreleased]` updated on every task) | All Tasks / Phases |
| [`docs/MEMORY_CONTEXT.md`](./MEMORY_CONTEXT.md) | Humans & Agents | Synthesized architectural, Groww, strategy, risk, cost, security & decision memory | Session Start / All Phases |
| [`docs/SESSION_STATE.md`](./SESSION_STATE.md) | Humans & Agents | Append-only cross-agent session handoff log (`AGENT-011`) | Session End / All Phases |
| [`docs/INDEX.md`](./INDEX.md) | Humans & Agents | Document map, dependency matrix, PDF sync status | All Phases |
| [`docs/DOCUMENTATION_AUDIT.md`](./DOCUMENTATION_AUDIT.md) | Owner & Reviewers | Complete P0–P3 audit register, evidence, fixes, and residual risks | Pre-Phase 0 Review |
| [`docs/OPEN_DECISIONS.md`](./OPEN_DECISIONS.md) | Project Owner | Unresolved product, strategy, risk, legal, and scope decisions (`DEC-01`–`DEC-08`) | Before Phases 2, 3, 4, 5, 10 |
| [`docs/SOURCE_REGISTER.md`](./SOURCE_REGISTER.md) | Humans & Agents | Verified external URLs, Groww SDK limits, April 2026 STT rates, SEBI/NSE circulars | Phases 2, 5, 6 |
| [`docs/CHANGELOG.md`](./CHANGELOG.md) | Humans & Agents | Versioned record of documentation & specification edits | Reference |
| [`docs/01_PRD_AND_PRODUCT_VISION.md`](./01_PRD_AND_PRODUCT_VISION.md) | Owner & Architects | V1/V2/V3 scope boundaries, out-of-scope rules, SEBI 2026 legal disclaimers (`PRD-###`) | Phase 0 |
| [`docs/02_SYSTEM_ARCHITECTURE_AND_SCHEMAS.md`](./02_SYSTEM_ARCHITECTURE_AND_SCHEMAS.md) | Backend & Infra | Concurrency/thread model, DuckDB/Parquet + SQLite DDL, RAM/disk benchmarks, Security (`ARCH-###`, `SEC-###`) | Phases 0, 1, 7, 10 |
| [`docs/03_GROWW_API_AND_DATA_COLLECTOR.md`](./03_GROWW_API_AND_DATA_COLLECTOR.md) | Data/Broker Eng | `BaseBrokerAdapter`, `get_historical_candles`, LTP-only feed contract, category rate limits (`DATA-###`) | Phase 2 |
| [`docs/04_SAHIL_5PARAM_AND_RISK_ENGINE.md`](./04_SAHIL_5PARAM_AND_RISK_ENGINE.md) | Quant Eng | Deterministic 5-Param Long+Short rules, indicator conventions, 13-tier Risk State Machine (`STRAT-###`, `RISK-###`) | Phases 3, 4 |
| [`docs/05_BACKTESTER_MONTE_CARLO_AND_REPORTING.md`](./05_BACKTESTER_MONTE_CARLO_AND_REPORTING.md) | Quant Eng | Look-ahead-free MTF replay, effective-dated Indian Cost Engine, 12-Metric formulas, Monte Carlo spec (`BT-###`) | Phase 5 |
| [`docs/06_PAPER_TRADING_JOURNAL_AND_ALERTS.md`](./06_PAPER_TRADING_JOURNAL_AND_ALERTS.md) | Backend Eng | Paper fill assumptions, SQLite Journal, CSV/Excel formula-injection-safe exporter, opt-in Telegram (`PAPER-###`) | Phase 6 |
| [`docs/07_UI_UX_DESIGN_SYSTEM_AND_MOCKUPS.md`](./07_UI_UX_DESIGN_SYSTEM_AND_MOCKUPS.md) | Frontend Eng | 2026 Dark Bento tokens, Lightweight Charts v5, error/stale/empty states, accessibility, 5 mockups (`UI-###`) | Phases 8, 9 |
| [`docs/08_AI_AGENT_BUILD_PROMPTS_AND_SAFETY.md`](./08_AI_AGENT_BUILD_PROMPTS_AND_SAFETY.md) | AI Agents | Lean, phase-scoped build prompts (Phase 0–10) with explicit acceptance gates | Phases 0–10 |

## Master PDF Synchronization Status
- **Canonical Source:** The Markdown files listed above are the single source of truth.
- **PDF Status:** `..\Documentation&Prompts\QuantPulseMasterProductSpecBookv2.pdf` was generated directly from the audited v2.0 Markdown set on `2026-11-26`. Any earlier v1.0 PDF is **STALE / SUPERSEDED** and MUST NOT be used for implementation.
