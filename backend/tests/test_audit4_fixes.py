"""Regression tests for Audit #4 fixes (AUDIT4-01 through AUDIT4-06)."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from backend.app.brokers.base import BaseBrokerAdapter, InstrumentRecord, TickEvent
from backend.app.core.config import settings
from backend.app.routers.screener import _load_chart_payload_sync
from backend.app.services.candle_aggregator import CandleAggregator
from backend.app.services.feed_worker import FeedWorker
from backend.app.services.runtime_state import AppRuntimeState
from backend.app.storage.parquet_store import append_candles, read_candles, write_candles


def _candle_df(
    open_dt: datetime,
    close_dt: datetime,
    close_px: float = 100.0,
    source: str = "GROWW_HIST",
) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "bar_open_time": open_dt,
                "bar_close_time": close_dt,
                "open": close_px - 1.0,
                "high": close_px + 1.0,
                "low": close_px - 2.0,
                "close": close_px,
                "volume": 1000,
                "oi": pd.NA,
                "is_closed": True,
                "source": source,
            }
        ]
    )


def test_append_candles_deduplicates_on_bar_open_time_when_close_time_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    open_dt = datetime(2026, 4, 6, 3, 45, tzinfo=UTC)
    legacy_close = datetime(2026, 4, 7, 3, 45, tzinfo=UTC)
    clamped_close = datetime(2026, 4, 6, 10, 0, tzinfo=UTC)

    write_candles(_candle_df(open_dt, legacy_close, close_px=100.0), "NSE", "CASH", "1D", "TESTDUP")
    append_candles(
        _candle_df(open_dt, clamped_close, close_px=105.0), "NSE", "CASH", "1D", "TESTDUP"
    )

    out = read_candles("NSE", "CASH", "1D", "TESTDUP")
    assert len(out) == 1
    assert pd.Timestamp(out.iloc[0]["bar_close_time"]).to_pydatetime() == clamped_close
    assert float(out.iloc[0]["close"]) == pytest.approx(105.0)


def test_candle_aggregator_ignores_preopen_and_postclose_ticks() -> None:
    agg = CandleAggregator(intervals=("1H",))
    # 2026-04-06 is a Monday.
    preopen_ms = int(datetime(2026, 4, 6, 3, 38, tzinfo=UTC).timestamp() * 1000)  # 09:08 IST
    open_ms = int(datetime(2026, 4, 6, 3, 46, tzinfo=UTC).timestamp() * 1000)  # 09:16 IST
    postclose_ms = int(datetime(2026, 4, 6, 10, 5, tzinfo=UTC).timestamp() * 1000)  # 15:35 IST

    assert agg.process_tick(TickEvent("NSE", "CASH", "1", "RELIANCE", preopen_ms, 100.0)) == []
    assert (
        agg.get_forming_bar(
            exchange="NSE", segment="CASH", interval="1H", trading_symbol="RELIANCE"
        )
        is None
    )
    assert agg.process_tick(TickEvent("NSE", "CASH", "2", "POSTSYM", postclose_ms, 101.0)) == []
    assert (
        agg.get_forming_bar(
            exchange="NSE", segment="CASH", interval="1H", trading_symbol="POSTSYM"
        )
        is None
    )

    assert agg.process_tick(TickEvent("NSE", "CASH", "1", "RELIANCE", open_ms, 102.0)) == []
    bar = agg.get_forming_bar(
        exchange="NSE", segment="CASH", interval="1H", trading_symbol="RELIANCE"
    )
    assert bar is not None
    assert bar.bar_open_time == datetime(2026, 4, 6, 3, 45, tzinfo=UTC)


def test_candle_aggregator_naive_utc_market_hours() -> None:
    agg = CandleAggregator(intervals=("1m",))
    # Naive UTC 04:00 = 09:30 IST (Monday) -> inside market hours
    assert agg.is_market_hours_ist(datetime(2026, 4, 6, 4, 0)) is True
    # Naive UTC 11:00 = 16:30 IST (Monday) -> outside market hours
    assert agg.is_market_hours_ist(datetime(2026, 4, 6, 11, 0)) is False


def test_candle_aggregator_pending_reconciliations_bounded() -> None:
    agg = CandleAggregator(intervals=("1m",))
    start_dt = datetime(2026, 4, 6, 3, 45, tzinfo=UTC)  # 09:15 IST
    # Walk across 560 trading minutes (2 days) emitting >550 closed bar boundaries.
    emitted = 0
    for day_offset in (0, 1):
        day_base = start_dt + timedelta(days=day_offset)
        for minute in range(300):
            ts_ms = int((day_base + timedelta(minutes=minute)).timestamp() * 1000)
            emitted += len(agg.process_tick(TickEvent("NSE", "CASH", "1", "TCS", ts_ms, 3500.0)))
    assert emitted > 550
    assert len(agg.metrics.pending_reconciliations) == 500


class _CleanReturnAdapter(BaseBrokerAdapter):
    async def authenticate(self, *, force_refresh: bool = False) -> str:
        return "MOCK"

    async def fetch_instruments(self) -> list[InstrumentRecord]:
        return []

    async def get_historical_candles(self, **kwargs: Any) -> list[Any]:
        return []

    async def get_expiries(self, **kwargs: Any) -> list[str]:
        return []

    async def get_contracts(self, **kwargs: Any) -> list[str]:
        return []

    async def get_quote(self, **kwargs: Any) -> Any:
        raise NotImplementedError

    def start_ltp_stream(
        self,
        instruments: list[InstrumentRecord],
        on_tick: Callable[[TickEvent], None],
    ) -> Callable[[], None]:
        def _consume() -> None:
            return

        return _consume

    def stop_ltp_stream(self) -> None:
        return


def test_feed_worker_backs_off_on_clean_return() -> None:
    worker = FeedWorker(_CleanReturnAdapter(), backoff_base_sec=0.05, backoff_cap_sec=1.0)
    inst = InstrumentRecord(
        groww_symbol="NSE-RELIANCE",
        exchange="NSE",
        segment="CASH",
        trading_symbol="RELIANCE",
        exchange_token="2885",
        lot_size=1,
        tick_size=0.05,
    )
    worker.start([inst])
    time.sleep(0.18)
    worker.stop()
    assert worker.reconnect_count >= 1
    assert worker.reconnect_count < 10


def test_chart_payload_skips_duplicate_forming_bar_open_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.storage, "data_dir", str(tmp_path / "data"))
    bar_open = datetime(2026, 4, 6, 3, 45, tzinfo=UTC)
    bar_close = datetime(2026, 4, 6, 4, 45, tzinfo=UTC)
    write_candles(_candle_df(bar_open, bar_close, close_px=250.0), "NSE", "CASH", "1H", "DUPCHART")

    runtime = AppRuntimeState()
    runtime.aggregator = CandleAggregator(intervals=("1H",))
    runtime.aggregator.process_tick(
        TickEvent("NSE", "CASH", "1", "DUPCHART", int(bar_open.timestamp() * 1000) + 60_000, 252.0)
    )
    payload = _load_chart_payload_sync(
        exchange="NSE",
        segment="CASH",
        interval="1H",
        symbol="DUPCHART",
        runtime=runtime,
        limit=50,
    )
    times = [c["time"] for c in payload["candles"]]
    assert times == sorted(set(times))
    assert len(times) == 1
    assert payload["obv_state"] == "CLOSED"
    assert payload["latest_bar_state"] == "CONFIRMED"
