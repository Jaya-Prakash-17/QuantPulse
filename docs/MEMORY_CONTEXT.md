# QuantPulse — Project Memory Context

> **Purpose:** Concise, verified shared architectural and domain memory for **Antigravity** and **Claude Code** sessions working in `d:\QuantPulse\QuantPluse`.
> **Canonical Sources:** Synthesized from `..\Documentation&Prompts\QuantPulseMasterProductSpecBookv2.pdf` (v2.0, 11 pages) and the canonical Markdown specs in [`docs/`](./INDEX.md) (verified `2026-11-26`).
> **Current Project Status:** **V2.1 Backtest & Data Reliability Upgrade + Phase 10 + Ultimate Master Upgrade + Audit Rounds #1–#8 COMPLETE on `main`** — All Phases 0–10, 4-Pillar Terminal Upgrade, NSE Clearing margins (`0004`), corporate-action SPOS demerger ledger (`0005`, `11/11` golden checks PASS), strict `MASTER` 5-Param math (internal `strategy_key = "sahil_5param"` preserved for DB/API compatibility; `reclaim_min_rsi=30.0`, shared `compute_directional_3tf_ema_score()`, `ATR(5)` exec-TF entries with Daily-ATR floor isolated strictly to Lot-2 `runner_trail.py`, `immediate_breakeven_on_lot1=True`), dynamic capital-scaled `max_futures_lots=None` + dual `realized_r`/`trade_r`, NSE monthly F&O expiry rollover (`skip_rollover_within_days=3`, Thu pre-`2025-09-01` / Tue on/after `2025-09-01`, `gross_pnl - total_charges == net_pnl`), vectorized `15:30 IST` intraday close clamp, blocked silent `lot_size=1` F&O fallback, default `0.05%` percent slippage, per-symbol `data_start`/`data_end` coverage, Audit Rounds #1–#11, paper delete/bulk-delete modal, idempotent causal EOD Parquet paper auto-simulation, formula-safe collision-proof `.xlsx`/`.csv` exports (incl. batch `All Trades Combined` + `Open Positions (MTM)`), chart zoom controls, IST trade dates/duration, and `Sahil` → `MASTER` UI rebrand verified (`242/242` pytest, `16/16` Vitest across 3 files, `tsc --noEmit` `0` errors, `vite build` `338ms`, `ruff` clean, `mypy` `72` files clean). Live Groww BYOK auth (API Secret OR TOTP) & self-healing NSE Bhavcopy/yfinance data lake run locally on `127.0.0.1:8000` (`start_quantpulse.bat` / `start_quantpulse.sh`).

---

## 1. Product Identity & Hard V1 Scope Boundaries
- **Product:** QuantPulse Local Trading Workstation — single-user, local-first, white-box quantitative trading app for a Windows laptop (target hardware: HP Victus, 8 GB RAM, constrained SSD). *(Note: the repository folder name on disk is `QuantPluse` while the product name is `QuantPulse`.)*
- **V1 Execution Lock (`PRD-001`, `AGENT-005`):** `EXECUTION_MODE=PAPER_ONLY` enforced at config, service, and UI layers. Live Groww market data and opt-in alerts are active; any broker order placement (`place_order`, `place_smart_order_gtt`, `place_smart_order_oco`) MUST raise `PaperOnlyGuardError`.
- **V1 In Scope (`PRD-002`):** NSE Cash Equities and NSE Equity/Index Futures for screening, charting, backtesting, paper trading, and SQLite/Excel trade journaling.
- **V1 Out of Scope (`PRD-003`, `STRAT-006`, `DEC-06`):** Options contract/strike selection, Greeks, option-chain backtesting, and SPAN margin simulation. Intraday 1H/2H `ADX < 20` vs `> 25` is surfaced strictly as a directional regime banner (`Regime Alert Only`).
- **V2 Smart Orders Constraint (`PRD-004`, `SRC-05`):** Groww Smart Orders (GTT/OCO) support `CASH` (`CNC` GTT / `MIS` OCO) and `FNO` (`NRML` existing positions) only; **COMMODITY (MCX) is unsupported by Groww**.
- **Regulatory Honesty (`PRD-006`, `SRC-08`, `SRC-09`, `DEC-01`):** Under SEBI's Feb 4, 2025 retail algo circular (full broker applicability April 1, 2026) and **NSE Circular 58/2026 (`NSE/INSP/77559`, 20 Nov 2026)**, Static IP access under "Tech-Savvy Retail Client" requires a signed undertaking confirming self-developed algos and waiving exchange Investor Grievance recourse for algo-logic losses. BYOK/white-box design does NOT automatically exempt V2/V3 commercial distribution or no-code marketplaces from SEBI/exchange empanelment or RA rules.

