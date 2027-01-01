"""Unit tests for Phase 1 & 2: BaseMarketDataProvider, NSE Bhavcopy & split detector.

All HTTP calls are mocked via httpx.MockTransport (zero live network in pytest).
"""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pandas as pd
import pytest

from backend.app.brokers.base import BaseBrokerAdapter, BaseMarketDataProvider
from backend.app.brokers.mock_adapter import MockBrokerAdapter
from backend.app.brokers.nse_bhavcopy_adapter import (
    SOURCE_TAG,
    BhavcopyCheckpointStore,
    NSEBhavcopyClient,
    build_cm_bhavcopy_url,
    build_fo_bhavcopy_url,
    parse_cm_bhavcopy_zip,
    parse_fo_bhavcopy_zip,
)
from backend.app.core.config import settings
from backend.app.storage.corporate_actions import (
    detect_split_bonus_events,
    summarize_recent_corporate_action_warning,
)
from backend.app.storage.csv_importer import resample_1d_to_htf
from backend.app.storage.parquet_store import read_candles


def _make_zip(csv_name: str, content: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(csv_name, content)
    return buf.getvalue()


class TestProviderAbstractionAndUrls:
    def test_base_broker_adapter_inherits_market_data_provider(self) -> None:
        assert issubclass(BaseBrokerAdapter, BaseMarketDataProvider)
        adapter = MockBrokerAdapter()
        assert isinstance(adapter, BaseMarketDataProvider)
        assert adapter.capabilities.supports_eod is True

    def test_legacy_vs_udiff_url_transition(self) -> None:
        legacy_dt = date(2024, 7, 5)
        udiff_dt = date(2024, 7, 8)
        assert "cm05JUL2024bhav.csv.zip" in build_cm_bhavcopy_url(legacy_dt)
        assert "fo05JUL2024bhav.csv.zip" in build_fo_bhavcopy_url(legacy_dt)
        assert "BhavCopy_NSE_CM_0_0_0_20240708_F_0000.csv.zip" in build_cm_bhavcopy_url(udiff_dt)
        assert "BhavCopy_NSE_FO_0_0_0_20240708_F_0000.csv.zip" in build_fo_bhavcopy_url(udiff_dt)


class TestBhavcopyParsingAndSync:
    def test_parse_legacy_and_udiff_cm_and_fo_zips(self) -> None:
        legacy_cm = _make_zip(
            "cm05JUL2024bhav.csv",
            "SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,TOTTRDQTY,TIMESTAMP\n"
            "RELIANCE,EQ,3100,3150,3090,3140,4500000,05-JUL-2024\n"
            "RELIANCE,BE,3100,3150,3090,3140,1000,05-JUL-2024\n",
        )
        parsed_cm_leg = parse_cm_bhavcopy_zip(legacy_cm, date(2024, 7, 5))
        assert set(parsed_cm_leg.keys()) == {"RELIANCE"}
        assert parsed_cm_leg["RELIANCE"]["volume"] == 4_500_000
        assert parsed_cm_leg["RELIANCE"]["source"] == SOURCE_TAG

        udiff_cm = _make_zip(
            "BhavCopy_NSE_CM_0_0_0_20240708_F_0000.csv",
            "TradDt,TckrSymb,SctySrs,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol\n"
            "2024-07-08,TCS,EQ,4000,4050,3980,4030,2200000\n"
            "2024-07-08,TCS,BL,4000,4000,4000,4000,500\n",
        )
        parsed_cm_u = parse_cm_bhavcopy_zip(udiff_cm, date(2024, 7, 8))
        assert parsed_cm_u["TCS"]["close"] == 4030.0
        assert parsed_cm_u["TCS"]["oi"] is None

        # Near-month selection on Legacy FO + OPEN_INT
        legacy_fo = _make_zip(
            "fo05JUL2024bhav.csv",
            "INSTRUMENT,SYMBOL,EXPIRY_DT,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,CONTRACTS,OPEN_INT\n"
            "FUTSTK,SBIN,29-AUG-2024,XX,860,870,855,865,1000,900000\n"
            "FUTSTK,SBIN,25-JUL-2024,XX,850,860,845,858,5000,2500000\n"
            "OPTSTK,SBIN,25-JUL-2024,CE,10,12,9,11,900,100000\n",
        )
        parsed_fo_leg = parse_fo_bhavcopy_zip(legacy_fo, date(2024, 7, 5))
        assert set(parsed_fo_leg.keys()) == {"SBIN"}
        assert parsed_fo_leg["SBIN"]["close"] == 858.0
        assert parsed_fo_leg["SBIN"]["oi"] == 2_500_000

        udiff_fo = _make_zip(
            "BhavCopy_NSE_FO_0_0_0_20240708_F_0000.csv",
            "TradDt,FinInstrmTp,TckrSymb,XpryDt,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol,OpnIntrst\n"
            "2024-07-08,STF,SBIN,2024-08-29,870,880,865,875,2000,800000\n"
            "2024-07-08,STF,SBIN,2024-07-25,860,868,852,864,6000,2600000\n"
            "2024-07-08,STO,SBIN,2024-07-25,10,12,8,9,500,150000\n",
        )
        parsed_fo_u = parse_fo_bhavcopy_zip(udiff_fo, date(2024, 7, 8))
        assert parsed_fo_u["SBIN"]["close"] == 864.0
        assert parsed_fo_u["SBIN"]["oi"] == 2_600_000

    def test_parse_cm_and_fo_drops_nonpositive_ohlc_settlement_rows(self) -> None:
        udiff_cm = _make_zip(
            "BhavCopy_NSE_CM_0_0_0_20261224_F_0000.csv",
            "TradDt,TckrSymb,SctySrs,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol\n"
            "2026-12-24,DEADSTK,EQ,0,0,0,100.0,0\n"
            "2026-12-24,LIVESTK,EQ,100,102,99,101,50000\n",
        )
        parsed_cm = parse_cm_bhavcopy_zip(udiff_cm, date(2026, 12, 24))
        assert set(parsed_cm.keys()) == {"LIVESTK"}

        udiff_fo = _make_zip(
            "BhavCopy_NSE_FO_0_0_0_20261224_F_0000.csv",
            "TradDt,FinInstrmTp,TckrSymb,XpryDt,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol,OpnIntrst\n"
            "2026-12-24,IDF,NIFTYFPI,2026-12-29,0,0,0,1606.9,0,100\n"
            "2026-12-24,IDF,NIFTY,2026-12-29,25500,25600,25400,25550,12000,900000\n",
        )
        parsed_fo = parse_fo_bhavcopy_zip(udiff_fo, date(2026, 12, 24))
        assert set(parsed_fo.keys()) == {"NIFTY"}

    async def test_sync_date_range_handles_holidays_checkpoints_and_htf_rebuild(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        cm_zip = _make_zip(
            "BhavCopy_NSE_CM_0_0_0_20240708_F_0000.csv",
            "TradDt,TckrSymb,SctySrs,OpnPric,HghPric,LwPric,ClsPric,TtlTradgVol\n"
            "2024-07-08,INFY,EQ,1600,1640,1590,1630,1500000\n",
        )

        def _handler(req: httpx.Request) -> httpx.Response:
            if "20240708" in str(req.url):
                return httpx.Response(200, content=cm_zip)
            return httpx.Response(404)

        ckpt = BhavcopyCheckpointStore(path=tmp_path / "data" / "bhavcopy_state.json")
        async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http:
            client = NSEBhavcopyClient(
                http_client=http, checkpoint_store=ckpt, delay_sec=0.0
            )
            rep1 = await client.sync_date_range(
                start_date=date(2024, 7, 8),
                end_date=date(2024, 7, 9),
                segments=("CM",),
                symbols_filter={"INFY"},
                rebuild_htf=True,
            )
            assert rep1.dates_attempted == 2
            assert rep1.dates_holiday_or_404 == 1
            assert rep1.rows_written_cm == 1
            assert len(read_candles("NSE", "CASH", "1D", "INFY")) == 1
            assert len(read_candles("NSE", "CASH", "1W", "INFY")) == 1
            assert len(read_candles("NSE", "CASH", "1M", "INFY")) == 1

            # Second run skips checkpointed dates completely
            rep2 = await client.sync_date_range(
                start_date=date(2024, 7, 8),
                end_date=date(2024, 7, 9),
                segments=("CM",),
                symbols_filter={"INFY"},
                rebuild_htf=False,
            )
            assert rep2.dates_attempted == 0
            assert rep2.dates_skipped_checkpoint == 2

    async def test_recent_404_is_not_permanently_checkpointed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
        today = date.today()
        yesterday = today - timedelta(days=1)

        def _always_404(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(404)

        ckpt = BhavcopyCheckpointStore(path=tmp_path / "data" / "bhavcopy_state.json")
        async with httpx.AsyncClient(transport=httpx.MockTransport(_always_404)) as http:
            client = NSEBhavcopyClient(
                http_client=http, checkpoint_store=ckpt, delay_sec=0.0
            )
            rep = await client.sync_date_range(
                start_date=yesterday,
                end_date=today,
                segments=("CM", "FO"),
                rebuild_htf=False,
            )
        assert rep.dates_holiday_or_404 >= 1
        saved = ckpt.load()
        assert yesterday.isoformat() not in saved.get("FO", set())
        assert today.isoformat() not in saved.get("FO", set())
        assert yesterday.isoformat() not in saved.get("CM", set())
        assert today.isoformat() not in saved.get("CM", set())
        assert any(item.startswith(("CM:", "FO:")) for item in rep.unpublished_dates)

    def test_udiff_options_ttl_tradg_vol_stays_in_contracts(self) -> None:
        from backend.app.brokers.nse_bhavcopy_adapter import parse_fo_options_bhavcopy_zip

        raw = _make_zip(
            "BhavCopy_NSE_FO_0_0_0_20261231_F_0000.csv",
            "TradDt,FinInstrmTp,TckrSymb,XpryDt,StrkPric,OptnTp,"
            "OpnPric,HghPric,LwPric,ClsPric,SttlmPric,OpnIntrst,TtlTradgVol,NewBrdLotQty\n"
            "2026-12-31,STO,RELIANCE,2027-01-25,1260.00,PE,"
            "59.30,59.30,53.15,53.30,53.30,143500,33,500\n",
        )
        df = parse_fo_options_bhavcopy_zip(raw, date(2026, 12, 31))
        assert len(df) == 1
        assert int(df.iloc[0]["volume"]) == 33
        assert int(df.iloc[0]["volume_contracts"]) == 33
        assert int(df.iloc[0]["lot_size"]) == 500

    @pytest.mark.asyncio
    async def test_sync_date_range_self_heals_missing_fo_options_and_reports_status(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.app.brokers.nse_bhavcopy_adapter import get_bhavcopy_sync_status
        from backend.app.storage import options_store as os_mod

        monkeypatch.setattr(os_mod, "_options_dir", lambda: tmp_path / "options")
        monkeypatch.setattr(
            "backend.app.brokers.nse_bhavcopy_adapter.append_candles",
            lambda *args, **kwargs: 1,
        )
        os_mod.clear_options_cache()

        target_dt = date(2026, 12, 29)
        ckpt = BhavcopyCheckpointStore(tmp_path / "ckpt.json")
        # FO is already marked done, but FO_OPTIONS is missing -> must re-fetch & heal!
        ckpt.save(
            {
                "CM": {target_dt.isoformat()},
                "FO": {target_dt.isoformat()},
                "FO_OPTIONS": set(),
            }
        )

        fo_zip = _make_zip(
            "BhavCopy_NSE_FO_0_0_0_20261229_F_0000.csv",
            "TradDt,FinInstrmTp,TckrSymb,XpryDt,StrkPric,OptnTp,"
            "OpnPric,HghPric,LwPric,ClsPric,SttlmPric,OpnIntrst,TtlTradgVol,NewBrdLotQty\n"
            "2026-12-29,STF,RELIANCE,2027-01-25,0,,1225,1235,1218,1232,1232,5000000,19959,500\n"
            "2026-12-29,STO,RELIANCE,2027-01-25,1230,CE,35,40,32,38,38,3719000,12467,500\n",
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=fo_zip)

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_cli:
            client = NSEBhavcopyClient(
                http_client=http_cli, checkpoint_store=ckpt, delay_sec=0.0
            )
            rep = await client.sync_date_range(
                start_date=target_dt,
                end_date=target_dt,
                segments=("FO",),
                rebuild_htf=False,
            )

        assert rep.rows_written_options == 1
        assert rep.latest_checkpoint_options == target_dt.isoformat()
        assert rep.options_snapshot_date == target_dt.isoformat()
        status = get_bhavcopy_sync_status(ckpt)
        assert status["latest_checkpoint_fo"] == target_dt.isoformat()
        assert status["latest_checkpoint_options"] == target_dt.isoformat()


class TestCorporateActionSplitDetectorAndDailyResample:
    def test_detects_recent_vs_old_split_and_ignores_normal_drops(self) -> None:
        t0 = datetime(2024, 1, 1, 3, 45, tzinfo=UTC)
        # 70 daily bars: normal -8% drop at bar 20 (ignored), 2:1 split at bar 65 (recent)
        closes = [1000.0] * 70
        closes[20] = 920.0
        for i in range(21, 65):
            closes[i] = 950.0
        for i in range(65, 70):
            closes[i] = 475.0  # 2:1 split

        df = pd.DataFrame(
            {
                "bar_open_time": [t0 + timedelta(days=i) for i in range(70)],
                "bar_close_time": [t0 + timedelta(days=i, hours=6) for i in range(70)],
                "open": closes,
                "high": [c * 1.01 for c in closes],
                "low": [c * 0.99 for c in closes],
                "close": closes,
                "volume": [10_000] * 70,
                "oi": [None] * 70,
                "is_closed": [True] * 70,
                "source": [SOURCE_TAG] * 70,
            }
        )
        events = detect_split_bonus_events(df, recent_window_bars=10)
        assert len(events) == 1
        assert events[0].ratio == pytest.approx(2.0, abs=0.01)
        assert events[0].is_recent is True

        warn = summarize_recent_corporate_action_warning(df, recent_window_bars=10)
        assert warn is not None and warn["code"] == "UNADJUSTED_SPLIT_CHECK"
        # Same split outside 2-bar recent window -> no recent warning for today
        assert summarize_recent_corporate_action_warning(df, recent_window_bars=2) is None

        weekly = resample_1d_to_htf(df, "1W")
        monthly = resample_1d_to_htf(df, "1M")
        assert not weekly.empty and not monthly.empty
        assert monthly["volume"].iloc[0] > 0
