# `backend/app/services/` — Live Runtime & Ingestion Services

Asynchronous runtime orchestration separating live tick processing, reconnection backoff, and historical reconciliation from routes.

## Modules
- `runtime_state.py` — `AppRuntimeState` holding broker adapter, `CandleAggregator`, persistent `PaperTradingSimulator`, feed worker, and 30s silent-feed pending-order TTL sweep.
- `candle_aggregator.py` — Builds `PROVISIONAL` live bars (`volume=NULL`, `oi=NULL`), drops pre-open ticks, and prevents post-close duplicate flushes.
- `feed_worker.py` — Exponential-backoff reconnect loop for live tick consumption.
- `reconciler.py` — `HistoricalBackfillService` writing reconciled historical candles from the active `BrokerAdapter` into Parquet.
