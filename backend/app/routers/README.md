# `backend/app/routers/` — FastAPI HTTP & WebSocket Routers

Thin HTTP and WebSocket transport layer delegating all domain work to services, engines, and pure strategy modules.

## Routers
- `screener.py` — Watchlists, `/screener/universe`, `/screener/strategies`, `/screener/scan` (forwards V2.2a `master_mtf_custom` overrides), `/screener/lot-sizes`, `/screener/margins`, `/screener/sync-bhavcopy`, `/screener/backfill`, and `/charts/...` (returns `rsi14`, `candle_markers`, and `rsi_divergences`).
- `backtest.py` — Single (`/backtest/run` via `ProcessPoolExecutor`), F&O Batch (`/backtest/batch`), `/backtest/runs`, and `.xlsx`/`.csv` exports (`/backtest/export`, `/backtest/batch/export`).
- `paper.py` — Stage, list, manually close, simulate EOD, delete, bulk-delete paper trades, and Excel export.
- `risk.py` — `/risk/state`, `/risk/size-preview` (off-loop SQLite lookups), and `/risk/unlock-capa`.
- `catalog.py` — Dynamic `GET /api/catalog/strategies` and `GET /api/catalog/indicators`.
- `system.py` — Health/RSS telemetry, settings, credential status, Groww connect, and async SQLite backup.
- `ws.py` — Authenticated localhost `/ws/live` tick broadcast channel.
