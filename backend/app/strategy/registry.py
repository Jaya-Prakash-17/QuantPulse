"""Dynamic Strategy Catalog Registry backed by live QuantPulse strategies.

SRP & Open/Closed (AGENT-013):
Reads `SCANNER_CATALOG`, `STYLE_MATRIX`, and strategy rule metadata directly from
the implemented strategy modules so `/api/catalog/strategies` mirrors live code.
"""

from __future__ import annotations

from typing import Any

from backend.app.strategy.sahil_5param import STYLE_MATRIX, SahilParams, StyleProfile
from backend.app.strategy.swing_scanners import SCANNER_CATALOG

ALL_STRATEGIES_KEY = "ALL_STRATEGIES"
ALL_STRATEGIES_PRIMARY_KEYS: tuple[str, ...] = (
    "master_mtf_custom",
    "sahil_5param",
    "gfs_advance",
    "gfs_standard",
)
ALL_STRATEGIES_SECONDARY_KEYS: tuple[str, ...] = (
    "adx_3atr_swing",
    "mod_bb_pullback",
    "range_retest",
    "ema_score_leader",
)

AUDIT_TIER_RANK: dict[str, int] = {
    "TIER_S": 0,
    "TIER_A": 1,
    "TIER_B": 2,
    "TIER_C": 3,
    "TIER_F": 4,
}

