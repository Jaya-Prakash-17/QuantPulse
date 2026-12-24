"""Regression tests for verified audit fixes BUG-01 through BUG-15 (da7c600)."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pandas as pd
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.backtest.engine import BacktestEngine
from backend.app.brokers.base import TickEvent
from backend.app.core.config import settings
from backend.app.journal.excel_exporter import export_journal_workbook
from backend.app.journal.paper_simulator import PaperOrderStageRequest, PaperTradingSimulator
from backend.app.models.database import ensure_database_schema
from backend.app.models.tables import PaperTrade
from backend.app.risk.circuit_breaker import RiskEngineService
from backend.app.routers import risk as risk_router
from backend.app.routers import screener as screener_router
from backend.app.services.runtime_state import AppRuntimeState
from backend.app.storage.parquet_store import write_candles
from backend.app.strategy.sahil_5param import Sahil5ParamStrategy, SahilParams, StyleProfile
from backend.app.strategy.swing_scanners import (
    _STATUS_RANK,
    _eval_adx_3atr,
    _eval_mod_bb_pullback,
    _eval_range_retest,
)


def _bear_trend_df(n: int = 80, *, start: float = 400.0, step: float = -2.0) -> pd.DataFrame:
    rows = []
    px = start
    start_dt = datetime(2025, 1, 1, 3, 45, tzinfo=UTC)
    for i in range(n):
        t0 = start_dt + timedelta(days=i)
        o = px
        c = px + step
        rows.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t0 + timedelta(hours=6),
                "open": o,
                "high": max(o, c) + 1.5,
                "low": min(o, c) - 1.5,
                "close": c,
                "volume": 100_000.0 + i * 1000.0,
                "oi": 50_000.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
        px = c
    return pd.DataFrame(rows)


def _daily_and_1h_pair(tmp_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    d_rows = []
    for d in range(1, 15):
        t0 = datetime(2026, 4, d, 3, 45, tzinfo=UTC)
        d_rows.append(
            {
                "bar_open_time": t0,
                "bar_close_time": datetime(2026, 4, d, 10, 0, tzinfo=UTC),
                "open": 1000.0,
                "high": 1020.0,
                "low": 1000.0,
                "close": 1010.0,
                "volume": 50_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    h_start = datetime(2026, 4, 15, 3, 45, tzinfo=UTC)
    h_rows = []
    for i in range(25):
        t0 = h_start + timedelta(hours=i)
        h_rows.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t0 + timedelta(hours=1),
                "open": 1014.0,
                "high": 1016.0,
                "low": 1012.0,
                "close": 1015.0,
                "volume": 5_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    return pd.DataFrame(d_rows), pd.DataFrame(h_rows)


def test_cb_breakeven_does_not_inflate_denominator() -> None:
    """BUG-01: 1 win (+100), 1 breakeven (0), 1 loss (-100) gives emp_acc == 50.0%."""
    captured_accs: list[float] = []
    from backend.app.risk import matrix as matrix_mod

    orig_resolve = matrix_mod.resolve_risk_tier

    def _spy_resolve(
        *, empirical_accuracy_pct: float, logged_losses_count: int, **kwargs: Any
    ) -> Any:
        captured_accs.append(empirical_accuracy_pct)
        return orig_resolve(
            empirical_accuracy_pct=empirical_accuracy_pct,
            logged_losses_count=logged_losses_count,
            **kwargs,
        )

    dates = [date(2026, 1, 1) + timedelta(days=i) for i in range(10)]
    rows = []
    for d in dates:
        t0 = datetime(d.year, d.month, d.day, 3, 45, tzinfo=UTC)
        rows.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t0 + timedelta(hours=6),
                "open": 100.0,
                "high": 102.0,
                "low": 98.0,
                "close": 100.0,
                "volume": 10_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    df = pd.DataFrame(rows)
    engine = BacktestEngine()
    # Drive _record_cb_close indirectly via monkeypatching _step_open_position exits
    from backend.app.backtest.engine import SimulatedBacktestTrade

    pnls = iter([100.0, 0.0, -100.0])

    def _fake_step(**kwargs: Any) -> SimulatedBacktestTrade | None:
        val = next(pnls, None)
        if val is None:
            return None
        return SimulatedBacktestTrade(
            trade_id=1,
            symbol="CB",
            segment="CASH",
            direction="LONG",
            signal_time_utc=kwargs["bar_close_t"].isoformat(),
            entry_time_utc=kwargs["bar_close_t"].isoformat(),
            exit_time_utc=kwargs["bar_close_t"].isoformat(),
            entry_price=100.0,
            initial_sl=95.0,
            lot1_target=110.0,
            total_qty=10,
            lot1_qty=5,
            lot2_qty=5,
            lot1_exit_price=None,
            lot2_exit_price=100.0,
            exit_reason="STOP_LOSS",
            breakeven_trailed=False,
            gross_pnl=val,
            total_charges=0.0,
            slippage_rupees=0.0,
            net_pnl=val,
            planned_r_rupees=100.0,
            realized_r=val / 100.0,
        )

    from backend.app.strategy.sahil_5param import StrategySignalResult

    pre_sigs = {
        i: StrategySignalResult(
            symbol="CB",
            segment="CASH",
            strategy_key="sahil_5param",
            style_profile=StyleProfile.POSITIONAL,
            direction="LONG",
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
            entry_price=100.0,
            stop_loss=95.0,
            lot1_target=110.0,
            bar_close_time_utc=pd.Timestamp(df["bar_close_time"].iloc[i]),
        )
        for i in (0, 2, 4)
    }

    with (
        patch("backend.app.backtest.engine.resolve_risk_tier", side_effect=_spy_resolve),
        patch.object(BacktestEngine, "_step_open_position", side_effect=_fake_step),
    ):
        engine.run(
            symbol="CB",
            segment="CASH",
            style=StyleProfile.POSITIONAL,
            trend_df=df,
            momentum_df=df,
            exec_df=df,
            warmup_bars=0,
            run_mc=False,
            precomputed_signals=pre_sigs,
            simulate_circuit_breaker=True,
        )
    # Call order: [init(21.0), after +100 (100.0), after 0 (100.0), after -100 (50.0)]
    assert captured_accs[-1] == pytest.approx(50.0, abs=1e-6)


def test_screener_accepts_ampersand_tickers() -> None:
    """BUG-02: _SAFE_SYMBOL_RE accepts M&M and GET&D and rejects traversal."""
    pat = re.compile(screener_router._SAFE_SYMBOL_RE)
    assert pat.match("M&M") is not None
    assert pat.match("GET&D") is not None
    assert pat.match("../M&M") is None


@pytest.mark.asyncio
async def test_paper_simulator_processes_partial_status(tmp_path: Path) -> None:
    """BUG-03: PARTIAL PaperTrade closes cleanly on a tick breaching current_sl."""
    db_file = tmp_path / "paper_partial.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    sim = PaperTradingSimulator(session_factory=sf)

    async with sf() as session:
        t = PaperTrade(
            symbol="PART",
            segment="CASH",
            strategy_key="sahil_5param",
            style_profile="swing_core",
            direction="LONG",
            order_type="BUY_STOP",
            entry_time_utc=datetime(2026, 6, 15, 4, 0, tzinfo=UTC),
            entry_price=100.0,
            initial_sl=90.0,
            current_sl=95.0,
            planned_r_rupees=1000.0,
            total_qty=20,
            lot1_qty=10,
            lot2_qty=10,
            lot1_status="CLOSED",
            lot1_exit_price=110.0,
            lot1_exit_time_utc=datetime(2026, 6, 15, 5, 0, tzinfo=UTC),
            lot2_status="OPEN",
            behavior_penalty=0,
            five_param_snapshot_json=json.dumps({"tick_size": 0.05}),
            status="PARTIAL",
        )
        session.add(t)
        await session.commit()
        tid = t.id

    ups = await sim.process_tick(
        TickEvent(
            exchange="NSE",
            segment="CASH",
            trading_symbol="PART",
            exchange_token="1",
            ts_in_millis=int(datetime(2026, 6, 15, 6, 0, tzinfo=UTC).timestamp() * 1000),
            ltp=94.0,
        )
    )
    assert len(ups) == 1
    assert ups[0].status == "CLOSED"
    async with sf() as session:
        row = (await session.execute(select(PaperTrade).where(PaperTrade.id == tid))).scalar_one()
    assert row.status == "CLOSED"
    await engine.dispose()


def test_paper_simulator_gap_chase_guard() -> None:
    """BUG-04: BUY_STOP rejects gap > 0.5*R (106.0) and fills within bound (104.0)."""
    rejected = PaperTradingSimulator._check_trigger_fill(
        order_type="BUY_STOP",
        trigger_price=100.0,
        ltp=106.0,
        slippage=0.05,
        initial_sl=90.0,
        max_gap_r=0.5,
    )
    assert rejected is None

    filled = PaperTradingSimulator._check_trigger_fill(
        order_type="BUY_STOP",
        trigger_price=100.0,
        ltp=104.0,
        slippage=0.05,
        initial_sl=90.0,
        max_gap_r=0.5,
    )
    assert filled == pytest.approx(104.05, abs=1e-6)


def test_reclaim_default_is_strict_30_70() -> None:
    """BUG-05: Default reclaim_min_rsi == 30.0 rejects min RSI == 31.0."""
    cfg = SahilParams()
    assert cfg.reclaim_min_rsi == 30.0

    # Build a synthetic mom_df with recent RSI(5) min ~ 31.0 (> 30.0) and latest ~ 38.0
    # Verify _check_momentum does NOT emit R2_OVERSOLD_RECLAIM when min_rsi > 30.0.
    from backend.app.indicators.technical import rsi as calc_rsi

    strat = Sahil5ParamStrategy()
    closes = [100.0 + i * 0.5 for i in range(25)] + [112.0, 111.0, 110.2, 110.0, 110.5]
    mom_df = pd.DataFrame({"close": closes})
    r_vals = calc_rsi(mom_df["close"], 5)
    # Adjust last dip slightly if needed to ensure min(recent) is strictly in (30.0, 32.0)
    win = r_vals.iloc[-4:]
    if not (30.0 < float(win.min()) < 32.0):
        # Directly calibrate by scaling last 2 dips via binary search
        lo, hi = 0.2, 5.0
        for _ in range(30):
            mid = (lo + hi) / 2
            c_try = [100.0 + i * 0.5 for i in range(25)] + [
                112.5,
                112.5 - mid,
                112.5 - 1.8 * mid,
                112.5 - 1.8 * mid + 0.5,
                112.5 - 1.8 * mid + 1.5,
            ]
            r_try = calc_rsi(pd.Series(c_try), 5)
            mn = float(r_try.iloc[-4:].min())
            if mn > 31.0:
                lo = mid
            else:
                hi = mid
        mom_df = pd.DataFrame(
            {
                "high": [c + 0.5 for c in c_try],
                "low": [c - 0.5 for c in c_try],
                "close": c_try,
            }
        )
        r_vals = calc_rsi(mom_df["close"], 5)

    if "high" not in mom_df.columns:
        mom_df["high"] = mom_df["close"] + 0.5
        mom_df["low"] = mom_df["close"] - 0.5

    assert 30.0 < float(r_vals.iloc[-4:].min()) < 32.0
    ok_strict, _, _, tag_strict = strat._check_momentum(
        mom_df,
        style=StyleProfile.SWING_CORE,
        direction="LONG",
        cfg=cfg,
        has_reversal_candle=True,
    )
    assert ok_strict is False
    assert tag_strict != "R2_OVERSOLD_RECLAIM"


def test_short_3tf_ema_score_uses_bear_score() -> None:
    """BUG-06: Bearish M/W/D frames give tf_score == 3 for SHORT across all 4 strategies."""
    bear_df = _bear_trend_df(80)
    sig = Sahil5ParamStrategy().evaluate(
        symbol="BEAR",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        direction="SHORT",
        trend_df=bear_df,
        momentum_df=bear_df,
        exec_df=bear_df,
        monthly_df=bear_df,
        weekly_df=bear_df,
        daily_df=bear_df,
    )
    assert sig.tf_score == 3

    for fn in (_eval_adx_3atr, _eval_mod_bb_pullback, _eval_range_retest):
        row = fn(
            symbol="BEAR",
            segment="FNO",
            style=StyleProfile.POSITIONAL,
            direction="SHORT",
            exec_df=bear_df,
            monthly_df=bear_df,
            weekly_df=bear_df,
            daily_df=bear_df,
            ca_warning=None,
        )
        assert row["tf_score"] == 3


def test_ema_score_leader_no_htf_fallback() -> None:
    """BUG-07: ema_score_leader fires 0 trades when M/W/D HTF frames are missing."""
    rows = []
    px = 100.0
    start_dt = datetime(2025, 1, 1, 3, 45, tzinfo=UTC)
    for i in range(80):
        t0 = start_dt + timedelta(days=i)
        o, c = px, px + 2.0
        rows.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t0 + timedelta(hours=6),
                "open": o,
                "high": c + 1.0,
                "low": o - 1.0,
                "close": c,
                "volume": 100_000.0 + i * 2000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
        px = c
    exec_df = pd.DataFrame(rows)
    rep = BacktestEngine().run(
        symbol="NOHTF",
        segment="FNO",
        strategy_key="ema_score_leader",
        style=StyleProfile.POSITIONAL,
        trend_df=exec_df,
        momentum_df=exec_df,
        exec_df=exec_df,
        monthly_df=None,
        weekly_df=None,
        daily_df=None,
        run_mc=False,
    )
    assert len(rep.list_of_trades) == 0
    assert rep.open_position_mtm is None
    assert rep.overview["diagnostic"]["blocked_counts"]["missing_htf_data"] > 0


def test_status_rank_contains_excluded() -> None:
    """BUG-14: _STATUS_RANK includes EXCLUDED ranked strictly below REJECTED."""
    assert "EXCLUDED" in _STATUS_RANK
    assert _STATUS_RANK["EXCLUDED"] > _STATUS_RANK["REJECTED"]


def test_daily_atr_floor_cached_per_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BUG-10: PaperTradingSimulator._maybe_ratchet_lot2_sl reads 1D Parquet at most once/day."""
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "lake"))
    daily_df, hourly_df = _daily_and_1h_pair(tmp_path)
    write_candles(daily_df, "NSE", "CASH", "1D", "CACHED")
    write_candles(hourly_df, "NSE", "CASH", "1H", "CACHED")

    from backend.app.journal import paper_simulator as ps_mod

    orig_read = ps_mod.read_candles
    calls_1d = 0

    def _spy_read(exchange: str, segment: str, interval: str, symbol: str) -> pd.DataFrame:
        nonlocal calls_1d
        if interval == "1D":
            calls_1d += 1
        return orig_read(exchange, segment, interval, symbol)

    trade = PaperTrade(
        symbol="CACHED",
        segment="CASH",
        strategy_key="sahil_5param",
        style_profile="swing_core",
        direction="LONG",
        order_type="BUY_STOP",
        entry_price=1000.0,
        initial_sl=990.0,
        current_sl=990.0,
        planned_r_rupees=1000.0,
        total_qty=20,
        lot1_qty=10,
        lot2_qty=10,
        lot1_status="CLOSED",
        lot2_status="OPEN",
        lot1_exit_time_utc=hourly_df["bar_close_time"].iloc[0].to_pydatetime(),
        five_param_snapshot_json=json.dumps({"tick_size": 0.05}),
        status="OPEN",
    )
    sim = PaperTradingSimulator()
    with patch.object(ps_mod, "read_candles", side_effect=_spy_read):
        PaperTradingSimulator._maybe_ratchet_lot2_sl(
            trade=trade, exchange="NSE", daily_atr_cache=sim._daily_atr_cache
        )
        PaperTradingSimulator._maybe_ratchet_lot2_sl(
            trade=trade, exchange="NSE", daily_atr_cache=sim._daily_atr_cache
        )
    assert calls_1d <= 1


