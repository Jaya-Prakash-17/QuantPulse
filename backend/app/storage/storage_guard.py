"""Storage guard — disk budget enforcement and old-candle roll-up.

ARCH-004: Check free disk >= 500 MB, data/ cap <= 2.0 GB before writes.
ARCH-005: 90-day 1m->15m candle roll-up to control storage growth.
Single Responsibility: Storage budget checks and Parquet retention maintenance.
"""

from __future__ import annotations

import contextlib
import logging
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pandas as pd

from backend.app.core.config import REPO_ROOT, settings
from backend.app.core.exceptions import DiskSpaceLowError, StorageCapExceededError
from backend.app.storage.parquet_store import append_candles, read_candles, write_candles

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RollupStats:
    """Summary returned by 1m->15m candle roll-up maintenance."""

    files_scanned: int
    rows_rolled_up: int
    rows_remaining_1m: int


def _data_dir() -> Path:
    """Resolve the data/ directory."""
    return REPO_ROOT / settings.storage.data_dir


def get_data_dir_size_bytes() -> int:
    """Calculate total size of everything in data/ (Parquet + SQLite + logs + exports)."""
    data_dir = _data_dir()
    if not data_dir.exists():
        return 0
    total = 0
    for p in data_dir.rglob("*"):
        if p.is_file():
            with contextlib.suppress(OSError):
                total += p.stat().st_size
    return total


def get_free_disk_bytes() -> int:
    """Get free disk space on the drive containing data/."""
    data_dir = _data_dir()
    target = data_dir if data_dir.exists() else REPO_ROOT
    usage = shutil.disk_usage(str(target))
    return usage.free


def check_storage_budget() -> None:
    """Enforce ARCH-004 storage guards. Raises on violation.

    Checks:
    1. Free OS disk >= os_free_disk_min_mb (default 500 MB).
    2. data/ total size <= data_storage_cap_gb (default 2.0 GB).
    """
    free_bytes = get_free_disk_bytes()
    min_free_bytes = settings.storage.os_free_disk_min_mb * 1024 * 1024
    if free_bytes < min_free_bytes:
        raise DiskSpaceLowError(
            f"Free disk space ({free_bytes / 1024 / 1024:.0f} MB) is below "
            f"the safety margin ({settings.storage.os_free_disk_min_mb} MB). "
            "Halting non-essential writes (ARCH-004)."
        )

    data_bytes = get_data_dir_size_bytes()
    cap_bytes = int(settings.storage.data_storage_cap_gb * 1024 * 1024 * 1024)
    if data_bytes > cap_bytes:
        raise StorageCapExceededError(
            f"data/ directory ({data_bytes / 1024 / 1024:.0f} MB) exceeds "
            f"the storage cap ({settings.storage.data_storage_cap_gb} GB). "
            "Run rollup or prune old data (ARCH-004)."
        )

    logger.debug(
        "Storage OK: data/=%.1f MB / %.1f GB cap, free disk=%.1f GB",
        data_bytes / 1024 / 1024,
        settings.storage.data_storage_cap_gb,
        free_bytes / 1024 / 1024 / 1024,
    )


def list_parquet_files(interval: str | None = None) -> list[Path]:
    """List all .parquet files in data/parquet/, optionally filtered by interval."""
    parquet_root = _data_dir() / "parquet"
    if not parquet_root.exists():
        return []
    files = list(parquet_root.rglob("*.parquet"))
    if interval:
        files = [f for f in files if f.parent.name == interval]
    return files


def _aggregate_1m_to_15m(df: pd.DataFrame) -> pd.DataFrame:
    """Aggregate closed 1m UTC bars into 15m OHLCV+OI bars (DATA-006 compliant)."""
    if df.empty:
        return df.copy()

    work = df.sort_values("bar_open_time").copy()
    work["bucket_open"] = pd.to_datetime(work["bar_open_time"], utc=True).dt.floor("15min")

    grouped = work.groupby("bucket_open", sort=True)
    rolled = pd.DataFrame(
        {
            "bar_open_time": grouped["bucket_open"].first(),
            "bar_close_time": grouped["bucket_open"].first() + pd.Timedelta(minutes=15),
            "open": grouped["open"].first(),
            "high": grouped["high"].max(),
            "low": grouped["low"].min(),
            "close": grouped["close"].last(),
            # Keep NULL if all constituent bars had NULL volume/oi (DATA-006)
            "volume": grouped["volume"].sum(min_count=1),
            "oi": grouped["oi"].last(),
            "is_closed": grouped["is_closed"].all(),
            "source": grouped["source"].last(),
        }
    ).reset_index(drop=True)
    return rolled


def rollup_1m_to_15m(
    *,
    now_utc: datetime | None = None,
    older_than_days: int | None = None,
) -> RollupStats:
    """Roll up closed 1m candles older than retention window into 15m Parquet files.

    Writes 15m bars atomically first, then rewrites the 1m file with only
    remaining bars so a crash never loses historical data.
    """
    retention_days = (
        older_than_days
        if older_than_days is not None
        else settings.storage.rollup_1m_to_15m_after_days
    )
    ref_now = now_utc or datetime.now(UTC)
    cutoff = pd.Timestamp(ref_now - timedelta(days=retention_days))
    if cutoff.tzinfo is None:
        cutoff = cutoff.tz_localize("UTC")

    one_min_files = list_parquet_files(interval="1m")
    total_rolled = 0
    total_remaining = 0

    for file_path in one_min_files:
        # Path structure: .../parquet/{exchange}/{segment}/1m/{symbol}.parquet
        try:
            symbol = file_path.stem
            segment = file_path.parents[1].name
            exchange = file_path.parents[2].name
        except IndexError:
            continue

        df = read_candles(exchange, segment, "1m", symbol)
        if df.empty:
            continue

        open_ts = pd.to_datetime(df["bar_open_time"], utc=True)
        eligible_mask = (open_ts < cutoff) & df["is_closed"].astype(bool)
        old_df = df.loc[eligible_mask]
        keep_df = df.loc[~eligible_mask]

        if old_df.empty:
            total_remaining += len(df)
            continue

        rolled_15m = _aggregate_1m_to_15m(old_df)
        append_candles(rolled_15m, exchange, segment, "15m", symbol)
        write_candles(keep_df, exchange, segment, "1m", symbol)

        total_rolled += len(old_df)
        total_remaining += len(keep_df)
        logger.info(
            "Rolled up %d 1m rows -> %d 15m rows for %s/%s/%s (%d 1m retained)",
            len(old_df),
            len(rolled_15m),
            exchange,
            segment,
            symbol,
            len(keep_df),
        )

    return RollupStats(
        files_scanned=len(one_min_files),
        rows_rolled_up=total_rolled,
        rows_remaining_1m=total_remaining,
    )