---

## 2. Single-Host Architecture, Data Stores & Security
- **Process Topology (`ARCH-001`, `AGENT-004`):** One native Python 3.12+ `FastAPI` + `Uvicorn` process serving `/api/v1/*`, `/ws/live`, and built static `Vite + React` (`frontend/dist/`) on `127.0.0.1:8000`. Heavy daemons (Docker, WSL2, PostgreSQL, Redis, Elasticsearch, Electron) are strictly prohibited.
- **Non-Blocking Concurrency (`ARCH-002`, `AUD-06`):** Blocking `GrowwFeed.consume()` runs inside a dedicated daemon `threading.Thread` pushing ticks into a bounded `queue.Queue(maxsize=10000)` (drop-oldest on overflow + dropped-tick counter). CPU-bound backtests and Monte Carlo runs execute inside a bounded `ProcessPoolExecutor(max_workers=1)` or worker thread.
- **DuckDB + Parquet Candle Lake (`ARCH-004`, `ARCH-005`, §2.2):**
  - Path: `data/parquet/{exchange}/{segment}/{interval}/{symbol}.parquet` (`ZSTD`), timestamps in UTC `TIMESTAMPTZ` (`bar_open_time`, `bar_close_time`, `open`, `high`, `low`, `close`, nullable `volume`, nullable `oi`, `is_closed`, `source` = `GROWW_HIST | GROWW_LTP_AGG`), converted to `Asia/Kolkata` (`IST`) at display boundaries.
  - DuckDB enforces `SET memory_limit='256MB'; SET threads=2;` during live screening and may burst to `512MB` ONLY inside isolated backtest worker runs.
  - Atomic writes via `*.parquet.tmp` -> `fsync` -> `os.replace()`; `storage_guard.py` enforces `>= 500 MB` free OS disk margin and `2.0 GB` default `data/` cap (auto roll-up `1m -> 15m` after 90 days).
- **SQLite Operational Store (`ARCH-003`, §2.3):** `data/quantpulse.db` with `PRAGMA journal_mode=WAL;`, `PRAGMA foreign_keys=ON;`, `PRAGMA busy_timeout=5000;`, serialized single-writer async lock, and daily `sqlite3.backup` (last 7 snapshots). Core tables (`0001`–`0003`): `watchlists`, `instruments`, `strategy_configs`, `screener_signals`, `paper_trades`, `risk_state`, `risk_audit_log`, `backtest_runs`, `corporate_actions`, `backfill_checkpoints`, `sync_events`, `symbol_health`, and `fno_lot_sizes`.
- **Lean Dependencies & Target Budgets (`ARCH-005`, `ARCH-006`, `DEC-08`):** Standardize on `NumPy` + `Pandas` (no Polars+Pandas overlap), pinned in `pyproject.toml` + lockfile. Phase 10 target benchmark (200 live symbols + 1 active chart tab): Python backend RSS `<= 350 MB`, browser tab `<= 200 MB` (total app budget target `< 450 MB` vs ~520 MB venv/UI), `data/` `<= 2.0 GB`, chart query `p95 <= 100 ms` — never claim pass without observed Phase 10 measurements.
- **Windows Security (`SEC-001`–`SEC-008`):** Secrets in Windows Credential Manager (`keyring`/DPAPI via Screen 5 or `CredentialService`; `.env` is strictly for optional `QUANTPULSE_*` non-secret local dev overrides, never called encrypted, never sent to browser); strict dynamic `Host` allowlist (`build_loopback_allowlists(settings.bind_port)` -> `127.0.0.1:<port>`, `localhost:<port>`), CORS/WS `Origin` validation, and per-boot CSRF/session token on mutating endpoints & `/ws/live`; Pydantic path/symbol validation (`..` & escapes blocked); parameterized SQL & React escaping; secret-redacting rotating JSON logs (10 MB x 5); CSV/Excel formula-injection prefixing (`'` on leading `= + - @ \t \r`); PID lockfile (`data/quantpulse.lock`); opt-in external alerts omitting account IDs/net worth. Residual risk disclosed: loopback binding does not isolate against malware under the same Windows user account.

