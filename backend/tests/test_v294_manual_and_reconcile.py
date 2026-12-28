"""V2.9.4 regression tests for manual Trade Book entries & startup auto-reconciliation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from backend.app.core.config import REPO_ROOT, settings
from backend.app.journal.paper_simulator import (
    PaperManualTradeRequest,
    PaperOrderStageRequest,
    PaperTradingSimulator,
)
from backend.app.main import create_app
from backend.app.models import database as db_mod
from backend.app.risk.circuit_breaker import RiskEngineService
from backend.app.storage.parquet_store import write_candles


async def _init_temp_db(tmp_path: Path, name: str = "v294.db"):
    db_path = tmp_path / name
    alembic_cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    alembic_command.upgrade(alembic_cfg, "head")

    async_eng = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}", pool_size=1, max_overflow=0
    )
    session_factory = async_sessionmaker(
        async_eng, class_=AsyncSession, expire_on_commit=False
    )
    return db_path, async_eng, session_factory


def _make_daily_bars(rows: list[tuple[str, float, float, float, float]]) -> pd.DataFrame:
    recs = []
    for d_iso, op, hi, lo, cl in rows:
        dt = datetime.fromisoformat(f"{d_iso}T03:45:00+00:00")
        cl_dt = dt + timedelta(hours=6, minutes=15)
        recs.append(
            {
                "bar_open_time": dt,
                "bar_close_time": cl_dt,
                "open": op,
                "high": hi,
                "low": lo,
                "close": cl,
                "volume": 250_000,
                "oi": pd.NA,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    return pd.DataFrame(recs)


class TestManualTradeEntries:
    """Task A1: POST /api/v1/paper/trades/manual for OPEN & CLOSED trades."""

    async def test_manual_open_and_closed_accounting_penalty_and_validation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, async_eng, session_factory = await _init_temp_db(tmp_path, "manual.db")
        import backend.app.journal.paper_simulator as ps_mod
        import backend.app.risk.circuit_breaker as cb_mod
        import backend.app.routers.paper as paper_router_mod

        monkeypatch.setattr(db_mod, "AsyncSessionLocal", session_factory)
        monkeypatch.setattr(paper_router_mod, "AsyncSessionLocal", session_factory)
        orig_ps_init = ps_mod.PaperTradingSimulator.__init__

        def _patched_ps_init(self, **kwargs):
            kwargs.setdefault("session_factory", session_factory)
            kwargs.setdefault(
                "risk_engine", RiskEngineService(session_factory=session_factory)
            )
            orig_ps_init(self, **kwargs)

        orig_cb_init = cb_mod.RiskEngineService.__init__

        def _patched_cb_init(self, **kwargs):
            kwargs.setdefault("session_factory", session_factory)
            orig_cb_init(self, **kwargs)

        monkeypatch.setattr(ps_mod.PaperTradingSimulator, "__init__", _patched_ps_init)
        monkeypatch.setattr(cb_mod.RiskEngineService, "__init__", _patched_cb_init)

        try:
            app = create_app(enable_lockfile=False, reconcile_paper_on_startup=False)
            with TestClient(app, base_url="http://127.0.0.1:8000") as client:
                csrf = client.get("/api/v1/system/session").json()["csrf_token"]
                headers = {"X-QuantPulse-Token": csrf}

                # 1) OPEN manual FNO trade (2 lots x 250 = 500 -> split 250 / 250)
                r_open = client.post(
                    "/api/v1/paper/trades/manual",
                    headers=headers,
                    json={
                        "status_mode": "OPEN",
                        "symbol": "RELIANCE",
                        "segment": "FNO",
                        "strategy_key": "master_mtf_custom",
                        "style_profile": "positional",
                        "direction": "LONG",
                        "entry_price": 1300.0,
                        "initial_sl": 1250.0,
                        "lot1_target": 1400.0,
                        "lots": 2,
                        "lot_size": 250,
                        "entry_time_utc": "2026-12-01T04:00:00+00:00",
                        "capa_notes": "Manual live fill",
                    },
                )
                assert r_open.status_code == 200, r_open.text
                d_open = r_open.json()
                assert d_open["status"] == "OPEN"
                assert d_open["symbol"] == "RELIANCE"

                # 2) CLOSED manual CASH trade with oversized non-gap loss -> behavior_penalty = -1
                r_closed_pen = client.post(
                    "/api/v1/paper/trades/manual",
                    headers=headers,
                    json={
                        "status_mode": "CLOSED",
                        "symbol": "INFY",
                        "segment": "CASH",
                        "strategy_key": "sahil_5param",
                        "style_profile": "positional",
                        "direction": "LONG",
                        "entry_price": 1000.0,
                        "initial_sl": 950.0,
                        "total_qty": 100,
                        "entry_time_utc": "2026-12-01T04:00:00+00:00",
                        "exit_price": 900.0,
                        "exit_time_utc": "2026-12-05T10:00:00+00:00",
                        "is_gap_event": False,
                        "update_risk_state": True,
                    },
                )
                assert r_closed_pen.status_code == 200, r_closed_pen.text
                d_pen = r_closed_pen.json()
                assert d_pen["status"] == "CLOSED"
                assert d_pen["behavior_penalty"] == -1

                # 3) CLOSED manual trade with gap waiver -> behavior_penalty = 0 & exact identity
                r_closed_gap = client.post(
                    "/api/v1/paper/trades/manual",
                    headers=headers,
                    json={
                        "status_mode": "CLOSED",
                        "symbol": "TCS",
                        "segment": "CASH",
                        "strategy_key": "sahil_5param",
                        "style_profile": "positional",
                        "direction": "LONG",
                        "entry_price": 1000.0,
                        "initial_sl": 950.0,
                        "total_qty": 100,
                        "entry_time_utc": "2026-12-01T04:00:00+00:00",
                        "exit_price": 900.0,
                        "exit_time_utc": "2026-12-05T10:00:00+00:00",
                        "is_gap_event": True,
                        "update_risk_state": False,
                    },
                )
                assert r_closed_gap.status_code == 200, r_closed_gap.text
                d_closed_gap = r_closed_gap.json()
                assert d_closed_gap["behavior_penalty"] == 0

                # Verify Gross - Charges == Net & FNO split across listed trades
                listed = client.get("/api/v1/paper/trades").json()["trades"]
                by_id = {row["id"]: row for row in listed}
                fno_row = by_id[d_open["trade_id"]]
                assert fno_row["total_qty"] == 500
                assert fno_row["lot1_qty"] == 250
                assert fno_row["lot2_qty"] == 250
                assert fno_row["last_simulated_bar_utc"] == "2026-12-01T04:00:00+00:00"

                for tid in (d_pen["trade_id"], d_closed_gap["trade_id"]):
                    crow = by_id[tid]
                    assert round(crow["gross_pnl"] - crow["total_charges"], 2) == crow["net_pnl"]

                # 4) Validation errors -> HTTP 422
                bad_sl = client.post(
                    "/api/v1/paper/trades/manual",
                    headers=headers,
                    json={
                        "status_mode": "OPEN",
                        "symbol": "SBIN",
                        "segment": "CASH",
                        "direction": "LONG",
                        "entry_price": 500.0,
                        "initial_sl": 510.0,
                        "total_qty": 10,
                    },
                )
                assert bad_sl.status_code == 422

                bad_exit_dt = client.post(
                    "/api/v1/paper/trades/manual",
                    headers=headers,
                    json={
                        "status_mode": "CLOSED",
                        "symbol": "SBIN",
                        "segment": "CASH",
                        "direction": "LONG",
                        "entry_price": 500.0,
                        "initial_sl": 480.0,
                        "total_qty": 10,
                        "entry_time_utc": "2026-12-05T10:00:00+00:00",
                        "exit_price": 520.0,
                        "exit_time_utc": "2026-12-01T10:00:00+00:00",
                    },
                )
                assert bad_exit_dt.status_code == 422

                bad_fno_mult = client.post(
                    "/api/v1/paper/trades/manual",
                    headers=headers,
                    json={
                        "status_mode": "OPEN",
                        "symbol": "RELIANCE",
                        "segment": "FNO",
                        "direction": "LONG",
                        "entry_price": 1300.0,
                        "initial_sl": 1250.0,
                        "total_qty": 100,
                        "lot_size": 250,
                    },
                )
                assert bad_fno_mult.status_code == 422

                # Check RiskState incremented strictly once (update_risk_state=True on INFY only)
                async with session_factory() as s:
                    cnt = (
                        await s.execute(
                            text(
                                "SELECT logged_losses_count FROM risk_state "
                                "WHERE strategy_key='sahil_5param' AND style_profile='positional'"
                            )
                        )
                    ).scalar_one()
                    assert cnt == 1
        finally:
            await async_eng.dispose()


class TestStartupAutoReconciliation:
    """Task A2: Startup reconciliation fills PENDING -> OPEN and closes OPEN on SL/TP."""

    async def test_startup_reconcile_fills_pending_and_closes_open_isolated(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, async_eng, session_factory = await _init_temp_db(tmp_path, "boot.db")
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        monkeypatch.setattr(db_mod, "AsyncSessionLocal", session_factory)

        # Isolate default PaperTradingSimulator & RiskEngineService session factories
        import backend.app.journal.paper_simulator as ps_mod
        import backend.app.risk.circuit_breaker as cb_mod
        import backend.app.routers.paper as paper_router_mod
        import backend.app.services.runtime_state as rs_mod

        monkeypatch.setattr(paper_router_mod, "AsyncSessionLocal", session_factory)

        orig_ps_init = ps_mod.PaperTradingSimulator.__init__

        def _patched_ps_init(self, **kwargs):
            kwargs.setdefault("session_factory", session_factory)
            kwargs.setdefault(
                "risk_engine", RiskEngineService(session_factory=session_factory)
            )
            orig_ps_init(self, **kwargs)

        monkeypatch.setattr(ps_mod.PaperTradingSimulator, "__init__", _patched_ps_init)
        monkeypatch.setattr(rs_mod, "AsyncSessionLocal", session_factory)
        orig_cb_init = cb_mod.RiskEngineService.__init__

        def _patched_cb_init(self, **kwargs):
            kwargs.setdefault("session_factory", session_factory)
            orig_cb_init(self, **kwargs)

        monkeypatch.setattr(cb_mod.RiskEngineService, "__init__", _patched_cb_init)

        try:
            sim = PaperTradingSimulator(session_factory=session_factory)
            # 1) PENDING order that should trigger on 2026-12-10 bar (high 106 >= 105)
            p_res = await sim.stage_order(
                PaperOrderStageRequest(
                    symbol="TRIGSYM",
                    segment="CASH",
                    strategy_key="sahil_5param",
                    style_profile="positional",
                    direction="LONG",
                    order_type="BUY_STOP",
                    trigger_price=105.0,
                    initial_sl=95.0,
                    lot1_target=125.0,
                ),
                total_capital=1_000_000.0,
            )
            # Adjust staged_at_utc in DB so 2026-12-10 bar is strictly newer
            async with session_factory() as s:
                await s.execute(
                    text(
                        "UPDATE paper_trades SET five_param_snapshot_json = "
                        "replace(five_param_snapshot_json, :cur_yr, '2026-12-08T00:00:00+00:00') "
                        "WHERE id = :tid"
                    ),
                    {"cur_yr": datetime.now(UTC).strftime("%Y-"), "tid": p_res.trade_id},
                )
                # Also safely overwrite snapshot cleanly with known staged_at_utc
                import json

                raw = (
                    await s.execute(
                        text("SELECT five_param_snapshot_json FROM paper_trades WHERE id=:tid"),
                        {"tid": p_res.trade_id},
                    )
                ).scalar_one()
                obj = json.loads(raw)
                obj["staged_at_utc"] = "2026-12-08T00:00:00+00:00"
                obj["last_simulated_bar_utc"] = "2026-12-08T10:00:00+00:00"
                await s.execute(
                    text("UPDATE paper_trades SET five_param_snapshot_json=:snap WHERE id=:tid"),
                    {"snap": json.dumps(obj), "tid": p_res.trade_id},
                )
                await s.commit()

            write_candles(
                _make_daily_bars(
                    [
                        ("2026-12-09", 100.0, 102.0, 99.0, 101.0),
                        ("2026-12-10", 104.0, 108.0, 103.0, 107.0),
                    ]
                ),
                "NSE",
                "CASH",
                "1D",
                "TRIGSYM",
            )

            # 2) OPEN manual trade that hits SL (low 94 <= 95) on 2026-12-10
            o_res = await sim.log_manual_trade(
                PaperManualTradeRequest(
                    status_mode="OPEN",
                    symbol="SLSYM",
                    segment="CASH",
                    strategy_key="sahil_5param",
                    style_profile="positional",
                    direction="LONG",
                    entry_price=100.0,
                    initial_sl=95.0,
                    lot1_target=120.0,
                    total_qty=50,
                    entry_time_utc=datetime(2026, 12, 8, 10, 0, tzinfo=UTC),
                )
            )
            write_candles(
                _make_daily_bars(
                    [
                        ("2026-12-09", 100.0, 103.0, 99.0, 101.0),
                        ("2026-12-10", 98.0, 99.0, 94.0, 94.5),
                    ]
                ),
                "NSE",
                "CASH",
                "1D",
                "SLSYM",
            )

            app = create_app(enable_lockfile=False, reconcile_paper_on_startup=True)
            with TestClient(app, base_url="http://127.0.0.1:8000") as client:
                resp = client.get("/api/v1/paper/trades")
                assert resp.status_code == 200
                body = resp.json()
                rec = body["last_reconcile"]
                assert rec is not None
                assert rec["trigger"] == "startup"
                assert rec["error"] is None
                assert rec["checked"] == 2
                assert rec["filled"] == 1
                assert rec["closed"] == 1
                assert set(rec["updated_trade_ids"]) == {p_res.trade_id, o_res.trade_id}

                by_id = {t["id"]: t for t in body["trades"]}
                assert by_id[p_res.trade_id]["status"] == "OPEN"
                assert by_id[o_res.trade_id]["status"] == "CLOSED"
                assert by_id[o_res.trade_id]["net_pnl"] < 0
        finally:
            await async_eng.dispose()
