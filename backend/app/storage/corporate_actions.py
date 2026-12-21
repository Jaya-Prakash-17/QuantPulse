"""Corporate-action (stock split / bonus) discontinuity detector (BT-001, DATA-006).

Unadjusted exchange EOD files (e.g., NSE Bhavcopy) drop sharply overnight on
ex-split or ex-bonus dates (e.g., 2:1 -> ~50% drop, 5:1 -> ~80% drop). Rather
than silently guessing adjustment ratios, QuantPulse detects suspected events
and exposes explicit warnings so screener rankings and backtests never mistake
an unadjusted split for a real breakdown or inflated ATR move.

Single Responsibility: Pure, deterministic split/bonus discontinuity inspection.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True, slots=True)
class SplitDiscontinuityEvent:
    """One suspected unadjusted split/bonus overnight price jump."""

    bar_index: int
    bar_date_utc: str
    prev_close: float
    curr_close: float
    ratio: float  # prev_close / curr_close (e.g., ~2.0 for 2:1 split)
    bars_ago: int
    is_recent: bool


def detect_split_bonus_events(
    df: pd.DataFrame,
    *,
    jump_ratio_threshold: float = 1.35,
    recent_window_bars: int = 60,
) -> list[SplitDiscontinuityEvent]:
    """Detect sharp downward overnight close ratios indicative of unadjusted splits/bonuses.

    Normal Indian equity daily drops rarely exceed ~20% (circuit limit); a ratio
    ``prev_close / curr_close >= 1.35`` (~26%+ overnight drop) flags potential
    corporate actions (e.g., 3:2 bonus=1.5x, 2:1 split=2.0x, 5:1 split=5.0x).
    """
    if df.empty or len(df) < 2 or "close" not in df.columns:
        return []

    work = (
        df.sort_values("bar_open_time").reset_index(drop=True)
        if "bar_open_time" in df.columns
        else df.reset_index(drop=True)
    )
    closes = pd.to_numeric(work["close"], errors="coerce")
    total_bars = len(work)
    events: list[SplitDiscontinuityEvent] = []

    for i in range(1, total_bars):
        prev_c = float(closes.iloc[i - 1])
        curr_c = float(closes.iloc[i])
        if not (prev_c > 0 and curr_c > 0):
            continue
        ratio = prev_c / curr_c
        if ratio >= jump_ratio_threshold:
            bars_ago = (total_bars - 1) - i
            ts_val = (
                str(pd.Timestamp(work["bar_open_time"].iloc[i]).date())
                if "bar_open_time" in work.columns
                else str(i)
            )
            events.append(
                SplitDiscontinuityEvent(
                    bar_index=i,
                    bar_date_utc=ts_val,
                    prev_close=round(prev_c, 2),
                    curr_close=round(curr_c, 2),
                    ratio=round(ratio, 3),
                    bars_ago=bars_ago,
                    is_recent=(bars_ago < recent_window_bars),
                )
            )
    return events


def summarize_recent_corporate_action_warning(
    df: pd.DataFrame,
    *,
    recent_window_bars: int = 60,
    jump_ratio_threshold: float = 1.35,
) -> dict[str, object] | None:
    """Return a structured warning dict if an unadjusted split/bonus occurred recently."""
    events = detect_split_bonus_events(
        df,
        jump_ratio_threshold=jump_ratio_threshold,
        recent_window_bars=recent_window_bars,
    )
    recent = [ev for ev in events if ev.is_recent]
    if not recent:
        return None
    latest = recent[-1]
    return {
        "code": "UNADJUSTED_SPLIT_CHECK",
        "event_date_utc": latest.bar_date_utc,
        "prev_close": latest.prev_close,
        "curr_close": latest.curr_close,
        "ratio": latest.ratio,
        "bars_ago": latest.bars_ago,
        "message": (
            f"Possible unadjusted split/bonus on {latest.bar_date_utc} "
            f"(ratio ~{latest.ratio:.2f}x, {latest.bars_ago} bars ago). "
            "Verify EMA/ADX/ATR levels before acting."
        ),
    }
