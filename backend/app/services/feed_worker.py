"""Non-blocking market-data feed worker (ARCH-002, DATA-004).

Runs blocking ``GrowwFeed.consume()`` inside a dedicated daemon thread and
pushes incoming ``TickEvent`` items into a bounded ``queue.Queue(maxsize=10000)``
with a drop-oldest backpressure policy and exponential reconnect + jitter.

Single Responsibility: Thread lifecycle, bounded queue, and reconnect loop.
"""

from __future__ import annotations

import logging
import queue
import random
import threading
import time
from collections.abc import Callable

from backend.app.brokers.base import BaseBrokerAdapter, InstrumentRecord, TickEvent
from backend.app.core.config import settings

logger = logging.getLogger(__name__)


class FeedWorker:
    """Dedicated daemon-thread runner around a blocking broker LTP stream."""

    def __init__(
        self,
        adapter: BaseBrokerAdapter,
        *,
        maxsize: int | None = None,
        backoff_base_sec: float = 1.0,
        backoff_cap_sec: float = 30.0,
    ) -> None:
        self._adapter = adapter
        cap = maxsize if maxsize is not None else settings.feed.tick_queue_maxsize
        self._queue: queue.Queue[TickEvent] = queue.Queue(maxsize=cap)
        self._backoff_base = backoff_base_sec
        self._backoff_cap = backoff_cap_sec
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.dropped_overflow_count: int = 0
        self.reconnect_count: int = 0

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def queue_size(self) -> int:
        return self._queue.qsize()

    def enqueue_tick(self, tick: TickEvent) -> None:
        """Push tick into bounded queue, dropping oldest on overflow (ARCH-002)."""
        try:
            self._queue.put_nowait(tick)
        except queue.Full:
            with self._lock:
                try:
                    self._queue.get_nowait()
                    self.dropped_overflow_count += 1
                except queue.Empty:
                    pass
                try:
                    self._queue.put_nowait(tick)
                except queue.Full:
                    self.dropped_overflow_count += 1

    def drain_ticks(self, *, max_items: int = 1000) -> list[TickEvent]:
        """Non-blocking drain for the FastAPI / aggregator loop."""
        items: list[TickEvent] = []
        for _ in range(max_items):
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def start(self, instruments: list[InstrumentRecord]) -> None:
        """Start the daemon feed consumer thread."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            args=(instruments,),
            name="quantpulse-feed-worker",
            daemon=True,
        )
        self._thread.start()

    def _run_loop(self, instruments: list[InstrumentRecord]) -> None:
        attempt = 0
        while not self._stop_event.is_set():
            try:
                consume_fn: Callable[[], None] = self._adapter.start_ltp_stream(
                    instruments, self.enqueue_tick
                )
                started_at = time.monotonic()
                consume_fn()
                if self._stop_event.is_set():
                    break
                if time.monotonic() - started_at >= 10.0:
                    attempt = 0
                attempt += 1
                self.reconnect_count += 1
                delay = min(self._backoff_cap, self._backoff_base * (2 ** min(attempt, 6)))
                jitter = random.uniform(0.0, 0.25 * delay)
                logger.warning(
                    "Feed consumer returned cleanly; reconnecting in %.2fs (attempt %d)",
                    delay + jitter,
                    attempt,
                )
                self._stop_event.wait(delay + jitter)
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                attempt += 1
                self.reconnect_count += 1
                delay = min(self._backoff_cap, self._backoff_base * (2 ** min(attempt, 6)))
                jitter = random.uniform(0.0, 0.25 * delay)
                logger.warning(
                    "Feed consumer exited (%s); reconnecting in %.2fs (attempt %d)",
                    exc,
                    delay + jitter,
                    attempt,
                )
                self._stop_event.wait(delay + jitter)

    def stop(self, *, timeout_sec: float = 2.0) -> None:
        """Signal disconnect and wait briefly for clean thread exit."""
        self._stop_event.set()
        self._adapter.stop_ltp_stream()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout_sec)
