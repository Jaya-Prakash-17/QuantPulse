"""Regression tests for Final Audit Remediation (P0-2, P0-3, P1-1..P1-5, P2-1)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.backtest.engine import BacktestEngine
from backend.app.backtest.monte_carlo import MonteCarloResult
from backend.app.brokers.base import TickEvent
from backend.app.core.config import settings
from backend.app.journal.paper_simulator import PaperOrderStageRequest, PaperTradingSimulator
from backend.app.models.database import ensure_database_schema
from backend.app.models.tables import PaperTrade, ScreenerSignal
from backend.app.risk.circuit_breaker import RiskEngineService
from backend.app.routers import paper as paper_router
from backend.app.routers import screener as screener_router
from backend.app.services.candle_aggregator import CandleAggregator, align_bar_bounds_utc
from backend.app.storage.parquet_store import write_candles
from backend.app.strategy.runner_trail import compute_runner_trail_stop
from backend.app.strategy.sahil_5param import StrategySignalResult, StyleProfile
from backend.app.strategy.swing_scanners import _base_row, evaluate_scanner_strategy

IST = ZoneInfo("Asia/Kolkata")


def _trend_df(n: int, *, start: float, step: float, start_dt: datetime) -> pd.DataFrame:
    rows = []
    px = start
    for i in range(n):
        t0 = start_dt + timedelta(days=i)
        t1 = t0 + timedelta(hours=6)
        o = px
        c = px + step
        hi = max(o, c) + 1.5
        lo = min(o, c) - 1.5
        rows.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t1,
                "open": o,
                "high": hi,
                "low": lo,
                "close": c,
                "volume": 100_000.0 + i * 2000.0,
                "oi": 50_000.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
        px = c
    return pd.DataFrame(rows)


def _daily_wide(dates: list[date], ohlc: tuple[float, float, float, float]) -> pd.DataFrame:
    o, h, lo, c = ohlc
    return pd.DataFrame(
        [
            {
                "bar_open_time": datetime(d.year, d.month, d.day, 3, 45, tzinfo=UTC),
                "bar_close_time": datetime(d.year, d.month, d.day, 10, 0, tzinfo=UTC),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 50_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
            for d in dates
        ]
    )


def _hourly_seq(
    start_dt: datetime, rows: list[tuple[float, float, float, float]]
) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "bar_open_time": start_dt + timedelta(hours=i),
                "bar_close_time": start_dt + timedelta(hours=i + 1),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 5_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
            for i, (o, h, lo, c) in enumerate(rows)
        ]
    )


@pytest.mark.asyncio
async def test_paper_stage_endpoint_returns_409_at_max_concurrent_positions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-2: POST /api/v1/paper/stage enforces DB PENDING/OPEN/PARTIAL count -> HTTP 409."""
    db_file = tmp_path / "paper_cap_api.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    monkeypatch.setattr("backend.app.models.database.AsyncSessionLocal", sf)
    monkeypatch.setattr(paper_router, "AsyncSessionLocal", sf)
    monkeypatch.setattr(
        paper_router,
        "resolve_contract_lot_size",
        lambda symbol, segment, explicit_lot_size=None: (1, "MOCK", None),
    )

    cap = settings.risk.max_concurrent_positions
    async with sf() as session:
        for i in range(cap):
            st = ("PENDING", "OPEN", "PARTIAL")[i % 3]
            session.add(
                PaperTrade(
                    symbol=f"ACT{i}",
                    segment="CASH",
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    direction="LONG",
                    order_type="BUY_STOP",
                    entry_price=100.0,
                    initial_sl=90.0,
                    current_sl=90.0,
                    planned_r_rupees=1900.0,
                    total_qty=10,
                    lot1_qty=5,
                    lot2_qty=5,
                    lot1_status="PENDING",
                    lot2_status="PENDING",
                    behavior_penalty=0,
                    status=st,
                )
            )
        await session.commit()

    app = FastAPI()
    app.include_router(paper_router.router)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/paper/stage",
            json={
                "symbol": "OVERFLOW",
                "segment": "CASH",
                "strategy_key": "sahil_5param",
                "style_profile": "swing_core",
                "direction": "LONG",
                "order_type": "BUY_STOP",
                "trigger_price": 100.0,
                "initial_sl": 90.0,
                "lot1_target": 115.0,
                "total_capital": 1_000_000.0,
            },
        )
    assert resp.status_code == 409
    assert "MAX_CONCURRENT_POSITIONS" in resp.json()["detail"]
    await engine.dispose()


