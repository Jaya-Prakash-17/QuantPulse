"""Atomic latest-day NSE F&O options snapshot store (QuantPulse V2.7).

Single Responsibility (`AGENT-013`):
Stores strictly the **single latest trading day's** nearest 2 monthly expiries in
``data/options/latest_fno_options.parquet`` (~2-3 MB ZSTD Parquet) with mtime-keyed
in-memory caching. Never touches historical Cash/Futures 2020-2026 Parquet files.
"""

from __future__ import annotations

import contextlib
import os
import threading
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.core.config import REPO_ROOT, settings

OPTIONS_SCHEMA = pa.schema(
    [
        pa.field("snapshot_date", pa.string(), nullable=False),
        pa.field("symbol", pa.string(), nullable=False),
        pa.field("instrument_type", pa.string(), nullable=False),
        pa.field("expiry_date", pa.string(), nullable=False),
        pa.field("strike_price", pa.float64(), nullable=False),
        pa.field("option_type", pa.string(), nullable=False),
        pa.field("open", pa.float64(), nullable=True),
        pa.field("high", pa.float64(), nullable=True),
        pa.field("low", pa.float64(), nullable=True),
        pa.field("close", pa.float64(), nullable=False),
        pa.field("settle_price", pa.float64(), nullable=True),
        pa.field("oi", pa.int64(), nullable=True),
        pa.field("volume", pa.int64(), nullable=True),
        pa.field("lot_size", pa.int64(), nullable=True),
    ]
)

_CACHE_LOCK = threading.Lock()
_OPTIONS_CACHE: tuple[tuple[str, int, int], pd.DataFrame] | None = None


def _options_dir() -> Path:
    return REPO_ROOT / settings.storage.data_dir / "options"


def latest_options_snapshot_path() -> Path:
    """Return path to ``data/options/latest_fno_options.parquet``."""
    return _options_dir() / "latest_fno_options.parquet"


def clear_options_cache() -> None:
    """Clear the cached latest options snapshot DataFrame."""
    global _OPTIONS_CACHE
    with _CACHE_LOCK:
        _OPTIONS_CACHE = None


def _normalize_options_df(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    for field in OPTIONS_SCHEMA:
        name = field.name
        if name not in df.columns:
            out[name] = None
        elif pa.types.is_string(field.type):
            out[name] = df[name].astype(str)
        elif pa.types.is_floating(field.type):
            out[name] = pd.to_numeric(df[name], errors="coerce").astype("float64")
        elif pa.types.is_integer(field.type):
            out[name] = pd.to_numeric(df[name], errors="coerce").round().astype("Int64")
    return out


def write_latest_options_snapshot(df: pd.DataFrame) -> Path:
    """Atomically overwrite ``latest_fno_options.parquet`` with ZSTD compression."""
    path = latest_options_snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    norm = _normalize_options_df(df)
    table = pa.Table.from_pandas(norm, schema=OPTIONS_SCHEMA, preserve_index=False)
    tmp = path.with_suffix(".parquet.tmp")
    try:
        pq.write_table(table, tmp, compression="zstd", compression_level=3)
        with tmp.open("rb+") as fh:
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise
    clear_options_cache()
    return path


def read_latest_options_snapshot() -> pd.DataFrame:
    """Read latest options snapshot via mtime+size keyed in-memory cache."""
    global _OPTIONS_CACHE
    path = latest_options_snapshot_path()
    if not path.is_file():
        return pd.DataFrame(columns=[f.name for f in OPTIONS_SCHEMA])
    try:
        st = path.stat()
        key = (str(path.resolve()), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return pd.DataFrame(columns=[f.name for f in OPTIONS_SCHEMA])

    with _CACHE_LOCK:
        if _OPTIONS_CACHE is not None and _OPTIONS_CACHE[0] == key:
            return _OPTIONS_CACHE[1].copy(deep=False)

    table = pq.read_table(path, schema=OPTIONS_SCHEMA)
    df = table.to_pandas()
    with _CACHE_LOCK:
        _OPTIONS_CACHE = (key, df)
    return df.copy(deep=False)


def get_latest_options_snapshot_meta() -> dict[str, Any]:
    """Return compact metadata describing the cached options snapshot."""
    path = latest_options_snapshot_path()
    if not path.is_file():
        return {
            "exists": False,
            "snapshot_date": None,
            "row_count": 0,
            "symbols_count": 0,
            "file_size_kb": 0.0,
        }
    df = read_latest_options_snapshot()
    snap_dt = str(df["snapshot_date"].iloc[0]) if not df.empty else None
    sym_n = int(df["symbol"].nunique()) if not df.empty else 0
    size_kb = round(path.stat().st_size / 1024.0, 1)
    return {
        "exists": True,
        "snapshot_date": snap_dt,
        "row_count": int(len(df)),
        "symbols_count": sym_n,
        "file_size_kb": size_kb,
    }
