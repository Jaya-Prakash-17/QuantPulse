"""Deterministic Rank #5 Ranked 10-Pattern Candlestick Engine & Fibonacci (V2.2a).

Implements 3-tier textbook bullish + symmetric bearish candlestick patterns
with pullback context gating, 1H flat-open engulfing tolerance, and two
explicit confirmation modes:
- ``high_break_stop`` (default): Signal High + 1 tick Buy Stop (LONG) / Low - 1 tick (SHORT)
- ``close_above_high``: Confirmation-required patterns emit PULLBACK_READY until a
  subsequent bar (t+1 or t+2) closes beyond Signal High/Low without violating the opposite extreme.

Single Responsibility (`AGENT-013`): Pure deterministic price-action classification.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import pandas as pd

from backend.app.indicators.technical import atr, round_to_tick

CandleConfirmMode = Literal["high_break_stop", "close_above_high"]
CandleTierFilter = Literal["OFF", "TIER_1", "TIER_1_2", "ALL"]
ConfirmStatus = Literal["CONFIRMED", "HIGH_BREAK_STOP", "WAIT_CLOSE_CONFIRM", "NONE"]

_BULL_REVERSAL_PATTERNS: frozenset[str] = frozenset(
    {
        "HAMMER",
        "DRAGONFLY_DOJI",
        "MORNING_STAR",
        "PIERCING",
        "TWEEZER_BOTTOM",
        "BULLISH_HARAMI",
        "INVERTED_HAMMER",
    }
)
_BEAR_REVERSAL_PATTERNS: frozenset[str] = frozenset(
    {
        "SHOOTING_STAR",
        "GRAVESTONE_DOJI",
        "EVENING_STAR",
        "DARK_CLOUD",
        "TWEEZER_TOP",
        "BEARISH_HARAMI",
        "HANGING_MAN",
    }
)

ALL_REVERSAL_PATTERNS: frozenset[str] = _BULL_REVERSAL_PATTERNS | _BEAR_REVERSAL_PATTERNS


@dataclass(frozen=True, slots=True)
class CandlePatternMatch:
    """Metadata for a matched candlestick pattern on a closed bar."""

    tag: str
    tier: Literal[1, 2, 3]
    grade: Literal["A+", "A", "B"]
    needs_confirm: bool
    direction: Literal["LONG", "SHORT"]
    pattern_high: float
    pattern_low: float


@dataclass(frozen=True, slots=True)
class PriceActionResult:
    """Result of deterministic Rank #5 price-action evaluation."""

    triggered: bool
    tag: str
    fib_zone: str
    fib_retrace_pct: float | None
    manual_macro_tag: str | None = None
    pattern_tier: Literal[1, 2, 3] | None = None
    needs_confirm: bool = False
    confirm_status: ConfirmStatus = "NONE"
    confirm_level: float | None = None
    pattern_high: float | None = None
    pattern_low: float | None = None


PATTERN_META: dict[str, tuple[Literal[1, 2, 3], Literal["A+", "A", "B"], bool]] = {
    # Bullish
    "MORNING_STAR": (1, "A+", False),
    "BULLISH_ENGULFING": (1, "A+", False),
    "DRAGONFLY_DOJI": (1, "A+", True),
    "HAMMER": (1, "A+", True),
    "PIERCING": (2, "A", False),
    "TWEEZER_BOTTOM": (2, "A", False),
    "BULLISH_MARUBOZU": (2, "A", False),
    "DOJI_GAP_UP": (2, "A", False),
    "BULLISH_HARAMI": (3, "B", True),
    "INVERTED_HAMMER": (3, "B", True),
    # Bearish mirrors
    "EVENING_STAR": (1, "A+", False),
    "BEARISH_ENGULFING": (1, "A+", False),
    "GRAVESTONE_DOJI": (1, "A+", True),
    "SHOOTING_STAR": (1, "A+", True),
    "DARK_CLOUD": (2, "A", False),
    "TWEEZER_TOP": (2, "A", False),
    "BEARISH_MARUBOZU": (2, "A", False),
    "DOJI_GAP_DOWN": (2, "A", False),
    "BEARISH_HARAMI": (3, "B", True),
    "HANGING_MAN": (3, "B", True),
}


