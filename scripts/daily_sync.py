"""Self-Healing, Split-Adaptive Daily Sync Script.

Implements 3-layer corporate-action & data-integrity protection:
1. Layer 1 — 1-Bar Overlap Drift Detector (>2% retroactive shift vs stored close):
   Logs ratio & queries Ticker.splits -> SQLite `corporate_actions` -> atomic single-symbol
   full re-backfill (2020-01-01 -> today) for 1D/1W/1M/1H -> logs `AUTO_HEALED_SPLIT`.
2. Layer 2 — Overnight Cliff Canary (>25% open gap vs prev_db_close when overlap matched):
   Quarantines symbol as `SPLIT_SUSPECT` in SQLite `symbol_health` so Sahil MTF screener
   blocks false signals until upstream feed finishes adjusting.
3. Layer 3 — `--verify-symbol <SYM>` inspection helper showing last 5 bars + ledger rows.

Usage (from repo root):
    .venv\\Scripts\\python.exe scripts/daily_sync.py
    .venv\\Scripts\\python.exe scripts/daily_sync.py --verify-symbol RELIANCE
    .venv\\Scripts\\python.exe scripts/daily_sync.py --symbols CANBK,RELIANCE
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.app.risk.nse_margin import sync_official_nse_margins  # noqa: E402
from backend.app.storage.csv_importer import resample_1d_to_htf  # noqa: E402
from backend.app.storage.parquet_store import (  # noqa: E402
    append_candles,
    read_candles,
    write_candles,
)
from backend.data.corporate_actions import (  # noqa: E402
    CorporateActionRecord,
    classify_action_type,
    ensure_ledger_schema,
    fetch_yfinance_splits,
    get_corporate_actions,
    open_sqlite_conn,
    record_sync_event,
    set_symbol_health,
    upsert_corporate_actions,
)
from backend.data.fno_lots import sync_official_nse_lot_sizes  # noqa: E402
from backend.data.heal_engine import (  # noqa: E402
    GrowwHistoryFetcher,
    MarketDataHistoryFetcher,
    YFinanceHistoryFetcher,
    heal_single_symbol,
    resolve_active_fno_universe,
)

logger = logging.getLogger("daily_sync")

DRIFT_THRESHOLD = 0.02   # 2% overlap price change triggers full split auto-heal
CLIFF_THRESHOLD = 0.25   # 25% unadjusted overnight open jump triggers SPLIT_SUSPECT canary


def sync_single_symbol(
    symbol: str,
    *,
    fetcher: MarketDataHistoryFetcher | None = None,
    primary_fetcher: MarketDataHistoryFetcher | None = None,
    ticker_factory: Callable[[str], Any] | None = None,
    end_date: date | None = None,
    backfill_start_date: date = date(2020, 1, 1),
    overlap_calendar_days: int = 7,
    drift_threshold: float = DRIFT_THRESHOLD,
    cliff_threshold: float = CLIFF_THRESHOLD,
    include_1h: bool = True,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Synchronize one symbol cleanly with Layer-1 Drift Auto-Heal & Layer-2 Cliff Canary."""
    clean = symbol.strip().upper()
    target_end = end_date or date.today()
    fb = fetcher or YFinanceHistoryFetcher(ticker_factory=ticker_factory)

    def _pull(iv: str, s_dt: date, e_dt: date) -> tuple[pd.DataFrame, str]:
        if primary_fetcher is not None:
            try:
                p_df = primary_fetcher.fetch_history(
                    symbol=clean, interval=iv, start_date=s_dt, end_date=e_dt
                )
                if not p_df.empty:
                    return p_df, primary_fetcher.provider_name
            except Exception as exc:
                logger.debug("Primary failed for %s: %s", clean, exc)
        f_df = fb.fetch_history(symbol=clean, interval=iv, start_date=s_dt, end_date=e_dt)
        return f_df, fb.provider_name

    existing = read_candles("NSE", "FNO", "1D", clean)
    if existing.empty:
        heal_res = heal_single_symbol(
            clean,
            start_date=backfill_start_date,
            end_date=target_end,
            primary_fetcher=primary_fetcher,
            fallback_fetcher=fb,
            segments=("FNO", "CASH"),
            include_1h=include_1h,
            db_path=db_path,
        )
        set_symbol_health(
            symbol=clean,
            status="HEALTHY",
            reason="Initial full backfill",
            provider_source=str(heal_res["provider"]),
            last_bar_date=str(heal_res["last_bar"]),
            db_path=db_path,
        )
        return {"symbol": clean, "outcome": "BACKFILLED", **heal_res}

    existing = existing.sort_values("bar_open_time").reset_index(drop=True)
    db_dates = pd.to_datetime(existing["bar_open_time"], utc=True).dt.date
    last_db_date = db_dates.iloc[-1]
    prev_db_close = float(existing["close"].iloc[-1])

    fetch_start = last_db_date - timedelta(days=max(4, overlap_calendar_days))
    fresh_df, provider_used = _pull("1D", fetch_start, target_end)
    if fresh_df.empty:
        return {"symbol": clean, "outcome": "NO_NEW_DATA", "last_bar": last_db_date.isoformat()}

    fresh_df = fresh_df.sort_values("bar_open_time").reset_index(drop=True)
    fresh_dates = pd.to_datetime(fresh_df["bar_open_time"], utc=True).dt.date

    # Layer 1: Check overlap bars matching existing stored dates (especially last_db_date)
    db_close_map = {
        db_dates.iloc[i]: float(existing["close"].iloc[i])
        for i in range(max(0, len(existing) - 10), len(existing))
    }
    drift_info: dict[str, Any] | None = None
    for i in range(len(fresh_df)):
        f_dt = fresh_dates.iloc[i]
        if f_dt in db_close_map:
            old_c = db_close_map[f_dt]
            new_c = float(fresh_df["close"].iloc[i])
            if old_c > 0:
                pct_shift = abs(new_c - old_c) / old_c
                if pct_shift > drift_threshold:
                    drift_info = {
                        "overlap_date": f_dt.isoformat(),
                        "db_close": round(old_c, 4),
                        "provider_close": round(new_c, 4),
                        "pct_shift": round(pct_shift * 100.0, 2),
                        "inferred_ratio": round(old_c / new_c, 6) if new_c > 0 else 1.0,
                    }
                    break

    if drift_info is not None:
        splits = fetch_yfinance_splits(
            clean,
            start_date=backfill_start_date,
            end_date=target_end,
            ticker_factory=ticker_factory,
        )
        if not splits:
            # Feed reflected adjustment on history before .splits populated; log inferred event
            ratio_f = float(drift_info["inferred_ratio"])
            splits = [
                CorporateActionRecord(
                    symbol=clean,
                    ex_date=target_end,
                    action_type=classify_action_type(ratio_f),
                    factor=ratio_f,
                    source="OVERLAP_DRIFT_DETECTOR",
                    detected_at=datetime.now(UTC),
                    applied_to_db=False,
                )
            ]
        upsert_corporate_actions(splits, db_path=db_path)

        heal_res = heal_single_symbol(
            clean,
            start_date=backfill_start_date,
            end_date=target_end,
            primary_fetcher=primary_fetcher,
            fallback_fetcher=fb,
            segments=("FNO", "CASH"),
            include_1h=include_1h,
            db_path=db_path,
        )
        record_sync_event(
            symbol=clean,
            event_type="AUTO_HEALED_SPLIT",
            details={**drift_info, **heal_res},
            db_path=db_path,
        )
        set_symbol_health(
            symbol=clean,
            status="HEALED",
            reason=(
                f"Auto-healed {drift_info['pct_shift']}% overlap drift on "
                f"{drift_info['overlap_date']} (ratio {drift_info['inferred_ratio']}x)"
            ),
            provider_source=str(heal_res["provider"]),
            last_bar_date=str(heal_res["last_bar"]),
            db_path=db_path,
        )
        logger.warning("AUTO_HEALED_SPLIT %s: %s", clean, drift_info)
        return {"symbol": clean, "outcome": "AUTO_HEALED_SPLIT", **drift_info, **heal_res}

    # Layer 2: Overnight Cliff Canary (>25% jump when overlap hadn't adjusted yet)
    newer_mask = fresh_dates > last_db_date
    newer_bars = fresh_df[newer_mask].reset_index(drop=True)
    rolling_prev_close = prev_db_close
    for i in range(len(newer_bars)):
        bar_open = float(newer_bars["open"].iloc[i])
        bar_close = float(newer_bars["close"].iloc[i])
        bar_dt = pd.to_datetime(newer_bars["bar_open_time"].iloc[i], utc=True).date()
        if rolling_prev_close > 0:
            open_gap = abs(bar_open - rolling_prev_close) / rolling_prev_close
            close_gap = abs(bar_close - rolling_prev_close) / rolling_prev_close
            if open_gap > cliff_threshold or close_gap > cliff_threshold:
                details = {
                    "suspect_date": bar_dt.isoformat(),
                    "prev_db_close": round(rolling_prev_close, 2),
                    "new_open": round(bar_open, 2),
                    "new_close": round(bar_close, 2),
                    "open_gap_pct": round(open_gap * 100.0, 2),
                    "close_gap_pct": round(close_gap * 100.0, 2),
                }
                set_symbol_health(
                    symbol=clean,
                    status="CORP_ACTION_PENDING",
                    reason=(
                        f"Overnight cliff {details['open_gap_pct']}% on {bar_dt.isoformat()} "
                        "(excluded from MTF signals pending corporate-action adjustment)"
                    ),
                    provider_source=provider_used,
                    last_bar_date=last_db_date.isoformat(),
                    db_path=db_path,
                )
                record_sync_event(
                    symbol=clean,
                    event_type="CORP_ACTION_PENDING",
                    details=details,
                    db_path=db_path,
                )
                logger.error("CORP_ACTION_PENDING quarantined %s: %s", clean, details)
                return {"symbol": clean, "outcome": "CORP_ACTION_PENDING", **details}
        rolling_prev_close = bar_close

    # Normal incremental update (append + deterministic 1W/1M rebuild on both FNO & CASH)
    if not newer_bars.empty:
        df_1h = pd.DataFrame()
        if include_1h:
            df_1h, _ = _pull(
                "1H",
                max(last_db_date - timedelta(days=5), target_end - timedelta(days=720)),
                target_end,
            )
        for seg in ("FNO", "CASH"):
            append_candles(fresh_df, "NSE", seg, "1D", clean)
            merged_1d = read_candles("NSE", seg, "1D", clean)
            if not merged_1d.empty:
                w_df = resample_1d_to_htf(merged_1d, "1W")
                m_df = resample_1d_to_htf(merged_1d, "1M")
                if not w_df.empty:
                    write_candles(w_df, "NSE", seg, "1W", clean)
                if not m_df.empty:
                    write_candles(m_df, "NSE", seg, "1M", clean)
            if include_1h and not df_1h.empty:
                append_candles(df_1h, "NSE", seg, "1H", clean)

    latest_date = str(fresh_dates.iloc[-1].isoformat())
    set_symbol_health(
        symbol=clean,
        status="HEALTHY",
        reason=f"Synced through {latest_date}",
        provider_source=provider_used,
        last_bar_date=latest_date,
        db_path=db_path,
    )
    return {
        "symbol": clean,
        "outcome": "UPDATED" if not newer_bars.empty else "UP_TO_DATE",
        "new_bars": len(newer_bars),
        "last_bar": latest_date,
        "provider": provider_used,
    }


