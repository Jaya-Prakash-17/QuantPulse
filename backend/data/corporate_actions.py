"""Programmatic Corporate Action Ledger in SQLite (`corporate_actions`).

SRP: Fetches NSE split/bonus history via yfinance + optional manual CSV
overrides (`config/corporate_actions_overrides.csv`) and persists canonical
corporate-action records, backfill checkpoints, sync events, and symbol health
inside SQLite (WAL + FK ON + busy_timeout=5000).
"""

from __future__ import annotations

import csv
import json
import logging
import random
import sqlite3
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import yfinance as yf

from backend.app.core.config import REPO_ROOT, settings

logger = logging.getLogger(__name__)

DEFAULT_OVERRIDES_CSV = REPO_ROOT / "config" / "corporate_actions_overrides.csv"

INDEX_YFINANCE_MAP: dict[str, str] = {
    "NIFTY": "^NSEI",
    "NIFTY50": "^NSEI",
    "BANKNIFTY": "^NSEBANK",
    "NIFTYNXT50": "^NSMIDCP",
    "SENSEX": "^BSESN",
    "FINNIFTY": "NIFTY_FIN_SERVICE.NS",
}

_VALID_ACTION_TYPES = frozenset(
    {
        "SPLIT",
        "BONUS",
        "SPLIT_BONUS",
        "COMBINED",
        "DEMERGER",
        "SPECIAL_DIVIDEND",
        "RIGHTS",
        "MANUAL_OVERRIDE",
    }
)


@dataclass(frozen=True, slots=True)
class CorporateActionRecord:
    """One persisted or candidate corporate action affecting historical price/volume."""

    symbol: str
    ex_date: date
    action_type: str  # SPLIT | BONUS | SPLIT_BONUS | DEMERGER | SPECIAL_DIVIDEND | RIGHTS | MANUAL
    factor: float
    source: str
    detected_at: datetime
    applied_to_db: bool = False
    ratio_label: str | None = None
    notes: str | None = None

    @property
    def adj_factor(self) -> float:
        return self.factor


