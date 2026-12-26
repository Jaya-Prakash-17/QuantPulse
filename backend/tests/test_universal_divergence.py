"""Tests for V2.3 Universal RSI(14) Divergence, AUDIT22-02/03, ranking & V2.1 parity."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pandas as pd
import pytest

from backend.app.backtest.engine import BacktestEngine
from backend.app.indicators.divergence import classify_universal_divergence
from backend.app.strategy.sahil_5param import SahilParams, StyleProfile
from backend.app.strategy.swing_scanners import (
    evaluate_scanner_strategy,
    rank_scanner_rows,
)


def _daily_bars(n: int = 40, tz_aware: bool = True) -> pd.DataFrame:
    cur = date(2025, 1, 1)
    rows: list[dict[str, Any]] = []
    px = 100.0
    for i in range(n):
        while cur.weekday() >= 5:
            cur += timedelta(days=1)
        tz = UTC if tz_aware else None
        op = px
        cl = px * (1.006 if i % 4 != 3 else 0.994)
        rows.append(
            {
                "bar_open_time": datetime(cur.year, cur.month, cur.day, 3, 45, tzinfo=tz),
                "bar_close_time": datetime(cur.year, cur.month, cur.day, 10, 0, tzinfo=tz),
                "open": round(op, 2),
                "high": round(max(op, cl) * 1.005, 2),
                "low": round(min(op, cl) * 0.995, 2),
                "close": round(cl, 2),
                "volume": 50_000.0,
                "oi": 0.0,
                "is_closed": True,
                "source": "SYNTHETIC",
            }
        )
        px = cl
        cur += timedelta(days=1)
    return pd.DataFrame(rows)


def test_classify_universal_divergence_priority_matrix() -> None:
    # +2 Dual aligned (LONG)
    p2 = classify_universal_divergence(
        direction="LONG", htf_div="BULL_DIV", ltf_div="HID_BULL", htf_label="1D", ltf_label="1H"
    )
    assert p2.divergence_priority == 2
    assert p2.divergence_suggestion == "STRONG_CONFLUENCE_DUAL_TF"
    assert p2.is_opposing is False
    assert p2.primary_tag == "HID_BULL"
    assert "(+2)" in p2.divergence_note

    # +1 Single aligned (SHORT)
    p1 = classify_universal_divergence(
        direction="SHORT", htf_div="BEAR_DIV", ltf_div="NONE", htf_label="1W", ltf_label="1D"
    )
    assert p1.divergence_priority == 1
    assert p1.divergence_suggestion == "CONFLUENCE_SINGLE_TF"
    assert p1.is_opposing is False
    assert p1.primary_tag == "BEAR_DIV"

    # 0 Neutral
    p0 = classify_universal_divergence(
        direction="LONG", htf_div="NONE", ltf_div="NONE", htf_label="1D", ltf_label="1H"
    )
    assert p0.divergence_priority == 0
    assert p0.divergence_suggestion == "NEUTRAL"
    assert p0.is_opposing is False

    # 0 Mixed conflicting (one aligned + one opposing) -> priority 0, is_opposing=True
    pmix = classify_universal_divergence(
        direction="LONG", htf_div="BEAR_DIV", ltf_div="BULL_DIV", htf_label="1D", ltf_label="1H"
    )
    assert pmix.divergence_priority == 0
    assert pmix.divergence_suggestion == "NEUTRAL"
    assert pmix.is_opposing is True
    assert pmix.primary_tag == "BULL_DIV"

    # -1 Single opposing (LONG with 1D BEAR_DIV)
    m1 = classify_universal_divergence(
        direction="LONG", htf_div="BEAR_DIV", ltf_div="NONE", htf_label="1D", ltf_label="1H"
    )
    assert m1.divergence_priority == -1
    assert m1.divergence_suggestion == "CAUTION_OPPOSING_SINGLE_TF"
    assert m1.is_opposing is True
    assert "(-1)" in m1.divergence_note

    # -2 Dual opposing (SHORT with 1W BULL_DIV + 1D HID_BULL)
    m2 = classify_universal_divergence(
        direction="SHORT", htf_div="BULL_DIV", ltf_div="HID_BULL", htf_label="1W", ltf_label="1D"
    )
    assert m2.divergence_priority == -2
    assert m2.divergence_suggestion == "CAUTION_OPPOSING_DUAL_TF"
    assert m2.is_opposing is True
    assert "(-2)" in m2.divergence_note


def test_rank_scanner_rows_prioritizes_divergence_after_status() -> None:
    rows = [
        {
            "symbol": "NEG",
            "status": "SIGNAL_FIRED",
            "tf_score": 3,
            "divergence_priority": -1,
            "adx_14": 40,
        },
        {
            "symbol": "ZERO",
            "status": "SIGNAL_FIRED",
            "tf_score": 3,
            "divergence_priority": 0,
            "adx_14": 35,
        },
        {
            "symbol": "PLUS2",
            "status": "SIGNAL_FIRED",
            "tf_score": 2,
            "divergence_priority": 2,
            "adx_14": 28,
        },
        {
            "symbol": "PLUS1",
            "status": "SIGNAL_FIRED",
            "tf_score": 3,
            "divergence_priority": 1,
            "adx_14": 30,
        },
        {
            "symbol": "WATCH2",
            "status": "WATCHING",
            "tf_score": 3,
            "divergence_priority": 2,
            "adx_14": 50,
        },
    ]
    ranked = [r["symbol"] for r in rank_scanner_rows(rows)]
    assert ranked == ["PLUS2", "PLUS1", "ZERO", "NEG", "WATCH2"]


@pytest.mark.parametrize(
    "strategy_key",
    [
        "gfs_standard",
        "gfs_advance",
        "adx_3atr_swing",
        "mod_bb_pullback",
        "range_retest",
        "ema_score_leader",
    ],
)
def test_daily_exec_strategies_attribute_daily_and_weekly_not_hourly(
    strategy_key: str,
) -> None:
    daily_df = _daily_bars(45, tz_aware=True)
    weekly_df = _daily_bars(30, tz_aware=True)
    row = evaluate_scanner_strategy(
        strategy_key=strategy_key,
        symbol="INFY",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        direction="LONG",
        trend_df=daily_df,
        momentum_df=daily_df,
        exec_df=daily_df,
        daily_df=daily_df,
        weekly_df=weekly_df,
        monthly_df=weekly_df,
    )
    assert row["rsi_div_hourly"] == "NONE"
    assert "rsi_div_weekly" in row
    assert "divergence_suggestion" in row
    assert "divergence_note" in row


def test_audit22_02_gfs_scanner_handles_unsorted_and_tz_naive_dates() -> None:
    unsorted_naive = _daily_bars(45, tz_aware=False).sample(frac=1.0, random_state=7)
    weekly_naive = _daily_bars(25, tz_aware=False)
    row = evaluate_scanner_strategy(
        strategy_key="gfs_standard",
        symbol="TCS",
        segment="FNO",
        style=StyleProfile.POSITIONAL,
        direction="LONG",
        trend_df=unsorted_naive,
        momentum_df=unsorted_naive,
        exec_df=unsorted_naive,
        daily_df=unsorted_naive,
        weekly_df=weekly_naive,
        monthly_df=weekly_naive,
    )
    assert row["strategy_key"] == "gfs_standard"
    assert row["rsi_div_hourly"] == "NONE"
    assert row["bar_close_time_utc"].endswith("+00:00")


def test_sahil_5param_universal_div_annotation_preserves_zero_trade_change() -> None:
    from backend.tests.test_lookahead_invariance import _generate_synthetic_mtf_dataset

    exec_1h, daily_1d, _ = _generate_synthetic_mtf_dataset()
    rep = BacktestEngine().run(
        symbol="SYNTH",
        segment="CASH",
        exchange="NSE",
        strategy_key="sahil_5param",
        style=StyleProfile.SWING_CORE,
        trend_df=daily_1d,
        momentum_df=exec_1h,
        exec_df=exec_1h,
        initial_capital=1_000_000.0,
        lot_size=1,
        directions=("LONG",),
        run_mc=False,
        start_date=date(2024, 1, 1),
        sahil_params=SahilParams(),
        daily_df=daily_1d,
    )
    assert len(rep.list_of_trades) >= 2
    for tr in rep.list_of_trades:
        assert tr.divergence_suggestion in (
            "STRONG_CONFLUENCE_DUAL_TF",
            "CONFLUENCE_SINGLE_TF",
            "NEUTRAL",
            "CAUTION_OPPOSING_SINGLE_TF",
            "CAUTION_OPPOSING_DUAL_TF",
        )
        assert tr.divergence_note != ""


def test_audit23_01_sahil_5param_annotates_active_divergence_preserving_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.backtest import engine as eng_mod
    from backend.tests.test_lookahead_invariance import _generate_synthetic_mtf_dataset

    exec_1h, daily_1d, _ = _generate_synthetic_mtf_dataset()

    def _run_with_tag(tag: str) -> list[Any]:
        monkeypatch.setattr(
            eng_mod,
            "divergence_tags_by_bar",
            lambda df, **_kw: [tag] * len(df),
        )
        rep = BacktestEngine().run(
            symbol="SYNTH",
            segment="CASH",
            exchange="NSE",
            strategy_key="sahil_5param",
            style=StyleProfile.SWING_CORE,
            trend_df=daily_1d,
            momentum_df=exec_1h,
            exec_df=exec_1h,
            initial_capital=1_000_000.0,
            lot_size=1,
            directions=("LONG",),
            run_mc=False,
            start_date=date(2024, 1, 1),
            sahil_params=SahilParams(),
            daily_df=daily_1d,
        )
        return rep.list_of_trades

    neutral_trades = _run_with_tag("NONE")
    bull_trades = _run_with_tag("BULL_DIV")
    bear_trades = _run_with_tag("BEAR_DIV")

    assert len(neutral_trades) >= 2
    assert len(bull_trades) == len(neutral_trades)
    assert len(bear_trades) == len(neutral_trades)

    for t0, tb, tr in zip(neutral_trades, bull_trades, bear_trades, strict=True):
        # Trade entries, exits, and P&L stay bit-for-bit identical (V2.1 parity)
        assert tb.entry_time_utc == t0.entry_time_utc
        assert tb.exit_time_utc == t0.exit_time_utc
        assert tb.entry_price == t0.entry_price
        assert tb.initial_sl == t0.initial_sl
        assert tb.net_pnl == t0.net_pnl
        assert tr.entry_time_utc == t0.entry_time_utc
        assert tr.exit_time_utc == t0.exit_time_utc
        assert tr.net_pnl == t0.net_pnl

        # Annotations accurately reflect active divergence on sahil_5param
        assert tb.divergence_priority == 2
        assert tb.divergence_suggestion == "STRONG_CONFLUENCE_DUAL_TF"
        assert tb.rsi_div_daily == "BULL_DIV"
        assert tb.rsi_div_hourly == "BULL_DIV"
        assert tb.rsi_div_weekly == "NONE"

        assert tr.divergence_priority == -2
        assert tr.divergence_suggestion == "CAUTION_OPPOSING_DUAL_TF"
        assert tr.rsi_div_daily == "BEAR_DIV"
        assert tr.rsi_div_hourly == "BEAR_DIV"
        assert tr.rsi_div_weekly == "NONE"


def test_audit23_01_daily_exec_custom_uses_weekly_and_daily_div(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.backtest import engine as eng_mod
    from backend.tests.test_lookahead_invariance import _generate_synthetic_mtf_dataset

    exec_1h, daily_1d, _ = _generate_synthetic_mtf_dataset()
    # Reuse synthetic daily frame resampled cleanly to 1W (UTC)
    wk_df = (
        daily_1d.set_index(pd.to_datetime(daily_1d["bar_open_time"], utc=True))
        .resample("W-FRI")
        .agg(
            {
                "bar_open_time": "first",
                "bar_close_time": "last",
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
                "oi": "last",
                "is_closed": "all",
                "source": "first",
            }
        )
        .dropna()
        .reset_index(drop=True)
    )
    assert not exec_1h.empty
    monkeypatch.setattr(
        eng_mod,
        "divergence_tags_by_bar",
        lambda df, **_kw: ["BULL_DIV"] * len(df),
    )
    rep = BacktestEngine().run(
        symbol="SYNTH",
        segment="CASH",
        exchange="NSE",
        strategy_key="sahil_5param",
        style=StyleProfile.POSITIONAL,
        trend_df=wk_df,
        momentum_df=daily_1d,
        exec_df=daily_1d,
        initial_capital=1_000_000.0,
        lot_size=1,
        directions=("LONG",),
        run_mc=False,
        start_date=date(2024, 1, 1),
        sahil_params=SahilParams(),
        daily_df=daily_1d,
        weekly_df=wk_df,
    )
    for tr in rep.list_of_trades:
        assert tr.rsi_div_hourly == "NONE"
        assert tr.rsi_div_daily == "BULL_DIV"
        assert tr.rsi_div_weekly in ("BULL_DIV", "NONE")
        assert tr.divergence_priority >= 1
        assert tr.divergence_suggestion != "NEUTRAL"
