# `backend/app/indicators/` — Deterministic Indicators & Divergence

Pure, vectorized technical indicator implementations matching broker/TradingView math (Wilder RMA smoothing, population SD `ddof=0` for Modified BB).

## Modules
- `technical.py` — `ema`, `sma`, `modified_bollinger` (`20, 1.0 SD, ddof=0`), `rsi` (Wilder), `adx_dmi` (Wilder, 28-bar warmup), `atr`, `stochastic_k`, `stoch_rsi`, `cci`, `obv` (closed-bar only), `check_obv_divergence`, `round_to_tick`.
- `divergence.py` — **V2.2a Pillar 3:** TradingView-exact strictly causal RSI(14) divergence detector (`REG_BULL`, `REG_BEAR`, `HID_BULL`, `HID_BEAR`; `pivot_left=5`, `pivot_right=5`, `range_lower=5`, `range_upper=60`, `confirmed_idx = pivot_idx + 5`, zero look-ahead).
- `registry.py` — Dynamic metadata registry backing `GET /api/catalog/indicators`.
