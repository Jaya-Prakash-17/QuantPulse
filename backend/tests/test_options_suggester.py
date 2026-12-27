"""V2.7 tests for NSE options Bhavcopy parsing, BS IV/Greeks & 3-tier trade suggester."""

from __future__ import annotations

import asyncio
import io
import math
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backend.app.brokers.nse_bhavcopy_adapter import parse_fo_options_bhavcopy_zip
from backend.app.storage import options_store as os_mod
from backend.app.strategy.options_suggester import (
    bs_price_and_greeks,
    build_trade_suggester,
    estimate_hv20_iv,
    select_target_expiry,
    solve_implied_volatility,
)


def _zip_csv(filename: str, content: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(filename, content)
    return buf.getvalue()


def test_parse_udiff_and_legacy_options_snapshot_roundtrip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os_mod, "_options_dir", lambda: tmp_path / "options")
    os_mod.clear_options_cache()

    trade_dt = date(2026, 12, 24)
    udiff_csv = "\n".join(
        [
            "FinInstrmTp,TckrSymb,XpryDt,StrkPric,OptnTp,OpnPric,HghPric,LwPric,ClsPric,SttlmPric,OpnIntrst,TtlTradgVol,NewBrdLotQty",
            # Expired — must be dropped
            "STO,RELIANCE,2026-12-20,1300,CE,10,12,8,9,9,1000,200,500",
            # Futures — must be dropped
            "STF,RELIANCE,2026-12-29,0,,1290,1310,1285,1300,1300,50000,10000,500",
            # Expiry 1 ATM CE & OTM CE (close <= 0 falls back to settle_price!)
            "STO,RELIANCE,2026-12-29,1300,CE,28,31,25,29.5,29.0,450000,120000,500",
            "STO,RELIANCE,2026-12-29,1320,CE,0,0,0,0,18.4,300000,80000,500",
            # Expiry 2 ATM CE
            "STO,RELIANCE,2027-01-26,1300,CE,50,55,48,52.0,51.5,350000,60000,500",
            # Expiry 3 — must be dropped (only nearest 2 retained)
            "STO,RELIANCE,2027-02-23,1300,CE,70,72,68,71.0,71.0,50000,5000,500",
            # Index option
            "IDO,NIFTY,2026-12-29,25500,PE,150,165,140,155.0,154.0,900000,250000,75",
        ]
    )
    df_u = parse_fo_options_bhavcopy_zip(_zip_csv("fo_udiff.csv", udiff_csv), trade_dt)
    assert len(df_u) == 4
    # Fallback to settle_price on 1320 CE
    row_1320 = df_u[df_u["strike_price"] == 1320.0].iloc[0]
    assert math.isclose(float(row_1320["close"]), 18.4, abs_tol=1e-6)
    # Only 2 nearest expiries retained for RELIANCE
    rel_exps = sorted(df_u[df_u["symbol"] == "RELIANCE"]["expiry_date"].unique().tolist())
    assert rel_exps == ["2026-12-29", "2027-01-26"]

    # Save & read back via atomic Parquet store
    out_path = os_mod.write_latest_options_snapshot(df_u)
    assert out_path.is_file()
    loaded = os_mod.read_latest_options_snapshot()
    assert len(loaded) == 4
    meta = os_mod.get_latest_options_snapshot_meta()
    assert meta["exists"] is True
    assert meta["snapshot_date"] == "2026-12-24"
    assert meta["symbols_count"] == 2

    # Legacy OPTSTK / OPTIDX parsing
    legacy_csv = "\n".join(
        [
            "INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,OPEN_INT,CONTRACTS",
            "OPTSTK,SBIN,25-Jan-2024,620,CE,18.0,20.0,17.0,19.25,19.0,800000,1500",
            "OPTIDX,BANKNIFTY,25-Jan-2024,46000,PE,420.0,450.0,390.0,410.0,408.0,1200000,5000",
            "FUTSTK,SBIN,25-Jan-2024,0,XX,615,625,610,620,620,900000,4000",
        ]
    )
    df_leg = parse_fo_options_bhavcopy_zip(_zip_csv("fo_leg.csv", legacy_csv), date(2024, 1, 10))
    assert len(df_leg) == 2
    assert set(df_leg["symbol"].tolist()) == {"SBIN", "BANKNIFTY"}
    os_mod.clear_options_cache()


