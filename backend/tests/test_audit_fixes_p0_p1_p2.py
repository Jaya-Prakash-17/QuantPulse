"""Deterministic regression suite for End-to-End Audit Fixes (P0 / P1 / P2)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.backtest.cost_engine import CostOverrides, IndianCostEngine
from backend.app.backtest.engine import BacktestEngine
from backend.app.brokers.base import TickEvent
from backend.app.journal.paper_simulator import PaperOrderStageRequest, PaperTradingSimulator
from backend.app.models.database import ensure_database_schema
from backend.app.models.tables import Base, PaperTrade
from backend.app.risk.circuit_breaker import CircuitState, RiskEngineService
from backend.app.strategy.sahil_5param import SahilParams, StrategySignalResult, StyleProfile
from backend.data.corporate_actions import CorporateActionRecord
from backend.data.heal_engine import apply_demerger_spos_back_adjustment


def _make_bars(
    rows: list[tuple[float, float, float, float]],
    *,
    start: datetime = datetime(2026, 4, 1, 3, 45, tzinfo=UTC),
    step_hours: int = 24,
) -> pd.DataFrame:
    recs = []
    for i, (o, h, lo, c) in enumerate(rows):
        t0 = start + timedelta(hours=i * step_hours)
        t1 = t0 + timedelta(hours=min(step_hours, 6))
        recs.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t1,
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 10000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "MOCK",
            }
        )
    return pd.DataFrame(recs)


def _sig(
    *,
    direction: str = "LONG",
    entry: float = 100.0,
    sl: float = 90.0,
    target: float = 115.0,
    bar_ts: datetime = datetime(2026, 4, 1, 9, 45, tzinfo=UTC),
) -> StrategySignalResult:
    return StrategySignalResult(
        symbol="TESTFUT",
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
        atr_value=4.0,
        obv_status="PASS",
        price_action_tag="HAMMER",
        fib_zone="STRONG_FIB_38",
        entry_price=entry,
        stop_loss=sl,
        lot1_target=target,
        bar_close_time_utc=pd.Timestamp(bar_ts),
    )


def test_single_lot_fallback_trails_after_t1() -> None:
    """P0-1: 1-lot F&O trade hits T1, arms BE+ATR(5) trail, exits on stop (not MTM)."""
    # Capital=1_000_000 -> 1R (OAS=520) = 1923.08.
    # Risk/unit = 10, lot_size = 150 -> 1 lot risk = 1500 <= 1923.08; 2 lots = 3000 > 1923.08
    # So sizing produces EXACTLY 1 lot (SINGLE_LOT_FALLBACK: lot1_qty=0, lot2_qty=150).
    rows = [
        (98.0, 99.0, 95.0, 98.0),    # 0: signal bar
        (99.0, 104.0, 98.0, 103.0),  # 1: entry fills @ 100.10
        (103.0, 118.0, 102.0, 116.0),  # 2: hits T1=115 -> arms virtual T1 milestone
        (116.0, 120.0, 114.0, 119.0),  # 3
        (119.0, 123.0, 117.0, 121.0),  # 4
        (121.0, 125.0, 119.0, 124.0),  # 5
        (124.0, 127.0, 122.0, 126.0),  # 6: 5th bar post-T1 -> BE+ATR(5) ratchet!
        (126.0, 128.0, 124.0, 127.0),  # 7: tightens further
        (126.0, 126.0, 95.0, 96.0),    # 8: sharp reversal hits trailed stop
        (96.0, 97.0, 95.0, 96.5),      # 9
    ]
    df = _make_bars(rows)
    engine = BacktestEngine()
    rep = engine.run(
        symbol="TESTFUT",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        initial_capital=1_000_000.0,
        lot_size=150,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(entry=100.0, sl=90.0, target=115.0)},
        single_lot_exit_mode="TRAIL_AFTER_T1",
        simulate_circuit_breaker=False,
    )
    assert rep.open_position_mtm is None
    assert len(rep.list_of_trades) == 1
    tr = rep.list_of_trades[0]
    assert tr.lot1_qty == 0
    assert tr.lot2_qty == 150
    assert tr.breakeven_trailed is True
    assert tr.exit_reason == "BREAKEVEN_TRAIL_SL"
    assert tr.lot2_exit_price >= tr.entry_price

    # Also verify EXIT_AT_T1 closes immediately on T1 with SINGLE_LOT_T1_EXIT
    rep_t1 = engine.run(
        symbol="TESTFUT",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        initial_capital=1_000_000.0,
        lot_size=150,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(entry=100.0, sl=90.0, target=115.0)},
        single_lot_exit_mode="EXIT_AT_T1",
        simulate_circuit_breaker=False,
    )
    assert len(rep_t1.list_of_trades) == 1
    assert rep_t1.list_of_trades[0].exit_reason == "SINGLE_LOT_T1_EXIT"


def test_pending_order_ttl_and_sl_invalidation() -> None:
    """P0-2: Unfilled BUY_STOP expires after TTL and cancels immediately on SL breach."""
    # Case A: expires after max_pending_bars=3 (never hits 110, hits 110 only on bar 4)
    rows_ttl = [
        (98.0, 100.0, 96.0, 99.0),   # 0: signal (trigger 110, sl 90)
        (99.0, 104.0, 96.0, 102.0),  # 1: active bar 1
        (102.0, 105.0, 97.0, 101.0), # 2: active bar 2
        (101.0, 106.0, 98.0, 103.0), # 3: active bar 3
        (103.0, 115.0, 102.0, 114.0),# 4: expired! must NOT fill
    ]
    df_ttl = _make_bars(rows_ttl)
    engine = BacktestEngine()
    rep_ttl = engine.run(
        symbol="TTLFUT",
        segment="CASH",
        style=StyleProfile.POSITIONAL,
        trend_df=df_ttl,
        momentum_df=df_ttl,
        exec_df=df_ttl,
        warmup_bars=0,
        mc_runs=1_000,
        max_pending_bars=3,
        precomputed_signals={0: _sig(entry=110.0, sl=90.0, target=140.0)},
    )
    assert len(rep_ttl.list_of_trades) == 0
    assert rep_ttl.open_position_mtm is None
    assert rep_ttl.overview["diagnostic"]["pending_expired_count"] == 1

    # Case B: SL breached on bar 1 before trigger -> cancelled immediately
    rows_sl = [
        (98.0, 100.0, 96.0, 99.0),   # 0: signal (trigger 110, sl 90)
        (95.0, 115.0, 88.0, 112.0),  # 1: breached SL=90 -> invalidate prior to trigger
        (112.0, 120.0, 111.0, 118.0),# 2
    ]
    df_sl = _make_bars(rows_sl)
    rep_sl = engine.run(
        symbol="SLFUT",
        segment="CASH",
        style=StyleProfile.POSITIONAL,
        trend_df=df_sl,
        momentum_df=df_sl,
        exec_df=df_sl,
        warmup_bars=0,
        mc_runs=1_000,
        max_pending_bars=3,
        precomputed_signals={0: _sig(entry=110.0, sl=90.0, target=140.0)},
    )
    assert len(rep_sl.list_of_trades) == 0
    assert rep_sl.overview["diagnostic"]["pending_invalidated_sl_count"] == 1


def test_gap_through_target_rejected() -> None:
    """P0-3: Bar gapping above lot1_target cancels with GAP_CHASE_REJECTED (zero loss)."""
    rows = [
        (98.0, 99.0, 95.0, 98.0),     # 0: signal (entry=100, sl=90, target=115)
        (120.0, 122.0, 85.0, 86.0),   # 1: opens > target (115) then crashes -> MUST reject!
        (86.0, 87.0, 85.0, 86.0),     # 2
    ]
    df = _make_bars(rows)
    engine = BacktestEngine()
    rep = engine.run(
        symbol="GAPFUT",
        segment="CASH",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(entry=100.0, sl=90.0, target=115.0)},
    )
    assert len(rep.list_of_trades) == 0
    assert rep.open_position_mtm is None
    assert rep.overview["diagnostic"]["gap_chase_rejected_count"] == 1


def test_dp_charge_no_double_gst() -> None:
    """P1-2: Cash delivery SELL DP charge equals Rs 15.93 (13.50 + 18% GST), not 18.80."""
    cost_engine = IndianCostEngine()
    leg = cost_engine.compute_leg_cost(
        side="SELL",
        price=1000.0,
        quantity=10,
        segment="CASH",
        trade_date=date(2026, 5, 1),
        exchange="NSE",
    )
    assert round(leg.dp_charge, 2) == 15.93


def test_split_exit_two_brokerage_legs() -> None:
    """P1-2: Separate Lot 1 (T+2) & Lot 2 (T+6) exits charge 3 brokerage legs + L1 slippage."""
    cost_engine = IndianCostEngine()
    split_cost = cost_engine.compute_split_round_trip(
        direction="LONG",
        entry_price=1000.0,
        entry_date=date(2026, 5, 1),
        total_qty=100,
        exit_legs=[
            (1100.0, 50, date(2026, 5, 3)),
            (1200.0, 50, date(2026, 5, 7)),
        ],
        segment="FNO",
        tick_size=0.05,
        exchange="NSE",
        overrides=CostOverrides(slippage_mode="ticks", slippage_value=2),
    )
    # Flat ₹20 entry + ₹20 Lot 1 exit + ₹20 Lot 2 exit = ₹60 brokerage
    assert split_cost.brokerage_total == 60.0
    # Slippage: 2 ticks * 0.05 = 0.10/unit on entry (100) + L1 (50) + L2 (50) = ₹20.00
    assert split_cost.slippage_rupees == 20.0

    # Verify engine applies adverse slippage on Lot 1 exit price & uses 2 exit legs
    rows = [
        (98.0, 99.0, 95.0, 98.0),      # 0: signal (entry=100, sl=90, target=115)
        (99.0, 102.0, 98.0, 101.0),    # 1: entry fills
        (101.0, 108.0, 100.0, 107.0),  # 2
        (107.0, 118.0, 106.0, 116.0),  # 3: Lot 1 hits T1=115 (slippage applied!)
        (116.0, 118.0, 114.0, 117.0),  # 4
        (117.0, 119.0, 115.0, 118.0),  # 5
        (118.0, 120.0, 116.0, 119.0),  # 6
        (119.0, 121.0, 117.0, 120.0),  # 7
        (118.0, 118.0, 92.0, 93.0),    # 8: Lot 2 exits on trailed stop
    ]
    df = _make_bars(rows)
    engine = BacktestEngine(cost_engine=cost_engine)
    rep = engine.run(
        symbol="SPLITCASH",
        segment="CASH",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        initial_capital=1_000_000.0,
        lot_size=1,
        warmup_bars=0,
        mc_runs=1_000,
        cost_overrides=CostOverrides(brokerage_flat=20.0, slippage_mode="ticks", slippage_value=2),
        precomputed_signals={0: _sig(entry=100.0, sl=90.0, target=115.0)},
        simulate_circuit_breaker=False,
    )
    assert len(rep.list_of_trades) == 1
    tr = rep.list_of_trades[0]
    assert tr.lot1_qty > 0 and tr.lot2_qty > 0
    assert tr.lot1_exit_price is not None
    # Adverse slippage on LONG Lot 1 exit: strictly below re-anchored lot1_target (115.25 -> 115.15)
    assert tr.lot1_exit_price == pytest.approx(tr.lot1_target - 0.10, abs=1e-4)
    assert tr.lot1_exit_price < tr.lot1_target


def test_end_of_series_mtm_excluded_from_monte_carlo() -> None:
    """P2-1: Open trade at end of series goes to open_position_mtm, excluded from closed/MC."""
    rows = [
        (98.0, 99.0, 95.0, 98.0),      # 0: signal
        (99.0, 102.0, 98.0, 101.0),    # 1: entry fills
        (101.0, 108.0, 100.0, 107.0),  # 2: still open
        (107.0, 112.0, 106.0, 111.0),  # 3: final bar -> END_OF_SERIES_MTM
    ]
    df = _make_bars(rows)
    engine = BacktestEngine()
    rep = engine.run(
        symbol="MTMCASH",
        segment="CASH",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: _sig(entry=100.0, sl=90.0, target=150.0)},
        simulate_circuit_breaker=False,
    )
    assert rep.open_position_mtm is not None
    assert rep.open_position_mtm.exit_reason == "END_OF_SERIES_MTM"
    assert rep.open_position_mtm.is_open_mtm is True
    # Excluded from closed stats & Monte Carlo
    assert len(rep.list_of_trades) == 0
    assert rep.overview["total_trades"] == 0
    assert rep.overview["win_rate_pct"] == 0.0
    assert rep.monte_carlo.horizon_trades == 0


def test_demerger_spos_ignores_upward_gap() -> None:
    """P1-4: +8% upward gap on demerger date must NOT adjust historical OHLC."""
    rows = [
        (100.0, 102.0, 99.0, 100.0),
        (108.0, 112.0, 107.0, 110.0),  # +8% UP gap on ex_date
        (110.0, 113.0, 109.0, 111.0),
    ]
    df = _make_bars(rows, start=datetime(2025, 10, 13, 3, 45, tzinfo=UTC))
    ca = CorporateActionRecord(
        symbol="TESTDM",
        ex_date=date(2025, 10, 14),
        action_type="DEMERGER",
        factor=1.0,
        source="MANUAL_OVERRIDE_CSV",
        detected_at=datetime.now(UTC),
        applied_to_db=False,
    )
    out, applied = apply_demerger_spos_back_adjustment(df, [ca], symbol="TESTDM")
    assert applied == []
    assert float(out["close"].iloc[0]) == 100.0

    # Downward >4% gap still back-adjusts cleanly
    rows_dn = [
        (100.0, 102.0, 99.0, 100.0),
        (80.0, 82.0, 79.0, 81.0),  # -20% DOWN gap
        (81.0, 83.0, 80.0, 82.0),
    ]
    df_dn = _make_bars(rows_dn, start=datetime(2025, 10, 13, 3, 45, tzinfo=UTC))
    out_dn, applied_dn = apply_demerger_spos_back_adjustment(df_dn, [ca], symbol="TESTDM")
    assert len(applied_dn) == 1
    assert float(out_dn["close"].iloc[0]) == pytest.approx(80.0, abs=0.01)


@pytest.mark.asyncio
async def test_react_counter_persists_across_restart(tmp_path: Path) -> None:
    """P1-3: react_consecutive_wins persists in SQLite across RiskEngineService restarts."""
    db_file = tmp_path / "risk_restart.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    svc1 = RiskEngineService(session_factory=sf)
    await svc1.get_or_create_state(strategy_key="sahil_5param", style_profile="swing_core")
    # Default 21% tier: react_at = 33
    snap = None
    for _ in range(33):
        snap = await svc1.record_closed_trade(
            strategy_key="sahil_5param",
            style_profile="swing_core",
            net_pnl=-1000.0,
        )
    assert snap is not None and snap.circuit_state == CircuitState.REACT

    # 1st win in REACT stays in REACT and persists react_consecutive_wins=1
    snap_w1 = await svc1.record_closed_trade(
        strategy_key="sahil_5param",
        style_profile="swing_core",
        net_pnl=2000.0,
    )
    assert snap_w1.circuit_state == CircuitState.REACT
    assert snap_w1.react_consecutive_wins == 1

    # Simulate full process restart with a brand-new RiskEngineService instance
    svc2 = RiskEngineService(session_factory=sf)
    reloaded = await svc2.get_or_create_state(
        strategy_key="sahil_5param", style_profile="swing_core"
    )
    assert reloaded.circuit_state == CircuitState.REACT
    assert reloaded.react_consecutive_wins == 1

    # 2nd consecutive win after restart steps cleanly back to ALERT and resets counter
    snap_w2 = await svc2.record_closed_trade(
        strategy_key="sahil_5param",
        style_profile="swing_core",
        net_pnl=2000.0,
    )
    assert snap_w2.circuit_state == CircuitState.ALERT
    assert snap_w2.react_consecutive_wins == 0
    await engine.dispose()


@pytest.mark.asyncio
async def test_paper_single_lot_virtual_milestone_and_sl_invalidation(tmp_path: Path) -> None:
    """P0-1 & P0-2 parity on PaperTradingSimulator."""
    db_file = tmp_path / "paper_audit.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    risk_svc = RiskEngineService(session_factory=sf)
    await risk_svc.get_or_create_state(
        strategy_key="sahil_5param",
        style_profile="swing_core",
        total_capital=1_000_000.0,
    )
    sim = PaperTradingSimulator(session_factory=sf, risk_engine=risk_svc)

    # Stage a pending LONG trade; breach SL before trigger -> CANCELLED
    t_cancel = await sim.stage_order(
        PaperOrderStageRequest(
            symbol="INVFUT",
            segment="FNO",
            strategy_key="sahil_5param",
            style_profile="swing_core",
            direction="LONG",
            order_type="BUY_STOP",
            trigger_price=110.0,
            initial_sl=90.0,
            lot1_target=140.0,
            lot_size=50,
        )
    )
    ts0 = int(datetime(2026, 5, 1, 5, 0, tzinfo=UTC).timestamp() * 1000)
    ups = await sim.process_tick(
        TickEvent(
            exchange="NSE",
            segment="FNO",
            trading_symbol="INVFUT",
            exchange_token="99991",
            ts_in_millis=ts0,
            ltp=89.0,
        )
    )
    assert len(ups) == 1
    assert ups[0].trade_id == t_cancel.trade_id
    assert ups[0].status == "CANCELLED"

    # Stage a 1-lot F&O trade (lot_size=150, risk=10 -> 1 lot = 1500 <= 1923 < 3000)
    t_single = await sim.stage_order(
        PaperOrderStageRequest(
            symbol="ONEFUT",
            segment="FNO",
            strategy_key="sahil_5param",
            style_profile="swing_core",
            direction="LONG",
            order_type="BUY_STOP",
            trigger_price=100.0,
            initial_sl=90.0,
            lot1_target=115.0,
            lot_size=150,
        )
    )
    with patch("backend.app.journal.paper_simulator.read_candles", return_value=pd.DataFrame()):
        await sim.process_tick(
            TickEvent(
                exchange="NSE",
                segment="FNO",
                trading_symbol="ONEFUT",
                exchange_token="99992",
                ts_in_millis=ts0 + 1000,
                ltp=100.5,
            )
        )
        await sim.process_tick(
            TickEvent(
                exchange="NSE",
                segment="FNO",
                trading_symbol="ONEFUT",
                exchange_token="99992",
                ts_in_millis=ts0 + 2000,
                ltp=116.0,
            )
        )

    async with sf() as session:
        one = (
            await session.execute(select(PaperTrade).where(PaperTrade.id == t_single.trade_id))
        ).scalar_one()
    assert one.lot1_qty == 0
    assert one.lot1_status == "MILESTONE_HIT"
    assert SahilParams().lot1_rr == 1.5
    await engine.dispose()
