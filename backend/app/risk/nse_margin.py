"""Official NSE Clearing / SEBI Margin Registry (FOVOLT SPAN+ELM & C_VAR1).

SRP (AGENT-013):
- Fetches and parses official NSE Clearing daily volatility (`FOVOLT_<DDMMYYYY>.csv`)
  and Cash market VaR+ELM (`C_VAR1_<DDMMYYYY>_6.DAT` / `_1.DAT`) archives.
- Applies SEBI / NSE Clearing statutory margin formulas:
  * Index Futures (NIFTY/BANKNIFTY/FINNIFTY/MIDCPNIFTY/NIFTYNXT50):
    SPAN = max(9.30%, 6 * sqrt(2) * daily_sigma * 100), ELM = 2.00% (min 11.30%).
  * Single Stock Futures:
    SPAN = max(14.20%, 6 * sqrt(2) * daily_sigma * 100), ELM = 3.50% (min 17.70%).
  * Cash Equity Delivery (CNC): 100.0% capital funding, alongside official
    SEBI upfront reference margin `max(20.0%, VaR + ELM + Adhoc)`.
- Persists rates inside SQLite `nse_margin_rates` so offline sizing/backtests stay fast.
"""

from __future__ import annotations

import csv
import io
import logging
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from backend.data.corporate_actions import open_sqlite_conn, resolve_db_path

logger = logging.getLogger(__name__)

