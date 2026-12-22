# Changelog

All notable project changes to **QuantPulse** (`d:\QuantPulse\QuantPluse`) are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

> **Mandatory Repo Rule (`AGENT-014`):** Both **Antigravity** and **Claude Code** (and all delegated subagents) MUST add an entry under `[Unreleased]` for every completed task, tagging `[Antigravity]` or `[Claude Code]`, listing changed files, SOLID/design notes, and observed verification commands.

## [Unreleased]
### Added
- **[Antigravity]** **Official NSE F&O Contract Lot Size Registry & P&L Auto-Resolution (`RISK-003`, `BT-004`, `PAPER-001`, `AGENT-013`):**
  - `backend/app/models/tables.py`, `backend/alembic/versions/0003_fno_lot_sizes.py`, & `backend/data/fno_lots.py`: Added SQLite `fno_lot_sizes` table storing official NSE `fo_mktlots.csv` near-month (`lot_size`) and upcoming monthly lot revisions (`next_lot_size`, `far_lot_size`, `effective_month`, `monthly_lots_json`), syncing `224` contracts (`NIFTY=65`, `BANKNIFTY=30`, `RELIANCE=500`, `CANBK=6750`, etc.) with `instruments` fallback.
  - `backend/app/routers/{screener,risk,paper,backtest,system}.py`, `backend/app/journal/paper_simulator.py`, & `scripts/daily_sync.py`: Added `/api/v1/screener/lot-sizes`, `/api/v1/screener/lot-sizes/{symbol}`, `/api/v1/screener/sync-lot-sizes`; auto-resolved official F&O `lot_size` when omitted on `/risk/size-preview`, `/paper/stage`, and `/backtest/run`; surfaced `lot_size` + `next_lot_size` on `/screener/scan` & `/paper/trades`; exposed `fno_lot_sizes_count` on `/system/health`; and hooked daily `fo_mktlots.csv` refresh into `daily_sync.py`.
  - `frontend/src/types/api.ts`, `frontend/src/api/client.ts`, & `frontend/src/components/{ScreenerDashboard,PaperTradeTicket,BacktestLab,DataLakeHealthScreen}.tsx`: Displayed F&O lot pills & upcoming lot revisions on Screener, auto-populated official NSE `lot_size` on **Paper Trade Ticket** and **Backtest Lab** (`Cost & Properties`), and added **Sync NSE Lots** control on **Data Health**.
  - `backend/tests/test_fno_lots.py`: Verified official CSV parsing, lot-size resolution precedence, F&O Futures P&L contract scaling (`gross_pnl = delta * lot_size`), backtest auto-resolution, and health/screener APIs.
- **[Antigravity]** **2020–Present F&O Backfill, Corporate-Action Ledger, DB Healing Swarm & Self-Healing Daily Sync (`AGENT-002`, `AGENT-013`, `DATA-006`, `BT-001`):**
  - `pyproject.toml` & `requirements.lock`: Added user-approved `yfinance>=1.9,<2.0` (`yfinance==1.9.0`, preserving `numpy==2.2.6`, `pandas==2.2.3`, and `growwapi==1.5.0`; `curl_cffi` pulls `certifi==2026.11.20` — verified clean via `pytest`).
  - `backend/app/models/tables.py`, `backend/alembic/versions/0002_corporate_actions_and_sync.py`, & `backend/app/storage/parquet_store.py`: Added SQLite WAL/FK tables `corporate_actions` (`PK (symbol, ex_date)`), `backfill_checkpoints`, `sync_events`, and `symbol_health`; added `"YFINANCE_HIST"` to `_ALLOWED_SOURCES`.
  - `backend/data/corporate_actions.py` & `config/corporate_actions_overrides.csv`: Implemented programmatic `yfinance.Ticker.splits` ledger sync (`2020-01-01 -> today`), CSV manual override support, `sync_events` logging, and `symbol_health` quarantine tracking.
  - `backend/data/heal_engine.py`, `scripts/backfill_and_heal_db.py`, & `scripts/audit_db_consistency.py`: Built bounded 4-worker checkpointed healing swarm (Groww primary if authenticated -> `yfinance auto_adjust=False` fallback, atomic `.parquet.tmp -> os.replace()` swaps matching `NSE/FNO` & `NSE/CASH`, plus deterministic repair for Yahoo calendar-year split-truncation glitches on `MOTILALOFS` `2024-01-01` and `TRENT` `2026-01-01`) and continuous DB auditor (`data/reports/db_consistency_audit.{md,json}`) enforcing `<= 256 MB` DuckDB cap.
  - `scripts/daily_sync.py`, `backend/app/routers/screener.py`, `backend/app/routers/system.py`, `frontend/src/types/api.ts`, & `frontend/src/components/DataLakeHealthScreen.tsx`: Implemented 3-layer self-healing daily sync (`>2%` 1-bar overlap drift -> `AUTO_HEALED_SPLIT`, `>25%` overnight cliff canary -> `SPLIT_SUSPECT` exclusion in Sahil MTF screener, `--verify-symbol` CLI parity checker, and **Data Health** tab telemetry/badges).
  - `backend/tests/test_self_healing_sync.py`: Verified synthetic `5:1` split drift auto-heal, `50%` cliff canary blocking `/api/v1/screener/scan`, manual override CSV priority, and Yahoo Jan-1 split-cutoff repair.
