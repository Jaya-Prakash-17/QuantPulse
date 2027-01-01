"""Official NSE Bhavcopy EOD Archive Adapter (Legacy <= 2024-07-05 & UDiFF >= 2024-07-08).

Zero-cost, cookie-free EOD market-data source for Daily ('1D') OHLCV + F&O Open
Interest ('OPEN_INT'), resampled locally into Weekly ('1W') and Monthly ('1M')
ZSTD Parquet partitions for Sahil Trend, Positional, and Daily Swing scanning.

Single Responsibility: Archive URL construction, in-memory ZIP CSV parsing,
resumable checkpointing, and Parquet lake ingestion.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import httpx
import pandas as pd

from backend.app.core.config import REPO_ROOT, settings
from backend.app.storage.csv_importer import resample_1d_to_htf
from backend.app.storage.options_store import (
    OPTIONS_SCHEMA,
    append_options_history,
    clear_options_cache,
    filter_near_atm_options,
    get_latest_options_snapshot_meta,
    get_options_history_coverage,
    write_latest_options_snapshot,
)
from backend.app.storage.parquet_store import (
    CANDLE_SCHEMA,
    append_candles,
    read_candles,
    write_candles,
)
from backend.app.storage.storage_guard import invalidate_storage_cache

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")
UDIFF_START_DATE = date(2024, 7, 8)
SOURCE_TAG = "NSE_BHAVCOPY_EOD"

_DEFAULT_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}
_MONTH_ABBR = (
    "",
    "JAN",
    "FEB",
    "MAR",
    "APR",
    "MAY",
    "JUN",
    "JUL",
    "AUG",
    "SEP",
    "OCT",
    "NOV",
    "DEC",
)
_FO_FUT_TYPES_LEGACY = frozenset({"FUTSTK", "FUTIDX"})
_FO_FUT_TYPES_UDIFF = frozenset({"STF", "IDF", "FUTSTK", "FUTIDX"})
_FO_OPT_TYPES_LEGACY = frozenset({"OPTSTK", "OPTIDX"})
_FO_OPT_TYPES_UDIFF = frozenset({"STO", "IDO", "OPTSTK", "OPTIDX"})


def is_udiff_date(trade_date: date) -> bool:
    """Return True iff trade_date falls on or after NSE's UDiFF cutover (2024-07-08)."""
    return trade_date >= UDIFF_START_DATE


def build_cm_bhavcopy_url(trade_date: date) -> str:
    """Build official NSE Equity CM Bhavcopy archive URL (Legacy or UDiFF)."""
    if is_udiff_date(trade_date):
        stamp = trade_date.strftime("%Y%m%d")
        return f"https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_{stamp}_F_0000.csv.zip"
    mon = _MONTH_ABBR[trade_date.month]
    dd = f"{trade_date.day:02d}"
    yyyy = trade_date.year
    return (
        f"https://nsearchives.nseindia.com/content/historical/EQUITIES/"
        f"{yyyy}/{mon}/cm{dd}{mon}{yyyy}bhav.csv.zip"
    )


def build_fo_bhavcopy_url(trade_date: date) -> str:
    """Build official NSE Derivatives FO Bhavcopy archive URL (Legacy or UDiFF)."""
    if is_udiff_date(trade_date):
        stamp = trade_date.strftime("%Y%m%d")
        return f"https://nsearchives.nseindia.com/content/fo/BhavCopy_NSE_FO_0_0_0_{stamp}_F_0000.csv.zip"
    mon = _MONTH_ABBR[trade_date.month]
    dd = f"{trade_date.day:02d}"
    yyyy = trade_date.year
    return (
        f"https://nsearchives.nseindia.com/content/historical/DERIVATIVES/"
        f"{yyyy}/{mon}/fo{dd}{mon}{yyyy}bhav.csv.zip"
    )


def _session_bounds_utc(trade_date: date) -> tuple[datetime, datetime]:
    open_ist = datetime.combine(trade_date, time(9, 15), tzinfo=IST)
    close_ist = datetime.combine(trade_date, time(15, 30), tzinfo=IST)
    return open_ist.astimezone(ZoneInfo("UTC")), close_ist.astimezone(ZoneInfo("UTC"))


