# Pillar 1 — Code, Causality & Real Data Hygiene Audit

- **Generated:** `2026-12-30 18:15:48 UTC`
- **Causality Prefix-Truncation:** **50/50 PASS** (`failed=0`)
- **Accounting Max Abs Diff:** CASH=`0.000000`, FNO=`0.000000`, OPTIONS=`0.000000`
- **Live `growwapi` Imports Outside `groww_adapter.py`:** `0`
- **SQLite Integrity Check:** `['ok']` (`fk_violations=0`)

## 1. Real Data Lake Integrity Scan

| Segment/TF | Files | Rows | <=0 OHLC | NaN/Inf | Dup TS | OHLC Inv Viol | >25% 1D Gaps | Offending Files |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `NSE/CASH/1D` | 3533 | 3,477,264 | 0 | 0 | 0 | 0 | 2175 | 0 |
| `NSE/CASH/1H` | 223 | 774,278 | 0 | 0 | 0 | 0 | 0 | 0 |
| `NSE/CASH/15m` | 2 | 79,228 | 0 | 0 | 0 | 0 | 0 | 0 |
| `NSE/FNO/1D` | 313 | 627,947 | 0 | 0 | 0 | 0 | 55 | 0 |
| `NSE/FNO/1H` | 223 | 774,278 | 0 | 0 | 0 | 0 | 0 | 0 |
| `NSE/FNO/15m` | 2 | 79,228 | 0 | 0 | 0 | 0 | 0 | 0 |

- **`NSE/CASH/1D` Max Date Distribution (Top):** `{'2026-12-30': 2834, '2026-12-29': 12, '2026-12-28': 1, '2026-12-24': 4, '2026-12-23': 5, '2026-12-22': 2, '2026-12-21': 2, '2026-12-18': 3}`
- **`NSE/FNO/1D` Max Date Distribution (Top):** `{'2026-12-29': 224, '2026-12-24': 2, '2026-10-27': 1, '2026-10-22': 1, '2026-08-25': 1, '2026-07-28': 2, '2026-06-30': 1, '2026-04-28': 4}`

### Options Lake (`data/options/NSE/FNO`)

- Files: `324` | Rows: `14,342,490` | `<=0` close: `0` | `NaN/Inf` close: `0` | `<=0` strike: `0` | Duplicate keys: `0` | Offending files: `0`
- Max Date Distribution (Top): `{'2026-12-29': 224, '2026-11-23': 2, '2026-10-27': 1, '2026-10-22': 1, '2026-08-25': 1, '2026-07-28': 2, '2026-06-30': 1, '2026-04-28': 4}`

### Top >25% 1D Overnight Gaps — `NSE/CASH/1D` (total `2175`)

| Symbol | Date | Prev Close | Close | % Change |
|---|---|---:|---:|---:|
| `KAUSHALYA` | `2024-03-04` | 8.70 | 781.55 | +8883.33% |
| `DIACABS` | `2024-09-30` | 43.35 | 1395.25 | +3118.57% |
| `SUMEETINDS` | `2025-07-03` | 3.90 | 95.41 | +2346.41% |
| `ARIHANT` | `2026-04-20` | 39.65 | 907.55 | +2188.90% |
| `RUCHI` | `2020-06-16` | 68.35 | 1028.70 | +1405.05% |
| `SABTNL` | `2025-01-13` | 80.90 | 938.95 | +1060.63% |
| `ELECTHERM` | `2024-11-11` | 95.45 | 1100.45 | +1052.91% |
| `UVSL` | `2020-08-18` | 0.05 | 0.55 | +1000.00% |
| `BLUECHIP` | `2025-05-05` | 0.60 | 6.31 | +951.67% |
| `MITTAL` | `2026-12-28` | 0.89 | 8.87 | +896.63% |
| `PROINDIA` | `2021-11-22` | 8.45 | 84.15 | +895.86% |
| `CCCL` | `2024-09-10` | 1.50 | 14.59 | +872.67% |
| `CCAVENUE` | `2026-10-19` | 13.83 | 130.05 | +840.35% |
| `VIKASMCORP` | `2020-08-18` | 1.75 | 14.40 | +722.86% |
| `S&SPOWER` | `2025-01-20` | 50.30 | 385.30 | +666.00% |

