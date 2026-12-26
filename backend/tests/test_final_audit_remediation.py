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
from backend.app.core.exceptions import RiskCircuitBreakerError
from backend.app.indicators.technical import atr, round_to_tick
from backend.app.journal.paper_simulator import PaperOrderStageRequest, PaperTradingSimulator
from backend.app.models.database import ensure_database_schema
from backend.app.models.tables import PaperTrade, ScreenerSignal
from backend.app.risk.circuit_breaker import CircuitState, RiskEngineService
from backend.app.routers import backtest as backtest_router
from backend.app.routers import paper as paper_router
from backend.app.routers import screener as screener_router
from backend.app.services.candle_aggregator import CandleAggregator, align_bar_bounds_utc
from backend.app.services.runtime_state import AppRuntimeState
from backend.app.storage.parquet_store import write_candles
from backend.app.strategy.runner_trail import compute_runner_trail_stop
from backend.app.strategy.sahil_5param import (
    Sahil5ParamStrategy,
    SahilParams,
    StrategySignalResult,
    StyleProfile,
)
from backend.app.strategy.swing_scanners import _base_row, evaluate_scanner_strategy
from backend.data import heal_engine as heal_engine_mod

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


@pytest.mark.asyncio
async def test_paper_stage_direction_sl_target_order_type_invariants(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0-1: Direction vs SL / Target / order_type invariants raise ValueError (HTTP 422)."""
    db_file = tmp_path / "paper_invariants.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    risk = RiskEngineService(session_factory=sf)
    sim = PaperTradingSimulator(session_factory=sf, risk_engine=risk)

    bad_cases = [
        ("LONG", "BUY_STOP", 100.0, 100.0, 120.0),   # SL == entry
        ("LONG", "BUY_STOP", 100.0, 105.0, 120.0),   # SL > entry
        ("LONG", "BUY_STOP", 100.0, 95.0, 99.0),     # inverted target
        ("LONG", "SELL_STOP", 100.0, 95.0, 120.0),   # mismatched order_type
        ("SHORT", "SELL_STOP", 100.0, 100.0, 80.0),  # SL == entry
        ("SHORT", "SELL_STOP", 100.0, 95.0, 80.0),   # SL < entry
        ("SHORT", "SELL_STOP", 100.0, 105.0, 101.0), # inverted target
        ("SHORT", "BUY_LIMIT", 100.0, 105.0, 80.0),  # mismatched order_type
    ]
    for direction, otype, trig, sl, tgt in bad_cases:
        with pytest.raises(ValueError):
            await sim.stage_order(
                PaperOrderStageRequest(
                    symbol="INVSYM",
                    segment="CASH",
                    strategy_key="sahil_5param",
                    style_profile="swing_core",
                    direction=direction,
                    order_type=otype,
                    trigger_price=trig,
                    initial_sl=sl,
                    lot1_target=tgt,
                ),
                total_capital=1_000_000.0,
            )

    monkeypatch.setattr("backend.app.models.database.AsyncSessionLocal", sf)
    monkeypatch.setattr(paper_router, "AsyncSessionLocal", sf)
    monkeypatch.setattr(
        paper_router,
        "resolve_contract_lot_size",
        lambda symbol, segment, explicit_lot_size=None: (1, "MOCK", None),
    )
    app = FastAPI()
    app.include_router(paper_router.router)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/paper/stage",
            json={
                "symbol": "INVSYM",
                "segment": "CASH",
                "strategy_key": "sahil_5param",
                "style_profile": "swing_core",
                "direction": "LONG",
                "order_type": "SELL_STOP",
                "trigger_price": 100.0,
                "initial_sl": 95.0,
                "lot1_target": 115.0,
                "total_capital": 1_000_000.0,
            },
        )
    assert resp.status_code == 422
    await engine.dispose()


@pytest.mark.asyncio
async def test_close_open_positions_while_quit_active(tmp_path: Path) -> None:
    """P1-1: Already-open positions close cleanly via tick & manual close under QUIT lock."""
    db_file = tmp_path / "paper_quit_close.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    risk = RiskEngineService(session_factory=sf)
    sim = PaperTradingSimulator(session_factory=sf, risk_engine=risk)

    # Stage & fill 3 open trades before QUIT triggers
    staged_ids: list[int] = []
    for sym in ("Q1", "Q2", "Q3"):
        u = await sim.stage_order(
            PaperOrderStageRequest(
                symbol=sym,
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
        staged_ids.append(u.trade_id)
        t_fill = int(datetime(2026, 6, 15, 4, 0, tzinfo=UTC).timestamp() * 1000)
        await sim.process_tick(TickEvent("NSE", "CASH", "1", sym, t_fill, 100.1))

    # Push streak to 51 (1 loss away from QUIT at 52 for 21% tier)
    for _ in range(51):
        await risk.record_closed_trade(
            strategy_key="sahil_5param", style_profile="swing_core", net_pnl=-500.0
        )

    # Trade 1 stops out -> trips QUIT
    t_stop1 = int(datetime(2026, 6, 15, 5, 0, tzinfo=UTC).timestamp() * 1000)
    await sim.process_tick(TickEvent("NSE", "CASH", "1", "Q1", t_stop1, 89.0))
    snap_q1 = await risk.get_or_create_state(
        strategy_key="sahil_5param", style_profile="swing_core"
    )
    assert snap_q1.circuit_state == CircuitState.QUIT
    assert snap_q1.size_multiplier == 0.0
    losses_after_q1 = snap_q1.logged_losses_count

    # Trade 2 stops out via process_tick while QUIT is active -> NO RiskCircuitBreakerError
    await sim.process_tick(TickEvent("NSE", "CASH", "1", "Q2", t_stop1 + 60_000, 88.0))
    snap_q2 = await risk.get_or_create_state(
        strategy_key="sahil_5param", style_profile="swing_core"
    )
    assert snap_q2.circuit_state == CircuitState.QUIT
    assert snap_q2.size_multiplier == 0.0
    assert snap_q2.logged_losses_count == losses_after_q1 + 1

    # Trade 3 closes manually with a WIN while QUIT is active -> STILL QUIT, 0.0R!
    await sim.close_trade_manually(trade_id=staged_ids[2], exit_price=115.0)
    snap_q3 = await risk.get_or_create_state(
        strategy_key="sahil_5param", style_profile="swing_core"
    )
    assert snap_q3.circuit_state == CircuitState.QUIT
    assert snap_q3.size_multiplier == 0.0

    # New staging MUST still raise RiskCircuitBreakerError
    with pytest.raises(RiskCircuitBreakerError, match="QUIT"):
        await sim.stage_order(
            PaperOrderStageRequest(
                symbol="BLOCKED",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="swing_core",
                direction="LONG",
                order_type="BUY_STOP",
                trigger_price=100.0,
                initial_sl=90.0,
            ),
            total_capital=1_000_000.0,
        )
    await engine.dispose()


def test_yfinance_fetcher_clamps_1515_1h_bar_to_1530_ist() -> None:
    """P1-3: YFinanceHistoryFetcher clamps 15:15 IST 1H bar to 15:30 IST & keeps at 15:35 IST."""
    ts_1515_ist = datetime(2026, 6, 15, 15, 15, tzinfo=IST)
    idx = pd.DatetimeIndex([ts_1515_ist], name="Datetime")
    mock_raw = pd.DataFrame(
        {
            "Open": [2900.0],
            "High": [2910.0],
            "Low": [2895.0],
            "Close": [2905.0],
            "Volume": [100000.0],
        },
        index=idx,
    )

    class _FakeTicker:
        def __init__(self, _sym: str) -> None:
            pass

        def history(self, **_kwargs: Any) -> pd.DataFrame:
            return mock_raw

    class _FakeDatetime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            ref = datetime(2026, 6, 15, 15, 35, tzinfo=IST)
            return ref.astimezone(tz) if tz is not None else ref.replace(tzinfo=None)

    fetcher = heal_engine_mod.YFinanceHistoryFetcher(
        ticker_factory=_FakeTicker, max_retries=1, base_delay_sec=0.0
    )
    with patch.object(heal_engine_mod, "datetime", _FakeDatetime):
        df = fetcher.fetch_history(
            symbol="RELIANCE",
            interval="1H",
            start_date=date(2026, 6, 15),
            end_date=date(2026, 6, 15),
        )
    assert len(df) == 1
    bar_close_ist = pd.Timestamp(df["bar_close_time"].iloc[0]).tz_convert(IST)
    assert (bar_close_ist.hour, bar_close_ist.minute, bar_close_ist.second) == (15, 30, 0)


@pytest.mark.asyncio
async def test_screener_scan_does_not_persist_excluded_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-4: /api/v1/screener/scan persists SIGNAL_FIRED but never EXCLUDED rows."""
    db_file = tmp_path / "screener_excl.db"
    eng = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(eng)
    sf = async_sessionmaker(eng, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr("backend.app.models.database.AsyncSessionLocal", sf)
    monkeypatch.setattr(screener_router, "AsyncSessionLocal", sf)
    monkeypatch.setattr(screener_router, "get_split_suspect_symbols", lambda: set())
    monkeypatch.setattr(
        screener_router,
        "get_fno_lot_map",
        lambda symbols=None: {},
    )

    now_iso = datetime(2026, 6, 15, 10, 0, tzinfo=UTC).isoformat()

    def _fake_scan_sync(**kwargs: Any) -> list[dict[str, Any]]:
        sym = kwargs["symbol"]
        if sym == "EXCL":
            return [
                _base_row(
                    symbol="EXCL",
                    segment="CASH",
                    strategy_key="ema_score_leader",
                    style=StyleProfile.POSITIONAL,
                    direction="SHORT",
                    status="SIGNAL_FIRED",
                    rejection_reason=None,
                    tf_score=3,
                    adx_val=30.0,
                    rsi_val=45.0,
                    atr_val=2.0,
                    obv_status="PASS",
                    pa_tag="TEST",
                    entry_px=100.0,
                    sl_px=None,
                    target_px=None,
                    bar_close_iso=now_iso,
                    is_confirmed=True,
                    ca_warning=None,
                )
            ]
        return [
            _base_row(
                symbol=sym,
                segment="CASH",
                strategy_key="ema_score_leader",
                style=StyleProfile.POSITIONAL,
                direction="LONG",
                status="SIGNAL_FIRED",
                rejection_reason=None,
                tf_score=3,
                adx_val=30.0,
                rsi_val=45.0,
                atr_val=2.0,
                obv_status="PASS",
                pa_tag="TEST",
                entry_px=100.0,
                sl_px=95.0,
                target_px=110.0,
                bar_close_iso=now_iso,
                is_confirmed=True,
                ca_warning=None,
            )
        ]

    monkeypatch.setattr(screener_router, "_scan_symbol_sync", _fake_scan_sync)
    app = FastAPI()
    app.include_router(screener_router.router)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/screener/scan",
            json={
                "exchange": "NSE",
                "segment": "CASH",
                "strategy_key": "ema_score_leader",
                "style_profile": "positional",
                "symbols": ["EXCL", "GOOD"],
                "directions": ["LONG"],
                "persist": True,
            },
        )
    assert resp.status_code == 200
    assert resp.json()["persisted_count"] == 1
    async with sf() as session:
        rows = (await session.execute(select(ScreenerSignal))).scalars().all()
    assert [r.symbol for r in rows] == ["GOOD"]
    assert all(r.status != "EXCLUDED" for r in rows)
    await eng.dispose()


def test_resolve_active_fno_universe_dynamic_cutoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-5: active_cutoff=None derives cutoff dynamically (90th-pct anchor - 45 days)."""
    monkeypatch.setattr(heal_engine_mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(settings.storage, "data_dir", "data")
    fno_dir = tmp_path / "data" / "parquet" / "NSE" / "FNO" / "1D"
    fno_dir.mkdir(parents=True, exist_ok=True)
    today = date.today()
    recent_dt = today - timedelta(days=2)
    old_dt = today - timedelta(days=120)
    for i in range(10):
        pd.DataFrame({"bar_open_time": [pd.Timestamp(recent_dt, tz="UTC")]}).to_parquet(
            fno_dir / f"RECENT{i}.parquet"
        )
    pd.DataFrame({"bar_open_time": [pd.Timestamp(old_dt, tz="UTC")]}).to_parquet(
        fno_dir / "OLD.parquet"
    )
    universe = heal_engine_mod.resolve_active_fno_universe(
        db_path=tmp_path / "missing.db", active_cutoff=None, include_indices=False
    )
    assert universe == [f"RECENT{i}" for i in range(10)]


def test_chart_payload_warmup_buffer_returns_ema200_on_first_bar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P2-1: _load_chart_payload_sync(..., limit=100) warms up EMA(200) on 350-bar file."""
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "lake"))
    df_350 = _trend_df(350, start=100.0, step=1.0, start_dt=datetime(2025, 1, 1, 3, 45, tzinfo=UTC))
    write_candles(df_350, "NSE", "CASH", "1D", "WARM")
    runtime = AppRuntimeState()
    payload = screener_router._load_chart_payload_sync(
        runtime=runtime,
        exchange="NSE",
        segment="CASH",
        interval="1D",
        symbol="WARM",
        limit=100,
    )
    candles = payload["candles"]
    assert len(candles) == 100
    assert candles[0]["ema200"] is not None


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


