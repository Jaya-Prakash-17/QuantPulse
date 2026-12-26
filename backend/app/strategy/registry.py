"""Dynamic Strategy Catalog Registry backed by live QuantPulse strategies.

SRP & Open/Closed (AGENT-013):
Reads `SCANNER_CATALOG`, `STYLE_MATRIX`, and strategy rule metadata directly from
the implemented strategy modules so `/api/catalog/strategies` mirrors live code.
"""

from __future__ import annotations

from typing import Any

from backend.app.strategy.sahil_5param import STYLE_MATRIX, StyleProfile
from backend.app.strategy.swing_scanners import SCANNER_CATALOG

_STRATEGY_RULE_BOOK: dict[str, dict[str, Any]] = {
    "sahil_5param": {
        "entry_rules": [
            (
                "R1 Trend (Trend TF): Strict ADX(14) in (25, 75] AND "
                "+DI > 25 & -DI < 20 (Long) / -DI > 25 & +DI < 20 (Short). No EMA fallback."
            ),
            (
                "R2 Momentum (1 TF below Trend): Direct RSI(5) <= 30 (or Stoch/StochRSI < 20), "
                "OR Oversold Reclaim Hook (3-bar min RSI <= 32 + Reversal Candle, close RSI <= 45)."
            ),
            (
                "R3 Volatility (Exec TF): Buy Stop = High + 1xATR(5) | "
                "Sell Stop = Low - 1xATR(5), tick-rounded with Daily ATR(5) floor."
            ),
            (
                "R4 Volume (Closed bars only): Reject if 20-60 bar OBV "
                "bearish/bullish swing divergence is present."
            ),
            (
                "R5 Price Action (Confluence Badge): Hammer/Piercing/Engulfing/Doji+Gap "
                "+ Fib 38.2%/61.8% grades setups A+/A/B/C (optional hard gate default OFF)."
            ),
        ],
        "stop_loss_rules": [
            "Long Initial SL = Signal Low - 1xATR(5) (hard floor >= 1xATR(5) below entry).",
            "Short Initial SL = Signal High + 1xATR(5) (hard floor >= 1xATR(5) above entry).",
        ],
        "target_rules": [
            (
                "Lot 1 (50%): Book at Modified BB (20, 1.0 SD, ddof=0) band or 1.5R-2.0R; "
                "ratchet Lot 2 SL to Breakeven-Trailed Stop after a 5-20 bar base forms."
            ),
            "Lot 2 (50%): Trail runner at Pivotal Low/High +/- 1xATR(5).",
        ],
        "required_indicators": [
            "adx_dmi",
            "rsi",
            "stoch_5",
            "atr_5",
            "bb_mod",
            "obv",
            "price_action",
        ],
        "default_params": {
            "adx_min": 25,
            "adx_max": 75,
            "di_dom_min": 25,
            "di_opp_max": 20,
            "rsi_period": 5,
            "reclaim_lookback": 3,
            "atr_period": 5,
            "require_r5_candle": False,
        },
    },
    "master_mtf_custom": {
        "entry_rules": [
            (
                "R1 Trend (Trend TF): Strict ADX(14) in (25, 75] AND "
                "+DI > 25 & -DI < 20 (Long) / -DI > 25 & +DI < 20 (Short)."
            ),
            (
                "R2 Momentum (1 TF below Trend): RSI(5) <= 30 / >= 70 OR 3-bar Oversold "
                "Reclaim Hook (skipped during final 15:15-15:30 IST bar when enabled)."
            ),
            (
                "R3 Entry Trigger: Ranked 10-pattern candlestick (Tier 1/2 default) via "
                "HIGH_BREAK_STOP (Signal High + 1 tick, 3-bar TTL) or CLOSE_ABOVE_HIGH."
            ),
            (
                "R4 Volume, Regime & Dual-TF Divergence: Closed-bar OBV divergence rejection, "
                "NIFTY 50 Daily Close > EMA(50/200) regime gate (mirrored for Short), and "
                "causal 1D/1H RSI(14) opposing divergence blocking + priority ranking."
            ),
        ],
        "stop_loss_rules": [
            (
                "Daily Swing Low/High SL (default): 5-bar closed Daily Swing Low - 0.25xATR(5) "
                "(Long) / Swing High + 0.25xATR(5) (Short), floor >= 1.0xATR(5), cap <= 8.0% "
                "(SL_TOO_WIDE_EXCEEDS_MAX_PCT). Switchable to 1H Swing or 1xATR."
            ),
        ],
        "target_rules": [
            "Lot 1 (50%): Book at 2.0R; immediately arm Breakeven-Trailed Stop.",
            "Lot 2 (50%): Trail via ATR(5) Pivotal Stop or causal 5-bar Daily Swing Low/High.",
        ],
        "required_indicators": [
            "adx_dmi",
            "rsi",
            "atr_5",
            "obv",
            "price_action",
            "rsi_divergence",
        ],
        "default_params": {
            "adx_min": 25,
            "adx_max": 75,
            "di_dom_min": 25,
            "di_opp_max": 20,
            "sl_mode": "swing_low",
            "swing_lookback": 7,
            "sl_buffer_atr": 0.25,
            "max_sl_pct": 8.0,
            "lot1_rr": 2.0,
            "candle_tier_filter": "TIER_1_2",
            "candle_confirm_mode": "high_break_stop",
            "runner_trail_mode": "atr_pivot",
            "skip_last_15m_entries": True,
        },
    },
    "adx_3atr_swing": {
        "entry_rules": [
            (
                "Single-TF Daily close where ADX(14) crosses cleanly from <= 25 "
                "to > 25 (<= 75 exhaustion cap)."
            ),
            (
                "DI directional dominance (+DI > -DI for Long; -DI > +DI for Short) "
                "confirmed with zero OBV divergence."
            ),
        ],
        "stop_loss_rules": [
            "Wide swing hard stop placed at Close +/- 3.0xATR(14) to survive normal pullbacks.",
        ],
        "target_rules": [
            (
                "1.5:1 risk-reward swing projection at Close +/- 4.5xATR(14), "
                "trailed via closed 1D swing pivots."
            ),
        ],
        "required_indicators": ["adx_dmi", "atr_14", "rsi", "obv", "ema_20", "ema_50"],
        "default_params": {
            "adx_period": 14,
            "adx_cross": 25,
            "atr_sl_mult": 3.0,
            "atr_tgt_mult": 4.5,
        },
    },
    "mod_bb_pullback": {
        "entry_rules": [
            (
                "Stock made a recent 120-bar ATH/range breakout within the "
                "last 25 bars (within 0.5%)."
            ),
            (
                "Pullback touches Modified BB midline (20 SMA + 0.25 SD) while "
                "holding above -1.0 SD band, with OBV intact."
            ),
        ],
        "stop_loss_rules": [
            (
                "Long SL placed at lower Modified BB (-1.0 SD); "
                "Short SL at upper Modified BB (+1.0 SD)."
            ),
        ],
        "target_rules": [
            "Mean-reversion thrust target at opposite 1.0 SD band (+1.0 SD Long / -1.0 SD Short).",
        ],
        "required_indicators": ["bb_mod", "sma_20", "obv", "adx_dmi", "atr_14"],
        "default_params": {"bb_period": 20, "bb_std": 1.0, "ath_lookback": 120},
    },
    "range_retest": {
        "entry_rules": [
            "Consolidation base across prior 20 bars has tight range width (<= 12% High-to-Low).",
            (
                "Close breaks outside base range and retests 38.2%/61.8% Fib zone "
                "with Price Action candle confirmation."
            ),
        ],
        "stop_loss_rules": [
            (
                "Signal Low - 1xATR(14) for Long breakouts; "
                "Signal High + 1xATR(14) for Short breakdowns."
            ),
        ],
        "target_rules": [
            "1.5R Lot-1 partial target (entry +/- 1.5x risk), runner trailed to breakeven.",
        ],
        "required_indicators": ["price_action", "atr_14", "adx_dmi", "obv", "rsi"],
        "default_params": {"base_window": 20, "max_base_pct": 12.0, "fib_lookback": 30},
    },
    "ema_score_leader": {
        "entry_rules": [
            (
                "Computes 3-TF EMA(20) > EMA(50) & Close > EMA(20) alignment "
                "across Monthly (1M), Weekly (1W), Daily (1D)."
            ),
            (
                "Score 3 -> F&O + Cash eligible; Score 1-2 -> Cash Delivery only; "
                "Score 0 -> Excluded; requires ADX(14) > 25 & OBV pass for Signal Fired."
            ),
        ],
        "stop_loss_rules": [
            "Trend positional stop at Close +/- 2.0xATR(14).",
        ],
        "target_rules": [
            (
                "Primary trend extension target at Close +/- 3.0xATR(14), "
                "held while M/W/D score remains aligned."
            ),
        ],
        "required_indicators": ["ema_20", "ema_50", "adx_dmi", "obv", "atr_14"],
        "default_params": {"ema_fast": 20, "ema_slow": 50, "adx_min": 25.0},
    },
    "gfs_standard": {
        "entry_rules": [
            "Grandfather (1M): Closed Monthly Wilder RSI(14) > 60 (Long) / < 40 (Short).",
            "Father (1W): Closed Weekly Wilder RSI(14) > 60 (Long) / < 40 (Short).",
            (
                "Son (1D): RSI(14) pullback into 40-support zone (3-bar min <= 45 with rising "
                "RSI <= 55, OR direct <= 42 with Tier 1-2 bullish candle / close > prev high); "
                "exact mirror at 60-zone for Short."
            ),
            (
                "Entry Trigger: Next-bar HIGH_BREAK_STOP (Signal High + 1 tick Long / "
                "Low - 1 tick Short, 3-bar Daily TTL) with OBV + NIFTY regime + 1D div gates."
            ),
        ],
        "stop_loss_rules": [
            (
                "5-bar closed Daily Swing Low - 0.25x Daily ATR(5) (Long) / Swing High "
                "+ 0.25x Daily ATR(5) (Short), bounded by [min_sl_pct=3.0%, max_sl_pct=8.0%]."
            ),
        ],
        "target_rules": [
            "Lot 1 (50%): Book at 2.0R; immediately arm Breakeven-Trailed Stop.",
            "Lot 2 (50%): Trail via causal 5-bar Daily Swing Low/High (switchable to ATR pivot).",
        ],
        "required_indicators": [
            "rsi_14_1m",
            "rsi_14_1w",
            "rsi_14_1d",
            "ema_20",
            "atr_5",
            "obv",
            "price_action",
        ],
        "default_params": {
            "regime_gate_mode": "ema_50_200",
            "sl_mode": "daily_swing_low",
            "swing_lookback": 5,
            "min_sl_pct": 3.0,
            "max_sl_pct": 8.0,
            "lot1_rr": 2.0,
            "runner_trail_mode": "daily_swing_low",
            "block_opposing_divergence": True,
        },
    },
    "gfs_advance": {
        "entry_rules": [
            "Grandfather (1M): Closed Monthly Wilder RSI(14) > 60 (Long) / < 40 (Short).",
            "Father (1W): Closed Weekly Wilder RSI(14) > 60 (Long) / < 40 (Short).",
            (
                "Son (1D): Daily RSI(14) crosses above 60 (prev <= 60 < curr <= 75) with "
                "bullish close > open and Close > EMA(20); mirrored cross below 40 (>= 25) "
                "with Close < EMA(20) for Short."
            ),
            (
                "Entry Trigger: Next-bar HIGH_BREAK_STOP (Signal High + 1 tick Long / "
                "Low - 1 tick Short, 3-bar Daily TTL) with OBV + NIFTY regime + 1D div gates."
            ),
        ],
        "stop_loss_rules": [
            (
                "5-bar closed Daily Swing Low - 0.25x Daily ATR(5) (Long) / Swing High "
                "+ 0.25x Daily ATR(5) (Short), bounded by [min_sl_pct=3.0%, max_sl_pct=8.0%]."
            ),
        ],
        "target_rules": [
            "Lot 1 (50%): Book at 2.0R; immediately arm Breakeven-Trailed Stop.",
            "Lot 2 (50%): Trail via causal 5-bar Daily Swing Low/High (switchable to ATR pivot).",
        ],
        "required_indicators": [
            "rsi_14_1m",
            "rsi_14_1w",
            "rsi_14_1d",
            "ema_20",
            "atr_5",
            "obv",
            "price_action",
        ],
        "default_params": {
            "regime_gate_mode": "ema_50_200",
            "sl_mode": "daily_swing_low",
            "swing_lookback": 5,
            "min_sl_pct": 3.0,
            "max_sl_pct": 8.0,
            "lot1_rr": 2.0,
            "runner_trail_mode": "daily_swing_low",
            "block_opposing_divergence": True,
        },
    },
}


