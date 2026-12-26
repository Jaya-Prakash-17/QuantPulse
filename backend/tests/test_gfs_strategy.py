"""Unit & integration tests for V2.2b: GFS Standard (RSI 40), GFS Advance (RSI 60),
morning_only_entries filter, catalog exposure, and 1D-only fast loading.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.backtest.engine import BacktestEngine
from backend.app.routers import backtest as backtest_router
from backend.app.strategy.gfs_strategy import (
    GFS_DEFAULT_PARAMS,
    GfsArrays,
    evaluate_gfs_bar,
)
from backend.app.strategy.registry import get_strategy_catalog
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    StrategySignalResult,
    StyleProfile,
    is_morning_session_ist,
)
from backend.app.strategy.swing_scanners import VALID_SCANNER_KEYS, evaluate_scanner_strategy


def _make_daily_window(closes: list[float]) -> pd.DataFrame:
    start = date(2025, 1, 1)
    rows: list[dict[str, Any]] = []
    cur = start
    for cl in closes:
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        op = cl * 0.992
        hi = cl * 1.006
        lo = op * 0.972
        rows.append(
            {
                "bar_open_time": datetime(cur.year, cur.month, cur.day, 3, 45, tzinfo=UTC),
                "bar_close_time": datetime(cur.year, cur.month, cur.day, 10, 0, tzinfo=UTC),
                "open": round(op, 2),
                "high": round(hi, 2),
                "low": round(lo, 2),
                "close": round(cl, 2),
                "volume": 50_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        cur += timedelta(days=1)
    return pd.DataFrame(rows)


def test_gfs_standard_requires_1m_and_1w_gt_60_and_1d_rsi40_zone() -> None:
    closes = [100.0 + i * 0.6 for i in range(40)]
    df = _make_daily_window(closes)
    n = len(df)
    idx = n - 1
    d_rsi = np.full(n, 52.0)
    d_rsi[idx - 2] = 43.0
    d_rsi[idx - 1] = 41.0
    d_rsi[idx] = 46.5  # Zone touch <= 45 and bouncing up <= 55
    arrays_ok = GfsArrays(
        m_rsi14=np.full(n, 64.0),
        w_rsi14=np.full(n, 63.0),
        d_rsi14=d_rsi,
        d_ema20=np.full(n, 110.0),
    )
    o_a = df["open"].to_numpy(dtype=np.float64)
    h_a = df["high"].to_numpy(dtype=np.float64)
    l_a = df["low"].to_numpy(dtype=np.float64)
    c_a = df["close"].to_numpy(dtype=np.float64)

    ok_res = evaluate_gfs_bar(
        strategy_key="gfs_standard",
        direction="LONG",
        bar_idx=idx,
        exec_daily_closed=df,
        arrays=arrays_ok,
        atr5_val=1.5,
        tick_size=0.05,
        params=GFS_DEFAULT_PARAMS,
        open_arr=o_a,
        high_arr=h_a,
        low_arr=l_a,
        close_arr=c_a,
        check_obv=False,
    )
    assert ok_res.matched is True
    assert ok_res.status == "SIGNAL_FIRED"
    assert ok_res.confirm_status == "HIGH_BREAK_STOP"
    assert ok_res.entry_price is not None and ok_res.stop_loss is not None
    assert ok_res.lot1_target is not None and ok_res.lot1_target > ok_res.entry_price
    assert ok_res.r2_trigger_tag == "GFS_STD_RSI40_BOUNCE"

    # Fails when Monthly <= 60
    arrays_bad_m = GfsArrays(
        m_rsi14=np.full(n, 59.5),
        w_rsi14=np.full(n, 63.0),
        d_rsi14=d_rsi,
        d_ema20=np.full(n, 110.0),
    )
    bad_m = evaluate_gfs_bar(
        strategy_key="gfs_standard",
        direction="LONG",
        bar_idx=idx,
        exec_daily_closed=df,
        arrays=arrays_bad_m,
        atr5_val=1.5,
        tick_size=0.05,
        params=GFS_DEFAULT_PARAMS,
        open_arr=o_a,
        high_arr=h_a,
        low_arr=l_a,
        close_arr=c_a,
        check_obv=False,
    )
    assert bad_m.matched is False
    assert bad_m.rejection_reason == "GFS_MONTHLY_RSI_FAIL"

    # Fails when Weekly <= 60
    arrays_bad_w = GfsArrays(
        m_rsi14=np.full(n, 64.0),
        w_rsi14=np.full(n, 58.0),
        d_rsi14=d_rsi,
        d_ema20=np.full(n, 110.0),
    )
    bad_w = evaluate_gfs_bar(
        strategy_key="gfs_standard",
        direction="LONG",
        bar_idx=idx,
        exec_daily_closed=df,
        arrays=arrays_bad_w,
        atr5_val=1.5,
        tick_size=0.05,
        params=GFS_DEFAULT_PARAMS,
        open_arr=o_a,
        high_arr=h_a,
        low_arr=l_a,
        close_arr=c_a,
        check_obv=False,
    )
    assert bad_w.matched is False
    assert bad_w.rejection_reason == "GFS_WEEKLY_RSI_FAIL"


def test_gfs_advance_crosses_60_and_blocks_overextended_gt_75() -> None:
    closes = [100.0 + i * 0.6 for i in range(40)]
    df = _make_daily_window(closes)
    n = len(df)
    idx = n - 1
    o_a = df["open"].to_numpy(dtype=np.float64)
    h_a = df["high"].to_numpy(dtype=np.float64)
    l_a = df["low"].to_numpy(dtype=np.float64)
    c_a = df["close"].to_numpy(dtype=np.float64)

    d_rsi_cross = np.full(n, 56.0)
    d_rsi_cross[idx - 1] = 58.5
    d_rsi_cross[idx] = 63.0
    ok_res = evaluate_gfs_bar(
        strategy_key="gfs_advance",
        direction="LONG",
        bar_idx=idx,
        exec_daily_closed=df,
        arrays=GfsArrays(
            m_rsi14=np.full(n, 66.0),
            w_rsi14=np.full(n, 65.0),
            d_rsi14=d_rsi_cross,
            d_ema20=np.full(n, c_a[idx] - 3.0),
        ),
        atr5_val=1.5,
        tick_size=0.05,
        params=GFS_DEFAULT_PARAMS,
        open_arr=o_a,
        high_arr=h_a,
        low_arr=l_a,
        close_arr=c_a,
        check_obv=False,
    )
    assert ok_res.matched is True
    assert ok_res.r2_trigger_tag == "GFS_ADV_RSI60_BREAKOUT"

    # Rejects overextended RSI > 75
    d_rsi_hot = np.full(n, 58.0)
    d_rsi_hot[idx - 1] = 59.0
    d_rsi_hot[idx] = 77.5
    hot_res = evaluate_gfs_bar(
        strategy_key="gfs_advance",
        direction="LONG",
        bar_idx=idx,
        exec_daily_closed=df,
        arrays=GfsArrays(
            m_rsi14=np.full(n, 66.0),
            w_rsi14=np.full(n, 65.0),
            d_rsi14=d_rsi_hot,
            d_ema20=np.full(n, c_a[idx] - 3.0),
        ),
        atr5_val=1.5,
        tick_size=0.05,
        params=GFS_DEFAULT_PARAMS,
        open_arr=o_a,
        high_arr=h_a,
        low_arr=l_a,
        close_arr=c_a,
        check_obv=False,
    )
    assert hot_res.matched is False
    assert hot_res.rejection_reason == "GFS_ADV_OVEREXTENDED_GT_75"


def test_morning_only_entries_skips_afternoon_and_invalidates_sl() -> None:
    # IST session timestamps in UTC: IST = UTC + 05:30
    assert is_morning_session_ist(datetime(2026, 5, 4, 3, 45, tzinfo=UTC)) is True   # 09:15 IST
    assert is_morning_session_ist(datetime(2026, 5, 4, 4, 45, tzinfo=UTC)) is True   # 10:15 IST
    assert is_morning_session_ist(datetime(2026, 5, 4, 5, 45, tzinfo=UTC)) is False  # 11:15 IST
    assert is_morning_session_ist(datetime(2026, 5, 4, 7, 45, tzinfo=UTC)) is False  # 13:15 IST
    assert is_morning_session_ist(datetime(2026, 5, 4, 9, 45, tzinfo=UTC)) is False  # 15:15 IST

    # Build 36 hourly bars; fire a signal at bar 30 (10:15 IST) whose next bars are 11:15/12:15
    rows: list[dict[str, Any]] = []
    hour_utc = [(3, 45, 4, 45), (4, 45, 5, 45), (5, 45, 6, 45), (6, 45, 7, 45), (7, 45, 8, 45)]
    cur = date(2026, 5, 1)
    bar_idx = 0
    while bar_idx < 40:
        if cur.weekday() >= 5:
            cur += timedelta(days=1)
            continue
        for oh, om, ch, cm in hour_utc:
            op, hi, lo, cl = 100.0, 102.0, 99.0, 101.0
            if bar_idx == 32:
                # 11:15 IST bar tries to cross trigger (105) -> must be deferred (afternoon_skipped)
                op, hi, lo, cl = 103.0, 106.0, 102.0, 105.0
            elif bar_idx == 33:
                # 12:15 IST bar breaches initial SL (95) -> must invalidate pending order
                op, hi, lo, cl = 98.0, 99.0, 94.0, 95.0
            rows.append(
                {
                    "bar_open_time": datetime(cur.year, cur.month, cur.day, oh, om, tzinfo=UTC),
                    "bar_close_time": datetime(cur.year, cur.month, cur.day, ch, cm, tzinfo=UTC),
                    "open": op,
                    "high": hi,
                    "low": lo,
                    "close": cl,
                    "volume": 10_000.0,
                    "oi": 0.0,
                    "is_closed": True,
                    "source": "SYNTHETIC",
                }
            )
            bar_idx += 1
            if bar_idx >= 40:
                break
        cur += timedelta(days=1)
    df = pd.DataFrame(rows)
    sig_time = pd.Timestamp(df["bar_close_time"].iloc[31])
    sig = StrategySignalResult(
        symbol="SYNTH",
        segment="CASH",
        strategy_key="master_mtf_custom",
        style_profile=StyleProfile.SWING_CORE,
        direction="LONG",
        bar_state="CONFIRMED",
        is_confirmed_entry=True,
        status="SIGNAL_FIRED",
        rejection_reason=None,
        tf_score=3,
        adx_14=32.0,
        plus_di=30.0,
        minus_di=14.0,
        rsi_5=28.0,
        atr_value=1.5,
        obv_status="PASS",
        price_action_tag="HAMMER",
        fib_zone="STRONG_FIB_38",
        entry_price=105.0,
        stop_loss=95.0,
        lot1_target=125.0,
        bar_close_time_utc=sig_time,
        confirm_status="HIGH_BREAK_STOP",
        confirm_level=105.0,
        pattern_high=104.95,
        pattern_low=96.0,
    )
    params = replace(
        MASTER_CUSTOM_DEFAULT_PARAMS,
        morning_only_entries=True,
        skip_midday_chop=False,
        skip_last_15m_entries=False,
        regime_gate_enabled=False,
        regime_gate_mode="off",
    )
    rep = BacktestEngine().run(
        symbol="SYNTH",
        segment="CASH",
        exchange="NSE",
        strategy_key="master_mtf_custom",
        style=StyleProfile.SWING_CORE,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        initial_capital=1_000_000.0,
        lot_size=1,
        directions=("LONG",),
        run_mc=False,
        sahil_params=params,
        precomputed_signals={31: sig},
    )
    diag = rep.overview["diagnostic"]
    assert diag["trades_executed"] == 0
    assert diag["afternoon_skipped"] == 1
    assert diag["pending_invalidated_sl_count"] == 1


def test_gfs_catalog_and_1d_only_frame_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    assert "gfs_standard" in VALID_SCANNER_KEYS
    assert "gfs_advance" in VALID_SCANNER_KEYS
    cat = {s["id"]: s for s in get_strategy_catalog()}
    for key in ("gfs_standard", "gfs_advance"):
        assert key in cat
        assert "rsi_14_1m" in cat[key]["required_indicators"]
        assert "rsi_14_1w" in cat[key]["required_indicators"]
        assert "rsi_14_1d" in cat[key]["required_indicators"]

    read_intervals: list[str] = []
    sample = _make_daily_window([100.0 + i for i in range(25)])

    def _fake_read(exch: str, seg: str, interval: str, sym: str) -> pd.DataFrame:
        read_intervals.append(interval)
        return sample

    monkeypatch.setattr(backtest_router, "read_candles", _fake_read)
    backtest_router._load_mtf_frames(
        "NSE", "FNO", "TEST", StyleProfile.SWING_CORE, strategy_key="gfs_standard"
    )
    assert "1H" not in read_intervals
    assert read_intervals == ["1D", "1W", "1M"]

    # Smoke-test Screener dispatch path end-to-end (catches _base_row contract drift)
    row = evaluate_scanner_strategy(
        strategy_key="gfs_standard",
        symbol="TEST",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        direction="LONG",
        trend_df=sample,
        momentum_df=sample,
        exec_df=sample,
        monthly_df=sample,
        weekly_df=sample,
        daily_df=sample,
    )
    assert row["strategy_key"] == "gfs_standard"
    assert "1M:" in str(row["gfs_rsi_summary"])
    assert row["sl_mode"] == "daily_swing_low"
