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
from backend.app.journal.paper_simulator import PaperOrderStageRequest, PaperTradingSimulator
from backend.app.models.database import ensure_database_schema
from backend.app.models.tables import PaperTrade
from backend.app.risk.circuit_breaker import RiskEngineService
from backend.app.routers import catalog as catalog_router
from backend.app.routers import paper as paper_router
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
