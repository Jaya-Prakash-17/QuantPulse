"""Deterministic offline MockBrokerAdapter implementing BaseBrokerAdapter (PRD-005).

Used in unit tests, offline simulation, and Phase 10 benchmarks with zero
network calls and zero growwapi imports (DATA-001).
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from backend.app.brokers.base import (
    BaseBrokerAdapter,
    CandleBar,
    InstrumentRecord,
    OrderRequest,
    OrderResponse,
    QuoteSnapshot,
    TickEvent,
    enforce_paper_only_guard,
)

_INTERVAL_MINUTES: dict[str, int] = {
    "1m": 1,
    "2m": 2,
    "3m": 3,
    "5m": 5,
    "10m": 10,
    "15m": 15,
    "30m": 30,
    "1H": 60,
    "4H": 240,
    "1D": 1440,
    "1W": 10080,
    "1M": 43200,
}


class MockBrokerAdapter(BaseBrokerAdapter):
    """Liskov-substitutable offline broker adapter for tests and simulation."""

    def __init__(
        self,
        *,
        instruments: list[InstrumentRecord] | None = None,
        ticks_to_emit: list[TickEvent] | None = None,
        quote_volume: int = 125_000,
        quote_oi: int | None = 45_000,
    ) -> None:
        self._instruments = instruments or [
            InstrumentRecord(
                groww_symbol="NSE-RELIANCE",
                exchange="NSE",
                segment="CASH",
                trading_symbol="RELIANCE",
                exchange_token="2885",
                lot_size=1,
                tick_size=0.05,
            ),
            InstrumentRecord(
                groww_symbol="NSE-NIFTY-27NOV26-FUT",
                exchange="NSE",
                segment="FNO",
                trading_symbol="NIFTY26NOVFUT",
                exchange_token="55001",
                lot_size=75,
                tick_size=0.05,
                expiry_date="2026-11-27",
            ),
        ]
        self._ticks_to_emit = ticks_to_emit or []
        self._quote_volume = quote_volume
        self._quote_oi = quote_oi
        self._stop_event = threading.Event()
        self.historical_calls: list[dict[str, Any]] = []
        self.quote_calls: list[str] = []

    async def authenticate(self, *, force_refresh: bool = False) -> str:
        return "MOCK_AUTHENTICATED"

    async def fetch_instruments(self) -> list[InstrumentRecord]:
        return list(self._instruments)

    async def get_historical_candles(
        self,
        *,
        exchange: str,
        segment: str,
        groww_symbol: str,
        interval: str,
        start_time_utc: datetime,
        end_time_utc: datetime,
    ) -> list[CandleBar]:
        self.historical_calls.append(
            {
                "exchange": exchange,
                "segment": segment,
                "groww_symbol": groww_symbol,
                "interval": interval,
                "start_time_utc": start_time_utc,
                "end_time_utc": end_time_utc,
            }
        )
        step_mins = _INTERVAL_MINUTES.get(interval, 1)
        step = timedelta(minutes=step_mins)
        bars: list[CandleBar] = []
        cursor = start_time_utc.astimezone(UTC)
        idx = 0
        while cursor < end_time_utc.astimezone(UTC):
            bar_close = cursor + step
            base = 1000.0 + idx * 1.5
            bars.append(
                CandleBar(
                    bar_open_time=cursor,
                    bar_close_time=bar_close,
                    open=base,
                    high=base + 2.0,
                    low=base - 1.0,
                    close=base + 0.75,
                    volume=10_000 + idx * 500,
                    oi=50_000 + idx * 100 if segment == "FNO" else None,
                    is_closed=True,
                    source="GROWW_HIST",
                )
            )
            cursor = bar_close
            idx += 1
        return bars

    async def get_expiries(
        self,
        *,
        exchange: str,
        underlying_symbol: str,
        year: int | None = None,
        month: int | None = None,
    ) -> list[str]:
        return ["2026-11-27", "2026-12-31"]

    async def get_contracts(
        self,
        *,
        exchange: str,
        underlying_symbol: str,
        expiry_date: str,
    ) -> list[str]:
        return [f"{exchange}-{underlying_symbol}-{expiry_date}-FUT"]

    async def get_quote(
        self,
        *,
        exchange: str,
        segment: str,
        trading_symbol: str,
    ) -> QuoteSnapshot:
        self.quote_calls.append(trading_symbol)
        return QuoteSnapshot(
            trading_symbol=trading_symbol,
            exchange=exchange,
            segment=segment,
            ltp=1002.5,
            volume=self._quote_volume,
            oi=self._quote_oi if segment == "FNO" else None,
            timestamp_ms=int(time.time() * 1000),
        )

    def start_ltp_stream(
        self,
        instruments: list[InstrumentRecord],
        on_tick: Callable[[TickEvent], None],
    ) -> Callable[[], None]:
        self._stop_event.clear()

        def _consume() -> None:
            for tick in self._ticks_to_emit:
                if self._stop_event.is_set():
                    break
                on_tick(tick)
            while not self._stop_event.is_set():
                time.sleep(0.02)

        return _consume

    def stop_ltp_stream(self) -> None:
        self._stop_event.set()

    async def place_order(self, order: OrderRequest) -> OrderResponse:
        enforce_paper_only_guard("place_order")
        return await super().place_order(order)

    async def place_smart_order_gtt(self, payload: dict[str, Any]) -> OrderResponse:
        enforce_paper_only_guard("place_smart_order_gtt")
        return await super().place_smart_order_gtt(payload)

    async def place_smart_order_oco(self, payload: dict[str, Any]) -> OrderResponse:
        enforce_paper_only_guard("place_smart_order_oco")
        return await super().place_smart_order_oco(payload)
