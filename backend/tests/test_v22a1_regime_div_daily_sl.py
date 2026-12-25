"""Regression tests for QuantPulse V2.2a.1 upgrades on master_mtf_custom.

Covers:
1. Daily Swing Low / High SL (`sl_mode="daily_swing_low"`) with strict closed-bar
   causality, swing_lookback, 1xATR floor, and max_sl_pct cap.
2. NIFTY 50 Index Regime Gate (`Close > EMA(50) & EMA(200)` LONG, mirror SHORT),
   strict causality, fail-open when missing/warmup, and diagnostic counters.
3. Dual-Timeframe (1D + 1H) RSI(14) opposing divergence rejection & priority sorting
   (`2 > 1 > 0`) plus CSV/XLSX export columns.
4. V2.1 Parity Guard (`sahil_5param` ignores all 3 new toggles).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from openpyxl import load_workbook

from backend.app.backtest.engine import BacktestEngine, compute_candles_sha256
from backend.app.backtest.exporter import export_batch_backtest, export_single_backtest
from backend.app.indicators.divergence import DivergenceScanResult
from backend.app.strategy.regime_gate import (
    evaluate_regime_at,
    get_latest_nifty_regime_status,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    Sahil5ParamStrategy,
    SahilParams,
    StyleProfile,
    compute_custom_trade_levels,
    compute_divergence_alignment,
)
from backend.app.strategy.swing_scanners import rank_scanner_rows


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


def _make_hourly_bars(
    n: int,
    *,
    start: datetime,
    base_price: float = 100.0,
    step_val: float = 0.4,
) -> pd.DataFrame:
    rows = []
    for i in range(n):
        open_t = start + timedelta(hours=i)
        close_t = open_t + timedelta(hours=1)
        c = base_price + i * step_val
        rows.append(
            {
                "bar_open_time": pd.Timestamp(open_t),
                "bar_close_time": pd.Timestamp(close_t),
                "open": c - 0.2,
                "high": c + 0.8,
                "low": c - 0.8,
                "close": c,
                "volume": 50_000,
                "oi": 10_000,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
    return pd.DataFrame(rows)


class TestDailySwingLowSL:
    def test_uses_closed_daily_lows_respects_lookback_floor_and_cap(self) -> None:
        exec_df = _make_hourly_bars(10, start=datetime(2026, 6, 10, 4, 0, tzinfo=UTC))
        exec_df.loc[exec_df.index[-1], ["open", "high", "low", "close"]] = [
            100.0,
            101.0,
            99.5,
            100.5,
        ]
        # 6 closed daily bars; oldest has extreme low 80.0 (outside lookback=5)
        daily_df = _make_daily_bars(
            [90.0, 99.0, 98.5, 97.5, 98.0, 99.2],
            start=datetime(2026, 6, 1, 3, 45, tzinfo=UTC),
        )
        daily_df.loc[0, "low"] = 80.0  # outside tail(5)
        daily_df.loc[3, "low"] = 96.0  # inside tail(5) -> expected swing low

        entry, sl, tgt, err = compute_custom_trade_levels(
            exec_closed=exec_df,
            atr_val=1.0,
            direction="LONG",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="daily_swing_low",
            swing_lookback=5,
            sl_buffer_atr=0.25,
            max_sl_pct=8.0,
            daily_closed=daily_df,
        )
        assert err is None
        assert entry == 101.05
        # 96.0 - 0.25 * 1.0 = 95.75 (NOT 80.0 from bar 0 outside lookback=5)
        assert sl == 95.75
        assert tgt == 111.65

        # Wide Daily low (> 8% below entry) -> blocked with SL_TOO_WIDE_EXCEEDS_MAX_PCT
        daily_df_wide = daily_df.copy()
        daily_df_wide.loc[3, "low"] = 88.0
        _, _, _, err_wide = compute_custom_trade_levels(
            exec_closed=exec_df,
            atr_val=1.0,
            direction="LONG",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="daily_swing_low",
            swing_lookback=5,
            sl_buffer_atr=0.25,
            max_sl_pct=8.0,
            daily_closed=daily_df_wide,
        )
        assert err_wide == "SL_TOO_WIDE_EXCEEDS_MAX_PCT"

        # 1xATR floor enforced when daily swing low sits above entry - atr_val
        daily_tight = _make_daily_bars(
            [102.0, 102.0, 102.0, 102.0, 102.0],
            start=datetime(2026, 6, 1, 3, 45, tzinfo=UTC),
        )
        daily_tight["low"] = 100.8
        e_f, sl_f, _, err_f = compute_custom_trade_levels(
            exec_closed=exec_df,
            atr_val=1.0,
            direction="LONG",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="daily_swing_low",
            swing_lookback=5,
            sl_buffer_atr=0.25,
            max_sl_pct=8.0,
            daily_closed=daily_tight,
        )
        assert err_f is None
        assert e_f is not None and sl_f is not None
        assert round(e_f - sl_f, 2) >= 1.0

    def test_short_mirror_and_fallback_without_daily_df(self) -> None:
        exec_df = _make_hourly_bars(
            8, start=datetime(2026, 6, 10, 4, 0, tzinfo=UTC), base_price=100.0, step_val=0.0
        )
        exec_df.loc[exec_df.index[-1], ["open", "high", "low", "close"]] = [
            100.0,
            100.8,
            99.0,
            99.2,
        ]
        daily_df = _make_daily_bars(
            [100.0, 101.0, 102.0, 100.5, 99.8],
            start=datetime(2026, 6, 1, 3, 45, tzinfo=UTC),
        )
        daily_df.loc[2, "high"] = 103.0
        entry, sl, tgt, err = compute_custom_trade_levels(
            exec_closed=exec_df,
            atr_val=1.0,
            direction="SHORT",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="daily_swing_low",
            swing_lookback=5,
            sl_buffer_atr=0.25,
            max_sl_pct=8.0,
            daily_closed=daily_df,
        )
        assert err is None
        assert entry == 98.95
        assert sl == 103.25
        assert tgt == 90.35

        # Missing daily_closed falls back cleanly to exec_closed
        fb_e, fb_sl, _, fb_err = compute_custom_trade_levels(
            exec_closed=exec_df,
            atr_val=1.0,
            direction="SHORT",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="daily_swing_low",
            swing_lookback=5,
            sl_buffer_atr=0.25,
            max_sl_pct=8.0,
            daily_closed=None,
        )
        assert fb_err is None and fb_e is not None and fb_sl is not None

    def test_evaluate_ignores_developing_intraday_daily_bar(self) -> None:
        exec_df = _make_hourly_bars(
            40, start=datetime(2026, 6, 10, 4, 0, tzinfo=UTC), base_price=100.0, step_val=0.0
        )
        # Last exec bar closes 2026-06-11 20:00 UTC -> only 2026-06-10 daily bar is closed
        last_close = pd.Timestamp(exec_df["bar_close_time"].iloc[-1])
        daily_rows = _make_daily_bars(
            [100.0, 100.0, 100.0, 100.0],
            start=datetime(2026, 6, 6, 3, 45, tzinfo=UTC),
        )
        # Append a developing bar closing AFTER last_close with catastrophic low=50.0
        dev_bar = pd.DataFrame(
            [
                {
                    "bar_open_time": pd.Timestamp(last_close - timedelta(hours=2)),
                    "bar_close_time": pd.Timestamp(last_close + timedelta(hours=2)),
                    "open": 100.0,
                    "high": 101.0,
                    "low": 50.0,
                    "close": 95.0,
                    "volume": 1000,
                    "oi": 0,
                    "is_closed": False,
                    "source": "GROWW_LTP_AGG",
                }
            ]
        )
        daily_with_dev = pd.concat([daily_rows, dev_bar], ignore_index=True)
        strat = Sahil5ParamStrategy(
            strategy_key="master_mtf_custom",
            params=MASTER_CUSTOM_DEFAULT_PARAMS,
        )
        sig = strat.evaluate(
            symbol="TESTEQ",
            segment="CASH",
            style=StyleProfile.SWING_CORE,
            direction="LONG",
            trend_df=daily_with_dev,
            momentum_df=exec_df,
            exec_df=exec_df,
            daily_df=daily_with_dev,
        )
        # Developing bar low=50.0 must NEVER be seen -> stop_loss stays near ~97.75
        assert sig.stop_loss is not None
        assert sig.stop_loss > 90.0


class TestNiftyRegimeGate:
    def test_bull_bear_neutral_and_strict_causality(self) -> None:
        # 240 upward bars -> Close > EMA50 > EMA200 (BULL)
        bull_closes = [18000.0 + i * 25.0 for i in range(240)]
        bull_df = _make_daily_bars(bull_closes, start=datetime(2025, 1, 1, 3, 45, tzinfo=UTC))
        arrs = precompute_regime_arrays(bull_df)
        last_ns = int(arrs[0][-1])

        assert evaluate_regime_at(last_ns, arrs, "LONG") == (True, "REGIME_OK")
        assert evaluate_regime_at(last_ns, arrs, "SHORT") == (False, "NIFTY_ABOVE_EMA50_OR_200")
        assert get_latest_nifty_regime_status(bull_df)["status"] == "BULL"

        # Add a huge crash bar closing strictly AFTER last_ns: lookup at last_ns stays BULL
        crash_bar = _make_daily_bars(
            [10000.0],
            start=pd.Timestamp(bull_df["bar_open_time"].iloc[-1]).to_pydatetime()
            + timedelta(days=1),
        )
        mixed_df = pd.concat([bull_df, crash_bar], ignore_index=True)
        mixed_arrs = precompute_regime_arrays(mixed_df)
        assert evaluate_regime_at(last_ns, mixed_arrs, "LONG") == (True, "REGIME_OK")

        # 240 downward bars -> BEAR
        bear_closes = [25000.0 - i * 25.0 for i in range(240)]
        bear_df = _make_daily_bars(bear_closes, start=datetime(2025, 1, 1, 3, 45, tzinfo=UTC))
        bear_arrs = precompute_regime_arrays(bear_df)
        bear_ns = int(bear_arrs[0][-1])
        assert evaluate_regime_at(bear_ns, bear_arrs, "SHORT") == (True, "REGIME_OK")
        assert evaluate_regime_at(bear_ns, bear_arrs, "LONG") == (False, "NIFTY_BELOW_EMA50_OR_200")
        assert get_latest_nifty_regime_status(bear_df)["status"] == "BEAR"

        # Neutral: rebound above EMA50 after long decline or dip below EMA50 while > EMA200
        neutral_closes = [18000.0 + i * 20.0 for i in range(220)] + [
            22400.0 - i * 40.0 for i in range(25)
        ]
        neutral_df = _make_daily_bars(
            neutral_closes, start=datetime(2025, 1, 1, 3, 45, tzinfo=UTC)
        )
        st = get_latest_nifty_regime_status(neutral_df)
        assert st["status"] == "NEUTRAL"

        # Missing / short warmup fails open cleanly
        assert evaluate_regime_at(last_ns, precompute_regime_arrays(pd.DataFrame()), "LONG") == (
            True,
            "REGIME_WARMUP_OR_UNAVAILABLE",
        )
        assert get_latest_nifty_regime_status(pd.DataFrame())["status"] == "UNAVAILABLE"

    def test_backtest_engine_increments_regime_gate_blocked_and_hashes_sl_mode(self) -> None:
        daily = _make_daily_bars(
            [100.0 + i * 0.5 for i in range(90)],
            start=datetime(2025, 1, 1, 3, 45, tzinfo=UTC),
        )
        # Bearish NIFTY across the entire simulation window
        nifty_bear = _make_daily_bars(
            [25000.0 - i * 25.0 for i in range(300)],
            start=datetime(2024, 6, 1, 3, 45, tzinfo=UTC),
        )
        engine = BacktestEngine()
        rep_daily = engine.run(
            symbol="REGIMETEST",
            segment="CASH",
            strategy_key="master_mtf_custom",
            style=StyleProfile.POSITIONAL,
            trend_df=daily,
            momentum_df=daily,
            exec_df=daily,
            daily_df=daily,
            directions=("LONG",),
            run_mc=False,
            nifty_daily_df=nifty_bear,
            sahil_params=MASTER_CUSTOM_DEFAULT_PARAMS,
        )
        rep_atr = engine.run(
            symbol="REGIMETEST",
            segment="CASH",
            strategy_key="master_mtf_custom",
            style=StyleProfile.POSITIONAL,
            trend_df=daily,
            momentum_df=daily,
            exec_df=daily,
            daily_df=daily,
            directions=("LONG",),
            run_mc=False,
            nifty_daily_df=nifty_bear,
            sahil_params=SahilParams(
                sl_mode="atr",
                regime_gate_enabled=True,
                block_opposing_divergence=True,
                use_ranked_patterns=True,
            ),
        )
        assert rep_daily.overview["diagnostic"]["regime_gate_blocked"] > 0
        assert rep_daily.data_hash != rep_atr.data_hash


class TestDualTfDivergenceAndPriority:
    def test_opposing_rejection_matrix_and_priority_sort(self) -> None:
        # LONG rejected on BEAR_DIV / HID_BEAR on 1D only, 1H only, or both
        for d_tag, h_tag in [
            ("BEAR_DIV", "NONE"),
            ("NONE", "BEAR_DIV"),
            ("HID_BEAR", "NONE"),
            ("NONE", "HID_BEAR"),
            ("BEAR_DIV", "HID_BEAR"),
        ]:
            opp, _ = compute_divergence_alignment(
                direction="LONG", daily_div=d_tag, hourly_div=h_tag
            )
            assert opp is True

        # SHORT rejected on BULL_DIV / HID_BULL on 1D only, 1H only, or both
        for d_tag, h_tag in [
            ("BULL_DIV", "NONE"),
            ("NONE", "BULL_DIV"),
            ("HID_BULL", "NONE"),
            ("NONE", "HID_BULL"),
            ("BULL_DIV", "HID_BULL"),
        ]:
            opp, _ = compute_divergence_alignment(
                direction="SHORT", daily_div=d_tag, hourly_div=h_tag
            )
            assert opp is True

        # Priority values: 2 (both), 1 (either), 0 (none)
        assert compute_divergence_alignment(
            direction="LONG", daily_div="BULL_DIV", hourly_div="HID_BULL"
        ) == (False, 2)
        assert compute_divergence_alignment(
            direction="LONG", daily_div="BULL_DIV", hourly_div="NONE"
        ) == (False, 1)
        assert compute_divergence_alignment(
            direction="LONG", daily_div="NONE", hourly_div="BULL_DIV"
        ) == (False, 1)
        assert compute_divergence_alignment(
            direction="LONG", daily_div="NONE", hourly_div="NONE"
        ) == (False, 0)

        rows = [
            {"symbol": "NONE_SYM", "status": "SIGNAL_FIRED", "tf_score": 3, "divergence_priority": 0, "adx_14": 40.0},  # noqa: E501
            {"symbol": "ONE_SYM", "status": "SIGNAL_FIRED", "tf_score": 3, "divergence_priority": 1, "adx_14": 30.0},  # noqa: E501
            {"symbol": "BOTH_SYM", "status": "SIGNAL_FIRED", "tf_score": 3, "divergence_priority": 2, "adx_14": 28.0},  # noqa: E501
        ]
        ranked = rank_scanner_rows(rows)
        assert [r["symbol"] for r in ranked] == ["BOTH_SYM", "ONE_SYM", "NONE_SYM"]

    def test_evaluate_blocks_opposing_divergence_and_export_includes_columns(
        self, tmp_path: Path
    ) -> None:
        daily = _make_daily_bars(
            [100.0 + i * 0.6 for i in range(60)],
            start=datetime(2026, 4, 1, 3, 45, tzinfo=UTC),
        )
        hourly = _make_hourly_bars(
            60,
            start=datetime(2026, 5, 28, 4, 0, tzinfo=UTC),
            base_price=130.0,
            step_val=0.1,
        )
        strat = Sahil5ParamStrategy(
            strategy_key="master_mtf_custom",
            params=SahilParams(
                sl_mode="daily_swing_low",
                swing_lookback=5,
                regime_gate_enabled=False,
                block_opposing_divergence=True,
                candle_tier_filter="OFF",
                skip_last_15m_entries=False,
                use_ranked_patterns=True,
            ),
        )
        # Patch trend/momentum/obv checks to pass and inject 1D-only BEAR_DIV
        with (
            patch.object(strat, "_check_trend", return_value=(True, None, 32.0, 30.0, 15.0)),
            patch.object(
                strat,
                "_check_momentum",
                return_value=(True, None, 28.0, "R2_DIRECT_OVERSOLD"),
            ),
            patch(
                "backend.app.strategy.sahil_5param.check_obv_divergence",
                return_value=(True, "PASS"),
            ),
            patch(
                "backend.app.strategy.sahil_5param.detect_rsi_divergences",
                side_effect=[
                    DivergenceScanResult(latest_tag="NONE", latest_event=None, events=()),
                    DivergenceScanResult(latest_tag="BEAR_DIV", latest_event=None, events=()),
                ],
            ),
        ):
            sig = strat.evaluate(
                symbol="DIVBLK",
                segment="CASH",
                style=StyleProfile.SWING_CORE,
                direction="LONG",
                trend_df=daily,
                momentum_df=hourly,
                exec_df=hourly,
                daily_df=daily,
            )
        assert sig.status == "REJECTED"
        assert sig.rejection_reason == "OPPOSING_RSI_DIVERGENCE"
        assert sig.rsi_div_daily == "BEAR_DIV"
        assert sig.rsi_div_hourly == "NONE"

        # Verify single & batch exports emit RSI Div (1D), RSI Div (1H), Div Priority & diagnostics
        trade = {
            "trade_id": 1,
            "symbol": "DIVOK",
            "segment": "CASH",
            "direction": "LONG",
            "entry_time_utc": "2026-06-01T04:00:00+00:00",
            "exit_time_utc": "2026-06-05T10:00:00+00:00",
            "total_qty": 10,
            "lot1_qty": 5,
            "lot2_qty": 5,
            "entry_price": 100.0,
            "initial_sl": 96.0,
            "lot1_target": 108.0,
            "lot1_exit_price": 108.0,
            "lot2_exit_price": 110.0,
            "exit_reason": "TRAIL",
            "breakeven_trailed": True,
            "gross_pnl": 90.0,
            "total_charges": 10.0,
            "net_pnl": 80.0,
            "realized_r": 2.0,
            "candle_pattern": "HAMMER",
            "rsi_div_tag": "BULL_DIV",
            "rsi_div_daily": "BULL_DIV",
            "rsi_div_hourly": "HID_BULL",
            "divergence_priority": 2,
        }
        csv_path = export_single_backtest(
            {"overview": {"symbol": "DIVOK"}, "list_of_trades": [trade]},
            fmt="csv",
            output_path=tmp_path / "single.csv",
        )
        header_line = csv_path.read_text(encoding="utf-8-sig").splitlines()[0]
        assert "RSI Div (1D)" in header_line
        assert "RSI Div (1H)" in header_line
        assert "Div Priority" in header_line

        xlsx_path = export_batch_backtest(
            {
                "strategy_key": "master_mtf_custom",
                "style_profile": "positional",
                "symbols_tested": 1,
                "symbols_failed": 0,
                "total_trades": 1,
                "diagnostics": {
                    "regime_gate_blocked": 7,
                    "opposing_divergence_blocked": 3,
                },
                "results": [{"symbol": "DIVOK", "total_trades": 1}],
                "all_trades": [trade],
            },
            fmt="xlsx",
            output_path=tmp_path / "batch.xlsx",
        )
        wb = load_workbook(xlsx_path)
        ws_sum = wb["Batch Portfolio Summary"]
        sum_map = {row[0]: row[1] for row in ws_sum.iter_rows(values_only=True)}
        assert sum_map["diagnostic.regime_gate_blocked"] == 7
        assert sum_map["diagnostic.opposing_divergence_blocked"] == 3


class TestV21ParityGuard:
    def test_sahil_5param_ignores_all_three_v22a1_controls(self) -> None:
        base_params = SahilParams()
        assert base_params.sl_mode == "atr"
        assert base_params.regime_gate_enabled is False
        assert base_params.block_opposing_divergence is False

        daily = _make_daily_bars(
            [100.0 + i * 0.5 for i in range(60)],
            start=datetime(2025, 1, 1, 3, 45, tzinfo=UTC),
        )
        nifty_bear = _make_daily_bars(
            [25000.0 - i * 30.0 for i in range(250)],
            start=datetime(2024, 6, 1, 3, 45, tzinfo=UTC),
        )
        rep = BacktestEngine().run(
            symbol="PARITYEQ",
            segment="CASH",
            strategy_key="sahil_5param",
            style=StyleProfile.POSITIONAL,
            trend_df=daily,
            momentum_df=daily,
            exec_df=daily,
            daily_df=daily,
            run_mc=False,
            nifty_daily_df=nifty_bear,
        )
        assert rep.data_hash == compute_candles_sha256(daily)
        assert rep.overview["diagnostic"]["regime_gate_blocked"] == 0
        assert rep.overview["diagnostic"]["opposing_divergence_blocked"] == 0
        assert rep.properties["sl_mode"] == "atr"
        assert rep.properties["regime_gate_enabled"] is False
        assert rep.properties["block_opposing_divergence"] is False


class TestAudit15SingleTfDivergence:
    """AUDIT15-01: Prevent single-TF RSI(14) divergence double-counting."""

    def test_audit15_enrich_v22_badges_no_double_count(self) -> None:
        from backend.app.strategy.swing_scanners import _enrich_v22_badges

        exec_df = _make_daily_bars(
            [100.0 + i * 0.4 for i in range(40)],
            start=datetime(2026, 4, 1, 3, 45, tzinfo=UTC),
        )
        distinct_daily = exec_df.copy()
        bull_res = DivergenceScanResult(latest_tag="BULL_DIV", latest_event=None, events=())

        with patch(
            "backend.app.strategy.swing_scanners.detect_rsi_divergences",
            return_value=bull_res,
        ):
            row_none = _enrich_v22_badges(
                {"pattern_badge": "T1 · HAMMER"},
                exec_df=exec_df,
                daily_df=None,
                direction="LONG",
                tick_size=0.05,
            )
            row_same = _enrich_v22_badges(
                {"pattern_badge": "T1 · HAMMER"},
                exec_df=exec_df,
                daily_df=exec_df,
                direction="LONG",
                tick_size=0.05,
            )
            row_distinct = _enrich_v22_badges(
                {"pattern_badge": "T1 · HAMMER"},
                exec_df=exec_df,
                daily_df=distinct_daily,
                direction="LONG",
                tick_size=0.05,
            )

        assert row_none["rsi_div_hourly"] == "BULL_DIV"
        assert row_none["rsi_div_daily"] == "NONE"
        assert row_none["divergence_priority"] == 1

        assert row_same["rsi_div_daily"] == "BULL_DIV"
        assert row_same["rsi_div_hourly"] == "NONE"
        assert row_same["divergence_priority"] == 1

        assert row_distinct["rsi_div_daily"] == "BULL_DIV"
        assert row_distinct["rsi_div_hourly"] == "BULL_DIV"
        assert row_distinct["divergence_priority"] == 2

    def test_audit15_evaluate_positional_single_daily_no_double_count(self) -> None:
        daily = _make_daily_bars(
            [100.0 + i * 0.4 for i in range(60)],
            start=datetime(2026, 4, 1, 3, 45, tzinfo=UTC),
        )
        strat = Sahil5ParamStrategy(
            strategy_key="master_mtf_custom",
            params=SahilParams(
                sl_mode="daily_swing_low",
                swing_lookback=5,
                regime_gate_enabled=False,
                block_opposing_divergence=True,
                candle_tier_filter="OFF",
                skip_last_15m_entries=False,
                use_ranked_patterns=True,
            ),
        )
        bull_res = DivergenceScanResult(latest_tag="BULL_DIV", latest_event=None, events=())
        with patch(
            "backend.app.strategy.sahil_5param.detect_rsi_divergences",
            return_value=bull_res,
        ) as mock_div:
            sig = strat.evaluate(
                symbol="POSDIV",
                segment="CASH",
                style=StyleProfile.POSITIONAL,
                direction="LONG",
                trend_df=daily,
                momentum_df=daily,
                exec_df=daily,
                daily_df=daily,
            )
        assert mock_div.call_count == 1
        assert sig.rsi_div_daily in {"BULL_DIV", "HID_BULL"}
        assert sig.rsi_div_hourly == "NONE"
        assert sig.divergence_priority == 1

    def test_audit15_backtest_positional_never_double_counts_divergence(self) -> None:
        import numpy as np

        from backend.app.backtest.engine import _prepare_closed_htf
        from backend.app.indicators.technical import atr

        daily = _make_daily_bars(
            [100.0 + i * 0.4 for i in range(60)],
            start=datetime(2026, 4, 1, 3, 45, tzinfo=UTC),
        )
        daily_closed, daily_close_ns = _prepare_closed_htf(daily)
        engine = BacktestEngine()
        params = SahilParams(
            sl_mode="daily_swing_low",
            swing_lookback=5,
            regime_gate_enabled=False,
            block_opposing_divergence=True,
            candle_tier_filter="OFF",
            skip_last_15m_entries=False,
            use_ranked_patterns=True,
        )
        with patch(
            "backend.app.backtest.engine.divergence_tags_by_bar",
            side_effect=lambda df, rsi_period=14: ["BULL_DIV"] * len(df),
        ):
            cache_with_daily = engine._build_fast_signal_cache(
                strategy_key="master_mtf_custom",
                style=StyleProfile.POSITIONAL,
                trend_closed=daily_closed,
                mom_closed=daily_closed,
                exec_closed=daily_closed,
                atr_series=atr(daily_closed, 5),
                atr_14_series=atr(daily_closed, 14),
                daily_closed=daily_closed,
                daily_close_ns=daily_close_ns,
                exec_close_ns=daily_close_ns,
                cfg=params,
            )
            cache_no_daily = engine._build_fast_signal_cache(
                strategy_key="master_mtf_custom",
                style=StyleProfile.POSITIONAL,
                trend_closed=daily_closed,
                mom_closed=daily_closed,
                exec_closed=daily_closed,
                atr_series=atr(daily_closed, 5),
                atr_14_series=atr(daily_closed, 14),
                daily_closed=None,
                daily_close_ns=np.empty(0, dtype="int64"),
                exec_close_ns=daily_close_ns,
                cfg=params,
            )
            rep = engine.run(
                symbol="POSBT",
                segment="CASH",
                strategy_key="master_mtf_custom",
                style=StyleProfile.POSITIONAL,
                trend_df=daily,
                momentum_df=daily,
                exec_df=daily,
                daily_df=daily,
                directions=("LONG",),
                run_mc=False,
                sahil_params=params,
            )

        assert cache_with_daily["e_div_tags"] == []
        assert cache_with_daily["d_div_raw"][-1] == "BULL_DIV"
        assert cache_no_daily["e_div_tags"] == []
        assert cache_no_daily["d_div_raw"][-1] == "BULL_DIV"
        assert int(cache_no_daily["d_close_idx"][-1]) == len(daily_closed) - 1
        for tr in rep.list_of_trades:
            assert tr.rsi_div_hourly == "NONE"
            assert tr.divergence_priority <= 1


class TestAudit17DailySwingIntradayPullback:
    """AUDIT17-01: Include causal intraday closed exec swing extreme in daily_swing_low SL."""

    def test_audit17_long_intraday_pullback_below_prior_daily_lows(self) -> None:
        daily_df = _make_daily_bars(
            [102.0, 102.0, 102.0, 102.0, 102.0],
            start=datetime(2026, 6, 1, 3, 45, tzinfo=UTC),
        )
        daily_df["low"] = 100.0
        exec_df = _make_hourly_bars(
            8,
            start=datetime(2026, 6, 6, 3, 45, tzinfo=UTC),
            base_price=100.5,
            step_val=0.0,
        )
        exec_df.loc[exec_df.index[-3], "low"] = 96.0
        exec_df.loc[exec_df.index[-1], ["open", "high", "low", "close"]] = [
            98.8,
            99.45,
            98.5,
            99.4,
        ]
        entry, sl, tgt, err = compute_custom_trade_levels(
            exec_closed=exec_df,
            atr_val=0.8,
            direction="LONG",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="daily_swing_low",
            swing_lookback=5,
            sl_buffer_atr=0.25,
            max_sl_pct=8.0,
            daily_closed=daily_df,
        )
        assert err is None
        assert entry == 99.5
        # Anchored to min(100.0, 96.0) - 0.25 * 0.8 = 95.80 (NOT 99.5 - 0.8 = 98.70)
        assert sl is not None and sl <= 95.8
        assert sl == 95.8
        assert tgt == 106.9

    def test_audit17_short_intraday_bounce_above_prior_daily_highs(self) -> None:
        daily_df = _make_daily_bars(
            [98.0, 98.0, 98.0, 98.0, 98.0],
            start=datetime(2026, 6, 1, 3, 45, tzinfo=UTC),
        )
        daily_df["high"] = 100.0
        exec_df = _make_hourly_bars(
            8,
            start=datetime(2026, 6, 6, 3, 45, tzinfo=UTC),
            base_price=99.5,
            step_val=0.0,
        )
        exec_df.loc[exec_df.index[-3], "high"] = 104.0
        exec_df.loc[exec_df.index[-1], ["open", "high", "low", "close"]] = [
            101.2,
            101.5,
            100.55,
            100.6,
        ]
        entry, sl, tgt, err = compute_custom_trade_levels(
            exec_closed=exec_df,
            atr_val=0.8,
            direction="SHORT",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="daily_swing_low",
            swing_lookback=5,
            sl_buffer_atr=0.25,
            max_sl_pct=8.0,
            daily_closed=daily_df,
        )
        assert err is None
        assert entry == 100.5
        # Anchored to max(100.0, 104.0) + 0.25 * 0.8 = 104.20 (NOT 100.5 + 0.8 = 101.30)
        assert sl is not None and sl >= 104.2
        assert sl == 104.2
        assert tgt == 93.1
