# `backend/app/models/` — SQLite WAL Database & ORM Schema

SQLAlchemy 2.x async/sync engine and declarative ORM table models backed by SQLite in WAL mode (`data/quantpulse.db`).

## Modules
- `database.py` — `AsyncSessionLocal`, `write_session()`, WAL/busy-timeout pragmas, and safe `backup_sqlite_db()` with temp-file cleanup.
- `tables.py` — ORM models: `Watchlist`, `ScreenerSignal`, `PaperTrade`, `RiskState`, `RiskAuditLog`, `BacktestRun`, `SyncEvent`, and operational metadata tables.