def test_swing_1h_entry_uses_exec_atr_not_daily_floor() -> None:
    """P0: 1H SWING_CORE entry/SL/target use 1H ATR(5); Daily ATR(5) floor is runner-only."""
    # Down-swing then rally gives ADX ~ 71 (in (25, 75]), +DI ~ 30 > 25, -DI ~ 4 < 20, ATR5 ~ 14.
    d_rows = []
    px = 200.0
    d_start = datetime(2026, 2, 1, 3, 45, tzinfo=UTC)
    for i in range(45):
        step = (-5.0 if i % 2 == 0 else 2.0) if i < 30 else (12.0 if i % 3 != 2 else -8.0)
        o = px
        c = px + step
        hi = max(o, c) + 2.0
        lo = min(o, c) - 2.0
        t0 = d_start + timedelta(days=i)
        d_rows.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t0 + timedelta(hours=6),
                "open": o,
                "high": hi,
                "low": lo,
                "close": c,
                "volume": 500_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
        px = c
    daily_df = pd.DataFrame(d_rows)
    daily_atr5 = float(atr(daily_df, 5).iloc[-1])

    # Tight 1H bars strictly after last daily close: gentle rise then 6-bar drop -> RSI(5) <= 30
    h_start = datetime(2026, 3, 20, 3, 45, tzinfo=UTC)
    h_rows = []
    hpx = 200.0
    for i in range(45):
        step = 0.4 if i < 38 else -0.8
        o = hpx
        c = hpx + step
        hi = max(o, c) + 0.6
        lo = min(o, c) - 0.6
        t0 = h_start + timedelta(hours=i)
        h_rows.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t0 + timedelta(hours=1),
                "open": o,
                "high": hi,
                "low": lo,
                "close": c,
                "volume": 50_000.0 + (i * 500.0 if i < 38 else -i * 200.0),
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
        hpx = c
    hourly_df = pd.DataFrame(h_rows)
    hourly_atr5 = float(atr(hourly_df, 5).iloc[-1])
    assert daily_atr5 > 5.0 * hourly_atr5

    sig = Sahil5ParamStrategy().evaluate(
        symbol="SWINGPAR",
        segment="CASH",
        style=StyleProfile.SWING_CORE,
        direction="LONG",
        trend_df=daily_df,
        momentum_df=hourly_df,
        exec_df=hourly_df,
        daily_df=daily_df,
        tick_size=0.05,
    )
    assert sig.status == "SIGNAL_FIRED", f"Unexpected rejection: {sig.rejection_reason}"
    last_h = float(hourly_df["high"].iloc[-1])
    last_l = float(hourly_df["low"].iloc[-1])
    exp_entry = round_to_tick(last_h + hourly_atr5, 0.05)
    exp_sl = round_to_tick(last_l - hourly_atr5, 0.05)
    assert sig.atr_value == pytest.approx(hourly_atr5, abs=0.01)
    assert sig.entry_price == exp_entry
    assert sig.stop_loss == exp_sl
    assert sig.entry_price < last_h + daily_atr5 * 0.5

    # Verify BacktestEngine._eval_fast_bar matches Sahil5ParamStrategy in 100% parity
    engine = BacktestEngine()
    exec_close_ns = (
        pd.to_datetime(hourly_df["bar_close_time"], utc=True)
        .dt.as_unit("ns")
        .astype("int64")
        .to_numpy()
    )
    d_close_ns = (
        pd.to_datetime(daily_df["bar_close_time"], utc=True)
        .dt.as_unit("ns")
        .astype("int64")
        .to_numpy()
    )
    cfg = SahilParams(atr_period=5)
    cache = engine._build_fast_signal_cache(
        strategy_key="sahil_5param",
        style=StyleProfile.SWING_CORE,
        trend_closed=daily_df,
        mom_closed=hourly_df,
        exec_closed=hourly_df,
        atr_series=atr(hourly_df, 5),
        atr_14_series=atr(hourly_df, 14),
        daily_closed=daily_df,
        daily_close_ns=d_close_ns,
        exec_close_ns=exec_close_ns,
        atr_period=5,
        cfg=cfg,
    )
    bt_sig, block = engine._eval_fast_bar(
        symbol="SWINGPAR",
        segment="CASH",
        strategy_key="sahil_5param",
        style=StyleProfile.SWING_CORE,
        directions=("LONG",),
        bar_idx=len(hourly_df) - 1,
        bar_close_t=pd.Timestamp(hourly_df["bar_close_time"].iloc[-1]),
        t_idx=len(daily_df) - 1,
        m_idx=len(hourly_df) - 1,
        tick_size=0.05,
        cache=cache,
        cfg=cfg,
    )
    assert block is None and bt_sig is not None
    assert bt_sig.entry_price == sig.entry_price
    assert bt_sig.stop_loss == sig.stop_loss
    assert bt_sig.lot1_target == sig.lot1_target

    # Runner trail helper STILL enforces max(1H ATR(5), 1D ATR(5)) floor
    trail = compute_runner_trail_stop(
        direction="LONG",
        entry_price=200.0,
        current_sl=195.0,
        lot1_exited=True,
        bars_since_lot1=hourly_df.tail(20),
        exec_tf="1H",
        exec_atr5=hourly_atr5,
        daily_atr5_floor=daily_atr5,
        tick_size=0.05,
    )
    assert trail.effective_atr == pytest.approx(daily_atr5, abs=0.01)


