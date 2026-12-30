# Pillar 5 — Master E2E Audit Report, Actionable Ranking & `₹5,00,000` Playbook

- **Generated:** `2026-12-30 18:56:59 UTC`
- **Pre-Flight Gate (P0):** **PASS** | Branch `quant-tester` @ `1a2ff3f45883bb68741c2b1fa540f974eb3cf5c9`
- **Causality (P1):** **50/50 PASS** (`failed=0`) | **Accounting (P1):** CASH=`0.000000`, FNO=`0.000000`, OPTIONS=`0.000000`
- **Matrix Combos Evaluated (P2):** `87` | **FDR-Passing (`q < 0.05`, P3):** **`0`**
- **Live UI/API QA (P4):** API routes `53` | 5xx `0` | Screenshots `16` | Peak RSS `570.8 MB`
- **Statistical Caveat (Dynamic):** Wilcoxon tests `H0: median net PnL <= 0`. Right-skewed trend/options strategies with `< 50%` win rate can have negative median trade PnL yet high bootstrap `P(PF > 1)` in their winner tail — shown side by side below.

## 1. Verified FDR-Passing Combos (`BH q < 0.05`, Statistical Edge)

- **Zero combos passed BH-FDR `q < 0.05`.** Treat all positive returns below as unconfirmed/noisy until stronger OOS evidence exists.

## 2. Positive-P&L Executable Combos Below FDR (Top 10: `N>=20, Blk<=35%, DD>-50%`)

| combo_id | N (Cap-5) | Blk% | WR% | PF | Net (₹) | CAGR% | MaxDD% | P(PF>1) | Wilcoxon p | BH q |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `sahil_5param__OPT_ITM_1__1D__pos__L__5L` | 71 | 31.8 | 39.4 | 2.07 | 414,062 | 9.01 | -13.98 | 0.984 | 0.51371 | 1.00000 |
| `sahil_5param__OPT_ATM__1D__pos__L__5L` | 85 | 26.4 | 35.3 | 1.96 | 477,854 | 10.07 | -11.26 | 0.985 | 0.60622 | 1.00000 |
| `sahil_5param__OPT_ATM__1D__pos__L__10L` | 100 | 9.9 | 39.0 | 1.69 | 857,073 | 9.26 | -10.87 | 0.973 | 0.64992 | 1.00000 |
| `sahil_5param__OPT_ATM__1D__pos__L__1Cr` | 108 | 0.0 | 40.7 | 1.58 | 9,194,304 | 9.77 | -14.49 | 0.959 | 0.67936 | 1.00000 |
| `gfs_standard__CASH__1D__pos__L__1Cr` | 279 | 0.0 | 41.9 | 1.50 | 8,565,776 | 5.30 | -17.42 | 0.998 | 0.00464 | 0.06141 |
| `gfs_standard__CASH__1D__pos__L__10L` | 279 | 0.0 | 41.9 | 1.48 | 835,352 | 5.19 | -17.48 | 0.996 | 0.00660 | 0.06414 |
| `gfs_standard__CASH__1D__pos__L__5L` | 279 | 0.0 | 41.9 | 1.47 | 404,540 | 5.07 | -17.51 | 0.997 | 0.01028 | 0.08361 |
| `master_mtf_custom__CASH__1D__pos__L__1Cr` | 224 | 0.0 | 40.6 | 1.44 | 5,306,408 | 3.61 | -18.06 | 0.983 | 0.15179 | 0.67857 |
| `master_mtf_custom__CASH__1D__pos__L__10L` | 224 | 0.0 | 40.6 | 1.42 | 513,702 | 3.52 | -18.64 | 0.978 | 0.17834 | 0.75300 |
| `gfs_standard__FUT__1D__pos__L__1Cr` | 279 | 0.0 | 41.6 | 1.41 | 6,287,235 | 4.15 | -18.44 | 0.989 | 0.09140 | 0.43414 |

## 3. Worst Rejected / Negative-P&L Combos (Bottom 10)

