"""Tests for official NSE Clearing margin calculation (FOVOLT + C_VAR1) & position sizing."""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import backend.app.models.database as db_mod
import backend.app.routers.paper as paper_router
import backend.app.routers.risk as risk_router
from backend.app.core.config import settings
from backend.app.risk.nse_margin import (
    compute_nse_span_elm_pct,
    parse_nse_c_var1_dat,
    parse_nse_fovolt_csv,
    resolve_symbol_margin_rate,
    sync_official_nse_margins,
)
from backend.app.risk.sizer import calculate_position_size

SAMPLE_FOVOLT_CSV = (
    "Date, Symbol, Underlying Previous Day Close Price (A), Underlying Close Price (B), "
    "Underlying Log Returns (C) = LN(B/A), Previous Day Underlying Volatility (D), "
    "Current Day Underlying Daily Volatility (E), Underlying Annualised Volatility (F), "
    "Futures Previous Day Settlement Price (G), Futures Current Day Settlement Price (H), "
    "Futures Log Returns (I), Previous Day Futures Volatility (J), "
    "Current Day Futures Daily Volatility (K), Futures Annualised Volatility (L), "
    "Applicable Daily Volatility (M) = Max(E or K), Applicable Annualised Volatility (N)\n"
    "22-DEC-2026,ANGELONE,398.10,402.70,0.011489,0.026300,0.026279,0.502050,"
    "399.00,403.50,0.011215,0.026100,0.026079,0.498200,0.026279,0.502050\n"
    "22-DEC-2026,MCX,2110.00,2130.00,0.009434,0.024920,0.024912,0.475940,"
    "2115.00,2135.00,0.009412,0.024800,0.024792,0.473640,0.024912,0.475940\n"
    "22-DEC-2026,RELIANCE,1210.00,1212.00,0.001651,0.011000,0.011000,0.210154,"
    "1212.00,1214.00,0.001648,0.010900,0.010900,0.208244,0.011000,0.210154\n"
    "22-DEC-2026,NIFTY,24010.00,24050.00,0.001664,0.008690,0.008686,0.165945,"
    "24030.00,24070.00,0.001663,0.008650,0.008646,0.165180,0.008686,0.165945\n"
    "22-DEC-2026,BANKNIFTY,51200.00,51300.00,0.001951,0.010760,0.010752,0.205416,"
    "51250.00,51350.00,0.001949,0.010700,0.010692,0.204270,0.010752,0.205416\n"
)

SAMPLE_CVAR1_DAT = """10,NSE,22122026,6
20,ANGELONE,EQ,INE732I01013,16.98,0.00,16.98,3.50,0.00,20.48
20,ANGELONE,BE,INE732I01013,35.00,0.00,35.00,3.50,0.00,38.50
20,MCX,EQ,INE745G01035,16.15,0.00,16.15,3.50,0.00,19.65
20,RELIANCE,EQ,INE002A01018,9.46,0.00,9.46,3.50,0.00,12.96
20,ONLYCASH,EQ,INE999X01019,18.20,0.00,18.20,3.50,0.00,21.70
"""


