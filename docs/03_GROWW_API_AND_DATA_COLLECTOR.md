# Volume 3: Groww Trade API Integration & Canonical Market-Data Contract

**Version:** `2.0.0` | **Last Verified:** `2026-11-26` (All SDK methods & limits verified against `SRC-01`–`SRC-05`)

## 3.1 Broker-Agnostic Adapter & Instrument Master (`DATA-001` to `DATA-003`)
- **`DATA-001` (`BaseBrokerAdapter`):** Only `backend/app/brokers/groww_adapter.py` may import `growwapi`. All live order methods (`place_order`, `place_smart_order_gtt`, `place_smart_order_oco`) **MUST** check `EXECUTION_MODE` and raise `PaperOnlyGuardError` in V1.
- **`DATA-002` (Current Historical Data Method — NOT Deprecated Endpoint):** MUST use `get_historical_candles`, `get_expiries`, and `get_contracts` (`SRC-03`), **NEVER** the deprecated `get_historical_candle_data` (`SRC-02`). Backfill chunking **MUST** respect verified per-request duration limits while acknowledging total history availability (F&O/Equity/Index from 2020 per `SRC-03`):
  - `1m`, `2m`, `3m`, `5m`: max **30 days / request**
  - `10m`, `15m`, `30m`: max **90 days / request**
  - `1H`, `4H`, `1D`, `1W`, `1M`: max **180 days / request**
- **`DATA-003` (Daily Instrument Master Refresh):** At startup each trading day, download Groww's instruments CSV (`SRC-04`) into SQLite `instruments` to resolve `exchange_token`, `groww_symbol`, `lot_size`, `tick_size`, and active F&O `expiry_date` / `strike_price`. Reject any symbol missing a valid `exchange_token`.

## 3.2 Per-Category Rate Limiting & Daily Token Cache (`DATA-004` to `DATA-005`)
- **`DATA-004` (Category-Aware Throttling):** Groww enforces **separate** rate-limit buckets (`SRC-01`). QuantPulse **MUST** maintain independent async token buckets (configured conservatively in `config.yaml` below provider ceilings):

| Groww Category | Provider Limit (`SRC-01`) | QuantPulse Default App Cap | Notes |
| :--- | :--- | :--- | :--- |
| **Authentication** | 30/min; **150 / 24 hours** | **1 token / trading day** (max 5/day on error) | Cache daily token via OS keyring (`SEC-001`); respect SEBI daily 2FA reset (`SRC-08`). |
| **Live Data REST** | 10/sec; **300 / min** | `4 req/sec`; `180 req/min` | Used for `get_historical_candles`, `get_quote`, `get_ltp`, `get_ohlc`. |
| **Non-Trading REST** | 20/sec; **500 / min** | `8 req/sec`; `300 req/min` | Used for instruments, positions/holdings (V2). |
| **Orders REST (V2)** | 10/sec; **250 / min** | **Disabled in V1** (`PaperOnlyGuardError`) | V2 also capped at `<= 5 OPS` (below SEBI 10 OPS threshold, `SRC-10`). |
| **GrowwFeed WebSocket** | **1,000 instruments** max | Default `200` (`DEC-08`); hard cap `1,000` | Runs in dedicated blocking thread (`ARCH-002`) with exponential reconnect backoff + jitter. |

## 3.3 Canonical Live-Data Contract & Volume/OI Reconciliation (`DATA-006`)
Verified from official Groww Feed documentation (`SRC-04`, checked `2026-11-26`):
- `GrowwFeed.subscribe_ltp()` emits **`tsInMillis`** and **`ltp`** ONLY. It does **NOT** include traded `volume`, `oi`, or `bid/ask`.
- `GrowwFeed.subscribe_market_depth()` emits **`tsInMillis`**, **`buyBook`**, and **`sellBook`** ONLY.
- `GrowwFeed.subscribe_index_value()` emits **`tsInMillis`** and **`value`** ONLY.

**Mandatory Engineering Rules (`DATA-006`):**
1. **Never Synthesize Volume or OI:** The `CandleAggregator` **MUST NOT** fabricate volume or OI from LTP tick counts.
2. **Provisional Forming Bar:** Live ticks update `open`, `high`, `low`, `close` of the forming bar (`is_closed = FALSE`, `volume = NULL`, `oi = NULL`, `bar_state = PROVISIONAL`).
3. **Closed-Bar Reconciliation:** Within 5 seconds after each candle close boundary (`bar_close_time`), a background reconciler fetches the finalized exchange candle (`OHLC + Volume + OI`) via `get_historical_candles()` (batched within the `Live Data` rate bucket), writes it atomically to Parquet (`is_closed = TRUE`), and triggers confirmed-close strategy evaluation (including OBV). See `DEC-07` for optional 15s `get_quote()` polling on the single open Chart Inspector symbol.
4. **Data Quality Guards:** Drop duplicate/out-of-order timestamps (`tsInMillis < last_ts`), flag feed as `STALE` in the UI if no heartbeat/tick arrives for `> 15 seconds` during NSE market hours (`09:15–15:30 IST`), and log clock-drift warnings if `abs(local_epoch_ms - tsInMillis) > 3000 ms`.
