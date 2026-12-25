"""Deterministic regression tests for QuantPulse V2.2a (Pillars 1, 2, 3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backend.app.backtest.engine import BacktestEngine
from backend.app.backtest.exporter import export_single_backtest
from backend.app.indicators.divergence import (
    detect_rsi_divergences,
    divergence_tags_by_bar,
)
from backend.app.journal.paper_simulator import PaperTradingSimulator
from backend.app.models.tables import PaperTrade
from backend.app.strategy.price_action import (
    PATTERN_META,
    detect_bearish_pattern_at,
    detect_bullish_pattern_at,
    evaluate_price_action,
    format_pattern_badge,
    tier_passes_filter,
)
from backend.app.strategy.registry import get_strategy_catalog
from backend.app.strategy.runner_trail import compute_runner_trail_stop
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    STRATEGY_REGISTRY,
    SahilParams,
    StyleProfile,
    compute_custom_trade_levels,
    is_last_15m_ist,
)
from backend.app.strategy.swing_scanners import (
    SCANNER_CATALOG,
    evaluate_scanner_strategy,
)


def _bars(
    rows: list[tuple[float, float, float, float]],
    *,
    start: datetime | None = None,
    step_minutes: int = 60,
    volumes: list[int] | None = None,
) -> pd.DataFrame:
    base = start or datetime(2026, 10, 1, 3, 45, tzinfo=UTC)
    data = []
    for i, (o, h, lo, c) in enumerate(rows):
        op = base + timedelta(minutes=i * step_minutes)
        cl = op + timedelta(minutes=step_minutes)
        data.append(
            {
                "bar_open_time": pd.Timestamp(op),
                "bar_close_time": pd.Timestamp(cl),
                "open": float(o),
                "high": float(h),
                "low": float(lo),
                "close": float(c),
                "volume": int(volumes[i] if volumes else 10_000),
                "is_closed": True,
            }
        )
    return pd.DataFrame(data)


def _pullback_prefix_bull() -> list[tuple[float, float, float, float]]:
    # Establishes range 90..120 so a bar near 90..102 sits in the lower 40%
    return [
        (115, 120, 114, 118),
        (118, 119, 112, 113),
        (113, 114, 108, 109),
        (109, 110, 104, 105),
        (105, 106, 100, 101),
        (101, 102, 97, 98),
        (98, 99, 95, 96),
    ]


def _rally_prefix_bear() -> list[tuple[float, float, float, float]]:
    # Mirror range 80..110 so a bar near 98..110 sits in the upper 40%
    return [
        (85, 86, 80, 82),
        (82, 88, 81, 87),
        (87, 92, 86, 91),
        (91, 96, 90, 95),
        (95, 100, 94, 99),
        (99, 103, 98, 102),
        (102, 105, 101, 104),
    ]


class TestRankedCandlePatterns:
    """Pillar 1: All 10 bullish + 10 bearish patterns, pullback gate, confirmation modes."""

    @pytest.mark.parametrize(
        ("expected", "tail"),
        [
            ("MORNING_STAR", [(100, 100.5, 92, 93), (93.2, 94, 92.2, 93.0), (93.2, 99, 93, 98.5)]),
            ("BULLISH_ENGULFING", [(96, 96.5, 92, 93), (93.2, 97.5, 92.5, 97.2)]),
            ("DRAGONFLY_DOJI", [(96, 96.5, 92, 93), (97.5, 98.0, 90.0, 97.8)]),
            ("HAMMER", [(96, 96.5, 92, 93), (95.0, 96.5, 89.0, 96.2)]),
            ("PIERCING", [(98, 98.5, 90, 91), (91.2, 96.0, 90.5, 95.5)]),
            ("TWEEZER_BOTTOM", [(95, 96, 91.0, 92.0), (91.4, 93.4, 91.05, 93.0)]),
            (
                "BULLISH_MARUBOZU",
                [(95, 96, 94, 95.5), (95.5, 96.5, 94.5, 95.6), (95.0, 105.0, 94.8, 104.8)],
            ),
            ("DOJI_GAP_UP", [(95, 96, 94, 95.5), (95, 98, 93, 95.1), (96.0, 98.0, 95.5, 97.5)]),
            ("BULLISH_HARAMI", [(99, 99.5, 91, 92), (93.0, 95.5, 92.5, 95.0)]),
            ("INVERTED_HAMMER", [(96, 96.5, 92, 93), (92.0, 99.0, 91.8, 93.0)]),
        ],
    )
    def test_all_10_bullish_patterns(
        self, expected: str, tail: list[tuple[float, float, float, float]]
    ) -> None:
        df = _bars(_pullback_prefix_bull() + tail)
        match = detect_bullish_pattern_at(df, len(df) - 1, atr5_val=4.0)
        assert match is not None
        assert match.tag == expected
        assert match.direction == "LONG"
        assert match.tier == PATTERN_META[expected][0]

    @pytest.mark.parametrize(
        ("expected", "tail"),
        [
            (
                "EVENING_STAR",
                [(100, 108, 99.5, 107), (106.8, 107.8, 106.0, 107.0), (106.8, 107, 101, 101.5)],
            ),
            ("BEARISH_ENGULFING", [(104, 108, 103.5, 107), (106.8, 107.5, 102.5, 102.8)]),
            ("GRAVESTONE_DOJI", [(104, 108, 103.5, 107), (102.2, 110.0, 102.0, 102.5)]),
            ("SHOOTING_STAR", [(104, 108, 103.5, 107), (105.0, 111.0, 103.5, 103.8)]),
            ("DARK_CLOUD", [(102, 110, 101.5, 109), (108.8, 109.5, 104.0, 104.5)]),
            ("TWEEZER_TOP", [(105, 109.0, 104, 108), (108.6, 108.95, 106.6, 107.0)]),
            (
                "BEARISH_MARUBOZU",
                [(105, 106, 104, 104.5), (104.5, 105.5, 103.5, 104.4), (105.0, 105.2, 95.0, 95.2)],
            ),
            (
                "DOJI_GAP_DOWN",
                [(105, 106, 104, 104.5), (105, 107, 102, 104.9), (104.0, 104.5, 102.0, 102.5)],
            ),
            ("BEARISH_HARAMI", [(101, 109, 100.5, 108), (107.0, 107.5, 104.5, 105.0)]),
            ("HANGING_MAN", [(104, 108, 103.5, 107), (107.0, 108.2, 101.0, 108.0)]),
        ],
    )
    def test_all_10_bearish_patterns(
        self, expected: str, tail: list[tuple[float, float, float, float]]
    ) -> None:
        df = _bars(_rally_prefix_bear() + tail)
        match = detect_bearish_pattern_at(df, len(df) - 1, atr5_val=4.0)
        assert match is not None
        assert match.tag == expected
        assert match.direction == "SHORT"
        assert match.tier == PATTERN_META[expected][0]

    def test_pullback_gate_rejects_hammer_at_top_of_range(self) -> None:
        uptrend = [(100 + i * 2, 102 + i * 2, 99 + i * 2, 101.5 + i * 2) for i in range(9)]
        # Hammer shape sitting right at the peak of the 10-bar range
        uptrend.append((124.0, 125.0, 118.0, 124.5))
        df = _bars(uptrend)
        assert detect_bullish_pattern_at(df, len(df) - 1) is None

    def test_confirmation_modes_and_close_promotion(self) -> None:
        hammer_bars = _bars(
            [*_pullback_prefix_bull(), (96, 96.5, 92, 93), (95.0, 96.5, 89.0, 96.2)]
        )
        pa_hbs = evaluate_price_action(
            hammer_bars,
            direction="LONG",
            candle_confirm_mode="high_break_stop",
            ranked_v22=True,
        )
        assert pa_hbs.triggered is True
        assert pa_hbs.confirm_status == "HIGH_BREAK_STOP"
        assert pa_hbs.confirm_level == pytest.approx(96.55)
        assert "BUY STOP >" in format_pattern_badge(
            pa_hbs.tag, pa_hbs.pattern_tier, pa_hbs.confirm_status, pa_hbs.confirm_level
        )

        pa_wait = evaluate_price_action(
            hammer_bars,
            direction="LONG",
            candle_confirm_mode="close_above_high",
            ranked_v22=True,
        )
        assert pa_wait.triggered is False
        assert pa_wait.confirm_status == "WAIT_CLOSE_CONFIRM"
        assert "WAIT CLOSE" in format_pattern_badge(
            pa_wait.tag, pa_wait.pattern_tier, pa_wait.confirm_status, pa_wait.confirm_level
        )

        # Next bar closes cleanly above Signal High (96.5) -> promoted CONFIRMED
        next_ok = _bars(
            [(96.0, 98.0, 95.5, 97.5)],
            start=datetime(2026, 10, 2, 3, 45, tzinfo=UTC),
        )
        promoted_df = pd.concat([hammer_bars, next_ok], ignore_index=True)
        pa_conf = evaluate_price_action(
            promoted_df,
            direction="LONG",
            candle_confirm_mode="close_above_high",
            ranked_v22=True,
        )
        assert pa_conf.triggered is True
        assert pa_conf.tag == "HAMMER"
        assert pa_conf.confirm_status == "CONFIRMED"

        # If intervening bar breaks Signal Low (89.0), confirmation is invalidated
        next_bad = _bars(
            [(95.0, 98.0, 88.0, 97.5)],
            start=datetime(2026, 10, 2, 3, 45, tzinfo=UTC),
        )
        invalid_df = pd.concat([hammer_bars, next_bad], ignore_index=True)
        pa_inv = evaluate_price_action(
            invalid_df,
            direction="LONG",
            candle_confirm_mode="close_above_high",
            ranked_v22=True,
        )
        assert pa_inv.confirm_status != "CONFIRMED" or pa_inv.tag != "HAMMER"

    def test_tier_filter_helper(self) -> None:
        assert tier_passes_filter(None, "OFF") is True
        assert tier_passes_filter(1, "TIER_1") is True
        assert tier_passes_filter(2, "TIER_1") is False
        assert tier_passes_filter(2, "TIER_1_2") is True
        assert tier_passes_filter(3, "TIER_1_2") is False
        assert tier_passes_filter(3, "ALL") is True


class TestRsiDivergenceCausality:
    """Pillar 3: TradingView-exact RSI(14) divergence & zero look-ahead proof."""

    @staticmethod
    def _build_div_wave(kind: str) -> pd.DataFrame:
        # Realistic alternating warmup so Wilder RSI(14) starts near ~50 (never 0/100 clamped)
        warmup = [100.0 + (1.0 if i % 2 == 0 else -1.0) for i in range(20)]
        if kind == "REG_BULL":
            # Sharp drop to 78 (very low RSI), rebound, then gentle lower low 72 (higher RSI)
            closes = [
                *warmup,
                94, 88, 83, 80, 78, 84, 90, 95, 98, 99, 96, 93, 91, 88, 86, 83, 79, 72,
                76, 81, 86, 91, 96, 101, 105,
            ]
            return _bars([(c, c + 1.0, c - 1.0, c) for c in closes], step_minutes=1440)
        if kind == "HID_BULL":
            up = [80.0 + i * 1.0 for i in range(25)]
            closes = [
                *up,
                102, 100, 98, 100, 102, 104, 106, 108, 110, 111, 110, 109, 108, 103, 99,
                103, 107, 111, 115, 119, 123,
            ]
            return _bars([(c, c + 1.0, c - 1.0, c) for c in closes], step_minutes=1440)
        if kind == "REG_BEAR":
            closes = [
                *warmup,
                106, 112, 117, 120, 122, 116, 110, 105, 102, 101, 104, 107, 109, 112, 114,
                117, 121, 128, 124, 119, 114, 109, 104, 99, 95,
            ]
            return _bars([(c, c + 1.0, c - 1.0, c) for c in closes], step_minutes=1440)
        down = [120.0 - i * 1.0 for i in range(25)]
        closes = [
            *down,
            98, 100, 102, 100, 98, 96, 94, 92, 90, 89, 90, 91, 92, 97, 101,
            97, 93, 89, 85, 81, 77,
        ]
        return _bars([(c, c + 1.0, c - 1.0, c) for c in closes], step_minutes=1440)

    def test_detects_all_four_divergence_types(self) -> None:
        for div_kind in ("REG_BULL", "REG_BEAR", "HID_BULL", "HID_BEAR"):
            df = self._build_div_wave(div_kind)
            res = detect_rsi_divergences(df, rsi_period=14, pivot_left=5, pivot_right=5)
            found_types = {e.div_type for e in res.events}
            assert div_kind in found_types, f"Expected {div_kind}, got {found_types}"
            for ev in res.events:
                assert 5 <= (ev.end_idx - ev.start_idx) <= 60
                assert ev.confirmed_idx == ev.end_idx + 5

    def test_strict_zero_lookahead_truncation_equality(self) -> None:
        df = self._build_div_wave("REG_BULL")
        full = detect_rsi_divergences(df, rsi_period=14, pivot_left=5, pivot_right=5)
        assert len(full.events) >= 1
        cut = full.events[0].confirmed_idx
        # One bar before confirmation, event must NOT exist
        early = detect_rsi_divergences(df.iloc[:cut].reset_index(drop=True), rsi_period=14)
        assert all(e.end_idx != full.events[0].end_idx for e in early.events)
        # Exactly at confirmation bar, event matches identically
        exact = detect_rsi_divergences(df.iloc[: cut + 1].reset_index(drop=True), rsi_period=14)
        assert full.events[0] in exact.events
        tags = divergence_tags_by_bar(df)
        assert tags[cut - 1] == "NONE"
        assert tags[cut] == full.events[0].badge_tag


class TestMasterMtfCustomAndParity:
    """Pillar 2: Swing SL, 2R Lot-1, skip 15:15 IST, runner trail parity & catalog/export."""

    def test_swing_sl_floor_cap_and_2r_target(self) -> None:
        # Tight swing -> hits 1.0*ATR floor
        tight = _bars([(100, 101, 99.5, 100.5)] * 7)
        entry, sl, tgt, err = compute_custom_trade_levels(
            exec_closed=tight,
            atr_val=2.0,
            direction="LONG",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="swing_low",
            swing_lookback=7,
            sl_buffer_atr=0.25,
            max_sl_pct=8.0,
        )
        assert err is None
        assert entry is not None and sl is not None and tgt is not None
        assert round(entry - sl, 2) >= 2.0
        assert round(tgt - entry, 2) == pytest.approx(2.0 * (entry - sl), abs=0.1)

        # Wide swing (>8%) -> SL_TOO_WIDE_EXCEEDS_MAX_PCT
        wide = _bars([(100, 102, 85, 100)] + [(100, 101, 98, 100)] * 6)
        _, _, _, cap_err = compute_custom_trade_levels(
            exec_closed=wide,
            atr_val=1.5,
            direction="LONG",
            tick_size=0.05,
            lot1_rr=2.0,
            sl_mode="swing_low",
            swing_lookback=7,
            sl_buffer_atr=0.25,
            max_sl_pct=8.0,
        )
        assert cap_err == "SL_TOO_WIDE_EXCEEDS_MAX_PCT"

    def test_skip_last_15m_ist_only_matches_1515_intraday(self) -> None:
        assert is_last_15m_ist(datetime(2026, 12, 22, 9, 45, tzinfo=UTC)) is True  # 15:15 IST
        assert is_last_15m_ist(datetime(2026, 12, 22, 3, 45, tzinfo=UTC)) is False  # 09:15 IST
        assert is_last_15m_ist(datetime(2026, 12, 22, 8, 45, tzinfo=UTC)) is False  # 14:15 IST

    def test_daily_swing_low_runner_trail_parity_with_paper(self) -> None:
        d_rows = [
            (100, 105, 98, 104),
            (104, 108, 102, 107),
            (107, 112, 105, 111),
            (111, 116, 109, 115),
            (115, 120, 112, 119),
            (119, 123, 116, 122),
        ]
        daily_df = _bars(d_rows, step_minutes=1440)
        since_l1 = _bars(
            [(115, 120, 114, 119)] * 6,
            start=datetime(2026, 10, 6, 3, 45, tzinfo=UTC),
            step_minutes=1440,
        )
        from backend.app.indicators.technical import atr as calc_atr

        exec_atr_val = float(calc_atr(since_l1, period=5).iloc[-1])
        d_atr_val = float(calc_atr(daily_df, period=5).iloc[-1])
        bt_trail = compute_runner_trail_stop(
            direction="LONG",
            entry_price=100.0,
            current_sl=100.0,
            lot1_exited=True,
            bars_since_lot1=since_l1,
            exec_tf="1D",
            exec_atr5=exec_atr_val,
            daily_atr5_floor=d_atr_val,
            breakeven_already_armed=True,
            immediate_breakeven_on_lot1=True,
            runner_trail_mode="daily_swing_low",
            daily_closed=daily_df,
        )
        assert bt_trail.should_ratchet is True
        assert bt_trail.new_sl > 100.0

        import json

        trade = PaperTrade(
            id=99,
            symbol="TCS",
            segment="FNO",
            strategy_key="master_mtf_custom",
            style_profile="positional",
            direction="LONG",
            order_type="BUY_STOP",
            entry_price=100.0,
            initial_sl=95.0,
            current_sl=100.0,
            planned_r_rupees=2000.0,
            total_qty=200,
            lot1_qty=100,
            lot2_qty=100,
            lot1_status="CLOSED",
            lot1_exit_price=110.0,
            lot1_exit_time_utc=datetime(2026, 10, 6, 4, 45, tzinfo=UTC),
            status="OPEN",
            five_param_snapshot_json=json.dumps(
                {"tick_size": 0.05, "exec_tf": "1D", "runner_trail_mode": "daily_swing_low"}
            ),
        )
        moved = PaperTradingSimulator._maybe_ratchet_lot2_sl(
            trade=trade,
            exchange="NSE",
            as_of_utc=datetime(2026, 10, 12, 10, 0, tzinfo=UTC),
            exec_df=since_l1,
            exec_tf_override="1D",
            daily_df=daily_df,
            immediate_breakeven_on_lot1=True,
        )
        assert moved is True
        assert trade.current_sl == pytest.approx(bt_trail.new_sl)

    def test_catalog_registry_and_export_columns(self, tmp_path: Path) -> None:
        assert "master_mtf_custom" in STRATEGY_REGISTRY
        assert any(m.key == "master_mtf_custom" for m in SCANNER_CATALOG)
        cat = get_strategy_catalog()
        assert any(c["key"] == "master_mtf_custom" for c in cat)
        assert MASTER_CUSTOM_DEFAULT_PARAMS.lot1_rr == 2.0
        assert MASTER_CUSTOM_DEFAULT_PARAMS.candle_tier_filter == "TIER_1_2"

        # Verify Screener enrichment runs cleanly without mutating sahil_5param
        closes = [100.0 + i * 0.8 for i in range(60)]
        df = _bars([(c, c + 1.5, c - 1.5, c) for c in closes], step_minutes=1440)
        row_s = evaluate_scanner_strategy(
            strategy_key="sahil_5param",
            symbol="RELIANCE",
            segment="CASH",
            style=StyleProfile.POSITIONAL,
            direction="LONG",
            trend_df=df,
            momentum_df=df,
            exec_df=df,
            daily_df=df,
        )
        row_c = evaluate_scanner_strategy(
            strategy_key="master_mtf_custom",
            symbol="RELIANCE",
            segment="CASH",
            style=StyleProfile.POSITIONAL,
            direction="LONG",
            trend_df=df,
            momentum_df=df,
            exec_df=df,
            daily_df=df,
        )
        assert "rsi_div_tag" in row_s and "pattern_badge" in row_s
        assert row_c["strategy_key"] == "master_mtf_custom"

        # Verify BacktestEngine accepts master_mtf_custom & exporter keeps Candle/Div cols
        np.random.seed(7)
        rep = BacktestEngine().run(
            symbol="RELIANCE",
            segment="CASH",
            strategy_key="master_mtf_custom",
            style=StyleProfile.POSITIONAL,
            trend_df=df,
            momentum_df=df,
            exec_df=df,
            sahil_params=SahilParams(
                sl_mode="swing_low",
                lot1_rr=2.0,
                candle_tier_filter="TIER_1_2",
                use_ranked_patterns=True,
            ),
            run_mc=False,
        )
        assert rep.properties["strategy_key"] == "master_mtf_custom"
        out_csv = export_single_backtest(
            {
                "overview": {"symbol": "RELIANCE"},
                "list_of_trades": [
                    {
                        "trade_id": 1,
                        "symbol": "RELIANCE",
                        "segment": "CASH",
                        "direction": "LONG",
                        "entry_time_utc": "2026-10-05T03:45:00+00:00",
                        "exit_time_utc": "2026-10-09T10:00:00+00:00",
                        "total_qty": 100,
                        "lot1_qty": 50,
                        "lot2_qty": 50,
                        "entry_price": 100.0,
                        "initial_sl": 95.0,
                        "lot1_target": 110.0,
                        "lot1_exit_price": 110.0,
                        "lot2_exit_price": 112.0,
                        "exit_reason": "BREAKEVEN_TRAIL_SL",
                        "breakeven_trailed": True,
                        "gross_pnl": 1100.0,
                        "total_charges": 100.0,
                        "net_pnl": 1000.0,
                        "realized_r": 0.5,
                        "candle_pattern": "HAMMER",
                        "rsi_div_tag": "BULL_DIV",
                    }
                ],
            },
            fmt="csv",
            output_path=tmp_path / "v22_export.csv",
        )
        text = out_csv.read_text(encoding="utf-8-sig")
        assert "Candle Pattern" in text
        assert "RSI Divergence" in text
        assert "HAMMER" in text
        assert "BULL_DIV" in text
