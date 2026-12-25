# QuantPulse — Local Quantitative Trading Workstation (`v2.2a`)

> **V1 Execution Hard Lock (`PAPER_ONLY`):** Real-money broker order endpoints are strictly blocked at the config, adapter, service, and UI layers (`PaperOnlyGuardError`). QuantPulse runs live market-data ingestion (optional Groww BYOK) and opt-in alerts alongside **simulated paper fills** only.

**QuantPulse** is a single-user, local-first, white-box quantitative trading workstation built for **NSE Cash Equities** and **NSE Equity/Index Futures** on a modest Windows laptop (HP Victus, 8 GB RAM, constrained SSD). Everything runs natively inside a single Python `FastAPI` + `Uvicorn` process serving the built `Vite + React` terminal UI, REST APIs, and WebSocket live stream on **`http://127.0.0.1:8000`** — **no Docker, Redis, PostgreSQL, Elasticsearch, or Electron**.

---

## Workstation Tour (Live `1440×900` Screenshots)

### 1. MTF F&O Screener (`MASTER MTF Custom` + `Candle Pattern` & `RSI Div` Badges)
![QuantPulse MTF F&O Screener](assets/screenshots/01_screener_dashboard.png)

### 2. Full 3-Pane Chart Inspector (`Patterns` & TradingView `RSI(14) Divergence`)
![QuantPulse Chart Inspector with Pattern and RSI Divergence Overlays](assets/screenshots/02_chart_inspector_rsi_div.png)

### 3. Backtest Lab (`MASTER MTF Custom` Trade Chart, `2.0R` Lot-1 & April 2026 Costs)
![QuantPulse Backtest Lab](assets/screenshots/03_backtest_lab_batch.png)

### 4. Paper Book & 13-Tier Statistical Risk Circuit Breaker
![QuantPulse Paper Book and Risk Circuit Breaker](assets/screenshots/04_paper_book.png)

### 5. Data Lake Health, Corporate-Action Ledger & Storage Caps
![QuantPulse Data Lake Health](assets/screenshots/05_data_lake_strategies.png)

---

## What's New in `v2.2a`

- **Ranked 10+10 Candlestick Pattern Engine (`backend/app/strategy/price_action.py`):** Tiered `T1/T2/T3` bullish & bearish reversal detectors (`MORNING_STAR`, `EVENING_STAR`, `BULLISH/BEARISH_ENGULFING`, `DRAGONFLY/GRAVESTONE_DOJI`, `HAMMER`, `SHOOTING_STAR`, `PIERCING`, `DARK_CLOUD`, `TWEEZER_BOTTOM/TOP`, `BULLISH/BEARISH_MARUBOZU`, `DOJI_GAP_UP/DOWN`, `BULLISH/BEARISH_HARAMI`, `INVERTED_HAMMER`, `HANGING_MAN`), 10-bar pullback context gate, `1H` flat-open engulfing tolerance (`0.10 × prev_range`), and toggleable confirmation modes:
  - **`high_break_stop` (default):** Pending Buy/Sell Stop at `Signal High + 1 tick` / `Low - 1 tick` (3-bar TTL).
  - **`close_above_high` (strict):** Emits `PULLBACK_READY (WAIT_CLOSE_CONFIRM)` until a subsequent bar closes beyond the pattern extreme without violating the opposite extreme.
- **New `MASTER MTF (Custom)` Strategy (`strategy_key="master_mtf_custom"`):** Side-by-side A/B comparison alongside untouched V2.1 **`MASTER 5-Param MTF`** (`strategy_key="sahil_5param"`), featuring:
  - **Swing Low/High SL:** `N`-bar swing extreme (`3..20`, default `7`) ± `0.25 × ATR(5)` buffer, floor `>= 1.0 × ATR(5)`, cap `<= 8.0%` (`SL_TOO_WIDE_EXCEEDS_MAX_PCT`).
  - **2.0R Lot-1 Target + Immediate BE:** Immediate Breakeven-Trailed Stop after Lot-1 exit, with switchable runner trail (`atr_pivot` vs causal 5-bar `daily_swing_low` ± `0.25 × Daily ATR(5)`).
  - **Candle Tier Filter (`OFF | TIER_1 | TIER_1_2 | ALL`)** and **Skip `15:15 IST` Closing-Bar Entries** across Screener, Single/Batch Backtest, Paper Book, and CSV/XLSX exports.
