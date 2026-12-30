# QuantPulse — Local Quantitative Trading Workstation (`v2.6.1`)

> **📘 Brand new to QuantPulse?** Read the **[Complete Visual User Guide & Live Walkthroughs →](docs/USER_GUIDE.md)** — covers every screen, how to read RSI divergence pills and badges, and 2 real NSE F&O examples (`HDFCBANK` actionable setup & `CUB` trap avoided).

> **V1 Execution Hard Lock (`PAPER_ONLY`):** Real-money broker order endpoints are strictly blocked at the config, adapter, service, and UI layers (`PaperOnlyGuardError`). QuantPulse runs live market-data ingestion (optional Groww BYOK) and opt-in alerts alongside **simulated paper fills** only.

**QuantPulse** is a single-user, local-first, white-box quantitative trading workstation built for **NSE Cash Equities** and **NSE Equity/Index Futures** on a modest Windows laptop (HP Victus, 8 GB RAM, constrained SSD). Everything runs natively inside a single Python `FastAPI` + `Uvicorn` process serving the built `Vite + React` terminal UI, REST APIs, and WebSocket live stream on **`http://127.0.0.1:8000`** — **no Docker, Redis, PostgreSQL, Elasticsearch, or Electron**.

---

## Quick Start & Daily Sync Commands

> **Prerequisites:** Python **3.12+** (tested on `3.13.7`) with local virtualenv at `./.venv/`. **Node.js + npm** is only needed to rebuild `./frontend/dist/` after frontend edits. Run all commands from the repository root (`d:\QuantPulse\QuantPluse`).

### 1. Start, Unlock (`data\quantpulse.lock`) & Restart QuantPulse
```powershell
# Windows — recommended one-click launcher (locks PAPER_ONLY & opens browser)
.\start_quantpulse.bat

# Direct PowerShell launch (foreground server without auto-opening browser)
$env:EXECUTION_MODE='PAPER_ONLY'; .\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --workers 1
```
- **macOS / Linux:** `./start_quantpulse.sh`
- Open **`http://127.0.0.1:8000`**. After restarting the server, press **`Ctrl+Shift+R`** in an existing tab so the browser picks up the new session token.

**File Lock (`data\quantpulse.lock` — `SingleInstanceLockError`):**
QuantPulse writes an atomic PID lockfile at `data\quantpulse.lock` (`{"pid": ..., "started_at_utc": ...}`, `backend/app/core/lockfile.py`) to stop two instances from corrupting SQLite/Parquet files or double-minting Groww tokens. Dead-PID lockfiles from a crash are cleaned up automatically on startup; if startup still reports the lockfile is held, either another QuantPulse instance is running or Windows reused that PID for another app.

```powershell
# 1. Inspect the lockfile PID and check what is listening on port 8000
Get-Content data\quantpulse.lock -ErrorAction SilentlyContinue
Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | Select-Object OwningProcess

# 2. Verify <PID> is actually Python/QuantPulse before stopping it (do NOT blindly kill unrelated PIDs)
Get-CimInstance Win32_Process -Filter "ProcessId = <PID>" | Select-Object ProcessId, Name, CommandLine
Stop-Process -Id <PID> -Force

# 3. Remove the stale lockfile and restart cleanly
Remove-Item data\quantpulse.lock -Force -ErrorAction SilentlyContinue
.\start_quantpulse.bat
```
- **macOS / Linux unlock & restart:** `cat data/quantpulse.lock`, verify the PID (`ps -p <PID> -o pid,cmd`), stop it (`kill <PID>`), remove the lock (`rm -f data/quantpulse.lock`), then run `./start_quantpulse.sh`.
- **Safe deletion rule:** Never delete `data\quantpulse.lock` while a QuantPulse server is actively writing to `data\quantpulse.db` or Parquet files — stop the owning QuantPulse process first.

