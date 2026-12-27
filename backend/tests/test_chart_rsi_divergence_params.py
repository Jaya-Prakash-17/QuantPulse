"""V2.6 tests for chart RSI-MA signal line & selectable divergence RSI source."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.indicators.divergence import detect_rsi_divergences
from backend.app.indicators.technical import rsi, sma
from backend.app.main import create_app
from backend.app.storage import parquet_store as ps_mod
from backend.app.storage.parquet_store import clear_parquet_cache, write_candles


def _build_oscillating_ohlcv(bars: int = 360) -> pd.DataFrame:
    """Create deterministic oscillating series producing both RSI(5) and RSI(14) pivots."""
    t = np.arange(bars, dtype=float)
    # Slow trend + dual-frequency oscillation triggers regular/hidden divergences cleanly
    close = 1000.0 + 0.35 * t + 32.0 * np.sin(t / 7.5) + 18.0 * np.sin(t / 3.1)
    open_ = np.roll(close, 1)
    open_[0] = close[0] - 1.0
    high = np.maximum(open_, close) + 4.0 + 2.0 * np.abs(np.cos(t / 5.0))
    low = np.minimum(open_, close) - 4.0 - 2.0 * np.abs(np.sin(t / 5.0))
    dates = pd.date_range("2024-01-01 03:45:00+00:00", periods=bars, freq="B")
    return pd.DataFrame(
        {
            "bar_open_time": dates,
            "bar_close_time": dates + pd.Timedelta(hours=6, minutes=15),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": pd.array(np.full(bars, 250_000, dtype=np.int64), dtype="Int64"),
            "oi": pd.array(np.full(bars, 50_000, dtype=np.int64), dtype="Int64"),
            "is_closed": np.full(bars, True, dtype=bool),
            "source": ["NSE_BHAVCOPY_EOD"] * bars,
        }
    )


def _auth_headers(client: TestClient) -> dict[str, str]:
    sess = client.get("/api/v1/system/session")
    assert sess.status_code == 200
    token = sess.json()["csrf_token"]
    return {"X-QuantPulse-Token": token}


def test_chart_returns_rsi_ma_matching_sma_of_active_rsi(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ps_mod, "_data_dir", lambda: tmp_path / "data")
    clear_parquet_cache()
    df = _build_oscillating_ohlcv(360)
    write_candles(df, "NSE", "FNO", "1D", "DIVTEST")

    app = create_app(
        enable_lockfile=False,
        configure_file_logging=False,
        auto_connect_broker=False,
    )
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        headers = _auth_headers(client)
        resp = client.get(
            "/api/v1/charts/NSE/FNO/1D/DIVTEST?limit=180&rsi_period=5&rsi_ma_period=9",
            headers=headers,
        )
        assert resp.status_code == 200
        payload = resp.json()
        assert payload["params"]["rsi_period"] == 5
        assert payload["params"]["rsi_ma_period"] == 9
        assert payload["params"]["div_rsi_source"] == "active"

        expected_rsi5 = rsi(df["close"], 5)
        expected_ma9 = sma(expected_rsi5, 9).iloc[-180:].tolist()
        candles = payload["candles"]
        assert len(candles) == 180
        for row, exp_ma in zip(candles, expected_ma9, strict=True):
            assert "rsi_ma" in row
            if pd.isna(exp_ma):
                assert row["rsi_ma"] is None
            else:
                assert row["rsi_ma"] is not None
                assert math.isclose(float(row["rsi_ma"]), float(exp_ma), abs_tol=1e-9)
    clear_parquet_cache()


def test_chart_div_rsi_source_switches_active_vs_rsi14(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ps_mod, "_data_dir", lambda: tmp_path / "data")
    clear_parquet_cache()
    df = _build_oscillating_ohlcv(360)
    write_candles(df, "NSE", "FNO", "1D", "DIVSRC")

    exp_rsi5_divs = detect_rsi_divergences(df, rsi_period=5, precomputed_rsi=rsi(df["close"], 5))
    exp_rsi14_divs = detect_rsi_divergences(
        df, rsi_period=14, precomputed_rsi=rsi(df["close"], 14)
    )
    assert len(exp_rsi5_divs.events) > 0
    assert len(exp_rsi14_divs.events) > 0

    app = create_app(
        enable_lockfile=False,
        configure_file_logging=False,
        auto_connect_broker=False,
    )
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        headers = _auth_headers(client)
        r_active = client.get(
            "/api/v1/charts/NSE/FNO/1D/DIVSRC?limit=360&rsi_period=5&div_rsi_source=active",
            headers=headers,
        )
        r_14 = client.get(
            "/api/v1/charts/NSE/FNO/1D/DIVSRC?limit=360&rsi_period=5&div_rsi_source=rsi14",
            headers=headers,
        )
        assert r_active.status_code == 200
        assert r_14.status_code == 200

        active_divs = r_active.json()["rsi_divergences"]
        rsi14_divs = r_14.json()["rsi_divergences"]
        assert len(active_divs) > 0
        assert len(rsi14_divs) > 0

        required_keys = {
            "start_time",
            "end_time",
            "start_rsi",
            "end_rsi",
            "start_price",
            "end_price",
            "div_type",
            "tag",
            "rsi_period_used",
        }
        for ev in active_divs:
            assert required_keys.issubset(ev.keys())
            assert ev["rsi_period_used"] == 5
            assert ev["tag"] == ev["badge_tag"]
        for ev in rsi14_divs:
            assert required_keys.issubset(ev.keys())
            assert ev["rsi_period_used"] == 14
            assert ev["tag"] == ev["badge_tag"]

        # Confirm active (RSI 5) and rsi14 sources produce distinct divergence series
        active_sig = [(e["end_time"], e["div_type"], e["end_rsi"]) for e in active_divs]
        rsi14_sig = [(e["end_time"], e["div_type"], e["end_rsi"]) for e in rsi14_divs]
        assert active_sig != rsi14_sig
    clear_parquet_cache()
