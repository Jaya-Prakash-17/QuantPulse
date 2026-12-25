# `backend/tests/` — Automated Backend Test Suite

Deterministic pytest suite verifying indicators, causal MTF strategy rules, Indian transaction costs, NSE rollover, paper simulation parity, corporate actions, security headers, and V2.2a features.

## Running
```powershell
.\.venv\Scripts\pytest.exe backend/tests -v
```

## Key Suites
- `test_sahil_strategy.py` — Wilder indicators, causal HTF alignment, exact V2.1 `sahil_5param` (`MASTER 5-Param MTF`) tests.
- `test_v22_custom_and_div.py` — V2.2a ranked 10+10 candle patterns, pullback gate, confirmation modes, TradingView RSI(14) divergence causality, `master_mtf_custom` Swing SL/2R/15:15 skip, `daily_swing_low` parity, and export columns.
- `test_backtest_mc.py`, `test_rollover_and_daily_atr_runner.py`, `test_risk_engine.py`, `test_paper_journal.py`, `test_fno_lots.py`, `test_nse_margin_and_sizing.py`, `test_api_security.py`, `test_audit3..5_fixes.py`, `test_benchmark_phase10.py`.

## Safety
Tests isolate SQLite/Parquet writes into temporary paths; live `data/quantpulse.db` rows must remain untouched.