@pytest.mark.asyncio
async def test_close_trade_manually_rejects_pending_and_closed(tmp_path: Path) -> None:
    """AUDIT2-01: close_trade_manually rejects PENDING & CLOSED without double-logging losses."""
    db_file = tmp_path / "audit2_close_guard.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    risk = RiskEngineService(session_factory=sf)
    sim = PaperTradingSimulator(session_factory=sf, risk_engine=risk)

    staged = await sim.stage_order(
        PaperOrderStageRequest(
            symbol="GUARD",
            segment="CASH",
            strategy_key="sahil_5param",
            style_profile="swing_core",
            direction="LONG",
            order_type="BUY_STOP",
            trigger_price=100.0,
            initial_sl=90.0,
            lot1_target=120.0,
        ),
        total_capital=1_000_000.0,
    )
    with pytest.raises(ValueError, match="PENDING"):
        await sim.close_trade_manually(trade_id=staged.trade_id, exit_price=105.0)

    # Fill to OPEN, close with a loss once, then verify second close rejects & doesn't double-log
    t_fill = int(datetime(2026, 6, 15, 4, 0, tzinfo=UTC).timestamp() * 1000)
    await sim.process_tick(TickEvent("NSE", "CASH", "1", "GUARD", t_fill, 100.1))
    await sim.close_trade_manually(trade_id=staged.trade_id, exit_price=92.0)
    snap1 = await risk.get_or_create_state(
        strategy_key="sahil_5param", style_profile="swing_core"
    )
    assert snap1.logged_losses_count == 1

    with pytest.raises(ValueError, match="CLOSED"):
        await sim.close_trade_manually(trade_id=staged.trade_id, exit_price=91.0)
    snap2 = await risk.get_or_create_state(
        strategy_key="sahil_5param", style_profile="swing_core"
    )
    assert snap2.logged_losses_count == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_runtime_state_processes_partial_and_reuses_simulator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AUDIT2-02: runtime._process_paper_ticks includes PARTIAL and reuses paper_simulator."""
    db_file = tmp_path / "audit2_rt_partial.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr("backend.app.services.runtime_state.AsyncSessionLocal", sf)
    monkeypatch.setattr("backend.app.models.database.AsyncSessionLocal", sf)

    async with sf() as session:
        session.add(
            PaperTrade(
                symbol="RTPART",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="swing_core",
                direction="LONG",
                order_type="BUY_STOP",
                entry_price=100.0,
                initial_sl=90.0,
                current_sl=95.0,
                planned_r_rupees=1000.0,
                total_qty=10,
                lot1_qty=5,
                lot2_qty=5,
                lot1_status="CLOSED",
                lot2_status="OPEN",
                behavior_penalty=0,
                status="PARTIAL",
            )
        )
        await session.commit()

    runtime = AppRuntimeState()
    first_sim = runtime.paper_simulator
    seen_syms: list[str] = []

    async def _spy_process(tick: TickEvent, **_kw: Any) -> list[Any]:
        seen_syms.append(tick.trading_symbol)
        return []

    monkeypatch.setattr(first_sim, "process_tick", _spy_process)
    t_ms = int(datetime(2026, 6, 15, 5, 0, tzinfo=UTC).timestamp() * 1000)
    await runtime._process_paper_ticks([TickEvent("NSE", "CASH", "1", "RTPART", t_ms, 99.0)])
    await runtime._process_paper_ticks([TickEvent("NSE", "CASH", "1", "RTPART", t_ms + 1000, 98.0)])
    assert runtime.paper_simulator is first_sim
    assert seen_syms == ["RTPART", "RTPART"]
    await engine.dispose()


def test_mod_bb_pyramid_ready_levels_not_inverted() -> None:
    """AUDIT2-03: mod_bb_pullback pyramid_ready emits valid non-inverted entry/SL/target."""
    # Strong bull series ending with breakout close >= upper BB(20, 1.0 SD) at full ATH
    bull_rows = []
    px = 100.0
    t0_base = datetime(2025, 1, 1, 3, 45, tzinfo=UTC)
    for i in range(60):
        step = 1.0 if i < 58 else 6.0
        o, c = px, px + step
        bull_rows.append(
            {
                "bar_open_time": t0_base + timedelta(days=i),
                "bar_close_time": t0_base + timedelta(days=i, hours=6),
                "open": o,
                "high": c + 1.0,
                "low": o - 0.5,
                "close": c,
                "volume": 100_000.0 + i * 2000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
        px = c
    bull_df = pd.DataFrame(bull_rows)
    row_long = _eval_mod_bb_pullback(
        symbol="PYR",
        segment="CASH",
        style=StyleProfile.POSITIONAL,
        direction="LONG",
        exec_df=bull_df,
        monthly_df=bull_df,
        weekly_df=bull_df,
        daily_df=bull_df,
        ca_warning=None,
    )
    assert row_long["pyramid_ready"] is True
    assert row_long["entry_price"] > row_long["stop_loss"]
    assert row_long["lot1_target"] > row_long["entry_price"]

    # BacktestEngine parity check + bar opening at entry fills without gap_chase_rejected
    next_open = float(row_long["entry_price"])
    ext_rows = list(bull_rows)
    ext_rows.append(
        {
            "bar_open_time": t0_base + timedelta(days=60),
            "bar_close_time": t0_base + timedelta(days=60, hours=6),
            "open": next_open,
            "high": next_open + 3.0,
            "low": next_open - 1.0,
            "close": next_open + 2.0,
            "volume": 150_000.0,
            "oi": 0.0,
            "is_closed": True,
            "source": "GROWW_HIST",
        }
    )
    ext_df = pd.DataFrame(ext_rows)
    rep = BacktestEngine().run(
        symbol="PYR",
        segment="CASH",
        strategy_key="mod_bb_pullback",
        style=StyleProfile.POSITIONAL,
        trend_df=ext_df,
        momentum_df=ext_df,
        exec_df=ext_df,
        warmup_bars=59,
        run_mc=False,
    )
    assert rep.overview["diagnostic"]["gap_chase_rejected_count"] == 0
    assert rep.open_position_mtm is not None or len(rep.list_of_trades) >= 1

    # SHORT mirror check
    bear_df = _bear_trend_df(60, start=300.0, step=-1.0)
    bear_df.loc[59, "close"] = float(bear_df.loc[58, "close"]) - 8.0
    bear_df.loc[59, "low"] = float(bear_df.loc[59, "close"]) - 1.0
    row_short = _eval_mod_bb_pullback(
        symbol="PYRS",
        segment="CASH",
        style=StyleProfile.POSITIONAL,
        direction="SHORT",
        exec_df=bear_df,
        monthly_df=bear_df,
        weekly_df=bear_df,
        daily_df=bear_df,
        ca_warning=None,
    )
    assert row_short["pyramid_ready"] is True
    assert row_short["entry_price"] < row_short["stop_loss"]
    assert row_short["lot1_target"] < row_short["entry_price"]


def test_risk_size_preview_rejects_inverted_direction_sl() -> None:
    """AUDIT2-04: /api/v1/risk/size-preview returns HTTP 422 on inverted direction vs SL."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.include_router(risk_router.router)
    with TestClient(app) as client:
        r_long = client.post(
            "/api/v1/risk/size-preview",
            json={
                "direction": "LONG",
                "entry_price": 100.0,
                "stop_loss": 110.0,
                "segment": "CASH",
            },
        )
        r_short = client.post(
            "/api/v1/risk/size-preview",
            json={
                "direction": "SHORT",
                "entry_price": 100.0,
                "stop_loss": 90.0,
                "segment": "CASH",
            },
        )
    assert r_long.status_code == 422
    assert r_short.status_code == 422