- **TradingView-Exact Strictly Causal RSI(14) Divergence (`backend/app/indicators/divergence.py`):** Regular & Hidden Bull/Bear (`REG_BULL`, `REG_BEAR`, `HID_BULL`, `HID_BEAR`; `pivot_left=5`, `pivot_right=5`, `range_lower=5`, `range_upper=60`, zero look-ahead confirmed strictly at `pivot_idx + 5`). Rendered as Screener badges, Backtest trade columns/exports, and toggleable Chart Inspector sub-pane overlays.
- **Complete 28-Folder Documentation:** Concise `README.md` inside every core backend, data, script, config, docs, and frontend module directory.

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
   ├── Live Feed Pipeline
   │     └── FeedWorker (backoff reconnect, drop-oldest queue maxsize=10000)
   │           └── CandleAggregator (IST 09:15–15:30 filter, provisional LTP bars)
   ├── Storage Layer (strictly local ./data/)
   │     ├── DuckDB + ZSTD Parquet (256 MB live / 512 MB backtest cap, 15:30 IST clamped)
   │     └── SQLite WAL (data/quantpulse.db, foreign_keys=ON, hot backups w/ cleanup)
   └── Engines
         ├── Indicators & 6 Strategies (sahil_5param, master_mtf_custom + 4 scanners)
         ├── BacktestEngine (ProcessPoolExecutor) + IndianCostEngine + Monte Carlo + XLSX/CSV
         └── PaperTradingSimulator + 13-Tier RiskEngineService + Safe Excel Exporter
```

| Budget | Configured Default (`config.yaml`) |
|---|---|
| DuckDB Memory | `256 MB` (live/scan) / `512 MB` (isolated backtest worker), `2` threads |
| Local `data/` Cap | `2.0 GB` (auto roll-up `1m -> 15m` after `90` days) |
| Free OS Disk Floor | `>= 500 MB` |
| Feed Queue & Staleness | `10,000` ticks (drop-oldest), `STALE` after `15 s` silence in NSE hours |
| Live Rate Caps | Auth `5/day`, Live Data `4 req/s`, Non-Trading `8 req/s`, WS `200` symbols |

---

## Quick Start

### Prerequisites
- **Python 3.12+** (tested on `3.13.7`) with local virtualenv at `./.venv/`
- **Node.js + npm** (only needed to rebuild `./frontend/dist/` after UI changes)

### Launch QuantPulse (Windows — One Click)
Run from the repository root (`d:\QuantPulse\QuantPluse`):
```powershell
.\start_quantpulse.bat
```
- Uses `.\.venv\Scripts\python.exe`, hard-locks `EXECUTION_MODE=PAPER_ONLY`, serves `frontend\dist\` on **`http://127.0.0.1:8000`**, and opens your browser when `/api/v1/system/health` is ready.
- **macOS / Linux:** `./start_quantpulse.sh`

### Daily ₹0 Data Sync (From Repo Root)
```powershell
.\.venv\Scripts\python.exe scripts\daily_sync.py
```
- Also available: `backend\scripts\backfill_nse_bhavcopy.py`, `scripts\backfill_and_heal_db.py`, `scripts\audit_db_consistency.py`, `scripts\daily_sync.py --verify-symbol RELIANCE`.
- Corporate-action overrides can be pinned manually in `config/corporate_actions_overrides.csv`.
- **Optional Groww BYOK:** Store keys via **Data Lake → Save API Secrets** (stored in Windows Credential Manager, never returned by API or logged).

---

## Built-In Strategies (`backend/app/strategy/`)

| Key | UI Name | Key Rules |
|---|---|---|
| `sahil_5param` | **MASTER 5-Param MTF** | Exact V2.1 baseline: 3-TF EMA alignment, Wilder `ADX(14)` `(25, 75]` & `+DI > 25 / -DI < 20` (mirrored Short), `RSI(5) <= 30` / Reclaim Hook, `ATR(5)` entry/SL, OBV divergence rejection, R5 grade (`A+/A/B/C`) |
| `master_mtf_custom` | **MASTER MTF (Custom)** | Ranked 10+10 candle patterns (`TIER_1_2` default), `high_break_stop` / `close_above_high`, Swing Low/High SL (`7` bars ± `0.25×ATR`, cap `<= 8%`), `2.0R` Lot-1, `daily_swing_low` / `atr_pivot` runner trail, `skip_last_15m_entries`, RSI(14) divergence badge |
| `adx_3atr_swing` | **ADX + 3×ATR Swing** | Single-TF fresh `ADX(14) > 25` cross with wide `3.0×ATR(14)` SL & `4.5×ATR(14)` target |
| `mod_bb_pullback` | **Mod BB (20, 1.0 SD)** | ATH pullback to Modified BB midline (`ddof=0`) or pyramid ATH/ATL breakout |
| `range_retest` | **Range Breakout Retest** | Tight 20-bar base breakout + Fib `38.2%/61.8%` pullback & candle trigger |
| `ema_score_leader` | **3-TF EMA Score (0–3)** | Strict Monthly/Weekly/Daily `EMA(20/50)` alignment (`Monthly=1` Cash, `3/3` F&O) |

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
# Backend lint, strict typing & full test suite (271 tests)
.\.venv\Scripts\ruff.exe check backend scripts
.\.venv\Scripts\mypy.exe backend/app backend/benchmarks backend/data backend/scripts
.\.venv\Scripts\pytest.exe backend/tests -v

# Frontend typecheck, Vitest suite (17 tests) & production build
npm --prefix frontend run typecheck
npm --prefix frontend test -- --run
npm --prefix frontend run build
```

---

## Folder Documentation Index (All 28 Modules)

| Area | Directory READMEs |
|---|---|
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