@pytest.mark.asyncio
async def test_paper_stage_ttl_persists_and_expires_with_ttl_expired(tmp_path: Path) -> None:
    """P1-1: explicit expires_at_utc, ttl_minutes, and intraday 15:30 IST default expire cleanly."""
    db_file = tmp_path / "paper_ttl_remed.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    risk = RiskEngineService(session_factory=sf)
    sim = PaperTradingSimulator(session_factory=sf, risk_engine=risk)

    explicit_exp = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    s1 = await sim.stage_order(
        PaperOrderStageRequest(
            symbol="EXP1",
            segment="CASH",
            strategy_key="sahil_5param",
            style_profile="swing_core",
            direction="LONG",
            order_type="BUY_STOP",
            trigger_price=110.0,
            initial_sl=90.0,
            expires_at_utc=explicit_exp,
        ),
        total_capital=1_000_000.0,
    )
    s2 = await sim.stage_order(
        PaperOrderStageRequest(
            symbol="EXP2",
            segment="CASH",
            strategy_key="sahil_5param",
            style_profile="swing_core",
            direction="LONG",
            order_type="BUY_STOP",
            trigger_price=110.0,
            initial_sl=90.0,
            ttl_minutes=30,
        ),
        total_capital=1_000_000.0,
    )
    s3 = await sim.stage_order(
        PaperOrderStageRequest(
            symbol="EXP3",
            segment="CASH",
            strategy_key="sahil_5param",
            style_profile="scalping",
            direction="LONG",
            order_type="BUY_STOP",
            trigger_price=110.0,
            initial_sl=90.0,
        ),
        total_capital=1_000_000.0,
    )

    async with sf() as session:
        r1 = (
            await session.execute(select(PaperTrade).where(PaperTrade.id == s1.trade_id))
        ).scalar_one()
        r2 = (
            await session.execute(select(PaperTrade).where(PaperTrade.id == s2.trade_id))
        ).scalar_one()
        r3 = (
            await session.execute(select(PaperTrade).where(PaperTrade.id == s3.trade_id))
        ).scalar_one()

    snap1 = json.loads(r1.five_param_snapshot_json or "{}")
    snap2 = json.loads(r2.five_param_snapshot_json or "{}")
    snap3 = json.loads(r3.five_param_snapshot_json or "{}")
    assert datetime.fromisoformat(snap1["expires_at_utc"]) == explicit_exp
    assert snap2["expires_at_utc"] is not None
    dt3_ist = datetime.fromisoformat(snap3["expires_at_utc"]).astimezone(IST)
    assert (dt3_ist.hour, dt3_ist.minute) == (15, 30)

    ups = await sim.process_tick(
        TickEvent(
            exchange="NSE",
            segment="CASH",
            trading_symbol="EXP1",
            exchange_token="1",
            ts_in_millis=int((explicit_exp + timedelta(seconds=1)).timestamp() * 1000),
            ltp=112.0,
        )
    )
    assert len(ups) == 1
    assert ups[0].status == "CANCELLED"
    assert ups[0].warning == "TTL_EXPIRED"
    async with sf() as session:
        r1_after = (
            await session.execute(select(PaperTrade).where(PaperTrade.id == s1.trade_id))
        ).scalar_one()
    assert r1_after.status == "CANCELLED"
    assert "TTL_EXPIRED" in str(r1_after.capa_notes or "")
    await engine.dispose()