### Top >25% 1D Overnight Gaps — `NSE/FNO/1D` (total `55`)

| Symbol | Date | Prev Close | Close | % Change |
|---|---|---:|---:|---:|
| `PATANJALI` | `2020-01-27` | 111.67 | 5.67 | -94.93% |
| `YESBANK` | `2020-03-17` | 37.10 | 58.65 | +58.09% |
| `YESBANK` | `2020-03-06` | 36.80 | 16.15 | -56.11% |
| `PNB` | `2017-10-25` | 138.20 | 202.05 | +46.20% |
| `YESBANK` | `2020-03-16` | 25.55 | 37.10 | +45.21% |
| `INDUSINDBK` | `2020-03-26` | 301.30 | 435.90 | +44.67% |
| `IDEA` | `2020-02-19` | 3.00 | 4.20 | +40.00% |
| `BANDHANBNK` | `2020-03-26` | 154.75 | 215.60 | +39.32% |
| `CANBK` | `2017-10-25` | 63.42 | 87.98 | +38.73% |
| `POLICYBZR` | `2026-09-24` | 1886.30 | 1207.20 | -36.00% |
| `IDEA` | `2019-11-19` | 4.45 | 6.05 | +35.96% |
| `YESBANK` | `2020-03-11` | 21.25 | 28.80 | +35.53% |
| `IDEA` | `2020-03-18` | 4.85 | 3.15 | -35.05% |
| `UNIONBANK` | `2017-10-25` | 131.40 | 176.30 | +34.17% |
| `BANKINDIA` | `2017-10-25` | 140.55 | 188.50 | +34.12% |

### Read-Only SQLite Health (`data/quantpulse.db`)

- Integrity: `['ok']` | Foreign Key Violations: `0`
- Symbol Health Distribution: `[('HEALTHY', 223), ('QUARANTINED', 1)]`
- Table Row Counts: `{'watchlists': 2, 'instruments': 151286, 'strategy_configs': 0, 'screener_signals': 3138, 'risk_state': 12, 'risk_audit_log': 17, 'backtest_runs': 371, 'paper_trades': 4, 'corporate_actions': 95, 'backfill_checkpoints': 224, 'sync_events': 16, 'symbol_health': 224, 'fno_lot_sizes': 224, 'alembic_version': 0, 'nse_margin_rates': 18999}`

## 2. Prefix-Truncation Look-Ahead & Causality Verification

Tested on **10 real liquid symbols**: `RELIANCE, TCS, HDFCBANK, INFY, ICICIBANK, SBIN, LT, AXISBANK, BHARTIARTL, ITC` (`1D` cutoff `2024-12-31`, `1H` cutoff `2025-06-30`). All input frames (`exec`, `daily`, `weekly`, `monthly`, `NIFTY`) truncated strictly to `bar_close_time <= T_cut`.

