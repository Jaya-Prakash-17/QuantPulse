"""Market-data services: closed-bar reconciliation, quote polling, instruments & backfill.

Implements:
- ClosedBarReconciler (DATA-006 / DEC-07 Option A): fetches finalized exchange
  OHLC+Volume+OI via get_historical_candles() at bar close and writes atomically.
- ActiveChartQuotePoller (DEC-07 Option B): toggleable 15s get_quote() polling
  for the single open Chart Inspector symbol.
- InstrumentSyncService (DATA-003): refreshes daily Groww instruments CSV into SQLite.
- HistoricalBackfillService (DATA-002): backfills history into ZSTD Parquet.

Single Responsibility & Dependency Inversion (AGENT-013):
All services depend strictly on BaseBrokerAdapter, never on growwapi.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pandas as pd
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from backend.app.brokers.base import BaseBrokerAdapter, CandleBar, InstrumentRecord
from backend.app.core.config import settings
from backend.app.models.database import write_session
from backend.app.models.tables import Instrument
from backend.app.services.candle_aggregator import CandleAggregator, ClosedBarBoundary
from backend.app.storage.parquet_store import append_candles

logger = logging.getLogger(__name__)


def bars_to_dataframe(bars: list[CandleBar]) -> pd.DataFrame:
    """Convert normalized CandleBar objects to CANDLE_SCHEMA DataFrame."""
    rows = [
        {
            "bar_open_time": b.bar_open_time.astimezone(UTC),
            "bar_close_time": b.bar_close_time.astimezone(UTC),
            "open": b.open,
            "high": b.high,
            "low": b.low,
            "close": b.close,
            "volume": b.volume,
            "oi": b.oi,
            "is_closed": b.is_closed,
            "source": b.source,
        }
        for b in bars
    ]
    return pd.DataFrame(rows)


class ClosedBarReconciler:
    """Reconciles closed LTP boundaries with official exchange OHLC+Volume+OI."""

    def __init__(
        self,
        adapter: BaseBrokerAdapter,
        *,
        on_confirmed_bar: Callable[[ClosedBarBoundary, list[CandleBar]], Awaitable[None]]
        | None = None,
    ) -> None:
        self._adapter = adapter
        self._on_confirmed_bar = on_confirmed_bar

    async def reconcile_boundary(
        self,
        boundary: ClosedBarBoundary,
        *,
        groww_symbol: str,
    ) -> list[CandleBar]:
        """Fetch closed bar from broker REST and persist atomically to Parquet."""
        bars = await self._adapter.get_historical_candles(
            exchange=boundary.exchange,
            segment=boundary.segment,
            groww_symbol=groww_symbol,
            interval=boundary.interval,
            start_time_utc=boundary.bar_open_time,
            end_time_utc=boundary.bar_close_time + timedelta(seconds=1),
        )
        matching = [
            b
            for b in bars
            if b.bar_open_time >= boundary.bar_open_time
            and b.bar_open_time < boundary.bar_close_time
        ]
        if matching:
            df = bars_to_dataframe(matching)
            append_candles(
                df,
                boundary.exchange,
                boundary.segment,
                boundary.interval,
                boundary.trading_symbol,
            )
            if self._on_confirmed_bar is not None:
                await self._on_confirmed_bar(boundary, matching)
        return matching


class ActiveChartQuotePoller:
    """DEC-07 Option B: Toggleable 15s get_quote() poller for active Chart Inspector."""

    def __init__(
        self,
        adapter: BaseBrokerAdapter,
        aggregator: CandleAggregator,
        *,
        enabled: bool | None = None,
        interval_sec: int | None = None,
    ) -> None:
        self._adapter = adapter
        self._aggregator = aggregator
        self.enabled: bool = (
            enabled if enabled is not None else settings.feed.live_quote_polling_enabled
        )
        self.interval_sec: int = (
            interval_sec
            if interval_sec is not None
            else settings.feed.quote_poll_interval_sec
        )
        self._active_target: tuple[str, str, str, str] | None = None
        self._task: asyncio.Task[None] | None = None

    def set_adapter(self, adapter: BaseBrokerAdapter) -> None:
        """Swap active broker adapter in place for late credential activation (AUDIT2-05)."""
        self._adapter = adapter

    def set_enabled(self, enabled: bool) -> None:
        """Toggle mid-candle quote polling via Settings (DEC-07)."""
        self.enabled = enabled

    def set_active_chart_symbol(
        self,
        *,
        exchange: str,
        segment: str,
        interval: str,
        trading_symbol: str,
    ) -> None:
        """Target strictly one open Chart Inspector symbol at a time."""
        self._active_target = (exchange, segment, interval, trading_symbol)

    def clear_active_chart_symbol(self) -> None:
        self._active_target = None

    async def poll_once(self) -> bool:
        """Poll get_quote() once if enabled and an active chart symbol is set."""
        if not self.enabled or self._active_target is None:
            return False
        exchange, segment, interval, trading_symbol = self._active_target
        quote = await self._adapter.get_quote(
            exchange=exchange,
            segment=segment,
            trading_symbol=trading_symbol,
        )
        updated = self._aggregator.apply_quote_snapshot(interval=interval, quote=quote)
        return updated is not None

    async def run_forever(self) -> None:
        while True:
            try:
                await self.poll_once()
            except Exception as exc:
                logger.warning("ActiveChartQuotePoller error: %s", exc)
            await asyncio.sleep(self.interval_sec)


class InstrumentSyncService:
    """Daily instrument master refresh into SQLite ``instruments`` (DATA-003)."""

    def __init__(self, adapter: BaseBrokerAdapter) -> None:
        self._adapter = adapter

    async def sync_daily_instruments(self, session_factory=None) -> int:  # type: ignore[no-untyped-def]
        """Fetch broker instruments, validate exchange_token, and upsert to SQLite."""
        raw_records = await self._adapter.fetch_instruments()
        valid: list[InstrumentRecord] = []
        for rec in raw_records:
            if not rec.exchange_token or not rec.exchange_token.strip():
                logger.debug("Skipping %s with missing exchange_token.", rec.groww_symbol)
                continue
            valid.append(rec)

        if not valid:
            return 0

        now_utc = datetime.now(UTC)
        rows = [
            {
                "groww_symbol": r.groww_symbol,
                "exchange": r.exchange,
                "segment": r.segment,
                "trading_symbol": r.trading_symbol,
                "exchange_token": r.exchange_token,
                "lot_size": r.lot_size,
                "tick_size": r.tick_size,
                "expiry_date": r.expiry_date,
                "strike_price": r.strike_price,
                "option_type": r.option_type,
                "refreshed_at": now_utc,
            }
            for r in valid
        ]

        async with write_session(session_factory) as session:
            # Upsert in chunks so SQLite parameter limits are never exceeded
            chunk_size = 500
            for start in range(0, len(rows), chunk_size):
                batch = rows[start : start + chunk_size]
                stmt = sqlite_insert(Instrument).values(batch)
                stmt = stmt.on_conflict_do_update(
                    index_elements=[Instrument.groww_symbol],
                    set_={
                        "exchange": stmt.excluded.exchange,
                        "segment": stmt.excluded.segment,
                        "trading_symbol": stmt.excluded.trading_symbol,
                        "exchange_token": stmt.excluded.exchange_token,
                        "lot_size": stmt.excluded.lot_size,
                        "tick_size": stmt.excluded.tick_size,
                        "expiry_date": stmt.excluded.expiry_date,
                        "strike_price": stmt.excluded.strike_price,
                        "option_type": stmt.excluded.option_type,
                        "refreshed_at": stmt.excluded.refreshed_at,
                    },
                )
                await session.execute(stmt)

        return len(valid)


class HistoricalBackfillService:
    """Backfills historical candles via BaseBrokerAdapter into Parquet lake."""

    def __init__(self, adapter: BaseBrokerAdapter) -> None:
        self._adapter = adapter

    async def backfill_symbol(
        self,
        *,
        exchange: str,
        segment: str,
        groww_symbol: str,
        trading_symbol: str,
        interval: str,
        start_time_utc: datetime,
        end_time_utc: datetime,
    ) -> int:
        bars = await self._adapter.get_historical_candles(
            exchange=exchange,
            segment=segment,
            groww_symbol=groww_symbol,
            interval=interval,
            start_time_utc=start_time_utc,
            end_time_utc=end_time_utc,
        )
        if not bars:
            return 0
        df = bars_to_dataframe(bars)
        append_candles(df, exchange, segment, interval, trading_symbol)
        return len(bars)
