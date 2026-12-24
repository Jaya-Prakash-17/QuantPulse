"""Tests for official NSE F&O Market Lot Registry, API auto-resolution & F&O P&L accuracy."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.core.config import settings
from backend.app.main import create_app
from backend.app.models import database as database_mod
from backend.app.models.database import ensure_database_schema
from backend.app.routers import backtest as backtest_mod
from backend.app.routers import paper as paper_mod
from backend.app.routers import risk as risk_mod
from backend.app.routers import screener as screener_mod
from backend.app.services import runtime_state as runtime_state_mod
from backend.app.storage.csv_importer import resample_1d_to_htf
from backend.app.storage.parquet_store import write_candles
from backend.data.fno_lots import (
    parse_nse_fo_mktlots_csv,
    resolve_contract_lot_size,
    sync_official_nse_lot_sizes,
    upsert_fno_lot_sizes,
)

SAMPLE_NSE_CSV = (
    "UNDERLYING                          ,SYMBOL    ,DEC-26     ,JAN-27     ,FEB-27     \n"
    "NIFTY 50                            ,NIFTY     ,65         ,65         ,65         \n"
    "Derivatives on Individual Securities,Symbol    ,DEC-26     ,JAN-27     ,FEB-27     \n"
    "RELIANCE INDUSTRIES LTD             ,RELIANCE  ,500        ,500        ,500        \n"
    "APOLLO HOSPITALS ENTER. L           ,APOLLOHOSP,125        ,75         ,75         \n"
    "BOSCH LIMITED                       ,BOSCHLTD  ,25         ,15         ,15         \n"
)


def _make_trend_candles(n: int = 160, base: float = 1200.0) -> pd.DataFrame:
    start = datetime(2025, 1, 1, 3, 45, tzinfo=UTC)
    rows = []
    px = base
    for i in range(n):
        o = px
        c = px + (2.5 if i % 4 != 0 else -1.5)
        h = max(o, c) + 3.0
        lo = min(o, c) - 2.0
        t_open = start + timedelta(days=i)
        rows.append(
            {
                "bar_open_time": t_open,
                "bar_close_time": t_open + timedelta(hours=6, minutes=15),
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(lo, 2),
                "close": round(c, 2),
                "volume": 500_000 + i * 1_000,
                "oi": pd.NA,
                "is_closed": True,
                "source": "YFINANCE_HIST",
            }
        )
        px = c
    return pd.DataFrame(rows)


class TestNseFoMktlotsParserAndResolver:
    def test_parses_official_csv_and_captures_lot_revisions(self) -> None:
        records = parse_nse_fo_mktlots_csv(SAMPLE_NSE_CSV)
        by_sym = {r.symbol: r for r in records}
        assert set(by_sym.keys()) == {"NIFTY", "RELIANCE", "APOLLOHOSP", "BOSCHLTD"}
        assert by_sym["NIFTY"].lot_size == 65
        assert by_sym["RELIANCE"].lot_size == 500
        assert by_sym["APOLLOHOSP"].lot_size == 125
        assert by_sym["APOLLOHOSP"].next_lot_size == 75
        assert by_sym["APOLLOHOSP"].effective_month == "DEC-26"
        assert by_sym["BOSCHLTD"].lot_size == 25
        assert by_sym["BOSCHLTD"].next_lot_size == 15

    def test_sync_and_precedence_resolution(self, tmp_path: Path) -> None:
        db_file = tmp_path / "quantpulse.db"
        transport = httpx.MockTransport(
            lambda _req: httpx.Response(200, text=SAMPLE_NSE_CSV)
        )
        res = sync_official_nse_lot_sizes(db_path=db_file, transport=transport)
        assert res["symbols_synced"] == 4
        assert res["effective_month"] == "DEC-26"

        lot, src, meta = resolve_contract_lot_size(
            symbol="APOLLOHOSP", segment="FNO", db_path=db_file
        )
        assert lot == 125
        assert src == "NSE_FO_MKTLOTS_CSV"
        assert meta is not None and meta["next_lot_size"] == 75

        # CASH always stays 1 unless explicit override
        cash_lot, cash_src, _ = resolve_contract_lot_size(
            symbol="APOLLOHOSP", segment="CASH", db_path=db_file
        )
        assert cash_lot == 1
        assert cash_src == "CASH_EQUITY"

        # Explicit caller override respected
        ov_lot, ov_src, _ = resolve_contract_lot_size(
            symbol="APOLLOHOSP", segment="FNO", explicit_lot_size=250, db_path=db_file
        )
        assert ov_lot == 250
        assert ov_src == "EXPLICIT_OVERRIDE"


class TestFnoLotEndToEndPnlAndApis:
    def test_lot_size_propagates_to_screener_sizer_paper_pnl_and_backtest(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        db_file = tmp_path / "data" / "quantpulse.db"
        db_file.parent.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(settings.sqlite, "db_path", str(db_file))

        # Isolate SQLAlchemy engine/sessionmaker so tests never write to live data/quantpulse.db
        iso_engine = create_async_engine(
            f"sqlite+aiosqlite:///{db_file}",
            echo=False,
            pool_size=1,
            max_overflow=0,
            pool_pre_ping=True,
        )
        iso_sf = async_sessionmaker(iso_engine, class_=AsyncSession, expire_on_commit=False)
        monkeypatch.setattr(database_mod, "_async_engine", iso_engine)
        monkeypatch.setattr(database_mod, "AsyncSessionLocal", iso_sf)
        for mod in (backtest_mod, paper_mod, risk_mod, screener_mod, runtime_state_mod):
            monkeypatch.setattr(mod, "AsyncSessionLocal", iso_sf)
        asyncio.run(ensure_database_schema(iso_engine))

        # Populate NSE lot sizes in isolated test DB
        upsert_fno_lot_sizes(parse_nse_fo_mktlots_csv(SAMPLE_NSE_CSV), db_path=db_file)

        # Populate Parquet candles for NIFTY & RELIANCE FNO (1D, 1W, 1M, 1H)
        df = _make_trend_candles(160, base=1200.0)
        for sym in ("NIFTY", "RELIANCE"):
            write_candles(df, "NSE", "FNO", "1D", sym)
            write_candles(resample_1d_to_htf(df, "1W"), "NSE", "FNO", "1W", sym)
            write_candles(resample_1d_to_htf(df, "1M"), "NSE", "FNO", "1M", sym)
            write_candles(df, "NSE", "FNO", "1H", sym)

        client = TestClient(create_app(), base_url="http://127.0.0.1:8000")
        csrf = client.get("/api/v1/system/session").json()["csrf_token"]
        headers = {"Origin": "http://127.0.0.1:8000", "X-QuantPulse-Token": csrf}

        # 1. Lot-size lookup & list endpoints
        rel_lot = client.get("/api/v1/screener/lot-sizes/RELIANCE?segment=FNO")
        assert rel_lot.status_code == 200
        assert rel_lot.json()["lot_size"] == 500

        all_lots = client.get("/api/v1/screener/lot-sizes?symbols=NIFTY,APOLLOHOSP")
        assert all_lots.status_code == 200
        assert all_lots.json()["count"] == 2

        # 2. Screener scan returns lot_size + next_lot_size on FNO rows
        scan = client.post(
            "/api/v1/screener/scan",
            json={
                "symbols": ["RELIANCE"],
                "segment": "FNO",
                "strategy_key": "ema_score_leader",
                "style_profile": "swing_core",
                "directions": ["LONG"],
            },
            headers=headers,
        )
        assert scan.status_code == 200
        row0 = scan.json()["signals"][0]
        assert row0["lot_size"] == 500
        assert row0["next_lot_size"] == 500

        # 3. Risk size-preview auto-resolves NIFTY lot_size=65 when lot_size omitted
        sz = client.post(
            "/api/v1/risk/size-preview",
            json={
                "symbol": "NIFTY",
                "segment": "FNO",
                "entry_price": 24000.0,
                "stop_loss": 23980.0,
                "total_capital": 1_000_000.0,
            },
            headers=headers,
        )
        assert sz.status_code == 200
        sz_data = sz.json()
        assert sz_data["lot_size"] == 65
        assert sz_data["lot_size_source"] == "NSE_FO_MKTLOTS_CSV"
        if sz_data["approved"]:
            assert sz_data["total_qty"] % 65 == 0

        # 4. Paper stage + close computes true Futures contract P&L (qty = lots * 500)
        stage = client.post(
            "/api/v1/paper/stage",
            json={
                "symbol": "RELIANCE",
                "segment": "FNO",
                "direction": "LONG",
                "order_type": "BUY_STOP",
                "trigger_price": 1200.0,
                "initial_sl": 1198.0,  # 2-pt stop -> 2*500=₹1,000 per lot <= ₹1,923 1R
                "lot1_target": 1220.0,
                "total_capital": 1_000_000.0,
            },
            headers=headers,
        )
        assert stage.status_code == 200
        st_data = stage.json()
        assert st_data["lot_size"] == 500
        trade_id = st_data["trade_id"]

        trades_resp = client.get("/api/v1/paper/trades").json()
        staged_trade = next(t for t in trades_resp["trades"] if t["id"] == trade_id)
        assert staged_trade["lot_size"] == 500
        assert staged_trade["total_qty"] == 500  # 1 lot = 500 contracts

        # Closing a PENDING order must be rejected (AUDIT2-01)
        pending_close = client.post(
            f"/api/v1/paper/trades/{trade_id}/close",
            json={"exit_price": 1210.0, "is_gap_event": False},
            headers=headers,
        )
        assert pending_close.status_code == 409

        # Simulate trigger fill at 1200.0, then +10 INR move -> Gross P&L = 10 * 500 = +5,000 INR
        with closing(sqlite3.connect(str(db_file))) as conn:
            conn.execute(
                "UPDATE paper_trades SET status='OPEN', lot2_status='OPEN', entry_price=1200.0 "
                "WHERE id=?",
                (trade_id,),
            )
            conn.commit()

        closed = client.post(
            f"/api/v1/paper/trades/{trade_id}/close",
            json={"exit_price": 1210.0, "is_gap_event": False},
            headers=headers,
        )
        assert closed.status_code == 200
        trades_after = client.get("/api/v1/paper/trades").json()
        done_trade = next(t for t in trades_after["trades"] if t["id"] == trade_id)
        assert done_trade["gross_pnl"] == pytest.approx(5_000.0)
        assert done_trade["net_pnl"] > 4_000.0

        # 5. Backtest auto-resolves NIFTY lot_size=65 when lot_size omitted
        bt = client.post(
            "/api/v1/backtest/run",
            json={
                "symbol": "NIFTY",
                "exchange": "NSE",
                "segment": "FNO",
                "strategy_key": "sahil_5param",
                "style_profile": "swing_core",
                "initial_capital": 1_000_000.0,
                "mc_runs": 1_000,
            },
            headers=headers,
        )
        assert bt.status_code == 200
        props = bt.json()["properties"]
        assert props["lot_size"] == 65
        assert props["lot_size_source"] == "NSE_FO_MKTLOTS_CSV"

        # 6. /system/health exposes fno_lot_sizes_count
        health = client.get("/api/v1/system/health").json()
        assert health["fno_lot_sizes_count"] == 4