| Symbol | Strategy | Style | Closed Trades <= Cut | Full <= Cut | Result |
|---|---|---|---:|---:|---|
| `RELIANCE` | `sahil_5param` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `RELIANCE` | `master_mtf_custom` | `positional(1D)` | 0 | 0 | PASS (EXACT_MATCH) |
| `RELIANCE` | `gfs_standard` | `positional(1D)` | 4 | 4 | PASS (EXACT_MATCH) |
| `RELIANCE` | `gfs_advance` | `positional(1D)` | 9 | 9 | PASS (EXACT_MATCH) |
| `TCS` | `sahil_5param` | `positional(1D)` | 1 | 1 | PASS (EXACT_MATCH) |
| `TCS` | `master_mtf_custom` | `positional(1D)` | 0 | 0 | PASS (EXACT_MATCH) |
| `TCS` | `gfs_standard` | `positional(1D)` | 0 | 0 | PASS (EXACT_MATCH) |
| `TCS` | `gfs_advance` | `positional(1D)` | 6 | 6 | PASS (EXACT_MATCH) |
| `HDFCBANK` | `sahil_5param` | `positional(1D)` | 3 | 3 | PASS (EXACT_MATCH) |
| `HDFCBANK` | `master_mtf_custom` | `positional(1D)` | 4 | 4 | PASS (EXACT_MATCH) |
| `HDFCBANK` | `gfs_standard` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `HDFCBANK` | `gfs_advance` | `positional(1D)` | 8 | 8 | PASS (EXACT_MATCH) |
| `INFY` | `sahil_5param` | `positional(1D)` | 6 | 6 | PASS (EXACT_MATCH) |
| `INFY` | `master_mtf_custom` | `positional(1D)` | 0 | 0 | PASS (EXACT_MATCH) |
| `INFY` | `gfs_standard` | `positional(1D)` | 3 | 3 | PASS (EXACT_MATCH) |
| `INFY` | `gfs_advance` | `positional(1D)` | 10 | 10 | PASS (EXACT_MATCH) |
| `ICICIBANK` | `sahil_5param` | `positional(1D)` | 5 | 5 | PASS (EXACT_MATCH) |
| `ICICIBANK` | `master_mtf_custom` | `positional(1D)` | 0 | 0 | PASS (EXACT_MATCH) |
| `ICICIBANK` | `gfs_standard` | `positional(1D)` | 3 | 3 | PASS (EXACT_MATCH) |
| `ICICIBANK` | `gfs_advance` | `positional(1D)` | 8 | 8 | PASS (EXACT_MATCH) |
| `SBIN` | `sahil_5param` | `positional(1D)` | 0 | 0 | PASS (EXACT_MATCH) |
| `SBIN` | `master_mtf_custom` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `SBIN` | `gfs_standard` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `SBIN` | `gfs_advance` | `positional(1D)` | 6 | 6 | PASS (EXACT_MATCH) |
| `LT` | `sahil_5param` | `positional(1D)` | 5 | 5 | PASS (EXACT_MATCH) |
| `LT` | `master_mtf_custom` | `positional(1D)` | 1 | 1 | PASS (EXACT_MATCH) |
| `LT` | `gfs_standard` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `LT` | `gfs_advance` | `positional(1D)` | 10 | 10 | PASS (EXACT_MATCH) |
| `AXISBANK` | `sahil_5param` | `positional(1D)` | 3 | 3 | PASS (EXACT_MATCH) |
| `AXISBANK` | `master_mtf_custom` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `AXISBANK` | `gfs_standard` | `positional(1D)` | 3 | 3 | PASS (EXACT_MATCH) |
| `AXISBANK` | `gfs_advance` | `positional(1D)` | 7 | 7 | PASS (EXACT_MATCH) |
| `BHARTIARTL` | `sahil_5param` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `BHARTIARTL` | `master_mtf_custom` | `positional(1D)` | 1 | 1 | PASS (EXACT_MATCH) |
| `BHARTIARTL` | `gfs_standard` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `BHARTIARTL` | `gfs_advance` | `positional(1D)` | 11 | 11 | PASS (EXACT_MATCH) |
| `ITC` | `sahil_5param` | `positional(1D)` | 5 | 5 | PASS (EXACT_MATCH) |
| `ITC` | `master_mtf_custom` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `ITC` | `gfs_standard` | `positional(1D)` | 2 | 2 | PASS (EXACT_MATCH) |
| `ITC` | `gfs_advance` | `positional(1D)` | 5 | 5 | PASS (EXACT_MATCH) |
| `RELIANCE` | `sahil_5param` | `swing_core(1H)` | 0 | 0 | PASS (EXACT_MATCH) |
| `RELIANCE` | `master_mtf_custom` | `swing_core(1H)` | 0 | 0 | PASS (EXACT_MATCH) |
| `TCS` | `sahil_5param` | `swing_core(1H)` | 0 | 0 | PASS (EXACT_MATCH) |
| `TCS` | `master_mtf_custom` | `swing_core(1H)` | 0 | 0 | PASS (EXACT_MATCH) |
| `HDFCBANK` | `sahil_5param` | `swing_core(1H)` | 4 | 4 | PASS (EXACT_MATCH) |
| `HDFCBANK` | `master_mtf_custom` | `swing_core(1H)` | 0 | 0 | PASS (EXACT_MATCH) |
| `INFY` | `sahil_5param` | `swing_core(1H)` | 3 | 3 | PASS (EXACT_MATCH) |
| `INFY` | `master_mtf_custom` | `swing_core(1H)` | 1 | 1 | PASS (EXACT_MATCH) |
| `ICICIBANK` | `sahil_5param` | `swing_core(1H)` | 3 | 3 | PASS (EXACT_MATCH) |
| `ICICIBANK` | `master_mtf_custom` | `swing_core(1H)` | 0 | 0 | PASS (EXACT_MATCH) |