### 2. Daily EOD Sync & Backfill — Official NSE Bhavcopy (`₹0`, Zero Auth, Recommended)
Downloads official NSE Legacy & UDiFF Bhavcopy ZIPs directly into `./data/` with resumable checkpoints in `data/bhavcopy_state.json`. Recent `404`s (`today` / `yesterday`) are **never permanently checkpointed**, so re-running is safe (NSE typically publishes daily ZIPs around `18:00–19:30 IST`).

```powershell
# Cash + Futures (CM & FO) — recent window (auto-rebuilds 1W & 1M)
.\.venv\Scripts\python.exe -m backend.scripts.backfill_nse_bhavcopy --start 2026-12-24 --end 2026-12-30 --segment BOTH

# Cash + Futures — multi-year resumable backfill (optional: --symbols RELIANCE,TCS,SBIN)
.\.venv\Scripts\python.exe -m backend.scripts.backfill_nse_bhavcopy --years 5 --segment BOTH

# Historical F&O Options lake (ATM +/- 5 strikes, 2 nearest expiries, isolated checkpoint)
.\.venv\Scripts\python.exe scripts\backfill_options_history.py --days 14
.\.venv\Scripts\python.exe scripts\backfill_options_history.py --start 2020-01-01 --end 2026-12-31
```
- **One-click UI option:** In **Screener**, keep **EOD Source** set to **`NSE (Default)`** and click **`Sync EOD (NSE)`** (switch to **`Groww`** only if you want BYOK `1D` backfill from a connected Groww session).

### 3. Split-Adaptive Self-Healing Sync (`YFinance` + Lot Sizes & Margins)
```powershell
# Sync active F&O universe with overlap-drift split auto-heal, lot sizes & NSE margins
.\.venv\Scripts\python.exe scripts\daily_sync.py

# Inspect last 5 bars + corporate-action ledger for one symbol, or target a subset
.\.venv\Scripts\python.exe scripts\daily_sync.py --verify-symbol RELIANCE
.\.venv\Scripts\python.exe scripts\daily_sync.py --symbols CANBK,RELIANCE
```
- *Difference:* `daily_sync.py` uses split-adjusted **YFinance** bars for drift detection & auto-healing, whereas `backfill_nse_bhavcopy.py` / `backfill_options_history.py` pull **official NSE Bhavcopy ZIPs**.

### 4. Data Lake Health Audit & Utilities
```powershell
# Verify OHLC integrity, overnight price cliffs, golden split checks & disk usage
.\.venv\Scripts\python.exe scripts\audit_db_consistency.py
```
- Manual corporate-action overrides can be pinned in `config/corporate_actions_overrides.csv`.
- **Other helpers:** `scripts\backfill_and_heal_db.py`, `scripts\benchmark_screener.py`, `scripts\capture_docs_screenshots.py`.
- **Optional Groww BYOK:** Store keys via **Data Lake → Save API Secrets** (Windows Credential Manager; never returned by API or logged).

---

## Workstation Tour (Live `1440×900` Screenshots · `v2.6.1`)

### 1. Screener (`ALL_STRATEGIES` Single-Pass F&O Scan)
![QuantPulse Screener ALL-Strategies Mode](assets/screenshots/01_screener_all_strategies.png)
*224 active F&O symbols scanned in **`10.0s`** with NIFTY regime banner (`DRIFT >50/200, <20`), `TIER S` / `WAIT_BREAKOUT` / `3x` confluence badges, and split-view mini chart.*

### 2. Setup Advisor (Rule-by-Rule Verdict & Sizing — Live Example #1: `HDFCBANK`)
![QuantPulse Setup Advisor — HDFCBANK](assets/screenshots/02_setup_advisor_live_example.png)
*Deterministic 4-state verdict (`ENTER / CONFIRMED`), exact Entry/SL/TP1/Lot sizing, Dual-TF RSI(14) divergence priority card, and PASS/WAIT/FAIL checklist.*

