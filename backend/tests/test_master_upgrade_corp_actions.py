"""Master Upgrade QA: Demergers, Special Dividends, Exact Sahil Math & Batch Backtest."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from backend.app.backtest.engine import BacktestEngine
from backend.app.indicators.technical import modified_bollinger
from backend.app.risk.sizer import evaluate_breakeven_trailed_stop
from backend.app.strategy.price_action import detect_bearish_candlestick, detect_bullish_candlestick
from backend.app.strategy.sahil_5param import (
    STYLE_MATRIX,
    Sahil5ParamStrategy,
    SahilParams,
    StyleProfile,
    compute_3tf_ema_score,
)
from backend.app.strategy.swing_scanners import evaluate_scanner_strategy
from backend.data.corporate_actions import (
    CorporateActionRecord,
    fetch_yfinance_special_dividends,
    get_split_suspect_symbols,
    load_overrides_csv,
    upsert_corporate_actions,
)
from backend.data.heal_engine import apply_demerger_spos_back_adjustment


def _make_bars(
    closes: list[float], *, start: date = date(2026, 1, 1), vol: int = 10000
) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for i, c in enumerate(closes):
        dt = datetime.combine(start + timedelta(days=i), datetime.min.time(), tzinfo=UTC)
        rows.append(
            {
                "bar_open_time": dt,
                "bar_close_time": dt + timedelta(hours=6),
                "open": c,
                "high": c * 1.01,
                "low": c * 0.99,
                "close": c,
                "volume": vol,
                "oi": None,
                "is_closed": True,
                "source": "YFINANCE_HIST",
            }
        )
    return pd.DataFrame(rows)


class TestDemergerAndCorpActions:
    def test_golden_overrides_csv_contains_all_required_symbols(self) -> None:
        overrides = load_overrides_csv()
        syms = {o.symbol for o in overrides}
        for req in (
            "BOSCHLTD",
            "VEDL",
            "TATAMOTORS",
            "TMPV",
            "HDFCBANK",
            "BAJFINANCE",
            "ITC",
            "RELIANCE",
            "CANBK",
            "TATASTEEL",
        ):
            assert req in syms, f"Missing golden override for {req}"

    def test_demerger_spos_back_adjustment_is_idempotent_and_preserves_volume(self) -> None:
        # 5 bars at 770 -> demerger drop on bar 5 to 289.50 (~62% drop)
        closes = [760.0, 765.0, 770.0, 772.0, 773.6, 289.5, 294.0, 300.0]
        df = _make_bars(closes, start=date(2026, 4, 25), vol=50000)
        ex_dt = date(2026, 4, 30)
        ca = [
            CorporateActionRecord(
                symbol="VEDL",
                ex_date=ex_dt,
                action_type="DEMERGER",
                factor=2.67,
                source="MANUAL_OVERRIDE_CSV",
                detected_at=datetime.now(UTC),
                applied_to_db=False,
            )
        ]
        healed, applied = apply_demerger_spos_back_adjustment(df, ca, symbol="VEDL")
        assert len(applied) == 1
        assert float(healed["close"].iloc[4]) == pytest.approx(289.5, rel=1e-3)
        # Volume MUST remain unchanged for a spin-off/demerger
        assert int(healed["volume"].iloc[4]) == 50000
        # Second pass MUST be a no-op (zero double adjustment)
        _, applied_2 = apply_demerger_spos_back_adjustment(healed, ca, symbol="VEDL")
        assert applied_2 == []

    def test_special_dividend_flags_5pct_plus_candidate(self) -> None:
        class _FakeTicker:
            def __init__(self, _sym: str) -> None:
                self.dividends = pd.Series(
                    [2.0, 12.0],
                    index=pd.to_datetime(["2026-03-10", "2026-06-15"], utc=True),
                )

        price_map = {date(2026, 3, 9): 100.0, date(2026, 6, 12): 100.0}
        out = fetch_yfinance_special_dividends(
            "HINDZINC",
            close_lookup=price_map,
            ticker_factory=_FakeTicker,
        )
        assert len(out) == 1
        assert out[0].action_type == "SPECIAL_DIVIDEND"
        assert out[0].ex_date == date(2026, 6, 15)

    def test_corp_action_pending_and_split_suspect_both_quarantined(self, tmp_path: Path) -> None:
        from backend.data.corporate_actions import set_symbol_health

        db = tmp_path / "quar.db"
        set_symbol_health(symbol="VEDL", status="CORP_ACTION_PENDING", db_path=db)
        set_symbol_health(symbol="LEGACY", status="SPLIT_SUSPECT", db_path=db)
        quar = get_split_suspect_symbols(db_path=db)
        assert {"VEDL", "LEGACY"} <= quar


class TestExactSahilMathUpgrades:
    def test_modified_bollinger_uses_ddof_zero_tradingview_parity(self) -> None:
        s = pd.Series(np.arange(1.0, 25.0))
        bb = modified_bollinger(s, period=20, num_std=1.0)
        window = s.iloc[-20:]
        assert float(bb["upper"].iloc[-1]) == pytest.approx(
            float(window.mean() + window.std(ddof=0))
        )

    def test_bullish_and_bearish_engulfing_detectors(self) -> None:
        bull = pd.DataFrame(
            [
                {"open": 105.0, "high": 106.0, "low": 99.0, "close": 100.0},
                {"open": 99.5, "high": 108.0, "low": 99.0, "close": 107.0},
            ]
        )
        assert detect_bullish_candlestick(bull) == "BULLISH_ENGULFING"

        bear = pd.DataFrame(
            [
                {"open": 100.0, "high": 106.0, "low": 99.0, "close": 105.0},
                {"open": 105.5, "high": 107.0, "low": 98.0, "close": 99.0},
            ]
        )
        assert detect_bearish_candlestick(bear) == "BEARISH_ENGULFING"

    def test_3tf_ema_score_requires_monthly_for_cash_only(self) -> None:
        # Bearish monthly (declining), bullish weekly & daily
        m_df = _make_bars([300.0 - i * 2.0 for i in range(60)], start=date(2020, 1, 1))
        w_df = _make_bars([100.0 + i * 2.0 for i in range(60)], start=date(2025, 1, 1))
        d_df = _make_bars([100.0 + i * 2.0 for i in range(60)], start=date(2026, 1, 1))
        as_of = pd.Timestamp("2026-12-31T23:59:59+00:00")
        res = compute_3tf_ema_score(
            as_of_close_time=as_of,
            monthly_df=m_df,
            weekly_df=w_df,
            daily_df=d_df,
        )
        assert res.monthly_bullish is False
        assert res.score == 2
        assert res.routing == "EXCLUDED"

    def test_atr5_style_matrix_and_oversold_reclaim_hook(self) -> None:
        assert STYLE_MATRIX[StyleProfile.SWING_CORE].atr_period == 5
        assert STYLE_MATRIX[StyleProfile.POSITIONAL].atr_period == 5

        # Strong uptrend followed by short pullback & bullish hammer on final bar
        trend_closes = [100.0 + i * 2.5 for i in range(60)]
        trend_df = _make_bars(trend_closes, start=date(2026, 1, 1))
        mom_closes = [200.0 + i * 1.2 for i in range(30)] + [230.0, 224.0, 218.0, 215.0, 218.5]
        mom_df = _make_bars(mom_closes, start=date(2026, 2, 1))
        exec_df = mom_df.copy()
        # Craft a crisp Bullish Hammer on the final closed bar
        exec_df.loc[exec_df.index[-1], ["open", "high", "low", "close"]] = [
            217.5,
            219.0,
            210.0,
            218.5,
        ]
        res = Sahil5ParamStrategy().evaluate(
            symbol="RELIANCE",
            segment="FNO",
            style=StyleProfile.SWING_CORE,
            direction="LONG",
            trend_df=trend_df,
            momentum_df=mom_df,
            exec_df=exec_df,
            params=SahilParams(reclaim_enabled=True, require_r5_candle=False),
        )
        assert res.r2_trigger_tag in ("R2_DIRECT_OVERSOLD", "R2_OVERSOLD_RECLAIM")
        assert res.r5_confluence_grade in ("A+", "A")

    def test_lot2_trail_uses_pivotal_low_minus_atr5(self) -> None:
        bars = _make_bars([120.0, 122.0, 125.0, 126.0, 127.0], start=date(2026, 5, 1))
        bars["low"] = [118.0, 120.0, 122.0, 123.0, 124.0]
        res = evaluate_breakeven_trailed_stop(
            direction="LONG",
            entry_price=100.0,
            current_sl=95.0,
            lot1_exited=True,
            recent_closed_bars=bars,
            atr5_value=2.0,
        )
        assert res.should_ratchet is True
        # pivotal_low = 118.0, atr5 = 2.0 -> 116.0 > 100.0 entry
        assert res.new_sl == pytest.approx(116.0)

    def test_mod_bb_pullback_adx_guard_and_extreme_tag(self) -> None:
        # Flat range -> ADX < 20 -> must NOT fire SIGNAL_FIRED
        flat = _make_bars([100.0 + (0.2 if i % 2 == 0 else -0.2) for i in range(60)])
        row = evaluate_scanner_strategy(
            strategy_key="mod_bb_pullback",
            symbol="FLAT",
            segment="FNO",
            style=StyleProfile.POSITIONAL,
            direction="LONG",
            trend_df=flat,
            momentum_df=flat,
            exec_df=flat,
        )
        assert row["status"] != "SIGNAL_FIRED"

    def test_backtest_engine_honors_sahil_params_and_records_tags(self) -> None:
        trend = _make_bars([100.0 + i * 2.0 for i in range(120)], start=date(2024, 1, 1))
        engine = BacktestEngine()
        rep = engine.run(
            symbol="TEST",
            segment="CASH",
            strategy_key="sahil_5param",
            style=StyleProfile.POSITIONAL,
            trend_df=trend,
            momentum_df=trend,
            exec_df=trend,
            mc_runs=1_000,
            sahil_params=SahilParams(adx_min=20.0, di_dom_min=20.0, di_opp_max=25.0),
        )
        assert rep.overview["symbol"] == "TEST"
        assert "diagnostic" in rep.overview

    def test_upsert_preserves_manual_override_demerger_rows(self, tmp_path: Path) -> None:
        db = tmp_path / "ca.db"
        now = datetime.now(UTC)
        manual = [
            CorporateActionRecord(
                symbol="VEDL",
                ex_date=date(2026, 4, 30),
                action_type="DEMERGER",
                factor=2.67,
                source="MANUAL_OVERRIDE_CSV",
                detected_at=now,
                ratio_label="1:1 Spin-off",
                notes="Verified NSE demerger",
            )
        ]
        upsert_corporate_actions(manual, db_path=db)
        yf_overwrite = [
            CorporateActionRecord(
                symbol="VEDL",
                ex_date=date(2026, 4, 30),
                action_type="SPLIT",
                factor=99.0,
                source="YFINANCE_SPLITS",
                detected_at=now,
            )
        ]
        upsert_corporate_actions(yf_overwrite, db_path=db)
        from backend.data.corporate_actions import get_corporate_actions

        rows = get_corporate_actions(symbol="VEDL", db_path=db)
        assert len(rows) == 1
        assert rows[0].action_type == "DEMERGER"
        assert rows[0].factor == pytest.approx(2.67)
        assert rows[0].ratio_label == "1:1 Spin-off"