def test_paper_simulator_runner_trail_matches_shared_helper_on_1006_dip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-2: Paper _maybe_ratchet_lot2_sl matches BacktestEngine via runner_trail.py."""
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    d_dates = [date(2026, 4, i) for i in range(1, 15)]
    daily_df = _daily_wide(d_dates, (1000.0, 1020.0, 1000.0, 1010.0))

    start_h = datetime(2026, 4, 15, 3, 45, tzinfo=UTC)
    h_rows: list[tuple[float, float, float, float]] = [
        (999.0, 1000.0, 998.0, 999.5),
        (999.5, 1002.0, 999.0, 1001.5),
        (1001.5, 1017.0, 1001.0, 1016.0),
    ]
    for _ in range(7):
        h_rows.append((1015.0, 1016.0, 1014.0, 1015.5))
    h_rows.append((1014.0, 1015.0, 997.0, 1010.0))
    for _ in range(18):
        h_rows.append((1014.0, 1016.0, 1013.0, 1015.0))
    hourly_df = _hourly_seq(start_h, h_rows)

    write_candles(hourly_df, "NSE", "CASH", "1H", "PARITY")
    write_candles(daily_df, "NSE", "CASH", "1D", "PARITY")

    trade_with_daily = PaperTrade(
        symbol="PARITY",
        segment="CASH",
        strategy_key="sahil_5param",
        style_profile="swing_core",
        direction="LONG",
        order_type="BUY_STOP",
        entry_price=1000.10,
        initial_sl=990.0,
        current_sl=990.0,
        planned_r_rupees=1000.0,
        total_qty=20,
        lot1_qty=10,
        lot2_qty=10,
        lot1_status="CLOSED",
        lot2_status="OPEN",
        lot1_exit_time_utc=hourly_df["bar_close_time"].iloc[2].to_pydatetime(),
        five_param_snapshot_json=json.dumps({"tick_size": 0.05}),
        status="OPEN",
    )
    moved_d = PaperTradingSimulator._maybe_ratchet_lot2_sl(trade=trade_with_daily, exchange="NSE")
    assert moved_d is True
    # Daily ATR(5)=20 keeps SL at breakeven 1000.10 (survives 1006.0 dip)
    assert trade_with_daily.current_sl == pytest.approx(1000.10, abs=0.05)
    assert trade_with_daily.current_sl < 1006.0

    # Direct shared helper parity without Daily floor -> SL ~1011.0 (stops out on 1006.0 dip)
    res_no_daily = compute_runner_trail_stop(
        direction="LONG",
        entry_price=1000.10,
        current_sl=990.0,
        lot1_exited=True,
        bars_since_lot1=hourly_df.iloc[2:],
        exec_tf="1H",
        exec_atr5=2.0,
        daily_atr5_floor=None,
        tick_size=0.05,
    )
    assert res_no_daily.should_ratchet is True
    assert res_no_daily.new_sl == pytest.approx(1011.0, abs=0.1)
    assert res_no_daily.new_sl > 1006.0


@pytest.mark.asyncio
async def test_ema_score_leader_short_symmetry_invariant_and_di_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-3 + P1-3: Bullish never fires SHORT, bearish fires valid SHORT, DI persists."""
    start_dt = datetime(2025, 1, 1, 3, 45, tzinfo=UTC)
    bull_df = _trend_df(80, start=100.0, step=2.0, start_dt=start_dt)
    bear_df = _trend_df(80, start=300.0, step=-2.0, start_dt=start_dt)

    # 3/3 bullish stock scanned SHORT must NEVER emit SIGNAL_FIRED
    bull_short = evaluate_scanner_strategy(
        strategy_key="ema_score_leader",
        symbol="BULL",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        direction="SHORT",
        trend_df=bull_df,
        momentum_df=bull_df,
        exec_df=bull_df,
        monthly_df=bull_df,
        weekly_df=bull_df,
        daily_df=bull_df,
    )
    assert bull_short["status"] != "SIGNAL_FIRED"
    assert bull_short["is_confirmed_entry"] is False
    assert bull_short["plus_di"] is not None
    assert bull_short["minus_di"] is not None

    # 3/3 bearish stock scanned SHORT produces SIGNAL_FIRED with SL > close > target
    bear_short = evaluate_scanner_strategy(
        strategy_key="ema_score_leader",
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
    close_bear = float(bear_df["close"].iloc[-1])
    assert bear_short["status"] == "SIGNAL_FIRED"
    assert bear_short["stop_loss"] > close_bear > bear_short["lot1_target"]
    assert bear_short["plus_di"] is not None
    assert bear_short["minus_di"] is not None

    # Invariant guard: SIGNAL_FIRED with null SL/target downgraded to EXCLUDED
    guarded = _base_row(
        symbol="BAD",
        segment="CASH",
        strategy_key="ema_score_leader",
        style=StyleProfile.POSITIONAL,
        direction="SHORT",
        status="SIGNAL_FIRED",
        rejection_reason=None,
        tf_score=3,
        adx_val=30.0,
        rsi_val=50.0,
        atr_val=2.0,
        obv_status="PASS",
        pa_tag="TEST",
        entry_px=100.0,
        sl_px=None,
        target_px=None,
        bar_close_iso=datetime(2026, 1, 1, 10, 0, tzinfo=UTC).isoformat(),
        is_confirmed=True,
        ca_warning=None,
    )
    assert guarded["status"] == "EXCLUDED"
    assert guarded["is_confirmed_entry"] is False

    # Confirm non-null DI persists in all 5 scanner evaluators
    for skey in (
        "sahil_5param",
        "adx_3atr_swing",
        "mod_bb_pullback",
        "range_retest",
        "ema_score_leader",
    ):
        row = evaluate_scanner_strategy(
            strategy_key=skey,
            symbol="BULL",
            segment="FNO",
            style=StyleProfile.POSITIONAL,
            direction="LONG",
            trend_df=bull_df,
            momentum_df=bull_df,
            exec_df=bull_df,
            monthly_df=bull_df,
            weekly_df=bull_df,
            daily_df=bull_df,
        )
        assert row["plus_di"] is not None and np.isfinite(row["plus_di"])
        assert row["minus_di"] is not None and np.isfinite(row["minus_di"])

    # Confirm ScreenerSignal DB persistence via /api/v1/screener/scan
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "lake"))
    write_candles(bear_df, "NSE", "FNO", "1D", "BEAR")
    write_candles(bear_df, "NSE", "FNO", "1W", "BEAR")
    write_candles(bear_df, "NSE", "FNO", "1M", "BEAR")

    db_file = tmp_path / "screener_di.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(eng)
    sf = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("backend.app.models.database.AsyncSessionLocal", sf)
    monkeypatch.setattr(screener_router, "AsyncSessionLocal", sf)
    monkeypatch.setattr(
        screener_router,
        "get_fno_lot_map",
        lambda symbols=None: {
            "BEAR": {
                "lot_size": 100,
                "next_lot_size": None,
                "effective_month": "DEC-26",
                "source": "GROWW_HIST",
            }
        },
    )
    app = FastAPI()
    app.include_router(screener_router.router)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/screener/scan",
            json={
                "exchange": "NSE",
                "segment": "FNO",
                "strategy_key": "ema_score_leader",
                "style_profile": "positional",
                "symbols": ["BEAR"],
                "directions": ["SHORT"],
                "persist": True,
            },
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["persisted_count"] == 1
    assert body["signals"][0]["plus_di"] is not None
    assert body["signals"][0]["minus_di"] is not None
    async with sf() as session:
        saved = (await session.execute(select(ScreenerSignal))).scalars().all()
    assert len(saved) == 1
    assert saved[0].plus_di is not None
    assert saved[0].minus_di is not None
    await eng.dispose()


