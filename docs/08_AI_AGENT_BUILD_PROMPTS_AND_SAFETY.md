# Volume 8: Token-Efficient Phase-by-Phase Build Playbook (Phases 0–10)

**Version:** `2.0.0` | **Last Verified:** `2026-11-26`

> **Global Rules:** Every phase inherits [`AGENTS.md`](../AGENTS.md) (`AGENT-001`–`AGENT-015`). Do NOT paste global rules into prompts. Load only `AGENTS.md`, `docs/MEMORY_CONTEXT.md`, `docs/SESSION_STATE.md`, and the 1–2 files listed in each phase, run read-only inspection freely, ask explicit `Y/n` before any install, enforce **SOLID** principles (`AGENT-013`), update [`CHANGELOG.md`](../CHANGELOG.md) + affected `docs/` (`AGENT-014`), instruct any subagents accordingly (`AGENT-015`), and append to `docs/SESSION_STATE.md` when each gate passes (`AGENT-011`).

---

### Phase 0 — Project Scaffolding & Permission-Gated Python Environment
- **Read:** `AGENTS.md`, `docs/02_SYSTEM_ARCHITECTURE_AND_SCHEMAS.md` (§2.1, `ARCH-006`).
- **Objective:** Resolve repo root, list pinned Python dependencies + MB estimate, obtain explicit user `Y/n`, create local `./.venv`, `pyproject.toml`, lockfile, `config.yaml` (with `execution_mode: PAPER_ONLY`, `duckdb_live_limit_mb: 256`, `duckdb_backtest_limit_mb: 512`, `data_storage_cap_gb: 2.0`), `config/cost_schedules.yaml` (`effective_from: 2026-04-01`), and `.env.example`.
- **Gate:** `pytest --version` runs inside `./.venv`; `git status` confirms zero files created outside repo root.

### Phase 1 — DuckDB/Parquet Candle Lake & SQLite Operational Store
- **Read:** `docs/02_SYSTEM_ARCHITECTURE_AND_SCHEMAS.md` (§2.2–2.3, `ARCH-003`–`005`).
- **Objective:** Implement `duckdb_client.py` (memory/thread pragmas), `parquet_store.py` (UTC `bar_open_time`/`bar_close_time`, atomic `.tmp -> .parquet`), `storage_guard.py` (`data/` cap + 500 MB free-disk guard + 90d 1m->15m roll-up), and SQLite WAL + FK + Alembic migrations for all 8 tables.
- **Gate:** `pytest backend/tests/test_data_lake.py` passes (round-trip Parquet, atomic write, FK enforcement, WAL mode).

### Phase 2 — Broker Adapter, Groww SDK Client & Non-Blocking Feed Worker
- **Read:** `docs/03_GROWW_API_AND_DATA_COLLECTOR.md`, `docs/02_SYSTEM_ARCHITECTURE_AND_SCHEMAS.md` (`ARCH-002`, `SEC-001`).
- **Objective:** Implement `BaseBrokerAdapter`, `MockBrokerAdapter`, and `GrowwBrokerAdapter` using `get_historical_candles`, `get_expiries`, `get_contracts`, daily instruments CSV sync, per-category async token buckets, OS `keyring` token storage, dedicated thread for blocking `feed.consume()` + bounded queue, LTP-only `CandleAggregator` (`volume=NULL` on provisional bars), closed-bar reconciler, and `PaperOnlyGuardError` on all order methods.
- **Gate:** `pytest backend/tests/test_broker_and_feed.py` passes with mocked Groww payloads; zero live network calls.

### Phase 3 — Deterministic Indicators & Sahil 5-Parameter MTF Strategy (Long + Short)
- **Read:** `docs/04_SAHIL_5PARAM_AND_RISK_ENGINE.md` (§4.1–4.3), `docs/OPEN_DECISIONS.md` (`DEC-05`, `DEC-06`).
- **Objective:** Implement Wilder ADX/DMI, EMA/SMA, RSI(5), Stoch(5), ATR(5/14), OBV divergence, Modified BB `(20, 1.0 SD)`, strict `bar_close_time <= T` alignment, 3-TF EMA Scoring (0–3), and symmetric Long + Short `Sahil5ParamStrategy` across all 5 styles (Options marked regime-alert only).
- **Gate:** `pytest backend/tests/test_sahil_strategy.py` passes 100% of golden fixtures (Long, Short, OBV reject, NaN/zero-denominator edge cases, zero look-ahead).

### Phase 4 — 13-Tier Statistical Risk State Machine & Position Sizer
- **Read:** `docs/04_SAHIL_5PARAM_AND_RISK_ENGINE.md` (§4.4), `docs/OPEN_DECISIONS.md` (`DEC-02`–`DEC-04`).
- **Objective:** Implement exact 13-tier table (`21%–81%`), 30-loss lock, Cash/Futures sizer (`lot_size` + 2-lot cap + single-lot fallback), persistent SQLite `INDIFFERENT -> ALERT -> REACT (0.5R) -> QUIT (0.0R Lock)` state machine, CAPA unlock audit log, and `Breakeven-Trailed Stop` helper.
- **Gate:** `pytest backend/tests/test_risk_engine.py` verifies all 13 rows, restart persistence, and every state transition.

