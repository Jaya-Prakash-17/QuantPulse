# Changelog

All notable project changes to **QuantPulse** (`d:\QuantPulse\QuantPluse`) are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

> **Mandatory Repo Rule (`AGENT-014`):** Both **Antigravity** and **Claude Code** (and all delegated subagents) MUST add an entry under `[Unreleased]` for every completed task, tagging `[Antigravity]` or `[Claude Code]`, listing changed files, SOLID/design notes, and observed verification commands.

## [Unreleased]
- *(Next: Phase 1 — DuckDB/Parquet candle lake + SQLite WAL/FK operational store.)*

## [0.1.0-phase0] - 2026-11-27
### Added
- **[Antigravity]** Created local `.venv` (Python 3.13.7) with 51 pinned packages (~490 MB) installed via `pip install -e ".[dev]"`. User approval obtained per `AGENT-002`. Zero global/system modifications.
- **[Antigravity]** `pyproject.toml`: Direct dependencies pinned (`ARCH-006`): `fastapi 0.115`, `uvicorn[standard] 0.34`, `pydantic 2.10`, `numpy 2.2`, `pandas 2.2`, `duckdb 1.2`, `pyarrow 18`, `sqlalchemy 2.0`, `alembic 1.14`, `scipy 1.15`, `openpyxl 3.1`, `keyring 25.6`, `httpx 0.28`, `psutil 6.1`, `pyyaml 6.0`, plus dev deps (`pytest 8.3`, `ruff 0.8`, `mypy 1.14`). Single dataframe library (Pandas) confirmed.
- **[Antigravity]** `requirements.lock`: Full frozen dependency lockfile committed.
- **[Antigravity]** `config.yaml`: Application configuration with `execution_mode: PAPER_ONLY` (`AGENT-005`), DuckDB caps (`256MB`/`512MB`, `ARCH-005`), storage cap (`2.0 GB`, `ARCH-004`), Groww rate-limit budgets (`DATA-004`), feed health thresholds (`DATA-006`), risk defaults (`21%` / `30` losses, `RISK-002`), logging (`SEC-005`), and alerts disabled (`SEC-008`).
- **[Antigravity]** `config/cost_schedules.yaml`: Effective-dated Budget 2026 Indian statutory cost schedule (`effective_from: 2026-04-01`) covering NSE Cash Delivery, Cash Intraday, Equity Futures (STT `0.05%` sell), and Equity Options V2 (STT `0.15%` sell premium), verified against `SRC-06` (`BT-004`, `AGENT-012`).
- **[Antigravity]** `.env.example`: Dev override template documenting `SEC-001` keyring policy.
- **[Antigravity]** Backend package scaffold: `backend/app/{core,brokers,services,models,routers,indicators,strategy,risk,backtest,journal,storage}/` with `__init__.py` stubs (SOLID single-responsibility module separation per `AGENT-013`).
- **[Antigravity]** `backend/app/core/config.py`: Pydantic-settings config loader (`AppSettings`) with `PAPER_ONLY` validator hard lock, YAML loader, nested settings for DuckDB/Storage/SQLite/Groww/Feed/Logging/Alerts/Risk, and `REPO_ROOT` sandbox resolver (`AGENT-001`).
- **[Antigravity]** `backend/app/core/exceptions.py`: `PaperOnlyGuardError`, `StorageCapExceededError`, `DiskSpaceLowError`, `StaleFeedException`, `RiskCircuitBreakerError` — domain exceptions aligned with spec requirements.
- **[Antigravity]** `backend/tests/test_config.py`: 5 Phase 0 gate tests (repo root exists, PAPER_ONLY default, reject non-PAPER mode, config.yaml load, PaperOnlyGuardError carries method name).

### Verified
- **[Antigravity]** `pytest --version` → `8.4.2` runs inside `.venv`. `pytest backend/tests/test_config.py -v` → **5/5 passed** (0.29s). `git status --short` confirms all new files are within repo root — zero files created outside `d:\QuantPulse\QuantPluse\`.

## [2.0.0-spec] - 2026-11-27
### Added
- **[Antigravity]** Initialized Git repository (`d:\QuantPulse\QuantPluse`) with `.gitignore` protecting `.env`, `.venv/`, `frontend/node_modules/`, `frontend/dist/`, `data/`, `logs/`, Parquet/SQLite/lock files.
- **[Antigravity]** Imported canonical QuantPulse v2.0 specification suite (`docs/01_*`–`08_*`, `docs/DOCUMENTATION_AUDIT.md`, `docs/OPEN_DECISIONS.md`, `docs/SOURCE_REGISTER.md`, `docs/INDEX.md`) and visual assets (`assets/diagrams/*`, `assets/mockups/*`) synchronized with `..\Documentation&Prompts\QuantPulseMasterProductSpecBookv2.pdf`.
- **[Antigravity]** Created shared architectural & domain memory context in `docs/MEMORY_CONTEXT.md` and cross-agent handoff log in `docs/SESSION_STATE.md`.
- **[Antigravity]** Established `docs/CHANGELOG.md` to track specification and documentation revisions separately alongside this root project changelog.

### Changed
- **[Antigravity]** Updated `AGENTS.md` (`AGENT-001`–`AGENT-015`) and `CLAUDE.md` (`@AGENTS.md`) as shared Antigravity ↔ Claude Code governance rules mandating **SOLID** engineering (`AGENT-013`), mandatory changelog and documentation updates (`AGENT-014`), and explicit subagent delegation instructions (`AGENT-015`).
- **[Antigravity]** Updated `README.md`, `docs/INDEX.md`, and `docs/08_AI_AGENT_BUILD_PROMPTS_AND_SAFETY.md` to reference `docs/MEMORY_CONTEXT.md`, `docs/SESSION_STATE.md`, `CHANGELOG.md`, `docs/CHANGELOG.md`, and `AGENT-001`–`AGENT-015`.
