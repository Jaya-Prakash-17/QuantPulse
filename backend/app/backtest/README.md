# `backend/app/backtest/` — Backtest Engine, Costs & Exports

Deterministic, look-ahead-free multi-timeframe replay engine with exact Indian statutory transaction costs and Monte Carlo simulation.

## Modules
- `engine.py` — `BacktestEngine` executing closed-bar MTF strategies (`sahil_5param`, `master_mtf_custom`, Swing scanners) with conservative SL-before-Target, gap-through SL fills, pending TTL/SL invalidation, NSE monthly expiry rollover (last Thu pre-Sept 2025, last Tue post-Sept 2025), 2-lot split exit, `candle_pattern` / `rsi_div_tag` attribution, and `END_OF_SERIES_MTM` separation.
- `cost_engine.py` — `IndianCostEngine` loading effective-dated `config/cost_schedules.yaml` (April 1, 2026 Futures STT `0.05%`, Cash Delivery STT `0.10%`, brokerage, exchange txn, SEBI, stamp duty, GST, DP charge, slippage ticks/`₹`/%, rollover carry/flat override).
- `metrics.py` — `TwelveMetricAudit` (All / Long / Short split, skewness with near-constant `NaN` guard, CV, expense ratio).
- `monte_carlo.py` — 10,000-run seeded bootstrap / permutation equity fan & `Sim. P(Quit Streak)`.
- `exporter.py` — Formula-injection-safe `.xlsx` & UTF-8-BOM `.csv` exporters for single and batch F&O runs (separate `"All Trades Combined"` and `"Open Positions (MTM)"` sheets; includes `"Candle Pattern"` and `"RSI Divergence"` columns with header-name currency formatting).

## Accounting Identity
`round(gross_pnl - total_charges, 2) == net_pnl` (rollover slippage folded into `gross_pnl` to match entry/exit slippage).
