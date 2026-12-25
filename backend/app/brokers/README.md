# `backend/app/brokers/` — Broker & Market-Data Adapters

Liskov-substitutable broker adapter layer enforcing V1 `PAPER_ONLY` isolation (`DATA-001`, `AGENT-005`).

## Modules
- `base.py` — `BrokerAdapter` protocol and canonical DTOs (`Candle`, `Quote`, `Instrument`, `PaperOnlyGuardError`).
- `groww_adapter.py` — **Sole module allowed to import `growwapi`**. Provides NSE `15:30 IST`-clamped historical candles, quote normalization, instrument lookup, and `PaperOnlyGuardError` on all order-placement methods.
- `mock_adapter.py` — Deterministic offline mock adapter used in tests and unauthenticated local startup.
- `nse_bhavcopy_adapter.py` — `NSEBhavcopyClient` downloading official NSE UDiFF CM & FO EOD Bhavcopy archives (zero broker credentials required) with checkpointing and optional HTF (`1W`/`1M`) rebuild.

## Invariants
- Never import `growwapi` outside `groww_adapter.py`.
- Zero deprecated `get_historical_candle_data` references.
- Live order placement always raises `PaperOnlyGuardError` in V1.
