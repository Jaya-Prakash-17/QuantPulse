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


def _compute_pivot_masks(
    vals: NDArray[np.float64], left: int, right: int
) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
    """Vectorized pivot-low / pivot-high masks matching `_is_pivot_low/high` exactly."""
    n = len(vals)
    low_mask = np.zeros(n, dtype=bool)
    high_mask = np.zeros(n, dtype=bool)
    if n < left + right + 1:
        return low_mask, high_mask

    start = left
    end = n - right
    center = vals[start:end]
    finite = np.isfinite(center)
    is_low = finite.copy()
    is_high = finite.copy()

    for offset in range(1, left + 1):
        nbr = vals[start - offset : end - offset]
        nbr_fin = np.isfinite(nbr)
        is_low &= nbr_fin & (center < nbr)
        is_high &= nbr_fin & (center > nbr)
    for offset in range(1, right + 1):
        nbr = vals[start + offset : end + offset]
        nbr_fin = np.isfinite(nbr)
        is_low &= nbr_fin & (center <= nbr)
        is_high &= nbr_fin & (center >= nbr)

    low_mask[start:end] = is_low
    high_mask[start:end] = is_high
    return low_mask, high_mask


_BULL_DIV_TAGS: frozenset[str] = frozenset({"BULL_DIV", "HID_BULL"})
_BEAR_DIV_TAGS: frozenset[str] = frozenset({"BEAR_DIV", "HID_BEAR"})

UniversalDivergenceSuggestion = Literal[
    "STRONG_CONFLUENCE_DUAL_TF",
    "CONFLUENCE_SINGLE_TF",
    "NEUTRAL",
    "CAUTION_OPPOSING_SINGLE_TF",
    "CAUTION_OPPOSING_DUAL_TF",
]


@dataclass(frozen=True, slots=True)
class UniversalDivergenceContext:
    """Unified dual-TF RSI(14) divergence priority & advisory metadata (V2.3)."""

    primary_tag: str
    htf_div: str
    ltf_div: str
    htf_label: str
    ltf_label: str
    is_opposing: bool
    divergence_priority: int
    divergence_suggestion: UniversalDivergenceSuggestion
    divergence_note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "primary_tag": self.primary_tag,
            "htf_div": self.htf_div,
            "ltf_div": self.ltf_div,
            "htf_label": self.htf_label,
            "ltf_label": self.ltf_label,
            "is_opposing": self.is_opposing,
            "divergence_priority": self.divergence_priority,
            "divergence_suggestion": self.divergence_suggestion,
            "divergence_note": self.divergence_note,
        }


def _div_sentiment_label(tag: str) -> str:
    if tag == "BULL_DIV":
        return "Bullish"
    if tag == "HID_BULL":
        return "Hidden Bullish"
    if tag == "BEAR_DIV":
        return "Bearish"
    if tag == "HID_BEAR":
        return "Hidden Bearish"
    return "None"


def classify_universal_divergence(
    *,
    direction: str,
    htf_div: str | None,
    ltf_div: str | None,
    htf_label: str = "1D",
    ltf_label: str = "1H",
) -> UniversalDivergenceContext:
    """Classify dual-TF RSI(14) divergence into priority (+2..-2) & advisory note.

    Strictly pure and advisory-only; callers decide whether to hard-block when
    ``is_opposing`` is True (e.g., ``params.block_opposing_divergence``).
    """
    h_tag = str(htf_div or "NONE")
    l_tag = str(ltf_div or "NONE")
    is_long = direction.upper() == "LONG"
    aligned = _BULL_DIV_TAGS if is_long else _BEAR_DIV_TAGS
    opposing = _BEAR_DIV_TAGS if is_long else _BULL_DIV_TAGS

    h_score = 1 if h_tag in aligned else (-1 if h_tag in opposing else 0)
    l_score = 1 if l_tag in aligned else (-1 if l_tag in opposing else 0)
    priority = h_score + l_score
    is_opposing = (h_score < 0) or (l_score < 0)

    # Prefer aligned > opposing, LTF > HTF for primary_tag
    if l_score > 0:
        primary_tag = l_tag
    elif h_score > 0:
        primary_tag = h_tag
    elif l_score < 0:
        primary_tag = l_tag
    elif h_score < 0:
        primary_tag = h_tag
    else:
        primary_tag = "NONE"

    suggestion: UniversalDivergenceSuggestion
    note: str
    if priority == 2:
        suggestion = "STRONG_CONFLUENCE_DUAL_TF"
        lbl = _div_sentiment_label(primary_tag)
        note = f"Aligned {lbl} RSI(14) Div on {htf_label} + {ltf_label} — Priority Boost (+2)"
    elif priority == 1:
        suggestion = "CONFLUENCE_SINGLE_TF"
        tf_hit = ltf_label if l_score > 0 else htf_label
        lbl = _div_sentiment_label(primary_tag)
        note = f"Aligned {lbl} RSI(14) Div on {tf_hit} — Priority Boost (+1)"
    elif priority == -2:
        suggestion = "CAUTION_OPPOSING_DUAL_TF"
        lbl = _div_sentiment_label(primary_tag)
        note = (
            f"Strong Caution: {lbl} RSI(14) Div on {htf_label} + {ltf_label} "
            "— Avoid/Tighten (-2)"
        )
    elif priority == -1:
        suggestion = "CAUTION_OPPOSING_SINGLE_TF"
        tf_hit = ltf_label if l_score < 0 else htf_label
        lbl = _div_sentiment_label(primary_tag)
        note = f"Caution: {lbl} RSI(14) Div on {tf_hit} — Wait/Tighten SL (-1)"
    elif h_score != 0 and l_score != 0:
        suggestion = "NEUTRAL"
        note = (
            f"Mixed RSI(14) Div ({htf_label}: {_div_sentiment_label(h_tag)}, "
            f"{ltf_label}: {_div_sentiment_label(l_tag)}) — Neutral (0)"
        )
    else:
        suggestion = "NEUTRAL"
        note = "No active RSI(14) divergence"

    return UniversalDivergenceContext(
        primary_tag=primary_tag,
        htf_div=h_tag,
        ltf_div=l_tag,
        htf_label=htf_label,
        ltf_label=ltf_label,
        is_opposing=is_opposing,
        divergence_priority=priority,
        divergence_suggestion=suggestion,
        divergence_note=note,
    )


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
        pd.to_datetime(closed["bar_open_time"], utc=True)
        .dt.as_unit("s")
        .astype("int64")
        .to_numpy(dtype=np.int64)
    )

    events: list[DivergenceEvent] = []
    prev_low_p: int | None = None
    prev_high_p: int | None = None

    low_mask, high_mask = _compute_pivot_masks(r_vals, pivot_left, pivot_right)
    low_pivots = np.nonzero(low_mask)[0]
    high_pivots = np.nonzero(high_mask)[0]
    tagged_events: list[tuple[int, int, DivergenceEvent]] = []

    for p_np in low_pivots:
        p = int(p_np)
        conf_idx = p + pivot_right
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
                    tagged_events.append(
                        (
                            conf_idx,
                            0,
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
                            ),
                        )
                    )
        prev_low_p = p

    for p_np in high_pivots:
        p = int(p_np)
        conf_idx = p + pivot_right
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
                    tagged_events.append(
                        (
                            conf_idx,
                            1,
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
                            ),
                        )
                    )
        prev_high_p = p

    tagged_events.sort(key=lambda item: (item[0], item[1]))
    events = [item[2] for item in tagged_events]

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
