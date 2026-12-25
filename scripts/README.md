# `scripts/` — Operational Sync, Audit & Backfill CLI Tools

Operator-facing maintenance scripts run from the repository root using the local `.venv` interpreter.

## Scripts
- `daily_sync.py` — Daily incremental EOD update (Bhavcopy + corporate actions + NSE lots + margins + EOD paper simulation). Run from repo root: `.\.venv\Scripts\python.exe scripts/daily_sync.py`.
- `backfill_and_heal_db.py` — Resumable, rate-limit-safe full F&O backfill & DB healing worker (`2020-01-01 → present`).
- `audit_db_consistency.py` — Read-only verification checking Parquet/SQLite integrity, `1H` vs `1D` split alignment, and `15:30 IST` close timestamps.
- `smoke_backtest_fno.py` — Lightweight CLI smoke test over F&O backtest execution.