---

## 3. Groww SDK & Canonical Live-Data Contract
- **Broker Isolation (`DATA-001`):** Only `backend/app/brokers/groww_adapter.py` may import `growwapi` (implementing `BaseBrokerAdapter`).
- **Historical Data (`DATA-002`, `AUD-02`, `SRC-03`):** Use `get_historical_candles`, `get_expiries`, and `get_contracts` (from 2020) — **NEVER** deprecated `get_historical_candle_data`. Chunking limits per request: `1m–5m` = 30d; `10m–30m` = 90d; `1H–1M` = 180d. Refresh daily Groww instruments CSV into SQLite `instruments` (`DATA-003`).
- **Per-Category Rate Buckets (`DATA-004`, `SRC-01`):**
  - Auth: 1 daily token via keyring (provider limit 30/min, 150/24h).
  - Live Data REST: app cap `4 req/sec`, `180/min` (provider `10/sec`, `300/min`).
  - Non-Trading REST: app cap `8 req/sec`, `300/min` (provider `20/sec`, `500/min`).
  - GrowwFeed WS: default `200` (`DEC-08`), hard cap `1,000` instruments.
- **LTP-Only Stream & Volume/OI Reconciliation (`DATA-006`, `AUD-01`, `SRC-04`, `DEC-07`):** `subscribe_ltp()` emits `tsInMillis` and `ltp` ONLY (no `volume`, `oi`, or `bid/ask`). Never synthesize volume/OI from ticks. Live forming bars set `is_closed = FALSE`, `volume = NULL`, `oi = NULL`, `bar_state = PROVISIONAL`. Within 5s after bar close, reconcile finalized `OHLC + Volume + OI` via `get_historical_candles()` and trigger confirmed-close evaluation + OBV. Drop out-of-order timestamps (`tsInMillis < last_ts`), flag `STALE` after `> 15s` silence during NSE market hours (`09:15–15:30 IST`), log clock drift if `> 3000 ms`.

---

