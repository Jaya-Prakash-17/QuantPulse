"""Regression tests for V2.9.3 secondary scanner regime & divergence parity."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from backend.app.backtest.engine import BacktestEngine
from backend.app.strategy.regime_gate import precompute_regime_arrays
from backend.app.strategy.sahil_5param import SahilParams, StyleProfile


def _make_scanner_dataset(*, bear_nifty: bool) -> tuple[pd.DataFrame, pd.DataFrame]:
    days: list[date] = []
    cur = date(2023, 1, 2)
    while len(days) < 320:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)

    nifty_rows: list[dict[str, Any]] = []
    stock_rows: list[dict[str, Any]] = []
    n_px = 20000.0
    s_px = 500.0
    for i, d in enumerate(days):
        n_step = -15.0 if bear_nifty else 18.0
        n_op = n_px
        n_cl = max(1000.0, n_op + n_step)
        s_op = s_px
        drift = 2.5 + 1.5 * np.sin(i / 6.0)
        if i % 40 in (24, 25, 26, 27, 28, 29):
            drift = -8.0
        elif i % 28 in (12, 13):
            drift = -4.0
        s_cl = max(50.0, s_op + drift)
        s_hi = max(s_op, s_cl) + 2.5
        s_lo = min(s_op, s_cl) - 2.5
        o_utc = datetime(d.year, d.month, d.day, 3, 45, tzinfo=UTC)
        c_utc = datetime(d.year, d.month, d.day, 10, 0, tzinfo=UTC)
        nifty_rows.append(
            {
                "bar_open_time": o_utc,
                "bar_close_time": c_utc,
                "open": n_op,
                "high": max(n_op, n_cl) + 20.0,
                "low": min(n_op, n_cl) - 20.0,
                "close": n_cl,
                "volume": 1_000_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        stock_rows.append(
            {
                "bar_open_time": o_utc,
                "bar_close_time": c_utc,
                "open": s_op,
                "high": s_hi,
                "low": s_lo,
                "close": s_cl,
                "volume": 200_000.0 + (i % 7) * 10_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        n_px = n_cl
        s_px = s_cl
    return pd.DataFrame(stock_rows), pd.DataFrame(nifty_rows)


def test_secondary_scanner_regime_gate_blocks_longs_in_bear_nifty() -> None:
    stock_df, bear_nifty_df = _make_scanner_dataset(bear_nifty=True)
    nifty_arr = precompute_regime_arrays(bear_nifty_df)
    eng = BacktestEngine()

    off_rep = eng.run(
        symbol="TESTSYM",
        segment="CASH",
        exchange="NSE",
        strategy_key="mod_bb_pullback",
        style=StyleProfile.POSITIONAL,
        trend_df=stock_df,
        momentum_df=stock_df,
        exec_df=stock_df,
        daily_df=stock_df,
        initial_capital=1_000_000.0,
        lot_size=1,
        directions=("LONG",),
        sahil_params=SahilParams(
            regime_gate_enabled=False,
            regime_gate_mode="off",
            block_opposing_divergence=False,
        ),
        nifty_regime_arrays=nifty_arr,
        run_mc=False,
    )
    assert len(off_rep.list_of_trades) > 0
    assert off_rep.properties["diagnostic"]["regime_gate_blocked"] == 0

    gated_rep = eng.run(
        symbol="TESTSYM",
        segment="CASH",
        exchange="NSE",
        strategy_key="mod_bb_pullback",
        style=StyleProfile.POSITIONAL,
        trend_df=stock_df,
        momentum_df=stock_df,
        exec_df=stock_df,
        daily_df=stock_df,
        initial_capital=1_000_000.0,
        lot_size=1,
        directions=("LONG",),
        sahil_params=SahilParams(
            regime_gate_enabled=True,
            regime_gate_mode="ema_50_200",
            block_opposing_divergence=False,
        ),
        nifty_regime_arrays=nifty_arr,
        run_mc=False,
    )
    assert gated_rep.properties["diagnostic"]["regime_gate_blocked"] > 0
    assert len(gated_rep.list_of_trades) < len(off_rep.list_of_trades)


def _make_opposing_divergence_dataset() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Engineer periodic REG_BEAR RSI(14) divergence waves alongside mod_bb_pullback entries."""
    days: list[date] = []
    cur = date(2023, 1, 2)
    while len(days) < 360:
        if cur.weekday() < 5:
            days.append(cur)
        cur += timedelta(days=1)

    nifty_rows: list[dict[str, Any]] = []
    stock_rows: list[dict[str, Any]] = []
    n_px = 20000.0
    s_px = 500.0
    for i, d in enumerate(days):
        n_op = n_px
        n_cl = n_op + 15.0
        phase = i % 45
        if phase < 8:
            step = 10.0  # Strong impulse -> high RSI peak A
        elif phase < 14:
            step = -4.0  # Pullback
        elif phase < 22:
            step = 4.6  # Higher high price, weaker momentum -> peak B (REG_BEAR)
        elif phase < 29:
            step = -2.2  # Shallow pullback near 20 SMA while REG_BEAR confirms
        elif phase < 36:
            step = -1.8  # Deeper pullback to close trade
        else:
            step = 3.2  # Recovery for next ATH cycle
        s_op = s_px
        s_cl = max(50.0, s_op + step)
        o_utc = datetime(d.year, d.month, d.day, 3, 45, tzinfo=UTC)
        c_utc = datetime(d.year, d.month, d.day, 10, 0, tzinfo=UTC)
        nifty_rows.append(
            {
                "bar_open_time": o_utc,
                "bar_close_time": c_utc,
                "open": n_op,
                "high": n_cl + 20.0,
                "low": n_op - 20.0,
                "close": n_cl,
                "volume": 1_000_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        stock_rows.append(
            {
                "bar_open_time": o_utc,
                "bar_close_time": c_utc,
                "open": s_op,
                "high": max(s_op, s_cl) + 1.5,
                "low": min(s_op, s_cl) - 1.5,
                "close": s_cl,
                "volume": 200_000.0 + (i % 7) * 10_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        n_px = n_cl
        s_px = s_cl
    return pd.DataFrame(stock_rows), pd.DataFrame(nifty_rows)


def test_secondary_scanner_blocks_opposing_divergence_and_emits_div_metadata() -> None:
    stock_df, bull_nifty_df = _make_opposing_divergence_dataset()
    nifty_arr = precompute_regime_arrays(bull_nifty_df)
    eng = BacktestEngine()

    ungated = eng.run(
        symbol="TESTSYM",
        segment="CASH",
        exchange="NSE",
        strategy_key="mod_bb_pullback",
        style=StyleProfile.POSITIONAL,
        trend_df=stock_df,
        momentum_df=stock_df,
        exec_df=stock_df,
        daily_df=stock_df,
        initial_capital=1_000_000.0,
        lot_size=1,
        directions=("LONG",),
        sahil_params=SahilParams(
            regime_gate_enabled=False,
            regime_gate_mode="off",
            block_opposing_divergence=False,
        ),
        nifty_regime_arrays=nifty_arr,
        run_mc=False,
    )
    assert len(ungated.list_of_trades) > 0
    assert all(t.divergence_suggestion != "" for t in ungated.list_of_trades)
    assert any("OPPOSING" in t.divergence_suggestion.upper() for t in ungated.list_of_trades)

    div_gated = eng.run(
        symbol="TESTSYM",
        segment="CASH",
        exchange="NSE",
        strategy_key="mod_bb_pullback",
        style=StyleProfile.POSITIONAL,
        trend_df=stock_df,
        momentum_df=stock_df,
        exec_df=stock_df,
        daily_df=stock_df,
        initial_capital=1_000_000.0,
        lot_size=1,
        directions=("LONG",),
        sahil_params=SahilParams(
            regime_gate_enabled=False,
            regime_gate_mode="off",
            block_opposing_divergence=True,
        ),
        nifty_regime_arrays=nifty_arr,
        run_mc=False,
    )
    # No trade carrying an opposing divergence suggestion may slip through when gated
    for t in div_gated.list_of_trades:
        assert "OPPOSING" not in t.divergence_suggestion.upper()
    assert div_gated.properties["diagnostic"]["opposing_divergence_blocked"] > 0
    assert len(div_gated.list_of_trades) < len(ungated.list_of_trades)
