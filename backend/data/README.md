# `backend/data/` — Corporate Actions, F&O Lots & Heal Engine

Data-integrity modules maintaining split/bonus-clean Parquet files and official NSE contract metadata inside SQLite.

## Modules
- `corporate_actions.py` — Programmatic `corporate_actions` SQLite ledger (splits/bonuses + manual overrides from `config/corporate_actions_overrides.csv`) and `SPLIT_SUSPECT` quarantine queries.
- `fno_lots.py` — Official NSE `fo_mktlots.csv` sync & `resolve_contract_lot_size()` lookup.
- `heal_engine.py` — Split/bonus healing engine (`15:30 IST` intraday close clamping during rewrites) and outlier-hardened `resolve_active_fno_universe()`.
