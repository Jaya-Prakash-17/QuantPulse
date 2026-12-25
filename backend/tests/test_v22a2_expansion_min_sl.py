"""Regression tests for QuantPulse V2.2a.2 filters on master_mtf_custom.

Covers:
1. NIFTY 50 Expansion Regime Gate Mode (`off` | `ema_50_200` | `ema_20_50_200`)
   with strict closed-bar causality and `expansion_bull` / `expansion_bear` status.
2. Minimum SL Width Floor (`min_sl_pct`, default `1.5%` on `master_mtf_custom`).
3. Optional Midday Chop Filter (`skip_midday_chop` on `11:15/12:15/13:15 IST`),
   deferring fills while still evaluating SL/pattern invalidation.
4. V2.1 Parity Guard (`sahil_5param` defaults keep all 3 new filters off).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

from backend.app.backtest.engine import BacktestEngine, compute_candles_sha256
from backend.app.strategy.regime_gate import (
    evaluate_regime_at,
    get_latest_nifty_regime_status,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    SahilParams,
    StrategySignalResult,
    StyleProfile,
    compute_custom_trade_levels,
    is_midday_chop_ist,
    resolve_regime_gate_mode,
)


def _make_daily_bars(closes: list[float], start: datetime | None = None) -> pd.DataFrame:
    base = start or datetime(2025, 1, 1, 3, 45, tzinfo=UTC)
    rows = []
    for i, c in enumerate(closes):
        open_t = base + timedelta(days=i)
        close_t = open_t + timedelta(hours=6, minutes=15)
        rows.append(
            {
                "bar_open_time": pd.Timestamp(open_t),
                "bar_close_time": pd.Timestamp(close_t),
                "open": c - 0.5,
                "high": c + 2.0,
                "low": c - 2.0,
                "close": c,
                "volume": 100_000,
                "oi": 0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    return pd.DataFrame(rows)


def _make_ist_1h_bars(entries: list[tuple[int, int, float, float, float, float]]) -> pd.DataFrame:
    """Create 1H bars from (ist_hour, ist_min, open, high, low, close) on 2026-06-15."""
    rows = []
    for hh, mm, o, h, lo, c in entries:
        # IST = UTC + 5:30
        open_utc = datetime(2026, 6, 15, hh, mm, tzinfo=UTC) - timedelta(hours=5, minutes=30)
        close_utc = open_utc + timedelta(hours=1)
        rows.append(
            {
                "bar_open_time": pd.Timestamp(open_utc),
                "bar_close_time": pd.Timestamp(close_utc),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": 50_000,
                "oi": 10_000,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    return pd.DataFrame(rows)


class TestExpansionRegimeGateMode:
    def test_ema_20_50_200_blocks_drift_and_passes_true_expansion_long_and_short(self) -> None:
        # Build synthetic RegimeArrays directly for exact boundary checks
        ts_ns = int(pd.Timestamp("2026-06-15T10:00:00+00:00").as_unit("ns").value)
        close_ns = np.array([ts_ns], dtype=np.int64)

        # Case 1: True LONG expansion (close > ema20 > ema50 and close > ema200)
        arr_bull_exp = (
            close_ns,
            np.array([25500.0]),
            np.array([25200.0]),
            np.array([24800.0]),
            np.array([24000.0]),
        )
        assert evaluate_regime_at(ts_ns, arr_bull_exp, "LONG", mode="ema_20_50_200") == (
            True,
            "REGIME_OK",
        )
        assert evaluate_regime_at(ts_ns, arr_bull_exp, "SHORT", mode="ema_20_50_200") == (
            False,
            "NIFTY_NOT_IN_DOWNTREND",
        )
        assert evaluate_regime_at(ts_ns, arr_bull_exp, "LONG", mode="off") == (
            True,
            "BYPASSED",
        )

        # Case 2: Drift above 50/200 but close < ema20 -> ema_50_200 passes, ema_20_50_200 blocks
        arr_drift = (
            close_ns,
            np.array([25000.0]),
            np.array([25200.0]),
            np.array([24800.0]),
            np.array([24000.0]),
        )
        assert evaluate_regime_at(ts_ns, arr_drift, "LONG", mode="ema_50_200") == (
            True,
            "REGIME_OK",
        )
        assert evaluate_regime_at(ts_ns, arr_drift, "LONG", mode="ema_20_50_200") == (
            False,
            "NIFTY_NOT_IN_EXPANSION",
        )

        # Case 3: close > ema20 > ema200 but ema20 <= ema50 -> blocked
        arr_flat_20_50 = (
            close_ns,
            np.array([25200.0]),
            np.array([24800.0]),
            np.array([24800.0]),
            np.array([24000.0]),
        )
        assert evaluate_regime_at(ts_ns, arr_flat_20_50, "LONG", mode="ema_20_50_200") == (
            False,
            "NIFTY_NOT_IN_EXPANSION",
        )

        # Case 4: Mirror SHORT downtrend expansion (close < ema20 < ema50 and close < ema200)
        arr_bear_exp = (
            close_ns,
            np.array([22500.0]),
            np.array([23000.0]),
            np.array([23500.0]),
            np.array([24000.0]),
        )
        assert evaluate_regime_at(ts_ns, arr_bear_exp, "SHORT", mode="ema_20_50_200") == (
            True,
            "REGIME_OK",
        )
        assert evaluate_regime_at(ts_ns, arr_bear_exp, "LONG", mode="ema_20_50_200") == (
            False,
            "NIFTY_NOT_IN_EXPANSION",
        )

        # Drift below 50/200 but close > ema20 -> SHORT blocked in ema_20_50_200
        arr_bear_drift = (
            close_ns,
            np.array([23200.0]),
            np.array([23000.0]),
            np.array([23500.0]),
            np.array([24000.0]),
        )
        assert evaluate_regime_at(ts_ns, arr_bear_drift, "SHORT", mode="ema_50_200") == (
            True,
            "REGIME_OK",
        )
        assert evaluate_regime_at(ts_ns, arr_bear_drift, "SHORT", mode="ema_20_50_200") == (
            False,
            "NIFTY_NOT_IN_DOWNTREND",
        )

    def test_latest_regime_status_exposes_ema20_and_expansion_flags(self) -> None:
        bull_df = _make_daily_bars([18000.0 + i * 25.0 for i in range(240)])
        st_bull = get_latest_nifty_regime_status(bull_df)
        assert st_bull["status"] == "BULL"
        assert st_bull["ema20"] is not None
        assert st_bull["expansion_bull"] is True
        assert st_bull["expansion_bear"] is False

        # Mild pullback: still above EMA50/200, dipped under EMA20 -> DRIFT
        drift_closes = [18000.0 + i * 25.0 for i in range(230)] + [
            23750.0 - i * 45.0 for i in range(10)
        ]
        st_drift = get_latest_nifty_regime_status(_make_daily_bars(drift_closes))
        assert st_drift["status"] == "BULL"
        assert st_drift["expansion_bull"] is False

        # Backward compat resolver for V2.2a.1 boolean
        assert resolve_regime_gate_mode(SahilParams(regime_gate_enabled=True)) == "ema_50_200"
        assert resolve_regime_gate_mode(MASTER_CUSTOM_DEFAULT_PARAMS) == "ema_20_50_200"
        assert len(precompute_regime_arrays(bull_df)) == 5


class TestMinSlWidthFloor:
    def test_min_sl_pct_blocks_too_tight_and_allows_at_or_above_floor(self) -> None:
        exec_df = _make_ist_1h_bars(
            [
                (9, 15, 100.0, 100.5, 99.6, 100.2),
                (10, 15, 100.2, 100.4, 99.5, 100.1),
                (11, 15, 100.1, 100.3, 99.6, 100.0),
            ]
        )
        # Entry = 100.35, min low = 99.50, buf = 0.125 -> raw_sl = 99.375 -> 99.40
        # sl_pct = (100.35 - 99.40) / 100.35 = 0.947% < 1.5%
        entry, sl, tgt, err_tight = compute_custom_trade_levels(
            exec_closed=exec_df,
            atr_val=0.5,
            direction="LONG",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="swing_low",
            swing_lookback=3,
            sl_buffer_atr=0.25,
            min_sl_pct=1.5,
            max_sl_pct=8.0,
        )
        assert err_tight == "SL_TOO_TIGHT_BELOW_MIN_PCT"
        assert entry == 100.35 and sl == 99.4 and tgt is not None

        # Lower min_sl_pct to 0.5 -> allowed; widen swing low to >= 1.5% -> allowed at 1.5
        _, _, _, err_ok_lo = compute_custom_trade_levels(
            exec_closed=exec_df,
            atr_val=0.5,
            direction="LONG",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="swing_low",
            swing_lookback=3,
            sl_buffer_atr=0.25,
            min_sl_pct=0.5,
            max_sl_pct=8.0,
        )
        assert err_ok_lo is None

        exec_wide = exec_df.copy()
        exec_wide.loc[exec_wide.index[1], "low"] = 98.5
        _, _, _, err_ok_wide = compute_custom_trade_levels(
            exec_closed=exec_wide,
            atr_val=0.5,
            direction="LONG",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="swing_low",
            swing_lookback=3,
            sl_buffer_atr=0.25,
            min_sl_pct=1.5,
            max_sl_pct=8.0,
        )
        assert err_ok_wide is None


class TestMiddayChopFilter:
    def test_is_midday_chop_ist_boundaries(self) -> None:
        # 10:15 IST = 04:45 UTC (False), 11:15..13:15 IST (True), 14:15 IST (False)
        assert is_midday_chop_ist("2026-06-15T04:45:00+00:00") is False
        assert is_midday_chop_ist("2026-06-15T05:45:00+00:00") is True   # 11:15 IST
        assert is_midday_chop_ist("2026-06-15T06:45:00+00:00") is True   # 12:15 IST
        assert is_midday_chop_ist("2026-06-15T07:45:00+00:00") is True   # 13:15 IST
        assert is_midday_chop_ist("2026-06-15T08:45:00+00:00") is False  # 14:15 IST

    def test_skip_midday_chop_defers_fill_and_still_invalidates_sl(self) -> None:
        # Bar 0 (09:15 IST) emits BUY_STOP @ 102.0, SL @ 98.0, T1 @ 110.0
        # Bar 1 (11:15 IST) crosses 102.0 -> DEFERRED (midday_chop_skipped += 1)
        # Bar 2 (12:15 IST) stays above SL -> DEFERRED (midday_chop_skipped += 1)
        # Bar 3 (14:15 IST) crosses 102.0 -> FILLS cleanly
        bars = _make_ist_1h_bars(
            [
                (9, 15, 100.0, 101.5, 99.0, 101.0),
                (11, 15, 101.0, 103.0, 100.5, 102.2),
                (12, 15, 101.5, 102.8, 100.8, 101.9),
                (14, 15, 101.5, 103.5, 101.0, 103.0),
                (15, 15, 103.0, 104.0, 102.5, 103.8),
            ]
        )
        sig = StrategySignalResult(
            symbol="CHOPTEST",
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
            atr_value=1.0,
            obv_status="PASS",
            price_action_tag="HAMMER",
            fib_zone="STRONG_FIB_38",
            entry_price=102.0,
            stop_loss=98.0,
            lot1_target=110.0,
            bar_close_time_utc=pd.Timestamp(bars["bar_close_time"].iloc[0]),
        )
        params_on = SahilParams(
            sl_mode="daily_swing_low",
            min_sl_pct=1.5,
            regime_gate_mode="off",
            regime_gate_enabled=False,
            skip_midday_chop=True,
            use_ranked_patterns=True,
        )
        rep = BacktestEngine().run(
            symbol="CHOPTEST",
            segment="CASH",
            strategy_key="master_mtf_custom",
            style=StyleProfile.SWING_CORE,
            trend_df=bars,
            momentum_df=bars,
            exec_df=bars,
            warmup_bars=0,
            precomputed_signals={0: sig},
            run_mc=False,
            sahil_params=params_on,
        )
        assert rep.overview["diagnostic"]["midday_chop_skipped"] == 2
        assert rep.open_position_mtm is not None
        assert "08:45" in rep.open_position_mtm.entry_time_utc  # 14:15 IST fill

        # Midday bar breaching SL must still invalidate the pending order
        bars_sl = _make_ist_1h_bars(
            [
                (9, 15, 100.0, 101.5, 99.0, 101.0),
                (11, 15, 100.5, 102.5, 97.5, 98.5),  # breaches SL 98.0 on midday bar
                (14, 15, 101.5, 104.0, 101.0, 103.5),
            ]
        )
        rep_sl = BacktestEngine().run(
            symbol="CHOPTEST",
            segment="CASH",
            strategy_key="master_mtf_custom",
            style=StyleProfile.SWING_CORE,
            trend_df=bars_sl,
            momentum_df=bars_sl,
            exec_df=bars_sl,
            warmup_bars=0,
            precomputed_signals={0: sig},
            run_mc=False,
            sahil_params=params_on,
        )
        assert rep_sl.overview["diagnostic"]["pending_invalidated_sl_count"] == 1
        assert rep_sl.overview["total_trades"] == 0
        assert rep_sl.open_position_mtm is None


class TestV21ParityGuardV22a2:
    def test_sahil_5param_keeps_v22a2_filters_disabled_and_hashes_unchanged(self) -> None:
        base = SahilParams()
        assert base.regime_gate_mode == "off"
        assert base.regime_gate_enabled is False
        assert base.min_sl_pct == 0.0
        assert base.skip_midday_chop is False

        daily = _make_daily_bars([100.0 + i * 0.5 for i in range(60)])
        rep = BacktestEngine().run(
            symbol="V21PARITY",
            segment="CASH",
            strategy_key="sahil_5param",
            style=StyleProfile.POSITIONAL,
            trend_df=daily,
            momentum_df=daily,
            exec_df=daily,
            daily_df=daily,
            run_mc=False,
        )
        assert rep.data_hash == compute_candles_sha256(daily)
        assert rep.properties["regime_gate_mode"] == "off"
        assert rep.properties["min_sl_pct"] == 0.0
        assert rep.properties["skip_midday_chop"] is False
        assert rep.overview["diagnostic"]["sl_too_tight"] == 0
        assert rep.overview["diagnostic"]["midday_chop_skipped"] == 0
