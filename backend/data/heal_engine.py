"""Shared Broker-Consistent Market Data Heal & Sync Engine.

SRP & DIP (AGENT-013):
- Defines a narrow MarketDataHistoryFetcher protocol (Groww primary -> YFinance fallback).
- Normalizes OHLCV candles to QuantPulse UTC Parquet CANDLE_SCHEMA without double-adjusting.
- Atomically writes synchronized splits-adjusted bars to both NSE/FNO and NSE/CASH,
  preserving existing longer index 1H history where appropriate.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import sqlite3
import time
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf

from backend.app.brokers.groww_adapter import GrowwBrokerAdapter
from backend.app.core.config import REPO_ROOT, settings
from backend.app.core.credentials import CredentialService
from backend.app.storage.csv_importer import resample_1d_to_htf
from backend.app.storage.parquet_store import (
    CANDLE_SCHEMA,
    clamp_intraday_session_close,
    parquet_path,
    read_candles,
    write_candles,
)
from backend.data.corporate_actions import (
    INDEX_YFINANCE_MAP,
    CorporateActionRecord,
    ensure_ledger_schema,
    get_corporate_actions,
    mark_actions_applied,
    open_sqlite_conn,
    resolve_db_path,
    to_yfinance_ticker,
)

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
NSE_OPEN_IST = dt_time(9, 15)
NSE_CLOSE_IST = dt_time(15, 30)

# Keep yfinance timezone cache inside repo-root data/ to obey AGENT-001 sandbox
_YF_CACHE_DIR = REPO_ROOT / settings.storage.data_dir / ".yf_cache"
_YF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
with contextlib.suppress(Exception):  # pragma: no cover - best-effort global cache path
    yf.set_tz_cache_location(str(_YF_CACHE_DIR))


class MarketDataHistoryFetcher(Protocol):
    """Abstraction for fetching split/bonus-adjusted OHLCV history (DIP)."""

    provider_name: str

    def fetch_history(
        self,
        *,
        symbol: str,
        interval: str,
        start_date: date,
        end_date: date,
    ) -> pd.DataFrame:
        """Return DataFrame conforming to QuantPulse CANDLE_SCHEMA (UTC)."""


def _sanitize_ohlc_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Clean duplicate bars, NaNs, <=0 prices, and minor floating-point OHLC rounding."""
    if df.empty:
        return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

    work = df.copy()
    for col in ("open", "high", "low", "close"):
        work[col] = pd.to_numeric(work[col], errors="coerce")

    work = work.dropna(subset=["bar_open_time", "bar_close_time", "open", "high", "low", "close"])
    work = work[
        (work["open"] > 0)
        & (work["high"] > 0)
        & (work["low"] > 0)
        & (work["close"] > 0)
    ].copy()
    if work.empty:
        return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

    # Enforce strict OHLC bounds (absorbs tiny upstream rounding discrepancies cleanly)
    oc_max = np.maximum(work["open"].to_numpy(dtype=float), work["close"].to_numpy(dtype=float))
    oc_min = np.minimum(work["open"].to_numpy(dtype=float), work["close"].to_numpy(dtype=float))
    work["high"] = np.maximum(work["high"].to_numpy(dtype=float), oc_max)
    work["low"] = np.minimum(work["low"].to_numpy(dtype=float), oc_min)

    work["bar_open_time"] = pd.to_datetime(work["bar_open_time"], utc=True)
    work["bar_close_time"] = pd.to_datetime(work["bar_close_time"], utc=True)
    work = work.drop_duplicates(subset=["bar_open_time"], keep="last")
    work = work.sort_values("bar_open_time").reset_index(drop=True)
    return work[[f.name for f in CANDLE_SCHEMA]]