- **[Antigravity]** **Failover Phase 3 & 4 — Pluggable Swing/Positional Scanner Registry, Universe/Ranking/Sync APIs & Screener UI Upgrades (`STRAT-003`–`005`, `AGENT-013`, `AGENT-014`):**
  - `backend/app/strategy/swing_scanners.py` (**New**) & `backend/tests/test_swing_scanners.py` (**New**): Added Open/Closed `SCANNER_CATALOG` (`sahil_5param`, `adx_3atr_swing`, `mod_bb_pullback`, `range_retest`, `ema_score_leader`), `classify_adx_regime()`, `routing_bucket_for_score()`, `rank_scanner_rows()`, and `evaluate_scanner_strategy()`.
  - `backend/app/routers/screener.py`: Added `GET /api/v1/screener/strategies`, `GET /api/v1/screener/universe`, and `POST /api/v1/screener/sync-bhavcopy`; upgraded `POST /api/v1/screener/scan` with `strategy_key` validation, graceful `1D` `EOD_FALLBACK` when intraday `1H` Parquet is absent, deterministic ranking, and optional `persist=True` SQLite `screener_signals` writes.
  - `backend/app/storage/parquet_store.py` & `backend/app/brokers/nse_bhavcopy_adapter.py`: Allowed `&` in `_SAFE_PART_RE` for NSE tickers (`M&M`, `GET&D`, `J&KBANK`, etc.); guarded `_flush_batch()` with warning-and-skip and increased default `flush_every_days` to `60`.
  - `backend/benchmarks/run_phase10_benchmark.py`: Passed `strategy_key="sahil_5param"` to `_scan_symbol_sync()`.
  - `frontend/src/types/api.ts`, `frontend/src/api/client.ts`, & `frontend/src/components/ScreenerDashboard.tsx`: Added Strategy Picker dropdown, `universe:FNO` / `universe:CASH` options, **Sync EOD** button, Routing filter tabs (`All Ranked`, `F&O + Cash (Score 3)`, `Cash Only (Score 1-2)`), inline amber `SPLIT?` warning badge (`UNADJUSTED_SPLIT_CHECK`), and `• EOD` mode tag.
  - **Verified:** `ruff check backend` (All checks passed), `mypy backend/app backend/benchmarks backend/scripts` (`61` files, 0 issues), `pytest -v` (`130 passed`), `npm --prefix frontend run typecheck` (0 errors), `npm --prefix frontend test` (`5 passed`), `npm --prefix frontend run build` (`1.01s`).
- **[Antigravity]** **Failover Phase 1 & 2 — `BaseMarketDataProvider`, Dual Legacy/UDiFF NSE Bhavcopy EOD Adapter & Split Discontinuity Detector (`DATA-001`, `DATA-006`, `BT-001`, `AGENT-013`):**
  - `backend/app/brokers/base.py`: Extracted read-only `BaseMarketDataProvider` + `ProviderCapabilities`; `BaseBrokerAdapter` now inherits `BaseMarketDataProvider` while keeping V1 `PAPER_ONLY` hard locks intact.
  - `backend/app/storage/parquet_store.py`: Expanded `_ALLOWED_SOURCES` to accept `NSE_BHAVCOPY_EOD`, `ANGEL_HIST`, `ANGEL_WS_AGG`, `UPSTOX_HIST`, `UPSTOX_WS_AGG`, and `LOCAL_CSV`.
  - `backend/app/storage/corporate_actions.py` & `backend/app/routers/screener.py`: Added deterministic split/bonus discontinuity detection (`detect_split_bonus_events`, `summarize_recent_corporate_action_warning`) surfacing `corporate_action_warning` on Screener rows whenever an unadjusted split/bonus occurs within the recent 60-bar window.
  - `backend/app/brokers/nse_bhavcopy_adapter.py`, `backend/app/storage/csv_importer.py` (`resample_1d_to_htf`), `backend/scripts/backfill_nse_bhavcopy.py`, & `backend/tests/test_nse_bhavcopy.py`: Added resumable official NSE Bhavcopy EOD client supporting both Legacy (`<= 2024-07-05`) and UDiFF (`>= 2024-07-08`) CM & near-month FO archives (in-memory ZIP parsing, `OPEN_INT`, checkpoint resume in `data/bhavcopy_state.json`, `1D -> 1W / 1M` rebuild).

### Added & Optimized
- **[Antigravity]** **Read-Only External 15m Spot CSV Importer & Backtest `O(log N)` Windowing (`ARCH-004`, `DATA-006`, `STRAT-002`, `BT-001`):**
  - `backend/app/storage/csv_importer.py` & `backend/tests/test_data_lake.py`: Added strictly read-only `load_15m_csv_to_candle_df()`, `resample_15m_to_htf()`, and `import_15m_csv_to_parquet()` normalizing external 15m spot CSVs (`09:15-15:15 IST` session filter, IST→UTC `bar_open_time`/`bar_close_time`, NULL `volume` instead of misleading zero OBV spikes, IST-session-aligned `1H`/`1D`/`1W`/`1M` ZSTD Parquet generation); imported `NIFTY` (`15m`: `39,607`, `1H`: `11,092`, `1D`: `1,588`, `1W`: `336`, `1M`: `78`), `BANKNIFTY` (`15m`: `39,621`, `1H`: `11,097`, `1D`: `1,588`, `1W`: `336`, `1M`: `78`), and `SENSEX` (`15m`: `22,848`, `1H`: `6,398`, `1D`: `916`, `1W`: `196`, `1M`: `46`) cleanly into `data/parquet/` (`58.51 MB` total `data/` footprint).
  - `backend/app/backtest/engine.py`: Replaced per-bar `O(N)` HTF filtering (`_prepare_closed_htf` + `np.searchsorted` on nanosecond UTC keys + `_EVAL_WINDOW_BARS=300`) so 6.4-year `11,092`-bar NIFTY Swing Core + 10k Monte Carlo backtests complete cleanly in `~32s` while honoring strict causal `htf.bar_close_time <= exec.bar_close_time`.
  - `frontend/src/constants/styles.ts` & `frontend/src/components/ScreenerDashboard.tsx`: Put `NIFTY` & `BANKNIFTY` in `DEFAULT_SCAN_SYMBOLS.FNO` and allowed scanning a typed symbol directly via **Scan MTF** when not in the active list.
  - Verified `ruff check backend`, `mypy backend/app backend/benchmarks` (`56` files clean), `pytest -v` (`114 passed`), `npm run typecheck && npm test && npm run build`, and live Screener/Chart/Backtest runs on the imported index dataset.

