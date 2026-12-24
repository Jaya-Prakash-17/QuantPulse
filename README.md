# QuantPulse — Local Quantitative Trading Workstation (v1.0.0)

> **V1 Execution Hard Lock (`PAPER_ONLY`):** Real-money broker order endpoints are strictly blocked at the config, adapter, service, and UI layers (`PaperOnlyGuardError`). QuantPulse V1 runs live market-data ingestion (optional Groww BYOK) and opt-in alerts alongside **simulated paper fills** only.

**QuantPulse** is a single-user, local-first, white-box quantitative trading workstation built for **NSE Cash Equities** and **NSE Equity/Index Futures** on a modest Windows laptop (HP Victus, 8 GB RAM, constrained SSD). Everything runs natively inside a single Python `FastAPI` + `Uvicorn` process serving the built `Vite + React` terminal UI, REST APIs, and WebSocket live stream on **`http://127.0.0.1:8000`** — **no Docker, Redis, PostgreSQL, Elasticsearch, or Electron**.

---

## Highlights

- **Sahil Rohmehtra 5-Parameter MTF Engine (Long + Short):** Causal higher-timeframe alignment (`bar_close_time <= T`, zero look-ahead) across Trend (`1M/1W/1D`), Positional (`1W/1D/1H`), Swing (`1D/1H/1H`), Intraday (`1H/15m/5m`), and Scalp profiles.
- **5 Built-In White-Box Strategies:** `sahil_5param`, `adx_3atr_swing`, `mod_bb_pullback`, `range_retest`, and `ema_score_leader` — inspectable directly from the `Strategies (fx)` catalog.
- **TradingView Lightweight Charts v5:** Multi-pane terminal with `fx` indicator drawer (`EMA 20/50/200`, `SMA`, `ADX(14)/DMI`, `RSI(5/14)`, `Stoch(5)`, `ATR(5/14)`, `Modified BB(20, 1.0 SD)`, `OBV`), `250`-bar recursive warm-up, live crosshair OHLC legend, and strict `PROVISIONAL` vs `CONFIRMED` OBV gating.
- **Backtest Lab & 10,000-Run Monte Carlo:** Single-symbol split Trade Chart + **~223-stock F&O Portfolio Batch** leaderboard, April 1, 2026 Indian statutory cost engine, **NSE monthly F&O expiry rollover simulation**, 12-metric Sahil P&L audit, seeded bootstrap/permutation Monte Carlo, and SHA-256 data-hash reproducibility.
- **13-Tier Risk Matrix & Paper Journal:** Persistent `INDIFFERENT -> ALERT -> REACT -> QUIT` circuit breaker (30-loss lock per `(strategy, style)` with mandatory CAPA unlock), official NSE Clearing margins (`FOVOLT` + `C_VAR1`) vs Cash `100% CNC`, `DEC-02` risk capital mode, `-1` behavioral penalty tracking, and formula-injection-safe 4-sheet Excel export.
- **Self-Healing ₹0 Data Lake:** Official NSE Bhavcopy (`Legacy` + `UDiFF`) and Yahoo Finance (`auto_adjust=False`) historical backfill (`2020-01-01 -> present`), programmatic SQLite `corporate_actions` ledger (splits, bonuses, SPOS demergers, special dividends), 3-layer overlap/cliff self-healing sync, and official NSE `fo_mktlots.csv` lot sizes.
- **Audit Status:** All 39 verified findings across 5 audit passes resolved on `main` (`v1.0.0`, `223/223` pytest, `10/10` Vitest, `ruff` clean, `mypy` `71` files clean).

---

## Architecture & Resource Budgets

```text
Browser (127.0.0.1:8000)
   │  REST (/api/v1/* + CSRF + Host/Origin allowlist) & WS (/ws/live, auto 1008 refresh)
   ▼
FastAPI + Uvicorn (1 native Python process, 127.0.0.1:8000)
   ├── Broker Layer (BaseBrokerAdapter)
   │     ├── GrowwBrokerAdapter  (ONLY module importing growwapi; PAPER_ONLY locked)
   │     ├── NSEBhavcopyClient   (Legacy <= 2024-07-05 & UDiFF >= 2024-07-08 EOD)
   │     └── MockBrokerAdapter   (offline/testing)
   ├── Live Feed Pipeline
   │     └── FeedWorker (daemon thread + drop-oldest queue maxsize=10000 + backoff)
   │           └── CandleAggregator (IST 09:15–15:30 filter, provisional LTP bars, bounded deque)
   ├── Storage Layer (strictly local ./data/)
   │     ├── DuckDB + ZSTD Parquet (256 MB live / 512 MB backtest cap, 2 threads, UTC timestamps)
   │     └── SQLite WAL (data/quantpulse.db, foreign_keys=ON, hot backups w/ 7-snapshot retention)
   └── Engines
         ├── Indicators & 5 Strategies (shared causal MTF + runner_trail.py)
         ├── BacktestEngine (ProcessPoolExecutor max_workers=1) + IndianCostEngine + Monte Carlo
         └── PaperTradingSimulator + 13-Tier RiskEngineService + Safe Excel Exporter
```

