"""Category-aware async token-bucket rate limiter (DATA-004).

Groww enforces separate rate-limit buckets per API category (SRC-01).
QuantPulse stays conservatively below provider ceilings using both
per-second burst tokens and per-minute (plus optional per-day) quotas.

Single Responsibility: Async rate-limiting primitives only.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass
from enum import Enum


class RateCategory(str, Enum):
    """Groww API rate-limit categories (DATA-004, SRC-01)."""

    AUTH = "auth"
    LIVE_DATA = "live_data"
    NON_TRADING = "non_trading"
    ORDERS = "orders"


@dataclass(frozen=True, slots=True)
class CategoryQuota:
    """Rate limits for one API category."""

    per_second: int
    per_minute: int
    per_day: int | None = None


class AsyncTokenBucket:
    """Dual-window (per-second + per-minute + optional per-day) async rate limiter."""

    def __init__(self, quota: CategoryQuota) -> None:
        if quota.per_second <= 0 or quota.per_minute <= 0:
            raise ValueError("Rate quotas must be positive integers.")
        self._quota = quota
        self._lock = asyncio.Lock()
        self._sec_hits: deque[float] = deque()
        self._min_hits: deque[float] = deque()
        self._day_hits: deque[float] = deque()

    @property
    def quota(self) -> CategoryQuota:
        return self._quota

    def _prune(self, now: float) -> None:
        while self._sec_hits and now - self._sec_hits[0] >= 1.0:
            self._sec_hits.popleft()
        while self._min_hits and now - self._min_hits[0] >= 60.0:
            self._min_hits.popleft()
        while self._day_hits and now - self._day_hits[0] >= 86400.0:
            self._day_hits.popleft()

    async def acquire(self) -> None:
        """Wait until one request slot is available across all configured windows."""
        while True:
            wait_for = 0.0
            async with self._lock:
                now = time.monotonic()
                self._prune(now)

                waits: list[float] = []
                if len(self._sec_hits) >= self._quota.per_second:
                    waits.append(max(0.0, 1.0 - (now - self._sec_hits[0])))
                if len(self._min_hits) >= self._quota.per_minute:
                    waits.append(max(0.0, 60.0 - (now - self._min_hits[0])))
                if (
                    self._quota.per_day is not None
                    and len(self._day_hits) >= self._quota.per_day
                ):
                    waits.append(max(0.0, 86400.0 - (now - self._day_hits[0])))

                if not waits:
                    self._sec_hits.append(now)
                    self._min_hits.append(now)
                    if self._quota.per_day is not None:
                        self._day_hits.append(now)
                    return

                wait_for = max(waits)

            await asyncio.sleep(max(wait_for, 0.005))

    def try_acquire(self) -> bool:
        """Non-blocking slot acquisition for tests and fast-fail checks."""
        now = time.monotonic()
        self._prune(now)
        if len(self._sec_hits) >= self._quota.per_second:
            return False
        if len(self._min_hits) >= self._quota.per_minute:
            return False
        if (
            self._quota.per_day is not None
            and len(self._day_hits) >= self._quota.per_day
        ):
            return False
        self._sec_hits.append(now)
        self._min_hits.append(now)
        if self._quota.per_day is not None:
            self._day_hits.append(now)
        return True


class RateLimiterRegistry:
    """Registry holding independent token buckets per Groww API category."""

    def __init__(
        self,
        *,
        auth_per_day: int = 5,
        live_per_sec: int = 4,
        live_per_min: int = 180,
        non_trading_per_sec: int = 8,
        non_trading_per_min: int = 300,
    ) -> None:
        self._buckets: dict[RateCategory, AsyncTokenBucket] = {
            RateCategory.AUTH: AsyncTokenBucket(
                CategoryQuota(per_second=1, per_minute=5, per_day=auth_per_day)
            ),
            RateCategory.LIVE_DATA: AsyncTokenBucket(
                CategoryQuota(per_second=live_per_sec, per_minute=live_per_min)
            ),
            RateCategory.NON_TRADING: AsyncTokenBucket(
                CategoryQuota(
                    per_second=non_trading_per_sec,
                    per_minute=non_trading_per_min,
                )
            ),
            RateCategory.ORDERS: AsyncTokenBucket(
                CategoryQuota(per_second=5, per_minute=150)
            ),
        }

    def bucket(self, category: RateCategory) -> AsyncTokenBucket:
        """Return the independent bucket for ``category``."""
        return self._buckets[category]

    async def acquire(self, category: RateCategory) -> None:
        """Acquire a rate-limit slot in the requested category."""
        await self._buckets[category].acquire()