## 4. Sahil 5-Param MTF Strategy & 13-Tier Risk State Machine
- **Indicator Math (`STRAT-001`):** Wilder's RMA (`alpha = 1/N`) for `ADX(14)` / `DMI(14)` (min 28 warm-up bars, zero-denominator `NaN` guards), `RSI(5)` (zero avg-loss -> `100.0`, zero avg-gain -> `0.0`), `ATR(5/14)` (tick-size rounded entries/SLs). Standard EMA(20/50) initialized on SMA, SMA(20/21), `Stoch(5)` (`HH==LL -> 50.0`), Modified BB `(20, 1.0 SD)`, closed-bar OBV (`is_closed=TRUE`). MTF strictly enforces `htf.bar_close_time <= exec_bar.bar_close_time` (`STRAT-002`).
- **5-Parameter Symmetric Long & Short Checklist (`STRAT-003`):**
  1. **Trend:** Long `ADX(14)>25` & `+DI>-DI` (or ATH above `EMA20>EMA50`); Short `ADX(14)>25` & `-DI>+DI` (or below `EMA20<EMA50`). Precedence: `ADX<20` no trend entries; `20<=ADX<=25` watchlist only; `ADX>75` exhaustion warning.
  2. **Momentum (1 TF below Trend):** Long `RSI(5)<30` or `Stoch(5)<20` (reject `RSI>70`); Short `RSI(5)>70` or `Stoch(5)>80` (reject `RSI<30`).
  3. **Volatility & S/R:** Long `Buy Stop = High + 1*ATR`, `Initial SL = Low - 1*ATR` (or `Close - 3*ATR` single-TF); Short `Sell Stop = Low - 1*ATR`, `Initial SL = High + 1*ATR` (or `Close + 3*ATR`), hard floor `>= 1*ATR`.
  4. **Volume (OBV):** 20–60 bar swing divergence rejection only (`HH + OBV LH` rejects Long; `LL + OBV HL` rejects Short) on closed bars.
  5. **Price Action (`DEC-05`):** Deterministic V1 triggers (Hammer/Shooting Star, Piercing/Dark Cloud, Doji+Gap, N-bar pivot Fib `38.2%/61.8%`); macro patterns (Cup & Handle, Saucer, Flag & Pole, Inv H&S) are manual journal tags.
- **5 Runnable Styles (`STRAT-004`–`005`):** Trend/Invest (Cash: M/W/D), Positional (Cash/Fut: W/D/D-1H), Swing Core (Fut: D/1H-D/1H-D), Day Trading (Alert-only/Intraday: 1H-2H/15m/3m-15m), Scalping (Fut: 15m/5m/1m-3m). Plus 3-TF EMA Scoring Matrix (`0–3`: `3` -> F&O+Cash, `1–2` -> Cash, `0` excluded).
- **13-Tier Risk Matrix (`RISK-001`–`006`):** Owner-specified heuristic (`21%` to `81%`, `OAS = 10 × Quit`, `R = Capital / OAS`; `9.52%–9.57%` geometric drawdown only under idealized zero-gap/cost/uncorrelated assumptions). Default locked at **`21%`** (`Indiff=16`, `Alert=24`, `React=33`, `Quit=52`, `OAS=520`, `OBS=0.19%`) until `>= 30` closed losing trades per `(strategy_key, style_profile)` (`DEC-03`). Persistent SQLite states: `INDIFFERENT (1.0R) -> ALERT -> REACT (0.5R) -> QUIT (0.0R Hard Lock)` requiring explicit `POST /api/v1/risk/unlock-capa` note. Futures capped at `min(2, ...)` lots (0 lots = reject); Cash 2-lot split `floor(qty/2)` with single-lot fallback (`DEC-04`). Lot 2 trailing labeled **`Breakeven-Trailed Stop`** (never "zero risk").

---

## 5. Backtester, Budget 2026 Indian Costs, Paper Journal & UI
- **Backtest Engine (`BT-001`–`003`, `BT-005`–`006`):** Conservative same-bar SL-before-Target, gap-through SL fills (`Open` +/- slippage), survivorship warnings, frozen reproducibility metadata (`data_hash`, `cost_schedule_version`, `random_seed`). Returns TradingView-style 4-tab report + all **12 enumerated P&L metrics** (`CV = NULL` when `Mean <= 0`, `ddof=1` sample SD, `scipy.stats.skew(bias=False)` Fisher-Pearson skewness) + seeded **10,000-run Monte Carlo** (bootstrap w/ replacement default + permutation option, empirical streak probabilities).
- **Effective-Dated Statutory Cost Schedule (`BT-004`, `AUD-03`, `SRC-06`, `effective_from: 2026-04-01` in `config/cost_schedules.yaml`):**
  - Cash Delivery: Brokerage `min(₹20, 0.1%)` (min ₹5), STT `0.10%` B&S, NSE `0.00297%`, SEBI `0.0001%` + IPFT, Stamp `0.015%` Buy, 18% GST, 2 ticks default slippage.
  - Cash Intraday: Brokerage `min(₹20, 0.1%)`, STT `0.025%` Sell, NSE `0.00297%`, Stamp `0.003%` Buy, 18% GST.
  - Equity Futures: Flat `₹20`/order, **STT `0.05%` Sell** (Budget 2026), NSE `0.00173%`, Stamp `0.002%` Buy, 18% GST, 2 ticks default slippage.
  - Equity Options *(V2)*: Flat `₹20`/order, **STT `0.15%` Sell premium** (Budget 2026), NSE `0.03503%`, Stamp `0.003%` Buy, 18% GST, `0.5%` default slippage.