def test_candle_aggregator_clamps_final_1h_bar_to_1530_ist_and_flushes() -> None:
    """P1-5: Tick at 15:16 IST creates 15:15-15:30 IST bar and flushes at 15:30:01 IST."""
    ts_1516_ist = datetime(2026, 6, 15, 15, 16, 0, tzinfo=IST)
    ts_ms = int(ts_1516_ist.timestamp() * 1000)

    b_open, b_close = align_bar_bounds_utc(ts_ms, "1H")
    assert b_open.astimezone(IST).hour == 15 and b_open.astimezone(IST).minute == 15
    assert b_close.astimezone(IST).hour == 15 and b_close.astimezone(IST).minute == 30

    agg = CandleAggregator(intervals=("1H",))
    closed_initial = agg.process_tick(
        TickEvent("NSE", "CASH", "2885", "RELIANCE", ts_ms, 2900.0),
        local_epoch_ms=ts_ms,
    )
    assert closed_initial == []
    forming = agg.get_forming_bar(
        exchange="NSE", segment="CASH", interval="1H", trading_symbol="RELIANCE"
    )
    assert forming is not None
    assert forming.bar_close_time.astimezone(IST).hour == 15
    assert forming.bar_close_time.astimezone(IST).minute == 30

    # Before 15:30:00 IST -> not flushed
    assert agg.flush_expired_bars(datetime(2026, 6, 15, 15, 29, 59, tzinfo=IST)) == []
    # At 15:30:01 IST -> emitted and removed immediately
    flushed = agg.flush_expired_bars(datetime(2026, 6, 15, 15, 30, 1, tzinfo=IST))
    assert len(flushed) == 1
    assert flushed[0].trading_symbol == "RELIANCE"
    assert flushed[0].bar_close_time.astimezone(IST).strftime("%H:%M:%S") == "15:30:00"
    assert agg.get_forming_bar(
        exchange="NSE", segment="CASH", interval="1H", trading_symbol="RELIANCE"
    ) is None

    # Stray post-close tick at 15:30:02 IST must NOT re-open the flushed bar or emit duplicate
    ts_153002_ist = datetime(2026, 6, 15, 15, 30, 2, tzinfo=IST)
    ts_153002_ms = int(ts_153002_ist.timestamp() * 1000)
    dup_bounds = agg.process_tick(
        TickEvent("NSE", "CASH", "2885", "RELIANCE", ts_153002_ms, 2901.0),
        local_epoch_ms=ts_153002_ms,
    )
    assert dup_bounds == []
    assert agg.get_forming_bar(
        exchange="NSE", segment="CASH", interval="1H", trading_symbol="RELIANCE"
    ) is None
    assert agg.flush_expired_bars(datetime(2026, 6, 15, 15, 35, 0, tzinfo=IST)) == []


