# QuantPulse Documentation Changelog

Tracks revisions to the QuantPulse canonical specification suite (`docs/`), governance rules (`AGENTS.md`, `CLAUDE.md`), and architectural memory (`docs/MEMORY_CONTEXT.md`). Code/implementation changes are logged in [`../CHANGELOG.md`](../CHANGELOG.md).

## [2.0.82] - 2027-01-01
### Fixed & Added
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **Sync EOD (NSE) End-to-End Upgrade & UDiFF `TtlTradgVol` Fix** (`main`, off `3522ac4`) — fixed UDiFF `volume_contracts = vol` (removing erroneous `// lot_sz` floor division), added `GET /api/v1/screener/sync-status`, `auto_catchup` (up to `30d`), `FO_OPTIONS` self-healing, `clear_options_cache()`, `unpublished_dates` reporting, `data-freshness-pill`, `onDataSynced()` refresh, and auto-rescan preserving sync/warning banners. Verified `ruff` clean, `mypy` `2` files clean, `pytest` bhavcopy/options `31/31` (`5.80s`), `tsc` `0`, `vitest` `49/49` (`13/13`), `vite build` `545ms`.

## [2.0.81] - 2027-01-01
### Fixed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **Pro Charts Audit Fixes (`feat/charts-mtf-replay-drawings`, off `a76db34`)** — resolved 3 P1 bugs (mid-session `1D`/`1W`/`1M` intraday zero-lookahead slicing + full `1H`/`15m` ISO replay timestamps, `(exchange, segment, symbol, interval)` replay spine fetching across `1->3V` / TF switches, 60fps local drag preview with single `pointerup` Undo commit) and 5 P2 UI/UX bugs (right-axis-only `Auto` pill, `/` symbol-search shortcut, clamped blur-committing inline text input, live account capital in R/R `Size Preview`, `requestAnimationFrame` + equality-guarded range sync). Verified `ruff` clean, `mypy` `2` files clean, `pytest` replay+lookahead `14/14` (`8.17s`), `tsc` `0`, `vitest` `48/48` (`12/12`), `vite build` `602ms`.

## [2.0.80] - 2027-01-01
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **Pro Charts Upgrade (`feat/charts-mtf-replay-drawings`, off `5db2f20`)** — zero-lookahead MTF `as_of` replay slicer (`backend/app/storage/replay_slicer.py` + `GET /api/v1/charts/...` + `test_chart_mtf_replay.py`), `1`/`2V`/`3V`/`3L`/`4G` multi-chart layouts + granular sync (`qp_chart_layout_v1`), cross-TF drawings + Magnet + Undo/Redo (`qp_chart_drawings_v1`), `LengthStepper`, `>|` / `Auto` / PNG export, `onRegisterScreenshotRef` stabilization, and 8 new frontend tests (`ProChartsUpgrade.test.tsx`, `ChartReplayFlow.test.tsx`). Zero strategy/backtest parity edits. Verified `ruff` clean, `mypy` `2` files clean, `pytest` `413/413` (`50.40s`), `tsc` `0`, `vitest` `44/44` (`11/11`), `vite build` `601ms`.

## [2.0.79] - 2026-12-31
### Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **P1/P2 Code & UI Fixes from Real-Data E2E Audit (`quant-tester` @ `5888928`)** (off `1a2ff3f`) — aligned `equity_options.slippage.default_value` (`0.01`) with `OptionsBacktestConfig`, added `logger.debug` to 5 malformed-date `except ValueError` handlers, formatted `0`-loss `Profit Factor` as `"inf (No Losses)"` in batch exports, fixed offline `Feed: Live Groww` / `STREAMING` status badges, widened Screener split ratio (`69%/31%`), clarified `cumulative logged losses` in Paper Book, and added `test_e2e_audit_p1_p2_fixes.py`. Verified `ruff` clean, `mypy` `81` files, `407/408` full pytest + `3/3` targeted rerun (`live_db_count: 4`), `tsc` `0`, `36/36` Vitest, `vite build` `484ms`.

## [2.0.78] - 2026-12-30
### Changed
- **[Antigravity]** `README.md`, `docs/SESSION_STATE.md`: Promoted **Quick Start & Daily Sync Commands** (startup, `data\quantpulse.lock` unlock/restart guide grounded in `backend/app/core/lockfile.py`, official NSE Bhavcopy `CM`/`FO` + `OPTIONS` backfill, YFinance split-adaptive `daily_sync.py`, and `audit_db_consistency.py`) to the top of `README.md`, removed the duplicate lower `Quick Start` section, and updated documented suite counts to `405` backend / `36` frontend tests (observed at `8536aa5`).

## [2.0.77] - 2026-12-30
### Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **EOD Source Selector (`NSE` default vs. `Groww`) & Recent-`404` Checkpoint Fix** (off `177f9d9`) — added `source: "NSE" | "GROWW"` on `POST /api/v1/screener/sync-bhavcopy` + `eod-source-select` in `ScreenerDashboard.tsx`, fixed `nse_bhavcopy_adapter.py` so `404`s for `today`/`yesterday` are never permanently checkpointed, synced `2026-12-29` `FO`+`OPTIONS` (`224` rows, `bad=0`, `OPTIONS max=2026-12-29`), left `2026-12-30` un-checkpointed until post-close publication. Verified `405/405` pytest, `mypy` `81` files, `ruff` clean, `tsc` `0`, `36/36` Vitest, `vite build` `1.57s`.

## [2.0.76] - 2026-12-29
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **Standalone CASH-ONLY Healed F&O-220 Core & Risk-Scaling Simulation (`5L`/`10L`/`1Cr`)** (off `eb43dd8`) — `scripts/run_cash_fno220_core_sim.py`, `24/24` `.xlsx` + `3/3` master outputs in gitignored `data/exports/cash_fno220_core_5L_10L_1Cr/` (**`Diff=0.00`**, `0` blocked even at `5L`, Cash `STD_1R` beat Near-Month Futures `1Cr` on PF & `Cap-5` CAGR/DD across all 4 engines, `404/404` pytest, `live_db_count_after_suite: 2`).

## [2.0.75] - 2026-12-29
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **Standalone FUT-ONLY Next-Month (`+1.0%` Premium) Simulation (`5L`/`10L`/`1Cr`)** (off `cddf90c`) — `scripts/run_fut_next_month_premium_sim.py`, `24/24` `.xlsx` + `3/3` master outputs in gitignored `data/exports/fut_next_month_1pct_5L_10L_1Cr/` (Healed F&O-220, **`Diff=0.00`**, `5L` `100%` blocked, `10L` `0%` post-Jul-2024 lots, `NEXT_MONTH_1PCT` strictly worse than `NEAR_MONTH_CONTROL` across all active scenarios).

## [2.0.74] - 2026-12-28
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **Full-History (`2015–2026`) Cash-Segment `LONG`-Only Trend-Following Matrix Sweep (`5L`/`10L`/`1Cr`)** (off `941cbc2`) — `scripts/run_cash_trend_invest_sweep.py`, `30/30` `.xlsx` + `3/3` master outputs in gitignored `data/exports/cash_trend_invest_2015_2026/` (`3,526` active Cash stocks, `736` split-gap flagged, `errs=0`, **`Diff=0.00`**, `404/404` pytest, `live_db_count_after_suite: 2`).