def test_rebuild_feed_and_poller_preserves_quote_poller_instance() -> None:
    """AUDIT2-05: _rebuild_feed_and_poller mutates active quote_poller adapter in place."""
    from backend.app.brokers.mock_adapter import MockBrokerAdapter

    runtime = AppRuntimeState()
    old_poller = runtime.quote_poller
    assert old_poller is not None
    new_adapter = MockBrokerAdapter()
    runtime.adapter = new_adapter
    runtime._rebuild_feed_and_poller()
    assert runtime.quote_poller is old_poller
    assert runtime.quote_poller._adapter is new_adapter


@pytest.mark.asyncio
async def test_paper_simulator_gap_chase_cancels_pending_order(tmp_path: Path) -> None:
    """AUDIT2-06: Adverse gap > 0.5R cancels PENDING order with GAP_CHASE_REJECTED."""
    db_file = tmp_path / "audit2_gap_chase.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    risk = RiskEngineService(session_factory=sf)
    sim = PaperTradingSimulator(session_factory=sf, risk_engine=risk)

    staged = await sim.stage_order(
        PaperOrderStageRequest(
            symbol="GAPSYM",
            segment="CASH",
            strategy_key="sahil_5param",
            style_profile="swing_core",
            direction="LONG",
            order_type="BUY_STOP",
            trigger_price=100.0,
            initial_sl=90.0,
            lot1_target=120.0,
        ),
        total_capital=1_000_000.0,
    )
    t_ms = int(datetime(2026, 6, 15, 4, 0, tzinfo=UTC).timestamp() * 1000)
    ups = await sim.process_tick(TickEvent("NSE", "CASH", "1", "GAPSYM", t_ms, 106.0))
    assert len(ups) == 1
    assert ups[0].status == "CANCELLED"
    async with sf() as session:
        row = (
            await session.execute(select(PaperTrade).where(PaperTrade.id == staged.trade_id))
        ).scalar_one()
    assert row.status == "CANCELLED"
    assert "GAP_CHASE_REJECTED" in (row.capa_notes or "")
    await engine.dispose()


