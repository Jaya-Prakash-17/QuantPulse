"""Atomic latest-day & per-symbol historical NSE F&O options Parquet store (V2.7/V2.8).

Single Responsibility (`AGENT-013`):
- ``data/options/latest_fno_options.parquet``: single latest day's nearest 2 monthly
  expiries (~2-3 MB ZSTD level 3) for fast Setup Advisor EOD reads.
- ``data/options/{exchange}/{segment}/{SYMBOL}.parquet``: compact historical chain
  pruned to ATM +/- 5 strikes x nearest 2 monthly expiries (~50-80 MB total for 2020-2026).
- Never modifies or re-downloads historical Cash/Futures Parquet files.
"""

from __future__ import annotations

import contextlib
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from backend.app.core.config import REPO_ROOT, settings

# SEC-003: Strict path-component validation matching parquet_store.py
_SAFE_PART_RE = re.compile(r"^[A-Za-z0-9._&-]{1,64}$")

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
        pa.field("volume_contracts", pa.int64(), nullable=True),
        pa.field("lot_size", pa.int64(), nullable=True),
    ]
)

_CACHE_LOCK = threading.Lock()
_OPTIONS_CACHE: tuple[tuple[str, int, int], pd.DataFrame] | None = None

_HIST_CACHE_MAX_ITEMS = 64
_HIST_CACHE_MAX_BYTES = 32 * 1024 * 1024  # 32 MB cap
_HIST_CACHE: OrderedDict[tuple[str, int, int], tuple[pd.DataFrame, int]] = OrderedDict()
_HIST_CACHE_BYTES = 0

_COVERAGE_CACHE_TTL_SEC = 30.0
_COVERAGE_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}


def _options_dir() -> Path:
    return REPO_ROOT / settings.storage.data_dir / "options"


def _validate_part(part: str, label: str) -> str:
    if not part or ".." in part or not _SAFE_PART_RE.fullmatch(part):
        raise ValueError(f"Invalid path component for {label}: {part!r}")
    return part


def latest_options_snapshot_path() -> Path:
    """Return path to ``data/options/latest_fno_options.parquet``."""
    return _options_dir() / "latest_fno_options.parquet"


def options_history_path(
    symbol: str,
    exchange: str = "NSE",
    segment: str = "FNO",
) -> Path:
    """Return validated per-symbol historical options Parquet path."""
    ex = _validate_part(exchange.strip().upper(), "exchange")
    seg = _validate_part(segment.strip().upper(), "segment")
    sym = _validate_part(symbol.strip().upper(), "symbol")
    return _options_dir() / ex / seg / f"{sym}.parquet"


def clear_options_cache() -> None:
    """Clear latest snapshot, historical per-symbol LRU, and coverage caches."""
    global _OPTIONS_CACHE, _HIST_CACHE_BYTES
    with _CACHE_LOCK:
        _OPTIONS_CACHE = None
        _HIST_CACHE.clear()
        _HIST_CACHE_BYTES = 0
        _COVERAGE_CACHE.clear()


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


def _read_parquet_schema_safe(path: Path) -> pd.DataFrame:
    """Read Parquet safely even if created before ``volume_contracts`` existed."""
    table = pq.read_table(path)
    return _normalize_options_df(table.to_pandas())


def _atomic_write_parquet(path: Path, df: pd.DataFrame) -> Path:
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
    return path


def write_latest_options_snapshot(df: pd.DataFrame) -> Path:
    """Atomically overwrite ``latest_fno_options.parquet`` with ZSTD level 3."""
    from backend.app.storage.storage_guard import record_written_bytes

    path = _atomic_write_parquet(latest_options_snapshot_path(), df)
    with contextlib.suppress(OSError):
        record_written_bytes(path.stat().st_size)
    global _OPTIONS_CACHE
    with _CACHE_LOCK:
        _OPTIONS_CACHE = None
        _COVERAGE_CACHE.clear()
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

    df = _read_parquet_schema_safe(path)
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
    snap_dt = str(df["snapshot_date"].max()) if not df.empty else None
    sym_n = int(df["symbol"].nunique()) if not df.empty else 0
    size_kb = round(path.stat().st_size / 1024.0, 1)
    return {
        "exists": True,
        "snapshot_date": snap_dt,
        "row_count": int(len(df)),
        "symbols_count": sym_n,
        "file_size_kb": size_kb,
    }


