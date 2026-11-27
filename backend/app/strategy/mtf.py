"""Multi-timeframe bar alignment with zero look-ahead (STRAT-002, AGENT-012).

Enforces ``htf.bar_close_time <= exec_bar.bar_close_time`` and filters out
provisional live bars before higher-timeframe lookup.

Single Responsibility: Causal multi-timeframe alignment primitives.
"""

from __future__ import annotations

import pandas as pd


def filter_closed_htf_bars(
    htf_df: pd.DataFrame,
    *,
    as_of_close_time: pd.Timestamp,
) -> pd.DataFrame:
    """Return strictly closed HTF bars where ``bar_close_time <= as_of_close_time``."""
    if htf_df.empty:
        return htf_df.copy()

    close_ts = pd.to_datetime(htf_df["bar_close_time"], utc=True)
    ref_ts = pd.Timestamp(as_of_close_time)
    ref_ts = (
        ref_ts.tz_localize("UTC") if ref_ts.tzinfo is None else ref_ts.tz_convert("UTC")
    )

    mask = close_ts <= ref_ts
    if "is_closed" in htf_df.columns:
        mask = mask & htf_df["is_closed"].astype(bool)

    return htf_df.loc[mask].sort_values("bar_close_time").reset_index(drop=True)


def align_htf_to_exec(
    exec_df: pd.DataFrame,
    htf_df: pd.DataFrame,
    *,
    htf_columns: list[str],
    prefix: str = "htf_",
) -> pd.DataFrame:
    """Causally join pre-computed HTF columns onto execution bars (STRAT-002).

    Uses backward ``merge_asof`` on UTC ``bar_close_time`` so every execution bar
    at ``T`` sees only the latest closed HTF bar with ``htf.bar_close_time <= T``.
    """
    if exec_df.empty:
        return exec_df.copy()

    left = exec_df.copy()
    left["_exec_close_utc"] = pd.to_datetime(left["bar_close_time"], utc=True)
    left = left.sort_values("_exec_close_utc")

    right_src = htf_df.copy()
    if "is_closed" in right_src.columns:
        right_src = right_src[right_src["is_closed"].astype(bool)]

    if right_src.empty:
        for col in htf_columns:
            left[f"{prefix}{col}"] = float("nan")
        return left.drop(columns=["_exec_close_utc"])

    right_src["_htf_close_utc"] = pd.to_datetime(right_src["bar_close_time"], utc=True)
    right = (
        right_src[["_htf_close_utc", *htf_columns]]
        .rename(columns={col: f"{prefix}{col}" for col in htf_columns})
        .sort_values("_htf_close_utc")
    )

    merged = pd.merge_asof(
        left,
        right,
        left_on="_exec_close_utc",
        right_on="_htf_close_utc",
        direction="backward",
        allow_exact_matches=True,
    )
    return merged.drop(columns=["_exec_close_utc", "_htf_close_utc"])