### Phase 5 — Backtester, Effective-Dated Cost Engine, 12 Metrics & Monte Carlo
- **Read:** `docs/05_BACKTESTER_MONTE_CARLO_AND_REPORTING.md`.
- **Objective:** Build look-ahead-free MTF backtester (conservative same-bar SL-first, gap-through SL, 2-lot replay, reproducibility hash/seed), effective-dated Indian Cost Engine (`2026-04-01` STT `0.05%` Futures / `0.15%` Options), all 12 enumerated audit metrics with edge-case guards, and seeded 10,000-run NumPy bootstrap/permutation Monte Carlo.
- **Gate:** `pytest backend/tests/test_backtest_mc.py` passes hand-calculated fixtures; `POST /api/v1/backtest/run` returns 4-tab payload.

### Phase 6 — Paper Simulator, SQLite Journal, Safe Excel Exporter & Opt-In Alerts
- **Read:** `docs/06_PAPER_TRADING_JOURNAL_AND_ALERTS.md`, `docs/02_SYSTEM_ARCHITECTURE_AND_SCHEMAS.md` (`SEC-006`, `SEC-008`).
- **Objective:** Build tick-driven paper fill simulator (with slippage/charges), SQLite journal with `-1` behavioral penalty logic, formula-injection-safe 4-sheet `openpyxl` exporter, Groww CSV importer, and opt-in Desktop/Telegram notifier.
- **Gate:** `pytest backend/tests/test_paper_journal.py` verifies formula-injection sanitization, circuit-breaker blocking, and `.xlsx` formula integrity.

### Phase 7 — FastAPI REST/WS Hub, Security Middleware & System Health Telemetry
- **Read:** `docs/02_SYSTEM_ARCHITECTURE_AND_SCHEMAS.md` (`ARCH-001`, `SEC-002`–`SEC-007`).
- **Objective:** Wire all `/api/v1/*` routes, `/ws/live` with Origin + session-token auth, Host allowlist middleware, secret-redacting rotating logs, single-instance lockfile, and `/api/v1/system/health` (`psutil` RSS, DuckDB cap, `data/` disk usage, WS status, dropped ticks).
- **Gate:** `pytest backend/tests/test_api_security.py` verifies unauthorized cross-origin WS/POST rejection and clean OpenAPI schema.

### Phase 8 — Frontend Shell, Screener & Lightweight Charts v5 (Permission-Gated `npm install`)
- **Read:** `docs/07_UI_UX_DESIGN_SYSTEM_AND_MOCKUPS.md`, `assets/mockups/01_screener_dashboard.jpg`, `02_mtf_chart_inspector.jpg`.
- **Objective:** List exact npm packages + MB estimate and get explicit `Y/n` before `npm install` in `./frontend/`. Build Obsidian Dark Bento shell, persistent `PAPER MODE` pill, Screen 1 (Screener + Safe Paper Ticket), Screen 2 (Multi-Pane Lightweight Charts v5 + 5-Param HUD), stale/error/empty states, and safe keyboard shortcuts.
- **Gate:** `npm run build` succeeds; FastAPI serves static `frontend/dist/` on `127.0.0.1:8000` with zero console errors.

### Phase 9 — Backtest Lab, Risk Circuit Breaker, Trade Journal & Data Lake Screens
- **Read:** `docs/07_UI_UX_DESIGN_SYSTEM_AND_MOCKUPS.md`, `assets/mockups/03_backtest_monte_carlo.jpg`, `04_risk_journal.jpg`, `05_datalake_health.jpg`.
- **Objective:** Build Screen 3 (4-Tab Backtest Lab + Monte Carlo Fan + April 2026 Cost Drawer), Screen 4 (4-Stage Risk Circuit Breaker + Trade Journal + Excel Export), and Screen 5 (Groww Connection + RAM/Disk Telemetry + Storage Cap Slider). Rebuild static bundle.
- **Gate:** `npm run build` succeeds; UI smoke tests confirm all 5 screens render loading, empty, stale-feed, and `QUIT`-lock states cleanly.

### Phase 10 — Reproducible Hardware Benchmark & Safe One-Click Launcher
- **Read:** `AGENTS.md`, `docs/02_SYSTEM_ARCHITECTURE_AND_SCHEMAS.md` (`ARCH-005`), `docs/OPEN_DECISIONS.md` (`DEC-08`).
- **Objective:** Create `start_quantpulse.bat` / `start_quantpulse.sh` (local `./.venv` only). Run a reproducible 200-symbol mock WebSocket + screener + backtest benchmark script measuring actual `psutil` RSS, DuckDB memory, and chart query `p95` latency on the user's laptop. Record observed results in `docs/SESSION_STATE.md`.
- **Gate:** Full `pytest` suite passes; benchmark report printed with actual measured values against `ARCH-005` targets.
