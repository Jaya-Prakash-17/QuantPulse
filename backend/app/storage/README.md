# `backend/app/storage/` — Parquet Lake, DuckDB & Storage Guard

Local-first columnar data lake designed for 8 GB RAM laptops (`memory_limit <= 256MB` live, `<= 512MB` backtest, `data/ <= 2.0 GB`).

## Modules
- `parquet_store.py` — Atomic Zstd Parquet writer/reader (`data/parquet/{EXCHANGE}/{SEGMENT}/{INTERVAL}/{SYMBOL}.parquet`), `bar_open_time` deduplication, and vectorized `15:30 IST` intraday session-close clamping.
- `duckdb_client.py` — Thread-safe `duckdb_connection()` helper enforcing memory caps by mode (`LIVE` / `BACKTEST`).
- `storage_guard.py` — Disk-usage checks against the configurable `data_storage_cap_gb` ceiling.
- `corporate_actions.py` — Heuristic overnight split-gap warning badge generator for Screener rows.
- `csv_importer.py` — Safe broker tradebook CSV importer with column normalization.
