"""Deterministic Rank #5 Price Action triggers & Fibonacci pullback (STRAT-003, DEC-05).

V1 automates deterministic single/2-bar candlesticks (Hammer/Shooting Star,
Piercing/Dark Cloud, Doji + Gap) and N-bar swing-pivot Fibonacci 38.2%/61.8%.
Macro chart patterns (Cup & Handle, Saucer, Flag & Pole, Inverted H&S) are
manual/advisory journal tags in V1 per DEC-05.

Single Responsibility: Deterministic price-action trigger classification.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True, slots=True)
class PriceActionResult:
    """Result of deterministic Rank #5 price-action evaluation."""

    triggered: bool
    tag: str
    fib_zone: str
    fib_retrace_pct: float | None
    manual_macro_tag: str | None = None


def evaluate_fib_pullback(
    df: pd.DataFrame,
    *,
    direction: str,
    lookback: int = 30,
) -> tuple[str, float | None]:
    """Compute N-bar swing-pivot Fibonacci retracement zone (38.2% / 61.8%)."""
    closed = df[df["is_closed"].astype(bool)] if "is_closed" in df.columns else df
    window = closed.tail(lookback)
    if len(window) < 5:
        return "INSUFFICIENT_SWING", None

    swing_high = float(window["high"].max())
    swing_low = float(window["low"].min())
    span = swing_high - swing_low
    if span <= 0:
        return "FLAT_RANGE", None

    last_close = float(window["close"].iloc[-1])
    if direction == "LONG":
        retrace = (swing_high - last_close) / span * 100.0
    elif direction == "SHORT":
        retrace = (last_close - swing_low) / span * 100.0
    else:
        raise ValueError(f"Unsupported direction: {direction!r}")

    if retrace <= 38.2:
        return "STRONG_FIB_38", round(retrace, 2)
    if retrace <= 61.8:
        return "MOD_FIB_62", round(retrace, 2)
    return "DEEP_RETRACE", round(retrace, 2)


def detect_bullish_candlestick(df: pd.DataFrame) -> str | None:
    """Detect Hammer, Bullish Piercing, or Doji + Gap-Up on the last closed bar."""
    if len(df) < 2:
        return None
    prev = df.iloc[-2]
    curr = df.iloc[-1]

    c_open = float(curr["open"])
    c_high = float(curr["high"])
    c_low = float(curr["low"])
    c_close = float(curr["close"])
    c_range = c_high - c_low
    if c_range <= 0:
        return None

    body = abs(c_close - c_open)
    lower_wick = min(c_open, c_close) - c_low
    upper_wick = c_high - max(c_open, c_close)

    # 1. Bullish Hammer: lower wick >= 2x body (or >= 55% range on tiny body), close in top 35%
    close_pos = (c_close - c_low) / c_range
    wick_ok = (
        (body > 0 and lower_wick >= 2.0 * body)
        or (body == 0 and lower_wick >= 0.55 * c_range)
    )
    if close_pos >= 0.65 and upper_wick <= 0.25 * c_range and wick_ok:
        return "HAMMER"

    p_open = float(prev["open"])
    p_high = float(prev["high"])
    p_low = float(prev["low"])
    p_close = float(prev["close"])
    p_range = p_high - p_low

    # 2. Bullish Piercing: prior red bar, current opens <= prior close and closes > 50% midpoint
    if p_close < p_open:
        midpoint = (p_open + p_close) / 2.0
        if c_open <= p_close and c_close > p_open and c_close > c_open:
            return "BULLISH_ENGULFING"
        if c_open <= p_close and c_close > midpoint and c_close <= p_open:
            return "PIERCING"

    # 3. Doji + Gap-Up Confirm: prior Doji, current gaps up above prior close and closes green
    if (
        p_range > 0
        and abs(p_close - p_open) <= 0.1 * p_range
        and c_open > p_close
        and c_close > c_open
    ):
        return "DOJI_GAP_UP"

    return None


def detect_bearish_candlestick(df: pd.DataFrame) -> str | None:
    """Symmetric Short triggers: Shooting Star, Dark Cloud Cover, Doji + Gap-Down."""
    if len(df) < 2:
        return None
    prev = df.iloc[-2]
    curr = df.iloc[-1]

    c_open = float(curr["open"])
    c_high = float(curr["high"])
    c_low = float(curr["low"])
    c_close = float(curr["close"])
    c_range = c_high - c_low
    if c_range <= 0:
        return None

    body = abs(c_close - c_open)
    upper_wick = c_high - max(c_open, c_close)
    lower_wick = min(c_open, c_close) - c_low

    # 1. Bearish Shooting Star: upper wick >= 2x body, close in bottom 35%
    close_pos = (c_close - c_low) / c_range
    wick_ok = (
        (body > 0 and upper_wick >= 2.0 * body)
        or (body == 0 and upper_wick >= 0.55 * c_range)
    )
    if close_pos <= 0.35 and lower_wick <= 0.25 * c_range and wick_ok:
        return "SHOOTING_STAR"

    p_open = float(prev["open"])
    p_high = float(prev["high"])
    p_low = float(prev["low"])
    p_close = float(prev["close"])
    p_range = p_high - p_low

    # 2. Dark Cloud Cover: prior green bar, current opens >= prior close and closes < 50% midpoint
    if p_close > p_open:
        midpoint = (p_open + p_close) / 2.0
        if c_open >= p_close and c_close < p_open and c_close < c_open:
            return "BEARISH_ENGULFING"
        if c_open >= p_close and c_close < midpoint and c_close >= p_open:
            return "DARK_CLOUD"

    # 3. Doji + Gap-Down Confirm: prior Doji, current gaps down below prior close and closes red
    if (
        p_range > 0
        and abs(p_close - p_open) <= 0.1 * p_range
        and c_open < p_close
        and c_close < c_open
    ):
        return "DOJI_GAP_DOWN"

    return None


def evaluate_price_action(
    df: pd.DataFrame,
    *,
    direction: str,
    fib_lookback: int = 30,
    manual_macro_tag: str | None = None,
) -> PriceActionResult:
    """Evaluate Rank #5 deterministic triggers and N-bar Fib pullback."""
    closed = df[df["is_closed"].astype(bool)] if "is_closed" in df.columns else df
    candle_tag = (
        detect_bullish_candlestick(closed)
        if direction == "LONG"
        else detect_bearish_candlestick(closed)
    )
    fib_zone, fib_pct = evaluate_fib_pullback(closed, direction=direction, lookback=fib_lookback)

    if candle_tag is not None:
        return PriceActionResult(
            triggered=True,
            tag=candle_tag,
            fib_zone=fib_zone,
            fib_retrace_pct=fib_pct,
            manual_macro_tag=manual_macro_tag,
        )

    if fib_zone in ("STRONG_FIB_38", "MOD_FIB_62"):
        return PriceActionResult(
            triggered=False,
            tag="WAIT_CANDLE_CONFIRM",
            fib_zone=fib_zone,
            fib_retrace_pct=fib_pct,
            manual_macro_tag=manual_macro_tag,
        )

    return PriceActionResult(
        triggered=False,
        tag="NO_TRIGGER",
        fib_zone=fib_zone,
        fib_retrace_pct=fib_pct,
        manual_macro_tag=manual_macro_tag,
    )
