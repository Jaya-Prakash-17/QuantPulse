"""Regression tests for QuantPulse V2 UX, Paper Book, EOD Sim, Export & MASTER branding."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.backtest.exporter import export_batch_backtest, export_single_backtest
from backend.app.core.config import settings
from backend.app.journal import paper_simulator as paper_sim_mod
from backend.app.journal.paper_simulator import PaperOrderStageRequest, PaperTradingSimulator
from backend.app.models.database import ensure_database_schema
from backend.app.models.tables import PaperTrade, RiskState
from backend.app.risk.circuit_breaker import RiskEngineService
from backend.app.routers import backtest as backtest_router
from backend.app.routers import catalog as catalog_router
from backend.app.routers import paper as paper_router
from backend.app.routers import screener as screener_router
from backend.app.storage.parquet_store import write_candles


async def _make_isolated_sim(
    tmp_path: Path,
) -> tuple[Any, async_sessionmaker[AsyncSession], PaperTradingSimulator]:
    db_file = tmp_path / "v2_paper.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    await ensure_database_schema(engine)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    risk = RiskEngineService(session_factory=sf)
    sim = PaperTradingSimulator(session_factory=sf, risk_engine=risk)
    return engine, sf, sim


def _daily_bar_df(rows: list[tuple[datetime, float, float, float, float]]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "bar_open_time": t_open,
                "bar_close_time": t_open + timedelta(hours=6, minutes=15),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 500_000,
                "oi": pd.NA,
                "is_closed": True,
                "source": "NSE_BHAVCOPY_EOD",
            }
            for t_open, o, h, lo, c in rows
        ]
    )


async def test_delete_paper_trade_and_404_on_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine, sf, sim = await _make_isolated_sim(tmp_path)
    try:
        t1 = await sim.stage_order(
            PaperOrderStageRequest(
                symbol="CIPLA",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="positional",
                direction="LONG",
                order_type="BUY_STOP",
                trigger_price=1500.0,
                initial_sl=1450.0,
                lot1_target=1575.0,
            ),
            total_capital=1_000_000.0,
        )
        t2 = await sim.stage_order(
            PaperOrderStageRequest(
                symbol="TCS",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="positional",
                direction="LONG",
                order_type="BUY_STOP",
                trigger_price=4000.0,
                initial_sl=3900.0,
                lot1_target=4150.0,
            ),
            total_capital=1_000_000.0,
        )
        t3 = await sim.stage_order(
            PaperOrderStageRequest(
                symbol="INFY",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="positional",
                direction="LONG",
                order_type="BUY_STOP",
                trigger_price=1600.0,
                initial_sl=1550.0,
                lot1_target=1675.0,
            ),
            total_capital=1_000_000.0,
        )

        # Single delete via router endpoint + 404 on missing id
        monkeypatch.setattr(paper_router, "PaperTradingSimulator", lambda: sim)
        mini = FastAPI()
        mini.include_router(paper_router.router)
        client = TestClient(mini)

        r_del = client.delete(f"/api/v1/paper/trades/{t1.trade_id}")
        assert r_del.status_code == 200
        assert r_del.json() == {"status": "deleted", "deleted_ids": [t1.trade_id]}

        r_404 = client.delete("/api/v1/paper/trades/99999")
        assert r_404.status_code == 404

        # Bulk delete remaining 2 trades
        r_bulk = client.post(
            "/api/v1/paper/trades/bulk-delete",
            json={"trade_ids": [t2.trade_id, t3.trade_id], "recalculate_risk_state": False},
        )
        assert r_bulk.status_code == 200
        assert sorted(r_bulk.json()["deleted_ids"]) == sorted([t2.trade_id, t3.trade_id])

        async with sf() as session:
            remaining = list((await session.execute(select(PaperTrade))).scalars().all())
        assert remaining == []
    finally:
        await engine.dispose()


async def test_paper_eod_simulation_triggers_buy_stop_and_tracks_mtm_and_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    engine, sf, sim = await _make_isolated_sim(tmp_path)
    try:
        staged = await sim.stage_order(
            PaperOrderStageRequest(
                symbol="CIPLA",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="positional",
                direction="LONG",
                order_type="BUY_STOP",
                trigger_price=1500.0,
                initial_sl=1450.0,
                lot1_target=1575.0,
            ),
            total_capital=1_000_000.0,
        )
        # Set staged_at_utc before synthetic future bars so replay captures Day 1..Day 3
        async with sf() as session:
            row = (
                await session.execute(select(PaperTrade).where(PaperTrade.id == staged.trade_id))
            ).scalar_one()
            import json

            snap = json.loads(row.five_param_snapshot_json or "{}")
            snap["staged_at_utc"] = datetime(2026, 4, 1, 10, 0, tzinfo=UTC).isoformat()
            row.five_param_snapshot_json = json.dumps(snap)
            await session.commit()

        # Day 1 triggers BUY_STOP 1500.0 -> OPEN; Day 2 hits Lot 1 target 1575 -> MTM open
        d1 = datetime(2026, 4, 6, 3, 45, tzinfo=UTC)
        d2 = datetime(2026, 4, 7, 3, 45, tzinfo=UTC)
        write_candles(
            _daily_bar_df(
                [
                    (d1, 1495.0, 1515.0, 1490.0, 1510.0),
                    (d2, 1515.0, 1590.0, 1512.0, 1585.0),
                ]
            ),
            "NSE",
            "CASH",
            "1D",
            "CIPLA",
        )
        res1 = await sim.simulate_from_parquet_candles(
            exchange="NSE", as_of_utc=datetime(2026, 4, 8, 12, 0, tzinfo=UTC)
        )
        assert res1["triggered_count"] == 1
        assert res1["lot1_hit_count"] == 1
        assert res1["closed_count"] == 0

        async with sf() as session:
            mid_row = (
                await session.execute(select(PaperTrade).where(PaperTrade.id == staged.trade_id))
            ).scalar_one()
            mid_snap = json.loads(mid_row.five_param_snapshot_json or "{}")
        assert mid_row.status == "OPEN"
        assert mid_row.lot1_status in ("CLOSED", "MILESTONE_HIT")
        assert mid_snap["mtm_unrealized_pnl"] > 0

        # Idempotent re-run must process zero duplicate events
        res_repeat = await sim.simulate_from_parquet_candles(
            exchange="NSE", as_of_utc=datetime(2026, 4, 8, 12, 0, tzinfo=UTC)
        )
        assert res_repeat["triggered_count"] == 0
        assert res_repeat["lot1_hit_count"] == 0
        assert res_repeat["closed_count"] == 0

        # Day 3 drops through current_sl -> CLOSED with exact gross - charges == net
        d3 = datetime(2026, 4, 8, 3, 45, tzinfo=UTC)
        write_candles(
            _daily_bar_df(
                [
                    (d1, 1495.0, 1515.0, 1490.0, 1510.0),
                    (d2, 1515.0, 1590.0, 1512.0, 1585.0),
                    (d3, 1440.0, 1445.0, 1420.0, 1425.0),
                ]
            ),
            "NSE",
            "CASH",
            "1D",
            "CIPLA",
        )
        res2 = await sim.simulate_from_parquet_candles(
            exchange="NSE", as_of_utc=datetime(2026, 4, 9, 12, 0, tzinfo=UTC)
        )
        assert res2["closed_count"] == 1

        async with sf() as session:
            done_row = (
                await session.execute(select(PaperTrade).where(PaperTrade.id == staged.trade_id))
            ).scalar_one()
        assert done_row.status == "CLOSED"
        assert done_row.gross_pnl is not None
        assert done_row.total_charges is not None
        assert done_row.net_pnl is not None
        assert round(done_row.gross_pnl - done_row.total_charges, 2) == done_row.net_pnl
    finally:
        await engine.dispose()


def test_backtest_export_single_and_batch_xlsx_and_csv(tmp_path: Path) -> None:
    report = {
        "overview": {"symbol": "RELIANCE", "segment": "FNO", "style_profile": "positional"},
        "performance_summary": {
            "all": {"total_trades": 1, "win_rate_pct": 100.0, "net_profit": 4600.0},
            "long": {"total_trades": 1, "win_rate_pct": 100.0, "net_profit": 4600.0},
            "short": {"total_trades": 0, "win_rate_pct": 0.0, "net_profit": 0.0},
        },
        "list_of_trades": [
            {
                "trade_id": 1,
                "symbol": "RELIANCE",
                "segment": "FNO",
                "direction": "LONG",
                "entry_time_utc": "2026-04-06T03:45:00+00:00",
                "lot1_exit_time_utc": "2026-04-12T10:00:00+00:00",
                "exit_time_utc": "2026-04-20T10:00:00+00:00",
                "total_qty": 100,
                "lot1_qty": 50,
                "lot2_qty": 50,
                "entry_price": 1200.0,
                "initial_sl": 1180.0,
                "lot1_target": 1230.0,
                "lot1_exit_price": 1230.0,
                "lot2_exit_price": 1270.0,
                "exit_reason": "BREAKEVEN_TRAIL_SL",
                "breakeven_trailed": True,
                "rollover_count": 0,
                "rollover_charges": 0.0,
                "rollover_slippage": 0.0,
                "gross_pnl": 5000.0,
                "total_charges": 400.0,
                "net_pnl": 4600.0,
                "realized_r": 2.3,
            }
        ],
        "monte_carlo": {"n_runs": 1000, "terminal_p50": 1004600.0},
        "properties": {"start_date": "2026-01-01", "end_date": "2026-12-24"},
        "data_hash": "abc123",
        "engine_version": "2.0.0",
        "cost_schedule_version": "2026-04-01",
    }
    single_xlsx = export_single_backtest(
        report, fmt="xlsx", output_path=tmp_path / "single.xlsx"
    )
    wb = load_workbook(single_xlsx)
    assert wb.sheetnames == [
        "Summary & 12-Metric Audit",
        "List of Trades",
        "Monte Carlo & Parameters",
    ]
    ws_tr = wb["List of Trades"]
    headers = [c.value for c in ws_tr[1]]
    assert "Entry Date (IST)" in headers
    assert "Exit Date (IST)" in headers
    assert "Duration" in headers
    assert "Net P&L" in headers

    single_csv = export_single_backtest(
        report, fmt="csv", output_path=tmp_path / "single.csv"
    )
    rows = list(csv.reader(io.StringIO(single_csv.read_text(encoding="utf-8-sig"))))
    assert "Entry Date (IST)" in rows[0]
    assert "Exit Date (IST)" in rows[0]
    assert "Duration" in rows[0]
    assert "Net P&L" in rows[0]
    assert len(rows) == 2

    batch_report = {
        "strategy_key": "sahil_5param",
        "style_profile": "positional",
        "symbols_tested": 1,
        "symbols_failed": 0,
        "total_trades": 1,
        "cost_schedule_applied": "2026-04-01",
        "diagnostics": {"signals_fired": 2},
        "results": [
            {
                "symbol": "RELIANCE",
                "total_trades": 1,
                "signals_fired": 2,
                "win_rate_pct": 100.0,
                "profit_factor": 3.0,
                "gross_pnl": 5000.0,
                "total_charges": 400.0,
                "net_profit": 4600.0,
                "net_profit_pct": 0.46,
                "max_drawdown_pct": 0.0,
                "expectancy_r": 2.3,
                "skewness": None,
                "data_mode": "EOD",
            }
        ],
    }
    batch_xlsx = export_batch_backtest(
        batch_report, fmt="xlsx", output_path=tmp_path / "batch.xlsx"
    )
    bwb = load_workbook(batch_xlsx)
    assert "Batch Portfolio Summary" in bwb.sheetnames
    assert "Per-Symbol Breakdown" in bwb.sheetnames

    batch_csv = export_batch_backtest(
        batch_report, fmt="csv", output_path=tmp_path / "batch.csv"
    )
    brows = list(csv.reader(io.StringIO(batch_csv.read_text(encoding="utf-8-sig"))))
    assert "Symbol" in brows[0]
    assert "Net P&L" in brows[0]
    assert len(brows) == 2


def test_master_branding_preserves_sahil_5param_key() -> None:
    mini = FastAPI()
    mini.include_router(catalog_router.router)
    client = TestClient(mini)
    res = client.get("/api/catalog/strategies")
    assert res.status_code == 200
    strategies = res.json()["strategies"]
    core = next(s for s in strategies if s["key"] == "sahil_5param")
    assert "MASTER" in core["name"]


@pytest.mark.asyncio
async def test_audit6_01_multi_bar_causal_lot2_trailing_no_lookahead(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    engine, sf, sim = await _make_isolated_sim(tmp_path)
    paper_sim_mod._EXEC_PARQUET_SIG_CACHE.clear()
    try:
        base_d = datetime(2026, 6, 1, 3, 45, tzinfo=UTC)
        bar_rows: list[tuple[datetime, float, float, float, float]] = []
        # 10 calm warmup bars (range ~2.0)
        for i in range(10):
            o = 100.0 + i * 0.5
            bar_rows.append((base_d + timedelta(days=i), o, o + 1.5, o - 0.5, o + 0.8))
        # Day 10: Lot 1 exit bar
        exit_d = base_d + timedelta(days=10)
        exit_close = exit_d + timedelta(hours=6, minutes=15)
        bar_rows.append((exit_d, 108.0, 111.0, 107.0, 110.0))
        # 7 subsequent bars where Bar 3 spikes massively (range 18.0) and later bars hold high
        bar_rows.extend(
            [
                (base_d + timedelta(days=11), 110.0, 112.0, 109.0, 111.0),  # bar 1 calm
                (base_d + timedelta(days=12), 111.0, 113.0, 110.0, 112.0),  # bar 2 calm
                (base_d + timedelta(days=13), 112.0, 130.0, 112.0, 128.0),  # bar 3 spike
                (base_d + timedelta(days=14), 128.0, 130.0, 126.0, 129.0),  # bar 4 high
                (base_d + timedelta(days=15), 129.0, 132.0, 128.0, 131.0),  # bar 5 high
                (base_d + timedelta(days=16), 131.0, 134.0, 130.0, 133.0),  # bar 6 high
                (base_d + timedelta(days=17), 133.0, 136.0, 132.0, 135.0),  # bar 7 trail > 100
            ]
        )
        write_candles(_daily_bar_df(bar_rows), "NSE", "CASH", "1D", "CAUSALTEST")

        async with sf() as session:
            trade = PaperTrade(
                symbol="CAUSALTEST",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="positional",
                direction="LONG",
                order_type="BUY_STOP",
                entry_time_utc=base_d + timedelta(days=8),
                entry_price=100.0,
                initial_sl=95.0,
                current_sl=95.0,
                planned_r_rupees=500.0,
                total_qty=100,
                lot1_qty=50,
                lot2_qty=50,
                lot1_status="CLOSED",
                lot1_exit_price=110.0,
                lot1_exit_time_utc=exit_close,
                lot2_status="OPEN",
                status="PARTIAL",
                five_param_snapshot_json=(
                    '{"exec_tf":"1D","tick_size":0.05,'
                    f'"last_simulated_bar_utc":"{exit_close.isoformat()}"}}'
                ),
            )
            session.add(trade)
            await session.commit()
            await session.refresh(trade)
            tid = trade.id

        observed_calls: list[tuple[int, float | None]] = []
        orig_trail = paper_sim_mod.compute_runner_trail_stop

        def _spy_trail(**kwargs: Any) -> Any:
            observed_calls.append(
                (len(kwargs["bars_since_lot1"]), kwargs.get("exec_atr5"))
            )
            return orig_trail(**kwargs)

        monkeypatch.setattr(paper_sim_mod, "compute_runner_trail_stop", _spy_trail)

        await sim.simulate_from_parquet_candles(
            exchange="NSE", as_of_utc=base_d + timedelta(days=20)
        )

        # Every bar after Lot 1 exit evaluated (NOT frozen by _EXEC_PARQUET_SIG_CACHE)
        assert len(observed_calls) == 7
        # Bar 1 ATR(5) must NOT reflect Bar 3's 18-point range spike
        bar1_atr = observed_calls[0][1]
        bar3_atr = observed_calls[2][1]
        assert bar1_atr is not None and bar1_atr < 3.0
        assert bar3_atr is not None and bar3_atr > 4.5
        # Global signature cache untouched during historical replay
        assert all(key[1] != tid for key in paper_sim_mod._EXEC_PARQUET_SIG_CACHE)

        async with sf() as session:
            done = (
                await session.execute(select(PaperTrade).where(PaperTrade.id == tid))
            ).scalar_one()
            assert done.current_sl is not None and done.current_sl > 100.0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_audit6_02_opening_bell_sl_breach_invalidates_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    engine, sf, sim = await _make_isolated_sim(tmp_path)
    try:
        staged = await sim.stage_order(
            PaperOrderStageRequest(
                symbol="OPENGAP",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="positional",
                direction="LONG",
                order_type="BUY_STOP",
                trigger_price=100.0,
                initial_sl=95.0,
                lot1_target=110.0,
                lot_size=1,
            ),
            total_capital=1_000_000.0,
        )
        t_next = datetime.now(UTC) + timedelta(days=1)
        write_candles(
            _daily_bar_df([(t_next, 94.0, 102.0, 93.0, 101.0)]),
            "NSE",
            "CASH",
            "1D",
            "OPENGAP",
        )
        res = await sim.simulate_from_parquet_candles(
            exchange="NSE", as_of_utc=t_next + timedelta(days=1)
        )
        assert res["triggered_count"] == 0
        assert res["closed_count"] == 0
        assert res["expired_count"] == 1
        assert res["updates"][0]["event"] == "INVALIDATED_SL"

        async with sf() as session:
            row = (
                await session.execute(
                    select(PaperTrade).where(PaperTrade.id == staged.trade_id)
                )
            ).scalar_one()
            assert row.status == "CANCELLED"
            assert "SETUP_INVALIDATED_SL" in str(row.capa_notes or "")
    finally:
        await engine.dispose()


def test_audit6_03_batch_backtest_populates_financial_export_columns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    dummy_df = _daily_bar_df(
        [(datetime(2026, 1, 1, 3, 45, tzinfo=UTC) + timedelta(days=i), 100, 101, 99, 100)
         for i in range(10)]
    )
    monkeypatch.setattr(
        backtest_router,
        "_load_mtf_frames",
        lambda *_a, **_kw: (dummy_df, dummy_df, dummy_df, False, dummy_df, dummy_df, dummy_df),
    )
    monkeypatch.setattr(
        backtest_router,
        "resolve_contract_lot_size",
        lambda **_kw: (100, "MOCK", None),
    )

    fake_report = SimpleNamespace(
        overview={
            "total_trades": 2,
            "win_rate_pct": 50.0,
            "profit_factor": 6.0,
            "net_profit": 4350.0,
            "net_profit_pct": 0.435,
            "max_drawdown_pct": 0.12,
            "data_mode": "MTF",
        },
        performance_summary={"all": SimpleNamespace(skewness=0.5)},
        open_position_mtm=None,
        list_of_trades=[
            SimpleNamespace(
                gross_pnl=6000.0, total_charges=450.0, rollover_count=1, realized_r=2.0
            ),
            SimpleNamespace(
                gross_pnl=-1000.0, total_charges=200.0, rollover_count=0, realized_r=-0.5
            ),
        ],
        properties={"cost_schedule_version": "2026-04-01"},
        cost_schedule_version="2026-04-01",
    )
    monkeypatch.setattr(backtest_router.BacktestEngine, "run", lambda self, **_kw: fake_report)

    batch_out = backtest_router._run_batch_backtest_sync(
        symbols=["RELIANCE"],
        exchange="NSE",
        segment="FNO",
        strategy_key="sahil_5param",
        style=backtest_router.StyleProfile.POSITIONAL,
        initial_capital=1_000_000.0,
        start_date=None,
        end_date=None,
        directions=("LONG",),
        cash_fallback_on_oversized=True,
        sahil_params=None,
    )
    row = batch_out["results"][0]
    assert row["gross_pnl"] == 5000.0
    assert row["total_charges"] == 650.0
    assert row["rollover_count"] == 1

    xlsx = export_batch_backtest(batch_out, fmt="xlsx", output_path=tmp_path / "batch_audit6.xlsx")
    wb = load_workbook(xlsx)
    ws = wb["Per-Symbol Breakdown"]
    hdr = [c.value for c in ws[1]]
    vals = [c.value for c in ws[2]]
    mapped = dict(zip(hdr, vals, strict=True))
    assert mapped["Gross P&L"] == 5000.0
    assert mapped["Total Charges"] == 650.0
    assert mapped["Rollovers"] == 1


@pytest.mark.asyncio
async def test_audit6_04_overnight_gap_through_sl_waives_behavior_penalty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    engine, sf, sim = await _make_isolated_sim(tmp_path)
    try:
        t0 = datetime(2026, 7, 1, 3, 45, tzinfo=UTC)
        t1 = t0 + timedelta(days=1)
        write_candles(
            _daily_bar_df([(t1, 88.0, 90.0, 87.0, 89.0)]),
            "NSE",
            "CASH",
            "1D",
            "GAPSL",
        )
        async with sf() as session:
            trade = PaperTrade(
                symbol="GAPSL",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="positional",
                direction="LONG",
                order_type="BUY_STOP",
                entry_time_utc=t0,
                entry_price=100.0,
                initial_sl=95.0,
                current_sl=95.0,
                planned_r_rupees=500.0,
                total_qty=100,
                lot1_qty=0,
                lot2_qty=100,
                lot1_status="OPEN",
                lot2_status="OPEN",
                status="OPEN",
                five_param_snapshot_json='{"exec_tf":"1D","tick_size":0.05}',
            )
            session.add(trade)
            await session.commit()
            await session.refresh(trade)
            tid = trade.id

        res = await sim.simulate_from_parquet_candles(
            exchange="NSE", as_of_utc=t1 + timedelta(days=1)
        )
        assert res["closed_count"] == 1

        async with sf() as session:
            done = (
                await session.execute(select(PaperTrade).where(PaperTrade.id == tid))
            ).scalar_one()
            assert done.status == "CLOSED"
            assert done.behavior_penalty == 0
    finally:
        await engine.dispose()


def test_audit6_05_sync_endpoints_survive_paper_simulation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    async def _fake_sync_date_range(self: Any, **_kw: Any) -> Any:
        return SimpleNamespace(
            dates_attempted=1,
            dates_skipped_checkpoint=0,
            dates_holiday_or_404=0,
            dates_failed=0,
            rows_written_cm=10,
            rows_written_fo=5,
        )

    async def _boom(self: Any, **_kw: Any) -> dict[str, Any]:
        raise RuntimeError("corrupt parquet")

    async def _fake_backfill(self: Any, **_kw: Any) -> int:
        return 5

    async def _fake_resolve(**_kw: Any) -> str:
        return "RELIANCE"

    monkeypatch.setattr(screener_router.NSEBhavcopyClient, "sync_date_range", _fake_sync_date_range)
    monkeypatch.setattr(PaperTradingSimulator, "simulate_from_parquet_candles", _boom)
    monkeypatch.setattr(
        screener_router.HistoricalBackfillService, "backfill_symbol", _fake_backfill
    )

    mini = FastAPI()
    mini.state.runtime = SimpleNamespace(
        broker_mode="MOCK",
        broker_connected=True,
        adapter=object(),
        credentials=SimpleNamespace(has_groww_credentials=lambda: False),
        resolve_groww_symbol=_fake_resolve,
    )
    mini.include_router(screener_router.router)
    client = TestClient(mini)

    r1 = client.post("/api/v1/screener/sync-bhavcopy", json={"days_back": 1})
    assert r1.status_code == 200
    assert r1.json()["paper_simulation"] is None
    assert "corrupt parquet" in r1.json()["paper_simulation_error"]

    r2 = client.post(
        "/api/v1/screener/backfill",
        json={"symbols": ["RELIANCE"], "intervals": ["1D"]},
    )
    assert r2.status_code == 200
    assert r2.json()["paper_simulation"] is None
    assert "corrupt parquet" in r2.json()["paper_simulation_error"]


@pytest.mark.asyncio
async def test_audit6_06_recalculate_risk_state_uses_chronological_exit_order(
    tmp_path: Path,
) -> None:
    engine, sf, sim = await _make_isolated_sim(tmp_path)
    try:
        async with sf() as session:
            session.add(
                RiskState(
                    strategy_key="sahil_5param",
                    style_profile="positional",
                    total_capital=1_000_000.0,
                    risk_mode="CONSERVATIVE",
                    logged_losses_count=2,
                    system_accuracy_pct=21.0,
                    current_loss_streak=0,
                    circuit_state="INDIFFERENT",
                    current_obs_pct=0.19,
                    current_oas=520,
                    size_multiplier=1.0,
                    react_consecutive_wins=0,
                )
            )
            # id=1 (loss) exited AFTER id=2 (win)
            session.add_all(
                [
                    PaperTrade(
                        id=1,
                        symbol="LOSS_LATER",
                        segment="CASH",
                        strategy_key="sahil_5param",
                        style_profile="positional",
                        direction="LONG",
                        order_type="BUY_STOP",
                        entry_price=100.0,
                        initial_sl=95.0,
                        current_sl=95.0,
                        planned_r_rupees=500.0,
                        total_qty=100,
                        lot1_qty=0,
                        lot2_qty=100,
                        lot2_exit_time_utc=datetime(2026, 6, 10, 10, 0, tzinfo=UTC),
                        net_pnl=-500.0,
                        status="CLOSED",
                    ),
                    PaperTrade(
                        id=2,
                        symbol="WIN_EARLIER",
                        segment="CASH",
                        strategy_key="sahil_5param",
                        style_profile="positional",
                        direction="LONG",
                        order_type="BUY_STOP",
                        entry_price=100.0,
                        initial_sl=95.0,
                        current_sl=95.0,
                        planned_r_rupees=500.0,
                        total_qty=100,
                        lot1_qty=0,
                        lot2_qty=100,
                        lot2_exit_time_utc=datetime(2026, 6, 5, 10, 0, tzinfo=UTC),
                        net_pnl=1000.0,
                        status="CLOSED",
                    ),
                    PaperTrade(
                        id=3,
                        symbol="TO_DELETE",
                        segment="CASH",
                        strategy_key="sahil_5param",
                        style_profile="positional",
                        direction="LONG",
                        order_type="BUY_STOP",
                        entry_price=100.0,
                        initial_sl=95.0,
                        current_sl=95.0,
                        planned_r_rupees=500.0,
                        total_qty=100,
                        lot1_qty=0,
                        lot2_qty=100,
                        lot2_exit_time_utc=datetime(2026, 6, 11, 10, 0, tzinfo=UTC),
                        net_pnl=-200.0,
                        status="CLOSED",
                    ),
                ]
            )
            await session.commit()

        deleted = await sim.delete_trades([3], recalculate_risk_state=True)
        assert deleted == [3]

        async with sf() as session:
            rs = (
                await session.execute(
                    select(RiskState).where(
                        RiskState.strategy_key == "sahil_5param",
                        RiskState.style_profile == "positional",
                    )
                )
            ).scalar_one()
            assert rs.logged_losses_count == 1
            assert rs.current_loss_streak == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_audit7_01_swing_core_1d_fallback_trails_lot2_without_1h_parquet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.app.storage.parquet_store import parquet_path

    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    engine, sf, sim = await _make_isolated_sim(tmp_path)
    try:
        staged = await sim.stage_order(
            PaperOrderStageRequest(
                symbol="SWINGFB",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="swing_core",
                direction="LONG",
                order_type="BUY_STOP",
                trigger_price=100.0,
                initial_sl=95.0,
                lot1_target=108.0,
                lot_size=1,
            ),
            total_capital=1_000_000.0,
        )
        t0 = datetime.now(UTC) + timedelta(days=1)
        bars = [
            (t0 + timedelta(days=0), 100.0, 102.0, 99.0, 101.0),   # trigger entry
            (t0 + timedelta(days=1), 102.0, 109.0, 101.0, 108.0),  # hit Lot 1 target
            (t0 + timedelta(days=2), 108.0, 112.0, 107.0, 111.0),
            (t0 + timedelta(days=3), 111.0, 116.0, 110.0, 115.0),
            (t0 + timedelta(days=4), 115.0, 120.0, 114.0, 119.0),
            (t0 + timedelta(days=5), 119.0, 124.0, 118.0, 123.0),
            (t0 + timedelta(days=6), 123.0, 128.0, 122.0, 127.0),
            (t0 + timedelta(days=7), 127.0, 132.0, 126.0, 131.0),
        ]
        write_candles(_daily_bar_df(bars), "NSE", "CASH", "1D", "SWINGFB")
        assert not parquet_path("NSE", "CASH", "1H", "SWINGFB").exists()

        read_calls: list[tuple[str, str, str, str]] = []
        orig_read = paper_sim_mod.read_candles

        def _spy_read(exch: str, seg: str, iv: str, sym: str) -> pd.DataFrame:
            read_calls.append((exch, seg, iv, sym))
            return orig_read(exch, seg, iv, sym)

        monkeypatch.setattr(paper_sim_mod, "read_candles", _spy_read)

        res = await sim.simulate_from_parquet_candles(
            exchange="NSE", as_of_utc=t0 + timedelta(days=10)
        )
        assert res["triggered_count"] == 1
        assert res["lot1_hit_count"] == 1
        assert res["closed_count"] == 0
        # Preloaded once before loop (1 miss on 1H + 1 load on 1D; zero re-reads per bar)
        assert len(read_calls) == 2

        async with sf() as session:
            row = (
                await session.execute(
                    select(PaperTrade).where(PaperTrade.id == staged.trade_id)
                )
            ).scalar_one()
            assert row.lot1_status == "CLOSED"
            assert row.entry_price is not None
            assert row.current_sl is not None
            assert row.current_sl > row.entry_price
    finally:
        await engine.dispose()


def test_batch_backtest_exports_individual_trades_for_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from backend.app.backtest.engine import SimulatedBacktestTrade

    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    dummy_df = _daily_bar_df(
        [
            (datetime(2026, 1, 1, 3, 45, tzinfo=UTC) + timedelta(days=i), 100, 101, 99, 100)
            for i in range(10)
        ]
    )
    monkeypatch.setattr(
        backtest_router,
        "_load_mtf_frames",
        lambda *_a, **_kw: (dummy_df, dummy_df, dummy_df, False, dummy_df, dummy_df, dummy_df),
    )
    monkeypatch.setattr(
        backtest_router,
        "resolve_contract_lot_size",
        lambda **_kw: (250, "MOCK", None),
    )

    rel_trade = SimulatedBacktestTrade(
        trade_id=1,
        symbol="RELIANCE",
        segment="FNO",
        direction="LONG",
        signal_time_utc="2026-06-05T03:45:00+00:00",
        entry_time_utc="2026-06-06T03:45:00+00:00",
        exit_time_utc="2026-06-15T10:00:00+00:00",
        lot1_exit_time_utc="2026-06-10T10:00:00+00:00",
        entry_price=1200.0,
        initial_sl=1180.0,
        lot1_target=1230.0,
        total_qty=500,
        lot1_qty=250,
        lot2_qty=250,
        lot1_exit_price=1230.0,
        lot2_exit_price=1250.0,
        exit_reason="BREAKEVEN_TRAIL_SL",
        breakeven_trailed=True,
        gross_pnl=19800.0,
        total_charges=900.0,
        slippage_rupees=200.0,
        net_pnl=18900.0,
        planned_r_rupees=10000.0,
        realized_r=1.89,
        rollover_count=1,
        rollover_charges=300.0,
        rollover_slippage=200.0,
    )
    tcs_closed = SimulatedBacktestTrade(
        trade_id=1,
        symbol="TCS",
        segment="FNO",
        direction="SHORT",
        signal_time_utc="2026-05-01T03:45:00+00:00",
        entry_time_utc="2026-05-02T03:45:00+00:00",
        exit_time_utc="2026-05-08T10:00:00+00:00",
        entry_price=4000.0,
        initial_sl=4040.0,
        lot1_target=3940.0,
        total_qty=175,
        lot1_qty=0,
        lot2_qty=175,
        lot1_exit_price=None,
        lot2_exit_price=4040.0,
        exit_reason="STOP_LOSS",
        breakeven_trailed=False,
        gross_pnl=-7000.0,
        total_charges=450.0,
        slippage_rupees=50.0,
        net_pnl=-7450.0,
        planned_r_rupees=7000.0,
        realized_r=-1.06,
    )
    tcs_mtm = SimulatedBacktestTrade(
        trade_id=2,
        symbol="TCS",
        segment="FNO",
        direction="LONG",
        signal_time_utc="2026-06-20T03:45:00+00:00",
        entry_time_utc="2026-06-21T03:45:00+00:00",
        exit_time_utc="2026-06-25T10:00:00+00:00",
        entry_price=3900.0,
        initial_sl=3850.0,
        lot1_target=3975.0,
        total_qty=175,
        lot1_qty=0,
        lot2_qty=175,
        lot1_exit_price=None,
        lot2_exit_price=3950.0,
        exit_reason="END_OF_SERIES_MTM",
        breakeven_trailed=False,
        gross_pnl=8750.0,
        total_charges=300.0,
        slippage_rupees=0.0,
        net_pnl=8450.0,
        planned_r_rupees=8750.0,
        realized_r=0.97,
        is_open_mtm=True,
    )

    def _fake_run(self: Any, **kw: Any) -> Any:
        sym = kw["symbol"]
        if sym == "RELIANCE":
            return SimpleNamespace(
                overview={
                    "total_trades": 1,
                    "win_rate_pct": 100.0,
                    "profit_factor": None,
                    "net_profit": 18900.0,
                    "net_profit_pct": 1.89,
                    "max_drawdown_pct": 0.0,
                    "data_mode": "MTF",
                },
                performance_summary={"all": SimpleNamespace(skewness=None)},
                open_position_mtm=None,
                list_of_trades=[rel_trade],
                properties={"cost_schedule_version": "2026-04-01"},
                cost_schedule_version="2026-04-01",
            )
        return SimpleNamespace(
            overview={
                "total_trades": 1,
                "win_rate_pct": 0.0,
                "profit_factor": 0.0,
                "net_profit": -7450.0,
                "net_profit_pct": -0.745,
                "max_drawdown_pct": 0.75,
                "data_mode": "MTF",
            },
            performance_summary={"all": SimpleNamespace(skewness=None)},
            open_position_mtm=tcs_mtm,
            list_of_trades=[tcs_closed],
            properties={"cost_schedule_version": "2026-04-01"},
            cost_schedule_version="2026-04-01",
        )

    monkeypatch.setattr(backtest_router.BacktestEngine, "run", _fake_run)

    batch_out = backtest_router._run_batch_backtest_sync(
        symbols=["RELIANCE", "TCS"],
        exchange="NSE",
        segment="FNO",
        strategy_key="sahil_5param",
        style=backtest_router.StyleProfile.POSITIONAL,
        initial_capital=1_000_000.0,
        start_date=None,
        end_date=None,
        directions=("LONG", "SHORT"),
        cash_fallback_on_oversized=True,
        sahil_params=None,
    )
    assert len(batch_out["all_trades"]) == 2
    assert len(batch_out["open_mtm_trades"]) == 1
    # Sorted chronologically by entry_time_utc (closed trades only in all_trades)
    assert [t["symbol"] for t in batch_out["all_trades"]] == ["TCS", "RELIANCE"]
    assert batch_out["open_mtm_trades"][0]["exit_reason"] == "END_OF_SERIES_MTM"

    xlsx = export_batch_backtest(
        batch_out, fmt="xlsx", output_path=tmp_path / "batch_trades.xlsx"
    )
    wb = load_workbook(xlsx)
    assert wb.sheetnames == [
        "Batch Portfolio Summary",
        "Per-Symbol Breakdown",
        "All Trades Combined",
        "Open Positions (MTM)",
    ]
    ws_sum = wb["Batch Portfolio Summary"]
    sum_kv = {ws_sum.cell(row=r, column=1).value: ws_sum.cell(row=r, column=2).value
              for r in range(2, ws_sum.max_row + 1)}
    ws_sym = wb["Per-Symbol Breakdown"]
    sym_hdr = [c.value for c in ws_sym[1]]
    sym_net_idx = sym_hdr.index("Net P&L") + 1
    sym_net_sum = sum(float(ws_sym.cell(row=r, column=sym_net_idx).value or 0.0)
                      for r in range(2, ws_sym.max_row + 1))

    ws_all = wb["All Trades Combined"]
    hdr = [c.value for c in ws_all[1]]
    assert "Batch #" in hdr
    assert "Symbol Trade #" in hdr
    assert "Entry Date (IST)" in hdr
    assert "Exit Date (IST)" in hdr
    assert "Duration" in hdr
    assert "Net P&L" in hdr
    assert ws_all.max_row - 1 == sum_kv["Total Trades"]  # closed trades only
    net_col = hdr.index("Net P&L") + 1
    all_net_sum = sum(float(ws_all.cell(row=r, column=net_col).value or 0.0)
                      for r in range(2, ws_all.max_row + 1))
    assert abs(all_net_sum - sym_net_sum) <= 0.01

    row_rel = dict(zip(hdr, [c.value for c in ws_all[3]], strict=True))
    assert row_rel["Batch #"] == 2
    assert row_rel["Symbol Trade #"] == 1
    assert row_rel["Symbol"] == "RELIANCE"
    assert row_rel["Gross P&L"] == 19800.0
    assert row_rel["Total Charges"] == 900.0
    assert row_rel["Net P&L"] == 18900.0
    assert row_rel["Realized R"] == 1.89
    assert row_rel["Rollover Count"] == 1
    assert "IST" in str(row_rel["Entry Date (IST)"])
    assert ws_all.cell(row=3, column=net_col).number_format == "₹#,##0.00"

    ws_mtm = wb["Open Positions (MTM)"]
    mtm_hdr = [c.value for c in ws_mtm[1]]
    assert ws_mtm.max_row == 2
    mtm_row = dict(zip(mtm_hdr, [c.value for c in ws_mtm[2]], strict=True))
    assert mtm_row["Symbol"] == "TCS"
    assert mtm_row["Exit Reason"] == "END_OF_SERIES_MTM"

    # Distinct default CSV filenames for trade-level vs summary-fallback (AUDIT8-02)
    csv_trades = export_batch_backtest(batch_out, fmt="csv")
    assert "_trades_" in csv_trades.name
    crows = list(csv.reader(io.StringIO(csv_trades.read_text(encoding="utf-8-sig"))))
    assert "Batch #" in crows[0]
    assert "Symbol Trade #" in crows[0]
    assert "Entry Date (IST)" in crows[0]
    assert "Net P&L" in crows[0]
    assert len(crows) == 3  # header + 2 closed trades
    assert crows[2][2] == "RELIANCE"

    csv_summary = export_batch_backtest({**batch_out, "all_trades": []}, fmt="csv")
    assert "_summary_" in csv_summary.name
    srows = list(csv.reader(io.StringIO(csv_summary.read_text(encoding="utf-8-sig"))))
    assert srows[0][0] == "Symbol"
    assert "Batch #" not in srows[0]


def test_v21_upgrade1_read_candles_clamps_stale_1615_ist_to_1530_ist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from zoneinfo import ZoneInfo

    from backend.app.storage.parquet_store import read_candles

    ist = ZoneInfo("Asia/Kolkata")
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    stale_df = pd.DataFrame(
        [
            {
                "bar_open_time": datetime(2026, 12, 22, 15, 15, tzinfo=ist).astimezone(UTC),
                "bar_close_time": datetime(2026, 12, 22, 16, 15, tzinfo=ist).astimezone(UTC),
                "open": 100.0,
                "high": 102.0,
                "low": 99.0,
                "close": 101.0,
                "volume": 10_000,
                "oi": pd.NA,
                "is_closed": True,
                "source": "GROWW_HIST",
            },
            {
                "bar_open_time": datetime(2026, 12, 22, 14, 15, tzinfo=ist).astimezone(UTC),
                "bar_close_time": datetime(2026, 12, 22, 15, 15, tzinfo=ist).astimezone(UTC),
                "open": 99.0,
                "high": 101.0,
                "low": 98.0,
                "close": 100.0,
                "volume": 12_000,
                "oi": pd.NA,
                "is_closed": True,
                "source": "GROWW_HIST",
            },
        ]
    )
    write_candles(stale_df, "NSE", "FNO", "1H", "CLAMPTEST")
    loaded = read_candles("NSE", "FNO", "1H", "CLAMPTEST")
    closes_ist = pd.to_datetime(loaded["bar_close_time"], utc=True).dt.tz_convert(ist)
    assert closes_ist.iloc[0].hour == 15 and closes_ist.iloc[0].minute == 30
    assert closes_ist.iloc[1].hour == 15 and closes_ist.iloc[1].minute == 15


def test_v21_upgrade2_blocks_silent_qty2_fno_fallback_and_tags_cash_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    dummy_df = _daily_bar_df(
        [
            (datetime(2026, 1, 1, 3, 45, tzinfo=UTC) + timedelta(days=i), 100, 101, 99, 100)
            for i in range(10)
        ]
    )
    seen_segments: list[str] = []

    def _fake_load(_exch: str, seg: str, _sym: str, _style: Any) -> Any:
        return (dummy_df, dummy_df, dummy_df, False, dummy_df, dummy_df, dummy_df)

    def _fake_run(self: Any, **kw: Any) -> Any:
        seen_segments.append(kw["segment"])
        return SimpleNamespace(
            overview={
                "total_trades": 0,
                "win_rate_pct": 0.0,
                "profit_factor": None,
                "net_profit": 0.0,
                "net_profit_pct": 0.0,
                "max_drawdown_pct": 0.0,
                "data_mode": "MTF",
            },
            performance_summary={"all": SimpleNamespace(skewness=None)},
            open_position_mtm=None,
            list_of_trades=[],
            properties={
                "cost_schedule_version": "2026-04-01",
                "start_date": "2026-01-01",
                "end_date": "2026-01-10",
            },
            cost_schedule_version="2026-04-01",
        )

    monkeypatch.setattr(backtest_router, "_load_mtf_frames", _fake_load)
    monkeypatch.setattr(
        backtest_router,
        "resolve_contract_lot_size",
        lambda **_kw: (1, "DEFAULT_FALLBACK", None),
    )
    monkeypatch.setattr(backtest_router.BacktestEngine, "run", _fake_run)

    # cash_fallback_on_oversized=False -> rejected cleanly with MISSING_FNO_LOT_SIZE
    res_skip = backtest_router._run_batch_backtest_sync(
        symbols=["IREDA"],
        exchange="NSE",
        segment="FNO",
        strategy_key="sahil_5param",
        style=backtest_router.StyleProfile.POSITIONAL,
        initial_capital=1_000_000.0,
        start_date=None,
        end_date=None,
        directions=("LONG",),
        cash_fallback_on_oversized=False,
        sahil_params=None,
    )
    assert res_skip["symbols_tested"] == 0
    assert res_skip["symbols_failed"] == 1
    assert "MISSING_FNO_LOT_SIZE" in res_skip["errors"][0]["error"]
    assert seen_segments == []

    # cash_fallback_on_oversized=True -> runs as CASH and tags data_mode
    res_fb = backtest_router._run_batch_backtest_sync(
        symbols=["IREDA"],
        exchange="NSE",
        segment="FNO",
        strategy_key="sahil_5param",
        style=backtest_router.StyleProfile.POSITIONAL,
        initial_capital=1_000_000.0,
        start_date=None,
        end_date=None,
        directions=("LONG",),
        cash_fallback_on_oversized=True,
        sahil_params=None,
    )
    assert seen_segments == ["CASH"]
    assert res_fb["results"][0]["data_mode"] == "MTF_LOT_SIZE_MISSING_CASH_FALLBACK"


@pytest.mark.asyncio
async def test_v21_upgrade3_immediate_breakeven_on_lot1_exit_backtest_and_paper_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.app.backtest.engine import BacktestEngine
    from backend.app.strategy.sahil_5param import StrategySignalResult, StyleProfile

    start_h = datetime(2026, 4, 15, 3, 45, tzinfo=UTC)
    bars = [
        (start_h + timedelta(hours=0), 99.0, 100.0, 98.0, 99.5),     # 0: signal
        (start_h + timedelta(hours=1), 99.5, 101.0, 99.0, 100.5),    # 1: entry ~100.10
        (start_h + timedelta(hours=2), 100.5, 116.0, 100.2, 115.0),  # 2: T1=115 hit (<15 bars)
        (start_h + timedelta(hours=3), 114.0, 115.0, 108.0, 110.0),  # 3: pullback above BE
        (start_h + timedelta(hours=4), 109.0, 110.0, 99.0, 99.5),    # 4: drops to entry (NOT SL=90)
    ]
    h_df = _daily_bar_df(bars)
    h_df["bar_close_time"] = [b[0] + timedelta(hours=1) for b in bars]
    sig = StrategySignalResult(
        symbol="BEFAST",
        segment="CASH",
        strategy_key="sahil_5param",
        style_profile=StyleProfile.SWING_CORE,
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
        entry_price=100.0,
        stop_loss=90.0,
        lot1_target=115.0,
        bar_close_time_utc=pd.Timestamp(start_h + timedelta(hours=1)),
    )
    bt = BacktestEngine().run(
        symbol="BEFAST",
        segment="CASH",
        style=StyleProfile.SWING_CORE,
        trend_df=h_df,
        momentum_df=h_df,
        exec_df=h_df,
        initial_capital=1_000_000.0,
        lot_size=1,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: sig},
        simulate_circuit_breaker=False,
        immediate_breakeven_on_lot1=True,
    )
    assert len(bt.list_of_trades) == 1
    tr = bt.list_of_trades[0]
    assert tr.breakeven_trailed is True
    assert tr.exit_reason == "BREAKEVEN_TRAIL_SL"
    assert tr.lot2_exit_price >= 99.5

    # Parity check in PaperTradingSimulator
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    engine, sf, sim = await _make_isolated_sim(tmp_path)
    try:
        t0 = datetime.now(UTC) + timedelta(hours=2)
        p_bars = [
            (t0 + timedelta(hours=0), 99.5, 101.0, 99.0, 100.5),
            (t0 + timedelta(hours=1), 100.5, 116.0, 100.2, 115.0),
            (t0 + timedelta(hours=2), 114.0, 115.0, 108.0, 110.0),
            (t0 + timedelta(hours=3), 109.0, 110.0, 99.0, 99.5),
        ]
        p_df = _daily_bar_df(p_bars)
        p_df["bar_close_time"] = [b[0] + timedelta(hours=1) for b in p_bars]
        write_candles(p_df, "NSE", "CASH", "1H", "BEPAPER")
        staged = await sim.stage_order(
            PaperOrderStageRequest(
                symbol="BEPAPER",
                segment="CASH",
                strategy_key="sahil_5param",
                style_profile="swing_core",
                direction="LONG",
                order_type="BUY_STOP",
                trigger_price=100.0,
                initial_sl=90.0,
                lot1_target=115.0,
                lot_size=1,
            ),
            total_capital=1_000_000.0,
        )
        res = await sim.simulate_from_parquet_candles(
            exchange="NSE", as_of_utc=t0 + timedelta(hours=6)
        )
        assert res["lot1_hit_count"] == 1
        assert res["closed_count"] == 1
        async with sf() as session:
            done = (
                await session.execute(
                    select(PaperTrade).where(PaperTrade.id == staged.trade_id)
                )
            ).scalar_one()
            assert done.status == "CLOSED"
            assert done.lot2_exit_price is not None and done.lot2_exit_price >= 99.5
    finally:
        await engine.dispose()


def test_v21_upgrade4_dynamic_max_futures_lots_and_trade_r() -> None:
    from backend.app.backtest.engine import BacktestEngine
    from backend.app.risk.sizer import calculate_position_size
    from backend.app.strategy.sahil_5param import StrategySignalResult, StyleProfile

    sized = calculate_position_size(
        segment="FNO",
        total_capital=100_000_000.0,
        one_r_rupees=192_307.0,
        size_multiplier=1.0,
        entry_price=10_000.0,
        stop_loss=9_850.0,
        lot_size=65,
    )
    assert sized.approved is True
    assert sized.lots_count > 2
    assert sized.lots_count == 19

    # Verify SimulatedBacktestTrade.trade_r == round(net_pnl / actual_risk_rupees, 4)
    start_d = datetime(2026, 4, 1, 3, 45, tzinfo=UTC)
    df = _daily_bar_df(
        [
            (start_d + timedelta(days=0), 9990.0, 10000.0, 9980.0, 9995.0),
            (start_d + timedelta(days=1), 9995.0, 10010.0, 9990.0, 10005.0),
            (start_d + timedelta(days=2), 10005.0, 10010.0, 9840.0, 9860.0),
        ]
    )
    sig = StrategySignalResult(
        symbol="DYNR",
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
        atr_value=50.0,
        obv_status="PASS",
        price_action_tag="HAMMER",
        fib_zone="STRONG_FIB_38",
        entry_price=10_000.0,
        stop_loss=9_850.0,
        lot1_target=10_300.0,
        bar_close_time_utc=pd.Timestamp(start_d + timedelta(hours=6, minutes=15)),
    )
    rep = BacktestEngine().run(
        symbol="DYNR",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        initial_capital=100_000_000.0,
        lot_size=65,
        warmup_bars=0,
        mc_runs=1_000,
        precomputed_signals={0: sig},
        simulate_circuit_breaker=False,
        simulate_fno_rollover=False,
    )
    assert len(rep.list_of_trades) == 1
    tr = rep.list_of_trades[0]
    expected_actual_risk = round(abs(tr.entry_price - tr.initial_sl) * tr.total_qty, 2)
    assert tr.actual_risk_rupees == expected_actual_risk
    assert tr.trade_r == pytest.approx(round(tr.net_pnl / expected_actual_risk, 4), abs=1e-4)


def test_v21_upgrade5_near_expiry_rollover_skip_vs_normal_expiry_rollover() -> None:
    from datetime import date

    from backend.app.backtest.engine import BacktestEngine
    from backend.app.strategy.sahil_5param import StrategySignalResult, StyleProfile

    def _run_window(start_d: date, end_d: date) -> int:
        days: list[tuple[datetime, float, float, float, float]] = []
        cur = start_d
        while cur <= end_d:
            if cur.weekday() < 5:
                days.append((datetime(cur.year, cur.month, cur.day, 3, 45, tzinfo=UTC),
                             1000.0, 1005.0, 995.0, 1000.0))
            cur += timedelta(days=1)
        df = _daily_bar_df(days)
        sig = StrategySignalResult(
            symbol="NEARR",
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
            bar_close_time_utc=pd.Timestamp(days[0][0] + timedelta(hours=6, minutes=15)),
        )
        rep = BacktestEngine().run(
            symbol="NEARR",
            segment="FNO",
            style=StyleProfile.POSITIONAL,
            trend_df=df,
            momentum_df=df,
            exec_df=df,
            initial_capital=1_000_000.0,
            lot_size=100,
            warmup_bars=0,
            mc_runs=1_000,
            precomputed_signals={0: sig},
            simulate_circuit_breaker=False,
            simulate_fno_rollover=True,
            skip_rollover_within_days=3,
        )
        assert rep.open_position_mtm is not None
        return rep.open_position_mtm.rollover_count

    # Sep 2025 expiry is Tue 2025-09-30: enter Fri 2025-09-26 (4d? use Mon 2025-09-29 -> 1d)
    assert _run_window(date(2025, 9, 26), date(2025, 10, 3)) == 0
    # Enter 15+ days before Sep 2025 expiry -> rolls normally
    assert _run_window(date(2025, 9, 12), date(2025, 10, 3)) == 1


def test_v21_upgrade6_batch_coverage_data_start_data_end_in_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    dummy_df = _daily_bar_df(
        [
            (datetime(2025, 1, 1, 3, 45, tzinfo=UTC) + timedelta(days=i), 100, 101, 99, 100)
            for i in range(5)
        ]
    )
    monkeypatch.setattr(
        backtest_router,
        "_load_mtf_frames",
        lambda *_a, **_kw: (dummy_df, dummy_df, dummy_df, False, dummy_df, dummy_df, dummy_df),
    )
    monkeypatch.setattr(
        backtest_router,
        "resolve_contract_lot_size",
        lambda **_kw: (100, "NSE_FO_MKTLOTS_CSV", None),
    )
    monkeypatch.setattr(
        backtest_router.BacktestEngine,
        "run",
        lambda self, **_kw: SimpleNamespace(
            overview={
                "total_trades": 0,
                "win_rate_pct": 0.0,
                "profit_factor": None,
                "net_profit": 0.0,
                "net_profit_pct": 0.0,
                "max_drawdown_pct": 0.0,
                "data_mode": "MTF",
            },
            performance_summary={"all": SimpleNamespace(skewness=None)},
            open_position_mtm=None,
            list_of_trades=[],
            properties={
                "cost_schedule_version": "2026-04-01",
                "start_date": "2025-01-01",
                "end_date": "2026-12-24",
            },
            cost_schedule_version="2026-04-01",
        ),
    )

    batch_out = backtest_router._run_batch_backtest_sync(
        symbols=["INFY"],
        exchange="NSE",
        segment="FNO",
        strategy_key="sahil_5param",
        style=backtest_router.StyleProfile.POSITIONAL,
        initial_capital=1_000_000.0,
        start_date=None,
        end_date=None,
        directions=("LONG",),
        cash_fallback_on_oversized=True,
        sahil_params=None,
    )
    assert batch_out["results"][0]["data_start"] == "2025-01-01"
    assert batch_out["results"][0]["data_end"] == "2026-12-24"

    xlsx = export_batch_backtest(
        batch_out, fmt="xlsx", output_path=tmp_path / "batch_cov.xlsx"
    )
    wb = load_workbook(xlsx)
    ws = wb["Per-Symbol Breakdown"]
    hdr = [c.value for c in ws[1]]
    row = dict(zip(hdr, [c.value for c in ws[2]], strict=True))
    assert row["Data Start"] == "2025-01-01"
    assert row["Data End"] == "2026-12-24"


def test_audit11_01_immediate_be_does_not_bypass_min_base_for_pivot_trail() -> None:
    from backend.app.strategy.runner_trail import compute_runner_trail_stop

    start_h = datetime(2026, 6, 1, 3, 45, tzinfo=UTC)
    two_bars = _daily_bar_df(
        [
            (start_h + timedelta(hours=0), 120.0, 125.0, 118.0, 124.0),
            (start_h + timedelta(hours=1), 124.0, 128.0, 122.0, 127.0),
        ]
    )
    two_bars["bar_close_time"] = [start_h + timedelta(hours=i + 1) for i in range(2)]

    # Only 2 bars since Lot 1 exit (< 15 on 1H): must NOT trail above entry_price=100.0
    early = compute_runner_trail_stop(
        direction="LONG",
        entry_price=100.0,
        current_sl=100.0,
        lot1_exited=True,
        bars_since_lot1=two_bars,
        exec_tf="1H",
        exec_atr5=2.0,
        breakeven_already_armed=True,
        immediate_breakeven_on_lot1=True,
    )
    assert early.breakeven_armed is True
    assert early.should_ratchet is False
    assert early.new_sl == 100.0

    # Once 15 bars mature on 1H, pivotal ATR(5) trail DOES ratchet above entry_price
    fifteen_bars = _daily_bar_df(
        [
            (start_h + timedelta(hours=i), 120.0 + i * 0.2, 125.0 + i * 0.2, 118.0 + i * 0.2, 124.0)
            for i in range(15)
        ]
    )
    fifteen_bars["bar_close_time"] = [start_h + timedelta(hours=i + 1) for i in range(15)]
    mature = compute_runner_trail_stop(
        direction="LONG",
        entry_price=100.0,
        current_sl=100.0,
        lot1_exited=True,
        bars_since_lot1=fifteen_bars,
        exec_tf="1H",
        exec_atr5=2.0,
        breakeven_already_armed=True,
        immediate_breakeven_on_lot1=True,
    )
    assert mature.should_ratchet is True
    assert mature.new_sl == pytest.approx(116.0, abs=0.05)