### Fixed & Added
- **[Antigravity]** **Live Groww Connectivity, TOTP Auth Flow, Closed-Bar/Paper-Sim Wiring & E2E QA Remediation** (`DATA-002`–`DATA-006`, `STRAT-005`, `RISK-006`, `SEC-001`–`SEC-002`, `PAPER-001`–`PAPER-002`, `DEC-07`):
  - **Groww BYOK Authentication (Approval Secret + RFC-6238 TOTP) & Live Runtime Connection (`backend/app/core/credentials.py`, `backend/app/brokers/groww_adapter.py`, `backend/app/services/runtime_state.py`, `backend/app/main.py`, `backend/app/routers/system.py`, `backend/app/routers/ws.py`):**
    - Added stdlib RFC-6238 `generate_totp_code()`, `has_groww_credentials()`, and boolean-only `get_credential_status()`; cleared cached daily Groww tokens when credentials change; updated `GrowwBrokerAdapter.authenticate()` to pass exclusively `totp` OR `secret` cleanly (with automatic secret fallback when both are saved).
    - Upgraded `AppRuntimeState` with dynamic `MOCK <-> GROWW` adapter switching, `connect_groww()` (daily auth, SQLite `InstrumentSyncService`, watchlist `FeedWorker` subscription), `process_tick_batch()`, and `run_live_pump()`; wired lifespan `auto_connect_broker=True` (`Main` ASGI entry), `ActiveChartQuotePoller.run_forever()` (`DEC-07`), `ClosedBarReconciler`, and live `PaperTradingSimulator.process_tick()` hooks.
    - Updated `POST /api/v1/system/credentials` to accept `api_key` + (`api_secret` OR `totp_secret`) and immediately connect/sync Groww; added `POST /api/v1/system/groww/connect`; exposed non-secret Groww auth/instrument telemetry & boolean credential flags on `/api/v1/system/health`.
  - **Screener MTF Scoring, Historical Backfill & Lot-2 Breakeven Trail (`backend/app/routers/screener.py`, `backend/app/journal/paper_simulator.py`):**
    - Fixed `_scan_symbol_sync` to load `1M`/`1W`/`1D` Parquet series into `Sahil5ParamStrategy.evaluate()` (`tf_score` `0–3`), added `POST /api/v1/screener/backfill` using `HistoricalBackfillService` with timeframe-appropriate lookback floors, and auto-refreshed `FeedWorker` subscriptions on `POST /api/v1/screener/watchlists`.
    - Wired `_maybe_ratchet_lot2_sl` into `PaperTradingSimulator.process_tick()` using `evaluate_breakeven_trailed_stop()` (`RISK-006`).
  - **Config & Loopback Port Security (`backend/app/core/config.py`, `backend/app/core/security.py`, `.env.example`):**
    - Added `.env` override parser (`os.environ > .env > config.yaml > defaults`) and fixed nested delimiter examples (`QUANTPULSE_DUCKDB__LIVE_LIMIT_MB`, etc.); added `build_loopback_allowlists(settings.bind_port)` in `main.py` / `security.py`.
  - **Frontend Controls & Chrome Console/UX Polish (`frontend/index.html`, `frontend/src/types/api.ts`, `frontend/src/api/client.ts`, `frontend/src/components/{LightweightChartPanel,ScreenerDashboard,ChartInspector,DataLakeHealthScreen}.tsx`):**
    - Added inline SVG favicon (eliminating `/favicon.ico` 404 console error), added `"Connect & Sync Instruments"` + live credential/auth badges on Screen 5, added `"Sync Candles"` backfill triggers on Screens 1 & 2, fixed `5. Price Action` badge (`WATCH` vs `TAGGED`), added mini-chart loading skeleton (`isLoading`), and removed literal markdown backticks on Screen 5.
  - **Regression Tests & Verified Checks (`backend/tests/test_{broker_and_feed,api_security,paper_journal}.py`, `frontend/src/App.test.tsx`):**
    - `.\.venv\Scripts\ruff.exe check backend` -> `All checks passed!`
    - `.\.venv\Scripts\mypy.exe backend/app backend/benchmarks` -> `Success: no issues found in 55 source files`
    - `.\.venv\Scripts\pytest.exe -v` -> `113 passed`
    - `npm --prefix frontend run typecheck`, `npm --prefix frontend test` (`5 passed`), `npm --prefix frontend run build` (`vite build` in `267ms`, zero warnings)
    - Headless Chrome CDP E2E across all 5 screens & `QUIT`-lock session -> `console_errors=[]`, `page_exceptions=[]`, `http_errors=[]`, `15` chart canvases rendered.

## [1.0.0-v1-phase10] - 2026-11-27
### Added
- **[Antigravity]** **Phase 10 — Reproducible Hardware Benchmark & Safe One-Click Launchers** (`ARCH-001`, `ARCH-002`, `ARCH-005`, `DEC-08`, `AGENT-005`):
  - `start_quantpulse.bat`, `start_quantpulse.sh`, & `backend/app/core/launcher_helper.py`: Created local-`.venv`-only single-process launchers enforcing `EXECUTION_MODE=PAPER_ONLY`, binding `127.0.0.1:8000` serving `frontend/dist/`, and opening the browser cleanly once loopback port `8000` is listening.
  - `backend/benchmarks/__init__.py` & `backend/benchmarks/run_phase10_benchmark.py`: Implemented reproducible 200-symbol NSE F&O isolated benchmark (Parquet seed, DuckDB `LIVE`/`BACKTEST` cap checks, `MockBrokerAdapter` + `FeedWorker` + `CandleAggregator` burst, 200-symbol Sahil 5-Param scan, 50-query Chart Inspector latency probe, concurrent `ProcessPoolExecutor` 10k-MC Backtest + `/api/v1/system/health` ping, and `psutil` RSS telemetry).
  - `backend/tests/test_benchmark_phase10.py`: Added 3 verification tests for launcher safety invariants, browser-readiness helper timeout, and benchmark target compliance.
