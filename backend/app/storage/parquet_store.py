"""Parquet candle lake store — atomic writes with ZSTD compression.

ARCH-004: Atomic .tmp -> fsync -> os.replace() writes.
§2.2: Partition path data/parquet/{exchange}/{segment}/{interval}/{symbol}.parquet
      All timestamps stored in UTC (TIMESTAMPTZ).
Single Responsibility: Parquet file I/O for the candle lake.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.core.config import REPO_ROOT, settings

logger = logging.getLogger(__name__)
_IST = ZoneInfo("Asia/Kolkata")
_NON_INTRADAY_INTERVALS = frozenset({"1D", "1W", "1M"})
_NSE_CLOSE_MINS_IST = 15 * 60 + 30
_PARQUET_CACHE_MAX_ITEMS = 1500
_PARQUET_CACHE_MAX_BYTES = 120 * 1024 * 1024  # 120 MB cap per worker/process
SCREENER_TAIL_ROWS: dict[str, int | None] = {
    "1M": None,  # ~75-85 bars total; keep full
    "1W": 260,   # 5 years of weekly bars
    "1D": 500,   # ~2 years of daily bars (2.5x EMA200 warmup)
    "1H": 500,   # ~75 trading days of hourly bars
    "15m": 500,
}
_CACHE_LOCK = threading.Lock()
_PARQUET_CACHE: OrderedDict[tuple[str, int, int, int | None], tuple[pd.DataFrame, int]] = (
    OrderedDict()
)
_PARQUET_CACHE_BYTES = 0


def clear_parquet_cache() -> None:
    """Clear the bounded in-process Parquet LRU cache."""
    global _PARQUET_CACHE_BYTES
    with _CACHE_LOCK:
        _PARQUET_CACHE.clear()
        _PARQUET_CACHE_BYTES = 0

# SEC-003: Strict path-component validation (allows '&' for NSE tickers like M&M, GET&D)
_SAFE_PART_RE = re.compile(r"^[A-Za-z0-9._&-]{1,64}$")
_ALLOWED_SOURCES = frozenset(
    {
        "GROWW_HIST",
        "GROWW_LTP_AGG",
        "NSE_BHAVCOPY_EOD",
        "YFINANCE_HIST",
        "ANGEL_HIST",
        "ANGEL_WS_AGG",
        "UPSTOX_HIST",
        "UPSTOX_WS_AGG",
        "LOCAL_CSV",
    }
)

# ---------------------------------------------------------------------------
# Canonical Parquet schema (§2.2)
# ---------------------------------------------------------------------------
CANDLE_SCHEMA = pa.schema(
    [
        pa.field("bar_open_time", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("bar_close_time", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("open", pa.float64(), nullable=False),
        pa.field("high", pa.float64(), nullable=False),
        pa.field("low", pa.float64(), nullable=False),
        pa.field("close", pa.float64(), nullable=False),
        pa.field("volume", pa.int64(), nullable=True),   # NULL on provisional bars
        pa.field("oi", pa.int64(), nullable=True),        # NULL on provisional bars
        pa.field("is_closed", pa.bool_(), nullable=False),
        pa.field("source", pa.string(), nullable=False),  # GROWW_HIST | GROWW_LTP_AGG
    ]
)

SourceType = Literal[
    "GROWW_HIST",
    "GROWW_LTP_AGG",
    "NSE_BHAVCOPY_EOD",
    "YFINANCE_HIST",
    "ANGEL_HIST",
    "ANGEL_WS_AGG",
    "UPSTOX_HIST",
    "UPSTOX_WS_AGG",
    "LOCAL_CSV",
]


def _data_dir() -> Path:
    """Resolve the data/ directory (AGENT-001: within repo root)."""
    return REPO_ROOT / settings.storage.data_dir


def _validate_part(part: str, label: str) -> str:
    """Reject empty components, '..', slashes, or drive letters (SEC-003)."""
    if not part or ".." in part or not _SAFE_PART_RE.fullmatch(part):
        raise ValueError(f"Invalid path component for {label}: {part!r}")
    return part


def parquet_path(
    exchange: str,
    segment: str,
    interval: str,
    symbol: str,
) -> Path:
    """Build the canonical partition path for a symbol's candle file.

    Returns: data/parquet/{exchange}/{segment}/{interval}/{symbol}.parquet
    """
    ex = _validate_part(exchange, "exchange")
    seg = _validate_part(segment, "segment")
    iv = _validate_part(interval, "interval")
    sym = _validate_part(symbol, "symbol")
    return _data_dir() / "parquet" / ex / seg / iv / f"{sym}.parquet"


def write_candles(
    df: pd.DataFrame,
    exchange: str,
    segment: str,
    interval: str,
    symbol: str,
    *,
    validate_schema: bool = True,
) -> Path:
    """Write a DataFrame of candles to Parquet with atomic rename.

    ARCH-004: Writes to .parquet.tmp, flushes/fsyncs on the open write handle,
    then atomically os.replace()s into place. Checks storage cap and free disk
    before writing.
    """
    from backend.app.storage.storage_guard import check_storage_budget, record_written_bytes

    check_storage_budget()

    target = parquet_path(exchange, segment, interval, symbol)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(".parquet.tmp")

    if validate_schema:
        _validate_candle_df(df)

    normalized = _normalize_df(df)
    table = pa.Table.from_pandas(normalized, schema=CANDLE_SCHEMA, preserve_index=False)

    try:
        with open(tmp_path, "wb") as handle:
            pq.write_table(
                table,
                handle,
                compression=settings.storage.parquet_compression,
                coerce_timestamps="us",
                allow_truncated_timestamps=False,
            )
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise

    with contextlib.suppress(OSError):
        record_written_bytes(target.stat().st_size)

    logger.info("Wrote %d candles to %s", len(normalized), target)
    return target


def clamp_intraday_session_close(df: pd.DataFrame, interval: str) -> pd.DataFrame:
    """Vectorized clamp of stale intraday bar_close_time > 15:30 IST to 15:30 IST (UTC)."""
    if (
        df.empty
        or interval in _NON_INTRADAY_INTERVALS
        or "bar_open_time" not in df.columns
        or "bar_close_time" not in df.columns
    ):
        return df
    open_ist = pd.to_datetime(df["bar_open_time"], utc=True).dt.tz_convert(_IST)
    close_ist = pd.to_datetime(df["bar_close_time"], utc=True).dt.tz_convert(_IST)
    open_mins = open_ist.dt.hour * 60 + open_ist.dt.minute
    close_mins = close_ist.dt.hour * 60 + close_ist.dt.minute
    mask = (open_mins < _NSE_CLOSE_MINS_IST) & (
        (close_ist.dt.date > open_ist.dt.date) | (close_mins > _NSE_CLOSE_MINS_IST)
    )
    if not mask.any():
        return df
    out = df.copy()
    session_close_ist = open_ist.loc[mask].dt.normalize() + pd.Timedelta(
        hours=15, minutes=30
    )
    out.loc[mask, "bar_close_time"] = session_close_ist.dt.tz_convert("UTC")
    return out


def read_candles(
    exchange: str,
    segment: str,
    interval: str,
    symbol: str,
    *,
    tail_rows: int | None = None,
) -> pd.DataFrame:
    """Read candles from Parquet via bounded mtime-keyed LRU cache (auto-invalidates on sync).

    When ``tail_rows`` is supplied (> 0), slices the PyArrow table before
    ``to_pandas()`` and ``clamp_intraday_session_close()`` for fast screener scans.
    Default ``tail_rows=None`` preserves full history for backtests and charts.
    """
    global _PARQUET_CACHE_BYTES
    path = parquet_path(exchange, segment, interval, symbol)
    if not path.is_file():
        return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])
    eff_tail = tail_rows if (tail_rows is not None and tail_rows > 0) else None
    try:
        st = path.stat()
        cache_key = (str(path.resolve()), int(st.st_mtime_ns), int(st.st_size), eff_tail)
    except OSError:
        return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

    with _CACHE_LOCK:
        cached = _PARQUET_CACHE.get(cache_key)
        if cached is not None:
            _PARQUET_CACHE.move_to_end(cache_key)
            # AUDIT20-02: Shallow copy isolates column/index mutations from the LRU cache.
            return cached[0].copy(deep=False)

    table = pq.read_table(path, schema=CANDLE_SCHEMA)
    if eff_tail is not None and table.num_rows > eff_tail:
        table = table.slice(table.num_rows - eff_tail, eff_tail)
    df = clamp_intraday_session_close(table.to_pandas(), interval)
    est_bytes = int(df.memory_usage(deep=False).sum()) if not df.empty else 0

    if est_bytes <= _PARQUET_CACHE_MAX_BYTES // 2:
        with _CACHE_LOCK:
            existing = _PARQUET_CACHE.pop(cache_key, None)
            if existing is not None:
                _PARQUET_CACHE_BYTES -= existing[1]
            while _PARQUET_CACHE and (
                len(_PARQUET_CACHE) >= _PARQUET_CACHE_MAX_ITEMS
                or _PARQUET_CACHE_BYTES + est_bytes > _PARQUET_CACHE_MAX_BYTES
            ):
                _, (_, evicted_bytes) = _PARQUET_CACHE.popitem(last=False)
                _PARQUET_CACHE_BYTES -= evicted_bytes
            _PARQUET_CACHE[cache_key] = (df, est_bytes)
            _PARQUET_CACHE_BYTES += est_bytes
        return df.copy(deep=False)
    return df


def append_candles(
    new_df: pd.DataFrame,
    exchange: str,
    segment: str,
    interval: str,
    symbol: str,
) -> Path:
    """Append new candles to an existing Parquet file (or create if missing).

    Normalizes incoming rows first and de-duplicates strictly on bar_open_time,
    keeping the latest row (AUDIT4-01).
    """
    existing = read_candles(exchange, segment, interval, symbol)
    if new_df.empty:
        combined = existing
    else:
        _validate_candle_df(new_df)
        norm_new = _normalize_df(new_df)
        if existing.empty:
            combined = norm_new
        else:
            combined = pd.concat([_normalize_df(existing), norm_new], ignore_index=True)
        combined = combined.drop_duplicates(subset=["bar_open_time"], keep="last")
    if not combined.empty:
        combined = combined.sort_values("bar_open_time").reset_index(drop=True)
    return write_candles(combined, exchange, segment, interval, symbol)


def _normalize_df(df: pd.DataFrame) -> pd.DataFrame:
    """Ensure UTC timestamps and nullable integer dtypes before PyArrow conversion."""
    out = df[[f.name for f in CANDLE_SCHEMA]].copy()
    for col in ("bar_open_time", "bar_close_time"):
        out[col] = pd.to_datetime(out[col], utc=True)
    for col in ("volume", "oi"):
        out[col] = pd.array(out[col], dtype="Int64")
    out["is_closed"] = out["is_closed"].astype(bool)
    out["source"] = out["source"].astype(str)
    return out


def _validate_candle_df(df: pd.DataFrame) -> None:
    """Validate DataFrame columns and source values against CANDLE_SCHEMA."""
    expected = {f.name for f in CANDLE_SCHEMA}
    actual = set(df.columns)
    missing = expected - actual
    if missing:
        raise ValueError(f"Missing candle columns: {missing}")

    if not df.empty:
        bad_sources = set(df["source"].astype(str).unique()) - _ALLOWED_SOURCES
        if bad_sources:
            raise ValueError(f"Invalid candle source(s): {sorted(bad_sources)}")