def tier_passes_filter(
    tier: Literal[1, 2, 3] | None,
    tier_filter: str,
) -> bool:
    """Return True if a matched pattern tier satisfies ``candle_tier_filter``."""
    mode = tier_filter.upper()
    if mode == "OFF":
        return True
    if tier is None:
        return False
    if mode == "TIER_1":
        return tier == 1
    if mode == "TIER_1_2":
        return tier in (1, 2)
    return tier in (1, 2, 3)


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


def _resolve_atr5(df: pd.DataFrame, idx: int, fallback_range: float) -> float:
    sub = df.iloc[: idx + 1]
    if len(sub) >= 5:
        s = atr(sub, period=5)
        if not s.empty and np.isfinite(s.iloc[-1]) and float(s.iloc[-1]) > 0.0:
            return float(s.iloc[-1])
    return fallback_range


def _pullback_context_ok(
    df: pd.DataFrame,
    idx: int,
    direction: str,
    context_bars: int = 10,
) -> bool:
    """Reversal patterns require lower-40% (LONG) or upper-40% (SHORT) of last 10 closed bars."""
    start = max(0, idx - context_bars + 1)
    win = df.iloc[start : idx + 1]
    if win.empty:
        return False
    w_high = float(win["high"].max())
    w_low = float(win["low"].min())
    span = w_high - w_low
    if span <= 0.0:
        return False
    if direction == "LONG":
        return float(df["low"].iloc[idx]) <= w_low + 0.40 * span
    return float(df["high"].iloc[idx]) >= w_high - 0.40 * span


def _make_match(
    tag: str, direction: Literal["LONG", "SHORT"], c_high: float, c_low: float
) -> CandlePatternMatch:
    tier, grade, needs_confirm = PATTERN_META[tag]
    return CandlePatternMatch(
        tag=tag,
        tier=tier,
        grade=grade,
        needs_confirm=needs_confirm,
        direction=direction,
        pattern_high=c_high,
        pattern_low=c_low,
    )


