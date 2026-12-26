"""GFS Multi-Timeframe Strategies (V2.2b): Standard (RSI 40) & Advance (RSI 60).

Single Responsibility (`AGENT-013`):
Pure, deterministic, strictly causal ``1M (Grandfather) -> 1W (Father) -> 1D (Son)``
Wilder RSI(14) strategy helpers shared identically between ``BacktestEngine``
and the live ``Screener`` (zero look-ahead via ``searchsorted(..., side="right") - 1``).

- ``gfs_standard`` (**GFS Standard (RSI 40)**):
  Trend-aligned pullback into the RSI 40 support zone (LONG) / 60 resistance zone (SHORT).
- ``gfs_advance`` (**GFS Advance (RSI 60)**):
  High-momentum Daily RSI(14) breakout crossing above 60 (<=75) with Close > EMA(20)
  (mirrored below 40, >=25, Close < EMA(20) for SHORT).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from backend.app.indicators.technical import (
    atr,
    check_obv_divergence,
    ema,
    round_to_tick,
    rsi,
)
from backend.app.strategy.price_action import evaluate_price_action
from backend.app.strategy.sahil_5param import (
    SahilParams,
    compute_custom_trade_levels,
)

GfsStrategyKey = Literal["gfs_standard", "gfs_advance"]
GFS_STRATEGY_KEYS: frozenset[str] = frozenset({"gfs_standard", "gfs_advance"})

GFS_DEFAULT_PARAMS = SahilParams(
    sl_mode="daily_swing_low",
    swing_lookback=5,
    sl_buffer_atr=0.25,
    min_sl_pct=3.0,
    max_sl_pct=8.0,
    lot1_rr=2.0,
    candle_tier_filter="OFF",
    candle_confirm_mode="high_break_stop",
    runner_trail_mode="daily_swing_low",
    skip_last_15m_entries=False,
    skip_midday_chop=False,
    morning_only_entries=False,
    use_ranked_patterns=True,
    regime_gate_enabled=True,
    regime_gate_mode="ema_50_200",
    block_opposing_divergence=True,
)


@dataclass(frozen=True, slots=True)
class GfsArrays:
    """Precomputed strictly causal M/W/D RSI(14) + Daily EMA(20) arrays."""

    m_rsi14: NDArray[np.float64]
    w_rsi14: NDArray[np.float64]
    d_rsi14: NDArray[np.float64]
    d_ema20: NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class GfsBarEvaluation:
    """Shared deterministic outcome for one closed Daily bar."""

    matched: bool
    status: Literal["SIGNAL_FIRED", "WATCHING", "REJECTED"]
    block_key: str | None
    rejection_reason: str | None
    r2_trigger_tag: str
    price_action_tag: str
    pattern_tier: int
    confirm_status: str
    confirm_level: float | None
    pattern_high: float | None
    pattern_low: float | None
    entry_price: float | None
    stop_loss: float | None
    lot1_target: float | None
    obv_status: str
    monthly_rsi14: float | None
    weekly_rsi14: float | None
    daily_rsi14: float | None
    daily_ema20: float | None
    tf_score: int


def _causal_align_series(
    htf_closed: pd.DataFrame | None,
    htf_close_ns: NDArray[np.int64] | None,
    exec_close_ns: NDArray[np.int64],
    values: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Align HTF indicator values strictly where ``htf.bar_close_time <= exec.bar_close_time``."""
    e_len = len(exec_close_ns)
    out = np.full(e_len, np.nan, dtype=np.float64)
    if (
        htf_closed is None
        or htf_close_ns is None
        or htf_closed.empty
        or len(htf_close_ns) == 0
        or e_len == 0
        or len(values) == 0
    ):
        return out
    idx = np.searchsorted(htf_close_ns, exec_close_ns, side="right") - 1
    valid = idx >= 0
    out[valid] = values[idx[valid]]
    return out


