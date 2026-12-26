"""Tests for V2.3 Interactive Trade Decision Advisor (POST /api/v1/screener/evaluate)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.strategy import setup_advisor as sa
from backend.app.strategy.sahil_5param import StyleProfile


def _synth_daily(n: int = 35) -> pd.DataFrame:
    cur = date(2025, 1, 1)
    rows: list[dict[str, Any]] = []
    px = 100.0
    for _ in range(n):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        rows.append(
            {
                "bar_open_time": datetime(cur.year, cur.month, cur.day, 3, 45, tzinfo=UTC),
                "bar_close_time": datetime(cur.year, cur.month, cur.day, 10, 0, tzinfo=UTC),
                "open": px,
                "high": px * 1.01,
                "low": px * 0.99,
                "close": px * 1.004,
                "volume": 50_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        px *= 1.004
        cur += timedelta(days=1)
    return pd.DataFrame(rows)


def _mock_row(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "symbol": "INFY",
        "segment": "FNO",
        "strategy_key": "master_mtf_custom",
        "style_profile": "swing_core",
        "direction": "LONG",
        "status": "SIGNAL_FIRED",
        "rejection_reason": None,
        "tf_score": 3,
        "adx_14": 32.0,
        "rsi_5": 28.0,
        "obv_status": "PASS",
        "price_action_tag": "MORNING_STAR",
        "entry_price": 1000.0,
        "stop_loss": 960.0,
        "lot1_target": 1080.0,
        "bar_close_time_utc": "2026-12-22T10:00:00+00:00",
        "confirm_status": "CONFIRMED",
        "confirm_level": None,
        "needs_confirm": False,
        "rsi_div_weekly": "NONE",
        "rsi_div_daily": "BULL_DIV",
        "rsi_div_hourly": "HID_BULL",
        "regime_status": "REGIME_OK",
        "rank_audit": [
            {"rank": "R1", "label": "Trend", "passed": True, "detail": "ADX=32.0"},
            {"rank": "R2", "label": "Pullback", "passed": True, "detail": "RSI(5)=28.0"},
            {"rank": "R3", "label": "ATR/Swing SL", "passed": True, "detail": "ATR=12.0"},
            {"rank": "R4", "label": "OBV", "passed": True, "detail": "PASS"},
            {"rank": "R5", "label": "Price Action", "passed": True, "detail": "MORNING_STAR"},
        ],
    }
    base.update(overrides)
    return base


def test_setup_advisor_returns_all_four_verdicts_accurately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = _synth_daily(35)
    monkeypatch.setattr(
        sa,
        "_load_advisor_frames",
        lambda *_a, **_kw: (sample, sample, sample, sample, sample, sample, "MTF_1H_EXEC"),
    )
    monkeypatch.setattr(sa, "load_nifty_daily_regime_df", lambda _ex: pd.DataFrame())
    monkeypatch.setattr(
        sa,
        "resolve_contract_lot_size",
        lambda symbol, segment: (250 if segment == "FNO" else 1, "TEST", None),
    )

    cases = [
        ("ENTER_CONFIRMED", _mock_row(status="SIGNAL_FIRED", confirm_status="CONFIRMED")),
        (
            "WAIT_FOR_CONFIRMATION",
            _mock_row(
                status="SIGNAL_FIRED",
                confirm_status="HIGH_BREAK_STOP",
                confirm_level=1002.5,
                needs_confirm=True,
            ),
        ),
        (
            "ADD_TO_WATCHLIST",
            _mock_row(
                status="WATCHING",
                rejection_reason="GFS_STD_WAIT_RSI40_ZONE",
                entry_price=None,
                stop_loss=None,
                lot1_target=None,
            ),
        ),
        (
            "IGNORE_AVOID",
            _mock_row(status="REJECTED", regime_status="NIFTY_NOT_IN_EXPANSION"),
        ),
    ]
    for exp_verdict, fake_row in cases:
        monkeypatch.setattr(
            sa,
            "evaluate_scanner_strategy",
            lambda _row=fake_row, **_kw: dict(_row),
        )
        out = sa.evaluate_setup_advisor(
            symbol="INFY",
            segment="FNO",
            strategy_key="master_mtf_custom",
            style_profile=StyleProfile.SWING_CORE,
            direction="LONG",
            capital=1_000_000.0,
        )
        ev = out["evaluations"][0]
        assert ev["verdict"] == exp_verdict
        assert len(ev["rule_checks"]) >= 3
        if exp_verdict == "ENTER_CONFIRMED":
            assert ev["action_plan"]["entry_price"] == 1000.0
            assert ev["action_plan"]["stop_loss"] == 960.0
            assert ev["action_plan"]["sl_pct"] == 4.0
            assert ev["action_plan"]["recommended_qty"] >= 0
            assert ev["divergence"]["divergence_priority"] == 2
        if exp_verdict == "WAIT_FOR_CONFIRMATION":
            assert ev["next_trigger_watch"] is not None
            assert "1,002.50" in ev["next_trigger_watch"]


@pytest.mark.parametrize(
    "strategy_key",
    [
        "sahil_5param",
        "master_mtf_custom",
        "gfs_standard",
        "gfs_advance",
        "adx_3atr_swing",
        "mod_bb_pullback",
        "range_retest",
        "ema_score_leader",
    ],
)
@pytest.mark.parametrize("segment", ["FNO", "CASH"])
def test_evaluate_endpoint_supports_all_8_strategies_and_segments(
    monkeypatch: pytest.MonkeyPatch,
    strategy_key: str,
    segment: str,
) -> None:
    sample = _synth_daily(40)
    monkeypatch.setattr(
        sa,
        "_load_advisor_frames",
        lambda *_a, **_kw: (sample, sample, sample, sample, sample, sample, "DAILY_EXEC"),
    )
    monkeypatch.setattr(sa, "load_nifty_daily_regime_df", lambda _ex: pd.DataFrame())
    monkeypatch.setattr(
        sa,
        "resolve_contract_lot_size",
        lambda symbol, segment: (100 if segment == "FNO" else 1, "TEST", None),
    )
    app = create_app(enable_lockfile=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        token = client.get("/api/v1/system/session").json()["csrf_token"]
        resp = client.post(
            "/api/v1/screener/evaluate",
            headers={"X-QuantPulse-Token": token},
            json={
                "symbol": "RELIANCE",
                "segment": segment,
                "strategy_key": strategy_key,
                "style_profile": "positional",
                "direction": "BOTH",
                "capital": 1_000_000.0,
                "risk_capital_mode": "DEDICATED_RISK",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["strategy_key"] == strategy_key
        assert data["segment"] == segment
        assert len(data["evaluations"]) == 2
        assert data["recommended_direction"] in ("LONG", "SHORT", "NONE")


def test_evaluate_endpoint_rejects_unknown_strategy() -> None:
    app = create_app(enable_lockfile=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        token = client.get("/api/v1/system/session").json()["csrf_token"]
        resp = client.post(
            "/api/v1/screener/evaluate",
            headers={"X-QuantPulse-Token": token},
            json={"symbol": "RELIANCE", "strategy_key": "unknown_strat"},
        )
        assert resp.status_code == 422