| Budget | Configured Default (`config.yaml`) |
|---|---|
| DuckDB Memory | `256 MB` (live/scan) / `512 MB` (isolated backtest worker), `2` threads |
| Local `data/` Cap | `2.0 GB` (auto roll-up `1m -> 15m` after `90` days) |
| Free OS Disk Floor | `>= 500 MB` (ingestion halts cleanly below threshold) |
| Feed Queue & Staleness | `10,000` ticks (drop-oldest), `STALE` after `15 s` silence during NSE hours |
| SQLite Backups | Daily hot snapshots via `sqlite3.backup()`, keeps last `7` |
| Live Rate Caps | Auth `5/day`, Live Data `4 req/s`, Non-Trading `8 req/s`, WS `200` symbols |

---

## Quick Start

### Prerequisites
- **Python 3.12+** (tested on Python `3.13.7`) with local virtualenv at `./.venv/`
- **Node.js + npm** (only needed to rebuild `./frontend/dist/` after UI changes)

### 1. Launch QuantPulse (Windows — One Click)
Run from the repository root (`d:\QuantPulse\QuantPluse`):
```powershell
.\start_quantpulse.bat
```
- Uses `.\.venv\Scripts\python.exe` and serves the pre-built `frontend\dist\` bundle on `http://127.0.0.1:8000`.
- Hard-locks `EXECUTION_MODE=PAPER_ONLY` and opens your browser once `/api/v1/system/health` responds.
- **macOS / Linux:** `./start_quantpulse.sh`

### 2. Local Development Build (If Needed)
```powershell
# Rebuild frontend static bundle (served by FastAPI from frontend/dist/)
npm --prefix frontend run build
```

> **Note:** After pulling updates or finishing a backend/UI upgrade, close any existing `127.0.0.1:8000` QuantPulse window and re-run `start_quantpulse.bat` to load the new code.

---

## Data Setup & Daily Sync Guide

QuantPulse works **100% offline with ₹0 market data** via NSE Bhavcopy + Yahoo Finance (`auto_adjust=False`) and optionally upgrades to **live Groww BYOK quotes/candles**.

### Option A — ₹0 Self-Healing Historical Data Lake

