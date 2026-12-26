"""Mathematical Look-Ahead Bias Invariance Suite (V2.2c.1).

Proves strict bar-close causality across BOTH ``sahil_5param`` (V2.1) and
``master_mtf_custom`` (V2.2a.2 with ``regime_gate_mode="ema_20_50_200"``,
``sl_mode="daily_swing_low"``, ``runner_trail_mode="daily_swing_low"``, and
``block_opposing_divergence=True``):

1. **Prefix Truncation:** Removing every ``1H``, ``1D``, and ``NIFTY 1D`` bar
   with ``bar_close_time > T_cut`` produces 1-to-1 bit-for-bit identical closed
   trades for every exit ``<= T_cut``.
2. **Future Price Mutation:** Multiplying OHLCV on all bars with
   ``bar_open_time > T_cut`` by ``5.0x`` leaves every closed trade exiting
   ``<= T_cut`` bit-for-bit unchanged.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.backtest.engine import BacktestEngine, SimulatedBacktestTrade
from backend.app.strategy.gfs_strategy import GFS_DEFAULT_PARAMS
from backend.app.strategy.regime_gate import precompute_regime_arrays
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    SahilParams,
    StyleProfile,
)

_PARITY_FIELDS: tuple[str, ...] = (
    "direction",
    "signal_time_utc",
    "entry_time_utc",
    "exit_time_utc",
    "entry_price",
    "initial_sl",
    "lot1_target",
    "exit_reason",
    "gross_pnl",
    "total_charges",
    "net_pnl",
    "candle_pattern",
    "rsi_div_tag",
    "divergence_priority",
)

_CUSTOM_PARAMS = replace(
    MASTER_CUSTOM_DEFAULT_PARAMS,
    regime_gate_enabled=True,
    regime_gate_mode="ema_20_50_200",
    sl_mode="daily_swing_low",
    runner_trail_mode="daily_swing_low",
    block_opposing_divergence=True,
    candle_tier_filter="TIER_1_2",
    min_sl_pct=1.5,
    max_sl_pct=8.0,
)


def _generate_synthetic_mtf_dataset() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Build deterministic ~420 trading days of NSE 1H + 1D + NIFTY 1D bars.

    Crafts recurring strong uptrends (ADX > 30, +DI > 30, -DI < 15) punctuated
    by sharp 2-day pullbacks (RSI(5) < 30) ending with a clean Tier-1 Hammer
    reversal, followed by multi-day breakouts and pullbacks so both
    ``sahil_5param`` and ``master_mtf_custom`` emit and close multiple trades
    before and after the midpoint cutoff.
    """
    start_day = date(2024, 1, 1)
    trading_days: list[date] = []
    cur = start_day
    while len(trading_days) < 420:
        if cur.weekday() < 5:
            trading_days.append(cur)
        cur += timedelta(days=1)

    nifty_rows: list[dict[str, Any]] = []
    nifty_px = 18000.0
    for idx, dt_d in enumerate(trading_days):
        drift = 26.0 + 4.0 * np.sin(idx / 9.0)
        op = nifty_px
        cl = op + drift
        hi = max(op, cl) + 18.0
        lo = min(op, cl) - 14.0
        open_utc = datetime(dt_d.year, dt_d.month, dt_d.day, 3, 45, tzinfo=UTC)
        close_utc = datetime(dt_d.year, dt_d.month, dt_d.day, 10, 0, tzinfo=UTC)
        nifty_rows.append(
            {
                "bar_open_time": open_utc,
                "bar_close_time": close_utc,
                "open": round(op, 2),
                "high": round(hi, 2),
                "low": round(lo, 2),
                "close": round(cl, 2),
                "volume": 1_000_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        nifty_px = cl

    # Repeating 45-day bull-wave cycle:
    # days 0..24: steady trend up (+1.0% / day -> ADX > 30, +DI > 30, -DI < 15)
    # days 25..26: sharp pullback (-1.8% / day -> RSI(5) < 28)
    # day 27: Tier-1 Hammer reversal day (long lower wick, strong close)
    # days 28..37: continuation rally (+1.6% / day -> hits Lot 1 target)
    # days 38..44: deeper swing pullback (-1.7% / day -> stops out Lot 2 runner)
    hourly_rows: list[dict[str, Any]] = []
    daily_rows: list[dict[str, Any]] = []
    px = 500.0
    hour_offsets = [
        (3, 45, 4, 45),
        (4, 45, 5, 45),
        (5, 45, 6, 45),
        (6, 45, 7, 45),
        (7, 45, 8, 45),
        (8, 45, 9, 45),
        (9, 45, 10, 0),
    ]

    for idx, dt_d in enumerate(trading_days):
        cycle = idx // 45
        phase = idx % 45
        d_bars: list[dict[str, Any]] = []
        if phase <= 24:
            # Accelerating realistic uptrend with mild every-4-day dip (avoids flat RSI BEAR_DIV)
            is_dip = phase % 4 == 3
            pct_day = -0.0040 if is_dip else (0.0060 + 0.00035 * phase + 0.0004 * (cycle % 4))
            for h_idx, (oh, om, ch, cm) in enumerate(hour_offsets):
                op = px
                step = pct_day / len(hour_offsets)
                cl = op * (1.0 + step)
                hi = max(op, cl) * 1.003
                lo = min(op, cl) * 0.997
                d_bars.append(
                    _bar(dt_d, oh, om, ch, cm, op, hi, lo, cl, 10_000.0 + h_idx * 300.0)
                )
                px = cl
        elif phase in (25, 26):
            # Mild low-volume 2-day pullback keeps Daily -DI < 20 & avoids bearish OBV div
            step_mult = 0.9980 if phase == 25 else 0.9990
            for h_idx, (oh, om, ch, cm) in enumerate(hour_offsets):
                op = px
                cl = op * step_mult
                hi = op * 1.0006
                lo = cl * 0.9990
                d_bars.append(
                    _bar(dt_d, oh, om, ch, cm, op, hi, lo, cl, 5_000.0 + h_idx * 200.0)
                )
                px = cl
        elif phase == 27:
            # Small dip then Tier-1 Bullish reversal on high accumulation volume
            for h_idx, (oh, om, ch, cm) in enumerate(hour_offsets):
                op = px
                if h_idx == 0:
                    cl = op * 0.9910
                    hi = op * 1.0005
                    lo = cl * 0.9988
                elif h_idx == 1:
                    # Textbook Tier-1 Hammer: small bullish body near high, lower wick > 3x body
                    body = op * 0.004
                    cl = op + body
                    hi = cl + op * 0.0005
                    lo = op - op * 0.015
                elif h_idx == 2:
                    # Follow-through bar breaks above Hammer high without breaching Hammer low
                    cl = op * 1.008
                    hi = cl * 1.003
                    lo = op * 0.999
                else:
                    cl = op * 1.005
                    hi = cl * 1.002
                    lo = op * 0.999
                d_bars.append(_bar(dt_d, oh, om, ch, cm, op, hi, lo, cl, 350_000.0))
                px = cl
        elif 28 <= phase <= 37:
            # Multi-day rally carrying cleanly through Lot 1 target (1.5R / 2.0R)
            for _h_idx, (oh, om, ch, cm) in enumerate(hour_offsets):
                op = px
                cl = op * (1.004 + 0.0004 * (cycle % 3))
                hi = cl * 1.002
                lo = op * 0.9985
                d_bars.append(_bar(dt_d, oh, om, ch, cm, op, hi, lo, cl, 48_000.0))
                px = cl
        else:
            # Deeper pullback stopping out Lot 2 runner so trades close cleanly
            for _h_idx, (oh, om, ch, cm) in enumerate(hour_offsets):
                op = px
                cl = op * 0.9955
                hi = op * 1.001
                lo = cl * 0.998
                d_bars.append(_bar(dt_d, oh, om, ch, cm, op, hi, lo, cl, 22_000.0))
                px = cl

        hourly_rows.extend(d_bars)
        daily_rows.append(
            {
                "bar_open_time": d_bars[0]["bar_open_time"],
                "bar_close_time": d_bars[-1]["bar_close_time"],
                "open": d_bars[0]["open"],
                "high": round(max(b["high"] for b in d_bars), 2),
                "low": round(min(b["low"] for b in d_bars), 2),
                "close": d_bars[-1]["close"],
                "volume": float(sum(b["volume"] for b in d_bars)),
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )

    return pd.DataFrame(hourly_rows), pd.DataFrame(daily_rows), pd.DataFrame(nifty_rows)


def _bar(
    dt_d: date,
    oh: int,
    om: int,
    ch: int,
    cm: int,
    op: float,
    hi: float,
    lo: float,
    cl: float,
    vol: float,
) -> dict[str, Any]:
    return {
        "bar_open_time": datetime(dt_d.year, dt_d.month, dt_d.day, oh, om, tzinfo=UTC),
        "bar_close_time": datetime(dt_d.year, dt_d.month, dt_d.day, ch, cm, tzinfo=UTC),
        "open": round(op, 2),
        "high": round(hi, 2),
        "low": round(lo, 2),
        "close": round(cl, 2),
        "volume": vol,
        "oi": 0.0,
        "is_closed": True,
        "source": "SYNTHETIC",
    }


def _truncate_at(df: pd.DataFrame, cutoff: pd.Timestamp) -> pd.DataFrame:
    ts = pd.to_datetime(df["bar_close_time"], utc=True)
    return df.loc[ts <= cutoff].reset_index(drop=True)


def _mutate_future(df: pd.DataFrame, cutoff: pd.Timestamp, factor: float = 5.0) -> pd.DataFrame:
    out = df.copy()
    mask = pd.to_datetime(out["bar_open_time"], utc=True) > cutoff
    for col in ("open", "high", "low", "close", "volume"):
        out.loc[mask, col] = out.loc[mask, col] * factor
    return out


def _run_swing(
    strategy_key: str,
    params: SahilParams,
    exec_1h: pd.DataFrame,
    daily_1d: pd.DataFrame,
    nifty_1d: pd.DataFrame,
) -> list[SimulatedBacktestTrade]:
    eng = BacktestEngine()
    regime_arr = (
        precompute_regime_arrays(nifty_1d)
        if strategy_key == "master_mtf_custom"
        else None
    )
    rep = eng.run(
        symbol="SYNTH",
        segment="CASH",
        exchange="NSE",
        strategy_key=strategy_key,
        style=StyleProfile.SWING_CORE,
        trend_df=daily_1d,
        momentum_df=exec_1h,
        exec_df=exec_1h,
        initial_capital=1_000_000.0,
        lot_size=1,
        directions=("LONG",),
        run_mc=False,
        start_date=date(2024, 1, 1),
        sahil_params=params,
        daily_df=daily_1d,
        nifty_regime_arrays=regime_arr,
    )
    return rep.list_of_trades


def _assert_trades_match_bit_for_bit(
    full_trades: list[SimulatedBacktestTrade],
    cmp_trades: list[SimulatedBacktestTrade],
    cutoff: pd.Timestamp,
) -> None:
    expected = [
        t for t in full_trades if pd.Timestamp(t.exit_time_utc) <= cutoff
    ]
    actual = [
        t for t in cmp_trades if pd.Timestamp(t.exit_time_utc) <= cutoff
    ]
    assert len(expected) >= 2, f"Expected >=2 closed trades <= T_cut, got {len(expected)}"
    assert len(actual) == len(expected), (
        f"Trade count diverged at cutoff {cutoff}: expected {len(expected)}, got {len(actual)}"
    )
    for exp_t, act_t in zip(expected, actual, strict=True):
        for fld in _PARITY_FIELDS:
            assert getattr(act_t, fld) == getattr(exp_t, fld), (
                f"Look-ahead mismatch on field '{fld}': "
                f"full={getattr(exp_t, fld)!r} vs cmp={getattr(act_t, fld)!r}"
            )


@pytest.mark.parametrize(
    ("strategy_key", "params"),
    [
        ("sahil_5param", SahilParams()),
        ("master_mtf_custom", _CUSTOM_PARAMS),
    ],
)
def test_prefix_truncation_zero_lookahead_invariance(
    strategy_key: str, params: SahilParams
) -> None:
    exec_1h, daily_1d, nifty_1d = _generate_synthetic_mtf_dataset()
    full_trades = _run_swing(strategy_key, params, exec_1h, daily_1d, nifty_1d)
    assert len(full_trades) >= 3, (
        f"{strategy_key}: synthetic dataset must produce >=3 trades (got {len(full_trades)})"
    )
    # Cut cleanly after the 2nd closed trade exits (before subsequent trades exist)
    t_cut = pd.Timestamp(full_trades[1].exit_time_utc)
    if t_cut.tzinfo is None:
        t_cut = t_cut.tz_localize("UTC")

    trunc_1h = _truncate_at(exec_1h, t_cut)
    trunc_1d = _truncate_at(daily_1d, t_cut)
    trunc_nifty = _truncate_at(nifty_1d, t_cut)
    trunc_trades = _run_swing(strategy_key, params, trunc_1h, trunc_1d, trunc_nifty)

    _assert_trades_match_bit_for_bit(full_trades, trunc_trades, t_cut)


@pytest.mark.parametrize(
    ("strategy_key", "params"),
    [
        ("sahil_5param", SahilParams()),
        ("master_mtf_custom", _CUSTOM_PARAMS),
    ],
)
def test_future_price_mutation_5x_zero_lookahead_invariance(
    strategy_key: str, params: SahilParams
) -> None:
    exec_1h, daily_1d, nifty_1d = _generate_synthetic_mtf_dataset()
    full_trades = _run_swing(strategy_key, params, exec_1h, daily_1d, nifty_1d)
    assert len(full_trades) >= 3, (
        f"{strategy_key}: synthetic dataset must produce >=3 trades (got {len(full_trades)})"
    )
    t_cut = pd.Timestamp(full_trades[1].exit_time_utc)
    if t_cut.tzinfo is None:
        t_cut = t_cut.tz_localize("UTC")

    mut_1h = _mutate_future(exec_1h, t_cut, factor=5.0)
    mut_1d = _mutate_future(daily_1d, t_cut, factor=5.0)
    mut_nifty = _mutate_future(nifty_1d, t_cut, factor=5.0)
    mut_trades = _run_swing(strategy_key, params, mut_1h, mut_1d, mut_nifty)

    _assert_trades_match_bit_for_bit(full_trades, mut_trades, t_cut)


def _resample_htf(daily_df: pd.DataFrame, rule: str) -> pd.DataFrame:
    work = daily_df.copy()
    work["idx"] = pd.to_datetime(work["bar_open_time"], utc=True)
    work = work.set_index("idx")
    agg = work.resample(rule).agg(
        bar_open_time=("bar_open_time", "first"),
        bar_close_time=("bar_close_time", "last"),
        open=("open", "first"),
        high=("high", "max"),
        low=("low", "min"),
        close=("close", "last"),
        volume=("volume", "sum"),
    )
    agg = agg.dropna(subset=["open", "close"]).reset_index(drop=True)
    agg["oi"] = 0.0
    agg["is_closed"] = True
    agg["source"] = "SYNTHETIC"
    return agg


def _generate_gfs_daily_dataset() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Generate ~780 trading days (~36 months) of 1D + 1W + 1M + NIFTY 1D bars.

    Maintains strong structural uptrend (1M/1W RSI(14) > 60) with recurring
    7-day RSI-40 pullbacks and strong RSI-60 momentum breakout thrusts so both
    ``gfs_standard`` and ``gfs_advance`` emit and close >=3 trades.
    """
    start_day = date(2022, 1, 3)
    trading_days: list[date] = []
    cur = start_day
    while len(trading_days) < 780:
        if cur.weekday() < 5:
            trading_days.append(cur)
        cur += timedelta(days=1)

    nifty_rows: list[dict[str, Any]] = []
    d_rows: list[dict[str, Any]] = []
    nifty_px = 15_000.0
    px = 200.0
    for idx, dt_d in enumerate(trading_days):
        nifty_op = nifty_px
        nifty_cl = nifty_op * 1.0012
        nifty_rows.append(
            {
                "bar_open_time": datetime(dt_d.year, dt_d.month, dt_d.day, 3, 45, tzinfo=UTC),
                "bar_close_time": datetime(dt_d.year, dt_d.month, dt_d.day, 10, 0, tzinfo=UTC),
                "open": round(nifty_op, 2),
                "high": round(max(nifty_op, nifty_cl) * 1.004, 2),
                "low": round(min(nifty_op, nifty_cl) * 0.996, 2),
                "close": round(nifty_cl, 2),
                "volume": 1_000_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        nifty_px = nifty_cl

        phase = idx % 38
        if idx < 380:
            # Strong bull warmup so 1M & 1W Wilder RSI(14) climb cleanly > 65
            pct = 0.0085 if idx % 3 != 0 else -0.0020
            vol = 40_000.0 if pct > 0 else 20_000.0
        elif phase < 8:
            # Crisp pullback phase driving Daily RSI(14) cleanly down near 38..44
            pct = -0.0075 if phase < 6 else -0.0045
            vol = 12_000.0
        elif phase < 30:
            # Strong thrust bouncing off 40-zone and crossing cleanly above 60
            pct = 0.0155 if phase < 18 else 0.0120
            vol = 180_000.0
        else:
            # Controlled swing dip to stop out Lot 2 runner while keeping 1M/1W RSI > 65
            pct = -0.0095
            vol = 15_000.0

        op = px
        cl = op * (1.0 + pct)
        hi = max(op, cl) * (1.005 if pct > 0 else 1.002)
        lo = min(op, cl) * (0.995 if pct > 0 else 0.992)
        d_rows.append(
            {
                "bar_open_time": datetime(dt_d.year, dt_d.month, dt_d.day, 3, 45, tzinfo=UTC),
                "bar_close_time": datetime(dt_d.year, dt_d.month, dt_d.day, 10, 0, tzinfo=UTC),
                "open": round(op, 2),
                "high": round(hi, 2),
                "low": round(lo, 2),
                "close": round(cl, 2),
                "volume": vol,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        px = cl

    daily_df = pd.DataFrame(d_rows)
    weekly_df = _resample_htf(daily_df, "W-FRI")
    monthly_df = _resample_htf(daily_df, "ME")
    nifty_df = pd.DataFrame(nifty_rows)
    return daily_df, weekly_df, monthly_df, nifty_df


def _run_gfs(
    strategy_key: str,
    daily_df: pd.DataFrame,
    weekly_df: pd.DataFrame,
    monthly_df: pd.DataFrame,
    nifty_df: pd.DataFrame,
) -> list[SimulatedBacktestTrade]:
    eng = BacktestEngine()
    rep = eng.run(
        symbol="SYNTHGFS",
        segment="CASH",
        exchange="NSE",
        strategy_key=strategy_key,
        style=StyleProfile.POSITIONAL,
        trend_df=daily_df,
        momentum_df=daily_df,
        exec_df=daily_df,
        initial_capital=1_000_000.0,
        lot_size=1,
        directions=("LONG",),
        run_mc=False,
        start_date=date(2022, 1, 3),
        sahil_params=GFS_DEFAULT_PARAMS,
        daily_df=daily_df,
        weekly_df=weekly_df,
        monthly_df=monthly_df,
        nifty_regime_arrays=precompute_regime_arrays(nifty_df),
    )
    return rep.list_of_trades


@pytest.mark.parametrize("strategy_key", ["gfs_standard", "gfs_advance"])
def test_gfs_prefix_truncation_zero_lookahead_invariance(strategy_key: str) -> None:
    daily_df, weekly_df, monthly_df, nifty_df = _generate_gfs_daily_dataset()
    full_trades = _run_gfs(strategy_key, daily_df, weekly_df, monthly_df, nifty_df)
    assert len(full_trades) >= 3, (
        f"{strategy_key}: synthetic dataset must produce >=3 trades (got {len(full_trades)})"
    )
    t_cut = pd.Timestamp(full_trades[1].exit_time_utc)
    if t_cut.tzinfo is None:
        t_cut = t_cut.tz_localize("UTC")

    trunc_trades = _run_gfs(
        strategy_key,
        _truncate_at(daily_df, t_cut),
        _truncate_at(weekly_df, t_cut),
        _truncate_at(monthly_df, t_cut),
        _truncate_at(nifty_df, t_cut),
    )
    _assert_trades_match_bit_for_bit(full_trades, trunc_trades, t_cut)


@pytest.mark.parametrize("strategy_key", ["gfs_standard", "gfs_advance"])
def test_gfs_future_price_mutation_5x_zero_lookahead_invariance(strategy_key: str) -> None:
    daily_df, weekly_df, monthly_df, nifty_df = _generate_gfs_daily_dataset()
    full_trades = _run_gfs(strategy_key, daily_df, weekly_df, monthly_df, nifty_df)
    assert len(full_trades) >= 3, (
        f"{strategy_key}: synthetic dataset must produce >=3 trades (got {len(full_trades)})"
    )
    t_cut = pd.Timestamp(full_trades[1].exit_time_utc)
    if t_cut.tzinfo is None:
        t_cut = t_cut.tz_localize("UTC")

    mut_trades = _run_gfs(
        strategy_key,
        _mutate_future(daily_df, t_cut, factor=5.0),
        _mutate_future(weekly_df, t_cut, factor=5.0),
        _mutate_future(monthly_df, t_cut, factor=5.0),
        _mutate_future(nifty_df, t_cut, factor=5.0),
    )
    _assert_trades_match_bit_for_bit(full_trades, mut_trades, t_cut)