def _build_supported_modes() -> list[dict[str, Any]]:
    modes: list[dict[str, Any]] = []
    for style in (
        StyleProfile.TREND_INVEST,
        StyleProfile.POSITIONAL,
        StyleProfile.SWING_CORE,
        StyleProfile.DAY_TRADING,
    ):
        tf = STYLE_MATRIX[style]
        label_map = {
            StyleProfile.TREND_INVEST: "Trend",
            StyleProfile.POSITIONAL: "Positional",
            StyleProfile.SWING_CORE: "Swing",
            StyleProfile.DAY_TRADING: "Intraday",
        }
        lbl = label_map[style]
        modes.append(
            {
                "id": style.value,
                "label": lbl,
                "summary": f"{lbl}: {tf.trend_tf}/{tf.momentum_tf}/{tf.exec_tf}",
                "trend_tf": tf.trend_tf,
                "momentum_tf": tf.momentum_tf,
                "exec_tf": tf.exec_tf,
                "v1_scope": tf.v1_scope,
            }
        )
    return modes


def get_strategy_catalog() -> list[dict[str, Any]]:
    """Return full dynamic strategy catalog derived from SCANNER_CATALOG & STYLE_MATRIX."""
    modes = _build_supported_modes()
    out: list[dict[str, Any]] = []
    for meta in SCANNER_CATALOG:
        rules = _STRATEGY_RULE_BOOK.get(meta.key, {})
        out.append(
            {
                "id": meta.key,
                "key": meta.key,
                "name": meta.label,
                "description": meta.description,
                "default_style": meta.default_style,
                "eod_compatible": meta.eod_compatible,
                "badge": meta.badge,
                "supported_modes": modes,
                "entry_rules": list(rules.get("entry_rules", [])),
                "stop_loss_rules": list(rules.get("stop_loss_rules", [])),
                "target_rules": list(rules.get("target_rules", [])),
                "required_indicators": list(rules.get("required_indicators", [])),
                "default_params": dict(rules.get("default_params", {})),
            }
        )
    return out