def precompute_gfs_arrays(
    *,
    exec_daily_closed: pd.DataFrame,
    exec_close_ns: NDArray[np.int64],
    weekly_closed: pd.DataFrame | None,
    weekly_close_ns: NDArray[np.int64] | None,
    monthly_closed: pd.DataFrame | None,
    monthly_close_ns: NDArray[np.int64] | None,
) -> GfsArrays:
    """Precompute causal Monthly/Weekly/Daily Wilder RSI(14) and Daily EMA(20)."""
    d_len = len(exec_daily_closed)
    d_rsi14 = (
        rsi(exec_daily_closed["close"], 14).to_numpy(dtype=np.float64)
        if d_len >= 15
        else np.full(d_len, np.nan, dtype=np.float64)
    )
    d_ema20 = (
        ema(exec_daily_closed["close"], 20).to_numpy(dtype=np.float64)
        if d_len >= 20
        else np.full(d_len, np.nan, dtype=np.float64)
    )
    w_raw = (
        rsi(weekly_closed["close"], 14).to_numpy(dtype=np.float64)
        if weekly_closed is not None and len(weekly_closed) >= 15
        else np.empty(0, dtype=np.float64)
    )
    m_raw = (
        rsi(monthly_closed["close"], 14).to_numpy(dtype=np.float64)
        if monthly_closed is not None and len(monthly_closed) >= 15
        else np.empty(0, dtype=np.float64)
    )
    w_aligned = _causal_align_series(weekly_closed, weekly_close_ns, exec_close_ns, w_raw)
    m_aligned = _causal_align_series(monthly_closed, monthly_close_ns, exec_close_ns, m_raw)
    return GfsArrays(
        m_rsi14=m_aligned,
        w_rsi14=w_aligned,
        d_rsi14=d_rsi14,
        d_ema20=d_ema20,
    )


