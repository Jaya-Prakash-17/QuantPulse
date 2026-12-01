"""Phase 2 gate tests: Broker adapters, rate limiters, keyring, feed worker, and reconciler.

Zero live network calls — all Groww SDK / HTTP interactions are mocked.
"""

from __future__ import annotations

import ast
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from backend.app.brokers.base import (
    InstrumentRecord,
    OrderRequest,
    TickEvent,
)
from backend.app.brokers.groww_adapter import GrowwBrokerAdapter
from backend.app.brokers.mock_adapter import MockBrokerAdapter
from backend.app.core.config import REPO_ROOT, settings
from backend.app.core.credentials import (
    CredentialService,
    InMemoryCredentialBackend,
    generate_totp_code,
)
from backend.app.core.exceptions import PaperOnlyGuardError
from backend.app.core.rate_limiter import (
    AsyncTokenBucket,
    CategoryQuota,
    RateCategory,
    RateLimiterRegistry,
)
from backend.app.services.candle_aggregator import CandleAggregator
from backend.app.services.feed_worker import FeedWorker
from backend.app.services.reconciler import (
    ActiveChartQuotePoller,
    ClosedBarReconciler,
    HistoricalBackfillService,
    InstrumentSyncService,
)
from backend.app.storage.parquet_store import read_candles


