"""Integration & regression tests for Catalog API, Rank Audit, and F&O Backtest Fixes."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.app.backtest.engine import BacktestEngine
from backend.app.core.config import settings
from backend.app.main import create_app
from backend.app.storage.csv_importer import resample_1d_to_htf
from backend.app.storage.parquet_store import read_candles, write_candles
from backend.app.strategy.sahil_5param import StyleProfile


def _make_trending_swing_1d(n: int = 240, *, start_date_str: str = "2020-01-01") -> pd.DataFrame:
    """Create deterministic daily OHLCV bars with clean swings & Hammer reversals."""
    rng = np.random.default_rng(7)
    base = datetime.fromisoformat(f"{start_date_str}T03:45:00+00:00")
    rows: list[dict[str, object]] = []
    px = 200.0
    day_offset = 0
    for i in range(n):
        while (base + timedelta(days=day_offset)).weekday() >= 5:
            day_offset += 1
        t_open = base + timedelta(days=day_offset)
        day_offset += 1
        # Steady uptrend punctuated by sharp 3-bar pullbacks then Hammer bounce
        cycle = i % 22
        if cycle in (16, 17, 18):
            chg = -3.2
        elif cycle == 19:
            chg = 1.1
        else:
            chg = 1.45 + float(rng.normal(0.0, 0.25))
        o_px = round(px, 2)
        c_px = round(max(10.0, o_px + chg), 2)
        h_px = round(max(o_px, c_px) + 1.8, 2)
        l_px = round(min(o_px, c_px) - (5.5 if cycle == 19 else 1.4), 2)
        if cycle == 19:
            # Classic bullish Hammer near bar close for price action confirmation
            o_px = round(max(o_px, c_px) - 0.5, 2)
            c_px = round(o_px + 0.6, 2)
            h_px = round(c_px + 0.2, 2)
            l_px = round(o_px - 6.0, 2)
        rows.append(
            {
                "bar_open_time": t_open.astimezone(UTC),
                "bar_close_time": (t_open + timedelta(hours=6, minutes=15)).astimezone(UTC),
                "open": o_px,
                "high": h_px,
                "low": l_px,
                "close": c_px,
                "volume": int(450_000 + i * 2500),
                "oi": 0,
                "is_closed": True,
                "source": "GROWW_HIST",
            }
        )
        px = c_px
    return pd.DataFrame(rows)


class TestCatalogEndpointsAndRankAudit:
    def test_catalog_strategies_and_indicators_introspection(self) -> None:
        client = TestClient(create_app(), base_url="http://127.0.0.1:8000")

        s_resp = client.get("/api/catalog/strategies")
        assert s_resp.status_code == 200
        s_data = s_resp.json()
        assert s_data["count"] == 8
        keys = {s["key"] for s in s_data["strategies"]}
        assert keys == {
            "sahil_5param",
            "master_mtf_custom",
            "gfs_standard",
            "gfs_advance",
            "adx_3atr_swing",
            "mod_bb_pullback",
            "range_retest",
            "ema_score_leader",
        }
        for strat in s_data["strategies"]:
            assert len(strat["entry_rules"]) >= 2
            assert len(strat["stop_loss_rules"]) >= 1
            assert len(strat["target_rules"]) >= 1
            assert len(strat["supported_modes"]) == 4

        i_resp = client.get("/api/catalog/indicators")
        assert i_resp.status_code == 200
        i_data = i_resp.json()
        assert i_data["count"] >= 10
        by_id = {ind["id"]: ind for ind in i_data["indicators"]}
        assert "ema_20" in by_id
        assert "rsi" in by_id
        assert "bb_mod" in by_id
        assert "(" in by_id["rsi"]["python_signature"]

        # Alias /api/v1/catalog/* matches identically
        assert client.get("/api/v1/catalog/strategies").json()["count"] == 8
        assert client.get("/api/v1/catalog/indicators").json()["count"] == i_data["count"]

    def test_universe_presets_rank_audit_and_chart_params(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        df = _make_trending_swing_1d(n=210, start_date_str="2025-01-01")
        for sym in ("RELIANCE", "MCX", "TCS"):
            write_candles(df, exchange="NSE", segment="FNO", interval="1D", symbol=sym)
            write_candles(
                resample_1d_to_htf(df, "1W"),
                exchange="NSE",
                segment="FNO",
                interval="1W",
                symbol=sym,
            )
            write_candles(
                resample_1d_to_htf(df, "1M"),
                exchange="NSE",
                segment="FNO",
                interval="1M",
                symbol=sym,
            )

        client = TestClient(create_app(), base_url="http://127.0.0.1:8000")
        csrf = client.get("/api/v1/system/session").json()["csrf_token"]
        headers = {"Origin": "http://127.0.0.1:8000", "X-QuantPulse-Token": csrf}

        n50 = client.get("/api/v1/screener/universe?preset=NIFTY_50&limit=50")
        assert n50.status_code == 200
        assert "RELIANCE" in n50.json()["symbols"]
        assert "MCX" not in n50.json()["symbols"]

        all_fno = client.get("/api/v1/screener/universe?preset=ALL_FNO&limit=50")
        assert all_fno.status_code == 200
        assert set(all_fno.json()["symbols"]) == {"MCX", "RELIANCE", "TCS"}

        scan = client.post(
            "/api/v1/screener/scan",
            json={
                "symbols": ["MCX", "RELIANCE"],
                "segment": "FNO",
                "strategy_key": "sahil_5param",
                "style_profile": "swing_core",
                "directions": ["LONG", "SHORT"],
                "persist": False,
            },
            headers=headers,
        )
        assert scan.status_code == 200
        rows = scan.json()["signals"]
        assert len(rows) == 4
        for row in rows:
            assert isinstance(row["rank_audit"], list)
            assert len(row["rank_audit"]) == 5
            assert row["trigger_date_ist"] is not None
            assert row["trigger_time_ist"] is not None
            assert row["next_session_date_ist"] is not None
            assert row["entry_window_label"] is not None

        chart = client.get(
            "/api/v1/charts/NSE/FNO/1D/MCX?limit=120&rsi_period=14&bb_std=2.0&ema_fast=10&ema_slow=30"
        )
        assert chart.status_code == 200
        cdata = chart.json()
        assert cdata["params"]["rsi_period"] == 14
        assert cdata["params"]["bb_std"] == 2.0
        assert "ema200" in cdata["candles"][-1]
        assert "sma20" in cdata["candles"][-1]
        assert cdata["latest_trigger_date_ist"] is not None
        assert "IST" in str(cdata["latest_trigger_time_ist"])
        assert "Next Open" in str(cdata["entry_window_label"])
        assert cdata["candles"][-1]["trigger_date_ist"] is not None

        # Direct unit check on Friday -> Monday next-session skip
        from backend.app.core.time_utils import build_trigger_date_meta

        fri_meta = build_trigger_date_meta("2026-12-18T10:00:00+00:00", interval="1D")
        assert fri_meta["trigger_date_ist"] == "2026-12-18"
        assert fri_meta["trigger_time_ist"] == "15:30 IST"
        assert fri_meta["next_session_date_ist"] == "2026-12-21"
        assert "21 Dec 2026" in str(fri_meta["entry_window_label"])


class TestBacktestDiagnosticAndCashFallback:
    def test_ipo_listing_clamp_oversized_lot_fallback_and_eod_route(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        # Simulate a post-2020 IPO (like KALYANKJIL listed 2021-03-26)
        df = _make_trending_swing_1d(n=260, start_date_str="2021-03-26")
        write_candles(df, exchange="NSE", segment="FNO", interval="1D", symbol="IPO2021")
        write_candles(
            resample_1d_to_htf(df, "1W"),
            exchange="NSE",
            segment="FNO",
            interval="1W",
            symbol="IPO2021",
        )

        engine = BacktestEngine()
        # Strict oversized lot (1350 shares -> 1 lot risk >> 1R)
        strict_res = engine.run(
            symbol="IPO2021",
            segment="FNO",
            strategy_key="adx_3atr_swing",
            style=StyleProfile.SWING_CORE,
            trend_df=df,
            momentum_df=df,
            exec_df=df,
            initial_capital=1_000_000.0,
            lot_size=1350,
            mc_runs=1_000,
            start_date=date(2020, 1, 1),
            cash_fallback_on_oversized=False,
        )
        diag_strict = strict_res.overview["diagnostic"]
        assert diag_strict["first_available_date"] == "2021-03-26"
        assert diag_strict["clamped_start_date"] > "2021-03-26"
        assert any("clamped" in w.lower() for w in strict_res.warnings)

        # Same data with auto Cash-Equivalent Fallback enabled
        fb_res = engine.run(
            symbol="IPO2021",
            segment="FNO",
            strategy_key="adx_3atr_swing",
            style=StyleProfile.SWING_CORE,
            trend_df=df,
            momentum_df=df,
            exec_df=df,
            initial_capital=1_000_000.0,
            lot_size=1350,
            mc_runs=1_000,
            start_date=date(2020, 1, 1),
            cash_fallback_on_oversized=True,
        )
        diag_fb = fb_res.overview["diagnostic"]
        if diag_fb["signals_fired"] > 0:
            assert fb_res.overview["total_trades"] > 0
            assert diag_fb["sizing_mode"] == "CASH_EQUIVALENT_FALLBACK"

        # Test FastAPI EOD fallback route when 1H Parquet is missing
        client = TestClient(create_app(), base_url="http://127.0.0.1:8000")
        csrf = client.get("/api/v1/system/session").json()["csrf_token"]
        headers = {"Origin": "http://127.0.0.1:8000", "X-QuantPulse-Token": csrf}

        bt_resp = client.post(
            "/api/v1/backtest/run",
            json={
                "symbol": "IPO2021",
                "exchange": "NSE",
                "segment": "FNO",
                "strategy_key": "adx_3atr_swing",
                "style_profile": "swing_core",
                "start_date": "2020-01-01",
                "cash_fallback_on_oversized": True,
                "mc_runs": 1000,
            },
            headers=headers,
        )
        assert bt_resp.status_code == 200
        body = bt_resp.json()
        assert body["overview"]["data_mode"] == "POSITIONAL_EOD_FALLBACK"
        assert body["overview"]["diagnostic"]["first_available_date"] == "2021-03-26"

        bad_strat = client.post(
            "/api/v1/backtest/run",
            json={
                "symbol": "IPO2021",
                "exchange": "NSE",
                "segment": "FNO",
                "strategy_key": "bogus_strategy",
                "mc_runs": 1000,
            },
            headers=headers,
        )
        assert bad_strat.status_code == 422

    def test_real_lake_critical_fno_symbols_non_crashing(self) -> None:
        """Smoke check real MCX, KALYANKJIL, RELIANCE, BAJFINANCE, TCS when local lake exists."""
        from backend.app.routers.backtest import _load_mtf_frames
        from backend.data.fno_lots import resolve_contract_lot_size

        sample = read_candles("NSE", "FNO", "1D", "RELIANCE")
        if sample.empty:
            pytest.skip("Local F&O Parquet lake not populated in this environment.")

        engine = BacktestEngine()
        for sym in ("MCX", "KALYANKJIL", "RELIANCE", "BAJFINANCE", "TCS"):
            t_df, m_df, e_df, eod_fb, *_ = _load_mtf_frames(
                "NSE", "FNO", sym, StyleProfile.SWING_CORE
            )
            lot, _, _ = resolve_contract_lot_size(symbol=sym, segment="FNO")
            res = engine.run(
                symbol=sym,
                segment="FNO",
                strategy_key="sahil_5param",
                style=StyleProfile.SWING_CORE,
                trend_df=t_df,
                momentum_df=m_df,
                exec_df=e_df,
                initial_capital=1_000_000.0,
                lot_size=lot,
                mc_runs=1_000,
                start_date=date(2020, 1, 1),
                cash_fallback_on_oversized=True,
                eod_fallback_used=eod_fb,
            )
            assert res.overview["symbol"] == sym
            assert res.overview["total_trades"] > 0, f"{sym} produced 0 trades unexpectedly!"