def evaluate_gfs_bar(
    *,
    strategy_key: str,
    direction: Literal["LONG", "SHORT"] | str,
    bar_idx: int,
    exec_daily_closed: pd.DataFrame,
    arrays: GfsArrays,
    atr5_val: float,
    tick_size: float,
    params: SahilParams,
    open_arr: NDArray[np.float64],
    high_arr: NDArray[np.float64],
    low_arr: NDArray[np.float64],
    close_arr: NDArray[np.float64],
    check_obv: bool = True,
) -> GfsBarEvaluation:
    """Evaluate one closed Daily bar against GFS Standard (RSI 40) or Advance (RSI 60)."""
    m_val = float(arrays.m_rsi14[bar_idx]) if bar_idx < len(arrays.m_rsi14) else float("nan")
    w_val = float(arrays.w_rsi14[bar_idx]) if bar_idx < len(arrays.w_rsi14) else float("nan")
    d_val = float(arrays.d_rsi14[bar_idx]) if bar_idx < len(arrays.d_rsi14) else float("nan")
    e20_val = float(arrays.d_ema20[bar_idx]) if bar_idx < len(arrays.d_ema20) else float("nan")

    m_out = round(m_val, 2) if np.isfinite(m_val) else None
    w_out = round(w_val, 2) if np.isfinite(w_val) else None
    d_out = round(d_val, 2) if np.isfinite(d_val) else None
    e20_out = round(e20_val, 2) if np.isfinite(e20_val) else None

    def _reject(
        status: Literal["WATCHING", "REJECTED"],
        block_key: str,
        reason: str,
        tf_score: int = 0,
        pa_tag: str = "NONE",
        obv_status: str = "SKIP",
    ) -> GfsBarEvaluation:
        return GfsBarEvaluation(
            matched=False,
            status=status,
            block_key=block_key,
            rejection_reason=reason,
            r2_trigger_tag="NONE",
            price_action_tag=pa_tag,
            pattern_tier=0,
            confirm_status="NONE",
            confirm_level=None,
            pattern_high=None,
            pattern_low=None,
            entry_price=None,
            stop_loss=None,
            lot1_target=None,
            obv_status=obv_status,
            monthly_rsi14=m_out,
            weekly_rsi14=w_out,
            daily_rsi14=d_out,
            daily_ema20=e20_out,
            tf_score=tf_score,
        )

    if (
        bar_idx < 2
        or not (np.isfinite(m_val) and np.isfinite(w_val) and np.isfinite(d_val))
        or not np.isfinite(atr5_val)
        or atr5_val <= 0.0
    ):
        return _reject("REJECTED", "missing_htf_data", "GFS_WARMUP_OR_MISSING_HTF")

    is_long = direction == "LONG"
    m_ok = m_val > 60.0 if is_long else m_val < 40.0
    w_ok = w_val > 60.0 if is_long else w_val < 40.0
    htf_score = int(m_ok) + int(w_ok)
    if not (m_ok and w_ok):
        reason = (
            "GFS_MONTHLY_RSI_FAIL"
            if not m_ok
            else "GFS_WEEKLY_RSI_FAIL"
        )
        return _reject("REJECTED", "trend_di_or_exhaustion", reason, tf_score=htf_score)

    d_prev = float(arrays.d_rsi14[bar_idx - 1])
    if not np.isfinite(d_prev):
        return _reject("REJECTED", "missing_htf_data", "GFS_WARMUP_DAILY_RSI", tf_score=htf_score)

    o_px = float(open_arr[bar_idx])
    h_px = float(high_arr[bar_idx])
    l_px = float(low_arr[bar_idx])
    c_px = float(close_arr[bar_idx])
    prev_h = float(high_arr[bar_idx - 1])
    prev_l = float(low_arr[bar_idx - 1])

    exec_win = exec_daily_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
    pa_tag = "NONE"
    pa_tier = 0
    r2_tag = "NONE"

    if strategy_key == "gfs_standard":
        win3 = arrays.d_rsi14[max(0, bar_idx - 2) : bar_idx + 1]
        win3_fin = win3[np.isfinite(win3)]
        if is_long:
            bounce_ok = (
                len(win3_fin) > 0
                and float(np.min(win3_fin)) <= 45.0
                and d_val > d_prev
                and d_val <= 55.0
            )
            direct_ok = False
            if d_val <= 42.0:
                pa = evaluate_price_action(
                    exec_win,
                    direction="LONG",
                    atr5_val=atr5_val,
                    candle_confirm_mode="high_break_stop",
                    tick_size=tick_size,
                    ranked_v22=True,
                )
                pa_tag = pa.tag
                pa_tier = int(pa.pattern_tier or 0)
                direct_ok = pa.pattern_tier in (1, 2) or (c_px > o_px and c_px > prev_h)
            if not (bounce_ok or direct_ok):
                return _reject(
                    "WATCHING",
                    "momentum_no_pullback",
                    "GFS_STD_WAIT_RSI40_ZONE",
                    tf_score=htf_score,
                    pa_tag=pa_tag,
                )
            r2_tag = "GFS_STD_RSI40_BOUNCE" if bounce_ok else "GFS_STD_RSI40_REVERSAL"
        else:
            bounce_ok = (
                len(win3_fin) > 0
                and float(np.max(win3_fin)) >= 55.0
                and d_val < d_prev
                and d_val >= 45.0
            )
            direct_ok = False
            if d_val >= 58.0:
                pa = evaluate_price_action(
                    exec_win,
                    direction="SHORT",
                    atr5_val=atr5_val,
                    candle_confirm_mode="high_break_stop",
                    tick_size=tick_size,
                    ranked_v22=True,
                )
                pa_tag = pa.tag
                pa_tier = int(pa.pattern_tier or 0)
                direct_ok = pa.pattern_tier in (1, 2) or (c_px < o_px and c_px < prev_l)
            if not (bounce_ok or direct_ok):
                return _reject(
                    "WATCHING",
                    "momentum_no_pullback",
                    "GFS_STD_WAIT_RSI60_ZONE",
                    tf_score=htf_score,
                    pa_tag=pa_tag,
                )
            r2_tag = "GFS_STD_RSI60_BOUNCE" if bounce_ok else "GFS_STD_RSI60_REVERSAL"
    else:
        # gfs_advance: High-momentum RSI(14) 60/40 breakout + EMA(20) filter
        if not np.isfinite(e20_val):
            return _reject("REJECTED", "missing_htf_data", "GFS_WARMUP_EMA20", tf_score=htf_score)
        if is_long:
            cross_ok = d_prev <= 60.0 < d_val <= 75.0 and c_px > o_px and c_px > e20_val
            if not cross_ok:
                reason = (
                    "GFS_ADV_OVEREXTENDED_GT_75"
                    if d_val > 75.0
                    else "GFS_ADV_WAIT_RSI60_CROSS"
                )
                return _reject("WATCHING", "momentum_no_pullback", reason, tf_score=htf_score)
            r2_tag = "GFS_ADV_RSI60_BREAKOUT"
        else:
            cross_ok = d_prev >= 40.0 > d_val >= 25.0 and c_px < o_px and c_px < e20_val
            if not cross_ok:
                reason = (
                    "GFS_ADV_OVEREXTENDED_LT_25"
                    if d_val < 25.0
                    else "GFS_ADV_WAIT_RSI40_CROSS"
                )
                return _reject("WATCHING", "momentum_no_pullback", reason, tf_score=htf_score)
            r2_tag = "GFS_ADV_RSI40_BREAKDOWN"

    # Optional price action label capture if not already evaluated
    if pa_tag == "NONE":
        pa = evaluate_price_action(
            exec_win,
            direction=direction,
            atr5_val=atr5_val,
            candle_confirm_mode="high_break_stop",
            tick_size=tick_size,
            ranked_v22=True,
        )
        pa_tag = pa.tag
        pa_tier = int(pa.pattern_tier or 0)

    obv_status = "PASS"
    if check_obv:
        obv_ok, obv_status = check_obv_divergence(exec_win, direction=direction)
        if not obv_ok:
            return _reject(
                "REJECTED",
                "obv_divergence",
                f"OBV_{obv_status}",
                tf_score=htf_score + 1,
                pa_tag=pa_tag,
                obv_status=obv_status,
            )

    # Next-bar HIGH_BREAK_STOP trigger (Signal High + 1 tick / Signal Low - 1 tick)
    confirm_level = round_to_tick(
        (h_px + tick_size) if is_long else (l_px - tick_size),
        tick_size,
    )
    entry_px, sl_px, tgt_px, lvl_err = compute_custom_trade_levels(
        exec_closed=exec_win,
        atr_val=atr5_val,
        direction=direction,
        tick_size=tick_size,
        lot1_rr=params.lot1_rr,
        sl_mode="daily_swing_low",
        swing_lookback=max(3, min(20, int(params.swing_lookback))),
        sl_buffer_atr=params.sl_buffer_atr,
        min_sl_pct=params.min_sl_pct,
        max_sl_pct=params.max_sl_pct,
        confirm_status="HIGH_BREAK_STOP",
        confirm_level=confirm_level,
        daily_closed=exec_daily_closed.iloc[: bar_idx + 1],
    )
    if lvl_err is not None or entry_px is None or sl_px is None or tgt_px is None:
        blk = (
            "sl_too_wide"
            if lvl_err == "SL_TOO_WIDE_EXCEEDS_MAX_PCT"
            else (
                "sl_too_tight"
                if lvl_err == "SL_TOO_TIGHT_BELOW_MIN_PCT"
                else "momentum_no_pullback"
            )
        )
        return _reject(
            "REJECTED",
            blk,
            lvl_err or "GFS_INVALID_LEVELS",
            tf_score=htf_score + 1,
            pa_tag=pa_tag,
            obv_status=obv_status,
        )

    return GfsBarEvaluation(
        matched=True,
        status="SIGNAL_FIRED",
        block_key=None,
        rejection_reason=None,
        r2_trigger_tag=r2_tag,
        price_action_tag=pa_tag,
        pattern_tier=pa_tier,
        confirm_status="HIGH_BREAK_STOP",
        confirm_level=confirm_level,
        pattern_high=h_px,
        pattern_low=l_px,
        entry_price=entry_px,
        stop_loss=sl_px,
        lot1_target=tgt_px,
        obv_status=obv_status,
        monthly_rsi14=m_out,
        weekly_rsi14=w_out,
        daily_rsi14=d_out,
        daily_ema20=e20_out,
        tf_score=3,
    )


