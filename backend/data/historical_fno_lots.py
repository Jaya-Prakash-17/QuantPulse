"""Corporate-action-adjusted historical NSE F&O lot size resolver.

Single Responsibility (AGENT-013):
- Resolves historical contract lot sizes aligned to backward-adjusted ``NSE/FNO/1D``
  and ``NSE/FNO/1H`` price series so ``eff_lot_size(d) * adj_price(d)`` matches
  the true historical INR contract notional on date ``d``.
- Priority:
  1. ``EXACT_OPTIONS_CA_LOT``: Near-month ``lot_size > 0`` read directly from
     ``data/options/{exchange}/{segment}/{SYMBOL}.parquet`` (UDiFF Bhavcopy era,
     ``2024-07-08`` onward), scaled by cumulative future CA factor
     ``product(factor for ex_date > d)`` (with duplicate-event deduplication
     within 3 calendar days to avoid double-counting lagged Yahoo vs override rows
     such as ``BOSCHLTD``).
  2. ``SEBI_REGIME_FALLBACK``: Regime notional calibration when exact Bhavcopy
     lot sizes are unavailable (pre-UDiFF ``2015-01-01..2024-07-05`` or gaps > 45d):
       - pre-``2015-11-01``: ₹2,00,000 target notional
       - ``2015-11-01`` .. ``2024-10-31``: ₹5,00,000 target notional
       - ``2024-11-01`` onward: current ``fno_lot_sizes`` if present, else ₹15,00,000.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

import pandas as pd
import pyarrow.parquet as pq

from backend.app.storage.options_store import options_history_path
from backend.data.corporate_actions import CorporateActionRecord, get_corporate_actions
from backend.data.fno_lots import get_fno_lot_map

SOURCE_EXACT_OPTIONS_CA_LOT: Final[str] = "EXACT_OPTIONS_CA_LOT"
SOURCE_SEBI_REGIME_FALLBACK: Final[str] = "SEBI_REGIME_FALLBACK"

MAX_EXACT_LOOKBACK_DAYS: Final[int] = 45
SEBI_NOV_2015_CUTOFF: Final[date] = date(2015, 11, 1)
SEBI_NOV_2024_CUTOFF: Final[date] = date(2024, 11, 1)

SEBI_PRE_2015_11_NOTIONAL: Final[float] = 200_000.0
SEBI_MID_NOTIONAL: Final[float] = 500_000.0
SEBI_POST_2024_11_NOTIONAL: Final[float] = 1_500_000.0

_CA_ACTION_TYPES: Final[frozenset[str]] = frozenset(
    {"SPLIT", "BONUS", "SPLIT_BONUS", "DEMERGER"}
)
_CA_DEDUP_WINDOW_DAYS: Final[int] = 3


def _deduplicate_ca_events(
    records: Sequence[CorporateActionRecord],
) -> tuple[tuple[date, float], ...]:
    """Filter multiplicative CA rows (``factor >= 1.01``) and deduplicate near-identical dates.

    Prefers ``MANUAL_OVERRIDE*`` rows over upstream vendor rows when two records
    for the same symbol land within ``<= 3`` calendar days (e.g., ``BOSCHLTD``
    ``2026-12-22`` 20x override vs lagged ``2026-12-23`` 5x Yahoo split).
    """
    filtered = [
        r
        for r in records
        if r.action_type in _CA_ACTION_TYPES and float(r.factor) >= 1.01
    ]
    if not filtered:
        return ()

    filtered.sort(
        key=lambda r: (
            r.ex_date,
            not r.source.startswith("MANUAL_OVERRIDE"),
            -float(r.factor),
        )
    )
    clusters: list[list[CorporateActionRecord]] = []
    for rec in filtered:
        if (
            clusters
            and (rec.ex_date - clusters[-1][-1].ex_date).days <= _CA_DEDUP_WINDOW_DAYS
        ):
            clusters[-1].append(rec)
        else:
            clusters.append([rec])

    out: list[tuple[date, float]] = []
    for group in clusters:
        best = min(
            group,
            key=lambda r: (
                0 if r.source.startswith("MANUAL_OVERRIDE") else 1,
                -float(r.factor),
                r.ex_date,
            ),
        )
        out.append((best.ex_date, float(best.factor)))
    out.sort(key=lambda item: item[0])
    return tuple(out)


def _read_near_month_options_lots(
    symbol: str,
    exchange: str = "NSE",
    segment: str = "FNO",
) -> tuple[tuple[int, ...], tuple[int, ...]]:
    """Read distinct ``(snapshot_date_ord, near_month_lot_size)`` via PyArrow column projection."""
    try:
        path = options_history_path(symbol, exchange=exchange, segment=segment)
    except ValueError:
        return (), ()
    if not path.is_file():
        return (), ()

    pf = pq.ParquetFile(path)
    names = set(pf.schema_arrow.names)
    if not {"snapshot_date", "expiry_date", "lot_size"}.issubset(names):
        return (), ()

    table = pf.read(columns=["snapshot_date", "expiry_date", "lot_size"])
    df = table.to_pandas()
    if df.empty:
        return (), ()

    df = df[df["lot_size"].notna()].copy()
    if df.empty:
        return (), ()
    df["lot_size"] = pd.to_numeric(df["lot_size"], errors="coerce")
    df = df[df["lot_size"].notna() & (df["lot_size"] > 0)].copy()
    if df.empty:
        return (), ()

    df["snapshot_date"] = df["snapshot_date"].astype(str)
    df["expiry_date"] = df["expiry_date"].astype(str)
    df = df[df["expiry_date"] >= df["snapshot_date"]]
    if df.empty:
        return (), ()

    df.sort_values(["snapshot_date", "expiry_date"], inplace=True)
    near = df.drop_duplicates(subset=["snapshot_date"], keep="first")

    ord_list: list[int] = []
    lot_list: list[int] = []
    for snap_str, raw_lot in zip(
        near["snapshot_date"].tolist(),
        near["lot_size"].tolist(),
        strict=False,
    ):
        try:
            d_ord = date.fromisoformat(str(snap_str)[:10]).toordinal()
            lot_int = int(round(float(raw_lot)))
        except (TypeError, ValueError):
            continue
        if lot_int > 0:
            ord_list.append(d_ord)
            lot_list.append(lot_int)
    return tuple(ord_list), tuple(lot_list)


@dataclass(frozen=True, slots=True)
class SymbolLotSchedule:
    """Immutable historical F&O lot schedule for one underlying symbol."""

    symbol: str
    exact_dates_ord: tuple[int, ...]
    exact_raw_lots: tuple[int, ...]
    ca_events: tuple[tuple[date, float], ...]
    current_fno_lot: int | None = None

    def cum_ca_factor(self, trade_date: date) -> float:
        """Cumulative forward split/bonus/demerger factor strictly after ``trade_date``."""
        prod = 1.0
        for ex_dt, factor in self.ca_events:
            if ex_dt > trade_date:
                prod *= factor
        return prod

    def resolve(
        self,
        trade_date: date,
        adj_close: float,
        default_lot_size: int = 1,
    ) -> tuple[int, str]:
        """Return ``(effective_lot_size, source_tag)`` on ``trade_date``."""
        if self.exact_dates_ord:
            d_ord = trade_date.toordinal()
            pos = bisect_right(self.exact_dates_ord, d_ord) - 1
            if pos >= 0 and (d_ord - self.exact_dates_ord[pos]) <= MAX_EXACT_LOOKBACK_DAYS:
                raw_lot = self.exact_raw_lots[pos]
                eff_lot = max(1, round(raw_lot * self.cum_ca_factor(trade_date)))
                return eff_lot, SOURCE_EXACT_OPTIONS_CA_LOT

        if trade_date < SEBI_NOV_2015_CUTOFF:
            target_notional = SEBI_PRE_2015_11_NOTIONAL
        elif trade_date < SEBI_NOV_2024_CUTOFF:
            target_notional = SEBI_MID_NOTIONAL
        else:
            if self.current_fno_lot is not None and self.current_fno_lot > 0:
                return max(1, int(self.current_fno_lot)), SOURCE_SEBI_REGIME_FALLBACK
            target_notional = SEBI_POST_2024_11_NOTIONAL

        if adj_close > 0.0:
            return max(1, round(target_notional / adj_close)), SOURCE_SEBI_REGIME_FALLBACK
        return max(1, int(default_lot_size)), SOURCE_SEBI_REGIME_FALLBACK


class HistoricalFnoLotResolver:
    """Lazy, cached resolver aligning historical F&O contract lots with adjusted candles."""

    def __init__(
        self,
        *,
        exchange: str = "NSE",
        segment: str = "FNO",
        db_path: Path | None = None,
        options_lots_loader: Callable[[str], tuple[tuple[int, ...], tuple[int, ...]]] | None = None,
        ca_records_loader: Callable[[], Sequence[CorporateActionRecord]] | None = None,
        current_lots_loader: Callable[[], dict[str, int]] | None = None,
    ) -> None:
        self._exchange = exchange.strip().upper()
        self._segment = segment.strip().upper()
        self._db_path = db_path
        self._options_lots_loader = options_lots_loader
        self._ca_records_loader = ca_records_loader
        self._current_lots_loader = current_lots_loader

        self._ca_by_symbol: dict[str, list[CorporateActionRecord]] | None = None
        self._current_lots: dict[str, int] | None = None
        self._schedules: dict[str, SymbolLotSchedule] = {}

    def _ensure_metadata_loaded(self) -> None:
        if self._ca_by_symbol is None:
            records = (
                self._ca_records_loader()
                if self._ca_records_loader is not None
                else get_corporate_actions(db_path=self._db_path)
            )
            grouped: dict[str, list[CorporateActionRecord]] = {}
            for rec in records:
                grouped.setdefault(rec.symbol.strip().upper(), []).append(rec)
            self._ca_by_symbol = grouped

        if self._current_lots is None:
            if self._current_lots_loader is not None:
                self._current_lots = {
                    k.strip().upper(): int(v)
                    for k, v in self._current_lots_loader().items()
                    if int(v) > 0
                }
            else:
                raw_map = get_fno_lot_map(db_path=self._db_path)
                self._current_lots = {
                    sym.upper(): int(meta["lot_size"])
                    for sym, meta in raw_map.items()
                    if int(meta.get("lot_size") or 0) > 0
                }

    def build_symbol_lot_schedule(self, symbol: str) -> SymbolLotSchedule:
        """Build (or retrieve cached) CA-adjusted lot schedule for ``symbol``."""
        clean = symbol.strip().upper()
        cached = self._schedules.get(clean)
        if cached is not None:
            return cached

        self._ensure_metadata_loaded()
        assert self._ca_by_symbol is not None
        assert self._current_lots is not None

        if self._options_lots_loader is not None:
            dates_ord, raw_lots = self._options_lots_loader(clean)
        else:
            dates_ord, raw_lots = _read_near_month_options_lots(
                clean, exchange=self._exchange, segment=self._segment
            )

        ca_events = _deduplicate_ca_events(self._ca_by_symbol.get(clean, ()))
        current_lot = self._current_lots.get(clean)

        schedule = SymbolLotSchedule(
            symbol=clean,
            exact_dates_ord=dates_ord,
            exact_raw_lots=raw_lots,
            ca_events=ca_events,
            current_fno_lot=current_lot,
        )
        self._schedules[clean] = schedule
        return schedule

    def resolve_lot_on_date(
        self,
        symbol: str,
        trade_date: date,
        adj_close: float,
        default_lot_size: int = 1,
    ) -> tuple[int, str]:
        """Resolve ``(eff_lot_size, lot_source)`` for ``symbol`` on ``trade_date``."""
        schedule = self.build_symbol_lot_schedule(symbol)
        return schedule.resolve(trade_date, adj_close, default_lot_size=default_lot_size)

    def make_symbol_resolver(
        self,
        symbol: str,
        default_lot_size: int = 1,
    ) -> Callable[[date, float], tuple[int, str]]:
        """Return a bound ``(trade_date, adj_close) -> (lot_size, lot_source)`` callback."""
        schedule = self.build_symbol_lot_schedule(symbol)

        def _resolve(trade_date: date, adj_close: float) -> tuple[int, str]:
            return schedule.resolve(trade_date, adj_close, default_lot_size=default_lot_size)

        return _resolve
