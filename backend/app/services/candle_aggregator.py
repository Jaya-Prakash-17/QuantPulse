"""LTP-only live CandleAggregator with closed-bar boundary detection (DATA-006).

Mandatory rules enforced:
1. NEVER synthesize volume or OI from LTP tick counts (AUD-01 / DATA-006).
2. Live forming bars stay tagged is_closed=False, volume=None, oi=None unless
   DEC-07 Option B quote polling updates the active Chart Inspector bar.
3. Drop out-of-order/duplicate ticks (tsInMillis < last_ts).
4. Flag feed STALE if silent > stale_threshold_sec during NSE market hours.
5. Warn on clock drift if abs(local_epoch_ms - tsInMillis) > clock_drift_warn_ms.

Single Responsibility: Pure in-memory tick aggregation & data-quality guards.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from backend.app.brokers.base import CandleBar, QuoteSnapshot, TickEvent
from backend.app.core.config import settings

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

_INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "2m": 120,
    "3m": 180,
    "5m": 300,
    "10m": 600,
    "15m": 900,
    "30m": 1800,
    "1H": 3600,
}


@dataclass(slots=True)
class ProvisionalBar:
    """Forming candle built strictly from live LTP ticks."""

    exchange: str
    segment: str
    interval: str
    trading_symbol: str
    bar_open_time: datetime
    bar_close_time: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int | None = None
    oi: int | None = None
    is_closed: bool = False
    volume_source: str = "NONE"  # NONE | QUOTE_POLL_PROVISIONAL

    def to_candle_bar(self) -> CandleBar:
        return CandleBar(
            bar_open_time=self.bar_open_time,
            bar_close_time=self.bar_close_time,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            oi=self.oi,
            is_closed=self.is_closed,
            source="GROWW_LTP_AGG",
        )


@dataclass(frozen=True, slots=True)
class ClosedBarBoundary:
    """Emitted when a forming bar finishes and needs REST reconciliation."""

    exchange: str
    segment: str
    interval: str
    trading_symbol: str
    bar_open_time: datetime
    bar_close_time: datetime


@dataclass(slots=True)
class AggregatorMetrics:
    """Health counters exposed to telemetry (Phase 7/10)."""

    ticks_processed: int = 0
    dropped_out_of_order: int = 0
    clock_drift_warnings: int = 0
    last_tick_epoch_ms: int | None = None
    pending_reconciliations: deque[ClosedBarBoundary] = field(
        default_factory=lambda: deque(maxlen=500)
    )


def align_bar_bounds_utc(ts_ms: int, interval: str) -> tuple[datetime, datetime]:
    """Compute IST-session-aligned bar bounds, returned in UTC.

    NSE opens at 09:15 IST (03:45 UTC). Aligning in IST relative to 09:15 IST
    keeps 15m/30m/1H intraday bars exact even on 1H bars starting at 09:15 IST.
    """
    if interval not in _INTERVAL_SECONDS:
        raise ValueError(f"Unsupported live aggregation interval: {interval!r}")
    step_sec = _INTERVAL_SECONDS[interval]
    dt_ist = datetime.fromtimestamp(ts_ms / 1000.0, tz=UTC).astimezone(IST)
    session_open_ist = dt_ist.replace(hour=9, minute=15, second=0, microsecond=0)
    session_close_ist = dt_ist.replace(hour=15, minute=30, second=0, microsecond=0)
    elapsed_sec = int((dt_ist - session_open_ist).total_seconds())
    bucket_idx = elapsed_sec // step_sec
    bar_open_ist = session_open_ist + timedelta(seconds=bucket_idx * step_sec)
    bar_close_ist = bar_open_ist + timedelta(seconds=step_sec)
    if bar_open_ist < session_close_ist:
        bar_close_ist = min(bar_close_ist, session_close_ist)
    return bar_open_ist.astimezone(UTC), bar_close_ist.astimezone(UTC)


def _parse_hhmm(value: str) -> time:
    hh, mm = value.split(":", 1)
    return time(hour=int(hh), minute=int(mm))


class CandleAggregator:
    """Aggregates LTP-only ticks into provisional bars & emits close boundaries."""

    def __init__(
        self,
        *,
        intervals: tuple[str, ...] = ("1m",),
        clock_drift_warn_ms: int | None = None,
        stale_threshold_sec: int | None = None,
    ) -> None:
        for iv in intervals:
            if iv not in _INTERVAL_SECONDS:
                raise ValueError(f"Unsupported aggregation interval: {iv!r}")
        self._intervals = intervals
        self._drift_warn_ms = (
            clock_drift_warn_ms
            if clock_drift_warn_ms is not None
            else settings.feed.clock_drift_warn_ms
        )
        self._stale_sec = (
            stale_threshold_sec
            if stale_threshold_sec is not None
            else settings.feed.stale_threshold_sec
        )
        self._last_ts_by_symbol: dict[tuple[str, str, str], int] = {}
        self._forming: dict[tuple[str, str, str, str], ProvisionalBar] = {}
        self._last_flushed_close: dict[tuple[str, str, str, str], datetime] = {}
        self.metrics = AggregatorMetrics()

    def process_tick(
        self,
        tick: TickEvent,
        *,
        local_epoch_ms: int | None = None,
    ) -> list[ClosedBarBoundary]:
        """Ingest one LTP tick; return any newly closed bar boundaries."""
        sym_key = (tick.exchange, tick.segment, tick.trading_symbol)
        last_ts = self._last_ts_by_symbol.get(sym_key)
        if last_ts is not None and tick.ts_in_millis <= last_ts:
            self.metrics.dropped_out_of_order += 1
            return []

        now_ms = (
            local_epoch_ms
            if local_epoch_ms is not None
            else int(datetime.now(UTC).timestamp() * 1000)
        )
        if abs(now_ms - tick.ts_in_millis) > self._drift_warn_ms:
            self.metrics.clock_drift_warnings += 1
            logger.warning(
                "Clock drift > %d ms on %s: local=%d feed=%d",
                self._drift_warn_ms,
                tick.trading_symbol,
                now_ms,
                tick.ts_in_millis,
            )

        self._last_ts_by_symbol[sym_key] = tick.ts_in_millis
        self.metrics.ticks_processed += 1
        self.metrics.last_tick_epoch_ms = now_ms

        # AUDIT4-02: Ignore pre-open / post-close / weekend ticks during bar aggregation.
        dt_ist = datetime.fromtimestamp(tick.ts_in_millis / 1000.0, tz=UTC).astimezone(IST)
        if dt_ist.weekday() >= 5 or dt_ist.time() < time(9, 15) or dt_ist.time() >= time(15, 30):
            return []

        closed: list[ClosedBarBoundary] = []
        for interval in self._intervals:
            bar_open, bar_close = align_bar_bounds_utc(tick.ts_in_millis, interval)
            key = (tick.exchange, tick.segment, interval, tick.trading_symbol)
            last_flushed = self._last_flushed_close.get(key)
            if last_flushed is not None and bar_close <= last_flushed:
                continue
            current = self._forming.get(key)

            if current is not None and bar_open > current.bar_open_time:
                boundary = ClosedBarBoundary(
                    exchange=current.exchange,
                    segment=current.segment,
                    interval=current.interval,
                    trading_symbol=current.trading_symbol,
                    bar_open_time=current.bar_open_time,
                    bar_close_time=current.bar_close_time,
                )
                closed.append(boundary)
                self.metrics.pending_reconciliations.append(boundary)
                current = None

            if current is None:
                self._forming[key] = ProvisionalBar(
                    exchange=tick.exchange,
                    segment=tick.segment,
                    interval=interval,
                    trading_symbol=tick.trading_symbol,
                    bar_open_time=bar_open,
                    bar_close_time=bar_close,
                    open=tick.ltp,
                    high=tick.ltp,
                    low=tick.ltp,
                    close=tick.ltp,
                    volume=None,
                    oi=None,
                    is_closed=False,
                    volume_source="NONE",
                )
            else:
                current.high = max(current.high, tick.ltp)
                current.low = min(current.low, tick.ltp)
                current.close = tick.ltp

        return closed

    def flush_expired_bars(self, now_utc: datetime) -> list[ClosedBarBoundary]:
        """Emit and remove any buffered forming bar whose bar_close_time <= now_utc."""
        ref_utc = (
            now_utc.replace(tzinfo=UTC)
            if now_utc.tzinfo is None
            else now_utc.astimezone(UTC)
        )
        expired: list[ClosedBarBoundary] = []
        for key in list(self._forming.keys()):
            current = self._forming[key]
            bar_close = (
                current.bar_close_time.replace(tzinfo=UTC)
                if current.bar_close_time.tzinfo is None
                else current.bar_close_time.astimezone(UTC)
            )
            if bar_close <= ref_utc:
                boundary = ClosedBarBoundary(
                    exchange=current.exchange,
                    segment=current.segment,
                    interval=current.interval,
                    trading_symbol=current.trading_symbol,
                    bar_open_time=current.bar_open_time,
                    bar_close_time=current.bar_close_time,
                )
                expired.append(boundary)
                self.metrics.pending_reconciliations.append(boundary)
                self._last_flushed_close[key] = bar_close
                del self._forming[key]
        return expired

    def apply_quote_snapshot(
        self,
        *,
        interval: str,
        quote: QuoteSnapshot,
    ) -> ProvisionalBar | None:
        """DEC-07 Option B: Attach quote-polled volume/OI to active Chart Inspector bar."""
        key = (quote.exchange, quote.segment, interval, quote.trading_symbol)
        bar = self._forming.get(key)
        if bar is None:
            return None
        bar.volume = quote.volume
        bar.oi = quote.oi
        bar.volume_source = "QUOTE_POLL_PROVISIONAL"
        return bar

    def get_forming_bar(
        self,
        *,
        exchange: str,
        segment: str,
        interval: str,
        trading_symbol: str,
    ) -> ProvisionalBar | None:
        return self._forming.get((exchange, segment, interval, trading_symbol))

    def is_market_hours_ist(self, now_utc: datetime | None = None) -> bool:
        """Check whether ``now_utc`` falls inside NSE 09:15-15:30 IST (Mon-Fri)."""
        ref_utc = (
            datetime.now(UTC)
            if now_utc is None
            else (
                now_utc.replace(tzinfo=UTC)
                if now_utc.tzinfo is None
                else now_utc.astimezone(UTC)
            )
        )
        dt_ist = ref_utc.astimezone(IST)
        if dt_ist.weekday() >= 5:
            return False
        start_t = _parse_hhmm(settings.feed.market_hours_start_ist)
        end_t = _parse_hhmm(settings.feed.market_hours_end_ist)
        return start_t <= dt_ist.time() <= end_t

    def is_feed_stale(self, *, now_utc: datetime | None = None) -> bool:
        """DATA-006: Flag STALE if silent > 15s during NSE market hours."""
        ref_utc = (
            datetime.now(UTC)
            if now_utc is None
            else (
                now_utc.replace(tzinfo=UTC)
                if now_utc.tzinfo is None
                else now_utc.astimezone(UTC)
            )
        )
        if not self.is_market_hours_ist(ref_utc):
            return False
        if self.metrics.last_tick_epoch_ms is None:
            return True
        now_ms = int(ref_utc.timestamp() * 1000)
        return (now_ms - self.metrics.last_tick_epoch_ms) > self._stale_sec * 1000