| combo_id | N (Cap-5) | Blk% | WR% | PF | Net (₹) | Charges (₹) | RollSlip (₹) | MaxDD% |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ema_score_leader__CASH__1D__pos__L__1Cr` | 590 | 0.0 | 30.5 | 0.51 | -29,442,216 | 2,730,756 | 0 | -294.42 |
| `ema_score_leader__CASH__1D__ti__L__1Cr` | 590 | 0.0 | 30.5 | 0.51 | -29,442,216 | 2,730,756 | 0 | -294.42 |
| `mod_bb_pullback__FUT__1D__pos__L__1Cr` | 1082 | 0.1 | 37.5 | 0.78 | -12,239,860 | 4,976,358 | 781,123 | -124.64 |
| `mod_bb_pullback__CASH__1D__pos__L__1Cr` | 1083 | 0.0 | 38.5 | 0.83 | -11,234,197 | 4,946,421 | 0 | -117.36 |
| `sahil_5param__FUT__1D__pos__B__1Cr` | 313 | 0.3 | 37.7 | 0.74 | -8,037,377 | 3,106,497 | 1,383,144 | -83.68 |
| `ema_score_leader__FUT__1D__pos__L__1Cr` | 362 | 0.0 | 36.5 | 0.81 | -5,132,908 | 3,471,192 | 287,956 | -51.33 |
| `sahil_5param__FUT__1H__swing__L__1Cr` | 263 | 0.1 | 31.2 | 0.66 | -3,682,822 | 1,016,789 | 64,740 | -37.01 |
| `range_retest__FUT__1D__pos__L__1Cr` | 288 | 0.0 | 41.3 | 0.87 | -3,123,647 | 4,359,222 | 474,780 | -47.89 |
| `ema_score_leader__CASH__1D__pos__L__10L` | 590 | 0.0 | 30.5 | 0.51 | -2,967,959 | 311,336 | 0 | -296.80 |
| `ema_score_leader__CASH__1D__ti__L__10L` | 590 | 0.0 | 30.5 | 0.51 | -2,967,959 | 311,336 | 0 | -296.80 |

## 4. Instrument-to-Strategy Fit Matrix (`₹1Cr`, `positional`, `LONG`, Cap-5)

| Strategy | CASH 1D | FUTURES 1D | OPTIONS ATM |
|---|---|---|---|
| `adx_3atr_swing` | N=318, PF=1.28, Net=₹8,895,577, Blk=0%, NO | N=316, PF=1.13, Net=₹3,488,487, Blk=0%, NO | Not run |
| `ema_score_leader` | N=590, PF=0.51, Net=₹-29,442,216, Blk=0%, NO | N=362, PF=0.81, Net=₹-5,132,908, Blk=0%, NO | Not run |
| `gfs_advance` | N=300, PF=1.20, Net=₹4,735,025, Blk=0%, NO | N=300, PF=1.06, Net=₹1,187,901, Blk=0%, NO | N=174, PF=1.11, Net=₹2,879,215, Blk=0%, NO |
| `gfs_standard` | N=279, PF=1.50, Net=₹8,565,776, Blk=0%, NO | N=279, PF=1.41, Net=₹6,287,235, Blk=0%, NO | N=97, PF=0.93, Net=₹-1,133,523, Blk=0%, NO |
| `master_mtf_custom` | N=224, PF=1.44, Net=₹5,306,408, Blk=0%, NO | N=224, PF=1.35, Net=₹3,727,620, Blk=0%, NO | N=49, PF=0.93, Net=₹-472,963, Blk=0%, NO |
| `mod_bb_pullback` | N=1083, PF=0.83, Net=₹-11,234,197, Blk=0%, NO | N=1082, PF=0.78, Net=₹-12,239,860, Blk=0%, NO | Not run |
| `range_retest` | N=288, PF=1.02, Net=₹526,772, Blk=0%, NO | N=288, PF=0.87, Net=₹-3,123,647, Blk=0%, NO | Not run |
| `sahil_5param` | N=251, PF=1.24, Net=₹6,064,073, Blk=0%, NO | N=251, PF=1.07, Net=₹1,520,869, Blk=0%, NO | N=108, PF=1.58, Net=₹9,194,304, Blk=0%, NO |

## 5. Candid `₹5,00,000` Deployment Plan (Real Numbers Only)

- **Top Executable Risk-Bounded `₹5L` Combo (`N>=20, Blk<=30%, DD>-35%`):** `gfs_standard__CASH__1D__pos__L__5L`
  - Segment / Profile: `CASH` / `positional` (`1D`)
  - Cap-5 Trades: `279` | Blocked: `0.0%` | WR: `41.9%` | PF: `1.47`
  - Net P&L: `₹404,540` | CAGR (trading only): `5.07%` | Return on Deployed Capital: `166.2%`
  - Avg Capital Utilization: `37.2%` | Realized MaxDD: `-17.51%` | Boot `P(PF>1)`: `0.9972` | BH-FDR Pass: **`False`**
- **Slot Sizing & Risk Rules:** `max_concurrent = 5` equal cash slots (`<= ₹1,00,000` / `20%` per stock on Cash; `DEDICATED_RISK` `1R` stop-loss sizing capped inside each slot). Keep QuantPulse's 13-tier statistical risk circuit breaker active (`INDIFFERENT` → `ALERT` → `REACT 0.5R` → `QUIT 0.0R Hard Lock`, `30`-loss streak review).
- **Idle-Cash & Benchmark Context (from Pillar 3):**

| Portfolio | Capital (₹) | Trades | WR% | PF | Net PnL (₹) | CAGR% | Est Idle Yield (₹) | CAGR+Idle% | Avg Util% | MaxDD% | Sharpe |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2-Combo CASH (50/50): master_mtf_custom + gfs_standard | 500,000 | 503 | 41.4 | 1.44 | 325,152 | 4.27 | 266,443 | 6.73 | 34.0 | -15.34 | 0.82 |
| 3-Combo CASH (40/35/25): master_mtf + gfs_std + sahil_5param | 500,000 | 754 | 42.8 | 1.37 | 312,410 | 4.13 | 241,087 | 6.41 | 40.3 | -10.87 | 0.85 |
| Baseline: 100% LiquidBees (~6.5% p.a. pre-tax) | 500,000 | 0 | 0.0 | N/A | 563,998 | 6.50 | 563,998 | 6.50 | 0.0 | 0.00 | 0.00 |

## 6. Prioritized Engineering & UX Backlog (`P0 / P1 / P2`)

### P0 (Blockers)
- `0` P0 blockers found.

### P1 (High Priority)
- **[P1] Date-skew between Cash & F&O/Options lakes:** `NSE/CASH/1D` has rows up to `2026-12-30` while `NSE/FNO/1D` and `data/options/NSE/FNO` stop at `2026-12-29` (`01_CODE_CAUSALITY_DATA_AUDIT.md`).
- **[P1] Unadjusted corporate-action gaps in `NSE/CASH/1D`:** `2175` overnight gaps `>25%` detected (non-F&O small/mid-caps; avoid running uncurated full-Cash scans without split hygiene filtering).
- **[P1] Options default slippage mismatch:** `config/cost_schedules.yaml` (`equity_options.slippage.default_value = 0.005`, i.e., `0.5%`) vs `backend/app/backtest/options_backtest.py` (`OptionsBacktestConfig.option_slippage_pct = 1.0%`).

### P2 (Hygiene & Polish)
- **[P2] `backend/app/backtest/metrics.py:104`:** `profit_factor` returns `None` when `sum_losses_abs == 0.0` (0-loss winning sets); ensure UI/CSV exports label this clearly as `∞ / No Losses` instead of `0` or blank.
- **[P2] Silent exception handlers:** `5` `except ...: pass/continue` handlers found across `options_suggester.py` / `options_backtest.py` (`01_CODE_CAUSALITY_DATA_AUDIT.md`).
- **[P2] Module-level cache review:** `backend/app/strategy/options_suggester.py:50` (`_COST_CACHE`) — verify boundedness (small YAML dict, low risk).
- **[P2/UI]** **Screener (`desktop_screener.png`, `narrow_screener.png`):** Table card clips `Entry` column on the right at `1440×900` (and clips columns past `Score` at `1024×768`) inside its `overflow-x-auto` wrapper due to the right Split Inspector panel width. `FINNIFTY` renders as row #1 in `Swing Core` while `NSE/FNO/1H/FINNIFTY.parquet` is absent, producing `"No historical candles in Parquet lake yet"`. Status strip shows `Feed: Live Groww` even while the `EOD MODE` banner states `"Live WebSocket disabled"`.
- **[P2/UI]** **Setup Advisor (`desktop_advisor_evaluated.png`):** Real Bhavcopy options data rendered cleanly (`RELIANCE 25JAN 1230 CE`, `IVP 24%`, `2026-12-29`), though `1H` trigger bar is `2026-12-24` (5-day skew vs `2026-12-29` option chain) and the 1-OTM CE panel reported `"No 1-OTM CE contract available for RELIANCE"`.
- **[P2/UI]** **Charts (`desktop_charts.png`):** All 15/15 Lightweight Charts canvases rendered cleanly with TradingView-style `Bull` / `Bear` / `H-Bull` / `H-Bear` divergence pills; minor label density near the right edge of the candle pane (`T2 TT`/`T1 BM` clustering).
- **[P2/UI]** **Backtest Lab (`desktop_backtest_result.png`):** Rendered `RELIANCE 1H` (`SWING_CORE`, `Apr 1, 2026` STT `0.05`, `Rollover ON 0.55%`, `0 trades across 3445 bars`, `regime_gate_blocked (1415 bars)`).
- **[P2/UI]** **Paper Book (`desktop_risk_journal.png`):** Sub-header displays `30-Loss Lock (157/30 closed losses)` from cumulative `risk_state` while the `CLOSED TRADES` KPI card displays `0` (confusing state/history mismatch). Also note: in API QA, `POST /api/v1/paper/stage` returned `200` and created isolated temp DB row `#16`, while our script checked `id` instead of `trade_id`, so `DELETE` hit `999999` (`404`).
- **[P2/UI]** **Strategies (`desktop_strategies.png`):** Cleanly displays active primary MTF cards; raw internal key badge `sahil_5param` appears beside `MASTER 5-Param MTF` (backwards-compat identifier, not prose branding leak).
- **[P2/UI]** **Data Lake (`desktop_datalake.png`):** `WebSocket & Quote Poller` displays green **`STREAMING`** badge even in offline `MOCK_MODE` (`Ticks Processed: 0`, `"Live WebSocket disabled"`). App RSS RAM bar shows `319.12 / 350 MB` (`~91%`) at idle.