## 3. April 1, 2026 Cost Schedule & Accounting Reconciliation

- Loaded `config/cost_schedules.yaml` `effective_from=2026-04-01`:
  - `cash_delivery`: STT buy `0.100%`, sell `0.100%`, DP `₹13.50` + `18%` GST (`₹15.93`/sell), default slippage `2 ticks`
  - `equity_futures`: STT sell `0.050%`, brokerage flat `₹20.00`, default slippage `2 ticks`
  - `equity_options`: STT sell `0.150%`, `cost_schedules.yaml` default slippage `0.50%` vs `OptionsBacktestConfig.option_slippage_pct` default **`1.00%`** (documented config mismatch — backtest engine applies `1.0%` per side directly to fills and passes `0.0` to `IndianCostEngine`)

| Segment | Real Trades | Gross PnL (₹) | Total Charges (₹) | Rollover Slip (₹, in Gross) | Net PnL (₹) | Max `|round(G-C,2)-N|` |
|---|---:|---:|---:|---:|---:|---:|
| `CASH` | 14 | -463,530.75 | 62,670.12 | 0.00 | -526,200.87 | `0.000000` |
| `FNO` | 14 | -399,839.11 | 89,659.36 | 2,077.20 | -489,498.47 | `0.000000` |
| `OPTIONS` | 13 | -1,679,438.25 | 11,792.32 | 0.00 | -1,691,230.57 | `0.000000` |

## 4. Static Bug, Edge-Case & Architecture Scan

- **12-Metric `profit_factor` edge case:** profit_factor returns None (not inf or 0.0) when sum_losses_abs == 0.0 (metrics.py:104)
- **`growwapi` imports outside `groww_adapter.py`:** `0` 
- **Direct live order calls (`place_order`/`modify_order`/`cancel_order`) in scanned dirs:** `0`
- **Hardcoded OS paths (`D:\`, `C:\`, `/Users/`, `/home/`):** `0`
- **Module-level `*CACHE*` dict declarations:** `1`
- **Silent exception handlers (`except ...: pass/continue`):** `5`

### Module-Level Cache Dicts (RAM Review)

- `backend/app/strategy/options_suggester.py:50` — `_COST_CACHE: dict[str, dict[str, Any]] | None`

### Silent Exception Handlers (showing up to 30 of 5)

- `backend/app/strategy/options_suggester.py:608` — `except ValueError: continue`
- `backend/app/strategy/options_suggester.py:721` — `except ValueError: continue`
- `backend/app/strategy/options_suggester.py:512` — `except ValueError: continue`
- `backend/app/strategy/options_suggester.py:729` — `except ValueError: continue`
- `backend/app/backtest/options_backtest.py:384` — `except ValueError: continue`