_IST = ZoneInfo("Asia/Kolkata")
NSE_FOVOLT_URL_TMPL = "https://nsearchives.nseindia.com/archives/nsccl/volt/FOVOLT_{ddmmyyyy}.csv"
NSE_CVAR1_URL_TMPLS = (
    "https://nsearchives.nseindia.com/archives/nsccl/var/C_VAR1_{ddmmyyyy}_6.DAT",
    "https://nsearchives.nseindia.com/archives/nsccl/var/C_VAR1_{ddmmyyyy}_1.DAT",
)
_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/csv,text/plain,*/*",
}

INDEX_UNDERLYINGS: frozenset[str] = frozenset(
    {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"}
)

# Statutory SEBI / NSE Clearing margin floors & baselines (docs/SOURCE_REGISTER.md SRC-12)
INDEX_SPAN_FLOOR_PCT = 9.30
INDEX_ELM_PCT = 2.00
STOCK_SPAN_FLOOR_PCT = 14.20
STOCK_ELM_PCT = 3.50
STOCK_OFFLINE_BASELINE_FNO_PCT = 20.00
CASH_DELIVERY_CNC_PCT = 100.00
CASH_SEBI_UPFRONT_FLOOR_PCT = 20.00
_SPAN_PSR_MPOR_FACTOR = 6.0 * math.sqrt(2.0) * 100.0  # 6*sqrt(2)*daily_sigma as %


@dataclass(frozen=True, slots=True)
class NseMarginRateRecord:
    """One SQLite row representing NSE Clearing cash + F&O margin percentages."""

    symbol: str
    segment_scope: str  # FNO_AND_CASH | FNO_ONLY | CASH_ONLY
    var_pct: float | None
    elm_pct: float | None
    cash_upfront_pct: float
    span_pct: float | None
    fno_elm_pct: float | None
    fno_margin_pct: float
    daily_volatility: float | None
    trade_date: str | None
    source: str


@dataclass(frozen=True, slots=True)
class SymbolMarginRate:
    """Resolved authoritative margin requirement for one sizing request."""

    symbol: str
    segment: str
    active_margin_pct: float
    fno_margin_pct: float
    fno_span_pct: float
    fno_elm_pct: float
    cash_delivery_pct: float
    cash_upfront_pct: float
    daily_volatility: float | None
    trade_date: str | None
    source: str


def is_index_underlying(symbol: str | None) -> bool:
    """Return True for NSE F&O index underlyings governed by Index SPAN/ELM."""
    if not symbol:
        return False
    return symbol.strip().upper() in INDEX_UNDERLYINGS


def compute_nse_span_elm_pct(
    symbol: str, daily_volatility: float
) -> tuple[float, float, float]:
    """Compute official NSE Clearing SPAN %, ELM %, and total F&O margin %."""
    sigma = max(0.0, float(daily_volatility))
    is_idx = is_index_underlying(symbol)
    span_floor = INDEX_SPAN_FLOOR_PCT if is_idx else STOCK_SPAN_FLOOR_PCT
    elm_pct = INDEX_ELM_PCT if is_idx else STOCK_ELM_PCT
    raw_span = sigma * _SPAN_PSR_MPOR_FACTOR
    span_pct = round(max(span_floor, raw_span), 2)
    total_pct = round(span_pct + elm_pct, 2)
    return span_pct, elm_pct, total_pct


def parse_nse_c_var1_dat(dat_text: str) -> dict[str, dict[str, float]]:
    """Parse NSE `C_VAR1_<DDMMYYYY>_*.DAT` Record Type 20 equity VaR+ELM rows."""
    parsed: dict[str, dict[str, float]] = {}
    reader = csv.reader(io.StringIO(dat_text))
    for raw in reader:
        if len(raw) < 10 or raw[0].strip() != "20":
            continue
        symbol = raw[1].strip().upper()
        series = raw[2].strip().upper()
        if not symbol:
            continue
        # Prefer standard EQ series if a symbol appears across multiple series (BE, BL, etc.)
        if symbol in parsed and parsed[symbol].get("_is_eq", 0.0) == 1.0 and series != "EQ":
            continue
        try:
            var_margin = float(raw[6].strip())
            elm = float(raw[7].strip())
            adhoc = float(raw[8].strip())
            total_app = float(raw[9].strip())
        except ValueError:
            continue
        upfront = round(max(CASH_SEBI_UPFRONT_FLOOR_PCT, total_app), 2)
        parsed[symbol] = {
            "var_pct": round(var_margin, 2),
            "elm_pct": round(elm, 2),
            "adhoc_pct": round(adhoc, 2),
            "total_pct": round(total_app, 2),
            "cash_upfront_pct": upfront,
            "_is_eq": 1.0 if series == "EQ" else 0.0,
        }
    return parsed


def parse_nse_fovolt_csv(csv_text: str) -> dict[str, float]:
    """Parse NSE `FOVOLT_<DDMMYYYY>.csv` Symbol -> Applicable Daily Volatility (M)."""
    reader = csv.reader(io.StringIO(csv_text))
    rows = list(reader)
    if not rows:
        return {}

    header = [c.strip().upper() for c in rows[0]]
    sym_idx = 1
    vol_idx = 14
    for idx, col in enumerate(header):
        if col == "SYMBOL":
            sym_idx = idx
        elif "APPLICABLE DAILY VOLATILITY" in col:
            vol_idx = idx

    out: dict[str, float] = {}
    for row in rows[1:]:
        if len(row) <= max(sym_idx, vol_idx):
            continue
        symbol = row[sym_idx].strip().upper()
        if not symbol or symbol == "SYMBOL":
            continue
        raw_vol = row[vol_idx].strip()
        try:
            vol = float(raw_vol)
        except ValueError:
            continue
        if 0.0 <= vol <= 1.0:
            out[symbol] = vol
    return out


def ensure_nse_margin_schema(db_path: Path | None = None) -> None:
    """Create `nse_margin_rates` table idempotently inside SQLite."""
    with open_sqlite_conn(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS nse_margin_rates (
                symbol TEXT PRIMARY KEY,
                segment_scope TEXT NOT NULL DEFAULT 'CASH_ONLY',
                var_pct REAL NULL,
                elm_pct REAL NULL,
                cash_upfront_pct REAL NOT NULL DEFAULT 20.0,
                span_pct REAL NULL,
                fno_elm_pct REAL NULL,
                fno_margin_pct REAL NOT NULL DEFAULT 20.0,
                daily_volatility REAL NULL,
                trade_date TEXT NULL,
                source TEXT NOT NULL DEFAULT 'NSE_CLEARING_FOVOLT_CVAR1',
                updated_at_utc TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            """
        )
        conn.commit()


def upsert_nse_margin_rates(
    records: list[NseMarginRateRecord],
    *,
    db_path: Path | None = None,
) -> int:
    """Insert or update NSE Clearing margin rates into SQLite `nse_margin_rates`."""
    ensure_nse_margin_schema(db_path)
    now_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = [
        (
            r.symbol.upper(),
            r.segment_scope,
            r.var_pct,
            r.elm_pct,
            r.cash_upfront_pct,
            r.span_pct,
            r.fno_elm_pct,
            r.fno_margin_pct,
            r.daily_volatility,
            r.trade_date,
            r.source,
            now_iso,
        )
        for r in records
    ]
    with open_sqlite_conn(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO nse_margin_rates (
                symbol, segment_scope, var_pct, elm_pct, cash_upfront_pct,
                span_pct, fno_elm_pct, fno_margin_pct, daily_volatility,
                trade_date, source, updated_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                segment_scope=excluded.segment_scope,
                var_pct=COALESCE(excluded.var_pct, nse_margin_rates.var_pct),
                elm_pct=COALESCE(excluded.elm_pct, nse_margin_rates.elm_pct),
                cash_upfront_pct=excluded.cash_upfront_pct,
                span_pct=COALESCE(excluded.span_pct, nse_margin_rates.span_pct),
                fno_elm_pct=COALESCE(excluded.fno_elm_pct, nse_margin_rates.fno_elm_pct),
                fno_margin_pct=excluded.fno_margin_pct,
                daily_volatility=COALESCE(
                    excluded.daily_volatility, nse_margin_rates.daily_volatility
                ),
                trade_date=COALESCE(excluded.trade_date, nse_margin_rates.trade_date),
                source=excluded.source,
                updated_at_utc=excluded.updated_at_utc
            """,
            payload,
        )
        conn.commit()
    return len(records)


def _download_latest_archive(
    client: httpx.Client,
    url_templates: tuple[str, ...],
    start_dt: date,
    max_days_back: int = 10,
) -> tuple[str, str] | None:
    """Walk back up to `max_days_back` days to retrieve the latest published archive."""
    for offset in range(max_days_back + 1):
        cand = start_dt - timedelta(days=offset)
        ddmmyyyy = cand.strftime("%d%m%Y")
        for tmpl in url_templates:
            url = tmpl.format(ddmmyyyy=ddmmyyyy)
            try:
                resp = client.get(url)
                if resp.status_code == 200 and len(resp.text.strip()) > 32:
                    return cand.isoformat(), resp.text
            except httpx.HTTPError:
                continue
    return None


def sync_official_nse_margins(
    *,
    db_path: Path | None = None,
    reference_date: date | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Download NSE Clearing `FOVOLT` + `C_VAR1` and persist into SQLite."""
    ref = reference_date or datetime.now(_IST).date()

    with httpx.Client(
        headers=_NSE_HEADERS,
        timeout=25.0,
        follow_redirects=True,
        transport=transport,
    ) as client:
        fovolt_res = _download_latest_archive(client, (NSE_FOVOLT_URL_TMPL,), ref)
        cvar1_res = _download_latest_archive(client, NSE_CVAR1_URL_TMPLS, ref)

    fovolt_map = parse_nse_fovolt_csv(fovolt_res[1]) if fovolt_res else {}
    cvar1_map = parse_nse_c_var1_dat(cvar1_res[1]) if cvar1_res else {}

    if not fovolt_map and not cvar1_map:
        raise RuntimeError(
            "Unable to download NSE Clearing FOVOLT or C_VAR1 archives within last 10 days."
        )

    fovolt_date = fovolt_res[0] if fovolt_res else None
    cvar1_date = cvar1_res[0] if cvar1_res else None
    trade_date = fovolt_date or cvar1_date

    all_symbols = sorted(set(fovolt_map.keys()) | set(cvar1_map.keys()))
    records: list[NseMarginRateRecord] = []
    for sym in all_symbols:
        vol = fovolt_map.get(sym)
        cvar = cvar1_map.get(sym)
        if vol is not None:
            span_pct, elm_pct, fno_total = compute_nse_span_elm_pct(sym, vol)
        elif is_index_underlying(sym):
            span_pct, elm_pct, fno_total = (
                INDEX_SPAN_FLOOR_PCT,
                INDEX_ELM_PCT,
                round(INDEX_SPAN_FLOOR_PCT + INDEX_ELM_PCT, 2),
            )
        else:
            span_pct, elm_pct, fno_total = (
                None,
                None,
                STOCK_OFFLINE_BASELINE_FNO_PCT,
            )

        var_pct = cvar["var_pct"] if cvar else None
        cash_elm = cvar["elm_pct"] if cvar else None
        cash_upfront = cvar["cash_upfront_pct"] if cvar else CASH_SEBI_UPFRONT_FLOOR_PCT

        if vol is not None and cvar is not None:
            scope = "FNO_AND_CASH"
            src = "NSE_CLEARING_FOVOLT_CVAR1"
        elif vol is not None:
            scope = "FNO_ONLY"
            src = "NSE_CLEARING_FOVOLT_SPAN_ELM"
        else:
            scope = "CASH_ONLY"
            src = "NSE_CLEARING_CVAR1"

        records.append(
            NseMarginRateRecord(
                symbol=sym,
                segment_scope=scope,
                var_pct=var_pct,
                elm_pct=cash_elm,
                cash_upfront_pct=cash_upfront,
                span_pct=span_pct,
                fno_elm_pct=elm_pct,
                fno_margin_pct=fno_total,
                daily_volatility=round(vol, 6) if vol is not None else None,
                trade_date=trade_date,
                source=src,
            )
        )

    count = upsert_nse_margin_rates(records, db_path=db_path)
    sample = {
        sym: {
            "fno_margin_pct": next((r.fno_margin_pct for r in records if r.symbol == sym), None),
            "cash_upfront_pct": next(
                (r.cash_upfront_pct for r in records if r.symbol == sym), None
            ),
        }
        for sym in ("NIFTY", "BANKNIFTY", "ANGELONE", "MCX", "RELIANCE")
        if sym in all_symbols
    }
    logger.info(
        "Synced %d official NSE Clearing margin rates (FOVOLT=%s, C_VAR1=%s).",
        count,
        len(fovolt_map),
        len(cvar1_map),
    )
    return {
        "status": "ok",
        "source": "NSE_CLEARING_FOVOLT_CVAR1",
        "symbols_synced": count,
        "fno_symbols_count": len(fovolt_map),
        "cash_symbols_count": len(cvar1_map),
        "fovolt_date": fovolt_date,
        "cvar1_date": cvar1_date,
        "sample": sample,
    }


def _fallback_margin_rate(symbol: str | None, segment: str) -> SymbolMarginRate:
    clean = (symbol or "").strip().upper()
    seg = segment.strip().upper() or "CASH"
    is_idx = is_index_underlying(clean)
    fno_span = INDEX_SPAN_FLOOR_PCT if is_idx else 16.50
    fno_elm = INDEX_ELM_PCT if is_idx else STOCK_ELM_PCT
    fno_total = round(fno_span + fno_elm, 2)
    src = (
        "NSE_INDEX_SPAN_ELM_FLOOR"
        if is_idx and seg == "FNO"
        else ("NSE_SEBI_FO_BASELINE_20PCT" if seg == "FNO" else "SEBI_CASH_CNC_100PCT")
    )
    return SymbolMarginRate(
        symbol=clean or "UNKNOWN",
        segment=seg,
        active_margin_pct=fno_total if seg == "FNO" else CASH_DELIVERY_CNC_PCT,
        fno_margin_pct=fno_total,
        fno_span_pct=fno_span,
        fno_elm_pct=fno_elm,
        cash_delivery_pct=CASH_DELIVERY_CNC_PCT,
        cash_upfront_pct=CASH_SEBI_UPFRONT_FLOOR_PCT,
        daily_volatility=None,
        trade_date=None,
        source=src,
    )


def resolve_symbol_margin_rate(
    *,
    symbol: str | None,
    segment: str,
    db_path: Path | None = None,
) -> SymbolMarginRate:
    """Resolve official NSE/SEBI F&O SPAN+ELM or Cash CNC/VaR+ELM rate for a symbol."""
    seg = segment.strip().upper() or "CASH"
    if not symbol:
        return _fallback_margin_rate(symbol, seg)

    clean = symbol.strip().upper()
    path = resolve_db_path(db_path)
    if not path.is_file():
        return _fallback_margin_rate(clean, seg)

    ensure_nse_margin_schema(path)
    with open_sqlite_conn(path) as conn:
        row = conn.execute(
            "SELECT * FROM nse_margin_rates WHERE symbol = ?",
            (clean,),
        ).fetchone()
    if row is None:
        return _fallback_margin_rate(clean, seg)

    is_idx = is_index_underlying(clean)
    fno_span = (
        float(row["span_pct"])
        if row["span_pct"] is not None
        else (INDEX_SPAN_FLOOR_PCT if is_idx else 16.50)
    )
    fno_elm = (
        float(row["fno_elm_pct"])
        if row["fno_elm_pct"] is not None
        else (INDEX_ELM_PCT if is_idx else STOCK_ELM_PCT)
    )
    fno_total = (
        float(row["fno_margin_pct"])
        if row["fno_margin_pct"]
        else round(fno_span + fno_elm, 2)
    )
    cash_upfront = (
        float(row["cash_upfront_pct"])
        if row["cash_upfront_pct"]
        else CASH_SEBI_UPFRONT_FLOOR_PCT
    )
    active = fno_total if seg == "FNO" else CASH_DELIVERY_CNC_PCT
    return SymbolMarginRate(
        symbol=clean,
        segment=seg,
        active_margin_pct=round(active, 2),
        fno_margin_pct=round(fno_total, 2),
        fno_span_pct=round(fno_span, 2),
        fno_elm_pct=round(fno_elm, 2),
        cash_delivery_pct=CASH_DELIVERY_CNC_PCT,
        cash_upfront_pct=round(cash_upfront, 2),
        daily_volatility=(
            float(row["daily_volatility"]) if row["daily_volatility"] is not None else None
        ),
        trade_date=str(row["trade_date"]) if row["trade_date"] else None,
        source=str(row["source"]),
    )


def get_nse_margin_summary(db_path: Path | None = None) -> dict[str, Any]:
    """Return summary counts and latest date from SQLite `nse_margin_rates`."""
    path = resolve_db_path(db_path)
    if not path.is_file():
        return {"count": 0, "fno_count": 0, "trade_date": None}
    ensure_nse_margin_schema(path)
    with open_sqlite_conn(path) as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM nse_margin_rates").fetchone()[0])
        fno_cnt = int(
            conn.execute(
                "SELECT COUNT(*) FROM nse_margin_rates "
                "WHERE segment_scope IN ('FNO_AND_CASH', 'FNO_ONLY')"
            ).fetchone()[0]
        )
        row = conn.execute(
            "SELECT MAX(trade_date) AS latest_dt FROM nse_margin_rates"
        ).fetchone()
    return {
        "count": total,
        "fno_count": fno_cnt,
        "trade_date": str(row["latest_dt"]) if row and row["latest_dt"] else None,
    }
