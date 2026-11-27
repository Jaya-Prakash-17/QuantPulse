# Changelog

All notable project changes to **QuantPulse** (`d:\QuantPulse\QuantPluse`) are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

> **Mandatory Repo Rule (`AGENT-014`):** Both **Antigravity** and **Claude Code** (and all delegated subagents) MUST add an entry under `[Unreleased]` for every completed task, tagging `[Antigravity]` or `[Claude Code]`, listing changed files, SOLID/design notes, and observed verification commands.

## [Unreleased]
- *(Next: Phase 2 — `BaseBrokerAdapter`, `MockBrokerAdapter`, `GrowwBrokerAdapter`, token buckets, keyring, LTP thread + closed-bar reconciler; confirm `DEC-07` before implementation.)*

## [0.2.0-phase1] - 2026-11-27
### Added
- **[Antigravity]** `backend/app/storage/duckdb_client.py`: DuckDB connection factory enforcing `ARCH-005` memory/thread pragmas (`256MB` live / `512MB` backtest burst, `threads=2`), context manager, and SQL-safe `register_parquet_view()`.
- **[Antigravity]** `backend/app/storage/parquet_store.py`: UTC Parquet candle lake (`data/parquet/{exchange}/{segment}/{interval}/{symbol}.parquet`, `ZSTD`), `CANDLE_SCHEMA` with nullable `volume`/`oi`, strict `SEC-003` path validation, Windows-safe `open(..., "wb")` + `flush()` + `os.fsync()` + `.tmp` cleanup + atomic `os.replace()` (`ARCH-004`), and `append_candles()` deduplication.
- **[Antigravity]** `backend/app/storage/storage_guard.py`: Pre-write `data/` size cap (`2.0 GB`) and OS free-disk safety guard (`>= 500 MB`), plus `rollup_1m_to_15m()` 90-day `1m -> 15m` closed-bar roll-up preserving `NULL` volume/OI (`ARCH-004`, `ARCH-005`, `DATA-006`).
- **[Antigravity]** `backend/app/models/database.py` & `backend/app/models/tables.py`: SQLAlchemy async engine (`pool_size=1`), connect-event enforcement of `PRAGMA journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=5000`, serialized async `write_session()`, `sqlite3.backup()` hot-snapshot retention (`backup_sqlite_db`), and all 8 operational tables (`watchlists`, `instruments`, `strategy_configs`, `screener_signals`, `paper_trades`, `risk_state`, `risk_audit_log`, `backtest_runs`) with SQL `server_default` expressions.
- **[Antigravity]** `alembic.ini`, `backend/alembic/env.py`, `backend/alembic/versions/0001_initial_schema.py`: Alembic migration setup (`render_as_batch=True`) creating all 8 tables in sync with ORM metadata.
- **[Antigravity]** `backend/tests/test_data_lake.py`: 30 Phase 1 gate tests covering DuckDB limits & view validation, Parquet ZSTD round-trip, crash-safe atomic replace, low-disk/cap mocks, 90d `1m -> 15m` roll-up, Alembic zero-drift check, WAL/FK pragmas, concurrent `write_session`, and `sqlite3.backup` retention.

### Changed
- **[Antigravity]** `pyproject.toml`: Added `[[tool.mypy.overrides]]` for untyped third-party scientific/storage packages so strict `mypy` runs cleanly without extra stub installs (`AGENT-002`).
- **[Antigravity]** `backend/app/core/config.py`, `backend/tests/test_config.py`: Import formatting cleanup for `ruff`.

### Verified
- **[Antigravity]** `.\.venv\Scripts\pytest.exe backend/tests/test_data_lake.py -v` → **30/30 passed** (2.27s); `.\.venv\Scripts\pytest.exe -v` → **35/35 passed** (2.12s); `.\.venv\Scripts\ruff.exe check backend` → **0 errors**; `.\.venv\Scripts\mypy.exe backend/app` → **0 issues (19 files)**.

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