STRATEGY_AUDIT_BENCHMARKS_2020_2026: dict[str, dict[str, Any]] = {
    "master_mtf_custom": {
        "tier": "TIER_S",
        "tier_label": "Tier S #1 Core",
        "preset_name": "SL4 T12 Expansion",
        "best_style": "positional",
        "best_params_summary": (
            "positional | sl4_t12_exp (min_sl_pct=4%, Tier 1+2, Expansion 20>50>200, "
            "block_opposing_div=true). Defensive alt: testb_sl3_t1_exp (-5.1% Max DD)."
        ),
        "recommended_params": {
            "adx_min": 25.0,
            "adx_max": 75.0,
            "di_dom_min": 25.0,
            "di_opp_max": 20.0,
            "sl_mode": "daily_swing_low",
            "swing_lookback": 5,
            "sl_buffer_atr": 0.25,
            "min_sl_pct": 4.0,
            "max_sl_pct": 8.0,
            "lot1_rr": 2.0,
            "candle_tier_filter": "TIER_1_2",
            "candle_confirm_mode": "high_break_stop",
            "runner_trail_mode": "daily_swing_low",
            "skip_last_15m_entries": True,
            "skip_midday_chop": True,
            "morning_only_entries": False,
            "use_ranked_patterns": True,
            "regime_gate_enabled": True,
            "regime_gate_mode": "ema_20_50_200",
            "block_opposing_divergence": True,
        },
        "trades_count": 138,
        "record_wl": "76W/62L",
        "win_rate_pct": 55.1,
        "net_pf": 2.25,
        "mean_r": 0.315,
        "net_pnl_lakhs": 83.88,
        "max_dd_pct": -7.2,
        "runs_test_z": -1.60,
        "runs_verdict": "Independent",
        "profitable_years": "6/7",
        "ex_top1_pf": 2.17,
        "deployment_window": "All Year (peak Q2 PF 3.65, Q4/Dec PF 7.45)",
        "instrument_guidance": "Approved for Futures, Cash & ATM Call Options (2 lots/₹10L)",
        "must_follow_rules": [
            "Deploy all year as primary core (peak edge Q2 PF 3.65, Q4/Dec PF 7.45).",
            "Never substitute swing_core 1H (Ex-Top-1 PF <= 1.01, underpowered morning-only).",
            "Only strategy approved for ATM Call Options (2 lots on ₹10L / 1 lot on ₹5L).",
        ],
        "is_warning": False,
        "warning_banner": None,
    },
    "sahil_5param": {
        "tier": "TIER_S",
        "tier_label": "Tier S #2 Expectancy",
        "preset_name": "V2.1 ADX 25-75 + R5 Gate",
        "best_style": "positional",
        "best_params_summary": (
            "positional | v21_adx25_r5gate (ADX 25-75, DI_dom >= 25, DI_opp <= 20, "
            "require_r5_candle=true, EMA 50/200 gate)."
        ),
        "recommended_params": {
            "adx_min": 25.0,
            "adx_max": 75.0,
            "di_dom_min": 25.0,
            "di_opp_max": 20.0,
            "require_r5_candle": True,
            "lot1_rr": 1.5,
            "sl_mode": "atr",
            "regime_gate_enabled": True,
            "regime_gate_mode": "ema_50_200",
        },
        "trades_count": 110,
        "record_wl": "61W/49L",
        "win_rate_pct": 55.5,
        "net_pf": 2.13,
        "mean_r": 0.388,
        "net_pnl_lakhs": 82.81,
        "max_dd_pct": -7.8,
        "runs_test_z": -1.04,
        "runs_verdict": "Independent",
        "profitable_years": "5/6",
        "ex_top1_pf": 2.04,
        "deployment_window": "Q1 (Feb PF 4.96), Q3 (Sep PF 3.23), Q4 (Dec PF 11.27)",
        "instrument_guidance": "Execute in CASH / Futures (median hold 58.3d bleeds option theta)",
        "must_follow_rules": [
            "Always enable require_r5_candle=true (dominates default PF 1.48 & clears Z=-4.70).",
            "Peak deployment: Q1 (Feb PF 4.96), Q3 (Sep PF 3.23), Q4 (Dec PF 11.27).",
            "Execute in CASH / Futures (median hold 58.3 days causes theta bleed in options).",
        ],
        "is_warning": False,
        "warning_banner": None,
    },
    "gfs_advance": {
        "tier": "TIER_A",
        "tier_label": "Tier A Q2/Q4 Satellite",
        "preset_name": "GFS SL4 + EMA 50/200",
        "best_style": "positional",
        "best_params_summary": (
            "positional | gfs_sl4_ema50200 (min_sl_pct=4%, EMA 50/200 regime gate)."
        ),
        "recommended_params": {
            "sl_mode": "daily_swing_low",
            "swing_lookback": 5,
            "sl_buffer_atr": 0.25,
            "min_sl_pct": 4.0,
            "max_sl_pct": 8.0,
            "lot1_rr": 2.0,
            "candle_tier_filter": "OFF",
            "candle_confirm_mode": "high_break_stop",
            "runner_trail_mode": "daily_swing_low",
            "use_ranked_patterns": True,
            "regime_gate_enabled": True,
            "regime_gate_mode": "ema_50_200",
            "block_opposing_divergence": False,
        },
        "trades_count": 617,
        "record_wl": "264W/353L",
        "win_rate_pct": 42.8,
        "net_pf": 1.42,
        "mean_r": 0.149,
        "net_pnl_lakhs": 177.39,
        "max_dd_pct": -34.4,
        "runs_test_z": -5.19,
        "runs_verdict": "Clustered (up to 26 losses)",
        "profitable_years": "4/6",
        "ex_top1_pf": 1.39,
        "deployment_window": "Q2 (Apr-Jun, PF 2.47, +₹114.7L) & Nov-Dec bull satellite",
        "instrument_guidance": "CASH equity only — NEVER long call options (-99.1% ruin DD)",
        "must_follow_rules": [
            "Deploy strictly as Q2 (Apr-Jun) & Nov-Dec bull satellite in CASH equity.",
            "CASH avoids 30%+ F&O rollover drag during extended 1M-1W-1D holds.",
            "NEVER trade via long call options (simulated -99.1% ruin DD due to clustering).",
        ],
        "is_warning": True,
        "warning_banner": "Clustered Losses (Z=-5.19, max 26-loss streak) — CASH Equity Only.",
    },
    "gfs_standard": {
        "tier": "TIER_A",
        "tier_label": "Tier A Q3 Satellite",
        "preset_name": "GFS SL4 + EMA 50/200",
        "best_style": "positional",
        "best_params_summary": (
            "positional | gfs_sl4_ema50200 (min_sl_pct=4%, EMA 50/200 regime gate)."
        ),
        "recommended_params": {
            "sl_mode": "daily_swing_low",
            "swing_lookback": 5,
            "sl_buffer_atr": 0.25,
            "min_sl_pct": 4.0,
            "max_sl_pct": 8.0,
            "lot1_rr": 2.0,
            "candle_tier_filter": "OFF",
            "candle_confirm_mode": "high_break_stop",
            "runner_trail_mode": "daily_swing_low",
            "use_ranked_patterns": True,
            "regime_gate_enabled": True,
            "regime_gate_mode": "ema_50_200",
            "block_opposing_divergence": False,
        },
        "trades_count": 260,
        "record_wl": "109W/151L",
        "win_rate_pct": 41.9,
        "net_pf": 1.30,
        "mean_r": 0.101,
        "net_pnl_lakhs": 50.74,
        "max_dd_pct": -9.5,
        "runs_test_z": -1.10,
        "runs_verdict": "Independent",
        "profitable_years": "3/6",
        "ex_top1_pf": 1.25,
        "deployment_window": "Q3 (esp. Aug PF 2.83) & Feb-Mar pullbacks; pause Q4",
        "instrument_guidance": "CASH equity only — avoid long call options (ATM PF 0.99)",
        "must_follow_rules": [
            "Deploy strictly in Q3 (esp. August) & Feb-Mar pullbacks in CASH equity.",
            "Pause new deployments during Q4.",
            "Avoid long call options (uncapped ATM call PF 0.99).",
        ],
        "is_warning": False,
        "warning_banner": None,
    },
    "adx_3atr_swing": {
        "tier": "TIER_B",
        "tier_label": "Tier B — Gate Required",
        "preset_name": "Expansion Gate + Div Block",
        "best_style": "positional",
        "best_params_summary": (
            "positional | Un-gated in 2020-2026 sweep; require EMA 20/50/200 + div block."
        ),
        "recommended_params": {
            "regime_gate_enabled": True,
            "regime_gate_mode": "ema_20_50_200",
            "block_opposing_divergence": True,
        },
        "trades_count": 2303,
        "record_wl": "1181W/1122L",
        "win_rate_pct": 51.3,
        "net_pf": 1.49,
        "mean_r": 0.206,
        "net_pnl_lakhs": 919.64,
        "max_dd_pct": -21.3,
        "runs_test_z": -12.13,
        "runs_verdict": "Heavily Clustered",
        "profitable_years": "4/7",
        "ex_top1_pf": 1.47,
        "deployment_window": "Research Only until BacktestEngine regime gating verified",
        "instrument_guidance": "Off live capital until regime gating is verified",
        "must_follow_rules": [
            "Un-gated runs surged in 2020-2023 (+₹919.6L) but suffered 2024-2026 chop DD.",
            "Heavy clustering (Z=-12.13) makes un-gated concurrency unsafe on live capital.",
            "Keep off live capital until regime gating is wired & re-audited in BacktestEngine.",
        ],
        "is_warning": True,
        "warning_banner": (
            "Regime-Gate Required — Un-gated 2024-2026 Drawdown Warning (-21.3% DD, Z=-12.13)"
        ),
    },
    "mod_bb_pullback": {
        "tier": "TIER_B",
        "tier_label": "Tier B — Gate Required",
        "preset_name": "Expansion Gate + Div Block",
        "best_style": "positional",
        "best_params_summary": (
            "positional | Un-gated in 2020-2026 sweep; require EMA 20/50/200 + div block."
        ),
        "recommended_params": {
            "regime_gate_enabled": True,
            "regime_gate_mode": "ema_20_50_200",
            "block_opposing_divergence": True,
        },
        "trades_count": 4336,
        "record_wl": "2081W/2255L",
        "win_rate_pct": 48.0,
        "net_pf": 1.44,
        "mean_r": 0.115,
        "net_pnl_lakhs": 976.61,
        "max_dd_pct": -104.2,
        "runs_test_z": -15.53,
        "runs_verdict": "Heavily Clustered",
        "profitable_years": "4/7",
        "ex_top1_pf": 1.42,
        "deployment_window": "Research Only until BacktestEngine regime gating verified",
        "instrument_guidance": "Off live capital until regime gating is verified",
        "must_follow_rules": [
            "Strong 2020-2023 bull totals (+₹976.6L) mask severe 2024-2026 chop DD (-104.2%).",
            "Extreme clustering (Z=-15.53) across 4,336 concurrent trades risks blowup.",
            "Keep off live capital until regime gating is wired & re-audited in BacktestEngine.",
        ],
        "is_warning": True,
        "warning_banner": (
            "Regime-Gate Required — Un-gated 2024-2026 Drawdown Warning (-104.2% DD, Z=-15.53)"
        ),
    },
    "range_retest": {
        "tier": "TIER_B",
        "tier_label": "Tier B — Gate Required",
        "preset_name": "Expansion Gate + Div Block",
        "best_style": "positional",
        "best_params_summary": (
            "positional | Un-gated in 2020-2026 sweep; require EMA 20/50/200 + div block."
        ),
        "recommended_params": {
            "regime_gate_enabled": True,
            "regime_gate_mode": "ema_20_50_200",
            "block_opposing_divergence": True,
        },
        "trades_count": 627,
        "record_wl": "303W/324L",
        "win_rate_pct": 48.3,
        "net_pf": 1.34,
        "mean_r": 0.120,
        "net_pnl_lakhs": 146.07,
        "max_dd_pct": -31.5,
        "runs_test_z": -6.41,
        "runs_verdict": "Heavily Clustered",
        "profitable_years": "3/7",
        "ex_top1_pf": 1.32,
        "deployment_window": "Research Only until BacktestEngine regime gating verified",
        "instrument_guidance": "Off live capital until regime gating is verified",
        "must_follow_rules": [
            "Un-gated breakouts suffered severe 2024-2026 chop drawdown (-31.5%).",
            "Keep off live capital until BacktestEngine regime gating is verified.",
            "Note: Nov seasonality historically strong only in confirmed bull regimes.",
        ],
        "is_warning": True,
        "warning_banner": (
            "Regime-Gate Required — Un-gated 2024-2026 Drawdown Warning (-31.5% DD, Z=-6.41)"
        ),
    },
    "ema_score_leader": {
        "tier": "TIER_F",
        "tier_label": "Tier F — Retire / Avoid",
        "preset_name": "Retired (PF < 0.90)",
        "best_style": "positional",
        "best_params_summary": (
            "Retired / Avoid — Net PF 0.89 (1D) / 0.81 (1H), 0 profitable years."
        ),
        "recommended_params": {
            "regime_gate_enabled": True,
            "regime_gate_mode": "ema_20_50_200",
            "block_opposing_divergence": True,
        },
        "trades_count": 1139,
        "record_wl": "463W/676L",
        "win_rate_pct": 40.7,
        "net_pf": 0.89,
        "mean_r": -0.039,
        "net_pnl_lakhs": -84.79,
        "max_dd_pct": -92.2,
        "runs_test_z": -6.18,
        "runs_verdict": "Heavily Clustered",
        "profitable_years": "0/7",
        "ex_top1_pf": 0.87,
        "deployment_window": "DO NOT DEPLOY (Retired — Negative Expectancy)",
        "instrument_guidance": "Avoid live capital across F&O and Cash",
        "must_follow_rules": [
            "Tier F: Negative expectancy (Net PF 0.80-0.89, 0/7 profitable years on 1D).",
            "Do NOT deploy live capital; retain strictly for historical audit comparison.",
        ],
        "is_warning": True,
        "warning_banner": "Tier F — Retire / Avoid (PF 0.80-0.89, 0/7 Profitable Years).",
    },
}


def build_audit_default_params(strategy_key: str) -> tuple[SahilParams, StyleProfile, str]:
    """Return canonical (SahilParams, StyleProfile, preset_name) for 2020-2026 audit winners."""
    bench = STRATEGY_AUDIT_BENCHMARKS_2020_2026.get(strategy_key)
    if bench is None:
        return SahilParams(), StyleProfile.POSITIONAL, "Default"
    raw = dict(bench.get("recommended_params") or {})
    allowed = set(SahilParams.__dataclass_fields__.keys())
    filtered = {k: v for k, v in raw.items() if k in allowed}
    style_raw = str(bench.get("best_style") or "positional")
    style = StyleProfile.POSITIONAL if style_raw == "positional" else StyleProfile.SWING_CORE
    return SahilParams(**filtered), style, str(bench.get("preset_name") or "Audit Default")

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
                "audit_benchmark_2020_2026": STRATEGY_AUDIT_BENCHMARKS_2020_2026.get(
                    meta.key
                ),
            }
        )
    return out