def _detect_bullish_from_arrays(
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    idx: int,
    eff_atr: float,
    *,
    enforce_pullback_context: bool = True,
) -> CandlePatternMatch | None:
    """Pure-Python ranked 10-pattern bullish detector (zero pandas overhead)."""
    if idx < 0 or idx >= len(closes):
        return None
    c_open = opens[idx]
    c_high = highs[idx]
    c_low = lows[idx]
    c_close = closes[idx]
    c_range = c_high - c_low
    if c_range <= 0.0:
        return None

    body = abs(c_close - c_open)
    lower_wick = min(c_open, c_close) - c_low
    upper_wick = c_high - max(c_open, c_close)
    close_pos = (c_close - c_low) / c_range
    is_green = c_close > c_open

    if enforce_pullback_context:
        ws = max(0, idx - 9)
        w_high = max(highs[ws : idx + 1])
        w_low = min(lows[ws : idx + 1])
        span = w_high - w_low
        in_pullback = span > 0.0 and c_low <= w_low + 0.40 * span
    else:
        in_pullback = True

    has_prev = idx >= 1
    has_prev2 = idx >= 2
    p_open = p_high = p_low = p_close = p_range = p_body = p_mid = 0.0
    p_red = False
    if has_prev:
        p_open = opens[idx - 1]
        p_high = highs[idx - 1]
        p_low = lows[idx - 1]
        p_close = closes[idx - 1]
        p_range = p_high - p_low
        p_body = abs(p_close - p_open)
        p_red = p_close < p_open
        p_mid = (p_open + p_close) / 2.0

    # Tier 1 #1: MORNING_STAR
    if has_prev2 and in_pullback:
        b1_o, b1_h, b1_l, b1_c = opens[idx - 2], highs[idx - 2], lows[idx - 2], closes[idx - 2]
        b1_r = b1_h - b1_l
        b1_body = abs(b1_c - b1_o)
        b1_mid = (b1_o + b1_c) / 2.0
        b2_small = p_range > 0.0 and p_body <= 0.30 * p_range
        b2_near_low = b1_r > 0.0 and max(p_open, p_close) <= b1_c + 0.25 * b1_r
        if (
            b1_c < b1_o
            and b1_r > 0.0
            and b1_body >= 0.50 * b1_r
            and b2_small
            and b2_near_low
            and is_green
            and c_close > b1_mid
        ):
            return _make_match("MORNING_STAR", "LONG", c_high, c_low)

    # Tier 1 #2: BULLISH_ENGULFING (1H flat-open tol)
    if (
        has_prev
        and p_red
        and p_range > 0.0
        and is_green
        and c_open <= p_close + 0.10 * p_range
        and c_close > p_open
        and body > p_body
        and close_pos >= 0.75
    ):
        return _make_match("BULLISH_ENGULFING", "LONG", c_high, c_low)

    # Tier 1 #4 before #3 so pure dragonfly doji isn't shadowed by HAMMER
    if (
        in_pullback
        and body <= 0.10 * c_range
        and min(c_open, c_close) >= c_low + 0.85 * c_range
        and lower_wick >= 0.70 * c_range
    ):
        return _make_match("DRAGONFLY_DOJI", "LONG", c_high, c_low)

    # Tier 1 #3: HAMMER
    wick_ok = (body > 0.0 and lower_wick >= 2.0 * body) or (
        body == 0.0 and lower_wick >= 0.55 * c_range
    )
    if in_pullback and close_pos >= 0.65 and upper_wick <= 0.25 * c_range and wick_ok:
        return _make_match("HAMMER", "LONG", c_high, c_low)

    # Tier 2 #5: PIERCING
    if (
        has_prev
        and in_pullback
        and p_red
        and p_range > 0.0
        and p_body >= 0.40 * p_range
        and c_open <= p_close + 0.10 * p_range
        and is_green
        and c_close > p_mid
        and c_close <= p_open
    ):
        return _make_match("PIERCING", "LONG", c_high, c_low)

    # Tier 2 #6: TWEEZER_BOTTOM
    if (
        has_prev
        and in_pullback
        and p_red
        and is_green
        and abs(c_low - p_low) <= 0.15 * eff_atr
        and close_pos >= 0.60
    ):
        return _make_match("TWEEZER_BOTTOM", "LONG", c_high, c_low)

    # Tier 2 #7: BULLISH_MARUBOZU
    if is_green and body >= 0.75 * c_range and c_range >= 1.0 * eff_atr and close_pos >= 0.90:
        return _make_match("BULLISH_MARUBOZU", "LONG", c_high, c_low)

    # Tier 2 #8: DOJI_GAP_UP
    if has_prev and p_range > 0.0 and p_body <= 0.10 * p_range and c_open > p_close and is_green:
        return _make_match("DOJI_GAP_UP", "LONG", c_high, c_low)

    # Tier 3 #9: BULLISH_HARAMI
    if (
        has_prev
        and in_pullback
        and p_red
        and p_range > 0.0
        and p_body >= 0.50 * p_range
        and is_green
        and c_open > p_close
        and c_close < p_open
    ):
        return _make_match("BULLISH_HARAMI", "LONG", c_high, c_low)

    # Tier 3 #10: INVERTED_HAMMER
    inv_wick_ok = (body > 0.0 and upper_wick >= 2.0 * body) or (
        body == 0.0 and upper_wick >= 0.55 * c_range
    )
    if in_pullback and inv_wick_ok and lower_wick <= 0.20 * c_range and close_pos <= 0.35:
        return _make_match("INVERTED_HAMMER", "LONG", c_high, c_low)

    return None


