"""Phase 3 gate tests: Wilder indicators, zero look-ahead MTF, and Sahil 5-Param (Long+Short)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from backend.app.indicators.technical import (
    adx_dmi,
    atr,
    cci,
    check_obv_divergence,
    ema,
    modified_bollinger,
    obv,
    round_to_tick,
    rsi,
    sma,
    stoch_rsi,
    stochastic_k,
)
from backend.app.strategy.mtf import align_htf_to_exec, filter_closed_htf_bars
from backend.app.strategy.price_action import evaluate_price_action
from backend.app.strategy.sahil_5param import (
    STRATEGY_REGISTRY,
    Sahil5ParamStrategy,
    StyleProfile,
    compute_3tf_ema_score,
)


def _make_ohlcv(
    closes: list[float],
    *,
    start: datetime | None = None,
    step_minutes: int = 60,
    spread: float = 2.0,
    volumes: list[int | None] | None = None,
    closed_flags: list[bool] | None = None,
) -> pd.DataFrame:
    base = start or datetime(2026, 10, 1, 3, 45, tzinfo=UTC)
    rows = []
    for idx, c in enumerate(closes):
        open_t = pd.Timestamp(base) + pd.Timedelta(minutes=idx * step_minutes)
        close_t = open_t + pd.Timedelta(minutes=step_minutes)
        prev_c = closes[idx - 1] if idx > 0 else c - 0.5
        o = prev_c
        hi = max(o, c) + spread * 0.5
        lo = min(o, c) - spread * 0.5
        vol = volumes[idx] if volumes is not None else 10_000 + idx * 100
        is_c = closed_flags[idx] if closed_flags is not None else True
        rows.append(
            {
                "bar_open_time": open_t,
                "bar_close_time": close_t,
                "open": float(o),
                "high": float(hi),
                "low": float(lo),
                "close": float(c),
                "volume": vol,
                "oi": 50_000,
                "is_closed": is_c,
                "source": "GROWW_HIST" if is_c else "GROWW_LTP_AGG",
            }
        )
    return pd.DataFrame(rows)


class TestDeterministicIndicators:
    """STRAT-001: Wilder smoothing, warm-up rules, and zero-denominator guards."""

    def test_adx_warmup_and_uptrend_direction(self) -> None:
        closes = [100.0 + i * 1.5 for i in range(40)]
        df = _make_ohlcv(closes, spread=2.0)
        res = adx_dmi(df, 14)

        # Minimum 28 warm-up bars: first 27 bars must be NaN
        assert res["adx"].iloc[:27].isna().all()
        assert np.isfinite(res["adx"].iloc[-1])
        assert res["adx"].iloc[-1] > 25.0
        assert res["plus_di"].iloc[-1] > res["minus_di"].iloc[-1]

    def test_adx_zero_denominator_returns_nan(self) -> None:
        df = pd.DataFrame(
            {
                "high": [100.0] * 35,
                "low": [100.0] * 35,
                "close": [100.0] * 35,
            }
        )
        res = adx_dmi(df, 14)
        assert res["adx"].isna().all()
        assert res["plus_di"].isna().all()
        assert res["minus_di"].isna().all()

    def test_rsi_edge_cases(self) -> None:
        up = pd.Series([100.0 + i for i in range(15)])
        down = pd.Series([100.0 - i for i in range(15)])
        flat = pd.Series([100.0] * 15)

        assert rsi(up, 5).iloc[-1] == pytest.approx(100.0)
        assert rsi(down, 5).iloc[-1] == pytest.approx(0.0)
        assert rsi(flat, 5).iloc[-1] == pytest.approx(50.0)

    def test_stochastic_and_stoch_rsi_flat_guard(self) -> None:
        flat_df = pd.DataFrame(
            {"high": [50.0] * 15, "low": [50.0] * 15, "close": [50.0] * 15}
        )
        assert stochastic_k(flat_df, 5).iloc[-1] == pytest.approx(50.0)
        assert stoch_rsi(flat_df["close"], 5, 5).iloc[-1] == pytest.approx(50.0)
        assert cci(flat_df, 10).iloc[-1] == pytest.approx(0.0)

    def test_ema_sma_modified_bb_atr_and_tick_rounding(self) -> None:
        s = pd.Series([float(i) for i in range(1, 61)])
        assert sma(s, 20).iloc[18] != sma(s, 20).iloc[18]  # NaN before 20
        assert sma(s, 20).iloc[19] == pytest.approx(10.5)
        assert ema(s, 20).iloc[19] == pytest.approx(10.5)  # Initialized on SMA
        assert ema(s, 50).iloc[49] == pytest.approx(25.5)

        bb = modified_bollinger(s, period=20, num_std=1.0)
        assert bb["upper"].iloc[-1] > bb["mid"].iloc[-1] > bb["lower"].iloc[-1]

        df = _make_ohlcv([100.0 + i for i in range(20)], spread=2.0)
        assert np.isfinite(atr(df, 14).iloc[-1])
        assert round_to_tick(100.03, 0.05) == pytest.approx(100.05)
        assert round_to_tick(100.02, 0.05) == pytest.approx(100.00)

    def test_obv_ignores_provisional_and_null_volume(self) -> None:
        df = _make_ohlcv(
            [100.0, 102.0, 101.0, 103.0],
            volumes=[1000, 2000, 1500, None],
            closed_flags=[True, True, True, False],
        )
        res = obv(df, closed_only=True)
        assert res.iloc[0] == pytest.approx(0.0)
        assert res.iloc[1] == pytest.approx(2000.0)
        assert res.iloc[2] == pytest.approx(500.0)
        assert np.isnan(res.iloc[3])  # Provisional bar MUST remain NaN


class TestCausalMTFAlignment:
    """STRAT-002 / AGENT-012: Zero look-ahead in higher-timeframe alignment."""

    def test_htf_excludes_bars_closing_after_exec_bar(self) -> None:
        t_exec = pd.Timestamp(datetime(2026, 11, 2, 10, 0, tzinfo=UTC))
        htf_df = _make_ohlcv(
            [100.0, 105.0, 999.0],
            start=datetime(2026, 11, 2, 8, 0, tzinfo=UTC),
            step_minutes=60,
        )
        # Bar 0 closes 09:00, Bar 1 closes 10:00, Bar 2 closes 11:00 (future!)
        filtered = filter_closed_htf_bars(htf_df, as_of_close_time=t_exec)
        assert len(filtered) == 2
        assert filtered["close"].iloc[-1] == pytest.approx(105.0)

        exec_df = _make_ohlcv(
            [104.0, 105.0],
            start=datetime(2026, 11, 2, 9, 0, tzinfo=UTC),
            step_minutes=30,
        )
        merged = align_htf_to_exec(exec_df, htf_df, htf_columns=["close"], prefix="htf_")
        # Both exec bars close <= 10:00 -> neither may see Bar 2 (999.0 at 11:00)
        assert not bool((merged["htf_close"] == 999.0).any())
        assert merged["htf_close"].iloc[0] == pytest.approx(100.0)  # At 09:30 -> sees 09:00
        assert merged["htf_close"].iloc[1] == pytest.approx(105.0)  # At 10:00 -> sees 10:00


class TestPriceActionTriggers:
    """DEC-05 / STRAT-003 Rank #5 deterministic triggers."""

    def test_bullish_hammer_and_bearish_shooting_star(self) -> None:
        base = datetime(2026, 10, 1, 3, 45, tzinfo=UTC)
        # Bullish Hammer after swing high
        hammer_df = pd.DataFrame(
            [
                {
                    "bar_open_time": pd.Timestamp(base),
                    "bar_close_time": pd.Timestamp(base + timedelta(hours=1)),
                    "open": 100.0,
                    "high": 120.0,
                    "low": 98.0,
                    "close": 115.0,
                    "volume": 1000,
                    "is_closed": True,
                },
                {
                    "bar_open_time": pd.Timestamp(base + timedelta(hours=1)),
                    "bar_close_time": pd.Timestamp(base + timedelta(hours=2)),
                    "open": 115.0,
                    "high": 116.0,
                    "low": 108.0,
                    "close": 113.0,
                    "volume": 1000,
                    "is_closed": True,
                },
                {
                    "bar_open_time": pd.Timestamp(base + timedelta(hours=2)),
                    "bar_close_time": pd.Timestamp(base + timedelta(hours=3)),
                    "open": 113.0,
                    "high": 115.0,
                    "low": 112.0,
                    "close": 112.5,
                    "volume": 1000,
                    "is_closed": True,
                },
                {
                    "bar_open_time": pd.Timestamp(base + timedelta(hours=3)),
                    "bar_close_time": pd.Timestamp(base + timedelta(hours=4)),
                    "open": 112.5,
                    "high": 113.0,
                    "low": 110.0,
                    "close": 112.0,
                    "volume": 1000,
                    "is_closed": True,
                },
                {
                    "bar_open_time": pd.Timestamp(base + timedelta(hours=4)),
                    "bar_close_time": pd.Timestamp(base + timedelta(hours=5)),
                    "open": 112.0,
                    "high": 114.0,
                    "low": 105.0,
                    "close": 113.5,  # small upper wick, lower wick 7.0 >= 2 * 1.5
                    "volume": 1200,
                    "is_closed": True,
                },
            ]
        )
        pa_long = evaluate_price_action(hammer_df, direction="LONG")
        assert pa_long.triggered is True
        assert pa_long.tag == "HAMMER"
        assert pa_long.fib_zone == "STRONG_FIB_38"

        # Bearish Shooting Star
        star_df = hammer_df.copy()
        star_df.iloc[-1, star_df.columns.get_loc("open")] = 107.0
        star_df.iloc[-1, star_df.columns.get_loc("high")] = 116.0
        star_df.iloc[-1, star_df.columns.get_loc("low")] = 105.0
        star_df.iloc[-1, star_df.columns.get_loc("close")] = 105.5
        pa_short = evaluate_price_action(star_df, direction="SHORT")
        assert pa_short.triggered is True
        assert pa_short.tag == "SHOOTING_STAR"