def test_bs_put_call_parity_and_iv_solver_roundtrip() -> None:
    spot = 1300.0
    strike = 1320.0
    t_years = 28.0 / 365.0
    r = 0.065
    for true_iv in (0.16, 0.28, 0.45, 0.85):
        c_res = bs_price_and_greeks(spot, strike, t_years, true_iv, "CE", r=r)
        p_res = bs_price_and_greeks(spot, strike, t_years, true_iv, "PE", r=r)
        # Put-Call parity: C - P == S - K * exp(-rT)
        lhs = c_res.price - p_res.price
        rhs = spot - strike * math.exp(-r * t_years)
        assert math.isclose(lhs, rhs, abs_tol=1e-6)
        assert 0.0 < c_res.delta < 1.0
        assert -1.0 < p_res.delta < 0.0
        assert c_res.theta_per_day < 0.0

        solved_c = solve_implied_volatility(c_res.price, spot, strike, t_years, "CE", r=r)
        solved_p = solve_implied_volatility(p_res.price, spot, strike, t_years, "PE", r=r)
        assert abs(solved_c - true_iv) < 1e-4
        assert abs(solved_p - true_iv) < 1e-4


def test_hv20_estimator_and_expiry_rollover_rule() -> None:
    rng = np.random.default_rng(7)
    rets = rng.normal(0.0, 0.018, size=40)
    closes = 1000.0 * np.exp(np.cumsum(rets))
    df_daily = pd.DataFrame({"close": closes, "is_closed": [True] * len(closes)})
    hv_iv = estimate_hv20_iv(df_daily)
    assert 0.15 <= hv_iv <= 1.20

    # Last-week rollover: DTE <= 7 rolls to next month
    exps = [date(2026, 12, 29), date(2027, 1, 26), date(2027, 2, 23)]
    as_of = date(2026, 12, 24)  # DTE to 29-Dec is 5 <= 7
    assert select_target_expiry(exps, as_of, expiry_preference="auto", rollover_dte_days=7) == date(
        2027, 1, 26
    )
    assert (
        select_target_expiry(
            exps, as_of, expiry_preference="current_month", rollover_dte_days=7
        )
        == date(2026, 12, 29)
    )
    assert (
        select_target_expiry(exps, as_of, expiry_preference="next_month", rollover_dte_days=7)
        == date(2027, 1, 26)
    )