def test_lot2_trail_skips_redundant_exec_parquet_reads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AUDIT2-07: Unchanged exec_tf Parquet mtime/size skips redundant read_candles calls."""
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "lake_sig"))
    daily_df, hourly_df = _daily_and_1h_pair(tmp_path)
    write_candles(daily_df, "NSE", "CASH", "1D", "SIGCACHE")
    write_candles(hourly_df, "NSE", "CASH", "1H", "SIGCACHE")

    from backend.app.journal import paper_simulator as ps_mod

    orig_read = ps_mod.read_candles
    calls_1h = 0

    def _spy_read(exchange: str, segment: str, interval: str, symbol: str) -> pd.DataFrame:
        nonlocal calls_1h
        if interval == "1H":
            calls_1h += 1
        return orig_read(exchange, segment, interval, symbol)

    trade = PaperTrade(
        id=99,
        symbol="SIGCACHE",
        segment="CASH",
        strategy_key="sahil_5param",
        style_profile="swing_core",
        direction="LONG",
        order_type="BUY_STOP",
        entry_price=1000.0,
        initial_sl=990.0,
        current_sl=990.0,
        planned_r_rupees=1000.0,
        total_qty=20,
        lot1_qty=10,
        lot2_qty=10,
        lot1_status="CLOSED",
        lot2_status="OPEN",
        lot1_exit_time_utc=hourly_df["bar_close_time"].iloc[0].to_pydatetime(),
        five_param_snapshot_json=json.dumps({"tick_size": 0.05}),
        status="OPEN",
    )
    sim = PaperTradingSimulator()
    with patch.object(ps_mod, "read_candles", side_effect=_spy_read):
        PaperTradingSimulator._maybe_ratchet_lot2_sl(
            trade=trade,
            exchange="NSE",
            daily_atr_cache=sim._daily_atr_cache,
            exec_sig_cache=sim._exec_parquet_sig_cache,
        )
        PaperTradingSimulator._maybe_ratchet_lot2_sl(
            trade=trade,
            exchange="NSE",
            daily_atr_cache=sim._daily_atr_cache,
            exec_sig_cache=sim._exec_parquet_sig_cache,
        )
    assert calls_1h == 1


def test_excel_monthly_heatmap_naive_utc_and_cv_formula(tmp_path: Path) -> None:
    """AUDIT2-08: Naive UTC 2026-03-31 20:00 buckets into 2026-04 IST & CV formula fixed."""
    import openpyxl

    trade = PaperTrade(
        id=1,
        symbol="XLS",
        segment="CASH",
        strategy_key="sahil_5param",
        style_profile="positional",
        direction="LONG",
        order_type="BUY_STOP",
        entry_time_utc=datetime(2026, 3, 25, 4, 0, 0),
        entry_price=100.0,
        initial_sl=90.0,
        current_sl=90.0,
        planned_r_rupees=1000.0,
        total_qty=10,
        lot1_qty=5,
        lot2_qty=5,
        lot2_exit_price=110.0,
        lot2_exit_time_utc=datetime(2026, 3, 31, 20, 0, 0),  # naive UTC -> 2026-04-01 01:30 IST
        gross_pnl=100.0,
        total_charges=10.0,
        net_pnl=90.0,
        realized_r=0.09,
        behavior_penalty=0,
        status="CLOSED",
    )
    out = export_journal_workbook(
        trades=[trade],
        risk_states=[],
        risk_audit_logs=[],
        output_path=tmp_path / "journal_audit2.xlsx",
    )
    wb = openpyxl.load_workbook(out, data_only=False)
    heat = wb["Monthly_Heatmap"]
    assert heat["A2"].value == "2026-04"
    audit = wb["12_Metric_Audit"]
    assert str(audit["B14"].value).startswith('=IF(B2<2,"Insufficient Data",')
