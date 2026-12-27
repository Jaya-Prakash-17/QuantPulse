"""Unified bounded worker pool shared by Screener and Backtest routes (V2.5.1).

Single Responsibility (`AGENT-013`):
- Owns one shared bounded ``ProcessPoolExecutor`` (with ``ThreadPoolExecutor``
  fallback) so an 8 GB RAM Windows laptop never runs duplicate idle worker pools.
- Recovers automatically from ``BrokenProcessPool`` once, then falls back to
  ``asyncio.to_thread`` if process spawning continues to fail.
"""

from __future__ import annotations

import asyncio
import atexit
import concurrent.futures
import concurrent.futures.process
import logging
import os
import threading
from collections.abc import Callable
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

_T = TypeVar("_T")


def resolve_shared_pool_max_workers() -> int:
    """Resolve worker cap from ``QUANTPULSE_WORKERS`` (clamped 1..8)."""
    raw = os.environ.get("QUANTPULSE_WORKERS", "").strip()
    if raw:
        try:
            parsed = int(raw)
        except ValueError:
            parsed = 0
        if parsed >= 1:
            return min(parsed, 8)
    return max(1, min((os.cpu_count() or 4) - 1, 4))


_SHARED_POOL_LOCK = threading.Lock()
_SHARED_POOL: concurrent.futures.Executor | None = None
_SHARED_POOL_MAX_WORKERS: int = resolve_shared_pool_max_workers()


def get_shared_pool_max_workers() -> int:
    """Return the configured bounded worker count for chunking."""
    return resolve_shared_pool_max_workers()


def _create_pool(max_workers: int) -> concurrent.futures.Executor:
    try:
        return concurrent.futures.ProcessPoolExecutor(max_workers=max_workers)
    except Exception as exc:
        logger.warning(
            "Shared ProcessPoolExecutor unavailable (%s); falling back to ThreadPoolExecutor",
            exc,
        )
        return concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)


def get_shared_pool() -> concurrent.futures.Executor:
    """Lazy-init and return the shared bounded executor."""
    global _SHARED_POOL, _SHARED_POOL_MAX_WORKERS
    with _SHARED_POOL_LOCK:
        desired = resolve_shared_pool_max_workers()
        if _SHARED_POOL is None:
            _SHARED_POOL_MAX_WORKERS = desired
            _SHARED_POOL = _create_pool(desired)
        return _SHARED_POOL


def reset_shared_pool(*, expected_pool: concurrent.futures.Executor | None = None) -> None:
    """Discard a broken pool so the next call creates a fresh executor.

    When ``expected_pool`` is provided, avoids tearing down a replacement pool
    that another coroutine already installed.
    """
    global _SHARED_POOL
    with _SHARED_POOL_LOCK:
        pool = _SHARED_POOL
        if expected_pool is not None and pool is not expected_pool:
            return
        _SHARED_POOL = None
    if pool is not None:
        try:
            pool.shutdown(wait=False, cancel_futures=True)
        except Exception as exc:
            logger.debug("Ignoring error shutting down reset shared pool: %s", exc)


async def run_in_shared_pool(
    loop: asyncio.AbstractEventLoop,
    fn: Callable[..., _T],
    *args: Any,
) -> _T:
    """Execute ``fn(*args)`` on the shared pool with BrokenProcessPool recovery."""
    for attempt in range(2):
        pool = get_shared_pool()
        try:
            return await loop.run_in_executor(pool, fn, *args)
        except concurrent.futures.process.BrokenProcessPool as exc:
            logger.warning(
                "Shared ProcessPoolExecutor broke on attempt %d/2 (%s); resetting pool",
                attempt + 1,
                exc,
            )
            reset_shared_pool(expected_pool=pool)
        except (OSError, PermissionError, RuntimeError) as exc:
            logger.warning(
                "Shared pool execution failed (%s); falling back to asyncio.to_thread",
                exc,
            )
            return await asyncio.to_thread(fn, *args)
    logger.warning(
        "Shared ProcessPoolExecutor broke twice; falling back to asyncio.to_thread"
    )
    return await asyncio.to_thread(fn, *args)


def shutdown_shared_pool() -> None:
    """Cleanly terminate the shared worker pool on app exit or lifespan shutdown."""
    reset_shared_pool()


atexit.register(shutdown_shared_pool)