- **Paper Sandbox & Journal (`PAPER-001`–`006`):** LTP simulated fills badged `SIMULATED FILLS`, SQLite journal auto-flags `behavior_penalty = -1` when `abs(net_pnl) > planned_r_rupees * 1.05` (excluding `GAP_EVENT`), formula-safe 4-sheet `openpyxl` export, Groww CSV import (`<= 25 MB`), opt-in alerts.
- **UI/UX (`UI-001`–`006`):** Obsidian Dark Bento (`#0B0F17`, `#111827`, `JetBrains Mono tabular-nums`, WCAG AA), Apache 2.0 `lightweight-charts` v5 (`addPane()`, `attributionLogo: true`), 5 screens (`01_screener_dashboard`..`05_datalake_health`), mandatory `PAPER MODE`, `STALE FEED (>15s)`, `QUIT` lock, loading/empty states, and safe keyboard shortcuts (disabled in inputs; never submit/stage orders).

---

## 6. Pending Owner Decisions (`DEC-01`–`DEC-08`) & Build Roadmap
| Gate | Decisions | V1 Safe Default in Spec |
| :--- | :--- | :--- |
| **Approved (`2026-11-27`)** | `DEC-07` (Live OBV reconciliation) | **Option A + Toggleable Option B in Settings:** Screener uses Option A (`get_historical_candles()` at close, OBV `PENDING_CLOSE` mid-bar); active Chart Inspector symbol supports toggleable `15s` `get_quote()` polling for live mid-candle volume |
| **V1 Default Applied (Ph 3)** | `DEC-05` (Price Action), `DEC-06` (Options scope) | Option A: Deterministic candles + swing-pivot Fib (manual macro tags); Options `1H/2H ADX` regime-alert only |
| **V1 Default Applied (Ph 4)** | `DEC-02` (Exact `Capital/OAS`), `DEC-03` (30-loss scope), `DEC-04` (1-lot fallback) | Option A: Exact `Capital/OAS` Conservative mode; 30 losses per `(strategy, style)`; 1-lot fallback allowed |
| **Before Phase 10** | `DEC-08` (Benchmark tier) | 200 live symbols + 1 active chart + 1 background screener |
| **Before V2/V3** | `DEC-01` (SEBI/NSE legal posture) | Personal-only Paper V1; legal counsel required before V2/V3 commercialization |

**Build Phases (`docs/08_AI_AGENT_BUILD_PROMPTS_AND_SAFETY.md`):**
`Phase 0` (Permission-gated `.venv`, configs) -> `Phase 1` (DuckDB/Parquet + SQLite WAL/FK) -> `Phase 2` (Groww Adapter + LTP Thread + Reconciler) -> `Phase 3` (Indicators + Sahil 5-Param Long/Short) -> `Phase 4` (13-Tier Risk + Sizer) -> `Phase 5` (Backtester + 2026 Cost YAML + 12 Metrics + 10k MC) -> `Phase 6` (Paper Simulator + Safe Excel + Alerts) -> `Phase 7` (FastAPI Security + Telemetry) -> `Phase 8` (Permission-gated `npm install` + React Shell + Screens 1–2) -> `Phase 9` (Screens 3–5 + Rebuild) -> `Phase 10` (200-symbol Benchmark + Launchers).