## [2.0.73] - 2026-12-28
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **Historical CA-Adjusted F&O Lot Sizing & Full-History (`2015–2026`) 28-Scenario Futures Sweep** (off `46a86af`) — `backend/data/historical_fno_lots.py`, opt-in `historical_lot_mode` / `lot_size_resolver` in `BacktestEngine.run()`, `test_historical_fno_lots.py` (+4 tests), and `scripts/run_futures_full_history_sweep.py` (`28/28` `.xlsx` + 3 master outputs in gitignored `data/exports/futures_full_history_2015_2026/`, **`Diff=0.00`**, `404/404` pytest, `live_db_count_after_suite: 2`).

## [2.0.72] - 2026-12-28
### Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **Data Update (`2026-12-28` sync + `2015–2019` `1D` stress-test backfill)** (off `e4e0700`) — zero-OHLC guard in `parse_cm_bhavcopy_zip()`/`parse_fo_bhavcopy_zip()`, `ADANIENT` (`2015-06-03` demerger) & `CDSL` (`2017-06-30` listing-day lag) overrides/heals, `NIFTYFPI` zero-OHLC purge, `_slice_v22a2_window()` in `test_backtest_perf_parity.py`, `audit_db_consistency.py` `exit 0` (`FNO bad_ohlc=0`, `CASH bad_ohlc=0`, `FNO >45% unhealed_gaps=0`, `11/11` golden PASS), `ruff` clean, `mypy` `80` files clean, `400/400` pytest (`live_db_count_after_suite: 2`), and `data/exports/STRESS_2015_2019_4_PRIMARY.md` (`gfs_standard` `CASH PF 1.36`, `FNO PF 1.30`; `master_mtf_custom` `PF 0.83/0.80`; `sahil_5param` `PF 0.80/0.66`).

## [2.0.71] - 2026-12-28
### Added, Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.9.6** (off `a44c045`) — 4-primary active MTF lineup (`ACTIVE_PRIMARY_STRATEGY_KEYS` / `ARCHIVED_STRATEGY_KEYS` / `is_archived` on `/api/catalog/strategies`, archived secondary scanners removed from active UI selectors and collapsed on `StrategiesCatalogPage`) and Setup Advisor `ALL_STRATEGIES` majority consensus (`compute_advisor_consensus()`, `evaluate_setup_advisor_all_strategies()`, `advisor-consensus-banner`, clickable `advisor-all-strategies-table` w/ `Bull Satellite` tag and exact lead-strategy levels). Verified `ruff` clean, `mypy` `80` files clean, `399/399` pytest (`live_db_count_after_suite: 2`), `tsc` `0`, `36/36` Vitest (`9/9` files), `vite build` `393ms`.

## [2.0.70] - 2026-12-28
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.9.5** (off `9f2bbe2`) — zero-latency `ALL_STRATEGIES` multi-strategy confluence breakdown (`_resolve_confluence_timeframes()`, `_attach_confluence_metadata()` in `backend/app/routers/screener.py`, `ConfluenceMatchSummary`, clickable `{confCount}×` badge tooltip, interactive `confluence-breakdown-card` with Tier-S/A vs `Secondary Only` badge, timeframe stack, `Entry / SL / TP1 / R:R`, row-switching into Split Inspector/Ticket, and `opposing-confluence-warning`). Verified `ruff` clean, `mypy` `80` files clean, `396/396` pytest (`live_db_count_after_suite: 2`), `tsc` `0`, `35/35` Vitest (`8/8` files), `vite build` `6.46s`.

## [2.0.69] - 2026-12-28
### Added, Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.9.4** (off `ffe470f`) — manual `OPEN`/`CLOSED` Trade Book entries (`POST /api/v1/paper/trades/manual`, `RiskJournalScreen` modal w/ auto F&O lot snapping), startup (`reconcile_paper_on_startup=True` in `create_app()`) & post-sync (`_run_post_sync_reconcile()`) TP/SL auto-reconciliation + `last-reconcile-pill` + `stage-lifecycle-hint`, `NSE/FNO` data lake hygiene (`MIDCPNIFTY`/`NIFTYFPI` purged, `NIFTYFPI` `QUARANTINED`, all 8 overnight jumps healed + `config/corporate_actions_overrides.csv` + `_scan_lake_hygiene()` permanent guard), `options_backtest.py` skipped-snapshot bonus range fix, and tightened `opposing_divergence_blocked > 0` parity test. Verified `ruff` clean (repo scripts/backend), `mypy` `80` files clean, `395/395` pytest (`live_db_count_after_suite: 2`), `audit_db_consistency.py` (`FNO bad_ohlc=0`, `CASH bad_ohlc=0`, `FNO >45% unhealed_gaps=0`, `11/11` golden PASS, `201/223`), `tsc` `0`, `34/34` Vitest, `vite build` `1.21s`.

## [2.0.68] - 2026-12-28
### Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.9.3** (off `3fb6704`) — mid-trade split/bonus option strike & lot continuity (`options_backtest.py`, `split_adjusted_trades_count`, real `BAJFINANCE 26JUN25 930 CE` `BHAVCOPY_REAL` `-₹2,80,094.29` vs artificial `-₹4,54,671.91`, `diff=0.0`), `BacktestLab.tsx` live `< ₹15,000` options max-lot warning + 1-click preset + `0`-trade `Cap` skip hint, `registry.py` playbook alignment (`sahil_5param` `v21strict OPT_ATM` #1 validated options; `master_mtf_custom` Cash/FNO #1), and `engine.py` secondary scanner `regime_gate` / `block_opposing_divergence` parity. Verified `392/392` pytest (`live_db_count_after_suite: 2`), `mypy` `80` files clean, `ruff` clean, `tsc` `0`, `33/33` Vitest, `vite build` `1.31s`.

## [2.0.67] - 2026-12-27
### Added & Changed
- **[Antigravity]** `docs/BENCHMARKS.md`, `docs/SESSION_STATE.md`: Added V2.9.2 exact 40-scenario Head-to-Head Futures vs. Options benchmark (`55,488` Futures trades, `80` `ITM_1`/`ATM` option replays, **`FUT=0 / OPT(80)=0` accounting mismatches**, verdicts `FUTURES=22 | OPTIONS=7 | UNDERPOWERED=11`), Top 10 table w/ `max_concurrent=5` curves, `2020-2023` IS vs `2024-2026` OOS split, and forensic findings (`Real-Only` deep-ITM truncation, `BAJFINANCE` Jun 2025 10:1 split `-₹4.55L` conservative penalty, `SWING_CORE` 2024–2026 `1H` span). Verified `389/389` pytest (`live_db_count_after_suite: 2`), `mypy` `80` files clean, `ruff` clean.