def run_daily_sync_batch(
    *,
    symbols: list[str] | None = None,
    max_workers: int = 4,
    include_1h: bool = True,
    primary_fetcher: MarketDataHistoryFetcher | None = None,
    fetcher: MarketDataHistoryFetcher | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Run incremental self-healing sync across target symbols (max 4 workers)."""
    ensure_ledger_schema(db_path)
    try:
        lot_sync = sync_official_nse_lot_sizes(db_path=db_path)
        logger.info("Synced official NSE F&O lot sizes: %s", lot_sync["symbols_synced"])
    except Exception as exc:
        logger.warning("Skipping NSE fo_mktlots.csv sync (offline/transient): %s", exc)
    try:
        margin_sync = sync_official_nse_margins(db_path=db_path)
        logger.info(
            "Synced official NSE Clearing margins: %s (%s)",
            margin_sync["symbols_synced"],
            margin_sync["fovolt_date"],
        )
    except Exception as exc:
        logger.warning("Skipping NSE Clearing margin sync (offline/transient): %s", exc)
    targets = symbols or resolve_active_fno_universe(db_path=db_path)
    workers = max(1, min(max_workers, 4))
    counts: dict[str, int] = {
        "UPDATED": 0,
        "UP_TO_DATE": 0,
        "BACKFILLED": 0,
        "AUTO_HEALED_SPLIT": 0,
        "CORP_ACTION_PENDING": 0,
        "SPLIT_SUSPECT": 0,
        "NO_NEW_DATA": 0,
        "ERRORS": 0,
    }

    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {
            pool.submit(
                sync_single_symbol,
                sym,
                fetcher=fetcher,
                primary_fetcher=primary_fetcher,
                include_1h=include_1h,
                db_path=db_path,
            ): sym
            for sym in targets
        }
        for fut in as_completed(future_map):
            sym = future_map[fut]
            try:
                res = fut.result()
                key = str(res["outcome"])
                counts[key] = counts.get(key, 0) + 1
            except Exception as exc:
                counts["ERRORS"] += 1
                logger.warning("Daily sync error for %s: %s", sym, exc)
                set_symbol_health(
                    symbol=sym,
                    status="SYNC_ERROR",
                    reason=str(exc)[:250],
                    db_path=db_path,
                )

    record_sync_event(
        symbol="UNIVERSE",
        event_type="DAILY_SYNC",
        details=counts,
        db_path=db_path,
    )
    return {"total": len(targets), **counts}


def verify_symbol_cli(symbol: str, *, db_path: Path | None = None) -> None:
    """Layer 3 helper: Print last 5 bars, FNO==CASH parity, health status, and corporate actions."""
    clean = symbol.strip().upper()
    df_fno = read_candles("NSE", "FNO", "1D", clean)
    df_cash = read_candles("NSE", "CASH", "1D", clean)
    print(f"\n=== VERIFY SYMBOL: {clean} ===")
    if df_fno.empty:
        print("NSE/FNO/1D: EMPTY")
    else:
        tail = df_fno.sort_values("bar_open_time").tail(5).copy()
        tail["date"] = pd.to_datetime(tail["bar_open_time"], utc=True).dt.strftime("%Y-%m-%d")
        print("Last 5 bars (NSE/FNO/1D):")
        cols = ["date", "open", "high", "low", "close", "volume", "source"]
        print(tail[cols].to_string(index=False))

    if not df_fno.empty and not df_cash.empty:
        c_fno = float(df_fno.sort_values("bar_open_time")["close"].iloc[-1])
        c_cash = float(df_cash.sort_values("bar_open_time")["close"].iloc[-1])
        parity = abs(c_fno - c_cash) < 0.01
        print(f"FNO/CASH Close Parity: FNO={c_fno:.2f} | CASH={c_cash:.2f} | match={parity}")

    ensure_ledger_schema(db_path)
    with open_sqlite_conn(db_path) as conn:
        h = conn.execute("SELECT * FROM symbol_health WHERE symbol = ?", (clean,)).fetchone()
        print("Symbol Health:", dict(h) if h else "NONE")
        cas = get_corporate_actions(symbol=clean, db_path=db_path)
        print(f"Corporate Actions ({len(cas)}):")
        for ca in cas[:10]:
            print(
                f"  {ca.ex_date} | {ca.action_type} | factor={ca.factor} "
                f"| src={ca.source} | applied={ca.applied_to_db}"
            )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Self-healing daily market-data sync.")
    parser.add_argument(
        "--verify-symbol", type=str, default=None, help="Inspect last 5 bars + CA ledger."
    )
    parser.add_argument(
        "--symbols", type=str, default=None, help="Optional comma-separated symbol list."
    )
    parser.add_argument("--max-workers", type=int, default=4, help="Bounded worker pool <= 4.")
    parser.add_argument("--no-1h", action="store_true", help="Skip 1H update.")
    parser.add_argument("--no-groww", action="store_true", help="Use yfinance directly.")
    return parser.parse_args()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = _parse_args()
    if args.verify_symbol:
        verify_symbol_cli(args.verify_symbol)
        sys.exit(0)

    syms = (
        sorted({s.strip().upper() for s in args.symbols.split(",") if s.strip()})
        if args.symbols
        else None
    )
    primary = None if args.no_groww else GrowwHistoryFetcher.try_create()
    summary = run_daily_sync_batch(
        symbols=syms,
        max_workers=args.max_workers,
        include_1h=not args.no_1h,
        primary_fetcher=primary,
    )
    print(f"DAILY SYNC SUMMARY: {summary}")