@pytest.mark.asyncio
async def test_expire_stale_pending_orders_without_ticks(tmp_path: Path) -> None:
    """Silent-feed TTL sweep cancels overdue PENDING orders with TTL_EXPIRED and zero ticks."""
    db_file = tmp_path / "paper_silent_ttl.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    risk = RiskEngineService(session_factory=sf)
    sim = PaperTradingSimulator(session_factory=sf, risk_engine=risk)

    exp_ts = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    staged = await sim.stage_order(
        PaperOrderStageRequest(
            symbol="SILENT",
            segment="CASH",
            strategy_key="sahil_5param",
            style_profile="swing_core",
            direction="LONG",
            order_type="BUY_STOP",
            trigger_price=110.0,
            initial_sl=90.0,
            expires_at_utc=exp_ts,
        ),
        total_capital=1_000_000.0,
    )
    # Before expiry -> untouched
    assert await sim.expire_stale_pending_orders(exp_ts - timedelta(seconds=1)) == []
    # At/after expiry with zero incoming ticks -> CANCELLED (TTL_EXPIRED)
    swept = await sim.expire_stale_pending_orders(exp_ts + timedelta(seconds=5))
    assert len(swept) == 1
    assert swept[0].trade_id == staged.trade_id
    assert swept[0].status == "CANCELLED"
    assert swept[0].warning == "TTL_EXPIRED"
    async with sf() as session:
        row = (
            await session.execute(select(PaperTrade).where(PaperTrade.id == staged.trade_id))
        ).scalar_one()
    assert row.status == "CANCELLED"
    assert "TTL_EXPIRED" in str(row.capa_notes or "")
    await engine.dispose()