def _build_golden_fixture(direction: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Create aligned Daily (Trend), 1H (Momentum), and 1H (Exec) golden fixtures."""
    base = datetime(2026, 9, 1, 3, 45, tzinfo=UTC)
    if direction == "LONG":
        # Trend: realistic 3-up / 2-down staircase so 25 < ADX < 75 and +DI > -DI
        trend_closes = [100.0]
        for i in range(1, 45):
            step = -2.2 if i % 5 in (3, 4) else 3.0
            trend_closes.append(trend_closes[-1] + step)
        trend_df = _make_ohlcv(trend_closes, start=base, step_minutes=1440, spread=1.5)

        # Momentum + Exec: uptrend followed by crisp pullback (RSI(5) < 30) and Hammer close
        mom_closes = [150.0 + i * 0.5 for i in range(25)] + [161.0, 158.0, 154.0, 150.0, 146.5]
        mom_vols = [10_000 + i * 300 for i in range(len(mom_closes))]
        exec_df = _make_ohlcv(
            mom_closes,
            start=base + timedelta(days=30),
            step_minutes=60,
            spread=2.0,
            volumes=mom_vols,
        )
        # Shape final candle into a clear Bullish Hammer while preserving close < prior low
        idx = exec_df.index[-1]
        exec_df.loc[idx, "open"] = 146.0
        exec_df.loc[idx, "high"] = 147.0
        exec_df.loc[idx, "low"] = 138.0
        exec_df.loc[idx, "close"] = 146.5
        return trend_df, exec_df, exec_df

    # SHORT fixture: realistic 3-down / 2-up staircase so 25 < ADX < 75 and -DI > +DI
    trend_closes = [200.0]
    for i in range(1, 45):
        step = 2.2 if i % 5 in (3, 4) else -3.0
        trend_closes.append(trend_closes[-1] + step)
    trend_df = _make_ohlcv(trend_closes, start=base, step_minutes=1440, spread=1.5)

    # Momentum + Exec: downtrend followed by throwback rally (RSI(5) > 70) + Shooting Star
    mom_closes = [140.0 - i * 0.5 for i in range(25)] + [129.0, 132.0, 136.0, 140.0, 143.5]
    mom_vols = [10_000 + i * 300 for i in range(len(mom_closes))]
    exec_df = _make_ohlcv(
        mom_closes,
        start=base + timedelta(days=30),
        step_minutes=60,
        spread=2.0,
        volumes=mom_vols,
    )
    idx = exec_df.index[-1]
    exec_df.loc[idx, "open"] = 144.0
    exec_df.loc[idx, "high"] = 152.0
    exec_df.loc[idx, "low"] = 143.0
    exec_df.loc[idx, "close"] = 143.5
    return trend_df, exec_df, exec_df


class TestSahil5ParamStrategy:
    """STRAT-002 to STRAT-007: Golden Long/Short, OBV reject, provisional, zero look-ahead."""

    def test_golden_long_signal_and_zero_lookahead(self) -> None:
        strategy = STRATEGY_REGISTRY["sahil_5param"]
        assert isinstance(strategy, Sahil5ParamStrategy)
        trend_df, mom_df, exec_df = _build_golden_fixture("LONG")

        res = strategy.evaluate(
            symbol="RELIANCE",
            segment="CASH",
            style=StyleProfile.SWING_CORE,
            direction="LONG",
            trend_df=trend_df,
            momentum_df=mom_df,
            exec_df=exec_df,
            tick_size=0.05,
        )
        assert res.status == "SIGNAL_FIRED"
        assert res.is_confirmed_entry is True
        assert res.bar_state == "CONFIRMED"
        assert res.price_action_tag == "HAMMER"
        assert res.entry_price is not None and res.stop_loss is not None
        assert res.entry_price > res.stop_loss
        assert res.adx_14 is not None and res.adx_14 > 25.0
        assert res.rsi_5 is not None and res.rsi_5 < 30.0

        # Mutate future Trend bars AFTER exec_df's last close -> result must be identical
        future_row = trend_df.iloc[[-1]].copy()
        future_row["bar_open_time"] = exec_df["bar_close_time"].iloc[-1] + pd.Timedelta(hours=1)
        future_row["bar_close_time"] = exec_df["bar_close_time"].iloc[-1] + pd.Timedelta(days=1)
        future_row["close"] = 1.0  # Crash in the future!
        future_row["high"] = 2.0
        future_row["low"] = 0.5
        trend_with_future = pd.concat([trend_df, future_row], ignore_index=True)

        res_future = strategy.evaluate(
            symbol="RELIANCE",
            segment="CASH",
            style=StyleProfile.SWING_CORE,
            direction="LONG",
            trend_df=trend_with_future,
            momentum_df=mom_df,
            exec_df=exec_df,
            tick_size=0.05,
        )
        assert res_future == res

    def test_golden_short_signal_symmetric_formulas(self) -> None:
        strategy = Sahil5ParamStrategy()
        trend_df, mom_df, exec_df = _build_golden_fixture("SHORT")

        res = strategy.evaluate(
            symbol="NIFTY26NOVFUT",
            segment="FNO",
            style=StyleProfile.SWING_CORE,
            direction="SHORT",
            trend_df=trend_df,
            momentum_df=mom_df,
            exec_df=exec_df,
            tick_size=0.05,
        )
        assert res.status == "SIGNAL_FIRED"
        assert res.is_confirmed_entry is True
        assert res.price_action_tag == "SHOOTING_STAR"
        assert res.entry_price is not None and res.stop_loss is not None
        assert res.entry_price < res.stop_loss  # Short: Sell Stop below Low, SL above High
        assert res.rsi_5 is not None and res.rsi_5 > 70.0

    def test_obv_divergence_rejects_long_and_short(self) -> None:
        # LONG divergence: Price HH while OBV LH
        long_closes = (
            [100.0 + i for i in range(15)]
            + [114.0 - i * 0.5 for i in range(5)]
            + [112.0 + i * 0.8 for i in range(15)]
        )
        long_vols = [50_000] * 15 + [5_000] * 5 + [1_000] * 15
        # Make the second leg dip and rally with tiny up volume vs big down bars
        long_df = _make_ohlcv(long_closes, volumes=long_vols)
        # Force big down bar volume in recent half so OBV peaks lower than prior half
        long_df.loc[20:25, "close"] = [108.0, 107.0, 106.0, 105.0, 106.0, 107.0]
        long_df.loc[20:24, "volume"] = 80_000
        long_df.loc[34, "high"] = 126.0  # Higher high than prior peak
        ok_long, status_long = check_obv_divergence(long_df, direction="LONG")
        assert ok_long is False
        assert status_long == "REJECT_BEARISH_DIV"

        # SHORT divergence: Price LL while OBV HL
        short_closes = (
            [150.0 - i for i in range(15)]
            + [136.0 + i * 0.5 for i in range(5)]
            + [138.0 - i * 0.8 for i in range(15)]
        )
        short_vols = [50_000] * 15 + [5_000] * 5 + [1_000] * 15
        short_df = _make_ohlcv(short_closes, volumes=short_vols)
        short_df.loc[20:25, "close"] = [142.0, 143.0, 144.0, 145.0, 144.0, 143.0]
        short_df.loc[20:24, "volume"] = 80_000
        short_df.loc[34, "low"] = 120.0  # Lower low than prior trough
        ok_short, status_short = check_obv_divergence(short_df, direction="SHORT")
        assert ok_short is False
        assert status_short == "REJECT_BULLISH_DIV"

    def test_provisional_bar_never_fires_confirmed_entry(self) -> None:
        strategy = Sahil5ParamStrategy()
        trend_df, mom_df, exec_df = _build_golden_fixture("LONG")
        exec_df.loc[exec_df.index[-1], "is_closed"] = False
        exec_df.loc[exec_df.index[-1], "volume"] = None

        res = strategy.evaluate(
            symbol="RELIANCE",
            segment="CASH",
            style=StyleProfile.SWING_CORE,
            direction="LONG",
            trend_df=trend_df,
            momentum_df=mom_df,
            exec_df=exec_df,
        )
        assert res.bar_state == "PROVISIONAL"
        assert res.is_confirmed_entry is False
        assert res.status == "PROVISIONAL_WAIT"
        assert res.obv_status == "PENDING_CLOSE"

    def test_day_trading_options_regime_alert_only(self) -> None:
        strategy = Sahil5ParamStrategy()
        trend_df, mom_df, exec_df = _build_golden_fixture("LONG")
        res = strategy.evaluate(
            symbol="NIFTY",
            segment="FNO",
            style=StyleProfile.DAY_TRADING,
            direction="LONG",
            trend_df=trend_df,
            momentum_df=mom_df,
            exec_df=exec_df,
        )
        assert res.is_confirmed_entry is False
        assert res.status == "WATCHING"
        assert res.options_regime_alert is not None
        assert "Regime Alert Only" in res.options_regime_alert.banner_text

    def test_3tf_ema_scoring_matrix(self) -> None:
        as_of = pd.Timestamp(datetime(2026, 11, 20, 10, 0, tzinfo=UTC))
        bull = _make_ohlcv(
            [100.0 + i for i in range(60)],
            start=datetime(2026, 1, 1, 3, 45, tzinfo=UTC),
            step_minutes=1440,
        )
        bear = _make_ohlcv(
            [200.0 - i for i in range(60)],
            start=datetime(2026, 1, 1, 3, 45, tzinfo=UTC),
            step_minutes=1440,
        )

        s3 = compute_3tf_ema_score(
            as_of_close_time=as_of, monthly_df=bull, weekly_df=bull, daily_df=bull
        )
        assert s3.score == 3
        assert s3.routing == "FNO_AND_CASH"

        s1 = compute_3tf_ema_score(
            as_of_close_time=as_of, monthly_df=bull, weekly_df=bear, daily_df=bear
        )
        assert s1.score == 1
        assert s1.routing == "CASH_ONLY"

        s0 = compute_3tf_ema_score(
            as_of_close_time=as_of, monthly_df=bear, weekly_df=bear, daily_df=bear
        )
        assert s0.score == 0
        assert s0.routing == "EXCLUDED"

    def test_adx_precedence_and_style_scope_guards(self) -> None:
        strategy = Sahil5ParamStrategy()
        trend_df, mom_df, exec_df = _build_golden_fixture("LONG")

        # ADX > 75 exhaustion on monotonic straight trend
        exhaust_trend = _make_ohlcv(
            [100.0 + i * 2.0 for i in range(35)],
            start=datetime(2026, 9, 1, 3, 45, tzinfo=UTC),
            step_minutes=1440,
        )
        res_ex = strategy.evaluate(
            symbol="RELIANCE",
            segment="CASH",
            style=StyleProfile.SWING_CORE,
            direction="LONG",
            trend_df=exhaust_trend,
            momentum_df=mom_df,
            exec_df=exec_df,
        )
        assert res_ex.status == "REJECTED"
        assert res_ex.rejection_reason == "ADX_ABOVE_75_EXHAUSTION"

        # ADX < 20 ranging market -> rejected
        choppy = [100.0 + (3.0 if i % 4 in (1, 2) else -3.0) for i in range(45)]
        range_trend = _make_ohlcv(
            choppy,
            start=datetime(2026, 9, 1, 3, 45, tzinfo=UTC),
            step_minutes=1440,
            spread=2.0,
        )
        res_rng = strategy.evaluate(
            symbol="RELIANCE",
            segment="CASH",
            style=StyleProfile.SWING_CORE,
            direction="LONG",
            trend_df=range_trend,
            momentum_df=mom_df,
            exec_df=exec_df,
        )
        assert res_rng.status == "REJECTED"
        assert res_rng.rejection_reason == "ADX_BELOW_20_NO_TREND"

        # TREND_INVEST enforces Cash-only in V1
        res_scope = strategy.evaluate(
            symbol="NIFTY26NOVFUT",
            segment="FNO",
            style=StyleProfile.TREND_INVEST,
            direction="LONG",
            trend_df=trend_df,
            momentum_df=mom_df,
            exec_df=exec_df,
        )
        assert res_scope.status == "REJECTED"
        assert res_scope.rejection_reason == "TREND_INVEST_CASH_ONLY_IN_V1"