class TestNseClearingMarginParsersAndSync:
    """Verify official NSE Clearing FOVOLT + C_VAR1 parsing and SQLite caching."""

    def test_parse_c_var1_prefers_eq_and_enforces_20pct_sebi_floor(self) -> None:
        parsed = parse_nse_c_var1_dat(SAMPLE_CVAR1_DAT)
        assert parsed["ANGELONE"]["var_pct"] == pytest.approx(16.98)
        assert parsed["ANGELONE"]["elm_pct"] == pytest.approx(3.50)
        assert parsed["ANGELONE"]["cash_upfront_pct"] == pytest.approx(20.48)
        # Should ignore higher BE series override when EQ is already parsed
        assert parsed["ANGELONE"]["total_pct"] == pytest.approx(20.48)
        # RELIANCE VaR+ELM (12.96%) -> floored to SEBI 20.0% upfront minimum
        assert parsed["RELIANCE"]["cash_upfront_pct"] == pytest.approx(20.00)
        assert parsed["MCX"]["cash_upfront_pct"] == pytest.approx(20.00)
        assert parsed["ONLYCASH"]["cash_upfront_pct"] == pytest.approx(21.70)

    def test_parse_fovolt_and_compute_span_elm(self) -> None:
        vols = parse_nse_fovolt_csv(SAMPLE_FOVOLT_CSV)
        assert vols["ANGELONE"] == pytest.approx(0.026279)
        assert vols["NIFTY"] == pytest.approx(0.008686)

        # ANGELONE Stock Futures: max(14.2%, 6*sqrt(2)*2.6279%) + 3.5% ELM
        span_a, elm_a, tot_a = compute_nse_span_elm_pct("ANGELONE", vols["ANGELONE"])
        expected_span = round(6.0 * math.sqrt(2.0) * 0.026279 * 100.0, 2)
        assert span_a == pytest.approx(expected_span)
        assert elm_a == pytest.approx(3.50)
        assert tot_a == pytest.approx(round(expected_span + 3.50, 2))

        # RELIANCE low vol -> floored at Stock 14.20% + 3.50% = 17.70%
        span_r, elm_r, tot_r = compute_nse_span_elm_pct("RELIANCE", vols["RELIANCE"])
        assert span_r == pytest.approx(14.20)
        assert elm_r == pytest.approx(3.50)
        assert tot_r == pytest.approx(17.70)

        # NIFTY Index Futures -> floored at Index 9.30% + 2.00% = 11.30%
        span_n, elm_n, tot_n = compute_nse_span_elm_pct("NIFTY", vols["NIFTY"])
        assert span_n == pytest.approx(9.30)
        assert elm_n == pytest.approx(2.00)
        assert tot_n == pytest.approx(11.30)

    def test_sync_official_nse_margins_and_resolve_fno_vs_cash(self, tmp_path: Path) -> None:
        db_file = tmp_path / "margins.db"

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "FOVOLT_22122026.csv" in u:
                return httpx.Response(200, text=SAMPLE_FOVOLT_CSV)
            if "C_VAR1_22122026_6.DAT" in u:
                return httpx.Response(200, text=SAMPLE_CVAR1_DAT)
            return httpx.Response(404, text="Not found")

        summary = sync_official_nse_margins(
            db_path=db_file,
            reference_date=date(2026, 12, 22),
            transport=httpx.MockTransport(handler),
        )
        assert summary["symbols_synced"] == 6
        assert summary["fno_symbols_count"] == 5
        assert summary["cash_symbols_count"] == 4

        angel_fno = resolve_symbol_margin_rate(
            symbol="ANGELONE", segment="FNO", db_path=db_file
        )
        assert angel_fno.active_margin_pct == pytest.approx(25.80)
        assert angel_fno.fno_span_pct == pytest.approx(22.30)
        assert angel_fno.fno_elm_pct == pytest.approx(3.50)
        assert angel_fno.cash_upfront_pct == pytest.approx(20.48)

        angel_cash = resolve_symbol_margin_rate(
            symbol="ANGELONE", segment="CASH", db_path=db_file
        )
        assert angel_cash.active_margin_pct == pytest.approx(100.0)
        assert angel_cash.cash_upfront_pct == pytest.approx(20.48)

        nifty_fno = resolve_symbol_margin_rate(
            symbol="NIFTY", segment="FNO", db_path=db_file
        )
        assert nifty_fno.active_margin_pct == pytest.approx(11.30)