### 3. Charts (3-Pane Chart Inspector with TradingView-Style RSI Divergence Pills)
![QuantPulse 3-Pane Chart Inspector](assets/screenshots/03_chart_inspector_divergences.png)
*`RELIANCE 1D` with solid green **`Bull`** / red **`Bear`** and outlined **`H-Bull`** / **`H-Bear`** divergence pills, shaded `40–60` RSI band, OB/OS tints, yellow `SMA(14)` signal line, `EMA(20/50/200)`, and `ADX/+DI/-DI`.*

### 4. Inline Editable Indicators (`👁️` / `⚙️` Popover — Persisted in `localStorage`)
![QuantPulse Inline Editable Indicator Popover](assets/screenshots/04_chart_inline_indicator_editor.png)
*Unclipped floating popover with debounced `Inputs` (`RSI Length`, `RSI-MA`, `40–60` band, `Active RSI` vs `RSI 14` divergence source, `Mirror Lines on Price`) and 60 fps `Style` swatches, color picker, and independent line widths.*

### 5. Backtest Lab (Audit-Backed Presets, Trade Chart & April 2026 Costs)
![QuantPulse Backtest Lab](assets/screenshots/05_backtest_lab_presets.png)
*`HAL 1D` under **`GFS Advance SL4 (Q2/Q4)`**: 6 marked trades, `Net Profit ₹16,808 (1.68%)`, `PF 1.35`, `Max DD -2.88%`, April 1, 2026 Futures STT (`0.05%`), slippage & expiry rollover controls.*

### 6. Paper Book & 13-Tier Statistical Risk Circuit Breaker
![QuantPulse Paper Book and Risk Matrix](assets/screenshots/06_paper_book_risk_matrix.png)
*Simulated fills journal, `INDIFFERENT / ALERT / REACT / QUIT` state bar, `OBS / OAS` tracking, `1R` sizing cap, CAPA unlock panel, CSV/XLSX export, and safe delete modal.*

### 7. Strategies Playbook (`2020–2026` Verified Benchmarks)
![QuantPulse Strategies Playbook](assets/screenshots/07_strategies_playbook.png)
*Live introspected strategy catalog paired with 2020–2026 NSE F&O audit benchmarks (`MASTER MTF Custom` `PF 2.25`, `MASTER 5-Param MTF` `PF 2.13`), deployment windows, and must-follow rules.*

### 8. Data Lake Health & Storage Caps
![QuantPulse Data Lake Health](assets/screenshots/08_data_lake_health.png)
*`0.331 / 2.0 GB` ZSTD Parquet lake, `86` tracked corporate actions (`BOSCHLTD` auto-healed), `224` F&O lot sizes, `18,999` margin entries, write-only secrets hygiene, and laptop RAM/disk telemetry.*

> See **[`docs/USER_GUIDE.md`](docs/USER_GUIDE.md)** for **Live Example #2 (`CUB` — Trap Avoided)** (`assets/screenshots/09_live_example_2_trap_avoided.png`).

---

## What's New (`v2.3` → `v2.6.1`)

- **`v2.6 / v2.6.1` — TradingView-Style RSI Divergence Callouts & Inline Editable Indicators:**
  - Lightweight Charts v5 `ISeriesPrimitive` canvas suite (`RsiBandShadePrimitive`, `RsiDivergencePrimitive`, `PriceDivergencePrimitive`): neutral `40–60` shaded band, OB/OS green/red tints, yellow `RSI-MA` signal line, solid/dashed trendlines, and clamped `"Bull"` / `"Bear"` / `"H-Bull"` / `"H-Bear"` pill badges.
  - Inline legend eye/gear controls + unclipped `IndicatorSettingsPopover` (`250 ms` debounced inputs, 60 fps style-only `useEffect` split, separate `divBull` / `divBear` line widths, `Active RSI` vs `Canonical RSI(14)` divergence source, `ChartFxConfig` `localStorage` migration).
  - Fixed microsecond Parquet timestamp unit conversion in `detect_rsi_divergences()` (`.dt.as_unit("s").astype("int64")`), restoring all divergences on Parquet-backed charts.
  - Added `AbortController` cancellation across Screener scans and `ChartInspector` fetches.
