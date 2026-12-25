# `backend/app/strategy/` — Strategies, Patterns & Runner Trail

Pure deterministic multi-timeframe strategy logic shared identically across Screener, BacktestEngine, and PaperTradingSimulator.

## Modules
- `sahil_5param.py` — Core `Sahil5ParamStrategy` (`sahil_5param` / `MASTER 5-Param MTF`, V2.1 exact), `MASTER_CUSTOM_DEFAULT_PARAMS` (`master_mtf_custom` / `MASTER MTF Custom`, V2.2a), `STYLE_MATRIX`, 3-TF EMA scoring (`0–3`), `compute_custom_trade_levels()` (Swing Low/High SL + floor + `max_sl_pct` cap), `is_last_15m_ist()`, and `STRATEGY_REGISTRY`.
- `price_action.py` — **V2.2a Pillar 1:** Ranked 10 bullish + 10 bearish candlestick patterns (`T1/T2/T3`), 10-bar pullback context gate, `1H` flat-open engulfing tolerance, `high_break_stop` vs `close_above_high` confirmation modes, `format_pattern_badge()`, `scan_candle_patterns_for_chart()`, plus exact V2.1 legacy path for `sahil_5param`.
- `swing_scanners.py` — `SCANNER_CATALOG` & `evaluate_scanner_strategy()` (`sahil_5param`, `master_mtf_custom`, `adx_3atr_swing`, `mod_bb_pullback`, `range_retest`, `ema_score_leader`) with V2.2a badge enrichment.
- `runner_trail.py` — Shared monotonic Lot-2 trailing helper supporting `atr_pivot` (with Daily `ATR(5)` floor & TF-aware lookback) and `daily_swing_low` (5-bar closed 1D swing low/high ± `0.25×Daily ATR(5)`).
- `mtf.py` — Strictly causal HTF filtering (`bar_close_time <= exec_bar_close_time`).
- `registry.py` — Dynamic strategy rule-book backing `GET /api/catalog/strategies`.