### Changed
- **[Antigravity]** `backend/app/routers/screener.py`, `backend/app/routers/system.py`, & `backend/app/routers/backtest.py`: Parameterized Chart DuckDB SQL (`SEC-004`), replaced per-row Pandas `.iloc` indexing in `_load_chart_payload_sync` with array serialization (`p95` chart query improved from `258.63 ms` -> `28.13 ms`), moved `data/` disk sizing off the event loop in `/api/v1/system/health`, and isolated `POST /api/v1/backtest/run` into a bounded `ProcessPoolExecutor(max_workers=1)` (`ARCH-002` — health `p95` during backtest improved from `305.17 ms` -> `17.93 ms`).
- **Verified Checks & Measured 200-Symbol Hardware Benchmark (`task-856`):**
  - `.\.venv\Scripts\ruff.exe check backend` -> `All checks passed!`
  - `.\.venv\Scripts\mypy.exe backend/app backend/benchmarks` -> `Success: no issues found in 55 source files`
  - `.\.venv\Scripts\pytest.exe -v` -> `108 passed`
  - `npm run typecheck`, `npm test` (`5 passed`), `npm run build` (`269ms`, zero warnings)
  - `run_phase10_benchmark` (`200` symbols, `90` bars/TF, `2000` WS ticks, `50` chart queries, `10000` MC runs): `rss_live_200sym_mb=215.41 MB` (peak `218.10 MB`, ceiling `350 MB`), `chart_query_p50_ms=23.43 ms`, `chart_query_p95_ms=28.13 ms` (ceiling `100 ms`), `health_during_bt_p95_ms=17.93 ms` (ceiling `100 ms`), `dropped_overflow_ticks=0`, `duckdb_live_memory_limit=244.1 MiB` (`threads=2`), `duckdb_backtest_memory_limit=488.2 MiB`, `parquet_footprint_mb=3.66 MB`.

