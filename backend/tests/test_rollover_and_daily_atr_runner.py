"""Deterministic tests for Daily-ATR runner floor & NSE F&O expiry rollover engine."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from backend.app.backtest.cost_engine import IndianCostEngine
from backend.app.backtest.engine import (
    BacktestEngine,
    nse_monthly_expiry_date,
    nse_rollover_target_date,
)
from backend.app.strategy.sahil_5param import StrategySignalResult, StyleProfile


def _daily_bars(
    dates: list[date],
    ohlc: tuple[float, float, float, float] = (1000.0, 1005.0, 995.0, 1000.0),
) -> pd.DataFrame:
    rows = []
    o, h, lo, c = ohlc
    for d in dates:
        t0 = datetime(d.year, d.month, d.day, 3, 45, tzinfo=UTC)
        t1 = datetime(d.year, d.month, d.day, 10, 0, tzinfo=UTC)
        rows.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t1,
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 50000.0,
                "oi": 100000.0,
                "is_closed": True,
                "source": "MOCK",
            }
        )
    return pd.DataFrame(rows)


def _hourly_bars(
    start_dt: datetime,
    rows: list[tuple[float, float, float, float]],
) -> pd.DataFrame:
    recs = []
    for i, (o, h, lo, c) in enumerate(rows):
        t0 = start_dt + timedelta(hours=i)
        t1 = t0 + timedelta(hours=1)
        recs.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t1,
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 5000.0,
                "oi": 100000.0,
                "is_closed": True,
                "source": "MOCK",
            }
        )
    return pd.DataFrame(recs)


def _sig(
    *,
    direction: str = "LONG",
    entry: float = 1000.0,
    sl: float = 990.0,
    target: float = 1015.0,
    bar_ts: datetime = datetime(2025, 8, 25, 10, 0, tzinfo=UTC),
) -> StrategySignalResult:
    return StrategySignalResult(
        symbol="ROLLFUT",
        segment="FNO",
        strategy_key="sahil_5param",
        style_profile=StyleProfile.POSITIONAL,
        direction=direction,
        bar_state="CONFIRMED",
        is_confirmed_entry=True,
        status="SIGNAL_FIRED",
        rejection_reason=None,
        tf_score=3,
        adx_14=32.0,
        plus_di=30.0,
        minus_di=14.0,
        rsi_5=26.0,
        atr_value=5.0,
        obv_status="PASS",
        price_action_tag="HAMMER",
        fib_zone="STRONG_FIB_38",
        entry_price=entry,
        stop_loss=sl,
        lot1_target=target,
        bar_close_time_utc=pd.Timestamp(bar_ts),
    )


def test_nse_monthly_expiry_thursday_pre_sept2025_vs_tuesday_post_sept2025() -> None:
    """Pre-2025-09-01 expires last Thursday; on/after 2025-09-01 expires last Tuesday."""
    aug25 = nse_monthly_expiry_date(2025, 8)
    assert aug25 == date(2025, 8, 28)
    assert aug25.weekday() == 3
    assert nse_rollover_target_date(aug25) == date(2025, 8, 27)

    sep25 = nse_monthly_expiry_date(2025, 9)
    assert sep25 == date(2025, 9, 30)
    assert sep25.weekday() == 1
    assert nse_rollover_target_date(sep25) == date(2025, 9, 29)

    dec26 = nse_monthly_expiry_date(2026, 12)
    assert dec26 == date(2026, 12, 29)
    assert dec26.weekday() == 1
    assert nse_rollover_target_date(dec26) == date(2026, 12, 28)


def test_fno_rollover_statutory_basis_and_flat_override() -> None:
    """Verify separately itemized rollover charges, slippage, LONG/SHORT basis & flat override."""
    dates_aug = [
        date(2025, 8, 25),
        date(2025, 8, 26),
        date(2025, 8, 27),
        date(2025, 8, 28),
        date(2025, 8, 29),
    ]
    df_aug = _daily_bars(dates_aug, ohlc=(1000.0, 1005.0, 995.0, 1000.0))
    cost_engine = IndianCostEngine()
    engine = BacktestEngine(cost_engine=cost_engine)

    # 1. LONG statutory + 0.55% basis carry (MTM verifies P0-1 reconciliation too)
    rep_long = engine.run(
        symbol="ROLLFUT",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        trend_df=df_aug,
        momentum_df=df_aug,
        exec_df=df_aug,
        initial_capital=1_000_000.0,
        lot_size=100,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(direction="LONG", entry=1000.0, sl=990.0, target=1200.0)},
        simulate_circuit_breaker=False,
        simulate_fno_rollover=True,
        rollover_basis_pct=0.0055,
        skip_rollover_within_days=0,
    )
    mtm_l = rep_long.open_position_mtm
    assert mtm_l is not None
    expected_roll, expected_slip = cost_engine.compute_rollover_cost(
        direction="LONG",
        price=1000.0,
        quantity=100,
        trade_date=date(2025, 8, 27),
        lot_size=100,
        basis_pct=0.0055,
    )
    assert mtm_l.rollover_count == 1
    assert mtm_l.rollover_charges == pytest.approx(expected_roll, abs=0.01)
    assert mtm_l.rollover_slippage == pytest.approx(expected_slip, abs=0.01)
    assert mtm_l.rollover_slippage > 0.0
    assert abs((mtm_l.gross_pnl - mtm_l.total_charges) - mtm_l.net_pnl) < 0.02
    assert mtm_l.rollover_charges > 550.0

    # 2. Flat Rs 3,000/lot override (zero rollover slippage)
    rep_flat = engine.run(
        symbol="ROLLFUT",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        trend_df=df_aug,
        momentum_df=df_aug,
        exec_df=df_aug,
        initial_capital=1_000_000.0,
        lot_size=100,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(direction="LONG", entry=1000.0, sl=990.0, target=1200.0)},
        simulate_circuit_breaker=False,
        simulate_fno_rollover=True,
        rollover_flat_inr_per_lot=3000.0,
        skip_rollover_within_days=0,
    )
    mtm_f = rep_flat.open_position_mtm
    assert mtm_f is not None
    assert mtm_f.rollover_count == 1
    assert mtm_f.rollover_charges == pytest.approx(3000.0, abs=0.01)
    assert mtm_f.rollover_slippage == 0.0
    assert mtm_f.total_charges > mtm_l.total_charges

    # 3. SHORT post-Sept-2025 Tuesday expiry (0.0% carry basis)
    dates_sep = [
        date(2025, 9, 25),
        date(2025, 9, 26),
        date(2025, 9, 29),
        date(2025, 9, 30),
        date(2025, 10, 1),
    ]
    df_sep = _daily_bars(dates_sep, ohlc=(1000.0, 1005.0, 995.0, 1000.0))
    rep_short = engine.run(
        symbol="ROLLFUT",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        trend_df=df_sep,
        momentum_df=df_sep,
        exec_df=df_sep,
        initial_capital=1_000_000.0,
        lot_size=100,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(direction="SHORT", entry=1000.0, sl=1010.0, target=800.0)},
        simulate_circuit_breaker=False,
        simulate_fno_rollover=True,
        rollover_basis_pct=0.0055,
        skip_rollover_within_days=0,
    )
    mtm_s = rep_short.open_position_mtm
    assert mtm_s is not None
    exp_s_roll, exp_s_slip = cost_engine.compute_rollover_cost(
        direction="SHORT",
        price=1000.0,
        quantity=100,
        trade_date=date(2025, 9, 29),
        lot_size=100,
        basis_pct=0.0055,
    )
    assert mtm_s.rollover_count == 1
    assert mtm_s.rollover_charges == pytest.approx(exp_s_roll, abs=0.01)
    assert mtm_s.rollover_slippage == pytest.approx(exp_s_slip, abs=0.01)
    assert abs((mtm_s.gross_pnl - mtm_s.total_charges) - mtm_s.net_pnl) < 0.02
    assert mtm_s.rollover_charges < 550.0


def test_closed_trade_multi_expiry_rollover_net_pnl_and_equity_parity() -> None:
    """P0-1 + P2-3: Closed trade crossing Aug (Thu) & Sep (Tue) expiries reconciles exactly."""
    trading_dates: list[date] = []
    cur = date(2025, 8, 25)
    while cur <= date(2025, 10, 2):
        if cur.weekday() < 5:
            trading_dates.append(cur)
        cur += timedelta(days=1)

    recs = []
    for idx, d in enumerate(trading_dates):
        t0 = datetime(d.year, d.month, d.day, 3, 45, tzinfo=UTC)
        t1 = datetime(d.year, d.month, d.day, 10, 0, tzinfo=UTC)
        if idx == 0:
            ohlc = (999.0, 1000.0, 998.0, 999.5)
        elif idx == len(trading_dates) - 1:
            ohlc = (995.0, 996.0, 985.0, 988.0)  # hits SL=990 -> closes cleanly
        else:
            ohlc = (1000.0, 1005.0, 995.0, 1000.0)
        recs.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t1,
                "open": ohlc[0],
                "high": ohlc[1],
                "low": ohlc[2],
                "close": ohlc[3],
                "volume": 50000.0,
                "oi": 100000.0,
                "is_closed": True,
                "source": "MOCK",
            }
        )
    df = pd.DataFrame(recs)
    cost_engine = IndianCostEngine()
    engine = BacktestEngine(cost_engine=cost_engine)
    init_cap = 1_000_000.0
    rep = engine.run(
        symbol="ROLLMULTI",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        initial_capital=init_cap,
        lot_size=100,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(direction="LONG", entry=1000.0, sl=990.0, target=1200.0)},
        simulate_circuit_breaker=False,
        simulate_fno_rollover=True,
        rollover_basis_pct=0.0055,
        skip_rollover_within_days=0,
    )
    assert len(rep.list_of_trades) == 1
    tr = rep.list_of_trades[0]
    exp_r1, exp_s1 = cost_engine.compute_rollover_cost(
        direction="LONG",
        price=1000.0,
        quantity=100,
        trade_date=date(2025, 8, 27),  # Thu expiry 2025-08-28
        lot_size=100,
        basis_pct=0.0055,
    )
    exp_r2, exp_s2 = cost_engine.compute_rollover_cost(
        direction="LONG",
        price=1000.0,
        quantity=100,
        trade_date=date(2025, 9, 29),  # Tue expiry 2025-09-30
        lot_size=100,
        basis_pct=0.0055,
    )
    assert tr.rollover_count == 2
    assert tr.rollover_charges == pytest.approx(round(exp_r1 + exp_r2, 2), abs=0.01)
    assert tr.rollover_slippage == pytest.approx(round(exp_s1 + exp_s2, 2), abs=0.01)
    assert tr.rollover_charges > 0.0
    assert tr.rollover_slippage > 0.0
    assert abs((tr.gross_pnl - tr.total_charges) - tr.net_pnl) < 0.02
    assert tr.realized_r == pytest.approx(tr.net_pnl / tr.planned_r_rupees, abs=0.0005)
    assert rep.overview["final_equity"] == round(init_cap + tr.net_pnl, 2)
    assert rep.overview["equity_curve"][-1]["equity"] == round(init_cap + tr.net_pnl, 2)
    assert rep.performance_summary["all"].net_profit == tr.net_pnl


def test_1h_runner_uses_daily_atr_floor_and_tf_aware_base() -> None:
    """P2-2: Post-base dip to 1006 survives with Daily ATR(5)=20 floor; stops out without it."""
    d_dates = [date(2026, 4, i) for i in range(1, 15)]
    daily_df = _daily_bars(d_dates, ohlc=(1000.0, 1020.0, 1000.0, 1010.0))

    start_h = datetime(2026, 4, 15, 3, 45, tzinfo=UTC)
    h_rows: list[tuple[float, float, float, float]] = [
        (999.0, 1000.0, 998.0, 999.5),    # 0: signal
        (999.5, 1002.0, 999.0, 1001.5),   # 1: entry @ 1000.10
        (1001.5, 1017.0, 1001.0, 1016.0), # 2: T1 hit -> Lot 1 exits
    ]
    for _ in range(7):
        h_rows.append((1015.0, 1016.0, 1014.0, 1015.5))
    h_rows.append((1014.0, 1015.0, 997.0, 1010.0))  # bar 10: dip < 15-bar base
    # 18 quiet bars push bar 10 outside 15-bar pivot window
    for _ in range(18):
        h_rows.append((1014.0, 1016.0, 1013.0, 1015.0))
    # Bar 29: dip to 1006.0 strictly between raw 1H trail (~1011.0) and Daily floor (1000.10)
    h_rows.append((1014.0, 1014.5, 1006.0, 1012.0))
    h_rows.append((1012.0, 1015.0, 1011.0, 1014.0))
    hourly_df = _hourly_bars(start_h, h_rows)

    engine = BacktestEngine()
    rep_with_daily = engine.run(
        symbol="SWING1H",
        segment="CASH",
        style=StyleProfile.SWING_CORE,
        trend_df=daily_df,
        momentum_df=hourly_df,
        exec_df=hourly_df,
        daily_df=daily_df,
        initial_capital=1_000_000.0,
        lot_size=1,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(entry=1000.0, sl=990.0, target=1015.0)},
        simulate_circuit_breaker=False,
        immediate_breakeven_on_lot1=False,
    )
    assert rep_with_daily.properties["exec_tf"] == "1H"
    assert rep_with_daily.properties["runner_min_base_bars"] == 15
    assert rep_with_daily.properties["runner_pivot_lookback"] == 15
    assert len(rep_with_daily.list_of_trades) == 0
    assert rep_with_daily.open_position_mtm is not None
    assert rep_with_daily.open_position_mtm.breakeven_trailed is True
    assert rep_with_daily.open_position_mtm.lot1_exit_price is not None

    rep_no_daily = engine.run(
        symbol="SWING1H",
        segment="CASH",
        style=StyleProfile.SWING_CORE,
        trend_df=hourly_df,
        momentum_df=hourly_df,
        exec_df=hourly_df,
        daily_df=None,
        initial_capital=1_000_000.0,
        lot_size=1,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(entry=1000.0, sl=990.0, target=1015.0)},
        simulate_circuit_breaker=False,
        immediate_breakeven_on_lot1=False,
    )
    assert len(rep_no_daily.list_of_trades) == 1
    assert rep_no_daily.list_of_trades[0].exit_reason == "BREAKEVEN_TRAIL_SL"