def evaluate_gfs_latest(
    *,
    strategy_key: str,
    direction: Literal["LONG", "SHORT"] | str,
    daily_df: pd.DataFrame | None,
    weekly_df: pd.DataFrame | None,
    monthly_df: pd.DataFrame | None,
    tick_size: float = 0.05,
    params: SahilParams | None = None,
) -> GfsBarEvaluation:
    """Convenience entry point for Screener evaluating the latest closed Daily bar."""
    cfg = params or GFS_DEFAULT_PARAMS
    if daily_df is None or daily_df.empty:
        return GfsBarEvaluation(
            matched=False,
            status="REJECTED",
            block_key="missing_htf_data",
            rejection_reason="MISSING_DAILY_DATA",
            r2_trigger_tag="NONE",
            price_action_tag="NONE",
            pattern_tier=0,
            confirm_status="NONE",
            confirm_level=None,
            pattern_high=None,
            pattern_low=None,
            entry_price=None,
            stop_loss=None,
            lot1_target=None,
            obv_status="SKIP",
            monthly_rsi14=None,
            weekly_rsi14=None,
            daily_rsi14=None,
            daily_ema20=None,
            tf_score=0,
        )

    def _closed_sorted(df: pd.DataFrame | None) -> tuple[pd.DataFrame, NDArray[np.int64]]:
        if df is None or df.empty:
            return pd.DataFrame(), np.empty(0, dtype="int64")
        c_df = df[df["is_closed"].astype(bool)].copy() if "is_closed" in df.columns else df.copy()
        if c_df.empty:
            return c_df, np.empty(0, dtype="int64")
        c_df = c_df.sort_values("bar_close_time").reset_index(drop=True)
        ns = (
            pd.to_datetime(c_df["bar_close_time"], utc=True)
            .dt.as_unit("ns")
            .astype("int64")
            .to_numpy()
        )
        return c_df, ns

    d_closed, d_ns = _closed_sorted(daily_df)
    w_closed, w_ns = _closed_sorted(weekly_df)
    m_closed, m_ns = _closed_sorted(monthly_df)
    if d_closed.empty:
        return evaluate_gfs_latest(
            strategy_key=strategy_key,
            direction=direction,
            daily_df=None,
            weekly_df=weekly_df,
            monthly_df=monthly_df,
            tick_size=tick_size,
            params=cfg,
        )
    arrays = precompute_gfs_arrays(
        exec_daily_closed=d_closed,
        exec_close_ns=d_ns,
        weekly_closed=w_closed,
        weekly_close_ns=w_ns,
        monthly_closed=m_closed,
        monthly_close_ns=m_ns,
    )
    atr_s = (
        atr(d_closed, period=5)
        if len(d_closed) >= 5
        else pd.Series(np.nan, index=d_closed.index)
    )
    last_i = len(d_closed) - 1
    atr5_val = float(atr_s.iloc[last_i]) if not atr_s.empty else float("nan")
    return evaluate_gfs_bar(
        strategy_key=strategy_key,
        direction=direction,
        bar_idx=last_i,
        exec_daily_closed=d_closed,
        arrays=arrays,
        atr5_val=atr5_val,
        tick_size=tick_size,
        params=cfg,
        open_arr=d_closed["open"].to_numpy(dtype=np.float64),
        high_arr=d_closed["high"].to_numpy(dtype=np.float64),
        low_arr=d_closed["low"].to_numpy(dtype=np.float64),
        close_arr=d_closed["close"].to_numpy(dtype=np.float64),
    )