def test_three_tier_waterfall_liquidity_and_cash_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os_mod, "_options_dir", lambda: tmp_path / "options")
    os_mod.clear_options_cache()

    # Non-F&O Cash-only stock
    cash_only = asyncio.run(
        build_trade_suggester(
            symbol="SMALLCAP",
            direction="LONG",
            verdict="ENTER_CONFIRMED",
            lot_size=1,
            capital=1_000_000.0,
            one_r_inr=19_230.0,
            spot_entry=500.0,
            spot_sl=475.0,
            spot_tp1=550.0,
            as_of_date=date(2026, 12, 24),
        )
    )
    assert cash_only["recommended_vehicle"] == "CASH_EQUITY"
    assert cash_only["price_source"] == "NONE"
    assert cash_only["cash"]["shares"] == 769

    # Tier 3 fallback (no live broker, no snapshot file)
    t3 = asyncio.run(
        build_trade_suggester(
            symbol="RELIANCE",
            direction="LONG",
            verdict="ENTER_CONFIRMED",
            lot_size=500,
            capital=1_000_000.0,
            one_r_inr=19_230.0,
            spot_entry=1300.0,
            spot_sl=1250.0,
            spot_tp1=1400.0,
            as_of_date=date(2026, 12, 24),
            daily_df=pd.DataFrame({"close": np.linspace(1200, 1300, 30), "is_closed": [True] * 30}),
        )
    )
    assert t3["price_source"] == "ESTIMATED_HV_BS"
    assert t3["atm_option"] is not None
    assert t3["otm_option"] is not None
    assert t3["expiry_date"] == "2027-01-26"  # Rolled past 2026-12-29 (5 DTE)
    assert math.isclose(t3["stt_sell_pct_used"], 0.0015, abs_tol=1e-6)  # Budget 2026 YAML

    # Tier 2 EOD_BHAVCOPY — ILLIQUID forces CASH_EQUITY recommendation
    snap_df = pd.DataFrame(
        [
            {
                "snapshot_date": "2026-12-24",
                "symbol": "THINSTK",
                "instrument_type": "STO",
                "expiry_date": "2027-01-26",
                "strike_price": 1000.0,
                "option_type": "CE",
                "open": 30.0,
                "high": 32.0,
                "low": 28.0,
                "close": 30.0,
                "settle_price": 30.0,
                "oi": 5000,  # 10 lots -> ILLIQUID (<200)
                "volume": 1000,  # 2 lots -> ILLIQUID (<30)
                "lot_size": 500,
            },
            {
                "snapshot_date": "2026-12-24",
                "symbol": "THINSTK",
                "instrument_type": "STO",
                "expiry_date": "2027-01-26",
                "strike_price": 1020.0,
                "option_type": "CE",
                "open": 20.0,
                "high": 22.0,
                "low": 18.0,
                "close": 20.0,
                "settle_price": 20.0,
                "oi": 2500,
                "volume": 500,
                "lot_size": 500,
            },
        ]
    )
    os_mod.write_latest_options_snapshot(snap_df)
    t2_illiquid = asyncio.run(
        build_trade_suggester(
            symbol="THINSTK",
            direction="LONG",
            verdict="ENTER_CONFIRMED",
            lot_size=500,
            capital=1_000_000.0,
            one_r_inr=19_230.0,
            spot_entry=1000.0,
            spot_sl=960.0,
            spot_tp1=1080.0,
            as_of_date=date(2026, 12, 24),
        )
    )
    assert t2_illiquid["price_source"] == "EOD_BHAVCOPY"
    assert t2_illiquid["atm_option"]["liquidity_grade"] == "ILLIQUID"
    assert t2_illiquid["recommended_vehicle"] == "CASH_EQUITY"
    assert "liquidity" in t2_illiquid["atm_option"]["liquidity_warning"].lower()

    # Tier 1 LIVE_GROWW takes precedence over Tier 2 when broker is connected
    @dataclass
    class _FakeQuote:
        ltp: float
        oi: int | None
        volume: int | None

    class _FakeGrowwAdapter:
        async def get_expiries(self, **kw: object) -> list[str]:
            return ["2026-12-29", "2027-01-26"]

        async def get_contracts(self, **kw: object) -> list[str]:
            return ["THINSTK26JAN271000CE", "THINSTK26JAN271020CE"]

        async def get_quote(self, *, trading_symbol: str, **kw: object) -> _FakeQuote:
            if "1000CE" in trading_symbol:
                return _FakeQuote(ltp=35.5, oi=500_000, volume=150_000)
            return _FakeQuote(ltp=24.0, oi=400_000, volume=120_000)

    class _FakeRuntime:
        broker_connected = True
        broker_mode = "GROWW"
        adapter = _FakeGrowwAdapter()

    t1 = asyncio.run(
        build_trade_suggester(
            symbol="THINSTK",
            direction="LONG",
            verdict="ENTER_CONFIRMED",
            lot_size=500,
            capital=1_000_000.0,
            one_r_inr=19_230.0,
            spot_entry=1000.0,
            spot_sl=960.0,
            spot_tp1=1080.0,
            option_lots=2,
            as_of_date=date(2026, 12, 24),
            runtime=_FakeRuntime(),
        )
    )
    assert t1["price_source"] == "LIVE_GROWW"
    assert t1["atm_option"]["entry_premium"] == 35.5
    assert t1["atm_option"]["liquidity_grade"] == "LIQUID"
    assert t1["recommended_vehicle"] == "OPTION_ATM"
    os_mod.clear_options_cache()