class TestSizerMarginVsRiskSeparation:
    """Verify F&O ~11-26% margin vs Cash 100% CNC separation + dynamic 1R rules."""

    def test_angelone_fno_margin_affordable_but_1r_exceeded_vs_cash_approved(self) -> None:
        # Exact scenario from screenshot: ANGELONE Entry 395.25, SL 381.85, Lot 2500, Cap ₹10L
        res_fno = calculate_position_size(
            segment="FNO",
            symbol="ANGELONE",
            total_capital=1_000_000.0,
            one_r_rupees=1_000_000.0 / 520.0,  # Conservative 21% tier (~₹1,923)
            size_multiplier=1.0,
            entry_price=395.25,
            stop_loss=381.85,
            lot_size=2500,
            fno_margin_pct=25.80,
            cash_upfront_margin_pct=20.48,
            margin_source="NSE_CLEARING_FOVOLT_CVAR1",
        )
        assert res_fno.approved is False
        assert res_fno.rejection_reason == "OVERSIZED_FOR_ACCOUNT_CAPITAL"
        assert res_fno.margin_affordable is True
        assert res_fno.one_lot_margin == pytest.approx(395.25 * 2500 * 0.258, abs=1.0)
        assert res_fno.one_lot_risk == pytest.approx(33_500.0)
        assert res_fno.warning is not None
        assert "NSE Margin is affordable" in res_fno.warning
        assert "1-lot SL risk" in res_fno.warning

        # Same trade in CASH CNC (100% delivery): sizes exact 1R shares cleanly!
        res_cash = calculate_position_size(
            segment="CASH",
            symbol="ANGELONE",
            total_capital=1_000_000.0,
            one_r_rupees=1_000_000.0 / 520.0,
            size_multiplier=1.0,
            entry_price=395.25,
            stop_loss=381.85,
            lot_size=1,
            cash_upfront_margin_pct=20.48,
            margin_source="NSE_CLEARING_FOVOLT_CVAR1",
        )
        assert res_cash.approved is True
        assert res_cash.total_qty == 143
        assert res_cash.margin_pct == pytest.approx(100.0)
        assert res_cash.cash_upfront_pct == pytest.approx(20.48)
        assert res_cash.margin_required == pytest.approx(143 * 395.25)

    def test_insufficient_margin_for_1_lot_distinct_rejection_and_margin_cap(self) -> None:
        # Tight 0.50 SL so 1R covers SL risk (₹1,250 <= ₹2,000), but margin ₹2.55L > ₹1.5L capital
        no_margin = calculate_position_size(
            segment="FNO",
            symbol="ANGELONE",
            total_capital=150_000.0,
            one_r_rupees=2_000.0,
            size_multiplier=1.0,
            entry_price=395.25,
            stop_loss=394.75,
            lot_size=2500,
            fno_margin_pct=25.80,
            margin_source="NSE_CLEARING_FOVOLT_CVAR1",
        )
        assert no_margin.approved is False
        assert no_margin.rejection_reason == "INSUFFICIENT_MARGIN_FOR_1_LOT"
        assert no_margin.margin_affordable is False

        # Capital ₹4L fits 1 lot margin (₹2.55L) but NOT 2 lots (₹5.10L) even if 1R allows 4 lots
        capped = calculate_position_size(
            segment="FNO",
            symbol="ANGELONE",
            total_capital=400_000.0,
            one_r_rupees=10_000.0,
            size_multiplier=1.0,
            entry_price=395.25,
            stop_loss=394.25,
            lot_size=2500,
            fno_margin_pct=25.80,
            margin_source="NSE_CLEARING_FOVOLT_CVAR1",
        )
        assert capped.approved is True
        assert capped.lots_count == 1
        assert capped.split_mode == "SINGLE_LOT_FALLBACK"
        assert capped.warning is not None
        assert "Capped at 1 lot by NSE Margin" in capped.warning