def _detect_bearish_from_arrays(
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    idx: int,
    eff_atr: float,
    *,
    enforce_pullback_context: bool = True,
) -> CandlePatternMatch | None:
    """Pure-Python symmetric 10-pattern bearish detector (zero pandas overhead)."""
    if idx < 0 or idx >= len(closes):
        return None
    c_open = opens[idx]
    c_high = highs[idx]
    c_low = lows[idx]
    c_close = closes[idx]
    c_range = c_high - c_low
    if c_range <= 0.0:
        return None

    body = abs(c_close - c_open)
    upper_wick = c_high - max(c_open, c_close)
    lower_wick = min(c_open, c_close) - c_low
    close_pos = (c_close - c_low) / c_range
    is_red = c_close < c_open

    if enforce_pullback_context:
        ws = max(0, idx - 9)
        w_high = max(highs[ws : idx + 1])
        w_low = min(lows[ws : idx + 1])
        span = w_high - w_low
        in_pullback = span > 0.0 and c_high >= w_high - 0.40 * span
    else:
        in_pullback = True

    has_prev = idx >= 1
    has_prev2 = idx >= 2
    p_open = p_high = p_low = p_close = p_range = p_body = p_mid = 0.0
    p_green = False
    if has_prev:
        p_open = opens[idx - 1]
        p_high = highs[idx - 1]
        p_low = lows[idx - 1]
        p_close = closes[idx - 1]
        p_range = p_high - p_low
        p_body = abs(p_close - p_open)
        p_green = p_close > p_open
        p_mid = (p_open + p_close) / 2.0

    # Tier 1 #1: EVENING_STAR
    if has_prev2 and in_pullback:
        b1_o, b1_h, b1_l, b1_c = opens[idx - 2], highs[idx - 2], lows[idx - 2], closes[idx - 2]
        b1_r = b1_h - b1_l
        b1_body = abs(b1_c - b1_o)
        b1_mid = (b1_o + b1_c) / 2.0
        b2_small = p_range > 0.0 and p_body <= 0.30 * p_range
        b2_near_high = b1_r > 0.0 and min(p_open, p_close) >= b1_c - 0.25 * b1_r
        if (
            b1_c > b1_o
            and b1_r > 0.0
            and b1_body >= 0.50 * b1_r
            and b2_small
            and b2_near_high
            and is_red
            and c_close < b1_mid
        ):
            return _make_match("EVENING_STAR", "SHORT", c_high, c_low)

    # Tier 1 #2: BEARISH_ENGULFING (1H flat-open tol)
    if (
        has_prev
        and p_green
        and p_range > 0.0
        and is_red
        and c_open >= p_close - 0.10 * p_range
        and c_close < p_open
        and body > p_body
        and close_pos <= 0.25
    ):
        return _make_match("BEARISH_ENGULFING", "SHORT", c_high, c_low)

    # Tier 1 #4 before #3 so pure gravestone doji isn't shadowed by SHOOTING_STAR
    if (
        in_pullback
        and body <= 0.10 * c_range
        and max(c_open, c_close) <= c_high - 0.85 * c_range
        and upper_wick >= 0.70 * c_range
    ):
        return _make_match("GRAVESTONE_DOJI", "SHORT", c_high, c_low)

    # Tier 1 #3: SHOOTING_STAR
    wick_ok = (body > 0.0 and upper_wick >= 2.0 * body) or (
        body == 0.0 and upper_wick >= 0.55 * c_range
    )
    if in_pullback and close_pos <= 0.35 and lower_wick <= 0.25 * c_range and wick_ok:
        return _make_match("SHOOTING_STAR", "SHORT", c_high, c_low)

    # Tier 2 #5: DARK_CLOUD
    if (
        has_prev
        and in_pullback
        and p_green
        and p_range > 0.0
        and p_body >= 0.40 * p_range
        and c_open >= p_close - 0.10 * p_range
        and is_red
        and c_close < p_mid
        and c_close >= p_open
    ):
        return _make_match("DARK_CLOUD", "SHORT", c_high, c_low)

    # Tier 2 #6: TWEEZER_TOP
    if (
        has_prev
        and in_pullback
        and p_green
        and is_red
        and abs(c_high - p_high) <= 0.15 * eff_atr
        and close_pos <= 0.40
    ):
        return _make_match("TWEEZER_TOP", "SHORT", c_high, c_low)

    # Tier 2 #7: BEARISH_MARUBOZU
    if is_red and body >= 0.75 * c_range and c_range >= 1.0 * eff_atr and close_pos <= 0.10:
        return _make_match("BEARISH_MARUBOZU", "SHORT", c_high, c_low)

    # Tier 2 #8: DOJI_GAP_DOWN
    if has_prev and p_range > 0.0 and p_body <= 0.10 * p_range and c_open < p_close and is_red:
        return _make_match("DOJI_GAP_DOWN", "SHORT", c_high, c_low)

    # Tier 3 #9: BEARISH_HARAMI
    if (
        has_prev
        and in_pullback
        and p_green
        and p_range > 0.0
        and p_body >= 0.50 * p_range
        and is_red
        and c_open < p_close
        and c_close > p_open
    ):
        return _make_match("BEARISH_HARAMI", "SHORT", c_high, c_low)

    # Tier 3 #10: HANGING_MAN
    hm_wick_ok = (body > 0.0 and lower_wick >= 2.0 * body) or (
        body == 0.0 and lower_wick >= 0.55 * c_range
    )
    if in_pullback and hm_wick_ok and upper_wick <= 0.20 * c_range and close_pos >= 0.65:
        return _make_match("HANGING_MAN", "SHORT", c_high, c_low)

    return None


