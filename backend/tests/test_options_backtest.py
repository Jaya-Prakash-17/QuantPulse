"""Unit & regression tests for QuantPulse V2.9 Positional Options Backtest Engine."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.backtest.engine import BacktestReport, SimulatedBacktestTrade
from backend.app.backtest.exporter import export_single_backtest
from backend.app.backtest.metrics import compute_split_performance
from backend.app.backtest.monte_carlo import run_monte_carlo
from backend.app.backtest.options_backtest import (
    OptionsBacktestConfig,
    assert_positional_1d_allowed,
    run_options_backtest,
)
from backend.app.main import create_app
from backend.app.storage import options_store as os_mod
from backend.app.strategy import options_suggester as sug
from backend.app.strategy.sahil_5param import StyleProfile


def _make_underlying_report(
    trades: list[SimulatedBacktestTrade],
    *,
    symbol: str = "RELIANCE",
    initial_capital: float = 1_000_000.0,
) -> BacktestReport:
    return BacktestReport(
        overview={
            "symbol": symbol,
            "segment": "FNO",
            "style_profile": "positional",
            "exec_tf": "1D",
            "initial_capital": initial_capital,
            "final_equity": initial_capital,
            "net_profit": 0.0,
            "net_profit_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "total_trades": len(trades),
            "win_rate_pct": 0.0,
            "profit_factor": None,
            "skewness": None,
            "coeff_of_variation": None,
            "cv_status": "Insufficient Data",
            "expense_ratio_gross_pct": None,
            "equity_curve": [],
            "data_mode": "MTF",
            "sizing_mode": "STRICT_FNO_LOT",
        },
        performance_summary=compute_split_performance([]),
        list_of_trades=trades,
        properties={
            "strategy_key": "master_mtf_custom",
            "start_date": "2026-01-01",
            "end_date": "2026-12-24",
            "lot_size": 500,
        },
        monte_carlo=run_monte_carlo([], initial_capital=initial_capital, one_r_rupees=10_000.0),
        warnings=[],
        data_hash="abc123",
        engine_version="2.0.0",
        cost_schedule_version="2026-04-01",
        random_seed=42,
    )


def _make_trade(
    tid: int,
    *,
    direction: str = "LONG",
    entry_iso: str = "2026-12-01",
    exit_iso: str = "2026-12-10",
    entry_px: float = 1300.0,
    exit_px: float = 1360.0,
    exit_reason: str = "BREAKEVEN_TRAIL_SL",
) -> SimulatedBacktestTrade:
    return SimulatedBacktestTrade(
        trade_id=tid,
        symbol="RELIANCE",
        segment="FNO",
        direction=direction,
        signal_time_utc=f"{entry_iso}T03:45:00+00:00",
        entry_time_utc=f"{entry_iso}T03:45:00+00:00",
        exit_time_utc=f"{exit_iso}T10:00:00+00:00",
        entry_price=entry_px,
        initial_sl=entry_px - 40.0 if direction == "LONG" else entry_px + 40.0,
        lot1_target=entry_px + 80.0 if direction == "LONG" else entry_px - 80.0,
        total_qty=500,
        lot1_qty=250,
        lot2_qty=250,
        lot1_exit_price=None,
        lot2_exit_price=exit_px,
        exit_reason=exit_reason,
        breakeven_trailed=False,
        gross_pnl=30_000.0,
        total_charges=500.0,
        slippage_rupees=0.0,
        net_pnl=29_500.0,
        planned_r_rupees=20_000.0,
        realized_r=1.475,
    )


def _make_synthetic_daily_and_options(
    *,
    include_exit_strike: bool = True,
    entry_oi: int = 50_000,
    entry_vol_contracts: int = 200,
    entry_lot_size: int = 500,
    spike_dec1_iv: bool = True,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    spot_rows = []
    opt_rows = []
    exp1 = date(2026, 12, 29)
    exp2 = date(2027, 1, 26)
    base = date(2026, 11, 2)
    for i in range(60):
        d = base + timedelta(days=i)
        if d.weekday() >= 5 or d > date(2026, 12, 28):
            continue
        spot = 1300.0 if d <= date(2026, 12, 5) else 1360.0
        spot_rows.append(
            {
                "bar_open_time": pd.Timestamp(f"{d.isoformat()}T03:45:00Z"),
                "bar_close_time": pd.Timestamp(f"{d.isoformat()}T10:00:00Z"),
                "close": spot,
                "is_closed": True,
            }
        )
        # Entry IV spikes high on 2026-12-01 (e.g. 0.50 vs prior 0.22) for causal IVP test
        iv_v = 0.22 + (0.002 * (i % 5))
        if spike_dec1_iv and d == date(2026, 12, 1):
            iv_v = 0.50
        for exp in (exp1, exp2):
            dte = (exp - d).days
            if dte <= 0:
                continue
            for k in (1280.0, 1300.0, 1320.0):
                if not include_exit_strike and d == date(2026, 12, 10) and k == 1300.0:
                    continue
                for opt_t in ("CE", "PE"):
                    prem = round(
                        max(0.5, sug.bs_price_and_greeks(spot, k, dte / 365.0, iv_v, opt_t).price),
                        2,
                    )
                    opt_rows.append(
                        {
                            "snapshot_date": d.isoformat(),
                            "symbol": "RELIANCE",
                            "instrument_type": "STO",
                            "expiry_date": exp.isoformat(),
                            "strike_price": k,
                            "option_type": opt_t,
                            "open": prem,
                            "high": prem,
                            "low": prem,
                            "close": prem,
                            "settle_price": prem,
                            "oi": entry_oi,
                            "volume": entry_vol_contracts * entry_lot_size,
                            "volume_contracts": entry_vol_contracts,
                            "lot_size": entry_lot_size,
                        }
                    )
    return pd.DataFrame(spot_rows), pd.DataFrame(opt_rows)


def test_guardrail1_rejects_intraday_styles_and_http_422() -> None:
    assert_positional_1d_allowed(StyleProfile.POSITIONAL, "master_mtf_custom")
    assert_positional_1d_allowed(StyleProfile.TREND_INVEST, "sahil_5param")
    # GFS always executes on 1D regardless of style
    assert_positional_1d_allowed(StyleProfile.SWING_CORE, "gfs_standard")

    with pytest.raises(ValueError, match="1D positional"):
        assert_positional_1d_allowed(StyleProfile.SWING_CORE, "master_mtf_custom")
    with pytest.raises(ValueError, match="1D positional"):
        assert_positional_1d_allowed(StyleProfile.DAY_TRADING, "sahil_5param")

    app = create_app()
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        sess = client.get("/api/v1/system/session").json()
        resp = client.post(
            "/api/v1/backtest/run",
            headers={"X-QuantPulse-Token": sess["csrf_token"]},
            json={
                "symbol": "RELIANCE",
                "exchange": "NSE",
                "segment": "FNO",
                "strategy_key": "master_mtf_custom",
                "style_profile": "swing_core",
                "instrument_mode": "OPTIONS_BUY",
            },
        )
        assert resp.status_code == 422
        assert "1D positional" in resp.text


def test_real_bhavcopy_fill_accounting_identity_and_strike_selection() -> None:
    daily_df, opt_df = _make_synthetic_daily_and_options()
    tr_long = _make_trade(1, direction="LONG", entry_iso="2026-12-01", exit_iso="2026-12-10")
    tr_short = _make_trade(
        2, direction="SHORT", entry_iso="2026-12-02", exit_iso="2026-12-10", exit_px=1260.0
    )
    rep_in = _make_underlying_report([tr_long, tr_short], initial_capital=5_000_000.0)

    out = run_options_backtest(
        rep_in,
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=10,
            forced_exit_dte=2,
            option_slippage_pct=1.0,
            max_capital_per_trade_pct=10.0,
        ),
        options_df=opt_df,
        daily_df=daily_df,
        run_mc=False,
    )
    assert out.overview["total_trades"] == 2
    assert out.overview["options_audit"]["real_bhavcopy_exit_count"] == 2
    assert out.overview["options_audit"]["bs_drift_fallback_count"] == 0

    t1, t2 = out.list_of_trades
    assert t1.option_type == "CE"  # type: ignore[attr-defined]
    assert t2.option_type == "PE"  # type: ignore[attr-defined]
    assert t1.strike_price == 1300.0  # type: ignore[attr-defined]
    assert t1.exit_pricing_source == "BHAVCOPY_REAL"  # type: ignore[attr-defined]
    for t in out.list_of_trades:
        assert round(t.gross_pnl - t.total_charges, 2) == t.net_pnl
        assert t.lot_size == 500  # type: ignore[attr-defined]


def test_drift_fallback_expiry_cutoff_and_dte_roll() -> None:
    daily_df, opt_df = _make_synthetic_daily_and_options(include_exit_strike=False)
    # 1) Exit strike missing -> BS_DRIFT_FALLBACK
    tr_drift = _make_trade(1, entry_iso="2026-12-01", exit_iso="2026-12-10")
    # 2) Entry on 2026-12-22 (only 7 DTE to Dec 29) -> rolls to Jan 26 expiry
    # 3) Exit past Dec 27 cutoff for exp1 -> EXPIRY_CUTOFF
    tr_cut = _make_trade(2, entry_iso="2026-12-02", exit_iso="2026-12-28")
    tr_roll = _make_trade(3, entry_iso="2026-12-22", exit_iso="2026-12-24")

    rep = run_options_backtest(
        _make_underlying_report([tr_drift, tr_cut, tr_roll], initial_capital=5_000_000.0),
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=10,
            forced_exit_dte=2,
            max_capital_per_trade_pct=10.0,
            option_sl_pct=None,
            max_hold_days=None,
        ),
        options_df=opt_df,
        daily_df=daily_df,
        run_mc=False,
    )
    audit = rep.overview["options_audit"]
    assert audit["bs_drift_fallback_count"] >= 1
    assert audit["expiry_cutoff_count"] == 1

    by_id = {t.trade_id: t for t in rep.list_of_trades}
    assert by_id[1].exit_pricing_source == "BS_DRIFT_FALLBACK"  # type: ignore[attr-defined]
    assert by_id[2].exit_reason == "EXPIRY_CUTOFF"
    assert by_id[3].expiry_date == "2027-01-26"  # type: ignore[attr-defined]


def test_liquidity_ivp_and_capital_skip_guards() -> None:
    daily_df, opt_df = _make_synthetic_daily_and_options(entry_oi=100, entry_vol_contracts=10)
    tr = _make_trade(1, entry_iso="2026-12-01", exit_iso="2026-12-10")

    r_illiq = run_options_backtest(
        _make_underlying_report([tr], initial_capital=5_000_000.0),
        config=OptionsBacktestConfig(min_entry_oi=500, min_entry_volume_contracts=25),
        options_df=opt_df,
        daily_df=daily_df,
        run_mc=False,
    )
    assert r_illiq.overview["options_audit"]["skipped_illiquid_count"] == 1

    daily_ok, opt_ok = _make_synthetic_daily_and_options()
    # Dec 01 has IV spiked to 50% vs ~22% prior -> causal IVP should be 100% -> skipped at <= 70
    r_ivp = run_options_backtest(
        _make_underlying_report([tr], initial_capital=5_000_000.0),
        config=OptionsBacktestConfig(max_entry_ivp=70.0, max_capital_per_trade_pct=10.0),
        options_df=opt_ok,
        daily_df=daily_ok,
        run_mc=False,
    )
    assert r_ivp.overview["options_audit"]["skipped_ivp_count"] == 1

    # Tiny capital -> < 1 lot -> skipped_capital_count
    r_cap = run_options_backtest(
        _make_underlying_report([tr], initial_capital=50_000.0),
        config=OptionsBacktestConfig(max_capital_per_trade_pct=5.0),
        options_df=opt_ok,
        daily_df=daily_ok,
        run_mc=False,
    )
    assert r_cap.overview["options_audit"]["skipped_capital_count"] == 1


def test_causal_ivp_as_of_date_ignores_future_iv_spikes(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opt_root = tmp_path / "options"
    monkeypatch.setattr(os_mod, "_options_dir", lambda: opt_root)
    os_mod.clear_options_cache()
    sug._IVP_CACHE.clear()

    daily_df, opt_df = _make_synthetic_daily_and_options()
    # Append extreme future IV spike AFTER 2026-12-01 (should NOT leak into as_of_date=2026-12-01)
    future_spike = opt_df[opt_df["snapshot_date"] == "2026-12-01"].copy()
    future_spike["snapshot_date"] = "2026-12-18"
    future_spike["close"] = 350.0
    future_spike["settle_price"] = 350.0
    os_mod.append_options_history("RELIANCE", pd.concat([opt_df, future_spike], ignore_index=True))

    ctx_causal = sug.compute_historical_iv_context(
        "RELIANCE", 35.0, daily_df=daily_df, as_of_date="2026-11-30"
    )
    ctx_full = sug.compute_historical_iv_context("RELIANCE", 35.0, daily_df=daily_df)
    assert ctx_causal is not None and ctx_full is not None
    assert ctx_causal["sample_days"] < ctx_full["sample_days"]
    assert ctx_causal["iv_max_pct"] < ctx_full["iv_max_pct"]


def test_exporter_includes_option_columns_only_when_present(tmp_path) -> None:
    daily_df, opt_df = _make_synthetic_daily_and_options()
    tr = _make_trade(1, entry_iso="2026-12-01", exit_iso="2026-12-10")
    opt_rep = run_options_backtest(
        _make_underlying_report([tr], initial_capital=5_000_000.0),
        config=OptionsBacktestConfig(max_capital_per_trade_pct=10.0),
        options_df=opt_df,
        daily_df=daily_df,
        run_mc=False,
    )
    from dataclasses import asdict

    payload = {
        "overview": opt_rep.overview,
        "performance_summary": {k: asdict(v) for k, v in opt_rep.performance_summary.items()},
        "list_of_trades": [asdict(t) for t in opt_rep.list_of_trades],
        "properties": opt_rep.properties,
        "monte_carlo": asdict(opt_rep.monte_carlo),
        "data_hash": opt_rep.data_hash,
        "engine_version": opt_rep.engine_version,
        "cost_schedule_version": opt_rep.cost_schedule_version,
    }
    csv_path = export_single_backtest(payload, fmt="csv", output_path=tmp_path / "opt.csv")
    header = csv_path.read_text(encoding="utf-8-sig").splitlines()[0]
    assert "Contract" in header
    assert "Exit Pricing Source" in header

    # Underlying-only export omits option columns unchanged
    und_payload = {**payload, "list_of_trades": [asdict(tr)]}
    csv_und = export_single_backtest(und_payload, fmt="csv", output_path=tmp_path / "und.csv")
    header_und = csv_und.read_text(encoding="utf-8-sig").splitlines()[0]
    assert "Contract" not in header_und


def test_pcp_unadjusted_spot_fixes_split_adjusted_spot_and_iv() -> None:
    """Split-adjusted spot (36) vs unadjusted strikes (100..115) recovers ~108 via PCP."""
    entry_dt = date(2020, 9, 1)
    exp_dt = date(2020, 9, 24)
    dte = (exp_dt - entry_dt).days
    true_spot = 108.0
    true_iv = 0.28

    ce_rows = []
    pe_rows = []
    opt_rows = []
    for k in (100.0, 105.0, 108.0, 110.0, 115.0):
        c_px = round(sug.bs_price_and_greeks(true_spot, k, dte / 365.0, true_iv, "CE").price, 2)
        p_px = round(sug.bs_price_and_greeks(true_spot, k, dte / 365.0, true_iv, "PE").price, 2)
        ce_rows.append({"strike_price": k, "close": c_px, "settle_price": c_px})
        pe_rows.append({"strike_price": k, "close": p_px, "settle_price": p_px})
        for opt_t, px in (("CE", c_px), ("PE", p_px)):
            opt_rows.append(
                {
                    "snapshot_date": entry_dt.isoformat(),
                    "symbol": "BEL",
                    "instrument_type": "OPTSTK",
                    "expiry_date": exp_dt.isoformat(),
                    "strike_price": k,
                    "option_type": opt_t,
                    "open": px,
                    "high": px,
                    "low": px,
                    "close": px,
                    "settle_price": px,
                    "oi": 100_000,
                    "volume": 500,
                    "volume_contracts": 500,
                    "lot_size": 7600,
                }
            )

    inferred = sug.infer_unadjusted_spot_from_chain(ce_rows, pe_rows, dte)
    assert inferred is not None
    assert abs(inferred - true_spot) < 0.5

    # Feed 3:1 bonus-adjusted spot (36.0) against unadjusted 100..115 chain
    adj_daily = pd.DataFrame(
        [
            {
                "bar_open_time": pd.Timestamp("2020-09-01T03:45:00Z"),
                "bar_close_time": pd.Timestamp("2020-09-01T10:00:00Z"),
                "close": 36.0,
                "is_closed": True,
            },
            {
                "bar_open_time": pd.Timestamp("2020-09-10T03:45:00Z"),
                "bar_close_time": pd.Timestamp("2020-09-10T10:00:00Z"),
                "close": 38.0,
                "is_closed": True,
            },
        ]
    )
    opt_df = pd.DataFrame(opt_rows)
    iv_series = sug.compute_daily_atm_iv_series(
        opt_df, {"2020-09-01": 36.0}, min_dte_days=5
    )
    assert len(iv_series) == 1
    assert 20.0 <= iv_series[0][1] <= 38.0  # Realistic ~28%, NOT clamped to 180%

    tr = SimulatedBacktestTrade(
        trade_id=1,
        symbol="BEL",
        segment="FNO",
        direction="LONG",
        signal_time_utc="2020-09-01T03:45:00+00:00",
        entry_time_utc="2020-09-01T03:45:00+00:00",
        exit_time_utc="2020-09-10T10:00:00+00:00",
        entry_price=36.0,
        initial_sl=34.0,
        lot1_target=40.0,
        total_qty=7600,
        lot1_qty=0,
        lot2_qty=7600,
        lot1_exit_price=None,
        lot2_exit_price=38.0,
        exit_reason="BREAKEVEN_TRAIL_SL",
        breakeven_trailed=False,
        gross_pnl=15_200.0,
        total_charges=100.0,
        slippage_rupees=0.0,
        net_pnl=15_100.0,
        planned_r_rupees=20_000.0,
        realized_r=0.75,
    )
    rep = run_options_backtest(
        _make_underlying_report([tr], symbol="BEL", initial_capital=5_000_000.0),
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=10,
            max_capital_per_trade_pct=15.0,
            sizing_mode="CAPITAL_PCT",
            option_sl_pct=None,
            max_hold_days=None,
        ),
        options_df=opt_df,
        daily_df=adj_daily,
        default_lot_size=7600,
        run_mc=False,
    )
    assert len(rep.list_of_trades) == 1
    out_tr = rep.list_of_trades[0]
    assert out_tr.strike_price == 108.0  # type: ignore[attr-defined]
    assert 20.0 <= out_tr.entry_iv_pct <= 38.0  # type: ignore[attr-defined]


def test_lot1_partial_exit_and_accounting_identity() -> None:
    daily_df, opt_df = _make_synthetic_daily_and_options()
    tr = SimulatedBacktestTrade(
        trade_id=1,
        symbol="RELIANCE",
        segment="FNO",
        direction="LONG",
        signal_time_utc="2026-12-01T03:45:00+00:00",
        entry_time_utc="2026-12-01T03:45:00+00:00",
        exit_time_utc="2026-12-10T10:00:00+00:00",
        lot1_exit_time_utc="2026-12-07T10:00:00+00:00",
        entry_price=1300.0,
        initial_sl=1260.0,
        lot1_target=1360.0,
        total_qty=1000,
        lot1_qty=500,
        lot2_qty=500,
        lot1_exit_price=1360.0,
        lot2_exit_price=1360.0,
        exit_reason="BREAKEVEN_TRAIL_SL",
        breakeven_trailed=True,
        gross_pnl=60_000.0,
        total_charges=500.0,
        slippage_rupees=0.0,
        net_pnl=59_500.0,
        planned_r_rupees=20_000.0,
        realized_r=2.97,
    )
    rep = run_options_backtest(
        _make_underlying_report([tr], initial_capital=10_000_000.0),
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=10,
            max_capital_per_trade_pct=15.0,
            sizing_mode="CAPITAL_PCT",
            enable_lot1_partial_exit=True,
            trail_runner_option_to_be=True,
            option_tp1_pct=None,
            option_sl_pct=None,
            max_hold_days=None,
        ),
        options_df=opt_df,
        daily_df=daily_df,
        run_mc=False,
    )
    assert len(rep.list_of_trades) == 1
    out_tr = rep.list_of_trades[0]
    assert out_tr.option_lots >= 2  # type: ignore[attr-defined]
    assert out_tr.lot1_qty > 0
    assert out_tr.lot2_qty > 0
    assert out_tr.lot1_qty + out_tr.lot2_qty == out_tr.total_qty
    assert out_tr.lot1_exit_price is not None
    assert out_tr.lot1_exit_time_utc == "2026-12-07T10:00:00+00:00"
    assert round(out_tr.gross_pnl - out_tr.total_charges, 2) == out_tr.net_pnl


def test_daily_option_premium_sl_and_risk_1r_sizing() -> None:
    """EOD premium SL (-40%) triggers on exact bar; RISK_1R caps loss near -1.0R."""
    daily_df, opt_df = _make_synthetic_daily_and_options(spike_dec1_iv=False)
    # Force option close on 2026-12-04 to drop 50% below 2026-12-01 entry premium
    work_opt = opt_df.copy()
    mask = (
        (work_opt["snapshot_date"] == "2026-12-04")
        & (work_opt["expiry_date"] == "2026-12-29")
        & (work_opt["strike_price"] == 1300.0)
        & (work_opt["option_type"] == "CE")
    )
    entry_prem = float(
        work_opt[
            (work_opt["snapshot_date"] == "2026-12-01")
            & (work_opt["expiry_date"] == "2026-12-29")
            & (work_opt["strike_price"] == 1300.0)
            & (work_opt["option_type"] == "CE")
        ]["close"].iloc[0]
    )
    work_opt.loc[mask, ["close", "settle_price"]] = round(entry_prem * 0.50, 2)

    tr = _make_trade(1, entry_iso="2026-12-01", exit_iso="2026-12-10")
    rep = run_options_backtest(
        _make_underlying_report([tr], initial_capital=10_000_000.0),
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=10,
            option_sl_pct=40.0,
            max_hold_days=15,
            sizing_mode="RISK_1R",
            max_capital_per_trade_pct=20.0,
            option_slippage_pct=1.0,
        ),
        options_df=work_opt,
        daily_df=daily_df,
        run_mc=False,
    )
    assert rep.overview["options_audit"]["option_sl_exit_count"] == 1
    out_tr = rep.list_of_trades[0]
    assert out_tr.exit_reason == "OPTION_PREMIUM_SL"
    assert out_tr.exit_time_utc.startswith("2026-12-04")
    # With 40% SL and 50% EOD drop + 1% slip each side, loss is ~1.1R-1.3R (well under -2.5R)
    assert -1.5 <= out_tr.realized_r <= -0.5
    assert round(out_tr.gross_pnl - out_tr.total_charges, 2) == out_tr.net_pnl


def test_option_time_stop_exits_after_max_hold_days() -> None:
    daily_df, opt_df = _make_synthetic_daily_and_options()
    # Hold from Dec 01 -> Dec 18 (> 5 trading days) with no Lot-1 exit and no SL hit
    tr = _make_trade(1, entry_iso="2026-12-01", exit_iso="2026-12-18")
    rep = run_options_backtest(
        _make_underlying_report([tr], initial_capital=10_000_000.0),
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=10,
            option_sl_pct=75.0,
            max_hold_days=5,
            sizing_mode="RISK_1R",
            max_capital_per_trade_pct=20.0,
        ),
        options_df=opt_df,
        daily_df=daily_df,
        run_mc=False,
    )
    assert rep.overview["options_audit"]["time_stop_exit_count"] == 1
    out_tr = rep.list_of_trades[0]
    assert out_tr.exit_reason == "OPTION_TIME_STOP"
    # 5 trading days strictly after Tue Dec 01 -> Wed 02, Thu 03, Fri 04, Mon 07, Tue 08
    assert out_tr.exit_time_utc.startswith("2026-12-08")
    assert round(out_tr.gross_pnl - out_tr.total_charges, 2) == out_tr.net_pnl


def test_option_tp1_100pct_partial_exit_and_be_runner_trail() -> None:
    """Option TP1 (+100%) books 50% on exact EOD bar, arms BE trail, and exits runner cleanly."""
    daily_df, opt_df = _make_synthetic_daily_and_options(spike_dec1_iv=False)
    work_opt = opt_df.copy()
    base_mask = (
        (work_opt["expiry_date"] == "2026-12-29")
        & (work_opt["strike_price"] == 1300.0)
        & (work_opt["option_type"] == "CE")
    )
    entry_raw = float(
        work_opt[base_mask & (work_opt["snapshot_date"] == "2026-12-01")]["close"].iloc[0]
    )
    # Dec 04 jumps to 2.2x entry (triggers TP1 +100%); Dec 08 reverses to 0.95x (triggers BE trail)
    work_opt.loc[
        base_mask & (work_opt["snapshot_date"] == "2026-12-04"),
        ["close", "settle_price"],
    ] = round(entry_raw * 2.20, 2)
    work_opt.loc[
        base_mask & (work_opt["snapshot_date"] == "2026-12-08"),
        ["close", "settle_price"],
    ] = round(entry_raw * 0.95, 2)

    tr = _make_trade(1, entry_iso="2026-12-01", exit_iso="2026-12-10")
    rep = run_options_backtest(
        _make_underlying_report([tr], initial_capital=10_000_000.0),
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=10,
            option_tp1_pct=100.0,
            trail_runner_to_be_after_tp1=True,
            option_sl_pct=40.0,
            max_hold_days=15,
            sizing_mode="RISK_1R",
            max_capital_per_trade_pct=20.0,
            option_slippage_pct=1.0,
        ),
        options_df=work_opt,
        daily_df=daily_df,
        run_mc=False,
    )
    assert rep.overview["options_audit"]["tp1_hit_count"] == 1
    out_tr = rep.list_of_trades[0]
    assert out_tr.option_lots >= 2  # type: ignore[attr-defined]
    assert out_tr.lot1_qty > 0
    assert out_tr.lot2_qty > 0
    assert out_tr.lot1_exit_time_utc == "2026-12-04T10:00:00+00:00"
    assert out_tr.breakeven_trailed is True
    assert out_tr.exit_reason == "OPTION_BE_TRAIL"
    assert out_tr.exit_time_utc.startswith("2026-12-08")
    assert round(out_tr.gross_pnl - out_tr.total_charges, 2) == out_tr.net_pnl
    # Net profit stays clearly positive because Lot 1 locked +100% while runner stopped at BE
    assert out_tr.net_pnl > 0.0


def test_option_tp1_single_lot_arms_be_without_splitting() -> None:
    """Single-lot option hitting TP1 (+100%) arms BE trail and keeps 1 lot as runner."""
    daily_df, opt_df = _make_synthetic_daily_and_options(spike_dec1_iv=False)
    work_opt = opt_df.copy()
    base_mask = (
        (work_opt["expiry_date"] == "2026-12-29")
        & (work_opt["strike_price"] == 1300.0)
        & (work_opt["option_type"] == "CE")
    )
    entry_raw = float(
        work_opt[base_mask & (work_opt["snapshot_date"] == "2026-12-01")]["close"].iloc[0]
    )
    work_opt.loc[
        base_mask & (work_opt["snapshot_date"] == "2026-12-04"),
        ["close", "settle_price"],
    ] = round(entry_raw * 2.20, 2)
    tr = _make_trade(1, entry_iso="2026-12-01", exit_iso="2026-12-10")
    rep = run_options_backtest(
        _make_underlying_report([tr], initial_capital=500_000.0),
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=10,
            option_tp1_pct=100.0,
            trail_runner_to_be_after_tp1=True,
            option_sl_pct=40.0,
            max_hold_days=15,
            sizing_mode="CAPITAL_PCT",
            max_capital_per_trade_pct=5.0,
            option_slippage_pct=1.0,
        ),
        options_df=work_opt,
        daily_df=daily_df,
        run_mc=False,
    )
    assert rep.overview["options_audit"]["tp1_hit_count"] == 1
    out_tr = rep.list_of_trades[0]
    assert out_tr.option_lots == 1  # type: ignore[attr-defined]
    assert out_tr.lot1_qty == 0
    assert out_tr.breakeven_trailed is True
    assert round(out_tr.gross_pnl - out_tr.total_charges, 2) == out_tr.net_pnl


def test_underlying_mode_omits_options_audit_unchanged() -> None:
    """Default UNDERLYING serialization carries no options_audit key."""
    from backend.app.routers.backtest import _serialize_report

    rep = _make_underlying_report([_make_trade(1)])
    serialized = _serialize_report(rep)
    assert "options_audit" not in serialized
    assert serialized["overview"]["segment"] == "FNO"


def test_internal_intraday_to_eod_map_skips_same_day_and_keeps_api_422() -> None:
    """allow_eod_map_from_intraday is internal-only, skips same-day trades, tags approx."""
    daily_df, opt_df = _make_synthetic_daily_and_options(spike_dec1_iv=False)
    tr_same_day = _make_trade(1, entry_iso="2026-12-01", exit_iso="2026-12-01")
    tr_multiday = _make_trade(2, entry_iso="2026-12-01", exit_iso="2026-12-10")
    rep_in = _make_underlying_report([tr_same_day, tr_multiday], initial_capital=5_000_000.0)

    # Default remains strictly blocked on SWING_CORE (1H)
    with pytest.raises(ValueError, match="1D positional"):
        run_options_backtest(
            rep_in,
            style_profile=StyleProfile.SWING_CORE,
            strategy_key="master_mtf_custom",
            options_df=opt_df,
            daily_df=daily_df,
            run_mc=False,
        )

    out = run_options_backtest(
        rep_in,
        style_profile=StyleProfile.SWING_CORE,
        strategy_key="master_mtf_custom",
        options_df=opt_df,
        daily_df=daily_df,
        run_mc=False,
        allow_eod_map_from_intraday=True,
    )
    assert out.properties["replay_mapping_tag"] == "1H_TO_EOD_APPROX"
    assert out.overview["options_audit"]["skipped_intraday_same_day_count"] == 1
    assert out.overview["options_audit"]["trades_executed"] == 1
    assert round(
        out.list_of_trades[0].gross_pnl - out.list_of_trades[0].total_charges, 2
    ) == out.list_of_trades[0].net_pnl


def test_mid_trade_10_to_1_split_adjusts_strike_lot_and_accounting() -> None:
    """BAJFINANCE-style 10:1 split (9300 CE -> 930 CE, lot 125 -> 1250) stays BHAVCOPY_REAL."""
    exp_d = date(2025, 6, 26)
    days = [
        date(2025, 6, 6),
        date(2025, 6, 9),
        date(2025, 6, 10),
        date(2025, 6, 13),
        date(2025, 6, 16),  # Ex-split 10:1 date
        date(2025, 6, 17),
    ]
    spot_rows = []
    opt_rows = []
    for d in days:
        is_post = d >= date(2025, 6, 16)
        spot = 938.0 if is_post else 9400.0
        strike = 930.0 if is_post else 9300.0
        lot_sz = 1250 if is_post else 125
        # Post-split option trades at 27.50 (equiv 275.0 pre-split vs 250.0 entry)
        prem = 27.50 if is_post else 250.0
        spot_rows.append(
            {
                "bar_open_time": pd.Timestamp(f"{d.isoformat()}T03:45:00Z"),
                "bar_close_time": pd.Timestamp(f"{d.isoformat()}T10:00:00Z"),
                "close": spot,
                "is_closed": True,
            }
        )
        for opt_t, k_px, p_px in (
            ("CE", strike, prem),
            ("PE", strike, max(1.0, prem - (spot - strike))),
        ):
            opt_rows.append(
                {
                    "snapshot_date": d.isoformat(),
                    "symbol": "BAJFINANCE",
                    "instrument_type": "STO",
                    "expiry_date": exp_d.isoformat(),
                    "strike_price": k_px,
                    "option_type": opt_t,
                    "open": p_px,
                    "high": p_px,
                    "low": p_px,
                    "close": p_px,
                    "settle_price": p_px,
                    "oi": 50_000,
                    "volume": 500 * lot_sz,
                    "volume_contracts": 500,
                    "lot_size": lot_sz,
                }
            )
    tr = _make_trade(
        1,
        entry_iso="2025-06-06",
        exit_iso="2025-06-17",
        entry_px=9400.0,
        exit_px=938.0,
        exit_reason="BREAKEVEN_TRAIL_SL",
    )
    rep_in = _make_underlying_report([tr], symbol="BAJFINANCE", initial_capital=5_000_000.0)
    out = run_options_backtest(
        rep_in,
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=15,
            forced_exit_dte=2,
            option_slippage_pct=1.0,
            option_sl_pct=40.0,
            option_tp1_pct=100.0,
            max_hold_days=15,
            max_capital_per_trade_pct=10.0,
        ),
        options_df=pd.DataFrame(opt_rows),
        daily_df=pd.DataFrame(spot_rows),
        corporate_action_factors={"2025-06-16": 10.0},
        run_mc=False,
    )
    assert out.overview["options_audit"]["split_adjusted_trades_count"] == 1
    assert out.overview["total_trades"] == 1
    t = out.list_of_trades[0]
    assert t.exit_pricing_source == "BHAVCOPY_REAL"  # type: ignore[attr-defined]
    assert t.strike_price == 930.0  # type: ignore[attr-defined]
    assert t.lot_size == 1250  # type: ignore[attr-defined]
    assert t.exit_reason != "OPTION_PREMIUM_SL"
    assert abs((t.gross_pnl - t.total_charges) - t.net_pnl) < 0.01

    # Verify chain-based fallback works identically even without DB corporate_action_factors
    out_fb = run_options_backtest(
        rep_in,
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=15,
            forced_exit_dte=2,
            option_slippage_pct=1.0,
            option_sl_pct=40.0,
            option_tp1_pct=100.0,
            max_hold_days=15,
            max_capital_per_trade_pct=10.0,
        ),
        options_df=pd.DataFrame(opt_rows),
        daily_df=pd.DataFrame(spot_rows),
        corporate_action_factors={},
        run_mc=False,
    )
    assert out_fb.overview["options_audit"]["split_adjusted_trades_count"] == 1
    t_fb = out_fb.list_of_trades[0]
    assert t_fb.exit_pricing_source == "BHAVCOPY_REAL"  # type: ignore[attr-defined]
    assert t_fb.strike_price == 930.0  # type: ignore[attr-defined]
    assert t_fb.net_pnl == t.net_pnl


def test_bonus_ex_date_on_skipped_snapshot_applies_on_next_bar() -> None:
    """V2.9.4 B2: 1.5x bonus whose ex_date falls on a missing snapshot still applies next bar."""
    exp_d = date(2026, 12, 29)
    # 2026-12-11 is intentionally omitted from snapshots (simulates missing option snapshot).
    days = [
        date(2026, 12, 8),
        date(2026, 12, 9),
        date(2026, 12, 10),
        date(2026, 12, 14),  # Next trading bar after skipped ex_date 2026-12-11
        date(2026, 12, 15),
    ]
    spot_rows = []
    opt_rows = []
    for d in days:
        is_post = d >= date(2026, 12, 14)
        spot = 600.0 if is_post else 900.0
        strike = 600.0 if is_post else 900.0
        lot_sz = 750 if is_post else 500
        # Post-bonus option trades at 40.0 (equiv 60.0 pre-bonus vs 55.0 entry)
        prem = 40.0 if is_post else 55.0
        spot_rows.append(
            {
                "bar_open_time": pd.Timestamp(f"{d.isoformat()}T03:45:00Z"),
                "bar_close_time": pd.Timestamp(f"{d.isoformat()}T10:00:00Z"),
                "close": spot,
                "is_closed": True,
            }
        )
        for opt_t, p_px in (("CE", prem), ("PE", max(1.0, prem - 2.0))):
            opt_rows.append(
                {
                    "snapshot_date": d.isoformat(),
                    "symbol": "BONUSTEST",
                    "instrument_type": "STO",
                    "expiry_date": exp_d.isoformat(),
                    "strike_price": strike,
                    "option_type": opt_t,
                    "open": p_px,
                    "high": p_px,
                    "low": p_px,
                    "close": p_px,
                    "settle_price": p_px,
                    "oi": 50_000,
                    "volume": 500 * lot_sz,
                    "volume_contracts": 500,
                    "lot_size": lot_sz,
                }
            )
    tr = _make_trade(
        1,
        entry_iso="2026-12-08",
        exit_iso="2026-12-15",
        entry_px=900.0,
        exit_px=600.0,
        exit_reason="BREAKEVEN_TRAIL_SL",
    )
    rep_in = _make_underlying_report([tr], symbol="BONUSTEST", initial_capital=5_000_000.0)
    out = run_options_backtest(
        rep_in,
        config=OptionsBacktestConfig(
            strike_tier="ATM",
            min_entry_dte=15,
            forced_exit_dte=2,
            option_slippage_pct=1.0,
            option_sl_pct=40.0,
            option_tp1_pct=100.0,
            max_hold_days=15,
            max_capital_per_trade_pct=10.0,
        ),
        options_df=pd.DataFrame(opt_rows),
        daily_df=pd.DataFrame(spot_rows),
        corporate_action_factors={"2026-12-11": 1.5},
        run_mc=False,
    )
    assert out.overview["options_audit"]["split_adjusted_trades_count"] == 1
    assert out.overview["total_trades"] == 1
    t = out.list_of_trades[0]
    assert t.exit_pricing_source == "BHAVCOPY_REAL"  # type: ignore[attr-defined]
    assert t.strike_price == 600.0  # type: ignore[attr-defined]
    assert t.lot_size == 750  # type: ignore[attr-defined]
    assert abs((t.gross_pnl - t.total_charges) - t.net_pnl) < 0.01