def test_swing_1h_pending_ttl_default_14_bars() -> None:
    """P1: Default max_pending_bars is 14 for 1H, 3 for 1D, and 10 for intraday <=15m."""
    df = _trend_df(40, start=100.0, step=1.0, start_dt=datetime(2026, 1, 1, 3, 45, tzinfo=UTC))
    engine = BacktestEngine()
    rep_1h = engine.run(
        symbol="TTL1H",
        segment="FNO",
        style=StyleProfile.SWING_CORE,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        run_mc=False,
    )
    rep_1d = engine.run(
        symbol="TTL1D",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        run_mc=False,
    )
    rep_1m = engine.run(
        symbol="TTL1M",
        segment="FNO",
        style=StyleProfile.SCALPING,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        run_mc=False,
    )
    assert rep_1h.properties["max_pending_bars"] == 14
    assert rep_1d.properties["max_pending_bars"] == 3
    assert rep_1m.properties["max_pending_bars"] == 10


def test_resolve_active_fno_universe_resists_future_outlier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1: 20 symbols ending 2026-12-20 + 1 future outlier 2027-06-01 keeps all 20 valid symbols."""
    monkeypatch.setattr(heal_engine_mod, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(settings.storage, "data_dir", "data")
    fno_dir = tmp_path / "data" / "parquet" / "NSE" / "FNO" / "1D"
    fno_dir.mkdir(parents=True, exist_ok=True)
    for i in range(20):
        pd.DataFrame({"bar_open_time": [pd.Timestamp("2026-12-20", tz="UTC")]}).to_parquet(
            fno_dir / f"SYM{i:02d}.parquet"
        )
    pd.DataFrame({"bar_open_time": [pd.Timestamp("2027-06-01", tz="UTC")]}).to_parquet(
        fno_dir / "CORRUPT.parquet"
    )
    universe = heal_engine_mod.resolve_active_fno_universe(
        db_path=tmp_path / "missing.db", active_cutoff=None, include_indices=False
    )
    expected = {f"SYM{i:02d}" for i in range(20)}
    assert expected.issubset(set(universe))


def test_batch_backtest_forwards_cost_overrides_and_skips_mc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1: BatchBacktestRequest forwards cost_overrides, skips MC, and returns diagnostics."""
    from backend.app.backtest.cost_engine import CostOverrides

    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "lake"))
    dates = [date(2025, 1, 1) + timedelta(days=i) for i in range(60)]
    recs = []
    for i, d in enumerate(dates):
        t0 = datetime(d.year, d.month, d.day, 3, 45, tzinfo=UTC)
        px = 100.0 + i * 1.5
        recs.append(
            {
                "bar_open_time": t0,
                "bar_close_time": t0 + timedelta(hours=6),
                "open": px,
                "high": px + 2.0,
                "low": px - 2.0,
                "close": px + 0.5,
                "volume": 100_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    df = pd.DataFrame(recs)
    write_candles(df, "NSE", "FNO", "1D", "BATCHA")
    write_candles(df, "NSE", "FNO", "1W", "BATCHA")
    write_candles(df, "NSE", "FNO", "1M", "BATCHA")
    monkeypatch.setattr(
        backtest_router,
        "resolve_contract_lot_size",
        lambda symbol, segment, explicit_lot_size=None: (10, "MOCK", None),
    )

    # Confirm schema accepts cost_overrides
    req = backtest_router.BatchBacktestRequest(
        symbols=["BATCHA"],
        cost_overrides=backtest_router.CostOverrideSchema(brokerage_flat=50.0, stt_sell_pct=0.001),
    )
    assert req.cost_overrides is not None

    seen: dict[str, Any] = {}
    orig_run = BacktestEngine.run

    def _spy_run(self: BacktestEngine, **kwargs: Any) -> Any:
        seen["run_mc"] = kwargs.get("run_mc")
        seen["cost_overrides"] = kwargs.get("cost_overrides")
        res = orig_run(self, **kwargs)
        seen["mc_horizon"] = res.monte_carlo.horizon_trades
        seen["mc_runs"] = res.monte_carlo.n_runs
        return res

    monkeypatch.setattr(BacktestEngine, "run", _spy_run)
    ov = CostOverrides(brokerage_flat=50.0, stt_sell_pct=0.001)
    out = backtest_router._run_batch_backtest_sync(
        symbols=["BATCHA"],
        exchange="NSE",
        segment="FNO",
        strategy_key="sahil_5param",
        style=StyleProfile.POSITIONAL,
        initial_capital=1_000_000.0,
        start_date=None,
        end_date=None,
        directions=("LONG", "SHORT"),
        cash_fallback_on_oversized=True,
        sahil_params=None,
        overrides=ov,
    )
    assert seen["run_mc"] is False
    assert seen["cost_overrides"] == ov
    assert seen["mc_horizon"] == 0
    assert seen["mc_runs"] == 0
    assert "diagnostics" in out
    assert set(out["diagnostics"].keys()) == {
        "signals_fired",
        "pending_expired",
        "blocked_by_capital_sizing",
        "cash_fallback_used",
        "gap_chase_rejected",
        "open_mtm_count",
        "regime_gate_blocked",
        "opposing_divergence_blocked",
        "sl_too_tight",
        "midday_chop_skipped",
        "afternoon_skipped",
    }
    assert "signals_fired" in out["results"][0]
    assert "has_open_mtm" in out["results"][0]


def test_rollover_gross_minus_charges_equals_net() -> None:
    """P2: Multi-month rolled F&O trade keeps gross_pnl - total_charges == net_pnl (< 0.02)."""
    trading_dates: list[date] = []
    cur = date(2025, 8, 25)
    while cur <= date(2025, 11, 5):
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
            ohlc = (995.0, 996.0, 985.0, 988.0)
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
                "volume": 50_000.0,
                "oi": 100_000.0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    df = pd.DataFrame(recs)
    rep = BacktestEngine().run(
        symbol="ROLLID",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        initial_capital=1_000_000.0,
        lot_size=100,
        warmup_bars=0,
        run_mc=False,
        precomputed_signals={
            0: StrategySignalResult(
                symbol="ROLLID",
                segment="FNO",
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
                atr_value=5.0,
                obv_status="PASS",
                price_action_tag="HAMMER",
                fib_zone="STRONG_FIB_38",
                entry_price=1000.0,
                stop_loss=990.0,
                lot1_target=1200.0,
                bar_close_time_utc=pd.Timestamp(datetime(2025, 8, 25, 10, 0, tzinfo=UTC)),
            )
        },
        simulate_circuit_breaker=False,
        simulate_fno_rollover=True,
        rollover_basis_pct=0.0055,
    )
    assert len(rep.list_of_trades) == 1
    tr = rep.list_of_trades[0]
    assert tr.rollover_count >= 2
    assert tr.rollover_slippage > 0.0
    assert abs((tr.gross_pnl - tr.total_charges) - tr.net_pnl) < 0.02
    assert abs(
        (sum(t.gross_pnl for t in rep.list_of_trades)
         - sum(t.total_charges for t in rep.list_of_trades))
        - sum(t.net_pnl for t in rep.list_of_trades)
    ) <= 0.05
