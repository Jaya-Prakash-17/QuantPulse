# `backend/app/journal/` — Paper Trading, Alerts & Excel Journal

Local paper-trade execution engine, EOD Parquet candle replay simulator, opt-in notifications, and spreadsheet exporter.

## Modules
- `paper_simulator.py` — `PaperTradingSimulator` (stages orders with `max_concurrent_positions` & direction/SL invariants, auto-TTL `expires_at_utc`, silent-feed sweep, EOD `simulate_from_parquet_candles()` replay with opening-bell SL invalidation, causal `as_of_utc` slicing, shared `runner_trail.py` supporting `atr_pivot` and `daily_swing_low`).
- `alerts.py` — Desktop & opt-in Telegram alerts (`AlertEventType` for Lot-1 hits, circuit-breaker transitions, feed staleness).
- `excel_exporter.py` — Formula-injection-safe (`sanitize_spreadsheet_cell`) paper-trade `.xlsx` exporter.