class YFinanceHistoryFetcher:
    """₹0 Fallback provider using yfinance(auto_adjust=False) for split+bonus-adjusted OHLCV."""

    provider_name = "YFINANCE_HIST"

    def __init__(
        self,
        *,
        ticker_factory: Callable[[str], Any] | None = None,
        max_retries: int = 3,
        base_delay_sec: float = 0.25,
    ) -> None:
        self._ticker_factory = ticker_factory or yf.Ticker
        self._max_retries = max_retries
        self._base_delay_sec = base_delay_sec

    def fetch_history(
        self,
        *,
        symbol: str,
        interval: str,
        start_date: date,
        end_date: date,
    ) -> pd.DataFrame:
        yf_sym = to_yfinance_ticker(symbol)
        is_index = symbol.strip().upper() in INDEX_YFINANCE_MAP
        yf_iv = {"1D": "1d", "1H": "1h", "1W": "1wk", "1M": "1mo"}.get(interval)
        if yf_iv is None:
            raise ValueError(f"Unsupported YFinance interval: {interval!r}")

        # Yahoo treats `end` as exclusive for daily intervals and caps 1h at 730 days
        eff_start = start_date
        if interval == "1H":
            min_1h = end_date - timedelta(days=728)
            if eff_start < min_1h:
                eff_start = min_1h
        end_exclusive = end_date + timedelta(days=1)

        raw = pd.DataFrame()
        last_exc: Exception | None = None
        for attempt in range(self._max_retries):
            try:
                if self._base_delay_sec > 0:
                    time.sleep(random.uniform(0.05, self._base_delay_sec))
                ticker = self._ticker_factory(yf_sym)
                raw = ticker.history(
                    start=eff_start.isoformat(),
                    end=end_exclusive.isoformat(),
                    interval=yf_iv,
                    auto_adjust=False,  # Split+bonus adjusted OHLC without dividend distortion
                    actions=False,
                    repair=False,
                )
                last_exc = None
                break
            except Exception as exc:  # pragma: no cover - transient network/429 retry
                last_exc = exc
                backoff = (0.75 * (2**attempt)) + random.uniform(0.1, 0.5)
                time.sleep(backoff)

        if last_exc is not None:
            raise RuntimeError(
                f"yfinance failed for {symbol} ({interval}): {last_exc}"
            ) from last_exc

        if raw is None or raw.empty:
            return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

        df = raw.reset_index()
        ts_col = (
            "Datetime"
            if "Datetime" in df.columns
            else ("Date" if "Date" in df.columns else df.columns[0])
        )

        rows: list[dict[str, Any]] = []
        now_utc = datetime.now(UTC)
        today_ist = datetime.now(IST).date()

        for rec in df.to_dict(orient="records"):
            raw_ts = pd.Timestamp(rec[ts_col])
            if interval == "1D":
                bar_dt = raw_ts.date()
                open_utc = datetime.combine(bar_dt, NSE_OPEN_IST, tzinfo=IST).astimezone(UTC)
                close_utc = datetime.combine(bar_dt, NSE_CLOSE_IST, tzinfo=IST).astimezone(UTC)
                # Mark today's daily bar closed if post-15:30 IST or if past date
                is_closed = (bar_dt < today_ist) or (
                    bar_dt == today_ist and datetime.now(IST).time() >= NSE_CLOSE_IST
                )
            else:
                ts_aware = (
                    raw_ts.tz_localize(IST) if raw_ts.tzinfo is None else raw_ts.tz_convert(IST)
                )
                open_utc = ts_aware.to_pydatetime().astimezone(UTC)
                session_close_ist = datetime.combine(
                    ts_aware.date(), NSE_CLOSE_IST, tzinfo=IST
                )
                close_ist = (
                    min(ts_aware.to_pydatetime() + timedelta(hours=1), session_close_ist)
                    if ts_aware.time() < NSE_CLOSE_IST
                    else ts_aware.to_pydatetime() + timedelta(hours=1)
                )
                close_utc = close_ist.astimezone(UTC)
                is_closed = close_utc <= now_utc

            if not is_closed:
                # AGENT-012 / DATA-006: Exclude live incomplete candles from EOD historical lake
                continue

            raw_vol = rec.get("Volume")
            vol_val: Any = pd.NA
            if raw_vol is not None and pd.notna(raw_vol):
                v_int = int(float(raw_vol))
                # Indices on Yahoo report 0 volume; preserve NULL rather than fake 0
                if not (is_index and v_int <= 0):
                    vol_val = max(0, v_int)

            rows.append(
                {
                    "bar_open_time": open_utc,
                    "bar_close_time": close_utc,
                    "open": float(rec["Open"]),
                    "high": float(rec["High"]),
                    "low": float(rec["Low"]),
                    "close": float(rec["Close"]),
                    "volume": vol_val,
                    "oi": pd.NA,
                    "is_closed": True,
                    "source": self.provider_name,
                }
            )

        return _sanitize_ohlc_dataframe(pd.DataFrame(rows))