def filter_near_atm_options(
    opt_df: pd.DataFrame,
    spot_by_symbol: dict[str, float],
    *,
    strikes_each_side: int = 5,
) -> pd.DataFrame:
    """Keep ATM +/- ``strikes_each_side`` strikes per (symbol, expiry, option_type).

    When ``spot_by_symbol`` lacks a symbol, retains top ``2 * strikes_each_side + 1``
    strikes ranked by OI then volume.
    """
    if opt_df.empty:
        return opt_df.copy()
    k_side = max(0, int(strikes_each_side))
    max_keep = 2 * k_side + 1
    kept_parts: list[pd.DataFrame] = []
    norm_spots = {k.strip().upper(): float(v) for k, v in spot_by_symbol.items() if v and v > 0}

    for (sym, _exp, _opt_t), grp in opt_df.groupby(
        ["symbol", "expiry_date", "option_type"], sort=False
    ):
        if len(grp) <= max_keep:
            kept_parts.append(grp)
            continue
        spot = norm_spots.get(str(sym).upper())
        if spot is not None and spot > 0:
            uniq_strikes = sorted({float(s) for s in grp["strike_price"].tolist()})
            atm_idx = min(range(len(uniq_strikes)), key=lambda i: abs(uniq_strikes[i] - spot))
            lo = max(0, atm_idx - k_side)
            hi = min(len(uniq_strikes), atm_idx + k_side + 1)
            keep_strikes = set(uniq_strikes[lo:hi])
            kept_parts.append(grp[grp["strike_price"].astype(float).isin(keep_strikes)])
        else:
            ranked = grp.assign(
                _oi_sort=pd.to_numeric(grp["oi"], errors="coerce").fillna(0.0),
                _vol_sort=pd.to_numeric(grp["volume"], errors="coerce").fillna(0.0),
            ).sort_values(["_oi_sort", "_vol_sort"], ascending=[False, False])
            kept_parts.append(ranked.head(max_keep).drop(columns=["_oi_sort", "_vol_sort"]))

    if not kept_parts:
        return pd.DataFrame(columns=list(opt_df.columns))
    return pd.concat(kept_parts, ignore_index=True)


def append_options_history(
    symbol: str,
    new_df: pd.DataFrame,
    *,
    exchange: str = "NSE",
    segment: str = "FNO",
) -> int:
    """Append & deduplicate per-symbol historical options rows atomically."""
    if new_df.empty:
        return 0
    path = options_history_path(symbol, exchange=exchange, segment=segment)
    norm_new = _normalize_options_df(new_df)
    if path.is_file():
        existing = _read_parquet_schema_safe(path)
        combined = pd.concat([existing, norm_new], ignore_index=True)
    else:
        combined = norm_new

    combined = combined.drop_duplicates(
        subset=["snapshot_date", "expiry_date", "strike_price", "option_type"],
        keep="last",
    )
    combined = combined.sort_values(
        ["snapshot_date", "expiry_date", "option_type", "strike_price"]
    ).reset_index(drop=True)
    from backend.app.storage.storage_guard import record_written_bytes

    _atomic_write_parquet(path, combined)
    with contextlib.suppress(OSError):
        record_written_bytes(path.stat().st_size)

    # Invalidate LRU entry for this symbol and coverage TTL cache
    resolved_prefix = str(path.resolve())
    global _HIST_CACHE_BYTES
    with _CACHE_LOCK:
        stale_keys = [k for k in _HIST_CACHE if k[0] == resolved_prefix]
        for k in stale_keys:
            _, b = _HIST_CACHE.pop(k)
            _HIST_CACHE_BYTES -= b
        _COVERAGE_CACHE.clear()
    return int(len(combined))