def detect_bullish_pattern_at(
    df: pd.DataFrame,
    idx: int,
    *,
    atr5_val: float | None = None,
    enforce_pullback_context: bool = True,
) -> CandlePatternMatch | None:
    """Evaluate ranked 10-pattern bullish detector at closed-bar index ``idx``."""
    if idx < 0 or idx >= len(df):
        return None
    ws = max(0, idx - 10)
    sub = df.iloc[ws : idx + 1]
    opens = sub["open"].to_numpy(dtype=float).tolist()
    highs = sub["high"].to_numpy(dtype=float).tolist()
    lows = sub["low"].to_numpy(dtype=float).tolist()
    closes = sub["close"].to_numpy(dtype=float).tolist()
    local_idx = idx - ws
    c_range = highs[local_idx] - lows[local_idx]
    if c_range <= 0.0:
        return None
    eff_atr = (
        atr5_val
        if (atr5_val is not None and atr5_val > 0.0)
        else _resolve_atr5(df, idx, c_range)
    )
    return _detect_bullish_from_arrays(
        opens,
        highs,
        lows,
        closes,
        local_idx,
        eff_atr,
        enforce_pullback_context=enforce_pullback_context,
    )


def detect_bearish_pattern_at(
    df: pd.DataFrame,
    idx: int,
    *,
    atr5_val: float | None = None,
    enforce_pullback_context: bool = True,
) -> CandlePatternMatch | None:
    """Evaluate symmetric 10-pattern bearish detector at closed-bar index ``idx``."""
    if idx < 0 or idx >= len(df):
        return None
    ws = max(0, idx - 10)
    sub = df.iloc[ws : idx + 1]
    opens = sub["open"].to_numpy(dtype=float).tolist()
    highs = sub["high"].to_numpy(dtype=float).tolist()
    lows = sub["low"].to_numpy(dtype=float).tolist()
    closes = sub["close"].to_numpy(dtype=float).tolist()
    local_idx = idx - ws
    c_range = highs[local_idx] - lows[local_idx]
    if c_range <= 0.0:
        return None
    eff_atr = (
        atr5_val
        if (atr5_val is not None and atr5_val > 0.0)
        else _resolve_atr5(df, idx, c_range)
    )
    return _detect_bearish_from_arrays(
        opens,
        highs,
        lows,
        closes,
        local_idx,
        eff_atr,
        enforce_pullback_context=enforce_pullback_context,
    )