class _FakeGrowwAPI:
    """In-memory stand-in for growwapi.GrowwAPI."""

    def __init__(self, token: str) -> None:
        self.token = token
        self.candle_calls: list[dict[str, Any]] = []

    def get_historical_candles(
        self,
        *,
        exchange: str,
        segment: str,
        groww_symbol: str,
        start_time: str,
        end_time: str,
        candle_interval: str,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        self.candle_calls.append(
            {
                "exchange": exchange,
                "segment": segment,
                "groww_symbol": groww_symbol,
                "start_time": start_time,
                "end_time": end_time,
                "candle_interval": candle_interval,
            }
        )
        start_dt = datetime.strptime(start_time, "%Y-%m-%d %H:%M:%S")
        return {
            "candles": [
                [
                    start_dt.strftime("%Y-%m-%d %H:%M:%S"),
                    100.0,
                    102.0,
                    99.5,
                    101.25,
                    25_000,
                    12_000,
                ]
            ]
        }

    def get_expiries(
        self,
        *,
        exchange: str,
        underlying_symbol: str,
        year: int | None = None,
        month: int | None = None,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        return {"expiries": ["2026-11-27", "2026-12-31"]}

    def get_contracts(
        self,
        *,
        exchange: str,
        underlying_symbol: str,
        expiry_date: str,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        return {"contracts": [f"{exchange}-{underlying_symbol}-{expiry_date}-FUT"]}

    def get_quote(
        self,
        *,
        trading_symbol: str,
        exchange: str,
        segment: str,
        timeout: int | None = None,
    ) -> dict[str, Any]:
        return {
            "last_price": 1003.4,
            "volume": 88_500,
            "open_interest": 33_000,
            "last_trade_time": 1_764_215_700_000,
        }


class _FakeGrowwFeed:
    """In-memory stand-in for growwapi.GrowwFeed."""

    def __init__(self, api: Any) -> None:
        self.api = api
        self.subscribed: list[dict[str, str]] = []
        self.unsubscribed = False
        self._callback: Any = None
        self._ltp_data: dict[str, Any] = {}

    def subscribe_ltp(
        self, instrument_list: list[dict[str, str]], on_data_received: Any = None
    ) -> dict[str, Any]:
        self.subscribed = instrument_list
        self._callback = on_data_received
        return {}

    def get_ltp(self) -> dict[str, Any]:
        return self._ltp_data

    def consume(self) -> None:
        if self._callback is not None:
            self._ltp_data = {
                "NSE": {
                    "CASH": {
                        "2885": {
                            "tsInMillis": 1_764_215_700_000,
                            "ltp": 2501.5,
                        }
                    }
                }
            }
            self._callback({"feed_type": "ltp"})

    def unsubscribe_ltp(self, instrument_list: list[dict[str, str]]) -> dict[str, bool]:
        self.unsubscribed = True
        return {}


class TestArchitecturalBoundaries:
    """PRD-005 / DATA-001 / DATA-002 static enforcement tests."""

    def test_only_groww_adapter_imports_growwapi(self) -> None:
        app_root = REPO_ROOT / "backend" / "app"
        offenders: list[str] = []
        for py_file in app_root.rglob("*.py"):
            if py_file.name == "groww_adapter.py" and py_file.parent.name == "brokers":
                continue
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    if any(alias.name.startswith("growwapi") for alias in node.names):
                        offenders.append(str(py_file))
                elif (
                    isinstance(node, ast.ImportFrom)
                    and node.module
                    and node.module.startswith("growwapi")
                ):
                    offenders.append(str(py_file))
        assert offenders == [], f"growwapi imported outside groww_adapter.py: {offenders}"

    def test_deprecated_historical_endpoint_never_used(self) -> None:
        app_root = REPO_ROOT / "backend" / "app"
        for py_file in app_root.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == "get_historical_candle_data":
                    pytest.fail(f"Deprecated method called/accessed in {py_file}")
                if isinstance(node, ast.Name) and node.id == "get_historical_candle_data":
                    pytest.fail(f"Deprecated method referenced in {py_file}")


class TestPaperOnlyOrderLock:
    """PRD-001 / AGENT-005 / DATA-001: Live order methods always raise."""

    @pytest.mark.parametrize("adapter_cls", [MockBrokerAdapter, GrowwBrokerAdapter])
    async def test_all_order_methods_raise_paper_only_guard(
        self, adapter_cls: type[MockBrokerAdapter | GrowwBrokerAdapter]
    ) -> None:
        adapter = adapter_cls()
        order = OrderRequest(
            trading_symbol="RELIANCE",
            exchange="NSE",
            segment="CASH",
            transaction_type="BUY",
            order_type="LIMIT",
            quantity=10,
            price=2500.0,
        )
        with pytest.raises(PaperOnlyGuardError):
            await adapter.place_order(order)
        with pytest.raises(PaperOnlyGuardError):
            await adapter.place_smart_order_gtt({"symbol": "RELIANCE"})
        with pytest.raises(PaperOnlyGuardError):
            await adapter.place_smart_order_oco({"symbol": "RELIANCE"})


class TestCredentialsAndRateLimiter:
    """SEC-001 / DATA-004 / DATA-005."""

    def test_daily_token_cached_per_ist_trading_day(self) -> None:
        creds = CredentialService(backend=InMemoryCredentialBackend())
        creds.set_groww_credentials(api_key="k1", api_secret="s1")
        day_one = datetime(2026, 11, 27, 9, 0, tzinfo=UTC)
        creds.cache_daily_token("tok_day1", now_ist=day_one)

        assert creds.get_valid_daily_token(today_ist=date(2026, 11, 27)) == "tok_day1"
        assert creds.get_valid_daily_token(today_ist=date(2026, 11, 28)) is None

    def test_independent_category_rate_buckets(self) -> None:
        reg = RateLimiterRegistry(
            auth_per_day=2,
            live_per_sec=2,
            live_per_min=10,
            non_trading_per_sec=3,
            non_trading_per_min=20,
        )
        live = reg.bucket(RateCategory.LIVE_DATA)
        non_trd = reg.bucket(RateCategory.NON_TRADING)

        assert live.try_acquire() is True
        assert live.try_acquire() is True
        assert live.try_acquire() is False  # Per-second cap reached
        # Independent bucket remains unaffected
        assert non_trd.try_acquire() is True

    def test_daily_quota_limit(self) -> None:
        bucket = AsyncTokenBucket(CategoryQuota(per_second=5, per_minute=5, per_day=1))
        assert bucket.try_acquire() is True
        assert bucket.try_acquire() is False

    def test_totp_generation_and_totp_only_credentials(self) -> None:
        otp1 = generate_totp_code("JBSWY3DPEHPK3PXP", for_time=1_700_000_000)
        otp2 = generate_totp_code("jbsw y3dp ehpk 3pxp", for_time=1_700_000_000)
        assert len(otp1) == 6 and otp1.isdigit()
        assert otp1 == otp2
        assert generate_totp_code("654321") == "654321"

        creds = CredentialService(backend=InMemoryCredentialBackend())
        creds.set_groww_credentials(api_key="k_totp", totp_secret="JBSWY3DPEHPK3PXP")
        assert creds.has_groww_credentials() is True
        status = creds.get_credential_status()
        assert status["has_groww_api_key"] is True
        assert status["has_groww_totp_secret"] is True
        assert status["has_groww_api_secret"] is False


class TestGrowwAdapterMocked:
    """GrowwBrokerAdapter tested with mocked GrowwAPI/GrowwFeed/httpx."""

    async def test_authenticate_reuses_daily_token(self) -> None:
        backend = InMemoryCredentialBackend()
        creds = CredentialService(backend=backend)
        creds.set_groww_credentials(api_key="my_key", api_secret="my_secret")

        fetch_count = 0

        def _fake_fetch(**kwargs: Any) -> str:
            nonlocal fetch_count
            fetch_count += 1
            return f"token_{fetch_count}"

        adapter = GrowwBrokerAdapter(
            credentials=creds,
            api_factory=_FakeGrowwAPI,
            token_fetcher=_fake_fetch,
        )
        assert await adapter.authenticate() == "AUTHENTICATED_FRESH"
        assert await adapter.authenticate() == "AUTHENTICATED_CACHED"
        assert fetch_count == 1

    async def test_authenticate_totp_mode_never_passes_both_and_falls_back(self) -> None:
        creds = CredentialService(backend=InMemoryCredentialBackend())
        creds.set_groww_credentials(
            api_key="k1", api_secret="sec1", totp_secret="JBSWY3DPEHPK3PXP"
        )
        seen_calls: list[dict[str, Any]] = []

        def _fallback_fetch(**kwargs: Any) -> str:
            seen_calls.append(kwargs)
            assert not (kwargs.get("totp") and kwargs.get("api_secret"))
            if kwargs.get("totp"):
                raise RuntimeError("TOTP rejected")
            return "secret_fallback_tok"

        adapter = GrowwBrokerAdapter(
            credentials=creds,
            api_factory=_FakeGrowwAPI,
            token_fetcher=_fallback_fetch,
        )
        assert await adapter.authenticate() == "AUTHENTICATED_FRESH"
        assert len(seen_calls) == 2
        assert seen_calls[0].get("totp") is not None and "api_secret" not in seen_calls[0]
        assert "totp" not in seen_calls[1] and seen_calls[1].get("api_secret") == "sec1"

    async def test_historical_chunking_respects_30d_limit_for_1m(self) -> None:
        creds = CredentialService(backend=InMemoryCredentialBackend())
        creds.cache_daily_token("tok_ok")
        fake_api = _FakeGrowwAPI("tok_ok")

        adapter = GrowwBrokerAdapter(
            credentials=creds,
            rate_limiter=RateLimiterRegistry(live_per_sec=100, live_per_min=1000),
            api_factory=lambda _: fake_api,
        )
        start = datetime(2026, 9, 1, 3, 45, tzinfo=UTC)
        end = start + timedelta(days=65)
        bars = await adapter.get_historical_candles(
            exchange="NSE",
            segment="CASH",
            groww_symbol="NSE-RELIANCE",
            interval="1m",
            start_time_utc=start,
            end_time_utc=end,
        )
        assert len(fake_api.candle_calls) == 3  # 30d + 30d + 5d
        assert len(bars) == 3
        assert bars[0].bar_open_time.tzinfo == UTC
        assert bars[0].source == "GROWW_HIST"

    async def test_expiries_contracts_and_quote(self) -> None:
        creds = CredentialService(backend=InMemoryCredentialBackend())
        creds.cache_daily_token("tok_ok")
        adapter = GrowwBrokerAdapter(
            credentials=creds,
            api_factory=lambda _: _FakeGrowwAPI("tok_ok"),
        )
        expiries = await adapter.get_expiries(exchange="NSE", underlying_symbol="NIFTY")
        assert expiries == ["2026-11-27", "2026-12-31"]

        contracts = await adapter.get_contracts(
            exchange="NSE", underlying_symbol="NIFTY", expiry_date="2026-11-27"
        )
        assert contracts == ["NSE-NIFTY-2026-11-27-FUT"]

        quote = await adapter.get_quote(
            exchange="NSE", segment="FNO", trading_symbol="NIFTY26NOVFUT"
        )
        assert quote.volume == 88_500
        assert quote.oi == 33_000

    async def test_fetch_instruments_filters_missing_exchange_token(self) -> None:
        csv_body = (
            "exchange,segment,groww_symbol,trading_symbol,exchange_token,lot_size,tick_size\n"
            "NSE,CASH,NSE-RELIANCE,RELIANCE,2885,1,0.05\n"
            "NSE,CASH,NSE-BROKEN,BROKEN,,1,0.05\n"
        )
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, text=csv_body)
        )
        async with httpx.AsyncClient(transport=transport) as client:
            adapter = GrowwBrokerAdapter(
                credentials=CredentialService(backend=InMemoryCredentialBackend()),
                http_client=client,
            )
            records = await adapter.fetch_instruments()

        assert len(records) == 1
        assert records[0].trading_symbol == "RELIANCE"
        assert records[0].exchange_token == "2885"

    def test_ltp_stream_decodes_only_ts_and_ltp(self) -> None:
        creds = CredentialService(backend=InMemoryCredentialBackend())
        creds.cache_daily_token("tok_ok")
        fake_feed = _FakeGrowwFeed(None)
        adapter = GrowwBrokerAdapter(
            credentials=creds,
            api_factory=lambda _: _FakeGrowwAPI("tok_ok"),
            feed_factory=lambda _: fake_feed,
        )
        received: list[TickEvent] = []
        inst = InstrumentRecord(
            groww_symbol="NSE-RELIANCE",
            exchange="NSE",
            segment="CASH",
            trading_symbol="RELIANCE",
            exchange_token="2885",
        )
        consume_fn = adapter.start_ltp_stream([inst], received.append)
        consume_fn()
        assert len(received) == 1
        assert received[0].ltp == pytest.approx(2501.5)
        assert received[0].ts_in_millis == 1_764_215_700_000
        adapter.stop_ltp_stream()
        assert fake_feed.unsubscribed is True


class TestFeedWorkerAndAggregator:
    """ARCH-002 / DATA-006 / DEC-07."""

    def test_feed_worker_daemon_thread_and_drop_oldest_backpressure(self) -> None:
        ticks = [
            TickEvent("NSE", "CASH", "2885", "RELIANCE", 1000 + i, 2500.0 + i)
            for i in range(10)
        ]
        adapter = MockBrokerAdapter(ticks_to_emit=ticks)
        worker = FeedWorker(adapter, maxsize=3)
        inst = InstrumentRecord("NSE-RELIANCE", "NSE", "CASH", "RELIANCE", "2885")
        worker.start([inst])

        deadline = time.monotonic() + 2.0
        while worker.dropped_overflow_count < 7 and time.monotonic() < deadline:
            time.sleep(0.01)

        drained = worker.drain_ticks(max_items=10)
        worker.stop()
        assert len(drained) == 3
        assert drained[-1].ltp == pytest.approx(2509.0)
        assert worker.dropped_overflow_count == 7

    def test_aggregator_never_synthesizes_volume_and_detects_close(self) -> None:
        agg = CandleAggregator(intervals=("1m",), clock_drift_warn_ms=3000)
        # 2026-11-27 09:15:10 IST -> 03:45:10 UTC
        t0 = int(datetime(2026, 11, 27, 3, 45, 10, tzinfo=UTC).timestamp() * 1000)
        t1 = t0 + 20_000
        t_dup = t0 + 10_000  # Out of order -> dropped
        t_next_bar = t0 + 60_000  # 09:16:10 IST -> closes 09:15 bar

        assert agg.process_tick(
            TickEvent("NSE", "CASH", "2885", "RELIANCE", t0, 100.0),
            local_epoch_ms=t0,
        ) == []
        assert agg.process_tick(
            TickEvent("NSE", "CASH", "2885", "RELIANCE", t1, 102.5),
            local_epoch_ms=t1 + 5000,  # Trigger drift warning (> 3000ms)
        ) == []
        assert agg.process_tick(
            TickEvent("NSE", "CASH", "2885", "RELIANCE", t_dup, 999.0),
            local_epoch_ms=t1,
        ) == []

        forming = agg.get_forming_bar(
            exchange="NSE", segment="CASH", interval="1m", trading_symbol="RELIANCE"
        )
        assert forming is not None
        assert forming.is_closed is False
        assert forming.volume is None
        assert forming.oi is None
        assert forming.high == pytest.approx(102.5)
        assert agg.metrics.dropped_out_of_order == 1
        assert agg.metrics.clock_drift_warnings == 1

        closed = agg.process_tick(
            TickEvent("NSE", "CASH", "2885", "RELIANCE", t_next_bar, 101.0),
            local_epoch_ms=t_next_bar,
        )
        assert len(closed) == 1
        assert closed[0].bar_open_time == datetime(2026, 11, 27, 3, 45, tzinfo=UTC)
        assert closed[0].bar_close_time == datetime(2026, 11, 27, 3, 46, tzinfo=UTC)

    def test_stale_feed_detection_during_market_hours(self) -> None:
        agg = CandleAggregator(stale_threshold_sec=15)
        mkt_time = datetime(2026, 11, 27, 4, 30, 0, tzinfo=UTC)  # 10:00 IST Friday
        tick_ms = int(mkt_time.timestamp() * 1000)
        agg.process_tick(
            TickEvent("NSE", "CASH", "2885", "RELIANCE", tick_ms, 100.0),
            local_epoch_ms=tick_ms,
        )
        assert agg.is_feed_stale(now_utc=mkt_time + timedelta(seconds=10)) is False
        assert agg.is_feed_stale(now_utc=mkt_time + timedelta(seconds=16)) is True

        after_hours = datetime(2026, 11, 27, 11, 0, 0, tzinfo=UTC)  # 16:30 IST
        assert agg.is_feed_stale(now_utc=after_hours) is False


class TestReconcilerQuotePollerAndSync:
    """DEC-07 Option A + Toggleable Option B, DATA-003, ARCH-004."""

    async def test_reconciler_writes_closed_bar_and_toggleable_quote_poller(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import backend.app.storage.parquet_store as ps
        import backend.app.storage.storage_guard as sg

        monkeypatch.setattr(ps, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(sg, "REPO_ROOT", tmp_path)
        monkeypatch.setattr(settings.storage, "data_dir", "data")

        adapter = MockBrokerAdapter(quote_volume=54_321, quote_oi=9_876)
        agg = CandleAggregator(intervals=("15m",))
        t0 = int(datetime(2026, 11, 27, 3, 45, 5, tzinfo=UTC).timestamp() * 1000)
        agg.process_tick(
            TickEvent("NSE", "FNO", "55001", "NIFTY26NOVFUT", t0, 24_000.0),
            local_epoch_ms=t0,
        )

        # DEC-07 Option B disabled by default -> no quote poll
        poller = ActiveChartQuotePoller(adapter, agg, enabled=False)
        poller.set_active_chart_symbol(
            exchange="NSE", segment="FNO", interval="15m", trading_symbol="NIFTY26NOVFUT"
        )
        assert await poller.poll_once() is False
        assert adapter.quote_calls == []

        # Toggle Option B ON -> updates active forming bar volume/OI only
        poller.set_enabled(True)
        assert await poller.poll_once() is True
        bar = agg.get_forming_bar(
            exchange="NSE", segment="FNO", interval="15m", trading_symbol="NIFTY26NOVFUT"
        )
        assert bar is not None
        assert bar.is_closed is False
        assert bar.volume == 54_321
        assert bar.oi == 9_876
        assert bar.volume_source == "QUOTE_POLL_PROVISIONAL"

        # Option A: Closed bar reconciliation writes official GROWW_HIST Parquet
        t1 = t0 + 15 * 60 * 1000
        boundaries = agg.process_tick(
            TickEvent("NSE", "FNO", "55001", "NIFTY26NOVFUT", t1, 24_010.0),
            local_epoch_ms=t1,
        )
        assert len(boundaries) == 1
        confirmed_hits: list[str] = []

        async def _on_confirmed(b: Any, bars: Any) -> None:
            confirmed_hits.append(b.trading_symbol)

        reconciler = ClosedBarReconciler(adapter, on_confirmed_bar=_on_confirmed)
        written = await reconciler.reconcile_boundary(
            boundaries[0], groww_symbol="NSE-NIFTY-27NOV26-FUT"
        )
        assert len(written) == 1
        assert confirmed_hits == ["NIFTY26NOVFUT"]

        df = read_candles("NSE", "FNO", "15m", "NIFTY26NOVFUT")
        assert len(df) == 1
        assert bool(df["is_closed"].iloc[0]) is True
        assert df["volume"].iloc[0] == 10_000
        assert df["source"].iloc[0] == "GROWW_HIST"

        # Backfill service stores multi-bar history
        backfill = HistoricalBackfillService(adapter)
        count = await backfill.backfill_symbol(
            exchange="NSE",
            segment="CASH",
            groww_symbol="NSE-RELIANCE",
            trading_symbol="RELIANCE",
            interval="15m",
            start_time_utc=datetime(2026, 11, 27, 3, 45, tzinfo=UTC),
            end_time_utc=datetime(2026, 11, 27, 4, 30, tzinfo=UTC),
        )
        assert count == 3
        assert len(read_candles("NSE", "CASH", "15m", "RELIANCE")) == 3

    async def test_instrument_sync_rejects_missing_token_and_upserts(
        self, tmp_path: Path
    ) -> None:
        db_path = tmp_path / "sync_test.db"
        alembic_cfg = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
        alembic_command.upgrade(alembic_cfg, "head")

        async_eng = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}", pool_size=1, max_overflow=0
        )
        session_factory = async_sessionmaker(
            async_eng, class_=AsyncSession, expire_on_commit=False
        )
        adapter = MockBrokerAdapter(
            instruments=[
                InstrumentRecord("NSE-RELIANCE", "NSE", "CASH", "RELIANCE", "2885"),
                InstrumentRecord("NSE-BAD", "NSE", "CASH", "BAD", ""),  # missing token
            ]
        )
        sync = InstrumentSyncService(adapter)
        try:
            inserted = await sync.sync_daily_instruments(session_factory=session_factory)
            assert inserted == 1
        finally:
            await async_eng.dispose()

        sync_eng = create_engine(f"sqlite:///{db_path}")
        with sync_eng.connect() as conn:
            rows = conn.execute(
                text("SELECT groww_symbol, exchange_token FROM instruments")
            ).fetchall()
            assert rows == [("NSE-RELIANCE", "2885")]
        sync_eng.dispose()
