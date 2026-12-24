"""Regression tests for Audit #5 fixes (AUDIT5-01 through AUDIT5-03)."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.app.models.database as db_mod
import backend.app.routers.risk as risk_router
from backend.app.backtest.metrics import TradeRecordForAudit, compute_12_metric_audit
from backend.app.risk.circuit_breaker import CircuitState, RiskSnapshot
from backend.app.risk.nse_margin import SymbolMarginRate


def test_metrics_near_constant_pnl_returns_json_safe_skewness() -> None:
    trades = [
        TradeRecordForAudit(
            direction="LONG",
            gross_pnl=val,
            total_charges=0.0,
            net_pnl=val,
            realized_r=1.0,
        )
        for val in (100.0, 100.0, 100.0, 100.0, 100.0 + 1e-15)
    ]
    audit = compute_12_metric_audit(trades)
    assert audit.skewness is None
    encoded = json.dumps(asdict(audit), allow_nan=False)
    assert '"skewness": null' in encoded


def test_backup_sqlite_db_cleans_up_tmp_file_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_db = tmp_path / "src.db"
    backup_dir = tmp_path / "backups"
    conn = sqlite3.connect(str(src_db))
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY)")
    conn.commit()
    conn.close()

    real_connect = sqlite3.connect

    class _FailingBackupConn:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def backup(self, target: Any) -> None:
            raise RuntimeError("simulated backup failure")

        def close(self) -> None:
            self._inner.close()

    def _fake_connect(path: str, *args: Any, **kwargs: Any) -> Any:
        inner = real_connect(path, *args, **kwargs)
        if str(path) == str(src_db):
            return _FailingBackupConn(inner)
        return inner

    monkeypatch.setattr(db_mod.sqlite3, "connect", _fake_connect)

    with pytest.raises(RuntimeError, match="simulated backup failure"):
        db_mod.backup_sqlite_db(source_db=src_db, backup_dir=backup_dir, keep_count=3)

    assert list(backup_dir.glob("*.db.tmp")) == []
    assert list(backup_dir.glob("quantpulse_*.db")) == []


def test_risk_size_preview_offloads_sqlite_lookups(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caller_threads: dict[str, int] = {}

    class _StubRiskService:
        async def get_or_create_state(self, **kwargs: Any) -> RiskSnapshot:
            return RiskSnapshot(
                strategy_key="sahil_5param",
                style_profile="swing_core",
                total_capital=1_000_000.0,
                risk_mode="CONSERVATIVE",
                logged_losses_count=0,
                system_accuracy_pct=21.0,
                current_loss_streak=0,
                circuit_state=CircuitState.INDIFFERENT,
                current_obs_pct=0.1923,
                current_oas=520,
                current_r_value=1_923.08,
                size_multiplier=1.0,
                react_consecutive_wins=0,
            )

    def _stub_lot(**kwargs: Any) -> tuple[int, str, dict[str, Any] | None]:
        caller_threads["lot"] = threading.get_ident()
        return 500, "NSE_FO_MKTLOTS_CSV", {"next_lot_size": 500}

    def _stub_margin(**kwargs: Any) -> SymbolMarginRate:
        caller_threads["margin"] = threading.get_ident()
        return SymbolMarginRate(
            symbol="RELIANCE",
            segment="FNO",
            active_margin_pct=20.0,
            fno_margin_pct=20.0,
            fno_span_pct=16.5,
            fno_elm_pct=3.5,
            cash_delivery_pct=100.0,
            cash_upfront_pct=20.0,
            daily_volatility=0.015,
            trade_date="2026-12-24",
            source="NSE_FOVOLT_CSV",
        )

    monkeypatch.setattr(risk_router, "RiskEngineService", _StubRiskService)
    monkeypatch.setattr(risk_router, "resolve_contract_lot_size", _stub_lot)
    monkeypatch.setattr(risk_router, "resolve_symbol_margin_rate", _stub_margin)

    mini_app = FastAPI()
    mini_app.include_router(risk_router.router)
    client = TestClient(mini_app)

    resp = client.post(
        "/api/v1/risk/size-preview",
        json={
            "symbol": "RELIANCE",
            "segment": "FNO",
            "direction": "LONG",
            "entry_price": 1200.0,
            "stop_loss": 1198.0,
            "total_capital": 1_000_000.0,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["lot_size"] == 500
    assert data["margin_pct"] == pytest.approx(20.0)
    assert set(caller_threads) == {"lot", "margin"}
