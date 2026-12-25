# `backend/scripts/` — Historical Backfill Scripts

Standalone CLI scripts for initial data-lake bootstrapping.

## Files
- `backfill_nse_bhavcopy.py` — Resumable, checkpointed historical downloader fetching NSE UDiFF CM & FO Bhavcopy archives into QuantPulse's Parquet lake (zero broker credentials required).
