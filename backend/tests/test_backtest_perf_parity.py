"""Regression tests for V2.2c backtest optimization parity, LRU cache, and async batch API."""

from __future__ import annotations

import os
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.backtest.engine import BacktestEngine
from backend.app.indicators.divergence import (
    _compute_pivot_masks,
    _is_pivot_high,
    _is_pivot_low,
)
from backend.app.main import create_app
from backend.app.routers.backtest import _BATCH_JOBS, _JOBS_LOCK, _load_mtf_frames
from backend.app.storage import parquet_store
from backend.app.storage.parquet_store import clear_parquet_cache, parquet_path, read_candles
from backend.app.strategy.regime_gate import (
    evaluate_regime_arrays_vectorized,
    evaluate_regime_at,
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    SahilParams,
    StyleProfile,
)

# Exact baseline checksums captured at commit 32029b6 (count, gross_pnl, total_charges, net_pnl)
_BASELINE_CHECKSUMS: dict[str, tuple[int, float, float, float]] = {
    "NIFTY|sahil_5param": (34, 6394.25, 12061.06, -5666.81),
    "NIFTY|master_mtf_custom": (4, 2866.3, 997.43, 1868.87),
    "BANKNIFTY|sahil_5param": (39, -17382.95, 10410.83, -27793.78),
    "BANKNIFTY|master_mtf_custom": (12, 744.95, 2437.97, -1693.02),
    "RELIANCE|sahil_5param": (11, -1344.0, 2880.87, -4224.87),
    "RELIANCE|master_mtf_custom": (3, 4392.5, 671.45, 3721.05),
    "FORCEMOT|sahil_5param": (5, 22617.6, 757.97, 21859.63),
    "FORCEMOT|master_mtf_custom": (1, 10192.15, 150.91, 10041.24),
    "INDIGO|sahil_5param": (13, -15574.2, 2689.9, -18264.1),
    "INDIGO|master_mtf_custom": (5, -7519.15, 1060.78, -8579.93),
}


def test_vectorized_regime_matches_scalar_element_for_element() -> None:
    base = datetime(2024, 1, 1, 10, 0, tzinfo=UTC)
    closes = np.linspace(20000.0, 25000.0, 260) + np.sin(np.arange(260) / 7.0) * 600.0
    nifty_df = pd.DataFrame(
        {
            "bar_open_time": [base + timedelta(days=i) for i in range(260)],
            "bar_close_time": [base + timedelta(days=i, hours=6) for i in range(260)],
            "close": closes,
            "is_closed": [True] * 260,
        }
    )
    arrays = precompute_regime_arrays(nifty_df)
    exec_ns = np.array(
        [
            int(pd.Timestamp(base + timedelta(days=i, hours=7)).as_unit("ns").value)
            for i in range(260)
        ],
        dtype=np.int64,
    )
    for mode in ("off", "ema_50_200", "ema_20_50_200"):
        l_mask, s_mask = evaluate_regime_arrays_vectorized(exec_ns, arrays, mode=mode)
        for idx, ts_ns in enumerate(exec_ns):
            exp_l, _ = evaluate_regime_at(int(ts_ns), arrays, "LONG", mode=mode)
            exp_s, _ = evaluate_regime_at(int(ts_ns), arrays, "SHORT", mode=mode)
            assert bool(l_mask[idx]) is exp_l
            assert bool(s_mask[idx]) is exp_s


def test_vectorized_pivot_masks_match_scalar_helpers() -> None:
    rng = np.random.default_rng(42)
    vals = rng.uniform(15.0, 85.0, size=200)
    vals[12] = np.nan
    vals[40] = 20.0
    vals[41] = 20.0  # tie check
    low_m, high_m = _compute_pivot_masks(vals, left=5, right=5)
    for idx in range(len(vals)):
        in_bounds = 5 <= idx <= len(vals) - 6
        exp_l = _is_pivot_low(vals, idx, 5, 5) if in_bounds else False
        exp_h = _is_pivot_high(vals, idx, 5, 5) if in_bounds else False
        assert bool(low_m[idx]) is exp_l
        assert bool(high_m[idx]) is exp_h


def test_parquet_lru_cache_mtime_invalidation_and_eviction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parquet_store, "_PARQUET_CACHE_MAX_ITEMS", 2)
    clear_parquet_cache()

    def _make_df(price: float) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "bar_open_time": [datetime(2025, 1, 2, 3, 45, tzinfo=UTC)],
                "bar_close_time": [datetime(2025, 1, 2, 10, 0, tzinfo=UTC)],
                "open": [price],
                "high": [price + 1.0],
                "low": [price - 1.0],
                "close": [price + 0.5],
                "volume": [1000.0],
                "oi": [0.0],
                "is_closed": [True],
                "source": ["test"],
            }
        )

    for sym, px in (("AAA", 100.0), ("BBB", 200.0), ("CCC", 300.0)):
        p = tmp_path / f"{sym}.parquet"
        _make_df(px).to_parquet(p, index=False)

    monkeypatch.setattr(
        parquet_store,
        "parquet_path",
        lambda ex, seg, iv, sym: tmp_path / f"{sym}.parquet",
    )

    df_a = read_candles("NSE", "FNO", "1D", "AAA")
    assert float(df_a["open"].iloc[0]) == 100.0
    # AUDIT20-02: Mutating a returned DataFrame's columns/index must not pollute the LRU cache.
    df_a["injected_col"] = 999.0
    df_a["open"] = -1.0
    df_a_hit = read_candles("NSE", "FNO", "1D", "AAA")
    assert "injected_col" not in df_a_hit.columns
    assert float(df_a_hit["open"].iloc[0]) == 100.0

    read_candles("NSE", "FNO", "1D", "BBB")
    read_candles("NSE", "FNO", "1D", "CCC")
    assert len(parquet_store._PARQUET_CACHE) == 2

    # Rewrite AAA with new price and bumped mtime so cache invalidates deterministically
    p_a = tmp_path / "AAA.parquet"
    _make_df(999.0).to_parquet(p_a, index=False)
    future = time.time() + 10.0
    os.utime(p_a, (future, future))
    df_a2 = read_candles("NSE", "FNO", "1D", "AAA")
    assert float(df_a2["open"].iloc[0]) == 999.0
    clear_parquet_cache()
    assert len(parquet_store._PARQUET_CACHE) == 0