> **Important:** Always run scripts from the **repository root** using **`.\.venv\Scripts\python.exe`** (not bare `python` and not from inside `scripts\`), so `yfinance`, `duckdb`, and `backend` imports resolve cleanly.

```powershell
# 1. Backfill 5-year NSE Bhavcopy EOD archives (resumable, Legacy + UDiFF)
.\.venv\Scripts\python.exe backend\scripts\backfill_nse_bhavcopy.py

# 2. Full 2020-present F&O healing swarm (1D/1W/1M/1H + corporate_actions ledger)
.\.venv\Scripts\python.exe scripts\backfill_and_heal_db.py

# 3. Audit price cliffs, volume continuity & golden split/bonus/demerger checks
.\.venv\Scripts\python.exe scripts\audit_db_consistency.py

# 4. Daily incremental update + self-healing split detector + NSE lots & margins sync
.\.venv\Scripts\python.exe scripts\daily_sync.py

# Inspect one symbol (last 5 bars + corporate_actions ledger rows)
.\.venv\Scripts\python.exe scripts\daily_sync.py --verify-symbol RELIANCE

# Sync specific symbols only
.\.venv\Scripts\python.exe scripts\daily_sync.py --symbols CANBK,RELIANCE
```

**How Incremental Sync Works:**
- Parquet partitions live at `data/parquet/{exchange}/{segment}/{interval}/{symbol}.parquet` (`ZSTD`, UTC `TIMESTAMPTZ`).
- `daily_sync.py` appends new bars and deduplicates strictly on `bar_open_time` — it does **not** rebuild the whole DB every day.
- **3-Layer Corporate-Action Protection:**
  1. **1-Bar Overlap Drift Detector (`> 2%` retroactive shift):** Queries splits/bonuses into SQLite `corporate_actions` and atomically re-backfills only that affected symbol (`AUTO_HEALED_SPLIT`).
  2. **Overnight Cliff Canary (`> 25%` unadjusted gap):** Flags `SPLIT_SUSPECT` in `symbol_health` so the screener blocks false signals until the upstream feed adjusts.
  3. **Manual Override Registry:** Pin edge-case demergers/splits in `config/corporate_actions_overrides.csv` (never overwritten by automated fetches).

*(Because Parquet is binary columnar storage, Notepad cannot read `.parquet` files directly — inspect data via the **Charts / Data Lake** screens, `--verify-symbol`, or DuckDB/Python.)*

### Option B — Live Groww BYOK Connection (Optional)
1. **Do NOT store secrets in `.env` for production use** — `.env` is gitignored and strictly for non-secret dev overrides (see `.env.example`).
2. Store your Groww **API Key + API Secret (or TOTP Secret)** in **Windows Credential Manager** via the app's **Data Lake → Connect Groww** flow (or `keyring` / `backend/app/core/credentials.py`).
3. QuantPulse caches one daily token per IST trading day, runs `InstrumentSyncService`, starts `FeedWorker`, reconciles closed bars into Parquet, and upgrades the UI badge from **`EOD MODE`** to live status.
4. Even without Groww credentials (or when Groww's free tier lacks intraday history), QuantPulse runs cleanly in **`EOD MODE`** on your local Parquet lake.

---

## How to Use QuantPulse (All 5 Screens + `fx` Catalog)

Press **`Ctrl+K`** anywhere to open the Command Palette.

### 1. Opportunity Screener (Default Screen)
1. Choose **Strategy** (`Sahil 5-Param MTF`, `ADX + 3xATR Swing`, `Mod BB (20, 1.0 SD)`, `Range Breakout Retest`, `3-TF EMA Score (0-3)`), **Style** (`Trend`, `Positional`, `Swing`, `Intraday`, `Scalp`), **Segment** (`CASH` / `FNO`), and **Universe** (`NSE F&O Universe` default, Nifty 50/100, or custom watchlist).
2. Click **Scan** — the **Active Scan Context Strip** pins the exact strategy, timeframes (`Trend -> Momentum -> Execution`), universe, and feed mode.
3. Inspect each row's **`[TF]`-badged columns**, **Trade Trigger Date** (formation bar IST date + next-session `09:15 IST` entry plan), **expandable 5-Rank Audit** (`R1`–`R5`), and corporate-action badges (`SPLIT?` / `CORP_ACTION_PENDING`).
4. Click any row to open the **Split-Pane Chart Inspector** (`↑`/`↓` arrows step through picks without losing scan state, `← Back to Screener` preserves scroll/filters/results).
5. Use the **Paper Trade Ticket** to preview live position sizing:
   - Compares **NSE F&O SPAN+ELM margin** vs **Cash `100% CNC` delivery** and flags `INSUFFICIENT_MARGIN_FOR_1_LOT` separately from `OVERSIZED_FOR_ACCOUNT_CAPITAL`.
   - Enforces direction invariants (`LONG`: `BUY_STOP`/`BUY_LIMIT`, `SL < Entry < Target`; `SHORT`: mirrored) both client- and server-side (`HTTP 422`).
   - Enforces `max_concurrent_positions` (`HTTP 409`) and `QUIT` circuit-breaker lock (`HTTP 403`).

### 2. Chart Inspector & `fx` Indicators / Strategies Catalog
- **TradingView Lightweight Charts v5** with `fx` drawer to toggle and customize `EMA`, `SMA`, `Modified BB`, `RSI(5/14)`, `ADX(14)/DMI`, `Stoch(5)`, `ATR(5/14)`, `OBV`, `Volume`, and Fib overlays (persisted in browser storage).
- Forming live bars are tagged **`PROVISIONAL`** (`volume=NULL`, `oi=NULL`, `OBV: PENDING CLOSE`) — QuantPulse never fabricates volume/OI from LTP ticks.
- **Strategies (`fx`)** screen displays exact plain-English checklists, timeframes, defaults, and formulas pulled live from `/api/v1/catalog/{strategies,indicators}`.

### 3. Backtest Lab & 10,000-Run Monte Carlo

#### Running Single-Symbol vs F&O Batch Backtests
- **Single Symbol:** Top resizable **Trade Chart** (`1H | 1D | 1W | 1M` switcher + **Fit All Trades**) synchronized with the bottom 5-tab Strategy Tester (`Overview`, `Performance Summary`, `List of Trades`, `Risk & Monte Carlo`, `Properties`).
- **F&O Batch:** Tests all active NSE F&O stocks in one click (skips unused MC allocation for speed, forwards the exact same `cost_overrides`, `risk_capital_mode`, and rollover settings as single-symbol mode, and shows a diagnostic funnel: `signals • expired • sized-out • open MTM`). Click any ticker row to launch its single-symbol trade chart + 10k Monte Carlo.
- **Global Properties:** Click **Properties** in the top toolbar to tune `ADX`, `DI`, `Momentum Osc`, `ATR`, `Reclaim`, `Capital`, `Lot Size`, `STT`, `Brokerage`, `Slippage`, `DEC-02 Risk Capital Mode`, `MC Runs/Seed`, and **F&O Expiry Rollover** globally for both Single and Batch runs.
- **Stale-Style Warning:** If you switch the header style tab (e.g., `Swing` -> `Positional`) after a run, an amber badge warns `"Results from {style_profile} — click Run Backtest to refresh"`.

#### Slippage Units — Read Before Changing!
The toolbar always displays your active slippage pill (e.g., **`Slip: 2 ticks`** or **`Slip: 0.05%`**). Slippage is applied **per share/unit per leg** (entry and exit), **never** per order:

| Mode | UI Input | Backend Meaning | Example |
|---|---|---|---|
| `Ticks (× ₹0.05/sh)` | `2` | `2 × tick_size` | `₹0.10/sh` per leg (default) |
| `INR / share` | `0.10` | `₹0.10` per share/unit | Do **NOT** enter `100` unless you want ₹100/share slippage! |
| `% of price` | `0.05` (clamped `0%–5%`) | Divided by `100` → `0.0005` | `0.05%` of price per leg (`₹1.00/sh` on a `₹2,000` stock) |

Switching `Slippage Mode` automatically resets the value input to a safe default (`2` ticks / `0.10` ₹/sh / `0.05`%) so changing modes never accidentally triggers huge slippage.

#### Exact P&L Reconciliation Identity (`List of Trades`)
Every trade row shows **Net P&L** with **Gross** subtext right underneath, and hovering **Net P&L** displays the exact reconciliation tooltip:
```text
Price Gross - Rollover Slip - Total Charges = Net P&L
```
- `gross_pnl` stored in trade records already deducts `rollover_slippage`, so **`round(gross_pnl - total_charges, 2) == net_pnl`** holds strictly on closed and MTM trades.
- Entry and exit slippage are baked directly into filled entry/exit prices.
- `END_OF_SERIES_MTM` positions are shown in an amber banner and **excluded** from closed statistics and Monte Carlo.

#### April 1, 2026 Indian Statutory Cost Schedule (`config/cost_schedules.yaml`)

| Segment | Brokerage | STT | Exchange Txn | SEBI | Stamp Duty (Buy) | GST | DP Charge |
|---|---|---|---|---|---|---|---|
| Cash Delivery (`CNC`) | `min(₹20, 0.1%)`, min `₹5` | `0.10%` Buy & Sell | `0.00297%` | `0.0001%` | `0.015%` | `18%` | `₹13.50` + `18%` GST = `₹15.93`/sell |
| Cash Intraday (`MIS`) | `min(₹20, 0.1%)`, min `₹5` | `0.025%` Sell | `0.00297%` | `0.0001%` | `0.003%` | `18%` | None |
| Equity Futures (`NRML`/`MIS`) | Flat `₹20`/order | `0.05%` Sell | `0.00173%` | `0.0001%` | `0.002%` | `18%` | None |

#### NSE Monthly F&O Expiry Rollover Engine
- **Expiry Rule:** **Last Thursday** of the month prior to `2025-09-01`; **Last Tuesday** of the month on/after `2025-09-01`.
- Rolls open `FNO` positions on the last trading bar `<= expiry_date - 1 trading day`.
- Default carry basis: **`0.55%`** on `LONG`, `0.0%` conservative on `SHORT`, plus statutory 1-Sell + 1-Buy rollover legs (or override with a flat `₹/lot` stress test such as `3000`).

### 4. Risk Circuit Breaker & Paper Journal
- **13-Tier Risk Matrix:** Locked at `21%` accuracy (`OAS = 520`) until `>= 30` closed losses per `(strategy, style)`.
- **State Machine:** `INDIFFERENT (1.0R) -> ALERT (1.0R) -> REACT (0.5R) -> QUIT (0.0R, blocks new orders; closing already-open positions remains allowed)`.
- **CAPA Unlock:** Mandatory written review note logged to SQLite `risk_audit_log`.
- **Behavioral Discipline & Export:** Manual close supports `-1` penalty tagging (excluding `GAP_EVENT`). One-click **Export Excel** writes a 4-sheet `openpyxl` workbook with formula-injection protection and live Excel formulas in `12_Metric_Audit`.

### 5. Data Lake & Health
- Real-time telemetry: Python RSS vs `350 MB` target, DuckDB memory caps, `data/` footprint vs `2.0 GB` cap, free OS disk margin, WebSocket queue & drop counter.
- One-click controls: **Connect Groww**, **Sync Instruments**, **Sync NSE Lots**, **Sync NSE Margins**, **Trigger SQLite Backup** (offloaded off event loop, auto-cleans `.db.tmp` on error), and **Test Alert** (opt-in only, privacy-scrubbed).

---

## Built-In Strategies (`backend/app/strategy/`)

| Key | Name | Core Idea |
|---|---|---|
| `sahil_5param` | Sahil 5-Param MTF | 3-TF EMA alignment + Wilder `ADX(14)` `(25, 75]` & `+DI > 25 / -DI < 20` (mirrored Short) + `RSI(5) <= 30` / Reclaim Hook + `ATR(5)` entry/SL + closed-bar OBV divergence rejection + R5 confluence grade (`A+/A/B/C`) |
| `adx_3atr_swing` | ADX + 3×ATR Swing | Trend continuation with directional 3-TF EMA score and ATR volatility envelopes |
| `mod_bb_pullback` | Mod BB (20, 1.0 SD) | Pullback to Modified Bollinger (`ddof=0`) mid-band or causal ATH/ATL pyramid breakout (`entry = close`, `sl = mid`, `tgt = entry ± 1.5R`) |
| `range_retest` | Range Breakout Retest | Prior range break + retest with symmetric directional scoring |
| `ema_score_leader` | 3-TF EMA Score (0-3) | Strict Monthly/Weekly/Daily `EMA(20/50)` alignment (`Monthly == 1` Cash, `Score == 3` F&O; never falls back to exec-TF) |

---

## Verification & Testing

```powershell
# Backend lint, strict typing & full test suite (223 tests)
.\.venv\Scripts\ruff.exe check backend scripts
.\.venv\Scripts\mypy.exe backend/app backend/benchmarks backend/data backend/scripts
.\.venv\Scripts\pytest.exe backend/tests -v

# Frontend typecheck, Vitest suite & production build
npm --prefix frontend run typecheck
npm --prefix frontend test -- --run
npm --prefix frontend run build

# Full F&O smoke backtest across local Parquet lake
.\.venv\Scripts\python.exe scripts\smoke_backtest_fno.py
```

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `ModuleNotFoundError: No module named 'yfinance'` when running `daily_sync.py` | You ran global `python` or ran from inside `scripts\`. Return to repo root (`d:\QuantPulse\QuantPluse`) and run `.\.venv\Scripts\python.exe scripts\daily_sync.py`. |
| `EOD MODE` banner in UI | Normal when no Groww credentials are connected (or outside live session). Screening, charts, backtesting, and paper journaling all work on local Parquet. |
| `REJECT: OVERSIZED_FOR_ACCOUNT_CAPITAL` | Your `1R` risk budget cannot absorb 1 Futures lot at that SL distance. Use **Switch to CASH (Exact 1R Shares)** or increase capital/tighten setup. |
| `HTTP 409` staging a paper trade | `max_concurrent_positions` (default `5`) reached across `PENDING`/`OPEN`/`PARTIAL` trades — or attempted manual close on a non-`OPEN`/`PARTIAL` trade. |
| `HTTP 422` on sizing/staging | Direction vs SL/Target/order-type invariant failed (e.g., `LONG` with `SL >= Entry`). |
| `SPLIT_SUSPECT` / `CORP_ACTION_PENDING` badge | Safety quarantine preventing distorted indicator signals during an unadjusted corporate action. Re-run `daily_sync.py --verify-symbol <SYM>` or add a row to `config/corporate_actions_overrides.csv`. |
| Backtest shows unexpectedly huge losses | Check the **Slippage pill** (`Slip: ...`) in the toolbar! In `INR / share`, `100` means ₹100 per share (not ₹100 per order). Reset to `2 ticks` (`₹0.10/sh`). |
| Tab stuck disconnected after backend restart | Automatic in `v1.0.0` (`useQuantPulseWs` retries session refresh on WS close code `1008` with exponential backoff until the server is back). |

---

## Repository Layout

```text
QuantPluse/
├── backend/
│   ├── app/
│   │   ├── backtest/      # engine.py, cost_engine.py, metrics.py, monte_carlo.py
│   │   ├── brokers/       # base.py, groww_adapter.py (isolated!), nse_bhavcopy_adapter.py, mock_adapter.py
│   │   ├── core/          # config.py, credentials.py, security.py, time_utils.py, rate_limiter.py
│   │   ├── indicators/    # technical.py, registry.py
│   │   ├── journal/       # paper_simulator.py, excel_exporter.py, alerts.py
│   │   ├── models/        # database.py (SQLite WAL), tables.py
│   │   ├── risk/          # matrix.py (13-tier), sizer.py, circuit_breaker.py, nse_margin.py
│   │   ├── routers/       # backtest, catalog, paper, risk, screener, system, ws
│   │   ├── services/      # candle_aggregator.py, feed_worker.py, reconciler.py, runtime_state.py
│   │   ├── storage/       # duckdb_client.py, parquet_store.py, storage_guard.py, csv_importer.py
│   │   └── strategy/      # sahil_5param.py, swing_scanners.py, runner_trail.py, mtf.py, price_action.py
│   ├── data/              # corporate_actions.py, fno_lots.py, heal_engine.py
│   ├── scripts/           # backfill_nse_bhavcopy.py
│   └── tests/             # 223 deterministic pytest tests
├── frontend/              # React 19 + TypeScript + Tailwind v4 + Lightweight Charts v5 + Zustand
├── scripts/               # daily_sync.py, backfill_and_heal_db.py, audit_db_consistency.py, smoke_backtest_fno.py
├── config.yaml            # Runtime, DuckDB, storage, rate-limit & risk settings
├── config/
│   ├── cost_schedules.yaml             # Effective-dated April 1, 2026 Indian statutory rates
│   └── corporate_actions_overrides.csv # Manual split/bonus/demerger override registry
├── start_quantpulse.bat   # Windows one-click PAPER_ONLY launcher
├── start_quantpulse.sh    # macOS / Linux PAPER_ONLY launcher
├── AGENTS.md              # Canonical shared AI coding rules (AGENT-001 to AGENT-016)
├── CHANGELOG.md           # Root release & audit history
└── docs/                  # Canonical v2.0 spec suite, memory context & session state
```

---

## Documentation & Governance

- **Shared AI Coding Rules (Antigravity + Claude Code):** [`AGENTS.md`](./AGENTS.md) (`AGENT-001`–`AGENT-016`) and [`CLAUDE.md`](./CLAUDE.md)
- **Canonical Spec Index:** [`docs/INDEX.md`](./docs/INDEX.md)
- **Architecture & Domain Memory:** [`docs/MEMORY_CONTEXT.md`](./docs/MEMORY_CONTEXT.md)
- **Cross-Agent Session Log:** [`docs/SESSION_STATE.md`](./docs/SESSION_STATE.md)
- **Owner Decisions (`DEC-01`–`DEC-08`):** [`docs/OPEN_DECISIONS.md`](./docs/OPEN_DECISIONS.md)
- **Verified Regulations & External Rates:** [`docs/SOURCE_REGISTER.md`](./docs/SOURCE_REGISTER.md)
- **Changelogs:** [`CHANGELOG.md`](./CHANGELOG.md) and [`docs/CHANGELOG.md`](./docs/CHANGELOG.md)
- **Audit Register:** [`docs/DOCUMENTATION_AUDIT.md`](./docs/DOCUMENTATION_AUDIT.md)
- **Disclaimer:** QuantPulse V1 is strictly for **research, backtesting, and simulated paper trading**. It is not investment advice and does not place live broker orders.
