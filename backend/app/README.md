# `backend/app/` — FastAPI Core Package

Single-process FastAPI + Uvicorn application served on `127.0.0.1:8000` (with static Vite build mounted at `/`).

## Entry Point
- `main.py` — Lifespan orchestration (`AppRuntimeState`), single-instance lockfile, security headers, CSRF bootstrap, router mounts, and SPA fallback.

## Domain Subpackages (SOLID Separation)
- [`backtest/`](./backtest/README.md) — MTF replay engine, April 2026 Indian cost model, 12-metric audit, Monte Carlo, XLSX/CSV exports.
- [`brokers/`](./brokers/README.md) — `BrokerAdapter` protocol, isolated `GrowwBrokerAdapter`, `MockBrokerAdapter`, and `NSEBhavcopyClient`.
- [`core/`](./core/README.md) — Config, credentials, lockfile, logging redaction, rate limiter, CSRF/security, IST time utils.
- [`indicators/`](./indicators/README.md) — Wilder technicals, TradingView-exact RSI(14) divergence, indicator catalog registry.
- [`journal/`](./journal/README.md) — Paper trading simulator, EOD Parquet replay, desktop/Telegram alerts, Excel journal export.
- [`models/`](./models/README.md) — SQLAlchemy async/sync SQLite WAL engine and ORM table definitions.
- [`risk/`](./risk/README.md) — 13-tier statistical risk matrix, circuit breaker (`INDIFFERENT/ALERT/REACT/QUIT`), NSE margins, 2-lot sizer.
- [`routers/`](./routers/README.md) — FastAPI HTTP & `/ws/live` WebSocket endpoints.
- [`services/`](./services/README.md) — Live tick aggregation, feed worker backoff, backfill reconciler, runtime coordinator.
- [`storage/`](./storage/README.md) — Zstd Parquet store (`15:30 IST` clamped), DuckDB memory-capped client, storage cap guard, CSV import.
- [`strategy/`](./strategy/README.md) — `sahil_5param` (`MASTER 5-Param MTF`), `master_mtf_custom` (`MASTER MTF Custom`), Swing scanners, ranked candle patterns, shared runner trail.
