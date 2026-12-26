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


def test_audit23_02_gfs_opposing_weekly_div_is_advisory_not_hard_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = _synth_daily(35)
    monkeypatch.setattr(
        sa,
        "_load_advisor_frames",
        lambda *_a, **_kw: (sample, sample, sample, sample, sample, sample, "GFS_1M_1W_1D"),
    )
    monkeypatch.setattr(sa, "load_nifty_daily_regime_df", lambda _ex: pd.DataFrame())
    monkeypatch.setattr(
        sa,
        "resolve_contract_lot_size",
        lambda symbol, segment: (250 if segment == "FNO" else 1, "TEST", None),
    )

    for gfs_key in ("gfs_standard", "gfs_advance"):
        # Opposing 1W div + clean 1D div -> NOT hard-blocked; advisory caution note preserved
        weekly_opp = _mock_row(
            strategy_key=gfs_key,
            style_profile="positional",
            status="SIGNAL_FIRED",
            confirm_status="HIGH_BREAK_STOP",
            confirm_level=1002.0,
            needs_confirm=True,
            rsi_div_weekly="BEAR_DIV",
            rsi_div_daily="NONE",
            rsi_div_hourly="NONE",
        )
        monkeypatch.setattr(
            sa,
            "evaluate_scanner_strategy",
            lambda _row=weekly_opp, **_kw: dict(_row),
        )
        out_w = sa.evaluate_setup_advisor(
            symbol="INFY",
            segment="FNO",
            strategy_key=gfs_key,
            style_profile=StyleProfile.POSITIONAL,
            direction="LONG",
        )
        ev_w = out_w["evaluations"][0]
        assert ev_w["verdict"] in ("WAIT_FOR_CONFIRMATION", "ENTER_CONFIRMED")
        assert ev_w["divergence"]["divergence_priority"] == -1
        assert "Caution" in ev_w["divergence"]["divergence_note"]
        div_check = next(c for c in ev_w["rule_checks"] if c["rule_id"] == "rsi_divergence")
        assert div_check["status"] == "WAIT"

        # Opposing 1D div (even with empty rejection_reason) -> hard-blocked with explicit reason
        daily_opp = _mock_row(
            strategy_key=gfs_key,
            style_profile="positional",
            status="SIGNAL_FIRED",
            rejection_reason=None,
            rsi_div_weekly="NONE",
            rsi_div_daily="BEAR_DIV",
            rsi_div_hourly="NONE",
        )
        monkeypatch.setattr(
            sa,
            "evaluate_scanner_strategy",
            lambda _row=daily_opp, **_kw: dict(_row),
        )
        out_d = sa.evaluate_setup_advisor(
            symbol="INFY",
            segment="FNO",
            strategy_key=gfs_key,
            style_profile=StyleProfile.POSITIONAL,
            direction="LONG",
        )
        ev_d = out_d["evaluations"][0]
        assert ev_d["verdict"] == "IGNORE_AVOID"
        assert "Opposing RSI(14) divergence (BEAR_DIV)" in ev_d["verdict_summary"]


def test_audit23_05_eod_fallback_uses_weekly_daily_labels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = _synth_daily(35)
    monkeypatch.setattr(
        sa,
        "_load_advisor_frames",
        lambda *_a, **_kw: (
            sample,
            sample,
            sample,
            sample,
            sample,
            sample,
            "POSITIONAL_EOD_FALLBACK",
        ),
    )
    monkeypatch.setattr(sa, "load_nifty_daily_regime_df", lambda _ex: pd.DataFrame())
    monkeypatch.setattr(
        sa,
        "resolve_contract_lot_size",
        lambda symbol, segment: (1, "TEST", None),
    )
    fb_row = _mock_row(
        strategy_key="sahil_5param",
        style_profile="swing_core",
        rsi_div_weekly="BULL_DIV",
        rsi_div_daily="HID_BULL",
        rsi_div_hourly="BEAR_DIV",
    )
    monkeypatch.setattr(
        sa,
        "evaluate_scanner_strategy",
        lambda **_kw: dict(fb_row),
    )
    out = sa.evaluate_setup_advisor(
        symbol="INFY",
        segment="CASH",
        strategy_key="sahil_5param",
        style_profile=StyleProfile.SWING_CORE,
        direction="LONG",
    )
    div = out["evaluations"][0]["divergence"]
    assert div["htf_label"] == "1W"
    assert div["ltf_label"] == "1D"
    assert div["htf_div"] == "BULL_DIV"
    assert div["ltf_div"] == "HID_BULL"
    assert div["divergence_priority"] == 2


def test_audit23_06_advisor_master_custom_defaults_match_test_b_winner() -> None:
    cfg = sa.resolve_default_advisor_params("master_mtf_custom")
    assert cfg.min_sl_pct == 3.0
    assert cfg.max_sl_pct == 8.0
    assert cfg.candle_tier_filter == "TIER_1"
    assert cfg.runner_trail_mode == "daily_swing_low"
    assert cfg.skip_last_15m_entries is True
    assert cfg.skip_midday_chop is True
    assert cfg.regime_gate_enabled is True
    assert cfg.regime_gate_mode == "ema_20_50_200"
    assert cfg.block_opposing_divergence is True
    assert cfg.use_ranked_patterns is True
    # Base MASTER_CUSTOM_DEFAULT_PARAMS in sahil_5param.py remains untouched
    from backend.app.strategy.sahil_5param import MASTER_CUSTOM_DEFAULT_PARAMS

    assert MASTER_CUSTOM_DEFAULT_PARAMS.min_sl_pct == 1.5


def test_gfs_son_rule_row_shows_only_1d_and_formats_two_decimals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sample = _synth_daily(35)
    monkeypatch.setattr(
        sa,
        "_load_advisor_frames",
        lambda *_a, **_kw: (sample, sample, sample, sample, sample, sample, "GFS_1M_1W_1D"),
    )
    monkeypatch.setattr(sa, "load_nifty_daily_regime_df", lambda _ex: pd.DataFrame())
    monkeypatch.setattr(
        sa,
        "resolve_contract_lot_size",
        lambda symbol, segment: (250 if segment == "FNO" else 1, "TEST", None),
    )
    adv_row = _mock_row(
        strategy_key="gfs_advance",
        style_profile="positional",
        status="WATCHING",
        rejection_reason="GFS_ADV_WAIT_RSI60_CROSS",
        monthly_rsi14=76.2,
        weekly_rsi14=64.9,
        daily_rsi14=51.51,
        daily_ema20=3968.68,
        entry_price=None,
        stop_loss=None,
        lot1_target=None,
    )
    monkeypatch.setattr(sa, "evaluate_scanner_strategy", lambda **_kw: dict(adv_row))
    out = sa.evaluate_setup_advisor(
        symbol="MCX",
        segment="FNO",
        strategy_key="gfs_advance",
        style_profile=StyleProfile.POSITIONAL,
        direction="LONG",
    )
    checks = {c["rule_id"]: c for c in out["evaluations"][0]["rule_checks"]}
    assert checks["gfs_monthly"]["observed_value"] == "1M RSI(14): 76.20"
    assert checks["gfs_weekly"]["observed_value"] == "1W RSI(14): 64.90"
    assert checks["gfs_daily"]["rule_name"].startswith("Son (1D ")
    assert checks["gfs_daily"]["observed_value"] == "1D RSI(14): 51.51 | 1D EMA(20): ₹3,968.68"
    assert "1M" not in checks["gfs_daily"]["observed_value"]
    assert "1W" not in checks["gfs_daily"]["observed_value"]