class TestMarginApiEndpointsAndDynamicCapital:
    """Verify FastAPI /risk/size-preview dynamic capital/mode, /screener/margins & /paper/stage."""

    def test_size_preview_dynamic_capital_dedicated_mode_and_paper_stage(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db_file = tmp_path / "api_margins.db"
        monkeypatch.setattr(settings.sqlite, "db_path", str(db_file))
        test_engine = create_async_engine(
            f"sqlite+aiosqlite:///{db_file}",
            pool_size=1,
            max_overflow=0,
        )
        test_maker = async_sessionmaker(
            test_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        monkeypatch.setattr(db_mod, "_async_engine", test_engine)
        monkeypatch.setattr(db_mod, "AsyncSessionLocal", test_maker)
        monkeypatch.setattr(risk_router, "AsyncSessionLocal", test_maker)
        monkeypatch.setattr(paper_router, "AsyncSessionLocal", test_maker)

        from backend.data.fno_lots import parse_nse_fo_mktlots_csv, upsert_fno_lot_sizes

        sample_lots = "UNDERLYING,SYMBOL,DEC-26,JAN-27\nAngel One Limited,ANGELONE,2500,2500\n"
        upsert_fno_lot_sizes(parse_nse_fo_mktlots_csv(sample_lots), db_path=db_file)

        def handler(request: httpx.Request) -> httpx.Response:
            u = str(request.url)
            if "FOVOLT_" in u:
                return httpx.Response(200, text=SAMPLE_FOVOLT_CSV)
            if "C_VAR1_" in u:
                return httpx.Response(200, text=SAMPLE_CVAR1_DAT)
            return httpx.Response(404)

        sync_official_nse_margins(
            db_path=db_file,
            reference_date=date(2026, 12, 22),
            transport=httpx.MockTransport(handler),
        )

        from backend.app.main import create_app

        app = create_app(auto_connect_broker=False)

        with TestClient(app, base_url="http://127.0.0.1:8000") as client:
            csrf = client.get("/api/v1/system/session").json()["csrf_token"]
            headers = {"Origin": "http://127.0.0.1:8000", "X-QuantPulse-Token": csrf}

            # 1. Inspect resolved NSE margin endpoint
            m_resp = client.get("/api/v1/screener/margins/ANGELONE?segment=FNO")
            assert m_resp.status_code == 200
            m_data = m_resp.json()
            assert m_data["fno_margin_pct"] == pytest.approx(25.80)
            assert m_data["cash_delivery_pct"] == pytest.approx(100.0)
            assert m_data["cash_upfront_pct"] == pytest.approx(20.48)

            # 2. First preview at ₹10L Conservative -> DB row initialized at ₹10L
            p1 = client.post(
                "/api/v1/risk/size-preview",
                json={
                    "symbol": "ANGELONE",
                    "segment": "FNO",
                    "entry_price": 395.25,
                    "stop_loss": 381.85,
                    "total_capital": 1_000_000.0,
                    "risk_capital_mode": "CONSERVATIVE",
                },
                headers=headers,
            ).json()
            assert p1["approved"] is False
            assert p1["rejection_reason"] == "OVERSIZED_FOR_ACCOUNT_CAPITAL"
            assert p1["margin_affordable"] is True
            assert p1["margin_pct"] == pytest.approx(25.80)

            # 3. Dynamically edit capital -> ₹18L in DEDICATED_RISK mode (1R = 18L / 52 = ₹34,615)
            # Verifies no stale DB total_capital bug!
            p2 = client.post(
                "/api/v1/risk/size-preview",
                json={
                    "symbol": "ANGELONE",
                    "segment": "FNO",
                    "entry_price": 395.25,
                    "stop_loss": 381.85,
                    "total_capital": 1_800_000.0,
                    "risk_capital_mode": "DEDICATED_RISK",
                },
                headers=headers,
            ).json()
            assert p2["approved"] is True
            assert p2["lots_count"] == 1
            assert p2["total_qty"] == 2500
            assert p2["margin_required"] == pytest.approx(254_936.25)
            assert p2["sl_risk_rupees"] == pytest.approx(33_500.0)
            assert p2["effective_r_rupees"] == pytest.approx(1_800_000.0 / 52.0, rel=1e-3)

            # 4. Stage paper order with DEDICATED_RISK on ₹18L -> succeeds with FNO margin!
            st = client.post(
                "/api/v1/paper/stage",
                json={
                    "symbol": "ANGELONE",
                    "segment": "FNO",
                    "direction": "LONG",
                    "order_type": "BUY_STOP",
                    "trigger_price": 395.25,
                    "initial_sl": 381.85,
                    "total_capital": 1_800_000.0,
                    "risk_capital_mode": "DEDICATED_RISK",
                },
                headers=headers,
            )
            assert st.status_code == 200
            assert st.json()["status"] == "PENDING"

            # 5. System health surfaces nse_margin_rates_count
            health = client.get("/api/v1/system/health").json()
            assert health["nse_margin_rates_count"] == 6
            assert health["nse_margin_trade_date"] == "2026-12-22"
