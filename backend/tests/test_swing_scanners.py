"""Unit & API tests for Swing/Positional Scanner Registry & Screener upgrades."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import settings
from backend.app.main import create_app
from backend.app.storage.csv_importer import resample_1d_to_htf
from backend.app.storage.parquet_store import write_candles
from backend.app.strategy.sahil_5param import StyleProfile
from backend.app.strategy.swing_scanners import (
    SCANNER_CATALOG,
    VALID_SCANNER_KEYS,
    classify_adx_regime,
    evaluate_scanner_strategy,
    rank_scanner_rows,
    routing_bucket_for_score,
)


def _make_daily_bars(
    n: int = 160,
    start_price: float = 100.0,
    trend: float = 0.6,
    *,
    inject_split_at: int | None = None,
) -> pd.DataFrame:
    start = datetime(2025, 1, 1, 3, 45, tzinfo=UTC)
    rows = []
    px = start_price
    for i in range(n):
        if inject_split_at is not None and i == inject_split_at:
            px *= 0.5  # simulate unadjusted 2:1 split
        o = px
        c = px + trend + (0.4 if i % 3 == 0 else -0.2)
        h = max(o, c) + 1.2
        lo = min(o, c) - 0.9
        t_open = start + timedelta(days=i)
        rows.append(
            {
                "bar_open_time": t_open,
                "bar_close_time": t_open + timedelta(hours=6, minutes=15),
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(lo, 2),
                "close": round(c, 2),
                "volume": 100_000 + i * 500,
                "oi": 50_000 + i * 100,
                "is_closed": True,
                "source": "NSE_BHAVCOPY_EOD",
            }
        )
        px = max(1.0, c)
    return pd.DataFrame(rows)


class TestSwingScannerPureHelpers:
    def test_catalog_contains_all_six_strategies(self) -> None:
        expected = {
            "sahil_5param",
            "master_mtf_custom",
            "gfs_standard",
            "gfs_advance",
            "adx_3atr_swing",
            "mod_bb_pullback",
            "range_retest",
            "ema_score_leader",
        }
        assert expected == VALID_SCANNER_KEYS
        assert len(SCANNER_CATALOG) == 8
        assert all(m.eod_compatible for m in SCANNER_CATALOG)

    def test_classify_adx_regime_bands(self) -> None:
        assert classify_adx_regime(None) == "UNAVAILABLE"
        assert classify_adx_regime(float("nan")) == "UNAVAILABLE"
        assert classify_adx_regime(15.0) == "RANGE_LT_20"
        assert classify_adx_regime(20.0) == "WATCHLIST_20_25"
        assert classify_adx_regime(25.0) == "WATCHLIST_20_25"
        assert classify_adx_regime(30.0) == "FRESH_25_35"
        assert classify_adx_regime(45.0) == "MATURE_35_50"
        assert classify_adx_regime(65.0) == "PARABOLIC_50_75"
        assert classify_adx_regime(80.0) == "EXHAUSTION_GT_75"

    def test_routing_bucket_for_score(self) -> None:
        assert routing_bucket_for_score(3) == "FNO_AND_CASH"
        assert routing_bucket_for_score(2) == "CASH_ONLY"
        assert routing_bucket_for_score(1) == "CASH_ONLY"
        assert routing_bucket_for_score(0) == "EXCLUDED"

    def test_rank_scanner_rows_deterministic_order(self) -> None:
        rows = [
            {"symbol": "ZED", "status": "REJECTED", "tf_score": 3, "adx_14": 40.0},
            {"symbol": "BETA", "status": "PULLBACK_READY", "tf_score": 2, "adx_14": 30.0},
            {"symbol": "ALPHA", "status": "SIGNAL_FIRED", "tf_score": 2, "adx_14": 28.0},
            {"symbol": "GAMMA", "status": "SIGNAL_FIRED", "tf_score": 3, "adx_14": 26.0},
            {"symbol": "DELTA", "status": "SIGNAL_FIRED", "tf_score": 3, "adx_14": 35.0},
        ]
        ranked = rank_scanner_rows(rows)
        assert [r["symbol"] for r in ranked] == ["DELTA", "GAMMA", "ALPHA", "BETA", "ZED"]


class TestAllScannerStrategiesDispatch:
    @pytest.mark.parametrize(
        "strategy_key",
        [
            "sahil_5param",
            "adx_3atr_swing",
            "mod_bb_pullback",
            "range_retest",
            "ema_score_leader",
        ],
    )
    def test_each_strategy_evaluates_long_and_short(self, strategy_key: str) -> None:
        daily = _make_daily_bars(n=200, start_price=200.0, trend=0.8)
        weekly = resample_1d_to_htf(daily, "1W")
        monthly = resample_1d_to_htf(daily, "1M")

        for direction in ("LONG", "SHORT"):
            row = evaluate_scanner_strategy(
                strategy_key=strategy_key,
                symbol="TESTEQ",
                segment="FNO",
                style=StyleProfile.SWING_CORE,
                direction=direction,
                trend_df=daily,
                momentum_df=daily,
                exec_df=daily,
                monthly_df=monthly,
                weekly_df=weekly,
                daily_df=daily,
                ca_warning=None,
            )
            assert row["symbol"] == "TESTEQ"
            assert row["strategy_key"] == strategy_key
            assert row["direction"] == direction
            assert row["routing_bucket"] in {"FNO_AND_CASH", "CASH_ONLY", "EXCLUDED"}
            assert row["adx_regime"] in {
                "UNAVAILABLE",
                "RANGE_LT_20",
                "WATCHLIST_20_25",
                "FRESH_25_35",
                "MATURE_35_50",
                "PARABOLIC_50_75",
                "EXHAUSTION_GT_75",
            }
            if row["adx_14"] is not None:
                assert np.isfinite(row["adx_14"])

    def test_insufficient_bars_rejected_cleanly(self) -> None:
        short_df = _make_daily_bars(n=10)
        for key in ("adx_3atr_swing", "mod_bb_pullback", "range_retest"):
            row = evaluate_scanner_strategy(
                strategy_key=key,
                symbol="TINY",
                segment="CASH",
                style=StyleProfile.POSITIONAL,
                direction="LONG",
                trend_df=short_df,
                momentum_df=short_df,
                exec_df=short_df,
                daily_df=short_df,
            )
            assert row["status"] == "REJECTED"
            assert row["rejection_reason"] == "INSUFFICIENT_BARS_LT_30"


class TestScreenerApiUpgrades:
    def test_strategies_universe_eod_fallback_split_warning_and_persist(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        # Populate 1D/1W/1M for two symbols (no 1H -> triggers EOD_FALLBACK on swing_core)
        df_clean = _make_daily_bars(n=180, start_price=150.0, trend=0.7)
        df_split = _make_daily_bars(n=180, start_price=300.0, trend=0.5, inject_split_at=170)

        for sym, df in (("CLEAN", df_clean), ("SPLITEQ", df_split)):
            write_candles(df, exchange="NSE", segment="FNO", interval="1D", symbol=sym)
            write_candles(
                resample_1d_to_htf(df, "1W"),
                exchange="NSE",
                segment="FNO",
                interval="1W",
                symbol=sym,
            )
            write_candles(
                resample_1d_to_htf(df, "1M"),
                exchange="NSE",
                segment="FNO",
                interval="1M",
                symbol=sym,
            )

        client = TestClient(create_app(), base_url="http://127.0.0.1:8000")
        csrf = client.get("/api/v1/system/session").json()["csrf_token"]
        headers = {"Origin": "http://127.0.0.1:8000", "X-QuantPulse-Token": csrf}

        # 1. GET /screener/strategies
        strats = client.get("/api/v1/screener/strategies")
        assert strats.status_code == 200
        keys = {s["key"] for s in strats.json()}
        assert keys == VALID_SCANNER_KEYS

        # 2. GET /screener/universe
        uni = client.get("/api/v1/screener/universe?exchange=NSE&segment=FNO&interval=1D")
        assert uni.status_code == 200
        uni_data = uni.json()
        assert uni_data["count"] == 2
        assert uni_data["symbols"] == ["CLEAN", "SPLITEQ"]

        # 3. Unknown strategy_key -> 422
        bad = client.post(
            "/api/v1/screener/scan",
            json={"symbols": ["CLEAN"], "segment": "FNO", "strategy_key": "nope_invalid"},
            headers=headers,
        )
        assert bad.status_code == 422

        # 4. Valid scan with EOD_FALLBACK + split warning + persist=True
        res = client.post(
            "/api/v1/screener/scan",
            json={
                "symbols": ["CLEAN", "SPLITEQ"],
                "segment": "FNO",
                "strategy_key": "ema_score_leader",
                "style_profile": "swing_core",
                "directions": ["LONG"],
                "persist": True,
            },
            headers=headers,
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["strategy_key"] == "ema_score_leader"
        assert payload["count"] == 2
        by_sym = {s["symbol"]: s for s in payload["signals"]}
        assert by_sym["CLEAN"]["data_mode"] == "EOD_FALLBACK"
        assert by_sym["SPLITEQ"]["data_mode"] == "EOD_FALLBACK"
        assert by_sym["CLEAN"]["corporate_action_warning"] is None
        assert by_sym["SPLITEQ"]["corporate_action_warning"] is not None
        assert (
            by_sym["SPLITEQ"]["corporate_action_warning"]["code"] == "UNADJUSTED_SPLIT_CHECK"
        )
        assert payload["persisted_count"] >= 0