def read_options_history(
    symbol: str,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    tail_days: int | None = None,
    exchange: str = "NSE",
    segment: str = "FNO",
) -> pd.DataFrame:
    """Read per-symbol historical options via bounded mtime+size LRU cache."""
    global _HIST_CACHE_BYTES
    try:
        path = options_history_path(symbol, exchange=exchange, segment=segment)
    except ValueError:
        return pd.DataFrame(columns=[f.name for f in OPTIONS_SCHEMA])
    if not path.is_file():
        return pd.DataFrame(columns=[f.name for f in OPTIONS_SCHEMA])
    try:
        st = path.stat()
        key = (str(path.resolve()), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return pd.DataFrame(columns=[f.name for f in OPTIONS_SCHEMA])

    with _CACHE_LOCK:
        cached = _HIST_CACHE.get(key)
        if cached is not None:
            _HIST_CACHE.move_to_end(key)
            df = cached[0].copy(deep=False)
        else:
            df = None

    if df is None:
        raw_df = _read_parquet_schema_safe(path)
        est_bytes = int(raw_df.memory_usage(deep=False).sum()) if not raw_df.empty else 0
        if est_bytes <= _HIST_CACHE_MAX_BYTES // 2:
            with _CACHE_LOCK:
                existing = _HIST_CACHE.pop(key, None)
                if existing is not None:
                    _HIST_CACHE_BYTES -= existing[1]
                while _HIST_CACHE and (
                    len(_HIST_CACHE) >= _HIST_CACHE_MAX_ITEMS
                    or _HIST_CACHE_BYTES + est_bytes > _HIST_CACHE_MAX_BYTES
                ):
                    _, (_, evicted_bytes) = _HIST_CACHE.popitem(last=False)
                    _HIST_CACHE_BYTES -= evicted_bytes
                _HIST_CACHE[key] = (raw_df, est_bytes)
                _HIST_CACHE_BYTES += est_bytes
        df = raw_df.copy(deep=False)

    if df.empty:
        return df
    if start_date:
        df = df[df["snapshot_date"] >= start_date]
    if end_date:
        df = df[df["snapshot_date"] <= end_date]
    if tail_days is not None and tail_days > 0 and not df.empty:
        uniq_dates = sorted(df["snapshot_date"].unique().tolist())
        if len(uniq_dates) > tail_days:
            keep_set = set(uniq_dates[-tail_days:])
            df = df[df["snapshot_date"].isin(keep_set)]
    return df.reset_index(drop=True)


def _decode_parquet_stat_str(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="ignore")
    return str(val)


def _extract_date_bounds_from_file(path: Path) -> tuple[int, str | None, str | None]:
    """Read row count and snapshot_date min/max from Parquet footer statistics.

    Falls back to reading only the ``snapshot_date`` column if any row group
    lacks ``has_min_max`` footer statistics.
    """
    pf = pq.ParquetFile(path)
    meta = pf.metadata
    num_rows = int(meta.num_rows)
    if num_rows == 0 or "snapshot_date" not in pf.schema_arrow.names:
        return num_rows, None, None

    col_idx = pf.schema_arrow.get_field_index("snapshot_date")
    p_min: str | None = None
    p_max: str | None = None
    stats_complete = True
    for rg_idx in range(meta.num_row_groups):
        stats = meta.row_group(rg_idx).column(col_idx).statistics
        if stats is None or not stats.has_min_max:
            stats_complete = False
            break
        rg_min = _decode_parquet_stat_str(stats.min)
        rg_max = _decode_parquet_stat_str(stats.max)
        if rg_min is not None and (p_min is None or rg_min < p_min):
            p_min = rg_min
        if rg_max is not None and (p_max is None or rg_max > p_max):
            p_max = rg_max

    if not stats_complete:
        col_tbl = pf.read(columns=["snapshot_date"])
        vals = [str(v) for v in col_tbl.column("snapshot_date").to_pylist() if v is not None]
        if vals:
            p_min = min(vals)
            p_max = max(vals)
        else:
            p_min = None
            p_max = None
    return num_rows, p_min, p_max


def get_options_history_coverage(
    exchange: str = "NSE",
    segment: str = "FNO",
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Return compact disk/coverage metadata via footer stats & 30s TTL cache."""
    ex = _validate_part(exchange.strip().upper(), "exchange")
    seg = _validate_part(segment.strip().upper(), "segment")
    hist_dir = _options_dir() / ex / seg
    latest_path = latest_options_snapshot_path()
    cache_key = (str(hist_dir.resolve()), str(latest_path.resolve()))
    now = time.monotonic()

    if not force_refresh:
        with _CACHE_LOCK:
            cached = _COVERAGE_CACHE.get(cache_key)
            if cached is not None and (now - cached[0]) < _COVERAGE_CACHE_TTL_SEC:
                return dict(cached[1])

    latest_meta = get_latest_options_snapshot_meta()

    if not hist_dir.is_dir():
        result: dict[str, Any] = {
            "symbols_count": 0,
            "total_rows": 0,
            "total_size_mb": 0.0,
            "min_date": None,
            "max_date": None,
            "latest_snapshot": latest_meta,
        }
        with _CACHE_LOCK:
            _COVERAGE_CACHE[cache_key] = (now, result)
        return dict(result)

    symbols_count = 0
    total_rows = 0
    total_bytes = 0
    min_dt: str | None = None
    max_dt: str | None = None

    with os.scandir(hist_dir) as it:
        for entry in it:
            if not entry.name.endswith(".parquet"):
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                total_bytes += entry.stat(follow_symlinks=False).st_size
                symbols_count += 1
                num_rows, p_min, p_max = _extract_date_bounds_from_file(Path(entry.path))
                total_rows += num_rows
                if p_min is not None and (min_dt is None or p_min < min_dt):
                    min_dt = p_min
                if p_max is not None and (max_dt is None or p_max > max_dt):
                    max_dt = p_max
            except Exception:
                continue

    result = {
        "symbols_count": symbols_count,
        "total_rows": total_rows,
        "total_size_mb": round(total_bytes / (1024.0 * 1024.0), 2),
        "min_date": min_dt,
        "max_date": max_dt,
        "latest_snapshot": latest_meta,
    }
    with _CACHE_LOCK:
        _COVERAGE_CACHE[cache_key] = (now, result)
    return dict(result)