## [0.10.0-phase9] - 2026-11-27
### Added
- **[Antigravity]** **Phase 9 — Backtest Lab (Screen 3), Risk & Paper Journal (Screen 4), Data Lake Health (Screen 5) & Backend Startup Schema Ensure** (`UI-001`–`UI-006`, `BT-004`–`BT-006`, `RISK-001`–`RISK-006`, `ARCH-003`–`ARCH-005`):
  - **Screen 3 — Backtest Lab & Monte Carlo (`frontend/src/components/BacktestLab.tsx`, `frontend/src/components/BacktestChartsSvg.tsx`):**
    - 4 TradingView-style tabs (`Overview`, `Performance Summary`, `List of Trades`, `Properties`), 6 summary KPI cards, SVG Equity Curve & Monte Carlo 10,000-run percentile fan (`Sim. P(Quit Streak)` + i.i.d. note), 12-metric `All / Long / Short` table, frozen reproducibility hashes, survivorship disclosure, and April 1, 2026 Cost & Slippage Drawer (`0.05%` Futures Sell STT / `0.10%` CNC default, brokerage, slippage, optional DP charge, MC mode/runs/seed).
  - **Screen 4 — Risk Circuit Breaker & Paper Journal (`frontend/src/components/RiskJournalScreen.tsx`):**
    - 4-stage `INDIFFERENT / ALERT / REACT / QUIT` monitor with 30-loss lock status, toggleable 13-tier heuristic matrix, strictly empty guided CAPA unlock form (`UI-006` #4), Paper Trade Journal displaying `Breakeven-Trailed` badges (`RISK-006`) and `-1 SL PENALTY` vs `PASS`, manual close action, formula-safe `.xlsx` export, Groww CSV upload (`<= 25 MB`), and `risk_audit_log` trail.
  - **Screen 5 — Groww Connection, Telemetry & Data Lake Health (`frontend/src/components/DataLakeHealthScreen.tsx`):**
    - Write-only BYOK OS Credential Manager form (`SEC-001`), WS live queue/tick/drop counters, toggleable `DEC-07` 15s active Chart Quote Polling, Laptop 8 GB RAM RSS/DuckDB/disk telemetry, interactive `data/` Storage Cap Slider (`0.5–20.0 GB`), SQLite hot backup trigger, `V2 Planned` broker slots (`Zerodha Kite`, `Dhan HQ`, `Upstox`), and opt-in Desktop/Telegram alert toggles (`SEC-008`).
  - **App Wiring, Lazy Chunking, API Extensions & 5-Screen Smoke Tests (`frontend/src/`):**
    - Extended `frontend/src/types/api.ts` & `frontend/src/api/client.ts`; removed Phase 9 preview badges in `frontend/src/components/AppShell.tsx`; code-split Screens 3–5 via `React.lazy` in `frontend/src/App.tsx`; expanded `frontend/src/App.test.tsx` to 5 full-stack smoke tests verifying all 5 screens across loading, empty, stale-feed, and `QUIT`-lock states.
### Fixed
- **[Antigravity]** `backend/app/models/database.py`, `backend/app/main.py`, & `backend/tests/test_api_security.py`: Added idempotent `ensure_database_schema()` invoked inside FastAPI `_lifespan()` so clean first-boot startups serve `/api/v1/backtest/runs`, `/api/v1/paper/trades`, `/api/v1/risk/state`, and `/api/v1/screener/watchlists` `200 OK` without manual pre-migration.
- **Verified Checks:**
  - `npm run typecheck` (`tsc --noEmit`) -> `0` errors
  - `npm test` (`vitest run`) -> `5 passed` (`src/App.test.tsx` in `1718ms`)
  - `npm run build` (`vite build`) -> zero warnings (`279ms`, lazy Screen 3–5 chunks + `451.58 kB` core bundle in `frontend/dist/`)
  - `.\.venv\Scripts\ruff.exe check backend` -> `All checks passed!`
  - `.\.venv\Scripts\mypy.exe backend/app` -> `Success: no issues found in 52 source files`
  - `.\.venv\Scripts\pytest.exe -v` -> `105 passed`

## [0.9.0-phase8] - 2026-11-27
### Added
- **[Antigravity]** **Phase 8 — Frontend Shell, Opportunity Screener & Multi-Pane Lightweight Charts v5** (`UI-001`–`UI-006`, `SRC-11`):
  - **Local Frontend Tooling & Design Tokens (`frontend/`):**
    - `frontend/package.json` & `frontend/package-lock.json`: User-approved (`AGENT-002`) local-only install in `frontend/node_modules/` (`152.67 MB`): `react@19.3.1`, `react-dom@19.3.1`, `lightweight-charts@5.3.0`, `lucide-react@1.81.0`, `vite@8.4.0`, `@vitejs/plugin-react@6.3.0`, `typescript@7.0.2`, `tailwindcss@4.3.5`, `@tailwindcss/vite@4.3.5`, `vitest@5.1.2`, `@testing-library/react@16.3.3`, `@testing-library/dom@10.4.2`, `jsdom@31.0.1`.
    - `frontend/tsconfig.json`, `frontend/vite.config.ts`, `frontend/vitest.config.ts`, `frontend/index.html`, `frontend/src/vite-env.d.ts`, `frontend/src/index.css`: Strict TypeScript (`tsconfig.json`), Vite dev proxy to `127.0.0.1:8000`, Obsidian Dark Bento CSS custom properties (`#0B0F17`, `#111827`, `#1F2937`, `#10B981`, `#06B6D4`, `#F59E0B`, `#EF4444`), tabular monospace utility `.tabular-mono`, and high-contrast keyboard focus rings (`UI-005`).
  - **Shared API Client, WebSocket & Safe Shortcuts (`frontend/src/`):**
    - `frontend/src/types/api.ts` & `frontend/src/constants/styles.ts`: Typed FastAPI `/api/v1/*` and `/ws/live` contracts, 5 Sahil MTF style definitions (`Trend / Invest`, `Positional`, `Swing Core`, `Day Trading`, `Scalping`), and `en-IN` currency/number formatters.
    - `frontend/src/api/client.ts`: Injectable `QuantPulseApiClient` bootstrapping per-boot `X-QuantPulse-Token` from `/api/v1/system/session` before mutating requests and retrying once on CSRF rotation.
    - `frontend/src/hooks/useQuantPulseWs.ts`: Reconnecting `/ws/live?token=...` hook updating per-symbol LTP ticks and explicit `isFeedStale` health state.
    - `frontend/src/hooks/useSafeShortcuts.ts`: `UI-004` keyboard navigation (`J/K`, `1-5`, `/`, `T`) ignored inside editable controls (`<input>`, `<textarea>`, `<select>`, `contenteditable`) and never submitting orders via keyboard.
  - **Obsidian Dark Shell, Operational Banners & Screens 1–2 (`frontend/src/components/`):**
    - `frontend/src/components/AppShell.tsx` & `frontend/src/components/OperationalBanners.tsx`: Persistent `PAPER MODE • PAPER_ONLY` pill, 5-screen navigation rail (Screens 1–2 live, Screens 3–5 Phase 9 previews with live health counters), feed stale banner, `QUIT (0.0R)` circuit-breaker banner, `REACT (0.5R)` alert, and `DEC-06` Options Regime Alert banner.
    - `frontend/src/components/ScreenerDashboard.tsx` & `frontend/src/components/PaperTradeTicket.tsx`: Opportunity Screener (`LONG` & `SHORT`, `3-TF` score, `ADX(14)`, `RSI(5)`, `OBV` filter, live LTP), loading skeletons, empty watchlist CTA, mini-chart preview, and Paper Trade Ticket with live `/api/v1/risk/size-preview` 2-lot calculation, inline 0-lot rejection, and `QUIT`/stale guards.
    - `frontend/src/components/LightweightChartPanel.tsx` & `frontend/src/components/ChartInspector.tsx`: Multi-pane TradingView Lightweight Charts v5 (`attributionLogo: true`, Candles + `EMA20`/`EMA50` + `Modified BB` + horizontal Buy/Sell Stop, SL, Target lines; Pane 1 `RSI(5)`; Pane 2 toggleable `OBV`/`ADX(14)`), explicit `OBV: PENDING CLOSE` badge on forming bars, Sahil 5-Parameter HUD, and headless canvas fallback.
    - `frontend/src/App.tsx`, `frontend/src/main.tsx`, `frontend/src/App.test.tsx`: Application wiring and 4 Vitest + Testing Library component tests.
- **SOLID / Architectural Notes:** `QuantPulseApiClient` uses injected `fetch` (`Dependency Inversion`); `LightweightChartPanel` isolates `lightweight-charts` canvas lifecycle from page business logic; `PaperTradeTicket` reuses shared sizing & safety logic cleanly across Screens 1 and 2 (`AGENT-013`).
- **Verified Checks:**
  - `npm run typecheck` (`tsc --noEmit`) -> `0` errors
  - `npm test` (`vitest run`) -> `4 passed` (`src/App.test.tsx`)
  - `npm run build` (`vite build`) -> built `frontend/dist/` (`dist/index.html` `0.60 kB`, CSS `24.63 kB`, JS `449.66 kB`) in `338ms`
  - FastAPI static `frontend/dist/` check on `http://127.0.0.1:8000` -> `/` `200`, `/api/v1/system/session` `200`, `/api/v1/system/health` `200`
  - `.\.venv\Scripts\ruff.exe check backend` -> `All checks passed!`
  - `.\.venv\Scripts\mypy.exe backend/app` -> `Success: no issues found in 52 source files`
  - `.\.venv\Scripts\pytest.exe -v` -> `105 passed`

## [0.8.0-phase7] - 2026-11-27
### Added
- **[Antigravity]** **Phase 7 — FastAPI REST/WS Hub, Loopback Security & System Health Telemetry** (`ARCH-001`, `SEC-002`–`SEC-007`, `DEC-07`):
  - **Logging, Lockfile & Loopback Security (`backend/app/core/`):**
    - `backend/app/core/logging_setup.py`: Added `redact_secrets()`, `RedactingJSONFormatter`, and `configure_logging()` with secret-redacting rotating JSON logs (`RotatingFileHandler`, `maxBytes=10MB`, `backupCount=5`) that redact Bearer/JWT tokens prior to key-value secrets.
    - `backend/app/core/lockfile.py`: Added `SingleInstanceLock` (`data/quantpulse.lock`) using atomic `os.O_CREAT | os.O_EXCL`, stale PID detection/cleanup via `psutil.pid_exists`, and `SingleInstanceLockError`.
    - `backend/app/core/security.py`: Added pure-ASGI `LoopbackSecurityMiddleware` enforcing loopback `ALLOWED_HOSTS` (`127.0.0.1:8000`, `localhost:8000`, `127.0.0.1`, `localhost`), `ALLOWED_ORIGINS`, `Sec-Fetch-Site` validation, constant-time `X-QuantPulse-Token` auth on mutating HTTP methods (`POST`/`PUT`/`PATCH`/`DELETE`) and WebSocket `/ws/live` (`?token=` or header), plus security response headers (`nosniff`, `DENY`, `no-referrer`).
  - **Runtime Container & API Routers (`backend/app/services/`, `backend/app/routers/`, `backend/app/main.py`):**
    - `backend/app/services/runtime_state.py`: Added `AppRuntimeState` wiring `session_token`, `BaseBrokerAdapter`, `CandleAggregator`, `FeedWorker`, and `ActiveChartQuotePoller`.
    - `backend/app/routers/system.py`: Implemented `/api/v1/system/{session,health,settings,credentials,backup,alerts/test}` endpoints including `psutil` RSS, DuckDB/storage health, WS status, dropped tick counters, and `DEC-07` settings toggle.
    - `backend/app/routers/screener.py`: Implemented `/api/v1/screener/{watchlists,signals,scan}` and `/api/v1/charts/{exchange}/{segment}/{interval}/{symbol}` serving DuckDB bars merged with provisional forming candles (`EMA20`, `EMA50`, Modified Bollinger Bands, `RSI5`, `OBV`, `ADX14`, and `PENDING_CLOSE` state).
    - `backend/app/routers/risk.py`: Implemented `/api/v1/risk/{state,size-preview,unlock-capa}`.
    - `backend/app/routers/paper.py`: Implemented `/api/v1/paper/{trades,stage,trades/{trade_id}/close,export,import-csv}`.
    - `backend/app/routers/ws.py`: Implemented `/ws/live` streaming live ticks from `FeedWorker` through `CandleAggregator`.
    - `backend/app/routers/backtest.py`: Added `GET /api/v1/backtest/runs` alongside `POST /api/v1/backtest/run`.
    - `backend/app/main.py`: Updated `create_app(...)` with `LoopbackSecurityMiddleware`, lifespan PID lockfile + rotating logging + clean worker shutdown, all 6 routers, and conditional static `frontend/dist/` mounting.
  - **Tests (`backend/tests/`):**
    - `backend/tests/test_api_security.py`: Added 5 gate tests covering Host allowlist, cross-origin POST/CSRF rejection, `DEC-07` settings toggle, `/ws/live` auth/rejection & streaming, `/api/v1/system/health`, clean OpenAPI schema routes, conditional `frontend/dist/` static serving, redacting rotating JSON logs, and PID lockfile enforcement/stale cleanup.
    - `backend/tests/test_backtest_mc.py`: Updated `TestBacktestAPIRoute` `TestClient` to use `base_url="http://127.0.0.1:8000"` and pass `X-QuantPulse-Token` from `/api/v1/system/session`.
- **SOLID / Architectural Notes:** Pure-ASGI `LoopbackSecurityMiddleware` isolates transport/CSRF security from business routers; `AppRuntimeState` decouples runtime singletons from FastAPI globals; `routers/` act as thin adapters delegating domain math and persistence to services/repositories (`AGENT-013`).
- **Verified Checks:**
  - `.\.venv\Scripts\ruff.exe check backend` -> `All checks passed!`
  - `.\.venv\Scripts\mypy.exe backend/app` -> `Success: no issues found in 52 source files`
  - `.\.venv\Scripts\pytest.exe backend/tests/test_api_security.py -v` -> `5 passed`
  - `.\.venv\Scripts\pytest.exe -v` -> `105 passed`

## [0.7.0-phase6] - 2026-11-27
### Added
- **[Antigravity]** `backend/app/journal/paper_simulator.py`: Tick-driven `PaperTradingSimulator` (`BUY_STOP`, `SELL_STOP`, `BUY_LIMIT`, `SELL_LIMIT`, explicit `SIMULATED FILLS` badge, `PAPER-001`–`PAPER-003`), SQLite `paper_trades` auto-journal, `-1` behavioral SL penalty for non-gap losses exceeding `1.05 * planned_r` (`PAPER-004`), `RiskEngineService` integration, and `QUIT` circuit-breaker blocking (`RiskCircuitBreakerError`).
- **[Antigravity]** `backend/app/journal/excel_exporter.py`: `sanitize_spreadsheet_cell()` prefixing dangerous leading `=`, `+`, `-`, `@`, `\t`, `\r` text cells with `'` (`SEC-006`), atomic 4-sheet `openpyxl` exporter (`Trade_Log`, `12_Metric_Audit` live formulas, `Risk_Circuit_Tracker`, `Monthly_Heatmap`, `PAPER-005`), and `<= 25 MB` Groww CSV importer (`import_groww_pnl_csv`).
- **[Antigravity]** `backend/app/journal/alerts.py`: Opt-in `AlertService` & `TelegramAlertSink` disabled by default (`SEC-008`, `PAPER-006`) with privacy scrubbing (`sanitize_alert_text`) stripping account IDs, net worth, and secret tokens.
- **[Antigravity]** `backend/tests/test_paper_journal.py`: 6 Phase 6 gate tests verifying tick lifecycle + Lot 1 partial exit, `QUIT` circuit-breaker staging block, `-1` behavioral penalty vs `GAP_EVENT` exclusion, spreadsheet formula-injection escaping + live `12_Metric_Audit` `.xlsx` formula integrity, 25 MB CSV import guards, and privacy-scrubbed opt-in alerts.

### Verified
- **[Antigravity]** `.\.venv\Scripts\pytest.exe backend/tests/test_paper_journal.py -v` → **6/6 passed** (2.98s); `.\.venv\Scripts\pytest.exe -v` → **100/100 passed** (5.92s); `.\.venv\Scripts\ruff.exe check backend` → **0 errors**; `.\.venv\Scripts\mypy.exe backend/app` → **0 issues (43 files)**.

## [0.6.0-phase5] - 2026-11-27
### Added
- **[Antigravity]** `backend/app/backtest/cost_engine.py`: Effective-dated `IndianCostEngine` reading `config/cost_schedules.yaml` (`effective_from: 2026-04-01`: Cash Delivery `0.10%` STT B&S, Cash Intraday `0.025%` sell STT, Equity Futures `0.05%` sell STT, Options V2 `0.15%` sell STT, NSE txn, SEBI, Stamp, 18% GST, optional DP, configurable slippage, Cost Drawer overrides, `BT-004`).
- **[Antigravity]** `backend/app/backtest/metrics.py`: All 12 enumerated Sahil P&L Audit metrics (`compute_12_metric_audit`) + `compute_split_performance()` (`All | Long | Short`) with `ddof=1` sample SD, `scipy.stats.skew(bias=False)`, `Mean <= 0` CV guard (`"Negative Mean"`), and zero-denominator `None` guards (`BT-005`).
- **[Antigravity]** `backend/app/backtest/monte_carlo.py`: Seeded 10,000-run vectorized NumPy Monte Carlo (`bootstrap` + `permutation`, `fixed_R` + `compounded_OBS`) reporting 5th–95th percentile equity bands, 95th/99th drawdown, and simulated empirical streak probabilities (`BT-006`).
- **[Antigravity]** `backend/app/backtest/engine.py`: Look-ahead-free `BacktestEngine` enforcing conservative same-bar SL-before-Target, gap-through SL fills (`Open +/- slippage`), 2-lot replay with `Breakeven-Trailed Stop` & Pivotal ATR runner trailing, survivorship warnings, SHA-256 `data_hash`, and 4-tab TradingView payload (`BT-001`–`BT-003`).
- **[Antigravity]** `backend/app/routers/backtest.py` & `backend/app/main.py`: FastAPI `POST /api/v1/backtest/run` executing backtest + Monte Carlo off the event loop (`ARCH-002`) and persisting frozen reproducibility records into SQLite `backtest_runs` (`BT-002`).
- **[Antigravity]** `backend/tests/test_backtest_mc.py`: 8 Phase 5 gate tests verifying April 2026 costs, hand-calculated 12-metric audit + negative-mean guard, seeded 10k bootstrap & permutation Monte Carlo, same-bar SL-first + gap-through SL + 2-lot BE trail, and `POST /api/v1/backtest/run`.

### Changed
- **[Antigravity]** `backend/app/models/database.py`: Bound `_write_locks` via `WeakKeyDictionary` per running asyncio event loop so TestClient & multi-loop async callers never collide on `asyncio.Lock`.

### Verified
- **[Antigravity]** `.\.venv\Scripts\pytest.exe backend/tests/test_backtest_mc.py -v` → **8/8 passed** (3.07s); `.\.venv\Scripts\pytest.exe -v` → **94/94 passed** (5.31s); `.\.venv\Scripts\ruff.exe check backend` → **0 errors**; `.\.venv\Scripts\mypy.exe backend/app` → **0 issues (40 files)**.

## [0.5.0-phase4] - 2026-11-27
### Added
- **[Antigravity]** `backend/app/risk/matrix.py`: Verbatim 13-tier Statistical Risk Management Matrix (`21%`–`81%`, `OAS = 10 * Quit`), `resolve_risk_tier()` enforcing the 30-loss lock rule (`RISK-002`, `DEC-03`), and `compute_one_r()` supporting `DEC-02` Option A exact `Capital / OAS` default plus optional rounded OBS% / dedicated risk-capital modes.
- **[Antigravity]** `backend/app/risk/sizer.py`: `calculate_position_size()` enforcing Cash `floor(qty/2)` 2-lot splits, `max_notional_pct`, `max_concurrent_positions`, Futures `min(2, ...)` lot cap, `DEC-04` Option A single-lot fallback warnings & 0-lot rejection, and `QUIT` lock enforcement; plus `evaluate_breakeven_trailed_stop()` (`RISK-006` labeled `"Breakeven-Trailed Stop"` with residual-risk disclosure).
- **[Antigravity]** `backend/app/risk/circuit_breaker.py`: Persistent SQLite `RiskEngineService` (`INDIFFERENT 1.0R -> ALERT -> REACT 0.5R -> QUIT 0.0R Hard Lock`), single-win reset restricted to `INDIFFERENT`/`ALERT` (`RISK-004`), 2-win recovery in `REACT`, immutable `risk_audit_log` transitions, and mandatory CAPA unlock validation.
- **[Antigravity]** `backend/tests/test_risk_engine.py`: 19 Phase 4 gate tests verifying all 13 matrix rows verbatim, 30-loss lock, Cash/Futures sizer & fallbacks, Breakeven-Trailed Stop, full circuit-breaker transition matrix, SQLite restart persistence, and CAPA unlock audit trail.

### Changed
- **[Antigravity]** `config.yaml`, `backend/app/core/config.py`: Added `max_notional_pct: 20.0` and `max_concurrent_positions: 5` under `risk:` (`RISK-003`).

### Verified
- **[Antigravity]** `.\.venv\Scripts\pytest.exe backend/tests/test_risk_engine.py -v` → **19/19 passed** (2.10s); `.\.venv\Scripts\pytest.exe -v` → **86/86 passed** (3.79s); `.\.venv\Scripts\ruff.exe check backend` → **0 errors**; `.\.venv\Scripts\mypy.exe backend/app` → **0 issues (34 files)**.

## [0.4.0-phase3] - 2026-11-27
### Added
- **[Antigravity]** `backend/app/indicators/technical.py`: Pure NumPy/Pandas deterministic indicators (`STRAT-001`, `DATA-006`) — Wilder's RMA, `ATR(5/14)`, `ADX(14)`/`DMI(14)` with 28-bar warm-up & zero-denominator `NaN` guards, SMA-seeded `EMA(20/50)`, `SMA(20/21)`, `Modified Bollinger (20, 1.0 SD)`, `RSI(5)` with edge guards (`0.0`/`50.0`/`100.0`), `Stochastic(5)`/`StochRSI` (`HH==LL -> 50.0`), `CCI(20)`, closed-bar `OBV` (`is_closed=False` -> `NaN`/`PENDING_CLOSE`), `check_obv_divergence()` (20–60 bar swing Long/Short filter), and `Decimal`-exact `round_to_tick()`.
- **[Antigravity]** `backend/app/strategy/mtf.py`: Causal multi-timeframe alignment (`filter_closed_htf_bars`, `align_htf_to_exec`) strictly enforcing `htf.bar_close_time <= exec_bar.bar_close_time` and excluding provisional bars (`STRAT-002`).
- **[Antigravity]** `backend/app/strategy/price_action.py`: Deterministic Rank #5 triggers (`DEC-05` Option A) — Hammer, Piercing, Doji+Gap-Up (Long) / Shooting Star, Dark Cloud, Doji+Gap-Down (Short) + N-bar swing-pivot Fibonacci `38.2%`/`61.8%` classification; macro patterns kept as manual tags.
- **[Antigravity]** `backend/app/strategy/sahil_5param.py`: `BaseStrategy` protocol + `STRATEGY_REGISTRY` (`AGENT-013`), `STYLE_MATRIX` across all 5 runnable styles (`STRAT-004`), `compute_3tf_ema_score()` (`STRAT-005`), `evaluate_options_regime_alert()` (`STRAT-006` / `DEC-06` Option A banner only), symmetric Long+Short `Sahil5ParamStrategy` (`STRAT-003`), ADX `<20`/`20-25`/`>75` precedence, and `PROVISIONAL` bar gating.
- **[Antigravity]** `backend/tests/test_sahil_strategy.py`: 15 Phase 3 gate tests covering Wilder warm-up/edge cases, causal HTF alignment, deterministic candlesticks/Fib, golden Long & Short signals, future-bar mutation invariance, OBV divergence rejections, provisional gating, Options regime banner, 3-TF EMA scoring, and ADX precedence/style scope guards.

### Verified
- **[Antigravity]** `.\.venv\Scripts\pytest.exe backend/tests/test_sahil_strategy.py -v` → **15/15 passed** (0.92s); `.\.venv\Scripts\pytest.exe -v` → **67/67 passed** (3.36s); `.\.venv\Scripts\ruff.exe check backend` → **0 errors**; `.\.venv\Scripts\mypy.exe backend/app` → **0 issues (31 files)**.

## [0.3.0-phase2] - 2026-11-27
### Added
- **[Antigravity]** `backend/app/core/rate_limiter.py`: Independent category-aware async token-bucket rate limiters (`AUTH`, `LIVE_DATA`, `NON_TRADING`, `ORDERS`) enforcing per-second, per-minute, and per-day caps (`DATA-004`).
- **[Antigravity]** `backend/app/core/credentials.py`: OS Credential Manager store via `keyring`/DPAPI (`KeyringCredentialBackend`, `InMemoryCredentialBackend` protocol) and 1-token-per-IST-trading-day `CredentialService` (`SEC-001`, `DATA-005`).
- **[Antigravity]** `backend/app/brokers/base.py`: Broker-agnostic `BaseBrokerAdapter` ABC, normalized domain dataclasses (`CandleBar`, `InstrumentRecord`, `QuoteSnapshot`, `TickEvent`, `OrderRequest`, `OrderResponse`), and `enforce_paper_only_guard()` raising `PaperOnlyGuardError` (`PRD-001`, `PRD-005`, `DATA-001`).
- **[Antigravity]** `backend/app/brokers/mock_adapter.py`: Deterministic Liskov-substitutable offline `MockBrokerAdapter` (`AGENT-013`).
- **[Antigravity]** `backend/app/brokers/groww_adapter.py`: Isolated `growwapi 1.5.0` adapter (`DATA-001`) implementing daily cached auth, `httpx`-based `fetch_instruments()` avoiding `../instruments.csv` path escape (`AGENT-001`), chunked `get_historical_candles()` (`30d`/`90d`/`180d`, `DATA-002`), `get_expiries()`, `get_contracts()`, `get_quote()`, LTP-only `GrowwFeed.subscribe_ltp()` (`tsInMillis` + `ltp`), and `PaperOnlyGuardError` order guards.
- **[Antigravity]** `backend/app/services/candle_aggregator.py`: LTP-only `CandleAggregator` never synthesizing volume/OI, dropping out-of-order ticks, logging `>3000 ms` clock drift, flagging `STALE` after `>15s` silence in NSE market hours, emitting `ClosedBarBoundary` events, and supporting `DEC-07` Option B mid-candle quote snapshots on the active chart bar.
- **[Antigravity]** `backend/app/services/feed_worker.py`: Non-blocking `FeedWorker` running blocking `consume()` in a daemon thread with bounded `queue.Queue(maxsize=10000)`, drop-oldest overflow counter, and exponential reconnect backoff + jitter (`ARCH-002`, `DATA-004`).
- **[Antigravity]** `backend/app/services/reconciler.py`: `ClosedBarReconciler` (`DEC-07` Option A), toggleable `ActiveChartQuotePoller` (`DEC-07` Option B, 15s single active Chart Inspector symbol), `InstrumentSyncService` (`DATA-003` SQLite upsert rejecting missing `exchange_token`), and `HistoricalBackfillService`.
- **[Antigravity]** `backend/tests/test_broker_and_feed.py`: 17 Phase 2 gate tests (zero live network calls) verifying static `growwapi` import boundary, zero deprecated endpoint usage, `PaperOnlyGuardError` across adapters, daily token caching, independent rate buckets, mocked historical chunking & LTP WS decoding, daemon feed backpressure, non-synthesized volume/OI, stale-feed detection, closed-bar reconciliation + toggleable `DEC-07` polling, and instrument SQLite upsert.

### Changed
- **[Antigravity]** `pyproject.toml`, `requirements.lock`: User-approved (`AGENT-002`) install of `growwapi>=1.5.0,<1.6` (`1.5.0`) + transitive deps (`certifi` adjusted to `2025.11.12`) and added `growwapi` to `mypy` overrides.
- **[Antigravity]** `config.yaml`, `backend/app/core/config.py`: Added `live_quote_polling_enabled` (`false` default) and `quote_poll_interval_sec` (`15`) under `feed:` per approved `DEC-07`.

### Verified
- **[Antigravity]** `.\.venv\Scripts\pytest.exe backend/tests/test_broker_and_feed.py -v` → **17/17 passed** (2.35s); `.\.venv\Scripts\pytest.exe -v` → **52/52 passed** (3.18s); `.\.venv\Scripts\ruff.exe check backend` → **0 errors**; `.\.venv\Scripts\mypy.exe backend/app` → **0 issues (27 files)**.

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
