"""Tests for QuantPulse V2.4: Audit Benchmarks, Default Presets & ALL-Strategies Screener."""

from __future__ import annotations

from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.routers import screener as scr_mod
from backend.app.strategy.registry import (
    ALL_STRATEGIES_PRIMARY_KEYS,
    ALL_STRATEGIES_SECONDARY_KEYS,
    build_audit_default_params,
)
from backend.app.strategy.sahil_5param import StyleProfile
from backend.app.strategy.swing_scanners import VALID_SCANNER_KEYS


def _synth_bars(n: int = 35, hours: int = 24) -> pd.DataFrame:
    cur = datetime(2025, 1, 1, 3, 45, tzinfo=UTC)
    rows: list[dict[str, Any]] = []
    px = 100.0
    for _ in range(n):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        close_dt = cur + timedelta(hours=6, minutes=15) if hours == 24 else cur + timedelta(hours=1)
        rows.append(
            {
                "bar_open_time": cur,
                "bar_close_time": close_dt,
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
        cur += timedelta(hours=hours)
    return pd.DataFrame(rows)


def test_catalog_strategies_return_non_null_audit_benchmarks_for_all_8() -> None:
    app = create_app(enable_lockfile=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        for path in ("/api/catalog/strategies", "/api/v1/catalog/strategies"):
            resp = client.get(path)
            assert resp.status_code == 200
            data = resp.json()
            assert data["count"] == 8
            returned_keys = {s["key"] for s in data["strategies"]}
            assert returned_keys == VALID_SCANNER_KEYS
            for st in data["strategies"]:
                bench = st.get("audit_benchmark_2020_2026")
                assert bench is not None, f"Missing benchmark for {st['key']}"
                assert bench["tier"] in ("TIER_S", "TIER_A", "TIER_B", "TIER_F")
                assert isinstance(bench["must_follow_rules"], list)
                assert len(bench["must_follow_rules"]) >= 2
                assert isinstance(bench["recommended_params"], dict)
                assert bench["best_style"] == "positional"

        by_key = {s["key"]: s["audit_benchmark_2020_2026"] for s in data["strategies"]}
        assert by_key["mod_bb_pullback"]["runs_test_z"] == -15.53
        assert "-15.53" in by_key["mod_bb_pullback"]["warning_banner"]
        assert by_key["range_retest"]["max_dd_pct"] == -31.5
        assert by_key["range_retest"]["runs_test_z"] == -6.41
        assert "-31.5%" in by_key["range_retest"]["warning_banner"]
        assert "-6.41" in by_key["range_retest"]["warning_banner"]
        assert by_key["ema_score_leader"]["max_dd_pct"] == -92.2
        assert by_key["ema_score_leader"]["runs_test_z"] == -6.18


def test_build_audit_default_params_matches_v24_winners() -> None:
    mmc, mmc_style, mmc_name = build_audit_default_params("master_mtf_custom")
    assert mmc_style == StyleProfile.POSITIONAL
    assert mmc_name == "SL4 T12 Expansion"
    assert mmc.min_sl_pct == 4.0
    assert mmc.candle_tier_filter == "TIER_1_2"
    assert mmc.runner_trail_mode == "daily_swing_low"
    assert mmc.regime_gate_mode == "ema_20_50_200"
    assert mmc.block_opposing_divergence is True

    sah, sah_style, _ = build_audit_default_params("sahil_5param")
    assert sah_style == StyleProfile.POSITIONAL
    assert sah.require_r5_candle is True
    assert sah.lot1_rr == 1.5
    assert sah.sl_mode == "atr"
    assert sah.regime_gate_mode == "ema_50_200"

    for gfs_key in ("gfs_advance", "gfs_standard"):
        gp, gs, _ = build_audit_default_params(gfs_key)
        assert gs == StyleProfile.POSITIONAL
        assert gp.min_sl_pct == 4.0
        assert gp.regime_gate_mode == "ema_50_200"
        assert gp.block_opposing_divergence is False


@pytest.mark.parametrize("include_secondary", [False, True])
def test_all_strategies_scan_loads_each_interval_once_per_symbol(
    monkeypatch: pytest.MonkeyPatch,
    include_secondary: bool,
) -> None:
    read_calls: Counter[tuple[str, str]] = Counter()
    sample = _synth_bars(35)

    def _fake_read(
        exchange: str,
        segment: str,
        interval: str,
        symbol: str,
        *,
        tail_rows: int | None = None,
    ) -> pd.DataFrame:
        read_calls[(symbol, interval)] += 1
        return sample

    def _fake_eval(**kwargs: Any) -> dict[str, Any]:
        sk = kwargs["strategy_key"]
        sym = kwargs["symbol"]
        d = kwargs["direction"]
        status_map = {
            "master_mtf_custom": ("SIGNAL_FIRED", "CONFIRMED", 100.0, 95.0, 110.0, 2),
            "sahil_5param": ("SIGNAL_FIRED", "HIGH_BREAK_STOP", 100.0, 96.0, 106.0, 1),
            "gfs_advance": ("WATCHING", "NONE", 100.0, 94.0, 112.0, 0),
            "gfs_standard": ("REJECTED", "NONE", None, None, None, 0),
        }
        st, conf, ep, sl, t1, divp = status_map.get(
            sk, ("PULLBACK_READY", "NONE", 100.0, 95.0, 107.5, 0)
        )
        return {
            "symbol": sym,
            "segment": kwargs["segment"],
            "strategy_key": sk,
            "style_profile": kwargs["style"].value,
            "direction": d,
            "bar_state": "CONFIRMED",
            "is_confirmed_entry": st == "SIGNAL_FIRED",
            "status": st,
            "rejection_reason": None,
            "tf_score": 3,
            "adx_14": 30.0,
            "rsi_5": 28.0,
            "atr_value": 2.0,
            "obv_status": "PASS",
            "price_action_tag": "MORNING_STAR",
            "confirm_status": conf,
            "confirm_level": 100.5 if conf == "HIGH_BREAK_STOP" else None,
            "needs_confirm": conf == "HIGH_BREAK_STOP",
            "entry_price": ep,
            "stop_loss": sl,
            "lot1_target": t1,
            "bar_close_time_utc": datetime(
                date.today().year, 12, 22, 10, 0, tzinfo=UTC
            ).isoformat(),
            "divergence_priority": divp,
            "divergence_note": "Test div note",
            "pattern_badge": "T1 · MORNING STAR [CONFIRMED]",
            "regime_status": "REGIME_OK",
        }

    monkeypatch.setattr(scr_mod, "read_candles", _fake_read)
    monkeypatch.setattr(scr_mod, "evaluate_scanner_strategy", _fake_eval)
    monkeypatch.setattr(scr_mod, "get_split_suspect_symbols", lambda: set())
    monkeypatch.setattr(scr_mod, "load_nifty_daily_regime_df", lambda _ex: pd.DataFrame())
    monkeypatch.setattr(scr_mod, "get_fno_lot_map", lambda **_kw: {})

    app = create_app(enable_lockfile=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        token = client.get("/api/v1/system/session").json()["csrf_token"]
        resp = client.post(
            "/api/v1/screener/scan",
            headers={"X-QuantPulse-Token": token},
            json={
                "symbols": ["INFY"],
                "segment": "FNO",
                "strategy_key": "ALL_STRATEGIES",
                "style_profile": "positional",
                "directions": ["LONG"],
                "include_secondary_scanners": include_secondary,
            },
        )
        assert resp.status_code == 200
        body = resp.json()

    # V2.5 lazy TF load invariant: positional presets read 1M, 1W, 1D ONCE and skip 1H entirely
    for tf in ("1M", "1W", "1D"):
        assert read_calls[("INFY", tf)] == 1, f"Expected 1 read for {tf}, got {read_calls}"
    assert read_calls[("INFY", "1H")] == 0, f"Expected 0 1H reads, got {read_calls}"

    expected_active = list(
        ALL_STRATEGIES_PRIMARY_KEYS + ALL_STRATEGIES_SECONDARY_KEYS
        if include_secondary
        else ALL_STRATEGIES_PRIMARY_KEYS
    )
    assert body["active_strategies"] == expected_active
    rows = body["signals"]
    assert len(rows) >= 3

    # Deterministic sorting: BUY_NOW (master_mtf_custom) first, WAIT_BREAKOUT second, WATCHLIST last
    assert rows[0]["strategy_key"] == "master_mtf_custom"
    assert rows[0]["suitability_verdict"] == "BUY_NOW"
    assert rows[0]["entry_price"] == 100.0
    assert rows[0]["stop_loss"] == 95.0
    assert rows[0]["sl_pct"] == 5.0
    assert rows[0]["tp1_price"] == 110.0
    assert rows[0]["tp2_price"] == 115.0
    assert rows[0]["rr_ratio"] == 2.0
    assert rows[0]["multi_strategy_confluence_count"] == len(rows)

    verdicts = [r["suitability_verdict"] for r in rows]
    order_map = {"BUY_NOW": 0, "WAIT_BREAKOUT": 1, "WATCHLIST": 2}
    assert [order_map[v] for v in verdicts] == sorted(order_map[v] for v in verdicts)
    # Rejected gfs_standard must be omitted from ALL-Strategies opportunity rows
    assert all(r["strategy_key"] != "gfs_standard" for r in rows)


def test_all_strategies_attaches_confluence_and_opposing_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """V2.9.5: ALL_STRATEGIES attaches sorted confluence_matches & opposing_strategy_matches."""
    sample = _synth_bars(35)

    def _fake_read(
        exchange: str,
        segment: str,
        interval: str,
        symbol: str,
        *,
        tail_rows: int | None = None,
    ) -> pd.DataFrame:
        return sample

    def _fake_eval(**kwargs: Any) -> dict[str, Any]:
        sk = kwargs["strategy_key"]
        d = kwargs["direction"]
        # 3 LONG primary strategies + 1 SHORT secondary conflict
        if d == "LONG" and sk in ("master_mtf_custom", "sahil_5param", "gfs_standard"):
            status = "SIGNAL_FIRED" if sk != "gfs_standard" else "WATCHING"
            conf = "CONFIRMED" if sk == "master_mtf_custom" else "NONE"
            return {
                "symbol": kwargs["symbol"],
                "segment": kwargs["segment"],
                "strategy_key": sk,
                "style_profile": kwargs["style"].value,
                "direction": d,
                "bar_state": "CONFIRMED",
                "is_confirmed_entry": status == "SIGNAL_FIRED",
                "status": status,
                "rejection_reason": None,
                "tf_score": 3,
                "adx_14": 31.0,
                "rsi_5": 25.0,
                "atr_value": 2.0,
                "obv_status": "PASS",
                "price_action_tag": "MORNING_STAR",
                "confirm_status": conf,
                "entry_price": 100.0,
                "stop_loss": 95.0,
                "lot1_target": 110.0,
                "bar_close_time_utc": datetime(
                    date.today().year, 12, 22, 10, 0, tzinfo=UTC
                ).isoformat(),
                "divergence_priority": 1,
                "regime_status": "REGIME_OK",
            }
        if d == "SHORT" and sk == "adx_3atr_swing":
            return {
                "symbol": kwargs["symbol"],
                "segment": kwargs["segment"],
                "strategy_key": sk,
                "style_profile": kwargs["style"].value,
                "direction": d,
                "bar_state": "CONFIRMED",
                "is_confirmed_entry": True,
                "status": "SIGNAL_FIRED",
                "rejection_reason": None,
                "tf_score": 0,
                "adx_14": 34.0,
                "rsi_5": 78.0,
                "atr_value": 2.0,
                "obv_status": "PASS",
                "price_action_tag": "EVENING_STAR",
                "confirm_status": "CONFIRMED",
                "entry_price": 100.0,
                "stop_loss": 105.0,
                "lot1_target": 90.0,
                "bar_close_time_utc": datetime(
                    date.today().year, 12, 22, 10, 0, tzinfo=UTC
                ).isoformat(),
                "divergence_priority": 0,
                "regime_status": "REGIME_OK",
            }
        return {
            "symbol": kwargs["symbol"],
            "segment": kwargs["segment"],
            "strategy_key": sk,
            "style_profile": kwargs["style"].value,
            "direction": d,
            "bar_state": "CONFIRMED",
            "status": "REJECTED",
            "bar_close_time_utc": datetime(
                date.today().year, 12, 22, 10, 0, tzinfo=UTC
            ).isoformat(),
        }

    monkeypatch.setattr(scr_mod, "read_candles", _fake_read)
    monkeypatch.setattr(scr_mod, "evaluate_scanner_strategy", _fake_eval)
    monkeypatch.setattr(scr_mod, "get_split_suspect_symbols", lambda: set())
    monkeypatch.setattr(scr_mod, "load_nifty_daily_regime_df", lambda _ex: pd.DataFrame())
    monkeypatch.setattr(scr_mod, "get_fno_lot_map", lambda **_kw: {})

    app = create_app(enable_lockfile=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        token = client.get("/api/v1/system/session").json()["csrf_token"]
        resp = client.post(
            "/api/v1/screener/scan",
            headers={"X-QuantPulse-Token": token},
            json={
                "symbols": ["TCS"],
                "segment": "FNO",
                "strategy_key": "ALL_STRATEGIES",
                "style_profile": "positional",
                "directions": ["LONG", "SHORT"],
                "include_secondary_scanners": True,
            },
        )
        assert resp.status_code == 200
        rows = resp.json()["signals"]

    long_rows = [r for r in rows if r["direction"] == "LONG"]
    short_rows = [r for r in rows if r["direction"] == "SHORT"]
    assert len(long_rows) == 3
    assert len(short_rows) == 1

    sample_long = long_rows[0]
    assert sample_long["multi_strategy_confluence_count"] == 3
    matches = sample_long["confluence_matches"]
    assert len(matches) == 3
    assert [m["strategy_key"] for m in matches] == [
        "master_mtf_custom",
        "sahil_5param",
        "gfs_standard",
    ]
    by_k = {m["strategy_key"]: m for m in matches}
    assert by_k["master_mtf_custom"]["exec_tf"] == "1D"
    assert by_k["master_mtf_custom"]["timeframe_stack"] == "1W → 1D → 1D"
    assert by_k["master_mtf_custom"]["audit_tier"] == "TIER_S"
    assert by_k["gfs_standard"]["exec_tf"] == "1D"
    assert by_k["gfs_standard"]["timeframe_stack"] == "1M → 1W → 1D"
    assert by_k["master_mtf_custom"]["tp1_price"] == 110.0
    assert by_k["master_mtf_custom"]["rr_ratio"] == 2.0

    # Opposing SHORT match surfaced cleanly on LONG rows and vice-versa
    assert len(sample_long["opposing_strategy_matches"]) == 1
    assert sample_long["opposing_strategy_matches"][0]["strategy_key"] == "adx_3atr_swing"
    assert sample_long["opposing_strategy_matches"][0]["direction"] == "SHORT"
    assert len(short_rows[0]["opposing_strategy_matches"]) == 3