def _detect_bullish_legacy(df: pd.DataFrame) -> str | None:
    """Exact V2.1 bullish detector preserved for ``sahil_5param`` A/B parity."""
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
    if p_close < p_open:
        midpoint = (p_open + p_close) / 2.0
        if c_open <= p_close and c_close > p_open and c_close > c_open:
            return "BULLISH_ENGULFING"
        if c_open <= p_close and c_close > midpoint and c_close <= p_open:
            return "PIERCING"
    if (
        p_range > 0
        and abs(p_close - p_open) <= 0.1 * p_range
        and c_open > p_close
        and c_close > c_open
    ):
        return "DOJI_GAP_UP"
    return None


def _detect_bearish_legacy(df: pd.DataFrame) -> str | None:
    """Exact V2.1 bearish detector preserved for ``sahil_5param`` A/B parity."""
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
    if p_close > p_open:
        midpoint = (p_open + p_close) / 2.0
        if c_open >= p_close and c_close < p_open and c_close < c_open:
            return "BEARISH_ENGULFING"
        if c_open >= p_close and c_close < midpoint and c_close >= p_open:
            return "DARK_CLOUD"
    if (
        p_range > 0
        and abs(p_close - p_open) <= 0.1 * p_range
        and c_open < p_close
        and c_close < c_open
    ):
        return "DOJI_GAP_DOWN"
    return None


def detect_bullish_candlestick(
    df: pd.DataFrame, *, atr5_val: float | None = None, ranked_v22: bool = False
) -> str | None:
    """Detect bullish pattern (V2.1 legacy by default; V2.2a ranked when enabled)."""
    if df.empty:
        return None
    if not ranked_v22:
        return _detect_bullish_legacy(df)
    match = detect_bullish_pattern_at(df, len(df) - 1, atr5_val=atr5_val)
    return match.tag if match is not None else None


def detect_bearish_candlestick(
    df: pd.DataFrame, *, atr5_val: float | None = None, ranked_v22: bool = False
) -> str | None:
    """Detect bearish pattern (V2.1 legacy by default; V2.2a ranked when enabled)."""
    if df.empty:
        return None
    if not ranked_v22:
        return _detect_bearish_legacy(df)
    match = detect_bearish_pattern_at(df, len(df) - 1, atr5_val=atr5_val)
    return match.tag if match is not None else None


def _check_prior_close_confirmation(
    df: pd.DataFrame,
    *,
    direction: str,
    atr5_val: float | None,
) -> CandlePatternMatch | None:
    """For ``close_above_high``, check if bar t-1 or t-2 pending pattern just confirmed."""
    idx = len(df) - 1
    curr_close = float(df["close"].iloc[idx])
    detector = (
        detect_bullish_pattern_at if direction == "LONG" else detect_bearish_pattern_at
    )
    for back in (1, 2):
        p_idx = idx - back
        if p_idx < 0:
            continue
        pat = detector(df, p_idx, atr5_val=atr5_val)
        if pat is None or not pat.needs_confirm:
            continue
        intervening = df.iloc[p_idx + 1 : idx + 1]
        if direction == "LONG":
            # AUDIT13-05: Skip t+2 if t+1 already confirmed close > pattern_high
            if back == 2 and float(df["close"].iloc[p_idx + 1]) > pat.pattern_high:
                continue
            # Invalidated if any intervening bar dropped below pattern low
            if float(intervening["low"].min()) < pat.pattern_low:
                continue
            if curr_close > pat.pattern_high:
                return pat
        else:
            # AUDIT13-05: Skip t+2 if t+1 already confirmed close < pattern_low
            if back == 2 and float(df["close"].iloc[p_idx + 1]) < pat.pattern_low:
                continue
            if float(intervening["high"].max()) > pat.pattern_high:
                continue
            if curr_close < pat.pattern_low:
                return pat
    return None