- **`v2.5 / v2.5.1` — 20–40× Screener Speedup & Unified Worker Pool:**
  - PyArrow tail-window `read_candles(..., tail_rows=...)`, `1500`-item / `120 MB` LRU cache, lazy TF loading (0 `1H` reads on positional scans), per-symbol shared divergence/PA cache, and `GFS SHORT` skip in `ALL_STRATEGIES`.
  - Unified bounded `ProcessPoolExecutor` (`backend/app/core/worker_pool.py`, `QUANTPULSE_WORKERS` clamped `1..8`, `BrokenProcessPool` recovery), vectorized `ema` / `wilder_rma` / `adx_dmi` (`3.4×` at 500 bars, `11.7×` at 1,500 bars), and bounded `512`-entry `OrderedDict` caches in `PaperTradingSimulator`.
- **`v2.4 / v2.4.1` — 2020–2026 Audit-Backed Presets & `ALL_STRATEGIES` Screener:**
  - Single-pass `ALL_STRATEGIES` F&O screener (`~10s` for `224` symbols), 5 verified Backtest Lab preset chips, and playbook cards across all 8 strategies.
- **`v2.3 / v2.3.1` — Universal Dual-TF RSI(14) Divergence & Interactive Setup Advisor:**
  - `+2..-2` divergence priority & advisory suggestions across all 8 strategies (zero V2.1 `sahil_5param` trade-count drift) plus `POST /api/v1/screener/evaluate` & dedicated `Setup Advisor` screen.

---

## Quick Reading Cheat Sheet

| Divergence Pill | Structure (Price / RSI) | Meaning |
|---|---|---|
| **Solid Green `Bull`** | Lower Low / Higher Low | Reversal / `LONG` tailwind |
| **Solid Red `Bear`** | Higher High / Lower High | Exhaustion / caution for longs, `SHORT` tailwind |
| **Outlined `H-Bull`** (dashed) | Higher Low / Lower Low | Uptrend pullback continuation |
| **Outlined `H-Bear`** (dashed) | Lower High / Higher High | Downtrend rally continuation |

**Dual-TF Priority Score:** **`+2`** (both TFs aligned) · **`+1`** (one TF aligned) · **`0`** (neutral) · **`-1`** (one TF opposing — caution) · **`-2`** (both TFs opposing — avoid). All divergences confirm strictly at **`pivot + 5`** closed bars (zero repaint / zero look-ahead).

👉 **Full badge glossary, indicator meanings, risk matrix & 2 live trade walkthroughs:** [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md)

---

## Architecture & Resource Budgets

```text
Browser (127.0.0.1:8000)
   │  REST (/api/v1/* + /api/catalog/* + CSRF) & WS (/ws/live, auto 1008 refresh)
   ▼
FastAPI + Uvicorn (1 native Python process, 127.0.0.1:8000)
   ├── Broker Layer (BaseBrokerAdapter)
   │     ├── GrowwBrokerAdapter  (SOLE module importing growwapi; PAPER_ONLY locked)
   │     ├── NSEBhavcopyClient   (Legacy <= 2024-07-05 & UDiFF >= 2024-07-08 EOD)
   │     └── MockBrokerAdapter   (offline/testing)
   ├── Shared Worker Pool (backend/app/core/worker_pool.py)
   │     └── Bounded ProcessPoolExecutor (default <= 4 workers, QUANTPULSE_WORKERS=1..8)
   ├── Live Feed Pipeline
   │     └── FeedWorker (backoff reconnect, drop-oldest queue maxsize=10000)
   │           └── CandleAggregator (IST 09:15–15:30 filter, provisional LTP bars)
   ├── Storage Layer (strictly local ./data/)
   │     ├── DuckDB + ZSTD Parquet (256 MB live / 512 MB backtest cap, 15:30 IST clamped)
   │     └── SQLite WAL (data/quantpulse.db, foreign_keys=ON, hot backups w/ cleanup)
   └── Engines
         ├── Vectorized Indicators & 8 Strategies (sahil_5param, master_mtf_custom, gfs_standard, gfs_advance + 4 scanners)
         ├── BacktestEngine + IndianCostEngine + Monte Carlo + XLSX/CSV Exporter
         └── PaperTradingSimulator (bounded 512-entry LRU) + 13-Tier RiskEngineService + Setup Advisor
```