def _read_first_csv_rows(zip_bytes: bytes) -> list[dict[str, str]]:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not csv_names:
            raise ValueError("Bhavcopy ZIP archive contains no CSV file.")
        with zf.open(csv_names[0], "r") as handle:
            text_stream = io.TextIOWrapper(handle, encoding="utf-8-sig", newline="")
            reader = csv.DictReader(text_stream)
            return [
                {(k or "").strip(): (v or "").strip() for k, v in row.items()}
                for row in reader
            ]


def _parse_float(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _parse_int(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(round(float(value)))
    except ValueError:
        return None


def _parse_expiry_date(raw: str) -> date | None:
    text = raw.strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%b-%y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_cm_bhavcopy_zip(
    zip_bytes: bytes,
    trade_date: date,
    *,
    symbols_filter: set[str] | None = None,
) -> dict[str, dict[str, object]]:
    """Parse CM (Equity EQ series) Bhavcopy ZIP (Legacy or UDiFF) into symbol -> row dicts."""
    rows = _read_first_csv_rows(zip_bytes)
    open_utc, close_utc = _session_bounds_utc(trade_date)
    udiff = bool(rows) and "TckrSymb" in rows[0]
    parsed: dict[str, dict[str, object]] = {}

    for row in rows:
        if udiff:
            series = row.get("SctySrs", "")
            sym = row.get("TckrSymb", "").upper()
            op = _parse_float(row.get("OpnPric"))
            hi = _parse_float(row.get("HghPric"))
            lo = _parse_float(row.get("LwPric"))
            cl = _parse_float(row.get("ClsPric"))
            vol = _parse_int(row.get("TtlTradgVol"))
        else:
            series = row.get("SERIES", "")
            sym = row.get("SYMBOL", "").upper()
            op = _parse_float(row.get("OPEN"))
            hi = _parse_float(row.get("HIGH"))
            lo = _parse_float(row.get("LOW"))
            cl = _parse_float(row.get("CLOSE"))
            vol = _parse_int(row.get("TOTTRDQTY"))

        if series != "EQ" or not sym:
            continue
        if symbols_filter is not None and sym not in symbols_filter:
            continue
        if op is None or hi is None or lo is None or cl is None:
            continue
        if op <= 0 or hi <= 0 or lo <= 0 or cl <= 0:
            continue

        parsed[sym] = {
            "bar_open_time": open_utc,
            "bar_close_time": close_utc,
            "open": op,
            "high": hi,
            "low": lo,
            "close": cl,
            "volume": vol,
            "oi": None,
            "is_closed": True,
            "source": SOURCE_TAG,
        }
    return parsed


def parse_fo_bhavcopy_zip(
    zip_bytes: bytes,
    trade_date: date,
    *,
    symbols_filter: set[str] | None = None,
) -> dict[str, dict[str, object]]:
    """Parse FO Bhavcopy ZIP (Legacy or UDiFF), keeping near-month Futures + OPEN_INT."""
    rows = _read_first_csv_rows(zip_bytes)
    open_utc, close_utc = _session_bounds_utc(trade_date)
    udiff = bool(rows) and "TckrSymb" in rows[0]

    candidates: dict[str, tuple[date, dict[str, object]]] = {}
    for row in rows:
        if udiff:
            inst_type = row.get("FinInstrmTp", "").upper()
            if inst_type not in _FO_FUT_TYPES_UDIFF:
                continue
            sym = row.get("TckrSymb", "").upper()
            exp_dt = _parse_expiry_date(row.get("XpryDt", ""))
            op = _parse_float(row.get("OpnPric"))
            hi = _parse_float(row.get("HghPric"))
            lo = _parse_float(row.get("LwPric"))
            cl = _parse_float(row.get("ClsPric"))
            vol = _parse_int(row.get("TtlTradgVol"))
            oi = _parse_int(row.get("OpnIntrst"))
        else:
            inst_type = row.get("INSTRUMENT", "").upper()
            if inst_type not in _FO_FUT_TYPES_LEGACY:
                continue
            sym = row.get("SYMBOL", "").upper()
            exp_dt = _parse_expiry_date(row.get("EXPIRY_DT", ""))
            op = _parse_float(row.get("OPEN"))
            hi = _parse_float(row.get("HIGH"))
            lo = _parse_float(row.get("LOW"))
            cl = _parse_float(row.get("CLOSE"))
            vol = _parse_int(row.get("CONTRACTS"))
            oi = _parse_int(row.get("OPEN_INT"))

        if not sym or exp_dt is None or exp_dt < trade_date:
            continue
        if symbols_filter is not None and sym not in symbols_filter:
            continue
        if op is None or hi is None or lo is None or cl is None:
            continue
        if op <= 0 or hi <= 0 or lo <= 0 or cl <= 0:
            continue

        row_dict: dict[str, object] = {
            "bar_open_time": open_utc,
            "bar_close_time": close_utc,
            "open": op,
            "high": hi,
            "low": lo,
            "close": cl,
            "volume": vol,
            "oi": oi,
            "is_closed": True,
            "source": SOURCE_TAG,
        }
        existing = candidates.get(sym)
        if existing is None or exp_dt < existing[0]:
            candidates[sym] = (exp_dt, row_dict)

    return {sym: item[1] for sym, item in candidates.items()}


def parse_fo_options_bhavcopy_zip(
    zip_bytes: bytes,
    trade_date: date,
    *,
    max_expiries_per_symbol: int = 2,
) -> pd.DataFrame:
    """Parse NSE FO Bhavcopy ZIP (Legacy OPTSTK/OPTIDX or UDiFF STO/IDO) options.

    Filters strictly to active expiries (``>= trade_date``), valid ``CE``/``PE``
    rows, ``strike_price > 0``, falls back to ``settle_price`` when ``close <= 0``,
    and retains only the nearest ``max_expiries_per_symbol`` monthly expiries.
    """
    rows = _read_first_csv_rows(zip_bytes)
    cols = [f.name for f in OPTIONS_SCHEMA]
    if not rows:
        return pd.DataFrame(columns=cols)

    udiff = "TckrSymb" in rows[0]
    snap_iso = trade_date.isoformat()
    parsed: list[dict[str, object]] = []
    expiries_by_sym: dict[str, set[str]] = {}

    for row in rows:
        if udiff:
            inst_type = row.get("FinInstrmTp", "").upper()
            if inst_type not in _FO_OPT_TYPES_UDIFF:
                continue
            sym = row.get("TckrSymb", "").upper()
            exp_dt = _parse_expiry_date(row.get("XpryDt", ""))
            strike = _parse_float(row.get("StrkPric"))
            opt_type = row.get("OptnTp", "").upper()
            op = _parse_float(row.get("OpnPric"))
            hi = _parse_float(row.get("HghPric"))
            lo = _parse_float(row.get("LwPric"))
            cl = _parse_float(row.get("ClsPric"))
            settle = _parse_float(row.get("SttlmPric"))
            oi = _parse_int(row.get("OpnIntrst"))
            vol = _parse_int(row.get("TtlTradgVol"))
            lot_sz = _parse_int(row.get("NewBrdLotQty"))
            # NSE UDiFF TtlTradgVol is already reported in contracts (matching Legacy CONTRACTS).
            vol_contracts = vol
        else:
            inst_type = row.get("INSTRUMENT", "").upper()
            if inst_type not in _FO_OPT_TYPES_LEGACY:
                continue
            sym = row.get("SYMBOL", "").upper()
            exp_dt = _parse_expiry_date(row.get("EXPIRY_DT", ""))
            strike = _parse_float(row.get("STRIKE_PR"))
            opt_type = row.get("OPTION_TYP", "").upper()
            op = _parse_float(row.get("OPEN"))
            hi = _parse_float(row.get("HIGH"))
            lo = _parse_float(row.get("LOW"))
            cl = _parse_float(row.get("CLOSE"))
            settle = _parse_float(row.get("SETTLE_PR"))
            oi = _parse_int(row.get("OPEN_INT"))
            vol = _parse_int(row.get("CONTRACTS"))
            lot_sz = None
            # Legacy CONTRACTS is already reported in lots
            vol_contracts = vol

        if not sym or exp_dt is None or exp_dt < trade_date:
            continue
        if opt_type not in ("CE", "PE") or strike is None or strike <= 0.0:
            continue

        eff_close = cl if (cl is not None and cl > 0.0) else settle
        if eff_close is None or eff_close <= 0.0:
            continue

        exp_iso = exp_dt.isoformat()
        expiries_by_sym.setdefault(sym, set()).add(exp_iso)
        parsed.append(
            {
                "snapshot_date": snap_iso,
                "symbol": sym,
                "instrument_type": inst_type,
                "expiry_date": exp_iso,
                "strike_price": float(strike),
                "option_type": opt_type,
                "open": op,
                "high": hi,
                "low": lo,
                "close": float(eff_close),
                "settle_price": settle,
                "oi": oi,
                "volume": vol,
                "volume_contracts": vol_contracts,
                "lot_size": lot_sz,
            }
        )

    if not parsed:
        return pd.DataFrame(columns=cols)

    keep_exp: dict[str, set[str]] = {
        sym: set(sorted(exps)[: max(1, max_expiries_per_symbol)])
        for sym, exps in expiries_by_sym.items()
    }
    filtered = [r for r in parsed if str(r["expiry_date"]) in keep_exp[str(r["symbol"])]]
    df = pd.DataFrame(filtered, columns=cols)
    return df.sort_values(["symbol", "expiry_date", "option_type", "strike_price"]).reset_index(
        drop=True
    )


class BhavcopyCheckpointStore:
    """Tracks completed ISO dates so multi-year backfills resume cleanly."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or (REPO_ROOT / settings.storage.data_dir / "bhavcopy_state.json")

    def load(self) -> dict[str, set[str]]:
        if not self._path.is_file():
            return {"CM": set(), "FO": set(), "FO_OPTIONS": set()}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            out: dict[str, set[str]] = {
                "CM": set(raw.get("CM", [])),
                "FO": set(raw.get("FO", [])),
                "FO_OPTIONS": set(raw.get("FO_OPTIONS", [])),
            }
            for k, v in raw.items():
                if k not in out and isinstance(v, list):
                    out[k] = set(v)
            return out
        except (OSError, json.JSONDecodeError):
            return {"CM": set(), "FO": set(), "FO_OPTIONS": set()}

    def save(self, state: dict[str, set[str]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {k: sorted(v) for k, v in state.items()}
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self._path)


@dataclass
class BhavcopySyncReport:
    """Summary returned by NSEBhavcopyClient.sync_date_range()."""

    dates_attempted: int = 0
    dates_skipped_checkpoint: int = 0
    dates_holiday_or_404: int = 0
    dates_failed: int = 0
    rows_written_cm: int = 0
    rows_written_fo: int = 0
    rows_written_options: int = 0
    symbols_touched_cm: set[str] = field(default_factory=set)
    symbols_touched_fo: set[str] = field(default_factory=set)
    symbols_touched_options: set[str] = field(default_factory=set)
    unpublished_dates: list[str] = field(default_factory=list)
    latest_checkpoint_cm: str | None = None
    latest_checkpoint_fo: str | None = None
    latest_checkpoint_options: str | None = None
    options_snapshot_date: str | None = None


def get_bhavcopy_sync_status(
    checkpoint_store: BhavcopyCheckpointStore | None = None,
) -> dict[str, str | None]:
    """Return latest completed CM/FO/FO_OPTIONS checkpoint dates and latest snapshot date."""
    state = (checkpoint_store or BhavcopyCheckpointStore()).load()
    snap_meta = get_latest_options_snapshot_meta()
    snap_raw = snap_meta.get("snapshot_date")
    return {
        "latest_checkpoint_cm": max(state.get("CM", set()), default=None),
        "latest_checkpoint_fo": max(state.get("FO", set()), default=None),
        "latest_checkpoint_options": max(state.get("FO_OPTIONS", set()), default=None),
        "options_snapshot_date": str(snap_raw) if snap_raw else None,
    }


def _iter_weekdays(start_date: date, end_date: date) -> list[date]:
    out: list[date] = []
    cur = start_date
    while cur <= end_date:
        if cur.weekday() < 5:  # Mon-Fri
            out.append(cur)
        cur += timedelta(days=1)
    return out


class NSEBhavcopyClient:
    """Resumable downloader for official NSE CM & FO EOD Bhavcopy archives."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient | None = None,
        checkpoint_store: BhavcopyCheckpointStore | None = None,
        delay_sec: float = 0.6,
    ) -> None:
        self._http_client = http_client
        self._checkpoints = checkpoint_store or BhavcopyCheckpointStore()
        self._delay_sec = max(0.0, delay_sec)

    async def _fetch_zip(self, client: httpx.AsyncClient, url: str) -> bytes | None:
        resp = await client.get(url, headers=_DEFAULT_HEADERS, follow_redirects=True)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return bytes(resp.content)

    @staticmethod
    def _flush_batch(
        batches: dict[str, list[dict[str, object]]],
        *,
        segment: Literal["CASH", "FNO"],
    ) -> int:
        written = 0
        for sym, rows in batches.items():
            if not rows:
                continue
            df = pd.DataFrame(rows, columns=[f.name for f in CANDLE_SCHEMA])
            try:
                append_candles(df, "NSE", segment, "1D", sym)
                written += len(rows)
            except ValueError as exc:
                logger.warning("Skipping invalid symbol %r (%s): %s", sym, segment, exc)
        return written

    @staticmethod
    def rebuild_htf_for_symbols(
        symbols: set[str],
        *,
        segment: Literal["CASH", "FNO"],
    ) -> None:
        """Rebuild '1W' and '1M' ZSTD Parquet partitions cleanly from '1D'."""
        for sym in sorted(symbols):
            df_1d = read_candles("NSE", segment, "1D", sym)
            if df_1d.empty:
                continue
            for target_iv in ("1W", "1M"):
                df_htf = resample_1d_to_htf(df_1d, target_iv)
                if not df_htf.empty:
                    write_candles(df_htf, "NSE", segment, target_iv, sym)

    @staticmethod
    def _flush_options_history_batches(
        opt_batches: dict[str, list[pd.DataFrame]],
    ) -> int:
        rows_saved = 0
        for sym, parts in opt_batches.items():
            if not parts:
                continue
            combined = pd.concat(parts, ignore_index=True)
            try:
                append_options_history(sym, combined, exchange="NSE", segment="FNO")
                rows_saved += int(len(combined))
            except ValueError as exc:
                logger.warning("Skipping invalid options history symbol %r: %s", sym, exc)
        return rows_saved

    @staticmethod
    def _parse_fo_and_options_day(
        raw_zip: bytes,
        trade_dt: date,
        norm_filter: set[str] | None,
        strikes_each_side: int,
    ) -> tuple[dict[str, dict[str, object]], pd.DataFrame | None, str | None]:
        """CPU-bound FO + ATM-pruned options parse (run via asyncio.to_thread)."""
        parsed_fo = parse_fo_bhavcopy_zip(raw_zip, trade_dt, symbols_filter=norm_filter)
        spot_map: dict[str, float] = {}
        for sym, row in parsed_fo.items():
            cl_v = row.get("close")
            if isinstance(cl_v, int | float) and cl_v > 0:
                spot_map[sym] = float(cl_v)
        opt_err: str | None = None
        pruned: pd.DataFrame | None = None
        try:
            opt_df = parse_fo_options_bhavcopy_zip(raw_zip, trade_dt)
            if norm_filter is not None and not opt_df.empty:
                opt_df = opt_df[opt_df["symbol"].isin(norm_filter)]
            if not opt_df.empty:
                pruned = filter_near_atm_options(
                    opt_df, spot_map, strikes_each_side=strikes_each_side
                )
        except Exception as exc:
            opt_err = str(exc)
        return parsed_fo, pruned, opt_err

    @staticmethod
    def _write_latest_snapshot_from_zip(raw_zip: bytes, trade_dt: date) -> int:
        opt_df = parse_fo_options_bhavcopy_zip(raw_zip, trade_dt)
        if opt_df.empty:
            return 0
        write_latest_options_snapshot(opt_df)
        return int(len(opt_df))

    async def sync_date_range(
        self,
        *,
        start_date: date,
        end_date: date,
        segments: tuple[Literal["CM", "FO"], ...] = ("CM", "FO"),
        symbols_filter: set[str] | None = None,
        rebuild_htf: bool = True,
        flush_every_days: int = 60,
    ) -> BhavcopySyncReport:
        """Download Bhavcopy archives across weekdays, resuming via checkpoint store."""
        report = BhavcopySyncReport()
        state = self._checkpoints.load()
        norm_filter = {s.strip().upper() for s in symbols_filter} if symbols_filter else None
        cm_batches: dict[str, list[dict[str, object]]] = {}
        fo_batches: dict[str, list[dict[str, object]]] = {}
        opt_batches: dict[str, list[pd.DataFrame]] = {}
        latest_fo_zip: tuple[date, bytes] | None = None

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=20.0)
        try:
            days = _iter_weekdays(start_date, end_date)
            for idx, trade_dt in enumerate(days, start=1):
                iso = trade_dt.isoformat()
                for seg_key in segments:
                    if seg_key == "CM" and iso in state.get("CM", set()):
                        report.dates_skipped_checkpoint += 1
                        continue
                    if (
                        seg_key == "FO"
                        and iso in state.get("FO", set())
                        and (iso in state.get("FO_OPTIONS", set()) or trade_dt < date(2020, 1, 1))
                    ):
                        report.dates_skipped_checkpoint += 1
                        continue
                    report.dates_attempted += 1
                    url = (
                        build_cm_bhavcopy_url(trade_dt)
                        if seg_key == "CM"
                        else build_fo_bhavcopy_url(trade_dt)
                    )
                    try:
                        raw_zip = await self._fetch_zip(client, url)
                        if raw_zip is None:
                            report.dates_holiday_or_404 += 1
                            # Never permanently checkpoint today/yesterday 404s (NSE publishes EOD
                            # after close and expiry-day FO ZIPs can land late or next morning).
                            if (date.today() - trade_dt).days >= 2:
                                state.setdefault(seg_key, set()).add(iso)
                            else:
                                report.unpublished_dates.append(f"{seg_key}:{iso}")
                        elif seg_key == "CM":
                            parsed_cm = await asyncio.to_thread(
                                parse_cm_bhavcopy_zip,
                                raw_zip,
                                trade_dt,
                                symbols_filter=norm_filter,
                            )
                            for sym, row in parsed_cm.items():
                                cm_batches.setdefault(sym, []).append(row)
                                report.symbols_touched_cm.add(sym)
                            state.setdefault("CM", set()).add(iso)
                        else:
                            parsed_fo, pruned, opt_err = await asyncio.to_thread(
                                self._parse_fo_and_options_day,
                                raw_zip,
                                trade_dt,
                                norm_filter,
                                5,
                            )
                            for sym, row in parsed_fo.items():
                                fo_batches.setdefault(sym, []).append(row)
                                report.symbols_touched_fo.add(sym)
                            # V2.8: Auto-append ATM +/- 5 options history (0 extra HTTP calls)
                            if opt_err is not None:
                                logger.warning(
                                    "Options extraction failed for %s: %s", iso, opt_err
                                )
                            elif pruned is not None and not pruned.empty:
                                for sym, grp in pruned.groupby("symbol", sort=False):
                                    s_name = str(sym)
                                    opt_batches.setdefault(s_name, []).append(grp)
                                    report.symbols_touched_options.add(s_name)
                                state.setdefault("FO_OPTIONS", set()).add(iso)
                            if latest_fo_zip is None or trade_dt >= latest_fo_zip[0]:
                                latest_fo_zip = (trade_dt, raw_zip)
                            state.setdefault("FO", set()).add(iso)
                    except Exception as exc:
                        report.dates_failed += 1
                        logger.warning("Bhavcopy %s failed for %s: %s", seg_key, iso, exc)

                    if self._delay_sec > 0:
                        await asyncio.sleep(self._delay_sec)

                if idx % max(1, flush_every_days) == 0:
                    report.rows_written_cm += await asyncio.to_thread(
                        self._flush_batch, cm_batches, segment="CASH"
                    )
                    report.rows_written_fo += await asyncio.to_thread(
                        self._flush_batch, fo_batches, segment="FNO"
                    )
                    report.rows_written_options += await asyncio.to_thread(
                        self._flush_options_history_batches, opt_batches
                    )
                    cm_batches.clear()
                    fo_batches.clear()
                    opt_batches.clear()
                    await asyncio.to_thread(self._checkpoints.save, state)

            report.rows_written_cm += await asyncio.to_thread(
                self._flush_batch, cm_batches, segment="CASH"
            )
            report.rows_written_fo += await asyncio.to_thread(
                self._flush_batch, fo_batches, segment="FNO"
            )
            report.rows_written_options += await asyncio.to_thread(
                self._flush_options_history_batches, opt_batches
            )
            await asyncio.to_thread(self._checkpoints.save, state)
        finally:
            if owns_client:
                await client.aclose()

        # V2.7: Opportunistically update latest-day options snapshot (0 extra HTTP calls)
        if latest_fo_zip is not None:
            try:
                await asyncio.to_thread(
                    self._write_latest_snapshot_from_zip,
                    latest_fo_zip[1],
                    latest_fo_zip[0],
                )
            except Exception as exc:
                logger.warning("Failed extracting options snapshot from FO ZIP: %s", exc)

        if rebuild_htf:
            if report.symbols_touched_cm:
                await asyncio.to_thread(
                    self.rebuild_htf_for_symbols, report.symbols_touched_cm, segment="CASH"
                )
            if report.symbols_touched_fo:
                await asyncio.to_thread(
                    self.rebuild_htf_for_symbols, report.symbols_touched_fo, segment="FNO"
                )

        clear_options_cache()
        invalidate_storage_cache()
        status_meta = await asyncio.to_thread(get_bhavcopy_sync_status, self._checkpoints)
        report.latest_checkpoint_cm = status_meta["latest_checkpoint_cm"]
        report.latest_checkpoint_fo = status_meta["latest_checkpoint_fo"]
        report.latest_checkpoint_options = status_meta["latest_checkpoint_options"]
        report.options_snapshot_date = status_meta["options_snapshot_date"]
        return report

    async def sync_options_history(
        self,
        *,
        start_date: date,
        end_date: date,
        symbols_filter: set[str] | None = None,
        strikes_each_side: int = 5,
        flush_every_days: int = 20,
        progress_cb: object | None = None,
    ) -> dict[str, object]:
        """Resumable historical options backfill using isolated ``FO_OPTIONS`` checkpoint.

        Never touches existing Cash/Futures Parquet files or ``CM``/``FO`` checkpoints.
        """
        state = await asyncio.to_thread(self._checkpoints.load)
        done_opt = state.setdefault("FO_OPTIONS", set())
        norm_filter = {s.strip().upper() for s in symbols_filter} if symbols_filter else None
        opt_batches: dict[str, list[pd.DataFrame]] = {}
        cur_latest_meta = await asyncio.to_thread(get_latest_options_snapshot_meta)
        cur_latest_date = str(cur_latest_meta.get("snapshot_date") or "")
        newest_zip: tuple[date, bytes] | None = None

        attempted = 0
        skipped = 0
        holidays = 0
        failed = 0
        rows_queued = 0

        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=20.0)
        try:
            days = _iter_weekdays(start_date, end_date)
            for idx, trade_dt in enumerate(days, start=1):
                iso = trade_dt.isoformat()
                if iso in done_opt:
                    skipped += 1
                    continue
                attempted += 1
                url = build_fo_bhavcopy_url(trade_dt)
                try:
                    raw_zip = await self._fetch_zip(client, url)
                    if raw_zip is None:
                        holidays += 1
                        if (date.today() - trade_dt).days >= 2:
                            done_opt.add(iso)
                    else:
                        _, pruned, opt_err = await asyncio.to_thread(
                            self._parse_fo_and_options_day,
                            raw_zip,
                            trade_dt,
                            norm_filter,
                            strikes_each_side,
                        )
                        if opt_err is not None:
                            raise RuntimeError(opt_err)
                        if pruned is not None and not pruned.empty:
                            rows_queued += int(len(pruned))
                            for sym, grp in pruned.groupby("symbol", sort=False):
                                opt_batches.setdefault(str(sym), []).append(grp)
                        if newest_zip is None or trade_dt >= newest_zip[0]:
                            newest_zip = (trade_dt, raw_zip)
                        done_opt.add(iso)
                except Exception as exc:
                    failed += 1
                    logger.warning("Options history sync failed for %s: %s", iso, exc)

                if callable(progress_cb):
                    progress_cb(idx, len(days), iso, rows_queued)

                if self._delay_sec > 0:
                    await asyncio.sleep(self._delay_sec)

                if idx % max(1, flush_every_days) == 0 and opt_batches:
                    await asyncio.to_thread(self._flush_options_history_batches, opt_batches)
                    opt_batches.clear()
                    await asyncio.to_thread(self._checkpoints.save, state)

            if opt_batches:
                await asyncio.to_thread(self._flush_options_history_batches, opt_batches)
                opt_batches.clear()
            await asyncio.to_thread(self._checkpoints.save, state)
        finally:
            if owns_client:
                await client.aclose()

        if newest_zip is not None and newest_zip[0].isoformat() >= cur_latest_date:
            try:
                await asyncio.to_thread(
                    self._write_latest_snapshot_from_zip, newest_zip[1], newest_zip[0]
                )
            except Exception as exc:
                logger.warning("Failed updating latest options snapshot during backfill: %s", exc)

        invalidate_storage_cache()
        coverage = await asyncio.to_thread(get_options_history_coverage)
        return {
            "status": "ok",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "dates_attempted": attempted,
            "dates_skipped_checkpoint": skipped,
            "dates_holiday_or_404": holidays,
            "dates_failed": failed,
            "rows_appended": rows_queued,
            "coverage": coverage,
        }

    async def sync_latest_options_snapshot(
        self,
        *,
        as_of_date: date | None = None,
        max_lookback_weekdays: int = 5,
    ) -> dict[str, object]:
        """Download strictly the single latest FO Bhavcopy ZIP and overwrite options snapshot."""
        cur = as_of_date or date.today()
        checked = 0
        owns_client = self._http_client is None
        client = self._http_client or httpx.AsyncClient(timeout=20.0)
        try:
            while checked < max(1, max_lookback_weekdays):
                if cur.weekday() < 5:
                    checked += 1
                    url = build_fo_bhavcopy_url(cur)
                    try:
                        raw_zip = await self._fetch_zip(client, url)
                    except Exception as exc:
                        logger.warning("Options snapshot FO fetch failed for %s: %s", cur, exc)
                        raw_zip = None
                    if raw_zip is not None:
                        written = await asyncio.to_thread(
                            self._write_latest_snapshot_from_zip, raw_zip, cur
                        )
                        if written > 0:
                            invalidate_storage_cache()
                            meta = await asyncio.to_thread(get_latest_options_snapshot_meta)
                            return {
                                "status": "ok",
                                "source_trade_date": cur.isoformat(),
                                **meta,
                            }
                cur -= timedelta(days=1)
        finally:
            if owns_client:
                await client.aclose()
        meta = await asyncio.to_thread(get_latest_options_snapshot_meta)
        return {
            "status": "not_found",
            "source_trade_date": None,
            **meta,
        }
