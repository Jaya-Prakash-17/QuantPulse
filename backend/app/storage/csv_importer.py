"""Read-only CSV candle importer & IST-session-aligned HTF resampler (ARCH-004, DATA-006).

Reads external 15m spot CSVs strictly read-only, filters to regular Indian
market hours (09:15-15:15 IST bar opens), converts timestamps to UTC, marks
all-zero spot volume as NULL (`pd.NA` rather than misleading 0 for OBV), and
writes canonical ZSTD Parquet partitions under ``data/parquet/``.

Single Responsibility: Local CSV ingestion & session-aligned resampling.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import pandas as pd

from backend.app.storage.parquet_store import CANDLE_SCHEMA, append_candles

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
ResampleTarget = Literal["1H", "1D", "1W", "1M"]


@dataclass(frozen=True, slots=True)
class SpotCsvImportResult:
    """Counts written for one CSV -> Parquet import batch."""

    symbol: str
    exchange: str
    segment: str
    rows_15m: int
    counts_by_interval: dict[str, int]


def load_15m_csv_to_candle_df(
    csv_path: Path,
    *,
    source: str = "GROWW_HIST",
    filter_market_hours: bool = True,
) -> pd.DataFrame:
    """Read a historical 15m CSV file (read-only) and normalize to CANDLE_SCHEMA."""
    if not csv_path.is_file():
        raise FileNotFoundError(f"Source CSV not found: {csv_path}")

    raw = pd.read_csv(csv_path)
    required = {"datetime", "open", "high", "low", "close"}
    missing = required - set(raw.columns)
    if missing:
        raise ValueError(f"CSV {csv_path.name} missing columns: {sorted(missing)}")

    if raw.empty:
        return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

    work = raw.copy()
    parsed_naive = pd.to_datetime(work["datetime"])
    ist_open = (
        parsed_naive.dt.tz_localize(IST)
        if parsed_naive.dt.tz is None
        else parsed_naive.dt.tz_convert(IST)
    )
    work["_ist_open"] = ist_open
    work = (
        work.drop_duplicates(subset=["_ist_open"], keep="last")
        .sort_values("_ist_open")
        .reset_index(drop=True)
    )

    if filter_market_hours:
        mins = work["_ist_open"].dt.hour * 60 + work["_ist_open"].dt.minute
        mask = (mins >= 9 * 60 + 15) & (mins <= 15 * 60 + 15)
        work = work.loc[mask].reset_index(drop=True)

    if work.empty:
        return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

    open_utc = work["_ist_open"].dt.tz_convert("UTC")
    close_utc = (work["_ist_open"] + pd.Timedelta(minutes=15)).dt.tz_convert("UTC")

    if "volume" in work.columns:
        vol_num = pd.to_numeric(work["volume"], errors="coerce")
        has_real_volume = bool((vol_num.fillna(0) != 0).any())
        vol_series = (
            pd.array(vol_num.round().astype("Int64"), dtype="Int64")
            if has_real_volume
            else pd.array([pd.NA] * len(work), dtype="Int64")
        )
    else:
        vol_series = pd.array([pd.NA] * len(work), dtype="Int64")

    return pd.DataFrame(
        {
            "bar_open_time": open_utc,
            "bar_close_time": close_utc,
            "open": pd.to_numeric(work["open"], errors="raise").astype("float64"),
            "high": pd.to_numeric(work["high"], errors="raise").astype("float64"),
            "low": pd.to_numeric(work["low"], errors="raise").astype("float64"),
            "close": pd.to_numeric(work["close"], errors="raise").astype("float64"),
            "volume": vol_series,
            "oi": pd.array([pd.NA] * len(work), dtype="Int64"),
            "is_closed": pd.Series(True, index=work.index, dtype=bool),
            "source": pd.Series(source, index=work.index, dtype=str),
        }
    )


def resample_15m_to_htf(
    df_15m: pd.DataFrame,
    target_interval: ResampleTarget,
) -> pd.DataFrame:
    """Resample canonical 15m UTC bars into NSE IST-session-aligned HTF candles."""
    if df_15m.empty:
        return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

    work = df_15m.sort_values("bar_open_time").copy()
    open_ist = pd.to_datetime(work["bar_open_time"], utc=True).dt.tz_convert(IST)

    if target_interval == "1H":
        # AUDIT3-05: Drop pre-open / post-close bars so no phantom 08:15 IST bucket forms.
        ist_times = open_ist.dt.time
        in_session = (ist_times >= time(9, 15)) & (ist_times < time(15, 30))
        work = work.loc[in_session].copy()
        if work.empty:
            return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])
        open_ist = open_ist.loc[in_session]
        session_open = open_ist.dt.normalize() + pd.Timedelta(hours=9, minutes=15)
        elapsed_min = ((open_ist - session_open).dt.total_seconds() // 60).astype("int64")
        hour_idx = elapsed_min // 60
        bucket_key: pd.Series = session_open + pd.to_timedelta(hour_idx * 60, unit="m")
    elif target_interval == "1D":
        bucket_key = open_ist.dt.date
    elif target_interval == "1W":
        bucket_key = open_ist.dt.tz_localize(None).dt.to_period("W-SUN")
    elif target_interval == "1M":
        bucket_key = open_ist.dt.tz_localize(None).dt.to_period("M")
    else:
        raise ValueError(f"Unsupported HTF resample target: {target_interval!r}")

    work["_bucket"] = bucket_key
    grouped = work.groupby("_bucket", sort=True)

    resampled = pd.DataFrame(
        {
            "bar_open_time": pd.to_datetime(grouped["bar_open_time"].min(), utc=True),
            "bar_close_time": pd.to_datetime(grouped["bar_close_time"].max(), utc=True),
            "open": grouped["open"].first().astype("float64"),
            "high": grouped["high"].max().astype("float64"),
            "low": grouped["low"].min().astype("float64"),
            "close": grouped["close"].last().astype("float64"),
            "volume": grouped["volume"].sum(min_count=1).astype("Int64"),
            "oi": grouped["oi"].last().astype("Int64"),
            "is_closed": grouped["is_closed"].all().astype(bool),
            "source": grouped["source"].last().astype(str),
        }
    ).reset_index(drop=True)
    if target_interval == "1H" and not resampled.empty:
        close_ist = resampled["bar_close_time"].dt.tz_convert(IST)
        open_bucket_ist = resampled["bar_open_time"].dt.tz_convert(IST)
        session_close_ist = open_bucket_ist.dt.normalize() + pd.Timedelta(
            hours=15, minutes=30
        )
        clamped_ist = close_ist.where(close_ist <= session_close_ist, session_close_ist)
        resampled["bar_close_time"] = clamped_ist.dt.tz_convert("UTC")
    return resampled


def resample_1d_to_htf(
    df_1d: pd.DataFrame,
    target_interval: Literal["1W", "1M"],
) -> pd.DataFrame:
    """Resample canonical 1D UTC bars into IST-aligned Weekly ('1W') or Monthly ('1M') bars."""
    if df_1d.empty:
        return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

    work = df_1d.sort_values("bar_open_time").copy()
    open_ist = pd.to_datetime(work["bar_open_time"], utc=True).dt.tz_convert(IST)

    if target_interval == "1W":
        bucket_key = open_ist.dt.tz_localize(None).dt.to_period("W-SUN")
    elif target_interval == "1M":
        bucket_key = open_ist.dt.tz_localize(None).dt.to_period("M")
    else:
        raise ValueError(f"Unsupported 1D resample target: {target_interval!r}")

    work["_bucket"] = bucket_key
    grouped = work.groupby("_bucket", sort=True)
    return pd.DataFrame(
        {
            "bar_open_time": pd.to_datetime(grouped["bar_open_time"].min(), utc=True),
            "bar_close_time": pd.to_datetime(grouped["bar_close_time"].max(), utc=True),
            "open": grouped["open"].first().astype("float64"),
            "high": grouped["high"].max().astype("float64"),
            "low": grouped["low"].min().astype("float64"),
            "close": grouped["close"].last().astype("float64"),
            "volume": grouped["volume"].sum(min_count=1).astype("Int64"),
            "oi": grouped["oi"].last().astype("Int64"),
            "is_closed": grouped["is_closed"].all().astype(bool),
            "source": grouped["source"].last().astype(str),
        }
    ).reset_index(drop=True)


def import_15m_csv_to_parquet(
    *,
    csv_path: Path,
    targets: list[tuple[str, str, str]],
    intervals: tuple[Literal["15m", "1H", "1D", "1W", "1M"], ...] = (
        "15m",
        "1H",
        "1D",
        "1W",
        "1M",
    ),
    source: str = "GROWW_HIST",
) -> list[SpotCsvImportResult]:
    """Read one external 15m CSV (read-only) and persist resampled Parquet frames."""
    df_15m = load_15m_csv_to_candle_df(csv_path, source=source, filter_market_hours=True)
    frames_by_iv: dict[str, pd.DataFrame] = {}
    for iv in intervals:
        if iv == "15m":
            frames_by_iv[iv] = df_15m
        else:
            frames_by_iv[iv] = resample_15m_to_htf(df_15m, iv)

    results: list[SpotCsvImportResult] = []
    for exchange, segment, symbol in targets:
        counts: dict[str, int] = {}
        for iv_key, frame in frames_by_iv.items():
            if frame.empty:
                counts[iv_key] = 0
                continue
            append_candles(frame, exchange, segment, iv_key, symbol)
            counts[iv_key] = len(frame)
        logger.info(
            "Imported read-only CSV %s -> %s/%s/%s (%s)",
            csv_path.name,
            exchange,
            segment,
            symbol,
            counts,
        )
        results.append(
            SpotCsvImportResult(
                symbol=symbol,
                exchange=exchange,
                segment=segment,
                rows_15m=len(df_15m),
                counts_by_interval=counts,
            )
        )
    return results
