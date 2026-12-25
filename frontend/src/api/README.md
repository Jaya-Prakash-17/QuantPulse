# `frontend/src/api/` — Typed Backend API Client

Single HTTP client abstraction wrapping FastAPI `/api/v1/*` and `/api/catalog/*` endpoints with localhost CSRF token management.

## Files
- `client.ts` — `QuantPulseApiClient` and `ApiError` covering system health, watchlists, screener scans (including V2.2a `master_mtf_custom` parameters), chart series (`candle_markers`, `rsi_divergences`, `rsi14`), single/batch backtests & Blob exports, paper trades CRUD/simulation, risk state/CAPA, and catalog endpoints.