## [2.0.66] - 2026-12-27
### Added & Changed
- **[Antigravity]** `docs/BENCHMARKS.md`, `docs/benchmarks/QuantPulse_Backtest_Benchmarks.pdf`, `docs/SESSION_STATE.md`: Added verified 2020–2026 benchmark documentation covering the Futures Test-B baseline (`master_mtf_custom`, `SWING_CORE 1H`, `53` trades, `PF 1.33`, `+₹9,74,128.62`, `-7.49%` DD, `52` rollovers, `0` mismatches) and the V2.9.1 `TP1 +100%` + free-roll BE runner 12-scenario options benchmark (`M01` #1 PF `1.51` / `N=20` / `90.0%` real; `B03` #2 PF `1.28` / `499` trades / `+₹1.99 Cr`; `G01` #3 PF `1.24` / `78` trades; `B02` #4 PF `1.23` / `668` trades / `+₹2.03 Cr` / Calmar `0.658`; `A02` #5 PF `1.20` / `328` trades), pre-TP1 delta comparison, fill realism audit, honest caveats, repro commands, and compact 2-page PDF (`132.8 KB`). Verified `388/388` pytest (`live_db_count_after_suite: 2`), `mypy` `80` files clean, `ruff` clean, `tsc` `0`, `32/32` Vitest, `vite build` `443ms`.

## [2.0.65] - 2026-12-27
### Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.9.1** (off `ee38fcc`, Audit #34 fixes) — shared Put-Call Parity `infer_unadjusted_spot_from_chain()` (`> 12%` split/bonus mismatch guard in both `options_backtest.py` & `compute_daily_atm_iv_series()`), Lot-1 partial booking + BE runner trail (exact 3-leg `IndianCostEngine("OPTIONS")` fees), daily EOD `OPTION_PREMIUM_SL` (`40%`), `OPTION_TIME_STOP` (`15d`), `RISK_1R` sizing, UI guardrails + audit banner counters, and 12-scenario controlled benchmark (`M01_MASTER_ATM_SL40_DTE20_IVP70` #1 by PF: `20` trades, `45.0%` WR, `PF 1.57`, `+₹11,06,505`, `-5.35%` DD, `90.0%` real exits; `A02_ADX3ATR_ITM1_SL40_DTE20_IVP70` #2: `328` trades, `PF 1.25`, `+₹1.27 Cr`). Verified `385/385` pytest (`live_db_count_after_suite: 2`), `mypy` `80` files clean, `ruff` clean, `tsc` `0`, `32/32` Vitest, `vite build` `431ms`.

## [2.0.64] - 2026-12-27
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.9** (off `71ecbed`) — positional options buying backtest engine (`backend/app/backtest/options_backtest.py`) with 5 realism guardrails (`1D` positional only via `POSITIONAL`/`TREND_INVEST`/`GFS`, real Bhavcopy + BS drift fallback, liquidity gate + non-double-counted spread slippage via `IndianCostEngine("OPTIONS")`, DTE roll & `EXPIRY_CUTOFF`, historical `lot_size` + causal `as_of_date` IVP filter), router/exporter/Backtest Lab UI (`instrument_mode`, guardrails bar, audit banner, option ledger badges), and 10-scenario Test-B benchmark (`scripts/run_options_baseline_benchmark.py`, winner `S06_ATM_LONG_IVP50_DTE10_CAP5`: `18` trades, `PF 0.79`, `-₹7,46,383`, `88.9%` real Bhavcopy exits). Verified `ruff` clean, `mypy` `80` files clean, `381/381` pytest (`live_db_count_after_suite: 2`), `tsc` `0`, `BacktestLabOptions` `1/1` (other 5 suites `31/31`), `vite build` `967ms`.

## [2.0.63] - 2026-12-27
### Changed & Fixed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.8.1** (off `c92fc8b`) — iterative `os.scandir()` + 30s dir-keyed TTL caches & `record_written_bytes()`/`invalidate_storage_cache()` in `storage_guard.py` (with immediate fresh re-scan at `>= 95%` cap / `<= 125%` free floor, preserving 0-arg monkeypatch compat), `asyncio.to_thread()` offloading across `nse_bhavcopy_adapter.py`, Parquet footer row-group stats + 30s TTL cache for `get_options_history_coverage()`, and visibility-aware non-overlapping `App.tsx` telemetry polling. Live benchmarks (`509.7 MB` `data/`, `324` options syms / `14.32M` rows): `storage_scan` `cold=24.8ms` / `warm=0.220ms`; `options_coverage` `cold=226.2ms` / `warm=0.294ms`. Verified `375/375` pytest (`live_db_count_after_suite: 2`), `mypy` `79` files clean, `ruff` clean, `tsc` `0`, `31/31` Vitest, `vite build` `372ms`.

## [2.0.62] - 2026-12-27
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.8** (off `fbc8924`) — compact per-symbol historical options Parquet lake (`data/options/{exchange}/{segment}/{SYMBOL}.parquet`, ATM ± 5 × 2 nearest expiries, ZSTD-3, 64-symbol/32 MB LRU), explicit UDiFF vs Legacy `volume_contracts` normalization, `AbortController` in `SetupAdvisor`, auto-append in `sync_date_range()` + isolated `"FO_OPTIONS"` resumable backfill (`sync_options_history`, `scripts/backfill_options_history.py`, `/screener/options-coverage`, `/screener/sync-options-history`), real historical IVP/IVR (`CHEAP`/`FAIR`/`EXPENSIVE`, `>= 15` days) + Tier 2 history fallback, IV badge/warning in `SetupAdvisor`, and Options Data Lake card in `DataLakeHealthScreen` (zero Cash/Futures edits, zero Screener scan impact, `PAPER_ONLY`). Verified `372/372` pytest (`live_db_count_after_suite: 2`), `mypy` `79` files clean, `ruff` clean, `tsc` `0`, `31/31` Vitest, `vite build` `398ms`.

## [2.0.61] - 2026-12-27
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.7** (off `d6e0dbf`) — CASH vs. F&O Option Trade Suggester with atomic latest-day `data/options/latest_fno_options.parquet` store (`backend/app/storage/options_store.py`), UDiFF/Legacy `parse_fo_options_bhavcopy_zip()` + `POST /api/v1/screener/sync-options-snapshot`, pure Black–Scholes/Greeks/Newton–Raphson IV + `HV20 × 1.15` engine (`backend/app/strategy/options_suggester.py`), 3-tier waterfall (`LIVE_GROWW` → `EOD_BHAVCOPY` → `ESTIMATED_HV_BS`), April 1, 2026 options STT loaded from `config/cost_schedules.yaml` (`0.15%`), and Setup Advisor 3-card comparison UI (strictly on-demand, zero Screener scan impact, `PAPER_ONLY`). Verified `366/366` pytest (`live_db_count_after_suite: 2`), `mypy` `79` files clean, `ruff` clean, `tsc` `0`, `28/28` Vitest, `vite build` `381ms`.

## [2.0.60] - 2026-12-27
### Documentation
- **[Antigravity]** `docs/USER_GUIDE.md`, `README.md`, `assets/screenshots/`, `scripts/capture_docs_screenshots.py`: Added V2.6.1 GitHub Visual User Guide with 2 real `2026-12-24` NSE F&O walkthroughs (`HDFCBANK` `ENTER / CONFIRMED` vs `CUB` `IGNORE / AVOID`), RSI divergence cheat sheet (`Bull`/`Bear`/`H-Bull`/`H-Bear`, `pivot + 5`, `+2..-2`), badge/indicator/risk glossary, refreshed `README.md` (`v2.6.1`), and 9 verified `1440×900` live screenshots (`110.6–213.6 KB`, zero secrets, `PAPER_ONLY`). Replaced 5 obsolete `v2.2a` screenshots.

## [2.0.59] - 2026-12-27
### Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.6.1** (off `5050f4b`, Audit #29 fixes) — removed outer `overflow-hidden` so `IndicatorSettingsPopover` floats outside compact split-view charts, split `DivergencePrimitiveOptions` into independent `bullLineWidth` / `bearLineWidth`, added `AbortController` to `ChartInspector.fetchChartSeries`, and split style-only `applyOptions`/primitive updates into a dedicated `useEffect` (zero `setData()` churn on color drags). Verified `tsc` `0`, `27/27` Vitest, `vite build` `435ms`, `362/362` pytest (`live_db_count_after_suite: 2`).

## [2.0.58] - 2026-12-27
### Added, Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.6** (off `74d8be5`) — Chart API `rsi_ma_period` (`rsi_ma` per candle) & `div_rsi_source` (`active` vs `rsi14`, adding `tag` & `rsi_period_used`), fixed microsecond Parquet timestamp bug in `detect_rsi_divergences()` (`.dt.as_unit("s").astype("int64")`), Lightweight Charts v5 canvas `ISeriesPrimitive` suite (`RsiBandShadePrimitive`, `RsiDivergencePrimitive`, `PriceDivergencePrimitive`), RSI-MA line + shaded `40–60` band + OB/OS tints + clamped `"Bull"`/`"Bear"`/`"H-Bull"`/`"H-Bear"` pill badges, inline legend eye/gear controls + debounced `IndicatorSettingsPopover`, and backwards-compatible `ChartFxConfig` `localStorage` migration (`indicatorStyles` deep merge). Verified `362/362` pytest (`live_db_count_after_suite: 2`), `RELIANCE 1D` (`RSI5`: `13` divs, `RSI14`: `7` divs), `26/26` Vitest, `tsc` `0`, `mypy` `77` files clean, `ruff` clean, `vite build` `579ms`.

## [2.0.57] - 2026-12-27
### Added, Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.5.1** (off `bdf8b57`, Audit #27 fixes & performance hardening) — unified shared resilient `ProcessPoolExecutor` (`backend/app/core/worker_pool.py`, `QUANTPULSE_WORKERS` clamped `1..8`, default `<= 4`, `BrokenProcessPool` recovery + `asyncio.to_thread` fallback), vectorized `ema`/`wilder_rma`/`adx_dmi` (`3.40x` at `n=500`, `11.70x` at `n=1500`), `GFS SHORT` skip in `ALL_STRATEGIES` (preserving explicit single-strategy `SHORT`), LRU tail-window reads for Setup Advisor & Chart Inspector, bounded `512`-entry `OrderedDict` caches in `PaperTradingSimulator`, and frontend `AbortSignal` cancellation (`scanAbortRef` + mini-chart `AbortController`). Benchmark (`223` F&O symbols, `workers=4`): `20.86s` cold / `15.35s` warm (`1,182.0–1,213.7 MB` tree RSS, `mismatches=0`); Setup Advisor warm `142.4ms`. Verified `360/360` pytest (`live_db_count_after_suite: 2`), `23/23` Vitest, `tsc --noEmit` `0`, `mypy` `77` files clean, `ruff` clean, `vite build` `1.09s`.

## [2.0.56] - 2026-12-27
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.5** (off `2fc4dda`) — PyArrow tail-window `read_candles(..., tail_rows=...)` + `SCREENER_TAIL_ROWS` + `1500`-item/`120 MB` LRU cache, lazy TF loading + early `split_suspect` skip (keeping `1M` for 3-TF EMA score & symmetric GFS `LONG`/`SHORT` parity), per-symbol `precomputed_divs`/`precomputed_pa` cache, bounded `ProcessPoolExecutor` with round-robin chunking (`QUANTPULSE_SCREENER_WORKERS`), and `scan_duration_ms`/`symbols_scanned`/`workers_used` response telemetry. Benchmark (`223` F&O symbols, `workers=6`): `10.68s` cold / `8.28s` warm, `1,631.7–1,661.7 MB` tree RSS, `mismatches=0`. Verified `353/353` pytest, `23/23` Vitest, `tsc --noEmit` `0`, `mypy` `76` files clean, `ruff` clean, `vite build` `827ms`, `live_db_count_after_suite: 2`.

## [2.0.55] - 2026-12-26
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged **QuantPulse V2.4** (off `f661331`) — `audit_benchmark_2020_2026` added to all 8 strategies in `GET /api/{,v1/}catalog/strategies`, `STRATEGY_AUDIT_BENCHMARKS_2020_2026` + `build_audit_default_params()` in `backend/app/strategy/registry.py`, single-pass `strategy_key="ALL_STRATEGIES"` mode in `POST /api/v1/screener/scan` (`include_secondary_scanners`, normalized `tp1_price`/`tp2_price`/`sl_pct`/`rr_ratio`/`suitability_verdict`/`multi_strategy_confluence_count`), Backtest Lab 5 audit-verified default presets + regime-gate warning badge (`MASTER` branding preserved), and Strategies Catalog 2020–2026 verified playbook cards. Verified `350/350` pytest, `23/23` Vitest, `tsc --noEmit` `0`, `mypy` `76` files clean, `ruff` clean, `vite build` `508ms`, `live_db_count_after_suite: 2`.

## [2.0.54] - 2026-12-26
### Added & Fixed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged **QuantPulse V2.3** (off `896b9ed`) — `AUDIT22-01`–`04`, `classify_universal_divergence()` (`+2..-2` priority & suggestion across all 8 strategies, `Div Suggestion` exports, Screener `"Aligned RSI Div Only"` filter, bit-for-bit V2.1 parity), and Interactive Setup Advisor (`backend/app/strategy/setup_advisor.py`, `POST /api/v1/screener/evaluate`, `SetupAdvisor.tsx` tab + Screener 1-click `"Analyze Setup"` + Quick Calc / Paper Ticket / Watchlist). Verified `340/340` pytest, `21/21` Vitest, `tsc --noEmit` `0`, `mypy` `76` files clean, `ruff` clean, `vite build` `432ms`, `live_db_count_after_suite: 2`.

## [2.0.53] - 2026-12-26
### Added & Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged **QuantPulse V2.2b** (off `5893d31`) — `Default (Test B Winner)` preset (`min_sl_pct=3.0`), opt-in `morning_only_entries` (`afternoon_skipped` diagnostic), and strictly causal `1M → 1W → 1D` **`gfs_standard`** (`GFS Standard (RSI 40)`) & **`gfs_advance`** (`GFS Advance (RSI 60)`) strategies across engine, screener, catalog (`8` strategies), and UI (`223`-symbol F&O batch: `gfs_standard` `12.30s` / `331` trades / `+₹7,16,957.81`; `gfs_advance` `10.41s` / `697` trades / `+₹29,62,719.72`; `992.1 MB` tree RSS; `8/8` look-ahead invariance tests passing; `312/312` pytest; `20/20` Vitest; `mypy` `75` files clean; `ruff` clean; `vite build` `432ms`; `live_db_count_after_suite: 2`).

## [2.0.52] - 2026-12-26
### Fixed & Added
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged **QuantPulse V2.2c.1** (off `f66e7ca`) — `AUDIT20-01` (decoupled `fetchFnoLotSize` effect in `QuickRiskCalculatorModal`), `AUDIT20-02` (`copy(deep=False)` LRU cache isolation in `parquet_store.py`), `AUDIT20-03` (`daily_atr5_floor` reuse in `runner_trail.py`), and `backend/tests/test_lookahead_invariance.py` (prefix truncation + `5.0×` future-mutation invariance across `sahil_5param` and `master_mtf_custom`, `304/304` pytest, `20/20` Vitest, `mypy` `74` files clean, `ruff` clean, `vite build` `481ms`, `live_db_count_after_suite: 2`).

## [2.0.51] - 2026-12-26
### Added & Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged **QuantPulse V2.2c** (off `32029b6`) — vectorized regime/alignment/RSI/pivot detection, short-circuited `_eval_fast_bar`, bounded `64`-frame/`120 MB` `float64` LRU Parquet cache, persistent 3-worker `ProcessPoolExecutor`, async `/batch/{start,status,cancel}` progress & cancel UI, 1-click saved presets, paginated/filterable All Trades Combined view, and 0 ms `Alt+C` Quick Risk Calculator (`223`-symbol batch `33.01s` cold / `28.16s` warm, `1.04–1.06 GB` tree RSS, `mismatches=0`, `max_diff=0.000000`, `300/300` pytest, `19/19` Vitest, `mypy` `74` files clean, `ruff` clean, `vite build` `556ms`, `live_db_count_after_suite: 2`).

## [2.0.50] - 2026-12-25
### Added & Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged **QuantPulse V2.2a.2** (off `8804fcc`) — `regime_gate_mode` (`off | ema_50_200 | ema_20_50_200`, default expansion on `master_mtf_custom`, `expansion_bull`/`expansion_bear` UI pill), `min_sl_pct` (`1.5%` default floor returning `SL_TOO_TIGHT_BELOW_MIN_PCT`), opt-in `skip_midday_chop` (`11:15/12:15/13:15 IST` deferred fill w/ SL invalidation), `BT-002` hash binding, and untouched V2.1 `sahil_5param` parity (`295/295` pytest, `17/17` Vitest, `mypy` `74` files clean, `ruff` clean, `vite build` `478ms`, `live_db_count_after_suite: 2`).

## [2.0.49] - 2026-12-25
### Fixed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged Audit #17 (`AUDIT17-01`, off `a0ab38a`) anchoring `daily_swing_low` SL to the combined causal extreme of `daily_closed.tail(lookback)` and `exec_closed.tail(max(lookback, 7))` (`289/289` pytest, `47/47` targeted, `mypy` `74` files clean, `ruff` clean, `live_db_count_after_suite: 2`).

## [2.0.48] - 2026-12-25
### Fixed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged Audit #15 (`AUDIT15-01`, off `067b225`) eliminating single-TF RSI(14) divergence double-counting (`divergence_priority == 2` / `DIV 1D+1H`) on daily-execution styles (`POSITIONAL`, `TREND_INVEST`) and missing `daily_df` across Screener, Strategy, and Backtest Engine (`287/287` pytest, `45/45` targeted, `mypy` `74` files clean, `ruff` clean, `live_db_count_after_suite: 2`).

## [2.0.47] - 2026-12-25
### Added & Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged **QuantPulse V2.2a.1** (off `79c3f32`) — `sl_mode="daily_swing_low"` (5-bar closed 1D Swing SL, `8.0%` cap, causal slicing, `data_hash` binding), `backend/app/strategy/regime_gate.py` (NIFTY 50 `Close > EMA(50/200)` gate loaded once per scan/batch w/ fail-open warmup & `nifty_regime` UI pill), dual-TF `1D`/`1H` RSI(14) divergence gate & `divergence_priority` (`2 > 1 > 0`) ranking + CSV/XLSX columns + Paper snapshot parity, keeping `sahil_5param` / V2.1 untouched (`284/284` pytest, `17/17` Vitest, `mypy` `74` files clean, `ruff` clean, `vite build` `542ms`, `live_db_count_after_suite: 2`).

## [2.0.46] - 2026-12-25
### Fixed & Optimized
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged Audit #13 remediation (`AUDIT13-01`–`AUDIT13-05`, off `c4910f8`) plus chart query latency optimizations (`_detect_bullish/bearish_from_arrays`, `shared_live_connection()`, `precomputed_rsi`, pure-Python UTC/IST formatting) keeping Phase 10 chart `p95 <= 100 ms` (`276/276` pytest, `17/17` Vitest, `mypy` `73` files clean, `ruff` clean, `vite build` `1.21s`, `live_db_count_after_suite: 2`).

## [2.0.45] - 2026-12-25
### Added & Changed
- **[Antigravity]** `README.md`, 28 folder `README.md` files, `assets/screenshots/01..05*.png`, `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged **QuantPulse V2.2a** release (off `v2.1.0-stable` / `d0d8c5f`) — ranked 10+10 candle pattern engine (`price_action.py`, preserving V2.1 legacy `sahil_5param`), `master_mtf_custom` (`MASTER MTF Custom` with Swing SL/buffer/floor/cap, `2.0R` Lot-1, `daily_swing_low` trail parity, `skip_last_15m_entries`, CSV/XLSX `Candle Pattern` & `RSI Divergence` columns), strictly causal TradingView RSI(14) divergence (`divergence.py`), Screener/Chart/Backtest UI overlays & controls (`271/271` pytest, `17/17` Vitest, `mypy` `73` files clean, `ruff` clean, `vite build` `401ms`).

## [2.0.44] - 2026-12-25
### Fixed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged `AUDIT11-01` fix on `main` (off `4fc84ff`) — gated `pivot_ready` so `breakeven_already_armed` does not bypass `eff_min_base` when `immediate_breakeven_on_lot1=True`, plus read-only `BOSCHLTD` confirmation (`1D` 20× adjusted vs `1H` pre-`2026-12-23` still 4× higher; `242/242` pytest, `16/16` Vitest, `mypy` `72` files clean, `ruff` clean, `vite build` `338ms`).

## [2.0.43] - 2026-12-25
### Added & Fixed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged QuantPulse V2.1 Backtest & Data Reliability Upgrade (6 upgrades on `main`, off `71ced77`): vectorized `15:30 IST` clamp on `read_candles`/`heal_engine`, blocked silent `lot_size=1` F&O fallback + anomalous lot-notional audit, `immediate_breakeven_on_lot1=True` (Backtest ↔ Paper parity + UI toggle), dynamic `max_futures_lots=None` + dual `realized_r`/`trade_r` (`Actual Risk (INR)`), `skip_rollover_within_days=3` + default `0.05%` percent slippage, and per-symbol `data_start`/`data_end` coverage (`241/241` pytest, `16/16` Vitest, `mypy` `72` files clean, `ruff` clean, `vite build` `378ms`).

## [2.0.42] - 2026-12-25
### Fixed & Added
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged `AUDIT8-01`–`AUDIT8-03` batch export reconciliation on `main` (off `3ce8e4d`): separated closed `all_trades` from `open_mtm_trades` (`"Open Positions (MTM)"` 4th `.xlsx` sheet), distinct `_trades_` vs `_summary_` batch CSV filenames, `"Batch #"` + `"Symbol Trade #"` headers with header-name-based `_CURRENCY_HEADER_NAMES` formatting (`235/235` pytest, `16/16` Vitest, `mypy` `72` files clean, `ruff` clean, `vite build` `998ms`).

## [2.0.41] - 2026-12-25
### Added & Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged batch F&O backtest individual-trade export (`all_trades` in `_run_batch_backtest_sync()`, shared `_populate_trades_sheet()` with `_INR_FORMAT` on `"All Trades Combined"` `.xlsx` sheet, individual trade rows in batch `.csv`, `BatchBacktestResponse.all_trades` type, and `BacktestLab` export button tooltips; `235/235` pytest, `16/16` Vitest, `mypy` `72` files clean, `ruff` clean, `vite build` `1.13s`).

## [2.0.40] - 2026-12-25
### Fixed & Added
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged `AUDIT7-01`–`AUDIT7-03` remediation on `main` (off `0d93f69`): preloaded `exec_df`/`exec_tf_override`/`daily_df` reuse for `1D`-fallback `swing_core` Lot-2 trailing with zero per-bar disk reads, `ChartInspector` `paperReqIdRef` out-of-order response guard, and `paper_simulation_error` warning surfacing in `ScreenerDashboard` (`234/234` pytest, `16/16` Vitest, `mypy` `72` files clean, `ruff` clean, `vite build` `350ms`).

## [2.0.39] - 2026-12-25
### Fixed & Added
- **[Antigravity]** `AGENTS.md` (`AGENT-016`), `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Switched `AGENT-016` to push directly to `main` with mandatory `CHANGELOG.md` **Revert / Rollback** steps per owner instruction. Logged `AUDIT6-01`–`AUDIT6-09` remediation + `ab72690` fast-forward merge onto `main` (off `2ffb95e`): causal `as_of_utc` EOD Lot-2 SL trailing bypassing global caches, opening-bell `SETUP_INVALIDATED_SL` + conservative same-bar SL fill, batch `gross_pnl`/`total_charges`/`rollover_count` export fields, overnight gap-through SL `behavior_penalty` waiver, sync endpoint simulation error isolation + `asyncio.to_thread(read_candles)`, chronological `coalesce(lot2_exit_time_utc, lot1_exit_time_utc)` risk recalculation with `running_losses`, immediate `onTradeStaged`/backfill Paper Book badge refresh, `entry_ist_d <= roll_d` rollover parity, and UUID-suffixed export paths + `run_id` overview hydration (`233/233` pytest, `15/15` Vitest, `mypy` `72` files clean, `ruff` clean, `vite build` `461ms`).

## [2.0.38] - 2026-12-24
### Added & Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged all 9 V2 UX/simulation/export upgrades on `main` (paper delete/bulk-delete + confirmation modal, IST Entry/Exit dates & holding duration + chart details strip, docked ChartInspector ticket + screener `In Paper Book` badge, reusable `ChartZoomControls`, user-facing `Sahil` -> `MASTER` rebrand preserving `strategy_key="sahil_5param"`, idempotent EOD Parquet paper simulation + live MTM fields, formula-safe `.xlsx`/`.csv` single & batch backtest export, and Risk Journal KPI strip/tabs; `227/227` pytest, `14/14` Vitest, `mypy` `72` files clean, `ruff` clean, `vite build` `1.15s`).

## [2.0.37] - 2026-12-24
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged in-flight backtest loading/dimming overlays for both single-symbol and F&O batch modes (`pointer-events-none`, `opacity-35`, `aria-busy`, disabled report tabs & mode toggle, spinning `Loader2` indicators) + regression test in `App.test.tsx` (`11/11` vitest, `tsc` clean, `vite build` `1.33s`).

## [2.0.36] - 2026-12-24
### Fixed & Changed
- **[Antigravity]** `README.md` & `docs/SESSION_STATE.md`: Logged `BacktestLab.tsx` `percent` slippage ÷100 fix (`0.05%` -> `0.0005`), safe mode-switch defaults, `Slip:` toolbar pill, `Gross` + reconciliation tooltip in `List of Trades`, stale-style warning badge, regression test in `App.test.tsx`, and comprehensive end-to-end user guide rewrite in `README.md` (`223/223` pytest, `10/10` vitest, `vite build` `1.34s`).

## [2.0.35] - 2026-12-24
### Fixed & Added
- **[Antigravity]** `docs/SESSION_STATE.md` & `docs/MEMORY_CONTEXT.md`: Logged `AUDIT5-01`–`AUDIT5-03` remediation on `main` (`math.isfinite()` + `std_dev > 1e-12` skewness guard in `metrics.py`, `asyncio.to_thread(backup_sqlite_db)` + `.db.tmp` cleanup on error, and concurrent `asyncio.gather(asyncio.to_thread(...))` SQLite offloading in `/api/v1/risk/size-preview`; `223/223` pytest, `9/9` vitest, `mypy` `71` files clean, `vite build` `467ms`).

## [2.0.34] - 2026-12-24
### Fixed & Added
- **[Antigravity]** `docs/SESSION_STATE.md` & `docs/MEMORY_CONTEXT.md`: Logged `AUDIT4-01`–`AUDIT4-06` remediation on `main` (normalized `bar_open_time` Parquet dedup, pre-open/post-close/weekend tick filter + naive-UTC guard in `CandleAggregator`, `FeedWorker` clean-return backoff, recursive WS `1008` refresh retry, chart duplicate forming-bar guard, `deque(maxlen=500)` bounded `pending_reconciliations`; `220/220` pytest, `9/9` vitest, `mypy` `71` files clean, `vite build` `463ms`).

## [2.0.33] - 2026-12-24
### Fixed & Added
- **[Antigravity]** `docs/SESSION_STATE.md` & `docs/MEMORY_CONTEXT.md`: Logged `AUDIT3-01`–`AUDIT3-05` remediation on `fix/audit2-fixes` off `d0323f0` (`compute_nse_bar_close_time()` NSE `15:30 IST` clamping for Groww `1H`/`1D`/`1W`/`1M`, naive-UTC & epoch-second normalization in `GrowwBrokerAdapter`, `DEDICATED_RISK` `obs_frac` in Monte Carlo `compounded_OBS`, WS `1008` session refresh in `useQuantPulseWs`, and `csv_importer` `1H` pre-open drop + close clamp; `214/214` pytest, `8/8` vitest, `mypy` `71` files clean, `vite build` `331ms`).

## [2.0.32] - 2026-12-24
### Fixed & Added
- **[Antigravity]** `docs/SESSION_STATE.md` & `docs/MEMORY_CONTEXT.md`: Logged `AUDIT2-01`–`AUDIT2-10` remediation on branch `fix/audit2-fixes` off `75d4fbc` (strict `OPEN`/`PARTIAL` manual close `409`/`404`, persistent `paper_simulator` + `PARTIAL` pump, `mod_bb_pullback` `pyramid_ready` non-inverted levels, `size-preview` `422` SL direction guard, in-place `ActiveChartQuotePoller.set_adapter()`, `GAP_CHASE_REJECTED` pending cancellation, exec Parquet `(mtime_ns, size)` cache, Excel naive-UTC + `CV` formula guard, `lot1_status` BE badge parity, `BacktestLab` `risk_capital_mode` selector; `207/207` pytest, `7/7` vitest, `mypy` `71` files clean, `vite build` `326ms`).

## [2.0.31] - 2026-12-24
### Fixed & Added
- **[Antigravity]** `docs/SESSION_STATE.md` & `docs/MEMORY_CONTEXT.md`: Logged verified `BUG-01`–`BUG-15` remediation (`da7c600` → `main`: CB breakeven denominator, `&` ticker regex, `PARTIAL` tick lifecycle, paper gap-chase guard, strict `30.0`/`70.0` reclaim default, shared `compute_directional_3tf_ema_score`, no HTF fallback for `ema_score_leader`, `mod_bb_pullback` causal ATH/pyramid parity, `risk_capital_mode` in backtest, per-day `1D` ATR(5) cache, `ChartInspector` `atrPeriod` parity, `BacktestLab` finite `0` inputs + batch rollover controls + `cost_schedule_applied` badge, `PaperTradeTicket` `lotMeta` reset + `direction` preview, `"EXCLUDED": 5` status rank; `199/199` pytest, `7/7` vitest, `mypy` 71 files clean, `vite build` 332ms).

## [2.0.30] - 2026-12-24
### Fixed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged `eb38e2b` 6-bug audit fixes (`1H` ATR(5) isolation from Daily runner floor, 90th-pct universe cutoff w/ `today` clamp, batch `cost_overrides` + `run_mc=False`, `eff_max_pending_bars` `3`/`14`/`10`, batch diagnostic funnel + style badge, and `gross_pnl - total_charges == net_pnl` rollover slippage parity; `190/190` pytest, `7/7` vitest, `mypy` 71 files clean, `vite build` 339ms).

## [2.0.29] - 2026-12-24
### Fixed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged Deep-Audit Remediation final 10-item pass (`P0-1` direction/SL/target/order_type invariants, `P1-1` `QUIT` exit safety, `P1-2` dynamic `strategyKey` in `PaperTradeTicket`, `P1-3` `YFinanceHistoryFetcher` `15:30 IST` clamp, `P1-4` exclude `EXCLUDED` from `ScreenerSignal`, `P1-5` dynamic `active_cutoff`, `P2-1` `+250` chart indicator warm-up, plus `P2-2`/`P2-3`/`P2-4` from `0418329`; `185/185` pytest, `7/7` vitest, `mypy` 71 files clean, `vite build` 335ms).

## [2.0.28] - 2026-12-24
### Fixed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged Final Micro-Polish (`0.55%` rollover basis default parity, `_last_flushed_close` duplicate-flush guard on post-close stray ticks, and 30s silent-feed `expire_stale_pending_orders()` TTL sweep; `179/179` pytest, `7/7` vitest, `mypy` 71 files clean, `vite build` 323ms).

## [2.0.27] - 2026-12-24
### Fixed & Added
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged Final Audit Remediation (11 fixes on `4d446b2` → `main`: separate `rollover_slippage` deduction, `initial_tier` MC parity, shared `runner_trail.py`, paper `PENDING`/`OPEN`/`PARTIAL` cap -> `HTTP 409`, `expires_at_utc`/`ttl_minutes` -> `TTL_EXPIRED`, symmetric `ema_score_leader` `SHORT` + null-level `EXCLUDED` invariant, `plus_di`/`minus_di` across all 5 scanners, `15:30 IST` bar clamp + `flush_expired_bars()`, and F&O-only `BacktestLab` rollover controls/pill; `178/178` pytest, `7/7` vitest, `mypy` 71 files clean, `vite build` 327ms).

## [2.0.26] - 2026-12-24
### Added & Changed
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged Daily-ATR runner trailing floor (`max(exec_atr5, daily_atr5_floor)` + TF-aware `5` vs `15`-bar base/pivot), NSE monthly F&O expiry rollover engine (Thu pre-`2025-09-01` / Tue on/after `2025-09-01`, `0.55%` LONG basis / `0%` SHORT, optional flat `₹/lot`), and `BacktestLab` `STYLE • exec_tf` / `L1/L2` / `Rolls` UI transparency.

## [2.0.25] - 2026-12-24
### Added
- **[Antigravity]** `AGENTS.md`: Added `AGENT-016` (**Feature-Branch Push Policy**) requiring agents to create and push a separate `feat/*` / `fix/*` branch and never push directly to `main` / `master` unless explicitly instructed.

## [2.0.24] - 2026-12-24
### Fixed & Changed
- **[Antigravity]** `docs/SESSION_STATE.md` & `config/cost_schedules.yaml`: Logged End-to-End Audit P0/P1/P2 fixes (`SINGLE_LOT_FALLBACK` T1 milestone/trail, pending TTL + SL invalidation, `GAP_CHASE_REJECTED` + re-anchoring, causal `daily_atr5` floor, pure `lot1_rr` Sahil target, 3-TF `ema_score_leader`, `POSITIONAL_EOD_FALLBACK` `1W/1D/1D`, DP `13.50` pre-GST = `₹15.93`, split-leg brokerage/slippage, persisted `react_consecutive_wins` via `0006_risk_react_wins`, backtest circuit-breaker sim, downward-only SPOS demerger guard, `END_OF_SERIES_MTM` separation, pre-`start_date` warmup, `plus_di`/`minus_di` persistence, and `BacktestLab` lot-size loading race).

## [2.0.23] - 2026-12-24
### Added & Changed
- **[Antigravity]** `docs/04_SAHIL_5PARAM_AND_RISK_ENGINE.md` & `docs/SESSION_STATE.md`: Updated canonical spec for **QuantPulse Ultimate Master Upgrade** — corporate-action ledger/SPOS demerger healing (`0005_corp_actions_upgrade`, `11/11` golden checks PASS, `CORP_ACTION_PENDING` quarantine), strict R1 (`ADX` in `(25, 75]`, `+DI > 25 & -DI < 20` / mirrored Short, no EMA fallback), R2 Oversold Reclaim Hook (`R2_DIRECT_OVERSOLD` vs `R2_OVERSOLD_RECLAIM`), `ATR(5)` execution/carry-forward floor & Lot-2 trail, R5 Confluence Grade (`A+/A/B/C`), `Mod BB ddof=0` TV parity, `Monthly == 1` gating, `POST /api/v1/backtest/batch`, TradingView-style `fx` / split BacktestTradeChart, calm `EOD MODE` banner/pill, and `/charts` `limit<=5000` alignment.

## [2.0.22] - 2026-12-22
### Added
- **[Antigravity]** `docs/04_SAHIL_5PARAM_AND_RISK_ENGINE.md`, `docs/SOURCE_REGISTER.md`, & `docs/SESSION_STATE.md`: Documented `RISK-007` official NSE Clearing / SEBI margin calculation (`SRC-12` `FOVOLT` Index/Stock SPAN+ELM, `SRC-13` `C_VAR1` Cash VaR+ELM + `100% CNC` delivery), explicit F&O margin vs. `1R` stop-loss risk separation (`INSUFFICIENT_MARGIN_FOR_1_LOT` vs `OVERSIZED_FOR_ACCOUNT_CAPITAL`), and dynamic `DEC-02` `CONSERVATIVE` / `DEDICATED_RISK` selection.

## [2.0.21] - 2026-12-22
### Added
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged IST **Trade Trigger Date** (`bar_close_time` in `Asia/Kolkata`) & next-session (`09:15 IST`) planning helper (`backend/app/core/time_utils.py`), Screener table column, Chart Inspector / Split-Pane top banners, and crosshair legend bar date pill.

## [2.0.20] - 2026-12-22
### Added & Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Logged Master Terminal Upgrade (`GET /api/catalog/{strategies,indicators}`, persistent Zustand + `react-resizable-panels` F&O Screener with 5-Rank Audit, `fx` drawer + `Strategies` catalog tab + `Ctrl+K` command palette, `Lightweight Charts` crosshair legend & lifecycle hardening, F&O backtest `start_date` listing-clamp + `1D EOD_FALLBACK` + default Cash-Equivalent Sizing fallback, `EquityCurveSvg` object-array fix, and verified `313/313` F&O smoke run + `0`-error Playwright Chrome E2E).

## [2.0.19] - 2026-12-22
### Added
- **[Antigravity]** `docs/SESSION_STATE.md` & `docs/MEMORY_CONTEXT.md`: Documented SQLite `fno_lot_sizes` (`0003_fno_lot_sizes`), official NSE `fo_mktlots.csv` ingestion (`backend/data/fno_lots.py`, `224` contracts), automatic F&O lot-size resolution in Risk/Paper/Backtest endpoints, and F&O P&L/Lot-Size UI synchronization.

## [2.0.18] - 2026-12-22
### Added
- **[Antigravity]** `docs/SESSION_STATE.md` & `docs/MEMORY_CONTEXT.md`: Documented SQLite `corporate_actions`, `backfill_checkpoints`, `sync_events`, and `symbol_health` schema extensions (`0002_corporate_actions_and_sync`), user-approved `yfinance==1.9.0` fallback standard (`auto_adjust=False`), `NSE/FNO` & `NSE/CASH` synchronized `2020-01-01 -> present` dataset (`292.39 MB`), 3-layer self-healing `daily_sync.py` quarantine rules, and observed `audit_db_consistency.py` results.

## [2.0.17] - 2026-12-22
### Added
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged Failover Phase 3 & 4 implementation (pluggable 5-strategy Swing/Positional scanner registry in `swing_scanners.py`, `/screener/{strategies,universe,sync-bhavcopy}` endpoints, graceful `EOD_FALLBACK` + ranked persistence on `/screener/scan`, Screener UI controls, `&` ticker support, and `130/130` pytest + `5/5` Vitest verification).

## [2.0.16] - 2026-12-22
### Added
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged Phase 1 & 2 market-data failover implementation (`BaseMarketDataProvider`, expanded Parquet `_ALLOWED_SOURCES`, dual Legacy/UDiFF `NSEBhavcopyClient`, resumable 5-year backfill CLI, and `UNADJUSTED_SPLIT_CHECK` corporate-action warning detector).

## [2.0.15] - 2026-12-02
### Added
- **[Antigravity]** `docs/SESSION_STATE.md`: Logged read-only CSV importer (`backend/app/storage/csv_importer.py`) seeding `NIFTY`, `BANKNIFTY` (`NSE`), and `SENSEX` (`BSE`) `15m`/`1H`/`1D`/`1W`/`1M` ZSTD Parquet datasets (`2020–2026`), plus `BacktestEngine` `O(log N)` trailing-window optimization (`backend/app/backtest/engine.py`) and updated F&O scan defaults (`frontend/src/constants/styles.ts`).

## [2.0.14] - 2026-12-02
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Recorded live Groww BYOK (TOTP + API Secret) runtime connection wiring, `/api/v1/system/groww/connect`, `/api/v1/screener/backfill`, dynamic `bind_port` loopback allowlist (`SEC-002`), screener 3-TF EMA scoring fix, Lot-2 breakeven stop auto-ratchet (`RISK-006`), and frontend UX/console-clean verification (`113/113` pytest, `5/5` Vitest, Chrome CDP 0 errors).

## [2.0.13] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Updated project status to **Phase 10 COMPLETE — V1 Feature-Complete** with measured 200-symbol `psutil` RSS, DuckDB limit, and Chart/Health `p95` latency benchmarks.

## [2.0.12] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Updated project status to **Phase 9 COMPLETE** (Screens 3–5 implemented, code-split Vite bundle built cleanly, lifespan DB schema initialization added) and queued Phase 10.

## [2.0.11] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Updated project status to **Phase 8 COMPLETE** (local `frontend/` Vite + React 19 + Lightweight Charts v5 SPA serving Screens 1–2 on `127.0.0.1:8000`) and queued Phase 9.

## [2.0.10] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Updated project status to **Phase 7 COMPLETE** (`core/{logging_setup,lockfile,security}.py`, `services/runtime_state.py`, `routers/{system,screener,risk,paper,ws,backtest}.py`, `main.py`) and queued Phase 8.

## [2.0.9] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Updated project status to **Phase 6 COMPLETE** (`journal/{paper_simulator,excel_exporter,alerts}.py`) and queued Phase 7.

## [2.0.8] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Updated project status to **Phase 5 COMPLETE** (`backtest/{cost_engine,metrics,monte_carlo,engine}.py`, `routers/backtest.py`, `main.py`) and queued Phase 6.

## [2.0.7] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Updated project status to **Phase 4 COMPLETE** (`risk/{matrix,sizer,circuit_breaker}.py`), noted `DEC-02`–`DEC-04` V1 Option A defaults applied, and queued Phase 5.

## [2.0.6] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Updated project status to **Phase 3 COMPLETE** (`indicators/technical.py`, `strategy/{mtf,price_action,sahil_5param}.py`), noted `DEC-05`/`DEC-06` V1 Option A defaults applied, and flagged `DEC-02`–`DEC-04` before Phase 4.

## [2.0.5] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md` & `docs/SESSION_STATE.md`: Updated project status to **Phase 2 COMPLETE** (broker adapters, Groww SDK `1.5.0`, non-blocking feed worker, LTP-only aggregator, `DEC-07` reconciler/poller) and noted `DEC-05`/`DEC-06` gate before Phase 3.

## [2.0.4] - 2026-11-27
### Changed
- **[Antigravity]** `docs/OPEN_DECISIONS.md` & `docs/MEMORY_CONTEXT.md`: Recorded owner approval of `DEC-07` (**Option A + Toggleable Option B** in Settings: closed-bar reconciliation for Screener + toggleable `15s` `get_quote()` polling for the single open Chart Inspector symbol).

## [2.0.3] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md`: Updated project status to **Phase 1 COMPLETE** (data lake + SQLite/Alembic) and highlighted `DEC-07` / `growwapi` install gate before Phase 2.
- **[Antigravity]** `docs/SESSION_STATE.md`: Appended Phase 1 completion handoff entry with verified test, lint, and type-check counts.

## [2.0.2] - 2026-11-27
### Changed
- **[Antigravity]** `docs/MEMORY_CONTEXT.md`: Updated project status from Pre-Phase 0 to **Phase 0 COMPLETE** with `.venv`, configs, backend scaffold, and passing gate tests.
- **[Antigravity]** `docs/SESSION_STATE.md`: Appended Phase 0 completion handoff entry with gate results and Phase 1 next steps.

## [2.0.1] - 2026-11-27
### Added
- **[Antigravity]** `docs/MEMORY_CONTEXT.md`: Synthesized single-pass architectural, Groww contract, Sahil 5-Param MTF, 13-tier risk, Budget 2026 Indian cost, Paper Journal, UI/UX, and Open Decisions memory context from `QuantPulseMasterProductSpecBookv2.pdf` and v2.0 Markdown suite.
- **[Antigravity]** `docs/SESSION_STATE.md`: Initialized cross-agent session handoff log (`AGENT-011`).
- **[Antigravity]** `docs/CHANGELOG.md` and root `CHANGELOG.md`: Established dual-level changelog tracking indexed by `docs/INDEX.md`.

### Changed
- **[Antigravity]** `AGENTS.md`, `CLAUDE.md`, `README.md`, `docs/INDEX.md`, `docs/08_AI_AGENT_BUILD_PROMPTS_AND_SAFETY.md`: Added shared Antigravity ↔ Claude Code rules `AGENT-013` (SOLID principles), `AGENT-014` (mandatory changelog & docs updates), and `AGENT-015` (mandatory subagent delegation instructions), plus accurate reference to `QuantPulseMasterProductSpecBookv2.pdf`.

## [2.0.0] - 2026-11-26
### Changed
- Full v1.0 -> v2.0 specification audit and refactoring (`AUD-01` through `AUD-16` resolved in `docs/DOCUMENTATION_AUDIT.md`):
  - Fixed Groww `subscribe_ltp` contract (`tsInMillis` + `ltp` only) and mandated closed-bar volume/OI reconciliation (`DATA-006`).
  - Migrated historical data spec from deprecated endpoint to `get_historical_candles`, `get_expiries`, and `get_contracts` (`DATA-002`).
  - Updated statutory STT schedule to Budget 2026 (`effective_from: 2026-04-01`: Futures sell `0.05%`, Options sell premium `0.15%`, `BT-004`).
  - Isolated blocking `feed.consume()` into daemon thread + bounded queue (`ARCH-002`), added Windows Threat Model (`SEC-001`–`008`), SEBI/NSE 58/2026 regulatory honesty (`PRD-006`), symmetric Short strategy rules (`STRAT-003`), and `OPEN_DECISIONS.md` (`DEC-01`–`DEC-08`).
