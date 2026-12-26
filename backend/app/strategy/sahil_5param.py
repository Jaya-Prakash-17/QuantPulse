"""Sahil 5-Parameter Multi-Timeframe Strategy Engine (Long & Short) (STRAT-001 to STRAT-007).

Implements:
- BaseStrategy protocol + registry (Open/Closed principle, AGENT-013)
- 5 runnable style profiles (STRAT-004): Trend/Invest, Positional, Swing Core,
  Day Trading (Alert Only for Options per DEC-06), Scalping
- 3-TF EMA Scoring Matrix (0-3) (STRAT-005)
- Options 1H/2H ADX Regime Alert banner ONLY (STRAT-006, DEC-06)
- Symmetric Long & Short 5-Parameter evaluation with strict causal alignment
  (htf.bar_close_time <= exec_bar.bar_close_time, STRAT-002) and PROVISIONAL guard
- Complete tax-rule separation (STRAT-007)
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Literal, Protocol

import numpy as np
import pandas as pd

from backend.app.indicators.divergence import detect_rsi_divergences
from backend.app.indicators.technical import (
    adx_dmi,
    atr,
    cci,
    check_obv_divergence,
    ema,
    round_to_tick,
    rsi,
    stoch_rsi,
    stochastic_k,
)
from backend.app.strategy.mtf import filter_closed_htf_bars
from backend.app.strategy.price_action import (
    ALL_REVERSAL_PATTERNS,
    evaluate_price_action,
    tier_passes_filter,
)
from backend.app.strategy.regime_gate import (
    RegimeArrays,
    RegimeGateMode,
    evaluate_regime_at,
    precompute_regime_arrays,
)

BULL_DIV_TAGS: frozenset[str] = frozenset({"BULL_DIV", "HID_BULL"})
BEAR_DIV_TAGS: frozenset[str] = frozenset({"BEAR_DIV", "HID_BEAR"})


def compute_divergence_alignment(
    *,
    direction: str,
    daily_div: str,
    hourly_div: str,
) -> tuple[bool, int]:
    """Return ``(is_opposing, priority_0_to_2)`` across Daily and Hourly RSI(14) divs."""
    opposing_set = BEAR_DIV_TAGS if direction == "LONG" else BULL_DIV_TAGS
    aligned_set = BULL_DIV_TAGS if direction == "LONG" else BEAR_DIV_TAGS
    is_opposing = (daily_div in opposing_set) or (hourly_div in opposing_set)
    priority = int(daily_div in aligned_set) + int(hourly_div in aligned_set)
    return is_opposing, priority


class StyleProfile(str, Enum):
    """5 runnable Sahil MTF styles (STRAT-004)."""

    TREND_INVEST = "trend_invest"
    POSITIONAL = "positional"
    SWING_CORE = "swing_core"
    DAY_TRADING = "day_trading"
    SCALPING = "scalping"


@dataclass(frozen=True, slots=True)
class StyleTimeframes:
    """Canonical Trend / Momentum / Execution timeframe specification."""

    style: StyleProfile
    trend_tf: str
    momentum_tf: str
    exec_tf: str
    atr_period: int
    v1_scope: str  # CASH | CASH_AND_FNO | FNO | ALERT_ONLY


@dataclass(frozen=True, slots=True)
class SahilParams:
    """Owner-tunable parameters for strict Sahil 5-Parameter MTF evaluation."""

    adx_min: float = 25.0
    adx_max: float = 75.0
    di_dom_min: float = 25.0
    di_opp_max: float = 20.0
    momentum_oscillator: str = "RSI5"  # RSI5 | STOCH5 | STOCH_RSI
    rsi_period: int = 5
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0
    reclaim_enabled: bool = True
    reclaim_lookback: int = 3
    reclaim_min_rsi: float = 30.0
    reclaim_max_rsi: float = 45.0
    atr_period: int = 5
    require_r5_candle: bool = False
    lot1_rr: float = 1.5
    # V2.2a / V2.2a.1 / V2.2a.2 MASTER MTF (Custom) parameters — defaults preserve V2.1
    sl_mode: Literal["atr", "swing_low", "daily_swing_low"] = "atr"
    swing_lookback: int = 7
    sl_buffer_atr: float = 0.25
    min_sl_pct: float = 0.0
    max_sl_pct: float = 8.0
    candle_tier_filter: Literal["OFF", "TIER_1", "TIER_1_2", "ALL"] = "OFF"
    candle_confirm_mode: Literal["high_break_stop", "close_above_high"] = "high_break_stop"
    runner_trail_mode: Literal["atr_pivot", "daily_swing_low"] = "atr_pivot"
    skip_last_15m_entries: bool = False
    skip_midday_chop: bool = False
    morning_only_entries: bool = False
    use_ranked_patterns: bool = False
    regime_gate_enabled: bool = False
    regime_gate_mode: RegimeGateMode = "off"
    block_opposing_divergence: bool = False


def resolve_regime_gate_mode(cfg: SahilParams) -> RegimeGateMode:
    """Resolve effective NIFTY 50 regime gate mode with V2.2a.1 bool compatibility."""
    if cfg.regime_gate_mode != "off":
        return cfg.regime_gate_mode
    if cfg.regime_gate_enabled:
        return "ema_50_200"
    return "off"


MASTER_CUSTOM_DEFAULT_PARAMS = SahilParams(
    sl_mode="daily_swing_low",
    swing_lookback=5,
    sl_buffer_atr=0.25,
    min_sl_pct=1.5,
    max_sl_pct=8.0,
    lot1_rr=2.0,
    candle_tier_filter="TIER_1_2",
    candle_confirm_mode="high_break_stop",
    runner_trail_mode="atr_pivot",
    skip_last_15m_entries=True,
    skip_midday_chop=False,
    morning_only_entries=False,
    use_ranked_patterns=True,
    regime_gate_enabled=True,
    regime_gate_mode="ema_20_50_200",
    block_opposing_divergence=True,
)


def is_last_15m_ist(bar_open_time: object) -> bool:
    """Return True if an intraday bar opens in the final NSE 15:15-15:30 IST window."""
    if bar_open_time is None:
        return False
    ts = pd.Timestamp(bar_open_time)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    ist = ts.tz_convert("Asia/Kolkata")
    return bool(ist.hour == 15 and ist.minute >= 15)


def is_midday_chop_ist(bar_open_time: object) -> bool:
    """Return True if an intraday bar opens in 11:15, 12:15, or 13:15 IST chop hours."""
    if bar_open_time is None:
        return False
    ts = pd.Timestamp(bar_open_time)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    ist = ts.tz_convert("Asia/Kolkata")
    return bool(ist.hour in (11, 12, 13) and ist.minute == 15)


def is_morning_session_ist(bar_open_time: object) -> bool:
    """Return True if an intraday bar opens in morning window (09:15 <= IST < 11:15)."""
    if bar_open_time is None:
        return False
    ts = pd.Timestamp(bar_open_time)
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    ist = ts.tz_convert("Asia/Kolkata")
    mins = int(ist.hour) * 60 + int(ist.minute)
    return bool((9 * 60 + 15) <= mins < (11 * 60 + 15))


def compute_custom_trade_levels(
    *,
    exec_closed: pd.DataFrame,
    atr_val: float | None,
    direction: str,
    tick_size: float,
    lot1_rr: float = 2.0,
    sl_mode: str = "swing_low",
    swing_lookback: int = 7,
    sl_buffer_atr: float = 0.25,
    min_sl_pct: float = 0.0,
    max_sl_pct: float = 8.0,
    confirm_status: str = "NONE",
    confirm_level: float | None = None,
    daily_closed: pd.DataFrame | None = None,
) -> tuple[float | None, float | None, float | None, str | None]:
    """Compute entry/SL/Lot-1 target for ``master_mtf_custom`` with SL floor & max-% cap."""
    if exec_closed.empty or atr_val is None or atr_val <= 0:
        return None, None, None, "INSUFFICIENT_ATR_WARMUP"

    sig_high = float(exec_closed["high"].iloc[-1])
    sig_low = float(exec_closed["low"].iloc[-1])
    sig_close = float(exec_closed["close"].iloc[-1])

    if sl_mode not in ("swing_low", "daily_swing_low"):
        if direction == "LONG":
            entry = round_to_tick(sig_high + atr_val, tick_size)
            sl = round_to_tick(sig_low - atr_val, tick_size)
            if (entry - sl) < atr_val:
                sl = round_to_tick(entry - atr_val, tick_size)
            return entry, sl, round_to_tick(entry + lot1_rr * (entry - sl), tick_size), None
        entry = round_to_tick(sig_low - atr_val, tick_size)
        sl = round_to_tick(sig_high + atr_val, tick_size)
        if (sl - entry) < atr_val:
            sl = round_to_tick(entry + atr_val, tick_size)
        return entry, sl, round_to_tick(entry - lot1_rr * (sl - entry), tick_size), None

    # Entry by candle confirmation mode
    if confirm_status == "HIGH_BREAK_STOP" and confirm_level is not None:
        entry = round_to_tick(confirm_level, tick_size)
    elif confirm_status == "CONFIRMED" and confirm_level is not None:
        # Prior close_above_high confirmation already closed beyond pattern high/low
        entry = round_to_tick(sig_close, tick_size)
    elif direction == "LONG":
        entry = round_to_tick(sig_high + tick_size, tick_size)
    else:
        entry = round_to_tick(sig_low - tick_size, tick_size)

    lookback = max(3, min(20, int(swing_lookback)))
    buf = max(0.0, float(sl_buffer_atr)) * atr_val
    use_daily_combo = (
        sl_mode == "daily_swing_low"
        and daily_closed is not None
        and len(daily_closed) >= 2
    )
    if use_daily_combo:
        assert daily_closed is not None
        daily_win = daily_closed.tail(lookback)
        exec_win = exec_closed.tail(max(lookback, 7))
        if direction == "LONG":
            swing_ref = min(float(daily_win["low"].min()), float(exec_win["low"].min()))
            raw_sl = swing_ref - buf
        else:
            swing_ref = max(float(daily_win["high"].max()), float(exec_win["high"].max()))
            raw_sl = swing_ref + buf
    else:
        win = exec_closed.tail(lookback)
        raw_sl = (
            float(win["low"].min()) - buf
            if direction == "LONG"
            else float(win["high"].max()) + buf
        )
    if direction == "LONG":
        sl = round_to_tick(raw_sl, tick_size)
        if (entry - sl) < atr_val:
            sl = round_to_tick(entry - atr_val, tick_size)
        risk_pts = entry - sl
        tgt = round_to_tick(entry + lot1_rr * risk_pts, tick_size)
    else:
        sl = round_to_tick(raw_sl, tick_size)
        if (sl - entry) < atr_val:
            sl = round_to_tick(entry + atr_val, tick_size)
        risk_pts = sl - entry
        tgt = round_to_tick(entry - lot1_rr * risk_pts, tick_size)

    sl_pct = (risk_pts / entry * 100.0) if entry > 0 else 999.0
    if min_sl_pct > 0.0 and sl_pct < min_sl_pct:
        return entry, sl, tgt, "SL_TOO_TIGHT_BELOW_MIN_PCT"
    if sl_pct > max_sl_pct:
        return entry, sl, tgt, "SL_TOO_WIDE_EXCEEDS_MAX_PCT"
    return entry, sl, tgt, None


STYLE_MATRIX: dict[StyleProfile, StyleTimeframes] = {
    StyleProfile.TREND_INVEST: StyleTimeframes(
        style=StyleProfile.TREND_INVEST,
        trend_tf="1M",
        momentum_tf="1W",
        exec_tf="1D",
        atr_period=5,
        v1_scope="CASH",
    ),
    StyleProfile.POSITIONAL: StyleTimeframes(
        style=StyleProfile.POSITIONAL,
        trend_tf="1W",
        momentum_tf="1D",
        exec_tf="1D",
        atr_period=5,
        v1_scope="CASH_AND_FNO",
    ),
    StyleProfile.SWING_CORE: StyleTimeframes(
        style=StyleProfile.SWING_CORE,
        trend_tf="1D",
        momentum_tf="1H",
        exec_tf="1H",
        atr_period=5,
        v1_scope="FNO",
    ),
    StyleProfile.DAY_TRADING: StyleTimeframes(
        style=StyleProfile.DAY_TRADING,
        trend_tf="1H",
        momentum_tf="15m",
        exec_tf="3m",
        atr_period=5,
        v1_scope="ALERT_ONLY",
    ),
    StyleProfile.SCALPING: StyleTimeframes(
        style=StyleProfile.SCALPING,
        trend_tf="15m",
        momentum_tf="5m",
        exec_tf="1m",
        atr_period=5,
        v1_scope="FNO",
    ),
}


@dataclass(frozen=True, slots=True)
class EMAScoreResult:
    """3-TF EMA Scoring Matrix (0-3) output (STRAT-005)."""

    score: int
    monthly_bullish: bool
    weekly_bullish: bool
    daily_bullish: bool
    routing: str  # FNO_AND_CASH | CASH_ONLY | EXCLUDED


@dataclass(frozen=True, slots=True)
class OptionsRegimeAlert:
    """STRAT-006 / DEC-06: Options regime alert banner only (never executable in V1)."""

    adx_14: float | None
    regime_label: str
    banner_text: str


@dataclass(frozen=True, slots=True)
class StrategySignalResult:
    """Structured output of Sahil 5-Parameter evaluation."""

    symbol: str
    segment: str
    strategy_key: str
    style_profile: StyleProfile
    direction: str  # LONG | SHORT
    bar_state: str  # CONFIRMED | PROVISIONAL
    is_confirmed_entry: bool
    status: str  # SIGNAL_FIRED | PULLBACK_READY | WATCHING | REJECTED | PROVISIONAL_WAIT
    rejection_reason: str | None
    tf_score: int
    adx_14: float | None
    plus_di: float | None
    minus_di: float | None
    rsi_5: float | None
    atr_value: float | None
    obv_status: str
    price_action_tag: str
    fib_zone: str
    entry_price: float | None
    stop_loss: float | None
    lot1_target: float | None
    bar_close_time_utc: pd.Timestamp
    options_regime_alert: OptionsRegimeAlert | None = None
    r2_trigger_tag: str = "NONE"
    r5_confluence_grade: str = "C"
    pattern_tier: int | None = None
    needs_confirm: bool = False
    confirm_status: str = "NONE"
    confirm_level: float | None = None
    rsi_div_tag: str = "NONE"
    confirm_mode: str = "high_break_stop"
    sl_mode: str = "atr"
    runner_trail_mode: str = "atr_pivot"
    pattern_high: float | None = None
    pattern_low: float | None = None
    rsi_div_daily: str = "NONE"
    rsi_div_hourly: str = "NONE"
    rsi_div_weekly: str = "NONE"
    divergence_priority: int = 0
    divergence_suggestion: str = "NEUTRAL"
    divergence_note: str = ""
    regime_status: str = "BYPASSED"


class BaseStrategy(Protocol):
    """Open/Closed strategy interface (AGENT-013)."""

    strategy_key: str

    def evaluate(
        self,
        *,
        symbol: str,
        segment: str,
        style: StyleProfile,
        direction: str,
        trend_df: pd.DataFrame,
        momentum_df: pd.DataFrame,
        exec_df: pd.DataFrame,
        tick_size: float = 0.05,
        monthly_df: pd.DataFrame | None = None,
        weekly_df: pd.DataFrame | None = None,
        daily_df: pd.DataFrame | None = None,
        manual_macro_tag: str | None = None,
    ) -> StrategySignalResult:
        ...


def compute_3tf_ema_score(
    *,
    as_of_close_time: pd.Timestamp,
    monthly_df: pd.DataFrame | None,
    weekly_df: pd.DataFrame | None,
    daily_df: pd.DataFrame | None,
) -> EMAScoreResult:
    """STRAT-005: 1 pt per TF (M, W, D) where Close > EMA(20) > EMA(50)."""

    def _is_bullish(frame: pd.DataFrame | None) -> bool:
        if frame is None or frame.empty:
            return False
        closed = filter_closed_htf_bars(frame, as_of_close_time=as_of_close_time)
        if len(closed) < 50:
            return False
        e20 = ema(closed["close"], 20)
        e50 = ema(closed["close"], 50)
        last_close = float(closed["close"].iloc[-1])
        last_e20 = float(e20.iloc[-1])
        last_e50 = float(e50.iloc[-1])
        if np.isnan(last_e20) or np.isnan(last_e50):
            return False
        return last_close > last_e20 > last_e50

    m_ok = _is_bullish(monthly_df)
    w_ok = _is_bullish(weekly_df)
    d_ok = _is_bullish(daily_df)
    score = int(m_ok) + int(w_ok) + int(d_ok)
    if score == 3:
        routing = "FNO_AND_CASH"
    elif score >= 1 and m_ok:
        routing = "CASH_ONLY"
    else:
        routing = "EXCLUDED"
    return EMAScoreResult(
        score=score,
        monthly_bullish=m_ok,
        weekly_bullish=w_ok,
        daily_bullish=d_ok,
        routing=routing,
    )


def compute_3tf_ema_bear_score(
    *,
    as_of_close_time: pd.Timestamp,
    monthly_df: pd.DataFrame | None,
    weekly_df: pd.DataFrame | None,
    daily_df: pd.DataFrame | None,
) -> EMAScoreResult:
    """Symmetric bearish 3-TF EMA scoring: 1 pt per TF (M, W, D) where Close < EMA(20) < EMA(50)."""

    def _is_bearish(frame: pd.DataFrame | None) -> bool:
        if frame is None or frame.empty:
            return False
        closed = filter_closed_htf_bars(frame, as_of_close_time=as_of_close_time)
        if len(closed) < 50:
            return False
        e20 = ema(closed["close"], 20)
        e50 = ema(closed["close"], 50)
        last_close = float(closed["close"].iloc[-1])
        last_e20 = float(e20.iloc[-1])
        last_e50 = float(e50.iloc[-1])
        if np.isnan(last_e20) or np.isnan(last_e50):
            return False
        return last_close < last_e20 < last_e50

    m_ok = _is_bearish(monthly_df)
    w_ok = _is_bearish(weekly_df)
    d_ok = _is_bearish(daily_df)
    score = int(m_ok) + int(w_ok) + int(d_ok)
    if score == 3:
        routing = "FNO_AND_CASH"
    elif score >= 1 and m_ok:
        routing = "CASH_ONLY"
    else:
        routing = "EXCLUDED"
    return EMAScoreResult(
        score=score,
        monthly_bullish=m_ok,
        weekly_bullish=w_ok,
        daily_bullish=d_ok,
        routing=routing,
    )


def compute_directional_3tf_ema_score(
    *,
    direction: str,
    as_of_close_time: pd.Timestamp,
    monthly_df: pd.DataFrame | None,
    weekly_df: pd.DataFrame | None,
    daily_df: pd.DataFrame | None,
) -> EMAScoreResult:
    """BUG-06: Shared directional dispatcher (LONG bull score, SHORT bear score)."""
    if direction == "SHORT":
        return compute_3tf_ema_bear_score(
            as_of_close_time=as_of_close_time,
            monthly_df=monthly_df,
            weekly_df=weekly_df,
            daily_df=daily_df,
        )
    return compute_3tf_ema_score(
        as_of_close_time=as_of_close_time,
        monthly_df=monthly_df,
        weekly_df=weekly_df,
        daily_df=daily_df,
    )


def evaluate_options_regime_alert(trend_df: pd.DataFrame) -> OptionsRegimeAlert:
    """STRAT-006 / DEC-06: Surface 1H/2H ADX < 20 vs > 25 strictly as regime alert."""
    closed = (
        trend_df[trend_df["is_closed"].astype(bool)]
        if "is_closed" in trend_df.columns
        else trend_df
    )
    if len(closed) < 28:
        return OptionsRegimeAlert(
            adx_14=None,
            regime_label="INSUFFICIENT_DATA",
            banner_text="Regime Alert Only (V2 Execution): Insufficient 1H/2H bars for ADX(14).",
        )
    adx_val = float(adx_dmi(closed, 14)["adx"].iloc[-1])
    if np.isnan(adx_val):
        return OptionsRegimeAlert(
            adx_14=None,
            regime_label="UNAVAILABLE",
            banner_text="Regime Alert Only (V2 Execution): ADX(14) undefined.",
        )
    if adx_val < 20.0:
        return OptionsRegimeAlert(
            adx_14=round(adx_val, 2),
            regime_label="RANGE_SHORT_STRANGLE_REGIME",
            banner_text=(
                f"Regime Alert Only (V2 Execution): ADX(14)={adx_val:.1f} < 20 "
                "(Non-Trending / Short Strangle Regime — V1 Options Execution Disabled)"
            ),
        )
    if adx_val > 25.0:
        return OptionsRegimeAlert(
            adx_14=round(adx_val, 2),
            regime_label="TREND_OPTION_BUYING_REGIME",
            banner_text=(
                f"Regime Alert Only (V2 Execution): ADX(14)={adx_val:.1f} > 25 "
                "(Trending / Option Buying Regime — V1 Options Execution Disabled)"
            ),
        )
    return OptionsRegimeAlert(
        adx_14=round(adx_val, 2),
        regime_label="TRANSITION_WATCHLIST",
        banner_text=(
            f"Regime Alert Only (V2 Execution): ADX(14)={adx_val:.1f} in 20-25 watchlist band."
        ),
    )


class Sahil5ParamStrategy:
    """Sahil Rohmehtra 5-Parameter Multi-Timeframe Strategy (Long + Short)."""

    strategy_key: str = "sahil_5param"

    def __init__(
        self,
        *,
        adx_threshold: float = 25.0,
        params: SahilParams | None = None,
        strategy_key: str = "sahil_5param",
    ) -> None:
        self.strategy_key = strategy_key
        self._params = params or SahilParams(adx_min=adx_threshold)
        self._adx_threshold = self._params.adx_min

    def evaluate(
        self,
        *,
        symbol: str,
        segment: str,
        style: StyleProfile,
        direction: str,
        trend_df: pd.DataFrame,
        momentum_df: pd.DataFrame,
        exec_df: pd.DataFrame,
        tick_size: float = 0.05,
        monthly_df: pd.DataFrame | None = None,
        weekly_df: pd.DataFrame | None = None,
        daily_df: pd.DataFrame | None = None,
        manual_macro_tag: str | None = None,
        params: SahilParams | None = None,
        nifty_daily_df: pd.DataFrame | None = None,
        nifty_regime_arrays: RegimeArrays | None = None,
    ) -> StrategySignalResult:
        cfg = params or self._params
        if direction not in ("LONG", "SHORT"):
            raise ValueError(f"Unsupported direction: {direction!r}")
        if exec_df.empty:
            raise ValueError("exec_df must contain at least one bar")

        latest_exec = exec_df.iloc[-1]
        bar_close_ts = pd.Timestamp(latest_exec["bar_close_time"])
        if bar_close_ts.tzinfo is None:
            bar_close_ts = bar_close_ts.tz_localize("UTC")
        else:
            bar_close_ts = bar_close_ts.tz_convert("UTC")

        is_closed_bar = (
            bool(latest_exec["is_closed"]) if "is_closed" in exec_df.columns else True
        )
        bar_state = "CONFIRMED" if is_closed_bar else "PROVISIONAL"

        # STRAT-002: Strictly read HTF bars closed at or before exec bar close
        trend_closed = filter_closed_htf_bars(trend_df, as_of_close_time=bar_close_ts)
        mom_closed = filter_closed_htf_bars(momentum_df, as_of_close_time=bar_close_ts)
        exec_closed = (
            exec_df[exec_df["is_closed"].astype(bool)].reset_index(drop=True)
            if "is_closed" in exec_df.columns
            else exec_df.reset_index(drop=True)
        )

        tf_score = compute_directional_3tf_ema_score(
            direction=direction,
            as_of_close_time=bar_close_ts,
            monthly_df=monthly_df,
            weekly_df=weekly_df,
            daily_df=daily_df,
        ).score

        options_alert = (
            evaluate_options_regime_alert(trend_closed)
            if style == StyleProfile.DAY_TRADING
            else None
        )

        # Rank #1: Strict ADX + Directional DI (no EMA fallback)
        trend_ok, trend_reason, adx_v, pdi_v, mdi_v = self._check_trend(
            trend_closed, direction=direction, cfg=cfg
        )

        # Rank #5 computed ahead of R2 so Oversold Reclaim Hook checks reversal candle
        use_ranked = bool(cfg.use_ranked_patterns or self.strategy_key == "master_mtf_custom")
        pa = evaluate_price_action(
            exec_closed,
            direction=direction,
            manual_macro_tag=manual_macro_tag,
            candle_confirm_mode=cfg.candle_confirm_mode,
            tick_size=tick_size,
            ranked_v22=use_ranked,
        )
        if use_ranked:
            is_reversal_candle = pa.tag in ALL_REVERSAL_PATTERNS
        else:
            is_reversal_candle = pa.tag in (
                "HAMMER",
                "PIERCING",
                "BULLISH_ENGULFING",
                "DOJI_GAP_UP",
                "SHOOTING_STAR",
                "DARK_CLOUD",
                "BEARISH_ENGULFING",
                "DOJI_GAP_DOWN",
            )
        fib_ok = pa.fib_zone in ("STRONG_FIB_38", "MOD_FIB_62")
        r5_grade = (
            "A+"
            if is_reversal_candle and fib_ok
            else ("A" if is_reversal_candle else ("B" if fib_ok else "C"))
        )

        # Rank #2: Momentum + optional Oversold Reclaim Hook (1 TF below Trend)
        mom_ok, mom_reason, rsi_v, r2_tag = self._check_momentum(
            mom_closed,
            style=style,
            direction=direction,
            cfg=cfg,
            has_reversal_candle=is_reversal_candle,
        )

        # Rank #3: Volatility & S/R levels strictly from execution TF ATR(5).
        # Daily ATR(5) floor is isolated to Lot-2 runner trailing in runner_trail.py.
        atr_period = max(2, int(cfg.atr_period))
        atr_series = (
            atr(exec_closed, period=atr_period)
            if len(exec_closed) >= atr_period
            else pd.Series(dtype=float)
        )
        atr_val = (
            float(atr_series.iloc[-1])
            if not atr_series.empty and np.isfinite(atr_series.iloc[-1])
            else None
        )
        # Strictly causal closed Daily bars for daily_swing_low SL & Daily RSI(14) divergence
        daily_closed_eval: pd.DataFrame | None
        if daily_df is not None and not daily_df.empty:
            daily_closed_eval = filter_closed_htf_bars(daily_df, as_of_close_time=bar_close_ts)
        elif style == StyleProfile.SWING_CORE:
            daily_closed_eval = trend_closed
        elif style in (StyleProfile.POSITIONAL, StyleProfile.TREND_INVEST):
            daily_closed_eval = exec_closed
        else:
            daily_closed_eval = None

        sl_cap_reason: str | None = None
        if use_ranked or cfg.sl_mode in ("swing_low", "daily_swing_low"):
            entry_px, stop_px, target_px, sl_cap_reason = compute_custom_trade_levels(
                exec_closed=exec_closed,
                atr_val=atr_val,
                direction=direction,
                tick_size=tick_size,
                lot1_rr=cfg.lot1_rr,
                sl_mode=cfg.sl_mode,
                swing_lookback=cfg.swing_lookback,
                sl_buffer_atr=cfg.sl_buffer_atr,
                min_sl_pct=cfg.min_sl_pct,
                max_sl_pct=cfg.max_sl_pct,
                confirm_status=pa.confirm_status,
                confirm_level=pa.confirm_level,
                daily_closed=daily_closed_eval,
            )
        else:
            entry_px, stop_px, target_px = self._compute_trade_levels(
                exec_closed=exec_closed,
                atr_val=atr_val,
                direction=direction,
                tick_size=tick_size,
                lot1_rr=cfg.lot1_rr,
            )

        # Rank #4: OBV Divergence Filter (closed bars only, DATA-006)
        obv_ok, obv_status = check_obv_divergence(exec_closed, direction=direction)
        if use_ranked or cfg.block_opposing_divergence:
            if style in (StyleProfile.POSITIONAL, StyleProfile.TREND_INVEST):
                daily_div_tag = str(detect_rsi_divergences(exec_closed).latest_tag)
                hourly_div_tag = "NONE"
            else:
                hourly_div_tag = str(detect_rsi_divergences(exec_closed).latest_tag)
                daily_div_tag = (
                    str(detect_rsi_divergences(daily_closed_eval).latest_tag)
                    if daily_closed_eval is not None and not daily_closed_eval.empty
                    else "NONE"
                )
            is_opp_div, div_priority = compute_divergence_alignment(
                direction=direction,
                daily_div=daily_div_tag,
                hourly_div=hourly_div_tag,
            )
            div_tag = hourly_div_tag if hourly_div_tag != "NONE" else daily_div_tag
        else:
            hourly_div_tag = "NONE"
            daily_div_tag = "NONE"
            is_opp_div = False
            div_priority = 0
            div_tag = "NONE"

        eff_regime_mode = resolve_regime_gate_mode(cfg)
        if eff_regime_mode != "off":
            eff_regime_arrays = (
                nifty_regime_arrays
                if nifty_regime_arrays is not None
                else precompute_regime_arrays(nifty_daily_df)
            )
            bar_close_ns = int(bar_close_ts.as_unit("ns").value)
            regime_ok, regime_reason = evaluate_regime_at(
                bar_close_ns, eff_regime_arrays, direction, mode=eff_regime_mode
            )
        else:
            regime_ok, regime_reason = True, "BYPASSED"

        latest_open_time = (
            exec_closed["bar_open_time"].iloc[-1]
            if not exec_closed.empty and "bar_open_time" in exec_closed.columns
            else None
        )

        def _result(
            status: str, reason: str | None, confirmed: bool
        ) -> StrategySignalResult:
            return StrategySignalResult(
                symbol=symbol,
                segment=segment,
                strategy_key=self.strategy_key,
                style_profile=style,
                direction=direction,
                bar_state=bar_state,
                is_confirmed_entry=confirmed,
                status=status,
                rejection_reason=reason,
                tf_score=tf_score,
                adx_14=adx_v,
                plus_di=pdi_v,
                minus_di=mdi_v,
                rsi_5=rsi_v,
                atr_value=atr_val,
                obv_status=obv_status if is_closed_bar else "PENDING_CLOSE",
                price_action_tag=pa.tag,
                fib_zone=pa.fib_zone,
                entry_price=entry_px,
                stop_loss=stop_px,
                lot1_target=target_px,
                bar_close_time_utc=bar_close_ts,
                options_regime_alert=options_alert,
                r2_trigger_tag=r2_tag,
                r5_confluence_grade=r5_grade,
                pattern_tier=pa.pattern_tier,
                needs_confirm=pa.needs_confirm,
                confirm_status=pa.confirm_status,
                confirm_level=pa.confirm_level,
                rsi_div_tag=div_tag,
                confirm_mode=cfg.candle_confirm_mode,
                sl_mode=cfg.sl_mode,
                runner_trail_mode=cfg.runner_trail_mode,
                pattern_high=pa.pattern_high,
                pattern_low=pa.pattern_low,
                rsi_div_daily=daily_div_tag,
                rsi_div_hourly=hourly_div_tag,
                divergence_priority=div_priority,
                regime_status=regime_reason,
            )

        # Never trigger confirmed entries on PROVISIONAL forming bars (STRAT-002)
        if not is_closed_bar:
            return _result("PROVISIONAL_WAIT", "PROVISIONAL_BAR_NOT_CLOSED", False)

        if style == StyleProfile.TREND_INVEST and segment == "FNO":
            return _result("REJECTED", "TREND_INVEST_CASH_ONLY_IN_V1", False)
        if style == StyleProfile.DAY_TRADING:
            return _result("WATCHING", "OPTIONS_REGIME_ALERT_ONLY_IN_V1", False)
        if cfg.skip_last_15m_entries and is_last_15m_ist(latest_open_time):
            return _result("REJECTED", "SKIPPED_LAST_15M_ENTRY", False)
        if not regime_ok:
            return _result("REJECTED", regime_reason, False)
        if not trend_ok:
            status = "WATCHING" if trend_reason == "ADX_WATCHLIST_20_25" else "REJECTED"
            return _result(status, trend_reason, False)
        if not mom_ok:
            return _result("REJECTED", mom_reason, False)
        if sl_cap_reason is not None:
            return _result("REJECTED", sl_cap_reason, False)
        if atr_val is None or entry_px is None or stop_px is None:
            return _result("REJECTED", "INSUFFICIENT_ATR_WARMUP", False)
        if not obv_ok:
            return _result("REJECTED", obv_status, False)
        if cfg.block_opposing_divergence and is_opp_div:
            return _result("REJECTED", "OPPOSING_RSI_DIVERGENCE", False)
        if (
            use_ranked
            and pa.confirm_status == "WAIT_CLOSE_CONFIRM"
            and tier_passes_filter(pa.pattern_tier, cfg.candle_tier_filter)
        ):
            return _result("PULLBACK_READY", "WAIT_CLOSE_CONFIRM", False)
        if cfg.candle_tier_filter != "OFF" and not tier_passes_filter(
            pa.pattern_tier, cfg.candle_tier_filter
        ):
            return _result("PULLBACK_READY", "CANDLE_TIER_FILTER_WAIT", False)
        if cfg.require_r5_candle and not pa.triggered:
            return _result("PULLBACK_READY", pa.tag, False)

        return _result("SIGNAL_FIRED", None, True)

    def _check_trend(
        self, trend_df: pd.DataFrame, *, direction: str, cfg: SahilParams
    ) -> tuple[bool, str | None, float | None, float | None, float | None]:
        if len(trend_df) < 28:
            return False, "INSUFFICIENT_TREND_BARS", None, None, None

        adx_df = adx_dmi(trend_df, 14)
        adx_v = float(adx_df["adx"].iloc[-1])
        pdi_v = float(adx_df["plus_di"].iloc[-1])
        mdi_v = float(adx_df["minus_di"].iloc[-1])
        if np.isnan(adx_v) or np.isnan(pdi_v) or np.isnan(mdi_v):
            return False, "TREND_IND_NAN", None, None, None

        if adx_v < 20.0:
            return False, "ADX_BELOW_20_NO_TREND", adx_v, pdi_v, mdi_v
        if adx_v <= cfg.adx_min:
            return False, "ADX_WATCHLIST_20_25", adx_v, pdi_v, mdi_v
        if adx_v > cfg.adx_max:
            return False, "ADX_ABOVE_75_EXHAUSTION", adx_v, pdi_v, mdi_v

        if direction == "LONG":
            if pdi_v > cfg.di_dom_min and mdi_v < cfg.di_opp_max:
                return True, None, adx_v, pdi_v, mdi_v
            return False, "DI_DIRECTION_MISMATCH", adx_v, pdi_v, mdi_v

        if mdi_v > cfg.di_dom_min and pdi_v < cfg.di_opp_max:
            return True, None, adx_v, pdi_v, mdi_v
        return False, "DI_DIRECTION_MISMATCH", adx_v, pdi_v, mdi_v

    def _check_momentum(
        self,
        mom_df: pd.DataFrame,
        *,
        style: StyleProfile,
        direction: str,
        cfg: SahilParams,
        has_reversal_candle: bool = False,
    ) -> tuple[bool, str | None, float | None, str]:
        if len(mom_df) < 10:
            return False, "INSUFFICIENT_MOMENTUM_BARS", None, "NONE"

        rsi_series = rsi(mom_df["close"], cfg.rsi_period)
        rsi_v = float(rsi_series.iloc[-1])
        stoch_v = float(stochastic_k(mom_df, 5).iloc[-1])
        s_rsi_v = float(stoch_rsi(mom_df["close"], cfg.rsi_period, 5).iloc[-1])

        if np.isnan(rsi_v):
            return False, "MOMENTUM_RSI_NAN", None, "NONE"

        lookback = max(1, int(cfg.reclaim_lookback))
        recent_window = rsi_series.iloc[max(0, len(rsi_series) - lookback - 1) :].dropna()
        osc = cfg.momentum_oscillator.upper()

        if direction == "LONG":
            if rsi_v > cfg.rsi_overbought:
                return False, "OVERBOUGHT_RSI_GT_70", rsi_v, "NONE"
            direct_ok = False
            if style == StyleProfile.SCALPING or osc == "STOCH_RSI":
                direct_ok = s_rsi_v < 20.0 or stoch_v < 20.0
            elif osc == "STOCH5":
                direct_ok = stoch_v < 20.0
            elif style == StyleProfile.DAY_TRADING and len(mom_df) >= 20:
                cci_v = float(cci(mom_df, 20).iloc[-1])
                direct_ok = cci_v < -100.0 or s_rsi_v < 20.0 or rsi_v <= cfg.rsi_oversold
            else:
                direct_ok = rsi_v <= cfg.rsi_oversold
            if direct_ok:
                return True, None, rsi_v, "R2_DIRECT_OVERSOLD"

            if (
                cfg.reclaim_enabled
                and has_reversal_candle
                and not recent_window.empty
                and float(recent_window.min()) <= cfg.reclaim_min_rsi
                and rsi_v <= cfg.reclaim_max_rsi
            ):
                return True, None, rsi_v, "R2_OVERSOLD_RECLAIM"

            return False, "NO_PULLBACK_EXHAUSTION", rsi_v, "NONE"

        if rsi_v < cfg.rsi_oversold:
            return False, "OVERSOLD_RSI_LT_30", rsi_v, "NONE"
        direct_ok = False
        if style == StyleProfile.SCALPING or osc == "STOCH_RSI":
            direct_ok = s_rsi_v > 80.0 or stoch_v > 80.0
        elif osc == "STOCH5":
            direct_ok = stoch_v > 80.0
        elif style == StyleProfile.DAY_TRADING and len(mom_df) >= 20:
            cci_v = float(cci(mom_df, 20).iloc[-1])
            direct_ok = cci_v > 100.0 or s_rsi_v > 80.0 or rsi_v >= cfg.rsi_overbought
        else:
            direct_ok = rsi_v >= cfg.rsi_overbought
        if direct_ok:
            return True, None, rsi_v, "R2_DIRECT_OVERBOUGHT"

        short_reclaim_hi = 100.0 - cfg.reclaim_min_rsi
        short_reclaim_lo = 100.0 - cfg.reclaim_max_rsi
        if (
            cfg.reclaim_enabled
            and has_reversal_candle
            and not recent_window.empty
            and float(recent_window.max()) >= short_reclaim_hi
            and rsi_v >= short_reclaim_lo
        ):
            return True, None, rsi_v, "R2_OVERBOUGHT_RECLAIM"

        return False, "NO_THROWBACK_EXHAUSTION", rsi_v, "NONE"

    @staticmethod
    def _compute_trade_levels(
        *,
        exec_closed: pd.DataFrame,
        atr_val: float | None,
        direction: str,
        tick_size: float,
        lot1_rr: float = 1.5,
    ) -> tuple[float | None, float | None, float | None]:
        if exec_closed.empty or atr_val is None or atr_val <= 0:
            return None, None, None

        sig_high = float(exec_closed["high"].iloc[-1])
        sig_low = float(exec_closed["low"].iloc[-1])

        # Pure Sahil Lot 1 target honors lot1_rr (1.5R default) without mixing BB bands
        if direction == "LONG":
            entry = round_to_tick(sig_high + atr_val, tick_size)
            sl = round_to_tick(sig_low - atr_val, tick_size)
            # Hard floor: SL distance >= 1 * ATR (STRAT-003)
            if (entry - sl) < atr_val:
                sl = round_to_tick(entry - atr_val, tick_size)
            risk_pts = entry - sl
            raw_target = entry + lot1_rr * risk_pts
            return entry, sl, round_to_tick(raw_target, tick_size)

        entry = round_to_tick(sig_low - atr_val, tick_size)
        sl = round_to_tick(sig_high + atr_val, tick_size)
        if (sl - entry) < atr_val:
            sl = round_to_tick(entry + atr_val, tick_size)
        risk_pts = sl - entry
        raw_target = entry - lot1_rr * risk_pts
        return entry, sl, round_to_tick(raw_target, tick_size)


# Open/Closed Strategy Registry (AGENT-013)
STRATEGY_REGISTRY: dict[str, BaseStrategy] = {
    "sahil_5param": Sahil5ParamStrategy(strategy_key="sahil_5param"),
    "master_mtf_custom": Sahil5ParamStrategy(
        strategy_key="master_mtf_custom",
        params=MASTER_CUSTOM_DEFAULT_PARAMS,
    ),
}