class GrowwHistoryFetcher:
    """Optional Groww Historical API fetcher (uses stored keyring credentials if reachable)."""

    provider_name = "GROWW_HIST"

    def __init__(self, adapter: GrowwBrokerAdapter) -> None:
        self._adapter = adapter

    @classmethod
    def try_create(cls) -> GrowwHistoryFetcher | None:
        creds = CredentialService()
        if not creds.has_groww_credentials():
            return None
        adapter = GrowwBrokerAdapter(credentials=creds)
        try:
            asyncio.run(adapter.authenticate(force_refresh=False))
            return cls(adapter)
        except Exception as exc:
            logger.info("Groww unavailable for batch backfill (%s); using yfinance fallback.", exc)
            return None

    def fetch_history(
        self,
        *,
        symbol: str,
        interval: str,
        start_date: date,
        end_date: date,
    ) -> pd.DataFrame:
        clean = symbol.strip().upper()
        if clean in INDEX_YFINANCE_MAP:
            return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

        groww_sym = f"NSE-{clean}"
        start_utc = datetime.combine(start_date, NSE_OPEN_IST, tzinfo=IST).astimezone(UTC)
        end_utc = datetime.combine(end_date, NSE_CLOSE_IST, tzinfo=IST).astimezone(UTC)

        bars = asyncio.run(
            self._adapter.get_historical_candles(
                exchange="NSE",
                segment="CASH",
                groww_symbol=groww_sym,
                interval=interval,
                start_time_utc=start_utc,
                end_time_utc=end_utc,
            )
        )
        if not bars:
            return pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])

        df = pd.DataFrame(
            [
                {
                    "bar_open_time": b.bar_open_time,
                    "bar_close_time": b.bar_close_time,
                    "open": b.open,
                    "high": b.high,
                    "low": b.low,
                    "close": b.close,
                    "volume": pd.NA if b.volume is None else int(b.volume),
                    "oi": pd.NA if b.oi is None else int(b.oi),
                    "is_closed": bool(b.is_closed),
                    "source": self.provider_name,
                }
                for b in bars
            ]
        )
        return _sanitize_ohlc_dataframe(df)


def resolve_active_fno_universe(
    *,
    db_path: Path | None = None,
    active_cutoff: date | None = None,
    include_indices: bool = True,
) -> list[str]:
    """Discover the active NSE F&O stock universe (~218-225 stocks + NIFTY/BANKNIFTY)."""
    fno_1d_dir = REPO_ROOT / settings.storage.data_dir / "parquet" / "NSE" / "FNO" / "1D"
    active: list[str] = []

    if fno_1d_dir.is_dir():
        today = date.today()
        sym_dates: list[tuple[str, date]] = []
        for p in sorted(fno_1d_dir.glob("*.parquet")):
            sym = p.stem.upper()
            if sym in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYFPI"):
                continue
            try:
                times = pd.read_parquet(p, columns=["bar_open_time"])
                if not times.empty:
                    max_dt = pd.Timestamp(times["bar_open_time"].max()).date()
                    clamped_dt = min(max_dt, today)
                    sym_dates.append((sym, clamped_dt))
            except Exception:
                continue

        if active_cutoff is not None:
            eff_cutoff = active_cutoff
        elif sym_dates:
            dates_sorted = sorted(d for _, d in sym_dates)
            anchor_date = dates_sorted[int(0.90 * (len(dates_sorted) - 1))]
            eff_cutoff = anchor_date - timedelta(days=45)
        else:
            eff_cutoff = today - timedelta(days=45)

        active = [sym for sym, clamped_dt in sym_dates if clamped_dt >= eff_cutoff]

    if not active:
        resolved_db = resolve_db_path(db_path)
        if resolved_db.is_file():
            with sqlite3.connect(str(resolved_db)) as conn:
                rows = conn.execute(
                    "SELECT DISTINCT trading_symbol FROM instruments "
                    "WHERE exchange='NSE' AND segment='CASH' ORDER BY trading_symbol"
                ).fetchall()
                active = [str(r[0]).upper() for r in rows]

    if include_indices:
        for idx_sym in ("NIFTY", "BANKNIFTY"):
            if idx_sym not in active:
                active.append(idx_sym)

    return sorted(set(active))


