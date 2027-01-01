"""Regression tests for QuantPulse V2.8: Historical Options Lake, IVP/IVR & Hardening."""

from __future__ import annotations

import asyncio
import io
import zipfile
from datetime import date, timedelta
from pathlib import Path

import httpx
import pandas as pd
import pytest

from backend.app.brokers import nse_bhavcopy_adapter as nba
from backend.app.storage import options_store as os_mod
from backend.app.strategy import options_suggester as sug


def _make_zip(filename: str, csv_text: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(filename, csv_text)
    return buf.getvalue()


def _make_udiff_fo_zip(
    trade_dt: date,
    *,
    symbol: str = "RELIANCE",
    spot_close: float = 1300.0,
    exp1: date = date(2027, 1, 26),
    exp2: date = date(2027, 2, 23),
    lot_size: int = 500,
    vol_contracts: int = 120,
    iv_sigma: float = 0.25,
) -> bytes:
    """Build a realistic UDiFF FO Bhavcopy ZIP with 1 FUT + ATM +/- 8 CE/PE strikes."""
    header = (
        "TradDt,FinInstrmTp,TckrSymb,XpryDt,StrkPric,OptnTp,"
        "OpnPric,HghPric,LwPric,ClsPric,SttlmPric,OpnIntrst,TtlTradgVol,NewBrdLotQty"
    )
    lines = [
        header,
        f"{trade_dt.isoformat()},STF,{symbol},{exp1.isoformat()},0,,{spot_close},"
        f"{spot_close + 5},{spot_close - 5},{spot_close},{spot_close},5000000,100000,{lot_size}",
    ]
    dte1 = max((exp1 - trade_dt).days, 1)
    dte2 = max((exp2 - trade_dt).days, 1)
    # Real NSE UDiFF FO Bhavcopy TtlTradgVol is already reported in contracts (not shares).
    vol_shares = vol_contracts
    for exp_dt, dte in ((exp1, dte1), (exp2, dte2)):
        for offset in range(-8, 9):
            k = float(round(spot_close / 20.0) * 20.0 + offset * 20.0)
            for opt_t in ("CE", "PE"):
                bs = sug.bs_price_and_greeks(spot_close, k, dte / 365.0, iv_sigma, opt_t)
                prem = round(max(0.5, bs.price), 2)
                oi_shares = (1000 - abs(offset) * 50) * lot_size
                lines.append(
                    f"{trade_dt.isoformat()},STO,{symbol},{exp_dt.isoformat()},{k:.2f},{opt_t},"
                    f"{prem},{prem + 1},{max(0.05, prem - 1)},{prem},{prem},"
                    f"{oi_shares},{vol_shares},{lot_size}"
                )
    return _make_zip("fo_udiff.csv", "\n".join(lines))


def _make_legacy_fo_zip(
    trade_dt: date,
    *,
    symbol: str = "RELIANCE",
    spot_close: float = 1300.0,
    exp_dt: date = date(2027, 1, 26),
    vol_contracts: int = 120,
    oi_shares: int = 500000,
    iv_sigma: float = 0.25,
) -> bytes:
    header = (
        "INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,"
        "OPEN,HIGH,LOW,CLOSE,SETTLE_PR,OPEN_INT,CONTRACTS"
    )
    dte = max((exp_dt - trade_dt).days, 1)
    bs_ce = sug.bs_price_and_greeks(spot_close, 1300.0, dte / 365.0, iv_sigma, "CE")
    prem = round(max(0.5, bs_ce.price), 2)
    exp_lbl = exp_dt.strftime("%d-%b-%Y").upper()
    lines = [
        header,
        f"FUTSTK,{symbol},{exp_lbl},0,XX,{spot_close},{spot_close},"
        f"{spot_close},{spot_close},{spot_close},1000000,200",
        f"OPTSTK,{symbol},{exp_lbl},1300.00,CE,{prem},{prem},{prem},"
        f"{prem},{prem},{oi_shares},{vol_contracts}",
    ]
    return _make_zip("fo_legacy.csv", "\n".join(lines))


def _patch_options_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    opt_root = tmp_path / "options"
    monkeypatch.setattr(os_mod, "_options_dir", lambda: opt_root)
    os_mod.clear_options_cache()
    sug._IVP_CACHE.clear()
    return opt_root


def test_filter_near_atm_options_keeps_exact_window_and_oi_fallback() -> None:
    rows = []
    for k in range(1100, 1500, 20):  # 20 strikes
        rows.append(
            {
                "snapshot_date": "2026-12-24",
                "symbol": "RELIANCE",
                "instrument_type": "STO",
                "expiry_date": "2027-01-26",
                "strike_price": float(k),
                "option_type": "CE",
                "open": 10.0,
                "high": 12.0,
                "low": 9.0,
                "close": 11.0,
                "settle_price": 11.0,
                "oi": 10000 - abs(k - 1300) * 10,
                "volume": 5000 - abs(k - 1300) * 5,
                "volume_contracts": 10,
                "lot_size": 500,
            }
        )
    df = pd.DataFrame(rows)

    pruned = os_mod.filter_near_atm_options(df, {"RELIANCE": 1302.0}, strikes_each_side=5)
    strikes = sorted(pruned["strike_price"].astype(float).tolist())
    assert len(strikes) == 11
    assert strikes[0] == 1200.0
    assert strikes[-1] == 1400.0

    # Missing spot falls back cleanly to top 11 by OI then volume
    pruned_no_spot = os_mod.filter_near_atm_options(df, {}, strikes_each_side=5)
    assert len(pruned_no_spot) == 11
    assert 1300.0 in set(pruned_no_spot["strike_price"].astype(float).tolist())


def test_append_read_dedupe_and_coverage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_options_dir(monkeypatch, tmp_path)

    rows_d1 = pd.DataFrame(
        [
            {
                "snapshot_date": "2026-12-22",
                "symbol": "TCS",
                "instrument_type": "STO",
                "expiry_date": "2027-01-26",
                "strike_price": 4000.0,
                "option_type": "CE",
                "open": 90.0,
                "high": 95.0,
                "low": 88.0,
                "close": 92.0,
                "settle_price": 92.0,
                "oi": 50000,
                "volume": 25000,
                "volume_contracts": 100,
                "lot_size": 250,
            },
            {
                "snapshot_date": "2026-12-23",
                "symbol": "TCS",
                "instrument_type": "STO",
                "expiry_date": "2027-01-26",
                "strike_price": 4000.0,
                "option_type": "CE",
                "open": 92.0,
                "high": 98.0,
                "low": 91.0,
                "close": 96.0,
                "settle_price": 96.0,
                "oi": 55000,
                "volume": 30000,
                "volume_contracts": 120,
                "lot_size": 250,
            },
        ]
    )
    n1 = os_mod.append_options_history("TCS", rows_d1)
    assert n1 == 2

    # Re-append duplicate key with updated close -> idempotent keep="last"
    dup = rows_d1.iloc[[0]].copy()
    dup["close"] = 99.5
    n2 = os_mod.append_options_history("TCS", dup)
    assert n2 == 2

    full = os_mod.read_options_history("TCS")
    assert len(full) == 2
    assert list(full["snapshot_date"]) == ["2026-12-22", "2026-12-23"]
    assert float(full.iloc[0]["close"]) == 99.5

    tail1 = os_mod.read_options_history("TCS", tail_days=1)
    assert len(tail1) == 1
    assert str(tail1.iloc[0]["snapshot_date"]) == "2026-12-23"

    ranged = os_mod.read_options_history("TCS", start_date="2026-12-23", end_date="2026-12-23")
    assert len(ranged) == 1

    cov = os_mod.get_options_history_coverage()
    assert cov["symbols_count"] == 1
    assert cov["total_rows"] == 2
    assert cov["min_date"] == "2026-12-22"
    assert cov["max_date"] == "2026-12-23"
    assert cov["total_size_mb"] >= 0.0


def test_udiff_vs_legacy_volume_contracts_parity() -> None:
    td = date(2026, 12, 24)
    udiff_df = nba.parse_fo_options_bhavcopy_zip(
        _make_udiff_fo_zip(td, lot_size=500, vol_contracts=120), td
    )
    legacy_df = nba.parse_fo_options_bhavcopy_zip(
        _make_legacy_fo_zip(td, vol_contracts=120), td
    )

    u_row = udiff_df[
        (udiff_df["strike_price"] == 1300.0)
        & (udiff_df["option_type"] == "CE")
        & (udiff_df["expiry_date"] == "2027-01-26")
    ].iloc[0]
    l_row = legacy_df.iloc[0]

    assert int(u_row["volume"]) == 120  # contracts in real NSE UDiFF TtlTradgVol
    assert int(u_row["volume_contracts"]) == 120
    assert int(l_row["volume"]) == 120  # lots in Legacy
    assert int(l_row["volume_contracts"]) == 120

    u_card = sug._build_option_card(
        role="ATM",
        symbol="RELIANCE",
        expiry=date(2027, 1, 26),
        dte_days=33,
        strike=1300.0,
        option_type="CE",
        lot_size=500,
        option_lots=2,
        entry_premium=float(u_row["close"]),
        spot_entry=1300.0,
        spot_sl=1250.0,
        spot_tp1=1400.0,
        oi_raw=int(u_row["oi"]),
        vol_raw=int(u_row["volume"]),
        vol_contracts_raw=int(u_row["volume_contracts"]),
        bid_ask_spread_pct=None,
        price_source="EOD_BHAVCOPY",
    )
    l_card = sug._build_option_card(
        role="ATM",
        symbol="RELIANCE",
        expiry=date(2027, 1, 26),
        dte_days=33,
        strike=1300.0,
        option_type="CE",
        lot_size=500,
        option_lots=2,
        entry_premium=float(l_row["close"]),
        spot_entry=1300.0,
        spot_sl=1250.0,
        spot_tp1=1400.0,
        oi_raw=int(l_row["oi"]),
        vol_raw=int(l_row["volume"]),
        vol_contracts_raw=int(l_row["volume_contracts"]),
        bid_ask_spread_pct=None,
        price_source="EOD_BHAVCOPY",
    )
    assert u_card["volume_lots"] == 120.0
    assert l_card["volume_lots"] == 120.0
    assert u_card["liquidity_grade"] == "LIQUID"
    assert l_card["liquidity_grade"] == "LIQUID"


def test_historical_iv_context_regimes_and_min_days_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_options_dir(monkeypatch, tmp_path)

    # Empty history -> None
    assert sug.compute_historical_iv_context("RELIANCE", 25.0) is None

    # Seed 10 days (< 15 required) -> None
    base_dt = date(2026, 11, 2)
    exp_dt = date(2026, 12, 29)
    hist_rows = []
    spot_rows = []
    for i in range(20):
        d = base_dt + timedelta(days=i)
        if d.weekday() >= 5:
            continue
        iv_v = 0.18 + i * 0.015  # 18% .. 46.5% ascending
        dte = (exp_dt - d).days
        prem = sug.bs_price_and_greeks(1300.0, 1300.0, dte / 365.0, iv_v, "CE").price
        hist_rows.append(
            {
                "snapshot_date": d.isoformat(),
                "symbol": "RELIANCE",
                "instrument_type": "STO",
                "expiry_date": exp_dt.isoformat(),
                "strike_price": 1300.0,
                "option_type": "CE",
                "open": prem,
                "high": prem,
                "low": prem,
                "close": round(prem, 2),
                "settle_price": round(prem, 2),
                "oi": 500000,
                "volume": 100000,
                "volume_contracts": 200,
                "lot_size": 500,
            }
        )
        spot_rows.append(
            {
                "bar_open_time": pd.Timestamp(f"{d.isoformat()}T03:45:00Z"),
                "bar_close_time": pd.Timestamp(f"{d.isoformat()}T10:00:00Z"),
                "close": 1300.0,
                "is_closed": True,
            }
        )

    assert len(hist_rows) == 14 or len(hist_rows) == 15  # ensure >= 15 by adding 4 weekdays
    extra_d = base_dt + timedelta(days=20)
    while len(hist_rows) < 20:
        if extra_d.weekday() < 5:
            iv_v = 0.20 + len(hist_rows) * 0.012
            dte = (exp_dt - extra_d).days
            prem = sug.bs_price_and_greeks(1300.0, 1300.0, dte / 365.0, iv_v, "CE").price
            hist_rows.append(
                {
                    "snapshot_date": extra_d.isoformat(),
                    "symbol": "RELIANCE",
                    "instrument_type": "STO",
                    "expiry_date": exp_dt.isoformat(),
                    "strike_price": 1300.0,
                    "option_type": "CE",
                    "open": prem,
                    "high": prem,
                    "low": prem,
                    "close": round(prem, 2),
                    "settle_price": round(prem, 2),
                    "oi": 500000,
                    "volume": 100000,
                    "volume_contracts": 200,
                    "lot_size": 500,
                }
            )
            spot_rows.append(
                {
                    "bar_open_time": pd.Timestamp(f"{extra_d.isoformat()}T03:45:00Z"),
                    "bar_close_time": pd.Timestamp(f"{extra_d.isoformat()}T10:00:00Z"),
                    "close": 1300.0,
                    "is_closed": True,
                }
            )
        extra_d += timedelta(days=1)

    spot_df = pd.DataFrame(spot_rows)
    os_mod.append_options_history("SHORTY", pd.DataFrame(hist_rows[:10]))
    assert sug.compute_historical_iv_context("SHORTY", 25.0, daily_df=spot_df) is None

    os_mod.append_options_history("RELIANCE", pd.DataFrame(hist_rows))
    cheap = sug.compute_historical_iv_context("RELIANCE", 17.0, daily_df=spot_df)
    assert cheap is not None
    assert cheap["iv_regime"] == "CHEAP"
    assert cheap["iv_percentile"] <= 30.0
    assert cheap["sample_days"] == 20

    expensive = sug.compute_historical_iv_context("RELIANCE", 55.0, daily_df=spot_df)
    assert expensive is not None
    assert expensive["iv_regime"] == "EXPENSIVE"
    assert expensive["iv_percentile"] >= 70.0
    assert expensive["iv_rank"] == 100.0

    fair = sug.compute_historical_iv_context("RELIANCE", 32.0, daily_df=spot_df)
    assert fair is not None
    assert fair["iv_regime"] == "FAIR"


def test_tier2_falls_back_to_options_history_when_latest_snapshot_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_options_dir(monkeypatch, tmp_path)
    hist_df = pd.DataFrame(
        [
            {
                "snapshot_date": "2026-12-23",
                "symbol": "INFY",
                "instrument_type": "STO",
                "expiry_date": "2027-01-26",
                "strike_price": 1800.0,
                "option_type": "CE",
                "open": 50.0,
                "high": 55.0,
                "low": 49.0,
                "close": 52.5,
                "settle_price": 52.5,
                "oi": 400000,
                "volume": 120000,
                "volume_contracts": 300,
                "lot_size": 400,
            }
        ]
    )
    os_mod.append_options_history("INFY", hist_df)

    # latest_fno_options.parquet does NOT exist; Tier 2 should recover from history
    res = sug._try_tier2_eod_bhavcopy(
        symbol="INFY",
        option_type="CE",
        spot_entry=1805.0,
        lot_size=400,
        expiry_preference="auto",
        rollover_dte_days=7,
    )
    assert res is not None
    exp_dt, snap_iso, eff_lot, picked = res
    assert exp_dt == date(2027, 1, 26)
    assert snap_iso == "2026-12-23"
    assert eff_lot == 400
    assert picked[0]["volume_contracts"] == 300


def test_sync_options_history_uses_isolated_fo_options_checkpoint(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _patch_options_dir(monkeypatch, tmp_path)
    cp_path = tmp_path / "bhavcopy_state.json"
    cp_store = nba.BhavcopyCheckpointStore(path=cp_path)
    # Pre-seed CM and FO checkpoints to prove FO_OPTIONS stays isolated
    cp_store.save({"CM": {"2026-12-23"}, "FO": {"2026-12-23"}, "FO_OPTIONS": set()})

    z_bytes = _make_udiff_fo_zip(date(2026, 12, 23))
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(str(request.url))
        if "20261223" in str(request.url):
            return httpx.Response(200, content=z_bytes)
        return httpx.Response(404)

    async def _run() -> None:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            client = nba.NSEBhavcopyClient(
                http_client=http_client, checkpoint_store=cp_store, delay_sec=0.0
            )
            r1 = await client.sync_options_history(
                start_date=date(2026, 12, 23),
                end_date=date(2026, 12, 24),
                symbols_filter={"RELIANCE"},
                strikes_each_side=5,
            )
            assert r1["dates_attempted"] == 2
            assert r1["dates_holiday_or_404"] == 1
            assert r1["rows_appended"] == 44  # 11 strikes * 2 CE/PE * 2 expiries

            # Re-running skips both dates from FO_OPTIONS checkpoint without HTTP hits
            hits_before = len(hits)
            r2 = await client.sync_options_history(
                start_date=date(2026, 12, 23),
                end_date=date(2026, 12, 24),
                symbols_filter={"RELIANCE"},
                strikes_each_side=5,
            )
            assert r2["dates_attempted"] == 0
            assert r2["dates_skipped_checkpoint"] == 2
            assert len(hits) == hits_before

    asyncio.run(_run())
    saved = cp_store.load()
    assert "2026-12-23" in saved["CM"]
    assert "2026-12-23" in saved["FO"]
    assert {"2026-12-23", "2026-12-24"}.issubset(saved["FO_OPTIONS"])
    hist = os_mod.read_options_history("RELIANCE")
    assert len(hist) == 44
