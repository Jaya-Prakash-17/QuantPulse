"""Unit tests for CA-adjusted historical F&O lot sizing and BacktestEngine wiring."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd

from backend.app.backtest.engine import BacktestEngine
from backend.app.strategy.sahil_5param import StrategySignalResult, StyleProfile
from backend.data.corporate_actions import CorporateActionRecord
from backend.data.historical_fno_lots import (
    SOURCE_EXACT_OPTIONS_CA_LOT,
    SOURCE_SEBI_REGIME_FALLBACK,
    HistoricalFnoLotResolver,
)


def _ca(
    symbol: str,
    ex_date: date,
    action_type: str,
    factor: float,
    source: str = "YFINANCE_SPLITS",
) -> CorporateActionRecord:
    return CorporateActionRecord(
        symbol=symbol,
        ex_date=ex_date,
        action_type=action_type,
        ratio_label=f"{factor}x",
        factor=factor,
        source=source,
        detected_at=datetime(2026, 12, 28, tzinfo=UTC),
    )


def _make_daily_bars(
    n: int = 85, start: date = date(2024, 9, 2), base: float = 100.0
) -> pd.DataFrame:
    rows: list[dict[str, object]] = []
    cur = start
    px = base
    bar_idx = 0
    while len(rows) < n:
        if cur.weekday() < 5:
            open_t = datetime(cur.year, cur.month, cur.day, 3, 45, tzinfo=UTC)
            close_t = datetime(cur.year, cur.month, cur.day, 10, 0, tzinfo=UTC)
            # Trigger pullback stop-outs around bar 46 and bar 70 so both trades close cleanly
            if bar_idx in (46, 70):
                op = px * 0.94
                hi = px * 0.96
                lo = px * 0.90
                cl = px * 0.91
                px = round(cl, 2)
            elif bar_idx == 50:
                px = base * 1.15
                op = px
                hi = px * 1.02
                lo = px * 0.99
                cl = px * 1.01
            else:
                op = px
                hi = px * 1.02
                lo = px * 0.99
                cl = px * 1.01
                px = round(px * 1.004, 2)
            rows.append(
                {
                    "bar_open_time": open_t,
                    "bar_close_time": close_t,
                    "open": round(op, 2),
                    "high": round(hi, 2),
                    "low": round(lo, 2),
                    "close": round(cl, 2),
                    "volume": 500_000,
                    "oi": 1_000_000,
                    "is_closed": True,
                    "source": "TEST",
                }
            )
            bar_idx += 1
        cur += timedelta(days=1)
    return pd.DataFrame(rows)


def test_pre_split_exact_options_lot_preserves_historical_notional() -> None:
    snap_dt = date(2025, 1, 10)
    raw_price = 5000.0
    raw_lot = 200
    split_factor = 5.0
    adj_price = raw_price / split_factor  # 1000.0

    resolver = HistoricalFnoLotResolver(
        options_lots_loader=lambda _sym: ((snap_dt.toordinal(),), (raw_lot,)),
        ca_records_loader=lambda: [_ca("FOO", date(2025, 6, 16), "SPLIT", split_factor)],
        current_lots_loader=lambda: {"FOO": 1000},
    )
    eff_lot, src = resolver.resolve_lot_on_date(
        "FOO", date(2025, 1, 15), adj_price, default_lot_size=1000
    )
    assert src == SOURCE_EXACT_OPTIONS_CA_LOT
    assert eff_lot == 1000
    assert eff_lot * adj_price == raw_lot * raw_price

    # Post-split date must NOT multiply by split factor again
    eff_post, src_post = resolver.resolve_lot_on_date(
        "FOO", date(2025, 6, 20), adj_price, default_lot_size=1000
    )
    # 2025-06-20 is > 45 days after 2025-01-10 -> falls back to current fno_lot_sizes (1000)
    assert src_post == SOURCE_SEBI_REGIME_FALLBACK
    assert eff_post == 1000

    # Same-day or <= 45 days post-split exact snapshot uses raw post-split lot directly
    post_snap = date(2025, 6, 16)
    resolver_post = HistoricalFnoLotResolver(
        options_lots_loader=lambda _sym: (
            (snap_dt.toordinal(), post_snap.toordinal()),
            (200, 1000),
        ),
        ca_records_loader=lambda: [_ca("FOO", date(2025, 6, 16), "SPLIT", split_factor)],
        current_lots_loader=lambda: {"FOO": 1000},
    )
    eff_same_day, src_same = resolver_post.resolve_lot_on_date("FOO", date(2025, 6, 20), adj_price)
    assert src_same == SOURCE_EXACT_OPTIONS_CA_LOT
    assert eff_same_day == 1000


def test_deduplicates_lagged_vendor_split_near_manual_override() -> None:
    snap_dt = date(2026, 12, 1)
    resolver = HistoricalFnoLotResolver(
        options_lots_loader=lambda _sym: ((snap_dt.toordinal(),), (25,)),
        ca_records_loader=lambda: [
            _ca("BOSCHLTD", date(2026, 12, 22), "SPLIT_BONUS", 20.0, source="MANUAL_OVERRIDE_CSV"),
            _ca("BOSCHLTD", date(2026, 12, 23), "SPLIT", 5.0, source="YFINANCE_SPLITS"),
        ],
        current_lots_loader=lambda: {"BOSCHLTD": 500},
    )
    eff_lot, src = resolver.resolve_lot_on_date("BOSCHLTD", date(2026, 12, 15), 1800.0)
    assert src == SOURCE_EXACT_OPTIONS_CA_LOT
    # Must be 25 * 20 = 500, NEVER 25 * 20 * 5 = 2500
    assert eff_lot == 500


def test_sebi_regime_notional_fallbacks_pre_2020_and_post_2024() -> None:
    resolver = HistoricalFnoLotResolver(
        options_lots_loader=lambda _sym: ((), ()),
        ca_records_loader=lambda: [],
        current_lots_loader=lambda: {"BAR": 750},
    )
    lot_2015_early, src1 = resolver.resolve_lot_on_date("BAR", date(2015, 6, 1), 1000.0)
    assert src1 == SOURCE_SEBI_REGIME_FALLBACK
    assert lot_2015_early == 200  # Rs 2L / 1000

    lot_2018, src2 = resolver.resolve_lot_on_date("BAR", date(2018, 5, 1), 1000.0)
    assert src2 == SOURCE_SEBI_REGIME_FALLBACK
    assert lot_2018 == 500  # Rs 5L / 1000

    lot_2024_post, src3 = resolver.resolve_lot_on_date("BAR", date(2024, 11, 15), 1000.0)
    assert src3 == SOURCE_SEBI_REGIME_FALLBACK
    assert lot_2024_post == 750  # current fno_lot_sizes

    resolver_no_curr = HistoricalFnoLotResolver(
        options_lots_loader=lambda _sym: ((), ()),
        ca_records_loader=lambda: [],
        current_lots_loader=lambda: {},
    )
    lot_15l, src4 = resolver_no_curr.resolve_lot_on_date("BAR", date(2025, 1, 15), 1000.0)
    assert src4 == SOURCE_SEBI_REGIME_FALLBACK
    assert lot_15l == 1500  # Rs 15L / 1000


def test_engine_historical_lot_mode_freezes_per_trade_lot_and_exact_accounting() -> None:
    df = _make_daily_bars(n=80, start=date(2024, 9, 2), base=100.0)
    eng = BacktestEngine()

    def _sig_at(idx: int) -> StrategySignalResult:
        row = df.iloc[idx]
        entry = round(float(row["open"]) + 0.05, 2)
        sl = round(entry * 0.96, 2)
        tp = round(entry * 1.08, 2)
        return StrategySignalResult(
            symbol="TESTLOT",
            segment="FNO",
            strategy_key="sahil_5param",
            style_profile=StyleProfile.POSITIONAL,
            direction="LONG",
            bar_state="CONFIRMED",
            is_confirmed_entry=True,
            status="SIGNAL_FIRED",
            rejection_reason=None,
            tf_score=10,
            adx_14=30.0,
            plus_di=28.0,
            minus_di=12.0,
            rsi_5=45.0,
            atr_value=1.5,
            obv_status="NEUTRAL",
            price_action_tag="ENGULFING",
            fib_zone="NONE",
            entry_price=entry,
            stop_loss=sl,
            lot1_target=tp,
            bar_close_time_utc=pd.Timestamp(df["bar_close_time"].iloc[idx - 1]),
            options_regime_alert=None,
            r2_trigger_tag="EMA_CROSS",
            r5_confluence_grade="A",
            confirm_status="SELF_CONFIRMED",
        )

    sigs = {35: _sig_at(36), 55: _sig_at(56)}

    # Static mode keeps default lot_size=250 on all trades
    rep_static = eng.run(
        symbol="TESTLOT",
        segment="FNO",
        strategy_key="sahil_5param",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        daily_df=df,
        initial_capital=10_000_000.0,
        lot_size=250,
        directions=("LONG",),
        precomputed_signals=sigs,
        run_mc=False,
        cash_fallback_on_oversized=False,
        historical_lot_mode="static",
    )
    assert rep_static.overview["diagnostic"]["lot_mode"] == "static"
    assert len(rep_static.list_of_trades) >= 1
    assert all(t.lot_size == 250 for t in rep_static.list_of_trades)
    assert all(t.lot_source == "STATIC_OVERRIDE" for t in rep_static.list_of_trades)

    # Historical mode resolves lot dynamically per entry date and freezes it through exit
    cutoff = pd.Timestamp(df["bar_close_time"].iloc[45]).date()
    calls: list[date] = []

    def _resolver(d: date, _px: float) -> tuple[int, str]:
        calls.append(d)
        if d <= cutoff:
            return (100, SOURCE_EXACT_OPTIONS_CA_LOT)
        return (400, SOURCE_SEBI_REGIME_FALLBACK)

    rep_hist = eng.run(
        symbol="TESTLOT",
        segment="FNO",
        strategy_key="sahil_5param",
        style=StyleProfile.POSITIONAL,
        trend_df=df,
        momentum_df=df,
        exec_df=df,
        daily_df=df,
        initial_capital=10_000_000.0,
        lot_size=250,
        directions=("LONG",),
        precomputed_signals=sigs,
        run_mc=False,
        cash_fallback_on_oversized=False,
        historical_lot_mode="historical",
        lot_size_resolver=_resolver,
    )
    diag = rep_hist.overview["diagnostic"]
    assert diag["lot_mode"] == "historical"
    assert len(calls) >= 1
    assert len(rep_hist.list_of_trades) == 2
    assert {t.lot_size for t in rep_hist.list_of_trades} == {100, 400}
    assert diag["exact_hist_lot_trades"] == 1
    assert diag["sebi_fallback_lot_trades"] == 1
    assert diag["exact_hist_lot_trades"] + diag["sebi_fallback_lot_trades"] == len(
        rep_hist.list_of_trades
    )
    for tr in rep_hist.list_of_trades:
        assert abs((tr.gross_pnl - tr.total_charges) - tr.net_pnl) < 0.01
        assert tr.total_qty % tr.lot_size == 0
        if tr.lot_source == SOURCE_EXACT_OPTIONS_CA_LOT:
            assert tr.lot_size == 100
        elif tr.lot_source == SOURCE_SEBI_REGIME_FALLBACK:
            assert tr.lot_size == 400