def resolve_db_path(db_path: Path | None = None) -> Path:
    """Resolve the active QuantPulse SQLite database path."""
    path = db_path or (REPO_ROOT / settings.sqlite.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def open_sqlite_conn(db_path: Path | None = None) -> sqlite3.Connection:
    """Open a WAL / FK-enabled SQLite connection safe for concurrent worker reads/writes."""
    path = resolve_db_path(db_path)
    conn = sqlite3.connect(str(path), timeout=max(5.0, settings.sqlite.busy_timeout_ms / 1000.0))
    conn.execute(f"PRAGMA journal_mode={settings.sqlite.journal_mode};")
    conn.execute(f"PRAGMA foreign_keys={'ON' if settings.sqlite.foreign_keys else 'OFF'};")
    conn.execute(f"PRAGMA busy_timeout={settings.sqlite.busy_timeout_ms};")
    conn.row_factory = sqlite3.Row
    return conn


def ensure_ledger_schema(db_path: Path | None = None) -> None:
    """Create corporate_actions, backfill_checkpoints, sync_events & symbol_health tables."""
    with open_sqlite_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS corporate_actions (
                symbol TEXT NOT NULL,
                ex_date DATE NOT NULL,
                action_type TEXT NOT NULL,
                ratio_label TEXT NULL,
                factor REAL NOT NULL,
                adj_factor REAL NULL,
                source TEXT NOT NULL,
                notes TEXT NULL,
                detected_at TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                applied_to_db BOOLEAN NOT NULL DEFAULT 0,
                PRIMARY KEY (symbol, ex_date)
            );

            CREATE TABLE IF NOT EXISTS backfill_checkpoints (
                symbol TEXT NOT NULL,
                segment TEXT NOT NULL DEFAULT 'FNO',
                status TEXT NOT NULL DEFAULT 'PENDING',
                last_interval TEXT NULL,
                provider_used TEXT NULL,
                bars_1d INTEGER NOT NULL DEFAULT 0,
                bars_1h INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NULL,
                updated_at_utc TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                PRIMARY KEY (symbol, segment)
            );

            CREATE TABLE IF NOT EXISTS sync_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_time_utc TIMESTAMP NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                symbol TEXT NOT NULL,
                event_type TEXT NOT NULL,
                details_json TEXT NOT NULL DEFAULT '{}',
                acknowledged BOOLEAN NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS symbol_health (
                symbol TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'HEALTHY',
                reason TEXT NULL,
                provider_source TEXT NULL,
                last_bar_date TEXT NULL,
                last_synced_at_utc TIMESTAMP NOT NULL
                    DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                flagged_at_utc TIMESTAMP NULL
            );
            """
        )
        # Idempotent schema upgrade for pre-existing corporate_actions tables
        cols = {
            str(r[1])
            for r in conn.execute("PRAGMA table_info(corporate_actions)").fetchall()
        }
        if "ratio_label" not in cols:
            conn.execute("ALTER TABLE corporate_actions ADD COLUMN ratio_label TEXT NULL;")
        if "adj_factor" not in cols:
            conn.execute("ALTER TABLE corporate_actions ADD COLUMN adj_factor REAL NULL;")
            conn.execute(
                "UPDATE corporate_actions SET adj_factor = factor WHERE adj_factor IS NULL;"
            )
        if "notes" not in cols:
            conn.execute("ALTER TABLE corporate_actions ADD COLUMN notes TEXT NULL;")
        conn.commit()


def to_yfinance_ticker(symbol: str) -> str:
    """Map an NSE symbol (or index name) to its Yahoo Finance ticker symbol."""
    clean = symbol.strip().upper()
    if clean in INDEX_YFINANCE_MAP:
        return INDEX_YFINANCE_MAP[clean]
    if clean.endswith(".NS") or clean.endswith(".BO") or clean.startswith("^"):
        return clean
    return f"{clean}.NS"


def classify_action_type(factor: float, *, action_hint: str | None = None) -> str:
    """Classify numeric factor into SPLIT, BONUS, COMBINED, or MANUAL_OVERRIDE."""
    if action_hint:
        norm = action_hint.strip().upper()
        if norm in _VALID_ACTION_TYPES:
            return norm
    # Combined split + bonus (e.g., 1:5 split + 3:1 bonus = 20x) or > 10x large combined jumps
    if factor >= 12.0 or abs(factor - 1.5) < 0.05:
        return "BONUS" if abs(factor - 1.5) < 0.05 else "COMBINED"
    if abs(factor - 2.0) < 0.01:
        # 1:1 bonus and 2:1 split both produce 2.0x factor; preserve explicit hints
        return "SPLIT"
    return "SPLIT"


def fetch_yfinance_special_dividends(
    symbol: str,
    *,
    close_lookup: dict[date, float] | None = None,
    start_date: date = date(2020, 1, 1),
    end_date: date | None = None,
    pct_threshold: float = 5.0,
    ticker_factory: Callable[[str], Any] | None = None,
) -> list[CorporateActionRecord]:
    """Flag single cash dividends >= pct_threshold% of prior close as SPECIAL_DIVIDEND."""
    clean = symbol.strip().upper()
    if clean in INDEX_YFINANCE_MAP:
        return []

    yf_sym = to_yfinance_ticker(clean)
    factory = ticker_factory or yf.Ticker
    cutoff_end = end_date or date.today()
    try:
        ticker_obj = factory(yf_sym)
        divs = getattr(ticker_obj, "dividends", None)
        if divs is None or len(divs) == 0:
            return []
        price_map = close_lookup or {}
        if not price_map:
            pq = (
                REPO_ROOT
                / settings.storage.data_dir
                / "parquet"
                / "NSE"
                / "FNO"
                / "1D"
                / f"{clean}.parquet"
            )
            if pq.is_file():
                df = pd.read_parquet(pq, columns=["bar_open_time", "close"])
                if not df.empty:
                    dts = pd.to_datetime(df["bar_open_time"], utc=True).dt.date
                    for d_v, c_v in zip(dts, df["close"], strict=False):
                        if pd.notna(c_v) and float(c_v) > 0:
                            price_map[d_v] = float(c_v)
        sorted_dates = sorted(price_map.keys())
        now_utc = datetime.now(UTC)
        out: list[CorporateActionRecord] = []
        for raw_idx, raw_div in divs.items():
            ex_dt = pd.Timestamp(raw_idx).date()
            div_amt = float(raw_div)
            if ex_dt < start_date or ex_dt > cutoff_end or div_amt <= 0:
                continue
            prev_close = None
            for d_cand in reversed(sorted_dates):
                if d_cand < ex_dt:
                    prev_close = price_map[d_cand]
                    break
            if prev_close is None or prev_close <= 0:
                continue
            div_pct = (div_amt / prev_close) * 100.0
            if div_pct >= pct_threshold:
                out.append(
                    CorporateActionRecord(
                        symbol=clean,
                        ex_date=ex_dt,
                        action_type="SPECIAL_DIVIDEND",
                        factor=1.0,
                        ratio_label=f"Rs {div_amt:.2f} ({div_pct:.1f}%)",
                        notes=(
                            f"Special dividend audit candidate "
                            f"({div_pct:.2f}% >= {pct_threshold:.1f}%)."
                        ),
                        source="YFINANCE_DIVIDENDS",
                        detected_at=now_utc,
                        applied_to_db=False,
                    )
                )
        return out
    except Exception as exc:  # pragma: no cover - network jitter tolerance
        logger.debug("Special dividend check skipped for %s: %s", clean, exc)
        return []


def fetch_yfinance_splits(
    symbol: str,
    *,
    start_date: date = date(2020, 1, 1),
    end_date: date | None = None,
    ticker_factory: Callable[[str], Any] | None = None,
    max_retries: int = 3,
) -> list[CorporateActionRecord]:
    """Programmatically query Yahoo Finance splits/bonuses (`Ticker.splits`) for one symbol."""
    clean = symbol.strip().upper()
    if clean in INDEX_YFINANCE_MAP:
        return []

    yf_sym = to_yfinance_ticker(clean)
    factory = ticker_factory or yf.Ticker
    cutoff_end = end_date or date.today()
    last_exc: Exception | None = None

    for attempt in range(max_retries):
        try:
            ticker_obj = factory(yf_sym)
            splits_series = getattr(ticker_obj, "splits", None)
            if splits_series is None or len(splits_series) == 0:
                return []

            now_utc = datetime.now(UTC)
            records: list[CorporateActionRecord] = []
            for raw_idx, raw_factor in splits_series.items():
                ex_dt = pd.Timestamp(raw_idx).date()
                factor = float(raw_factor)
                if ex_dt < start_date or ex_dt > cutoff_end:
                    continue
                if not pd.notna(factor) or factor <= 0 or abs(factor - 1.0) < 1e-6:
                    continue
                records.append(
                    CorporateActionRecord(
                        symbol=clean,
                        ex_date=ex_dt,
                        action_type=classify_action_type(factor),
                        factor=round(factor, 6),
                        source="YFINANCE_SPLITS",
                        detected_at=now_utc,
                        applied_to_db=False,
                    )
                )
            records.sort(key=lambda r: r.ex_date)
            return records
        except Exception as exc:  # pragma: no cover - network jitter retries
            last_exc = exc
            if attempt < max_retries - 1:
                time.sleep((0.4 * (2**attempt)) + random.uniform(0.05, 0.25))

    if last_exc is not None:
        logger.warning("Failed fetching splits for %s (%s): %s", clean, yf_sym, last_exc)
    return []


def load_overrides_csv(csv_path: Path | None = None) -> list[CorporateActionRecord]:
    """Load optional manual overrides from config/corporate_actions_overrides.csv."""
    path = csv_path or DEFAULT_OVERRIDES_CSV
    if not path.is_file():
        return []

    now_utc = datetime.now(UTC)
    out: list[CorporateActionRecord] = []
    with open(path, encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            sym = str(row.get("symbol", "")).strip().upper()
            raw_date = str(row.get("ex_date", "")).strip()
            raw_factor = str(row.get("factor", "")).strip()
            if not sym or not raw_date or not raw_factor:
                continue
            action_raw = str(row.get("action_type", "MANUAL_OVERRIDE")).strip().upper()
            action_type = action_raw if action_raw in _VALID_ACTION_TYPES else "MANUAL_OVERRIDE"
            factor = float(raw_factor)
            if factor <= 0:
                continue
            out.append(
                CorporateActionRecord(
                    symbol=sym,
                    ex_date=date.fromisoformat(raw_date),
                    action_type=action_type,
                    factor=factor,
                    source="MANUAL_OVERRIDE_CSV",
                    detected_at=now_utc,
                    applied_to_db=False,
                    ratio_label=str(row.get("ratio_label", "")).strip() or None,
                    notes=str(row.get("notes", "")).strip() or None,
                )
            )
    return out


def upsert_corporate_actions(
    records: Sequence[CorporateActionRecord],
    *,
    db_path: Path | None = None,
) -> int:
    """Persist corporate-action records idempotently into SQLite `corporate_actions`."""
    if not records:
        return 0
    ensure_ledger_schema(db_path)
    written = 0
    with open_sqlite_conn(db_path) as conn:
        for rec in records:
            conn.execute(
                """
                INSERT INTO corporate_actions (
                    symbol, ex_date, action_type, ratio_label, factor, adj_factor,
                    source, notes, detected_at, applied_to_db
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(symbol, ex_date) DO UPDATE SET
                    action_type = CASE
                        WHEN (corporate_actions.action_type = 'MANUAL_OVERRIDE'
                              OR corporate_actions.source = 'MANUAL_OVERRIDE_CSV')
                             AND excluded.source != 'MANUAL_OVERRIDE_CSV'
                        THEN corporate_actions.action_type
                        ELSE excluded.action_type
                    END,
                    ratio_label = COALESCE(excluded.ratio_label, corporate_actions.ratio_label),
                    factor = CASE
                        WHEN (corporate_actions.action_type = 'MANUAL_OVERRIDE'
                              OR corporate_actions.source = 'MANUAL_OVERRIDE_CSV')
                             AND excluded.source != 'MANUAL_OVERRIDE_CSV'
                        THEN corporate_actions.factor
                        ELSE excluded.factor
                    END,
                    adj_factor = CASE
                        WHEN (corporate_actions.action_type = 'MANUAL_OVERRIDE'
                              OR corporate_actions.source = 'MANUAL_OVERRIDE_CSV')
                             AND excluded.source != 'MANUAL_OVERRIDE_CSV'
                        THEN COALESCE(corporate_actions.adj_factor, corporate_actions.factor)
                        ELSE excluded.adj_factor
                    END,
                    source = CASE
                        WHEN (corporate_actions.action_type = 'MANUAL_OVERRIDE'
                              OR corporate_actions.source = 'MANUAL_OVERRIDE_CSV')
                             AND excluded.source != 'MANUAL_OVERRIDE_CSV'
                        THEN corporate_actions.source
                        ELSE excluded.source
                    END,
                    notes = COALESCE(excluded.notes, corporate_actions.notes),
                    detected_at = excluded.detected_at,
                    applied_to_db = MAX(corporate_actions.applied_to_db, excluded.applied_to_db)
                """,
                (
                    rec.symbol.strip().upper(),
                    rec.ex_date.isoformat(),
                    rec.action_type,
                    rec.ratio_label,
                    float(rec.factor),
                    float(rec.factor),
                    rec.source,
                    rec.notes,
                    rec.detected_at.astimezone(UTC).isoformat(),
                    1 if rec.applied_to_db else 0,
                ),
            )
            written += 1
        conn.commit()
    return written


def mark_actions_applied(
    symbol: str,
    *,
    db_path: Path | None = None,
) -> int:
    """Set `applied_to_db = 1` for all recorded corporate actions of ``symbol``."""
    ensure_ledger_schema(db_path)
    with open_sqlite_conn(db_path) as conn:
        cur = conn.execute(
            "UPDATE corporate_actions SET applied_to_db = 1 WHERE symbol = ?",
            (symbol.strip().upper(),),
        )
        conn.commit()
        return int(cur.rowcount)


def get_corporate_actions(
    *,
    symbol: str | None = None,
    since_date: date | None = None,
    limit: int | None = None,
    db_path: Path | None = None,
) -> list[CorporateActionRecord]:
    """Query persisted corporate actions ordered newest-first."""
    ensure_ledger_schema(db_path)
    clauses: list[str] = []
    params: list[Any] = []
    if symbol:
        clauses.append("symbol = ?")
        params.append(symbol.strip().upper())
    if since_date:
        clauses.append("ex_date >= ?")
        params.append(since_date.isoformat())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    limit_sql = f"LIMIT {int(limit)}" if limit is not None else ""
    sql = (
        "SELECT symbol, ex_date, action_type, ratio_label, factor, source, notes, "
        f"detected_at, applied_to_db FROM corporate_actions {where_sql} "
        f"ORDER BY ex_date DESC, symbol ASC {limit_sql}"
    )

    with open_sqlite_conn(db_path) as conn:
        rows = conn.execute(sql, params).fetchall()

    results: list[CorporateActionRecord] = []
    for row in rows:
        det = datetime.fromisoformat(str(row["detected_at"]).replace("Z", "+00:00"))
        if det.tzinfo is None:
            det = det.replace(tzinfo=UTC)
        results.append(
            CorporateActionRecord(
                symbol=str(row["symbol"]),
                ex_date=date.fromisoformat(str(row["ex_date"])),
                action_type=str(row["action_type"]),
                factor=float(row["factor"]),
                source=str(row["source"]),
                detected_at=det,
                applied_to_db=bool(row["applied_to_db"]),
                ratio_label=str(row["ratio_label"]) if row["ratio_label"] else None,
                notes=str(row["notes"]) if row["notes"] else None,
            )
        )
    return results


def sync_corporate_actions_for_universe(
    symbols: Sequence[str],
    *,
    start_date: date = date(2020, 1, 1),
    end_date: date | None = None,
    max_workers: int = 4,
    db_path: Path | None = None,
    overrides_csv: Path | None = None,
    ticker_factory: Callable[[str], Any] | None = None,
) -> dict[str, int]:
    """Fetch corporate actions for a symbol list using a bounded worker pool + overrides."""
    ensure_ledger_schema(db_path)
    clean_symbols = sorted({s.strip().upper() for s in symbols if s.strip()})
    collected: list[CorporateActionRecord] = []

    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 4))) as pool:
        future_map = {
            pool.submit(
                fetch_yfinance_splits,
                sym,
                start_date=start_date,
                end_date=end_date,
                ticker_factory=ticker_factory,
            ): sym
            for sym in clean_symbols
        }
        for fut in as_completed(future_map):
            sym = future_map[fut]
            try:
                collected.extend(fut.result())
            except Exception as exc:
                logger.warning("Corporate action fetch failed for %s: %s", sym, exc)

    overrides = load_overrides_csv(overrides_csv)
    collected.extend(overrides)
    persisted = upsert_corporate_actions(collected, db_path=db_path)
    return {
        "symbols_scanned": len(clean_symbols),
        "actions_found": len(collected) - len(overrides),
        "overrides_loaded": len(overrides),
        "rows_upserted": persisted,
    }


def record_sync_event(
    *,
    symbol: str,
    event_type: str,
    details: dict[str, Any] | None = None,
    db_path: Path | None = None,
) -> None:
    """Append an operational audit/self-heal event into SQLite `sync_events`."""
    ensure_ledger_schema(db_path)
    now_iso = datetime.now(UTC).isoformat()
    payload_json = json.dumps(details or {}, sort_keys=True)
    with open_sqlite_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO sync_events (event_time_utc, symbol, event_type, details_json, acknowledged)
            VALUES (?, ?, ?, ?, 0)
            """,
            (now_iso, symbol.strip().upper(), event_type, payload_json),
        )
        conn.commit()


def set_symbol_health(
    *,
    symbol: str,
    status: str,
    reason: str | None = None,
    provider_source: str | None = None,
    last_bar_date: str | None = None,
    db_path: Path | None = None,
) -> None:
    """Upsert screening eligibility and sync health for a symbol into `symbol_health`."""
    ensure_ledger_schema(db_path)
    now_iso = datetime.now(UTC).isoformat()
    flagged_iso = (
        now_iso if status in ("SPLIT_SUSPECT", "CORP_ACTION_PENDING") else None
    )
    with open_sqlite_conn(db_path) as conn:
        conn.execute(
            """
            INSERT INTO symbol_health (
                symbol, status, reason, provider_source, last_bar_date,
                last_synced_at_utc, flagged_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(symbol) DO UPDATE SET
                status = excluded.status,
                reason = excluded.reason,
                provider_source = COALESCE(excluded.provider_source, symbol_health.provider_source),
                last_bar_date = COALESCE(excluded.last_bar_date, symbol_health.last_bar_date),
                last_synced_at_utc = excluded.last_synced_at_utc,
                flagged_at_utc = excluded.flagged_at_utc
            """,
            (
                symbol.strip().upper(),
                status,
                reason,
                provider_source,
                last_bar_date,
                now_iso,
                flagged_iso,
            ),
        )
        conn.commit()


def get_split_suspect_symbols(*, db_path: Path | None = None) -> set[str]:
    """Return symbols quarantined under CORP_ACTION_PENDING or legacy SPLIT_SUSPECT."""
    path = resolve_db_path(db_path)
    if not path.is_file():
        return set()
    ensure_ledger_schema(path)
    with open_sqlite_conn(path) as conn:
        rows = conn.execute(
            "SELECT symbol FROM symbol_health "
            "WHERE status IN ('SPLIT_SUSPECT', 'CORP_ACTION_PENDING')"
        ).fetchall()
    return {str(r["symbol"]).upper() for r in rows}
