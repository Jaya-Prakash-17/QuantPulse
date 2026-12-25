# `backend/` — QuantPulse Python Backend

Native Python 3.12+ backend hosting the FastAPI REST/WebSocket server, DuckDB/Parquet data lake, SQLite WAL journal, deterministic indicator & strategy engines, Indian cost-aware backtester, and automated test suite.

## Subdirectories
- [`app/`](./app/README.md) — Core FastAPI application package (`main.py` + domain modules).
- [`alembic/`](./alembic/README.md) — SQLite schema migration scripts.
- [`data/`](./data/README.md) — Corporate-action ledger, NSE F&O lot-size sync, and Parquet self-healing utilities.
- [`scripts/`](./scripts/README.md) — Historical NSE UDiFF Bhavcopy backfill script.
- [`tests/`](./tests/README.md) — Deterministic pytest unit, parity, audit, and benchmark suites.
- `benchmarks/` — Local RSS / latency benchmark harness.
- `indicators/` & `strategies/` — Thin catalog shim packages exposing backend metadata registries.

## Safety & Invariants
- Strictly enforces `EXECUTION_MODE=PAPER_ONLY` (`AGENT-005`).
- Zero Docker, Redis, Postgres, or Electron dependencies.