def evaluate_price_action(
    df: pd.DataFrame,
    *,
    direction: str,
    fib_lookback: int = 30,
    manual_macro_tag: str | None = None,
    atr5_val: float | None = None,
    candle_confirm_mode: CandleConfirmMode = "high_break_stop",
    tick_size: float = 0.05,
    ranked_v22: bool = False,
) -> PriceActionResult:
    """Evaluate Rank #5 triggers, confirmation state, and N-bar Fib.

    Defaults to ``ranked_v22=False`` to preserve exact V2.1 ``sahil_5param`` parity;
    pass ``ranked_v22=True`` for the V2.2a ranked 10-pattern engine.
    """
    closed = df[df["is_closed"].astype(bool)] if "is_closed" in df.columns else df
    fib_zone, fib_pct = evaluate_fib_pullback(
        closed, direction=direction, lookback=fib_lookback
    )
    if closed.empty:
        return PriceActionResult(
            triggered=False,
            tag="NO_TRIGGER",
            fib_zone=fib_zone,
            fib_retrace_pct=fib_pct,
            manual_macro_tag=manual_macro_tag,
        )

    if not ranked_v22:
        legacy_tag = (
            _detect_bullish_legacy(closed)
            if direction == "LONG"
            else _detect_bearish_legacy(closed)
        )
        if legacy_tag is not None:
            return PriceActionResult(
                triggered=True,
                tag=legacy_tag,
                fib_zone=fib_zone,
                fib_retrace_pct=fib_pct,
                manual_macro_tag=manual_macro_tag,
                pattern_high=float(closed["high"].iloc[-1]),
                pattern_low=float(closed["low"].iloc[-1]),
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

    idx = len(closed) - 1
    detector = (
        detect_bullish_pattern_at if direction == "LONG" else detect_bearish_pattern_at
    )
    match = detector(closed, idx, atr5_val=atr5_val)

    # In close_above_high mode, check if a prior bar's confirm-required pattern just confirmed
    if candle_confirm_mode == "close_above_high":
        prior_confirmed = _check_prior_close_confirmation(
            closed, direction=direction, atr5_val=atr5_val
        )
        if prior_confirmed is not None and (match is None or match.needs_confirm):
            lvl = (
                round_to_tick(prior_confirmed.pattern_high, tick_size)
                if direction == "LONG"
                else round_to_tick(prior_confirmed.pattern_low, tick_size)
            )
            return PriceActionResult(
                triggered=True,
                tag=prior_confirmed.tag,
                fib_zone=fib_zone,
                fib_retrace_pct=fib_pct,
                manual_macro_tag=manual_macro_tag,
                pattern_tier=prior_confirmed.tier,
                needs_confirm=True,
                confirm_status="CONFIRMED",
                confirm_level=lvl,
                pattern_high=prior_confirmed.pattern_high,
                pattern_low=prior_confirmed.pattern_low,
            )

    if match is not None:
        if not match.needs_confirm:
            return PriceActionResult(
                triggered=True,
                tag=match.tag,
                fib_zone=fib_zone,
                fib_retrace_pct=fib_pct,
                manual_macro_tag=manual_macro_tag,
                pattern_tier=match.tier,
                needs_confirm=False,
                confirm_status="CONFIRMED",
                confirm_level=None,
                pattern_high=match.pattern_high,
                pattern_low=match.pattern_low,
            )

        if candle_confirm_mode == "close_above_high":
            lvl = (
                round_to_tick(match.pattern_high, tick_size)
                if direction == "LONG"
                else round_to_tick(match.pattern_low, tick_size)
            )
            return PriceActionResult(
                triggered=False,
                tag=match.tag,
                fib_zone=fib_zone,
                fib_retrace_pct=fib_pct,
                manual_macro_tag=manual_macro_tag,
                pattern_tier=match.tier,
                needs_confirm=True,
                confirm_status="WAIT_CLOSE_CONFIRM",
                confirm_level=lvl,
                pattern_high=match.pattern_high,
                pattern_low=match.pattern_low,
            )

        stop_lvl = (
            round_to_tick(match.pattern_high + tick_size, tick_size)
            if direction == "LONG"
            else round_to_tick(match.pattern_low - tick_size, tick_size)
        )
        return PriceActionResult(
            triggered=True,
            tag=match.tag,
            fib_zone=fib_zone,
            fib_retrace_pct=fib_pct,
            manual_macro_tag=manual_macro_tag,
            pattern_tier=match.tier,
            needs_confirm=True,
            confirm_status="HIGH_BREAK_STOP",
            confirm_level=stop_lvl,
            pattern_high=match.pattern_high,
            pattern_low=match.pattern_low,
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


def format_pattern_badge(
    tag: str,
    tier: int | None,
    confirm_status: str = "NONE",
    confirm_level: float | None = None,
    direction: str = "LONG",
) -> str:
    """Format compact Screener/UI badge matching V2.2a spec."""
    if not tag or tag in ("NO_TRIGGER", "WAIT_CANDLE_CONFIRM"):
        return ""
    pretty = tag.replace("_", " ")
    prefix = f"T{tier} · " if tier is not None else ""
    if confirm_status == "HIGH_BREAK_STOP" and confirm_level is not None:
        if direction == "SHORT":
            return f"{prefix}{pretty} [SELL STOP < ₹{confirm_level:,.2f}]"
        return f"{prefix}{pretty} [BUY STOP > ₹{confirm_level:,.2f}]"
    if confirm_status == "WAIT_CLOSE_CONFIRM":
        return f"{prefix}{pretty} [WAIT CLOSE]"
    if confirm_status == "CONFIRMED":
        return f"{prefix}{pretty} [CONFIRMED]"
    return f"{prefix}{pretty}"


def scan_candle_patterns_for_chart(
    df: pd.DataFrame,
    *,
    max_markers: int = 40,
    tick_size: float = 0.05,
) -> list[dict[str, Any]]:
    """Return compact causal candlestick markers for Chart Inspector overlay (fast array path)."""
    if df.empty:
        return []
    closed = (
        df[df["is_closed"].astype(bool)].reset_index(drop=True)
        if "is_closed" in df.columns
        else df.reset_index(drop=True)
    )
    n = len(closed)
    if n == 0:
        return []
    opens = closed["open"].to_numpy(dtype=float).tolist()
    highs = closed["high"].to_numpy(dtype=float).tolist()
    lows = closed["low"].to_numpy(dtype=float).tolist()
    closes = closed["close"].to_numpy(dtype=float).tolist()
    atr_vals = (
        atr(closed, period=5).to_numpy(dtype=float).tolist()
        if n >= 5
        else [float("nan")] * n
    )
    open_times = closed["bar_open_time"].tolist()

    def _emit(i: int, match: CandlePatternMatch) -> dict[str, Any]:
        t_open = pd.Timestamp(open_times[i]).tz_convert("UTC")
        status: ConfirmStatus = "HIGH_BREAK_STOP" if match.needs_confirm else "CONFIRMED"
        lvl = (
            round_to_tick(match.pattern_high + tick_size, tick_size)
            if match.direction == "LONG"
            else round_to_tick(match.pattern_low - tick_size, tick_size)
        )
        return {
            "time": int(t_open.timestamp()),
            "bar_open_time_utc": t_open.isoformat(),
            "direction": match.direction,
            "tag": match.tag,
            "tier": match.tier,
            "grade": match.grade,
            "needs_confirm": match.needs_confirm,
            "confirm_status": status,
            "confirm_level": lvl if match.needs_confirm else None,
            "label": f"T{match.tier} {match.tag.replace('_', ' ')}",
        }

    markers: list[dict[str, Any]] = []
    start_idx = max(0, n - 180)
    for i in range(start_idx, n):
        c_r = highs[i] - lows[i]
        if c_r <= 0.0:
            continue
        av_raw = atr_vals[i]
        eff_atr = av_raw if np.isfinite(av_raw) and av_raw > 0.0 else c_r
        bull = _detect_bullish_from_arrays(opens, highs, lows, closes, i, eff_atr)
        bear = (
            _detect_bearish_from_arrays(opens, highs, lows, closes, i, eff_atr)
            if bull is None
            else None
        )
        match = bull or bear
        if match is not None:
            markers.append(_emit(i, match))
    return markers[-max_markers:]