| Budget | Configured Default (`config.yaml`) |
|---|---|
| DuckDB Memory | `256 MB` (live/scan) / `512 MB` (isolated backtest worker), `2` threads |
| Local `data/` Cap | `2.0 GB` (auto roll-up `1m -> 15m` after `90` days) |
| Free OS Disk Floor | `>= 500 MB` |
| Shared Worker Pool | `max(1, min(cpu_count - 1, 4))` (`QUANTPULSE_WORKERS` clamped `1..8`) |
| Feed Queue & Staleness | `10,000` ticks (drop-oldest), `STALE` after `15 s` silence in NSE hours |
| Live Rate Caps | Auth `5/day`, Live Data `4 req/s`, Non-Trading `8 req/s`, WS `200` symbols |

---

## Built-In Strategies (`backend/app/strategy/`)

| Key | UI Name | Audit Tier | Key Rules |
|---|---|---|---|
| `master_mtf_custom` | **MASTER MTF (Custom)** | `Tier S #1` | `daily_swing_low` SL (`4%–8%`), `TIER_1_2` ranked patterns, `ema_20_50_200` expansion gate, `2.0R` Lot-1, `block_opposing_divergence=true` |
| `sahil_5param` | **MASTER 5-Param MTF** | `Tier S #2` | Frozen V2.1 baseline: Wilder `ADX(14)` `(25, 75]`, `+DI > 25 / -DI < 20`, `RSI(5) <= 30` / Reclaim Hook, `ATR(5)`, OBV, R5 gate, `ema_50_200` |
| `gfs_advance` | **GFS Advance (RSI 60)** | `Tier A` | `1M → 1W → 1D` Grandfather-Father-Son `RSI(14) > 60` + `1D EMA(20)` + `ema_50_200` regime gate |
| `gfs_standard` | **GFS Standard (RSI 40)** | `Tier A` | `1M → 1W → 1D` Grandfather-Father-Son `RSI(14) > 40` pullback continuation + `ema_50_200` regime gate |
| `adx_3atr_swing` | **ADX + 3×ATR Swing** | Secondary | Single-TF fresh `ADX(14) > 25` cross with wide `3.0×ATR(14)` SL & `4.5×ATR(14)` target |
| `mod_bb_pullback` | **Mod BB (20, 1.0 SD)** | Secondary | ATH pullback to Modified BB midline (`ddof=0`) or pyramid ATH/ATL breakout |
| `range_retest` | **Range Breakout Retest** | Secondary | Tight 20-bar base breakout + Fib `38.2%/61.8%` pullback & candle trigger |
| `ema_score_leader` | **3-TF EMA Score (0–3)** | Secondary | Strict Monthly/Weekly/Daily `EMA(20/50)` alignment (`Monthly=1` Cash, `3/3` F&O) |

---

## April 1, 2026 Indian Cost Schedule (`config/cost_schedules.yaml`)

| Segment | Brokerage | STT | Exchange Txn | SEBI | Stamp Duty (Buy) | GST | DP Charge |
|---|---|---|---|---|---|---|---|
| Cash Delivery (`CNC`) | `min(₹20, 0.1%)`, min `₹5` | `0.10%` Buy & Sell | `0.00297%` | `0.0001%` | `0.015%` | `18%` | `₹13.50` + `18%` GST = `₹15.93`/sell |
| Cash Intraday (`MIS`) | `min(₹20, 0.1%)`, min `₹5` | `0.025%` Sell | `0.00297%` | `0.0001%` | `0.003%` | `18%` | None |
| Equity Futures (`NRML`/`MIS`) | Flat `₹20`/order | `0.05%` Sell | `0.00173%` | `0.0001%` | `0.002%` | `18%` | None |

