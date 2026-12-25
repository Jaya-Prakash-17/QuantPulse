"""TradingView-exact strictly causal RSI(14) Divergence detector (V2.2a Pillar 3).

Matches TradingView's built-in Divergence Indicator rules with zero look-ahead:
- Wilder RSI(14) from `backend.app.indicators.technical.rsi`
- Pivot Low / Pivot High confirmed ONLY at ``pivot_idx + pivot_right``
- Pair distance enforced: ``range_lower <= (curr_pivot - prev_pivot) <= range_upper``
- Four types: ``REG_BULL``, ``REG_BEAR``, ``HID_BULL``, ``HID_BEAR``

Single Responsibility (`AGENT-013`): Pure deterministic divergence calculation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from backend.app.indicators.technical import rsi

DivType = Literal["REG_BULL", "REG_BEAR", "HID_BULL", "HID_BEAR"]
DivBadgeTag = Literal["BULL_DIV", "BEAR_DIV", "HID_BULL", "HID_BEAR", "NONE"]

_TYPE_TO_TAG: dict[DivType, DivBadgeTag] = {
    "REG_BULL": "BULL_DIV",
    "REG_BEAR": "BEAR_DIV",
    "HID_BULL": "HID_BULL",
    "HID_BEAR": "HID_BEAR",
}


@dataclass(frozen=True, slots=True)
class DivergenceEvent:
    """One strictly causal confirmed RSI divergence pivot pair."""

    div_type: DivType
    badge_tag: DivBadgeTag
    start_idx: int
    end_idx: int
    confirmed_idx: int
    start_time: int
    end_time: int
    confirmed_time: int
    start_rsi: float
    end_rsi: float
    start_price: float
    end_price: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "div_type": self.div_type,
            "badge_tag": self.badge_tag,
            "start_idx": self.start_idx,
            "end_idx": self.end_idx,
            "confirmed_idx": self.confirmed_idx,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "confirmed_time": self.confirmed_time,
            "start_rsi": round(self.start_rsi, 2),
            "end_rsi": round(self.end_rsi, 2),
            "start_price": round(self.start_price, 4),
            "end_price": round(self.end_price, 4),
        }


@dataclass(frozen=True, slots=True)
class DivergenceScanResult:
    """Causal RSI divergence output for Screener, Backtest, and Chart Inspector."""

    latest_tag: DivBadgeTag
    latest_event: DivergenceEvent | None
    events: tuple[DivergenceEvent, ...]


def _is_pivot_low(vals: NDArray[np.float64], idx: int, left: int, right: int) -> bool:
    v = vals[idx]
    if not np.isfinite(v):
        return False
    for j in range(idx - left, idx):
        if not np.isfinite(vals[j]) or v >= vals[j]:
            return False
    for j in range(idx + 1, idx + right + 1):
        if not np.isfinite(vals[j]) or v > vals[j]:
            return False
    return True


def _is_pivot_high(vals: NDArray[np.float64], idx: int, left: int, right: int) -> bool:
    v = vals[idx]
    if not np.isfinite(v):
        return False
    for j in range(idx - left, idx):
        if not np.isfinite(vals[j]) or v <= vals[j]:
            return False
    for j in range(idx + 1, idx + right + 1):
        if not np.isfinite(vals[j]) or v < vals[j]:
            return False
    return True


def detect_rsi_divergences(
    df: pd.DataFrame,
    *,
    rsi_period: int = 14,
    pivot_left: int = 5,
    pivot_right: int = 5,
    range_lower: int = 5,
    range_upper: int = 60,
    include_hidden: bool = True,
    active_lookback: int = 10,
    precomputed_rsi: pd.Series | None = None,
) -> DivergenceScanResult:
    """Compute strictly causal TradingView-exact RSI(14) divergences on closed bars."""
    if df.empty:
        return DivergenceScanResult(latest_tag="NONE", latest_event=None, events=())

    has_closed_col = "is_closed" in df.columns
    if has_closed_col:
        closed_mask = df["is_closed"].astype(bool).to_numpy()
        closed = df.loc[closed_mask].reset_index(drop=True)
    else:
        closed_mask = None
        closed = df.reset_index(drop=True)
    n = len(closed)
    min_needed = rsi_period + pivot_left + pivot_right + 1
    if n < min_needed:
        return DivergenceScanResult(latest_tag="NONE", latest_event=None, events=())

    if precomputed_rsi is not None and len(precomputed_rsi) == len(df):
        r_vals = (
            precomputed_rsi.loc[closed_mask].to_numpy(dtype=float)
            if closed_mask is not None
            else precomputed_rsi.to_numpy(dtype=float)
        )
    else:
        r_vals = rsi(closed["close"], period=rsi_period).to_numpy(dtype=float)
    lows = closed["low"].to_numpy(dtype=float)
    highs = closed["high"].to_numpy(dtype=float)
    times = (
        pd.to_datetime(closed["bar_open_time"], utc=True).astype("int64") // 10**9
    ).to_numpy(dtype=np.int64)

    events: list[DivergenceEvent] = []
    prev_low_p: int | None = None
    prev_high_p: int | None = None

    last_pivot = n - 1 - pivot_right
    for p in range(pivot_left, last_pivot + 1):
        conf_idx = p + pivot_right
        if _is_pivot_low(r_vals, p, pivot_left, pivot_right):
            if prev_low_p is not None:
                dist = p - prev_low_p
                if range_lower <= dist <= range_upper:
                    p_rsi_prev, p_rsi_curr = float(r_vals[prev_low_p]), float(r_vals[p])
                    p_px_prev, p_px_curr = float(lows[prev_low_p]), float(lows[p])
                    div_t: DivType | None = None
                    if p_px_curr < p_px_prev and p_rsi_curr > p_rsi_prev:
                        div_t = "REG_BULL"
                    elif (
                        include_hidden
                        and p_px_curr > p_px_prev
                        and p_rsi_curr < p_rsi_prev
                    ):
                        div_t = "HID_BULL"
                    if div_t is not None:
                        events.append(
                            DivergenceEvent(
                                div_type=div_t,
                                badge_tag=_TYPE_TO_TAG[div_t],
                                start_idx=prev_low_p,
                                end_idx=p,
                                confirmed_idx=conf_idx,
                                start_time=int(times[prev_low_p]),
                                end_time=int(times[p]),
                                confirmed_time=int(times[conf_idx]),
                                start_rsi=p_rsi_prev,
                                end_rsi=p_rsi_curr,
                                start_price=p_px_prev,
                                end_price=p_px_curr,
                            )
                        )
            prev_low_p = p

        if _is_pivot_high(r_vals, p, pivot_left, pivot_right):
            if prev_high_p is not None:
                dist = p - prev_high_p
                if range_lower <= dist <= range_upper:
                    h_rsi_prev, h_rsi_curr = float(r_vals[prev_high_p]), float(r_vals[p])
                    h_px_prev, h_px_curr = float(highs[prev_high_p]), float(highs[p])
                    div_t = None
                    if h_px_curr > h_px_prev and h_rsi_curr < h_rsi_prev:
                        div_t = "REG_BEAR"
                    elif (
                        include_hidden
                        and h_px_curr < h_px_prev
                        and h_rsi_curr > h_rsi_prev
                    ):
                        div_t = "HID_BEAR"
                    if div_t is not None:
                        events.append(
                            DivergenceEvent(
                                div_type=div_t,
                                badge_tag=_TYPE_TO_TAG[div_t],
                                start_idx=prev_high_p,
                                end_idx=p,
                                confirmed_idx=conf_idx,
                                start_time=int(times[prev_high_p]),
                                end_time=int(times[p]),
                                confirmed_time=int(times[conf_idx]),
                                start_rsi=h_rsi_prev,
                                end_rsi=h_rsi_curr,
                                start_price=h_px_prev,
                                end_price=h_px_curr,
                            )
                        )
            prev_high_p = p

    # Latest active divergence confirmed within last `active_lookback` closed bars
    active_cutoff = max(0, n - active_lookback)
    active_events = [e for e in events if e.confirmed_idx >= active_cutoff]
    latest_ev = active_events[-1] if active_events else None
    latest_tag: DivBadgeTag = latest_ev.badge_tag if latest_ev is not None else "NONE"
    return DivergenceScanResult(
        latest_tag=latest_tag,
        latest_event=latest_ev,
        events=tuple(events),
    )


def divergence_tags_by_bar(
    df: pd.DataFrame,
    *,
    rsi_period: int = 14,
    pivot_left: int = 5,
    pivot_right: int = 5,
    range_lower: int = 5,
    range_upper: int = 60,
    include_hidden: bool = True,
    active_lookback: int = 10,
) -> list[DivBadgeTag]:
    """Return causal active divergence badge per bar index for fast backtest replay."""
    n = len(df)
    tags: list[DivBadgeTag] = ["NONE"] * n
    if n == 0:
        return tags
    res = detect_rsi_divergences(
        df,
        rsi_period=rsi_period,
        pivot_left=pivot_left,
        pivot_right=pivot_right,
        range_lower=range_lower,
        range_upper=range_upper,
        include_hidden=include_hidden,
        active_lookback=active_lookback,
    )
    for ev in res.events:
        end_fill = min(n, ev.confirmed_idx + active_lookback)
        for i in range(ev.confirmed_idx, end_fill):
            tags[i] = ev.badge_tag
    return tags
