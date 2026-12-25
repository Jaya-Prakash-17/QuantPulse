"""Official NSE F&O Market Lot Size Registry (`fo_mktlots.csv` -> SQLite).

SRP (AGENT-013):
- Downloads and parses NSE's official `nsearchives.nseindia.com/content/fo/fo_mktlots.csv`.
- Persists near-month + upcoming monthly lot revisions inside SQLite `fno_lot_sizes`.
- Resolves canonical `lot_size` per symbol for Screener, Risk Sizer, Paper Simulator,
  and Backtest Lab so F&O P&L and margin/risk sizing are always accurate.
"""

from __future__ import annotations

import csv
import io
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from backend.data.corporate_actions import open_sqlite_conn, resolve_db_path

logger = logging.getLogger(__name__)

NSE_FO_MKTLOTS_URL = "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv"
_NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/csv,application/csv,*/*",
}


@dataclass(frozen=True, slots=True)
class FnoLotRecord:
    """Official NSE F&O contract lot specification for one underlying symbol."""

    symbol: str
    underlying: str
    lot_size: int
    next_lot_size: int | None
    far_lot_size: int | None
    effective_month: str | None
    monthly_lots: dict[str, int]
    source: str


def ensure_fno_lots_schema(db_path: Path | None = None) -> None:
    """Create `fno_lot_sizes` table idempotently inside SQLite."""
    with open_sqlite_conn(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS fno_lot_sizes (
                symbol TEXT PRIMARY KEY,
                underlying TEXT NOT NULL,
                lot_size INTEGER NOT NULL,
                next_lot_size INTEGER NULL,
                far_lot_size INTEGER NULL,
                effective_month TEXT NULL,
                monthly_lots_json TEXT NOT NULL DEFAULT '{}',
                source TEXT NOT NULL DEFAULT 'NSE_FO_MKTLOTS_CSV',
                updated_at_utc TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
            );
            """
        )
        conn.commit()


def parse_nse_fo_mktlots_csv(csv_text: str) -> list[FnoLotRecord]:
    """Parse NSE official `fo_mktlots.csv` into canonical `FnoLotRecord` entries."""
    reader = csv.reader(io.StringIO(csv_text))
    rows = list(reader)
    if not rows:
        return []

    header = [col.strip() for col in rows[0]]
    if len(header) < 3 or header[1].upper() != "SYMBOL":
        raise ValueError("Unexpected NSE fo_mktlots.csv header layout.")

    month_cols = header[2:]
    parsed: list[FnoLotRecord] = []
    seen: set[str] = set()

    for raw_row in rows[1:]:
        if len(raw_row) < 3:
            continue
        underlying = raw_row[0].strip()
        symbol = raw_row[1].strip().upper()
        if not symbol or symbol in {"SYMBOL", "SYMBOL    "}:
            continue
        if underlying.lower().startswith("derivatives on"):
            continue

        monthly: dict[str, int] = {}
        ordered_lots: list[tuple[str, int]] = []
        for idx, m_label in enumerate(month_cols):
            cell_idx = idx + 2
            if cell_idx >= len(raw_row):
                continue
            val_str = raw_row[cell_idx].strip()
            if not val_str:
                continue
            try:
                qty = int(float(val_str))
            except ValueError:
                continue
            if qty > 0 and m_label:
                monthly[m_label] = qty
                ordered_lots.append((m_label, qty))

        if not ordered_lots or symbol in seen:
            continue
        seen.add(symbol)

        near_month, near_lot = ordered_lots[0]
        next_lot = ordered_lots[1][1] if len(ordered_lots) > 1 else None
        far_lot = ordered_lots[2][1] if len(ordered_lots) > 2 else None

        parsed.append(
            FnoLotRecord(
                symbol=symbol,
                underlying=underlying or symbol,
                lot_size=near_lot,
                next_lot_size=next_lot,
                far_lot_size=far_lot,
                effective_month=near_month,
                monthly_lots=monthly,
                source="NSE_FO_MKTLOTS_CSV",
            )
        )

    return parsed


def upsert_fno_lot_sizes(
    records: list[FnoLotRecord],
    *,
    db_path: Path | None = None,
) -> int:
    """Upsert parsed NSE F&O market lots atomically into SQLite `fno_lot_sizes`."""
    if not records:
        return 0
    ensure_fno_lots_schema(db_path)
    now_iso = datetime.now(UTC).isoformat()
    with open_sqlite_conn(db_path) as conn:
        for rec in records:
            conn.execute(
                """
                INSERT INTO fno_lot_sizes (
                    symbol, underlying, lot_size, next_lot_size, far_lot_size,
                    effective_month, monthly_lots_json, source, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    underlying = excluded.underlying,
                    lot_size = excluded.lot_size,
                    next_lot_size = excluded.next_lot_size,
                    far_lot_size = excluded.far_lot_size,
                    effective_month = excluded.effective_month,
                    monthly_lots_json = excluded.monthly_lots_json,
                    source = excluded.source,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    rec.symbol,
                    rec.underlying,
                    rec.lot_size,
                    rec.next_lot_size,
                    rec.far_lot_size,
                    rec.effective_month,
                    json.dumps(rec.monthly_lots, sort_keys=False),
                    rec.source,
                    now_iso,
                ),
            )
        conn.commit()
    return len(records)


def _detect_anomalous_lot_notionals(
    records: list[FnoLotRecord],
    *,
    min_notional_inr: float = 100_000.0,
    max_notional_inr: float = 5_000_000.0,
) -> list[dict[str, Any]]:
    """Flag synced F&O lots whose 1-lot notional falls outside [₹1L, ₹50L] using latest 1D."""
    import pandas as pd

    from backend.app.core.config import REPO_ROOT, settings

    fno_1d_dir = REPO_ROOT / settings.storage.data_dir / "parquet" / "NSE" / "FNO" / "1D"
    if not fno_1d_dir.is_dir():
        return []
    anomalies: list[dict[str, Any]] = []
    for rec in records:
        p = fno_1d_dir / f"{rec.symbol}.parquet"
        if not p.is_file():
            continue
        try:
            closes = pd.read_parquet(p, columns=["close"])
            if closes.empty:
                continue
            last_close = float(closes["close"].dropna().iloc[-1])
        except Exception:
            continue
        if last_close <= 0:
            continue
        notional = round(rec.lot_size * last_close, 2)
        if notional > max_notional_inr or notional < min_notional_inr:
            anomalies.append(
                {
                    "symbol": rec.symbol,
                    "lot_size": rec.lot_size,
                    "last_close": round(last_close, 2),
                    "one_lot_notional_inr": notional,
                    "flag": "ABOVE_50L" if notional > max_notional_inr else "BELOW_1L",
                }
            )
            logger.warning(
                "Anomalous F&O lot notional for %s: lot=%d * close=%.2f = ₹%,.0f",
                rec.symbol,
                rec.lot_size,
                last_close,
                notional,
            )
    return anomalies


def sync_official_nse_lot_sizes(
    *,
    db_path: Path | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Download NSE `fo_mktlots.csv` and sync into SQLite `fno_lot_sizes`."""
    with httpx.Client(
        headers=_NSE_HEADERS,
        timeout=20.0,
        follow_redirects=True,
        transport=transport,
    ) as client:
        resp = client.get(NSE_FO_MKTLOTS_URL)
        resp.raise_for_status()
        records = parse_nse_fo_mktlots_csv(resp.text)

    if not records:
        raise RuntimeError("Parsed zero F&O lot records from NSE fo_mktlots.csv.")

    count = upsert_fno_lot_sizes(records, db_path=db_path)
    anomalies = _detect_anomalous_lot_notionals(records)
    sample = {r.symbol: r.lot_size for r in records[:8]}
    logger.info(
        "Synced %d official NSE F&O lot sizes into SQLite (%d anomalous notionals).",
        count,
        len(anomalies),
    )
    return {
        "status": "ok",
        "source": "NSE_FO_MKTLOTS_CSV",
        "symbols_synced": count,
        "effective_month": records[0].effective_month,
        "sample": sample,
        "anomalous_lots": anomalies,
    }


def _row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "symbol": str(row["symbol"]),
        "underlying": str(row["underlying"]),
        "lot_size": int(row["lot_size"]),
        "next_lot_size": int(row["next_lot_size"]) if row["next_lot_size"] is not None else None,
        "far_lot_size": int(row["far_lot_size"]) if row["far_lot_size"] is not None else None,
        "effective_month": str(row["effective_month"]) if row["effective_month"] else None,
        "monthly_lots": json.loads(str(row["monthly_lots_json"] or "{}")),
        "source": str(row["source"]),
        "updated_at_utc": str(row["updated_at_utc"]),
    }


def get_fno_lot_map(
    *,
    symbols: list[str] | None = None,
    db_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Return mapping `SYMBOL -> official F&O lot metadata` from SQLite."""
    path = resolve_db_path(db_path)
    if not path.is_file():
        return {}
    ensure_fno_lots_schema(path)
    with open_sqlite_conn(path) as conn:
        if symbols:
            clean = sorted({s.strip().upper() for s in symbols if s.strip()})
            placeholders = ",".join("?" for _ in clean)
            rows = conn.execute(
                f"SELECT * FROM fno_lot_sizes WHERE symbol IN ({placeholders}) ORDER BY symbol",
                clean,
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM fno_lot_sizes ORDER BY symbol").fetchall()
    return {str(r["symbol"]).upper(): _row_to_dict(r) for r in rows}


def resolve_contract_lot_size(
    *,
    symbol: str | None,
    segment: str,
    explicit_lot_size: int | None = None,
    db_path: Path | None = None,
) -> tuple[int, str, dict[str, Any] | None]:
    """Resolve authoritative `lot_size` for a symbol & segment.

    Order:
    1. If `explicit_lot_size` is provided -> honors caller override.
    2. If `segment != 'FNO'` -> returns `(1, 'CASH_EQUITY', None)`.
    3. Lookup SQLite `fno_lot_sizes` (official NSE `fo_mktlots.csv`).
    4. Fallback to SQLite `instruments` near-month FUT contract if populated.
    5. Fallback default `(1, 'DEFAULT_FALLBACK', None)`.
    """
    if explicit_lot_size is not None and explicit_lot_size >= 1:
        return int(explicit_lot_size), "EXPLICIT_OVERRIDE", None

    if segment.strip().upper() != "FNO" or not symbol:
        return 1, "CASH_EQUITY", None

    clean = symbol.strip().upper()
    path = resolve_db_path(db_path)
    if not path.is_file():
        return 1, "DEFAULT_FALLBACK", None

    ensure_fno_lots_schema(path)
    with open_sqlite_conn(path) as conn:
        row = conn.execute("SELECT * FROM fno_lot_sizes WHERE symbol = ?", (clean,)).fetchone()
        if row is not None:
            meta = _row_to_dict(row)
            return int(meta["lot_size"]), str(meta["source"]), meta

        # Secondary fallback: near-month FUT row in Groww `instruments` if synced
        tables = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "instruments" in tables:
            inst = conn.execute(
                "SELECT lot_size, expiry_date FROM instruments "
                "WHERE exchange='NSE' AND segment='FNO' AND option_type='FUT' "
                "AND (groww_symbol LIKE ? OR trading_symbol LIKE ?) "
                "ORDER BY expiry_date ASC LIMIT 1",
                (f"NSE-{clean}-%", f"{clean}%FUT"),
            ).fetchone()
            if inst is not None and int(inst["lot_size"]) > 1:
                return int(inst["lot_size"]), "GROWW_INSTRUMENTS_FALLBACK", None

    return 1, "DEFAULT_FALLBACK", None