def _slice_v22a2_window(df: pd.DataFrame | None) -> pd.DataFrame | None:
    """Slice Parquet frames to the frozen V2.2a.2 baseline span (2020-01-01..2026-12-24)."""
    if df is None or df.empty:
        return df
    ts = pd.to_datetime(df["bar_open_time"], utc=True)
    mask = (ts >= pd.Timestamp("2020-01-01T00:00:00Z")) & (
        ts < pd.Timestamp("2026-12-25T00:00:00Z")
    )
    return df.loc[mask].reset_index(drop=True)


def test_five_symbol_bit_for_bit_parity_against_v22a2_baseline() -> None:
    if not parquet_path("NSE", "FNO", "1H", "NIFTY").is_file():
        pytest.skip("Local F&O Parquet lake not present in this environment.")

    clear_parquet_cache()
    eng = BacktestEngine()
    nifty_raw = _slice_v22a2_window(load_nifty_daily_regime_df("NSE"))
    assert nifty_raw is not None
    nifty_reg = precompute_regime_arrays(nifty_raw)
    symbols = ("NIFTY", "BANKNIFTY", "RELIANCE", "FORCEMOT", "INDIGO")

    for sym in symbols:
        lot = 25 if sym == "NIFTY" else 15 if sym == "BANKNIFTY" else 250
        for skey, params in (
            ("sahil_5param", SahilParams()),
            ("master_mtf_custom", MASTER_CUSTOM_DEFAULT_PARAMS),
        ):
            t_df, m_df, e_df, eod_fb, d_df, w_df, mo_df = _load_mtf_frames(
                "NSE", "FNO", sym, StyleProfile.SWING_CORE, strategy_key=skey
            )
            t_win = _slice_v22a2_window(t_df)
            m_win = _slice_v22a2_window(m_df)
            e_win = _slice_v22a2_window(e_df)
            assert t_win is not None and m_win is not None and e_win is not None
            rep = eng.run(
                symbol=sym,
                segment="FNO",
                exchange="NSE",
                strategy_key=skey,
                style=StyleProfile.SWING_CORE,
                trend_df=t_win,
                momentum_df=m_win,
                exec_df=e_win,
                initial_capital=1_000_000,
                lot_size=lot,
                directions=("LONG", "SHORT"),
                run_mc=False,
                start_date=date(2020, 1, 1),
                end_date=date(2026, 12, 24),
                eod_fallback_used=eod_fb,
                sahil_params=params,
                daily_df=_slice_v22a2_window(d_df),
                weekly_df=_slice_v22a2_window(w_df),
                monthly_df=_slice_v22a2_window(mo_df),
                nifty_regime_arrays=nifty_reg if skey == "master_mtf_custom" else None,
            )
            key = f"{sym}|{skey}"
            exp_cnt, exp_gross, exp_chg, exp_net = _BASELINE_CHECKSUMS[key]
            assert len(rep.list_of_trades) == exp_cnt, key
            got_gross = round(sum(t.gross_pnl for t in rep.list_of_trades), 2)
            got_chg = round(sum(t.total_charges for t in rep.list_of_trades), 2)
            got_net = round(sum(t.net_pnl for t in rep.list_of_trades), 2)
            assert abs(got_gross - exp_gross) == 0.0, key
            assert abs(got_chg - exp_chg) == 0.0, key
            assert abs(got_net - exp_net) == 0.0, key


def test_async_batch_status_cancel_and_404() -> None:
    app = create_app(enable_lockfile=False)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        boot = client.get("/api/v1/system/session")
        assert boot.status_code == 200
        token = boot.json()["csrf_token"]
        headers = {"X-QuantPulse-Token": token}

        assert client.get("/api/v1/backtest/batch/status/does-not-exist").status_code == 404
        assert (
            client.post("/api/v1/backtest/batch/cancel/does-not-exist", headers=headers).status_code
            == 404
        )

        with _JOBS_LOCK:
            _BATCH_JOBS["unit-job-1"] = {
                "job_id": "unit-job-1",
                "status": "running",
                "completed": 10,
                "total": 20,
                "started_at": time.monotonic(),
                "elapsed_sec": 1.2,
                "eta_sec": 1.2,
                "signals_found": 5,
                "trades_found": 2,
                "error": None,
                "result": None,
                "cancel_requested": False,
            }
        try:
            st = client.get("/api/v1/backtest/batch/status/unit-job-1")
            assert st.status_code == 200
            assert st.json()["completed"] == 10
            assert st.json()["total"] == 20

            cx = client.post("/api/v1/backtest/batch/cancel/unit-job-1", headers=headers)
            assert cx.status_code == 200
            assert cx.json()["status"] == "cancelled"
        finally:
            with _JOBS_LOCK:
                _BATCH_JOBS.pop("unit-job-1", None)