**Accounting Identity:** `round(gross_pnl - total_charges, 2) == net_pnl` (rollover slippage folded into `gross_pnl`). NSE monthly expiry rollover automatically switches from **last Thursday** (pre-`2025-09-01`) to **last Tuesday** (on/after `2025-09-01`), with default `0.55%` Long carry basis or optional flat `₹/lot` override.

---

## Verification & Testing

```powershell
# Backend lint, strict typing & full test suite (405 tests as of 8536aa5)
.\.venv\Scripts\ruff.exe check backend scripts
.\.venv\Scripts\mypy.exe backend/app backend/benchmarks backend/data backend/scripts
.\.venv\Scripts\pytest.exe backend/tests -q --tb=short

# Frontend typecheck, Vitest suite (36 tests as of 8536aa5) & production build
npm --prefix frontend run typecheck
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

---

## Folder Documentation Index

| Area | Directory READMEs |
|---|---|
| **User Guide** | [`docs/USER_GUIDE.md`](./docs/USER_GUIDE.md) |
| **Backend Core** | [`backend/`](./backend/README.md) · [`backend/app/`](./backend/app/README.md) · [`backend/alembic/`](./backend/alembic/README.md) · [`backend/data/`](./backend/data/README.md) · [`backend/scripts/`](./backend/scripts/README.md) · [`backend/tests/`](./backend/tests/README.md) |
| **Backend Domains** | [`backtest/`](./backend/app/backtest/README.md) · [`brokers/`](./backend/app/brokers/README.md) · [`core/`](./backend/app/core/README.md) · [`indicators/`](./backend/app/indicators/README.md) · [`journal/`](./backend/app/journal/README.md) · [`models/`](./backend/app/models/README.md) · [`risk/`](./backend/app/risk/README.md) · [`routers/`](./backend/app/routers/README.md) · [`services/`](./backend/app/services/README.md) · [`storage/`](./backend/app/storage/README.md) · [`strategy/`](./backend/app/strategy/README.md) |
| **Config, Docs & Scripts** | [`config/`](./config/README.md) · [`docs/`](./docs/README.md) · [`scripts/`](./scripts/README.md) |
| **Frontend Terminal** | [`frontend/`](./frontend/README.md) · [`frontend/src/`](./frontend/src/README.md) · [`api/`](./frontend/src/api/README.md) · [`components/`](./frontend/src/components/README.md) · [`constants/`](./frontend/src/constants/README.md) · [`hooks/`](./frontend/src/hooks/README.md) · [`store/`](./frontend/src/store/README.md) · [`types/`](./frontend/src/types/README.md) |

---

## Governance & Rollback
- **Shared AI Agent Policy:** [`AGENTS.md`](./AGENTS.md) (`AGENT-001`–`AGENT-016`) and [`CLAUDE.md`](./CLAUDE.md)
- **Specs & Handoff:** [`docs/INDEX.md`](./docs/INDEX.md) · [`docs/MEMORY_CONTEXT.md`](./docs/MEMORY_CONTEXT.md) · [`docs/SESSION_STATE.md`](./docs/SESSION_STATE.md) · [`docs/OPEN_DECISIONS.md`](./docs/OPEN_DECISIONS.md) · [`docs/SOURCE_REGISTER.md`](./docs/SOURCE_REGISTER.md)
- **Changelogs:** [`CHANGELOG.md`](./CHANGELOG.md) · [`docs/CHANGELOG.md`](./docs/CHANGELOG.md)
- **Stable V2.1.0 Baseline Tag:** `v2.1.0-stable` (`d0d8c5f`)
- **Disclaimer:** QuantPulse is strictly for **research, backtesting, and simulated paper trading**. It is not investment advice and never places live broker orders.