def upsert_backfill_checkpoint(
    *,
    symbol: str,
    segment: str = "FNO",
    status: str,
    last_interval: str | None = None,
    provider_used: str | None = None,
    bars_1d: int = 0,
    bars_1h: int = 0,
    last_error: str | None = None,
    db_path: Path | None = None,
) -> None:
    """Persist per-symbol backfill progress inside SQLite `backfill_checkpoints`."""
    ensure_ledger_schema(db_path)
    now_iso = datetime.now(UTC).isoformat()
    with open_sqlite_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO backfill_checkpoints (
                symbol, segment, status, last_interval, provider_used,
                bars_1d, bars_1h, last_error, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol, segment) DO UPDATE SET
                status = excluded.status,
                last_interval = excluded.last_interval,
                provider_used = excluded.provider_used,
                bars_1d = excluded.bars_1d,
                bars_1h = excluded.bars_1h,
                last_error = excluded.last_error,
                updated_at_utc = excluded.updated_at_utc
            """,
            (
                symbol.strip().upper(),
                segment,
                status,
                last_interval,
                provider_used,
                bars_1d,
                bars_1h,
                last_error,
                now_iso,
            ),
        )
        conn.commit()


def load_completed_checkpoints(
    *, segment: str = "FNO", db_path: Path | None = None
) -> set[str]:
    """Return symbols already marked COMPLETED in `backfill_checkpoints`."""
    ensure_ledger_schema(db_path)
    with open_sqlite_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT symbol FROM backfill_checkpoints WHERE segment = ? AND status = 'COMPLETED'",
            (segment,),
        ).fetchall()
    return {str(r["symbol"]).upper() for r in rows}


def _repair_yahoo_calendar_cutoff_glitches(
    df: pd.DataFrame,
    splits: Sequence[CorporateActionRecord],
    *,
    symbol: str,
) -> pd.DataFrame:
    """Repair upstream Yahoo truncation where a mid-year split drops only to YYYY-01-01.

    Example: Yahoo occasionally adjusts bars from ``YYYY-01-01`` to ``ex_date`` for a
    ``YYYY`` bonus/split while leaving ``<= (YYYY-1)-12-31`` unadjusted, creating a
    synthetic overnight drop equal to ``factor`` on January 1st.
    """
    if df.empty or len(df) < 2 or not splits:
        return df

    work = df.sort_values("bar_open_time").reset_index(drop=True).copy()
    dates = pd.to_datetime(work["bar_open_time"], utc=True).dt.date

    for ca in sorted(splits, key=lambda r: r.ex_date):
        if ca.factor <= 1.25:
            continue
        # Only scan bars in the exact ex_date calendar year BEFORE ex_date
        for i in range(1, len(work)):
            bar_dt = dates.iloc[i]
            if not (date(ca.ex_date.year, 1, 1) <= bar_dt < ca.ex_date):
                continue
            prev_c = float(work["close"].iloc[i - 1])
            curr_o = float(work["open"].iloc[i])
            if prev_c <= 0 or curr_o <= 0:
                continue
            observed_ratio = prev_c / curr_o
            if abs(observed_ratio - ca.factor) / ca.factor <= 0.03:
                # Apply missing factor solely to pre-cliff unadjusted rows (< i)
                for col in ("open", "high", "low", "close"):
                    work.loc[: i - 1, col] = work.loc[: i - 1, col] / float(ca.factor)
                if "volume" in work.columns:
                    vols = pd.to_numeric(work.loc[: i - 1, "volume"], errors="coerce")
                    scaled = (vols * float(ca.factor)).round().astype("Int64")
                    work.loc[: i - 1, "volume"] = scaled
                logger.info(
                    "Repaired Yahoo %d-01-01 cutoff glitch for %s "
                    "(split %s factor=%.3fx, gap=%.3fx)",
                    ca.ex_date.year,
                    symbol,
                    ca.ex_date.isoformat(),
                    ca.factor,
                    observed_ratio,
                )
                break
    return work


def apply_demerger_spos_back_adjustment(
    df: pd.DataFrame,
    actions: Sequence[CorporateActionRecord],
    *,
    symbol: str,
    gap_threshold: float = 0.04,
) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    """Back-adjust pre-demerger OHLC using exact SPOS ratio close[t-1]/open[t].

    Never double-adjusts: only triggers if the overnight gap on/after ex_date
    exceeds ``gap_threshold`` (4%). Volume is preserved because parent share
    counts do not split during a spin-off.
    """
    demergers = sorted(
        (a for a in actions if a.action_type == "DEMERGER"),
        key=lambda r: r.ex_date,
    )
    if df.empty or len(df) < 2 or not demergers:
        return df, []

    work = df.sort_values("bar_open_time").reset_index(drop=True).copy()
    dates = pd.to_datetime(work["bar_open_time"], utc=True).dt.date
    applied: list[dict[str, Any]] = []

    for ca in demergers:
        # First bar on or after ex_date (handles weekend/holiday shifts cleanly)
        candidates = [
            i for i in range(1, len(work))
            if ca.ex_date <= dates.iloc[i] <= ca.ex_date + timedelta(days=5)
        ]
        if not candidates:
            continue
        ex_idx = candidates[0]
        prev_c = float(work["close"].iloc[ex_idx - 1])
        curr_o = float(work["open"].iloc[ex_idx])
        if prev_c <= 0 or curr_o <= 0:
            continue
        if curr_o >= prev_c:
            continue
        gap_ratio = (prev_c - curr_o) / prev_c
        if gap_ratio <= gap_threshold:
            continue
        spos_factor = prev_c / curr_o
        for col in ("open", "high", "low", "close"):
            work.loc[: ex_idx - 1, col] = (
                work.loc[: ex_idx - 1, col].astype(float) / spos_factor
            ).round(4)
        applied.append(
            {
                "symbol": symbol,
                "ex_date": ca.ex_date.isoformat(),
                "bar_date": dates.iloc[ex_idx].isoformat(),
                "prev_close": round(prev_c, 2),
                "ex_open": round(curr_o, 2),
                "spos_factor": round(spos_factor, 6),
                "gap_pct_before": round(gap_ratio * 100.0, 2),
            }
        )
        logger.info(
            "Applied DEMERGER SPOS back-adjustment for %s on %s (factor=%.6f, gap=%.2f%%)",
            symbol,
            dates.iloc[ex_idx].isoformat(),
            spos_factor,
            gap_ratio * 100.0,
        )
    return work, applied


def heal_single_symbol(
    symbol: str,
    *,
    start_date: date = date(2020, 1, 1),
    end_date: date | None = None,
    primary_fetcher: MarketDataHistoryFetcher | None = None,
    fallback_fetcher: MarketDataHistoryFetcher | None = None,
    segments: Sequence[str] = ("FNO", "CASH"),
    include_1h: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Atomically re-backfill 2020-present 1D/1W/1M (and 1H) for one symbol with FNO/CASH parity."""
    clean = symbol.strip().upper()
    target_end = end_date or date.today()
    fb = fallback_fetcher or YFinanceHistoryFetcher()

    def _pull(interval: str) -> tuple[pd.DataFrame, str]:
        if primary_fetcher is not None:
            try:
                p_df = primary_fetcher.fetch_history(
                    symbol=clean, interval=interval, start_date=start_date, end_date=target_end
                )
                if not p_df.empty:
                    return p_df, primary_fetcher.provider_name
            except Exception as exc:
                logger.debug(
                    "Primary %s failed for %s %s: %s",
                    primary_fetcher.provider_name,
                    clean,
                    interval,
                    exc,
                )
        f_df = fb.fetch_history(
            symbol=clean, interval=interval, start_date=start_date, end_date=target_end
        )
        return f_df, fb.provider_name

    df_1d, provider_used = _pull("1D")
    if df_1d.empty:
        raise RuntimeError(f"Zero 1D bars returned for {clean} ({start_date}..{target_end})")

    if provider_used == "YFINANCE_HIST":
        known_splits = get_corporate_actions(symbol=clean, db_path=db_path)
        df_1d = _repair_yahoo_calendar_cutoff_glitches(df_1d, known_splits, symbol=clean)
        df_1d, _ = apply_demerger_spos_back_adjustment(df_1d, known_splits, symbol=clean)

    df_1w = resample_1d_to_htf(df_1d, "1W")
    df_1m = resample_1d_to_htf(df_1d, "1M")

    df_1h = pd.DataFrame(columns=[f.name for f in CANDLE_SCHEMA])
    if include_1h:
        df_1h, _ = _pull("1H")
        if provider_used == "YFINANCE_HIST" and not df_1h.empty:
            known_splits = get_corporate_actions(symbol=clean, db_path=db_path)
            df_1h, _ = apply_demerger_spos_back_adjustment(df_1h, known_splits, symbol=clean)

    # Preserve existing high-resolution multi-year 1H index history if longer than fallback 1H
    is_index = clean in INDEX_YFINANCE_MAP
    for seg in segments:
        write_candles(df_1d, "NSE", seg, "1D", clean)
        if not df_1w.empty:
            write_candles(df_1w, "NSE", seg, "1W", clean)
        if not df_1m.empty:
            write_candles(df_1m, "NSE", seg, "1M", clean)

        if include_1h and not df_1h.empty:
            existing_1h = read_candles("NSE", seg, "1H", clean)
            if is_index and len(existing_1h) > len(df_1h):
                merged_1h = pd.concat([existing_1h, df_1h], ignore_index=True)
                merged_1h["bar_open_time"] = pd.to_datetime(merged_1h["bar_open_time"], utc=True)
                merged_1h = merged_1h.drop_duplicates(subset=["bar_open_time"], keep="first")
                merged_1h = merged_1h.sort_values("bar_open_time").reset_index(drop=True)
                merged_1h = clamp_intraday_session_close(merged_1h, "1H")
                write_candles(merged_1h, "NSE", seg, "1H", clean)
            else:
                write_candles(clamp_intraday_session_close(df_1h, "1H"), "NSE", seg, "1H", clean)

    mark_actions_applied(clean, db_path=db_path)
    last_bar_str = str(pd.Timestamp(df_1d["bar_open_time"].iloc[-1]).date())
    return {
        "symbol": clean,
        "provider": provider_used,
        "bars_1d": len(df_1d),
        "bars_1w": len(df_1w),
        "bars_1m": len(df_1m),
        "bars_1h": len(df_1h),
        "first_bar": str(pd.Timestamp(df_1d["bar_open_time"].iloc[0]).date()),
        "last_bar": last_bar_str,
    }


def verify_partition_paths_exist(symbol: str, segment: str = "FNO") -> dict[str, bool]:
    """Quick helper verifying canonical Parquet partitions exist on disk."""
    return {
        iv: parquet_path("NSE", segment, iv, symbol).is_file()
        for iv in ("1D", "1W", "1M", "1H")
    }
