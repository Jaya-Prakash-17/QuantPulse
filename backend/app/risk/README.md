# `backend/app/risk/` — 13-Tier Risk Matrix, Margins & Sizing

Statistical risk management, circuit-breaker state machine, official NSE Clearing margin lookup, and 2-lot position sizing.

## Modules
- `matrix.py` — 13-tier Statistical Risk Matrix (default 21% accuracy -> `OAS=520`, `RiskCapitalMode` `CONSERVATIVE` vs `DEDICATED_RISK`, `compute_one_r`).
- `circuit_breaker.py` — `INDIFFERENT -> ALERT -> REACT (0.5R) -> QUIT (0.0R)` state machine with `unlock_capa()` reset and safe closing of already-open positions while `QUIT` is active.
- `nse_margin.py` — Syncs & resolves official NSE Clearing `FOVOLT` (SPAN+ELM) and `C_VAR1` (VaR+ELM) margin rates.
- `sizer.py` — `calculate_position_size()` (dynamic F&O lot count, margin affordability, `TWO_LOT_SPLIT` vs `SINGLE_LOT_FALLBACK`), and `evaluate_breakeven_trailed_stop()`.
