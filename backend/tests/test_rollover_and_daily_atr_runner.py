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
    # August 2025 last Thursday = 2025-08-28 (weekday 3), roll = Wed 2025-08-27
    aug25 = nse_monthly_expiry_date(2025, 8)
    assert aug25 == date(2025, 8, 28)
    assert aug25.weekday() == 3
    assert nse_rollover_target_date(aug25) == date(2025, 8, 27)

    # September 2025 last Tuesday = 2025-09-30 (weekday 1), roll = Mon 2025-09-29
    sep25 = nse_monthly_expiry_date(2025, 9)
    assert sep25 == date(2025, 9, 30)
    assert sep25.weekday() == 1
    assert nse_rollover_target_date(sep25) == date(2025, 9, 29)

    # December 2026 last Tuesday = 2026-12-29
    dec26 = nse_monthly_expiry_date(2026, 12)
    assert dec26 == date(2026, 12, 29)
    assert dec26.weekday() == 1
    assert nse_rollover_target_date(dec26) == date(2026, 12, 28)


def test_fno_rollover_statutory_basis_and_flat_override() -> None:
    """Verify rollover statutory + 0.55% LONG basis, 0% SHORT basis, and Rs 3,000/lot override."""
    # Crosses Aug 2025 expiry (roll Wed 2025-08-27 -> next Thu 2025-08-28)
    # Capital=1_000_000, OAS=520 -> 1R=1923.08. risk=10, lot_size=100 -> 1 lot (1000 <= 1923 < 2000)
    dates_aug = [
        date(2025, 8, 25),  # 0: signal
        date(2025, 8, 26),  # 1: entry fills
        date(2025, 8, 27),  # 2: rollover bar (last trading day <= 2025-08-27)
        date(2025, 8, 28),  # 3: expiry day
        date(2025, 8, 29),  # 4: exit on MTM / close
    ]
    df_aug = _daily_bars(dates_aug, ohlc=(1000.0, 1005.0, 995.0, 1000.0))
    cost_engine = IndianCostEngine()
    engine = BacktestEngine(cost_engine=cost_engine)

    # 1. LONG statutory + 0.55% basis carry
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
    )
    assert rep_long.open_position_mtm is not None
    expected_roll, _ = cost_engine.compute_rollover_cost(
        direction="LONG",
        price=1000.0,
        quantity=100,
        trade_date=date(2025, 8, 27),
        lot_size=100,
        basis_pct=0.0055,
    )
    assert rep_long.open_position_mtm.rollover_count == 1
    assert rep_long.open_position_mtm.rollover_charges == pytest.approx(expected_roll, abs=0.01)
    # Basis alone on 100 * 1000 * 0.0055 = Rs 550
    assert rep_long.open_position_mtm.rollover_charges > 550.0

    # 2. Flat Rs 3,000/lot stress-test override (1 lot -> exactly Rs 3,000)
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
    )
    assert rep_flat.open_position_mtm is not None
    assert rep_flat.open_position_mtm.rollover_count == 1
    assert rep_flat.open_position_mtm.rollover_charges == pytest.approx(3000.0, abs=0.01)
    assert rep_flat.open_position_mtm.total_charges > rep_long.open_position_mtm.total_charges

    # 3. SHORT post-Sept-2025 Tuesday expiry (roll Mon 2025-09-29) charges 0.0% carry basis
    dates_sep = [
        date(2025, 9, 25),  # 0: signal
        date(2025, 9, 26),  # 1: entry fills
        date(2025, 9, 29),  # 2: rollover bar (Mon before Tue 2025-09-30)
        date(2025, 9, 30),  # 3: expiry Tuesday
        date(2025, 10, 1),  # 4: MTM end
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
    )
    assert rep_short.open_position_mtm is not None
    expected_short_roll, _ = cost_engine.compute_rollover_cost(
        direction="SHORT",
        price=1000.0,
        quantity=100,
        trade_date=date(2025, 9, 29),
        lot_size=100,
        basis_pct=0.0055,
    )
    assert rep_short.open_position_mtm.rollover_count == 1
    assert rep_short.open_position_mtm.rollover_charges == pytest.approx(
        expected_short_roll, abs=0.01
    )
    assert rep_short.open_position_mtm.rollover_charges < 550.0  # No 0.55% basis on SHORT


def test_1h_runner_uses_daily_atr_floor_and_tf_aware_base() -> None:
    """1H Swing runners enforce min_base_bars=15, pivot_lookback=15 & Daily ATR(5) floor."""
    # Wide Daily bars give Daily ATR(5) == 20.0 (200..220 range)
    d_dates = [date(2026, 4, i) for i in range(1, 15)]
    daily_df = _daily_bars(d_dates, ohlc=(1000.0, 1020.0, 1000.0, 1010.0))

    # Tight 1H bars (1H ATR(5) ~= 2.0) starting 2026-04-15 (causally after Daily closes!)
    start_h = datetime(2026, 4, 15, 3, 45, tzinfo=UTC)
    h_rows: list[tuple[float, float, float, float]] = [
        (999.0, 1000.0, 998.0, 999.5),    # 0: signal (entry=1000, sl=990, target=1015)
        (999.5, 1002.0, 999.0, 1001.5),   # 1: entry fills @ 1000.10
        (1001.5, 1017.0, 1001.0, 1016.0), # 2: hits T1=1015 -> Lot 1 exits
    ]
    # Bars 3..10 (8 quiet bars < 15): minor dip to 998.0 must NOT hit BE stop if min_base_bars=15!
    for _ in range(7):
        h_rows.append((1015.0, 1016.0, 1014.0, 1015.5))
    h_rows.append((1014.0, 1015.0, 997.0, 1010.0))  # bar 10: dips below entry 1000.10 but > SL 990!
    # Bars 11..20 (10 more bars above entry -> total >= 15 bars post-T1, arms BE + Daily ATR floor)
    for _ in range(10):
        h_rows.append((1014.0, 1016.0, 1013.0, 1015.0))
    hourly_df = _hourly_bars(start_h, h_rows)

    engine = BacktestEngine()
    rep = engine.run(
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
    )
    assert rep.properties["exec_tf"] == "1H"
    assert rep.properties["runner_min_base_bars"] == 15
    assert rep.properties["runner_pivot_lookback"] == 15
    # Dip on bar 10 (only 8 bars post-T1) did NOT prematurely stop out Lot 2!
    assert len(rep.list_of_trades) == 0
    assert rep.open_position_mtm is not None
    assert rep.open_position_mtm.breakeven_trailed is True
    assert rep.open_position_mtm.lot1_exit_price is not None