def test_monte_carlo_uses_initial_tier_matching_one_r_after_streak_mutation() -> None:
    """P2-1: one_r_rupees passed to run_monte_carlo equals initial_capital / mc_oas."""
    # Generate 40 consecutive losing trades -> mutates live tier (logged_losses >= 30)
    dates = [date(2025, 1, 1) + timedelta(days=i) for i in range(90)]
    recs = []
    pre_sigs: dict[int, StrategySignalResult] = {}
    for i, d in enumerate(dates):
        t0 = datetime(d.year, d.month, d.day, 3, 45, tzinfo=UTC)
        t1 = datetime(d.year, d.month, d.day, 10, 0, tzinfo=UTC)
        if i % 2 == 0:
            # Signal bar
            recs.append(
                {
                    "bar_open_time": t0,
                    "bar_close_time": t1,
                    "open": 100.0,
                    "high": 101.0,
                    "low": 99.0,
                    "close": 100.0,
                    "volume": 10_000.0,
                    "oi": 0.0,
                    "is_closed": True,
                    "source": "GROWW_HIST",
                }
            )
            pre_sigs[i] = StrategySignalResult(
                symbol="MCTIER",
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
                stop_loss=90.0,
                lot1_target=120.0,
                bar_close_time_utc=pd.Timestamp(t1),
            )
        else:
            # Triggers entry at 100 and stops out at 90
            recs.append(
                {
                    "bar_open_time": t0,
                    "bar_close_time": t1,
                    "open": 99.0,
                    "high": 102.0,
                    "low": 88.0,
                    "close": 89.0,
                    "volume": 10_000.0,
                    "oi": 0.0,
                    "is_closed": True,
                    "source": "GROWW_HIST",
                }
            )
    df = pd.DataFrame(recs)
    captured: dict[str, Any] = {}

    def _spy_mc(*args: Any, **kwargs: Any) -> MonteCarloResult:
        captured.update(kwargs)
        return MonteCarloResult(
            n_runs=kwargs["n_runs"],
            mode=kwargs["mode"],
            sizing_mode="fixed_R",
            random_seed=kwargs["random_seed"],
            initial_capital=kwargs["initial_capital"],
            horizon_trades=len(args[0]),
            terminal_p5=0.0,
            terminal_p25=0.0,
            terminal_p50=0.0,
            terminal_p75=0.0,
            terminal_p95=0.0,
            equity_band_p5=[0.0],
            equity_band_p50=[0.0],
            equity_band_p95=[0.0],
            max_drawdown_p95_pct=0.0,
            max_drawdown_p99_pct=0.0,
            sim_p_alert_streak=0.0,
            sim_p_react_streak=0.0,
            sim_p_quit_streak=0.0,
            methodology_note="spy",
        )

    init_cap = 1_000_000.0
    with patch("backend.app.backtest.engine.run_monte_carlo", side_effect=_spy_mc):
        BacktestEngine().run(
            symbol="MCTIER",
            segment="CASH",
            style=StyleProfile.POSITIONAL,
            trend_df=df,
            momentum_df=df,
            exec_df=df,
            initial_capital=init_cap,
            warmup_bars=0,
            mc_runs=1_000,
            precomputed_signals=pre_sigs,
            simulate_circuit_breaker=True,
        )

    assert captured["oas"] == 520
    assert captured["one_r_rupees"] == pytest.approx(init_cap / captured["oas"], abs=1e-6)
