"""Broker-Consistent Backfill & DB Healing Swarm (`2020-01-01 -> present`).

Resumable, rate-limit-safe bounded worker pool (`max_workers=4`) that:
1. Snapshots SQLite (`sqlite3.backup`) before first run if `--backup` / default.
2. Populates SQLite `corporate_actions` via `yfinance.Ticker.splits` + CSV overrides.
3. Fetches split/bonus-adjusted OHLCV from Groww API (if connected) or `yfinance`
   (`auto_adjust=False`) cleanly from `2020-01-01 -> today` with zero double-adjustment.
4. Atomically swaps Parquet files for both `NSE/FNO` and `NSE/CASH` so F&O and Cash agree.

Usage (from repo root):
    .venv\\Scripts\\python.exe scripts/backfill_and_heal_db.py
    .venv\\Scripts\\python.exe scripts/backfill_and_heal_db.py --symbols RELIANCE,CANBK --force
"""

from __future__ import annotations

import argparse
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime
from pathlib import Path

# Ensure repo root is importable when invoked as `python scripts/backfill_and_heal_db.py`
_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.app.models.database import backup_sqlite_db  # noqa: E402
from backend.data.corporate_actions import (  # noqa: E402
    ensure_ledger_schema,
    record_sync_event,
    set_symbol_health,
    sync_corporate_actions_for_universe,
)
from backend.data.heal_engine import (  # noqa: E402
    GrowwHistoryFetcher,
    MarketDataHistoryFetcher,
    YFinanceHistoryFetcher,
    heal_single_symbol,
    load_completed_checkpoints,
    resolve_active_fno_universe,
    upsert_backfill_checkpoint,
)

logger = logging.getLogger("backfill_and_heal_db")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Resumable 2020-present F&O backfill + split/bonus DB healing swarm."
    )
    parser.add_argument("--start", type=str, default="2020-01-01", help="Start date YYYY-MM-DD.")
    parser.add_argument(
        "--end", type=str, default=None, help="End date YYYY-MM-DD (default: today)."
    )
    parser.add_argument(
        "--symbols",
        type=str,
        default=None,
        help="Optional comma-separated symbol subset (e.g., CANBK,RELIANCE,BAJFINANCE).",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=4,
        help="Bounded worker pool size (capped <= 4 for 8 GB RAM & rate limits).",
    )
    parser.add_argument(
        "--no-1h",
        action="store_true",
        help="Skip fetching 730-day 1H candles.",
    )
    parser.add_argument(
        "--no-groww",
        action="store_true",
        help="Skip Groww primary attempt and use yfinance fallback directly.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore COMPLETED checkpoints and re-heal all target symbols.",
    )
    parser.add_argument(
        "--skip-backup",
        action="store_true",
        help="Skip initial SQLite hot backup.",
    )
    return parser.parse_args()


def run_backfill_swarm(
    *,
    symbols: list[str],
    start_date: date,
    end_date: date,
    max_workers: int = 4,
    include_1h: bool = True,
    primary_fetcher: MarketDataHistoryFetcher | None = None,
    fallback_fetcher: MarketDataHistoryFetcher | None = None,
    force: bool = False,
    db_path: Path | None = None,
) -> dict[str, int]:
    """Execute bounded checkpointed worker pool to heal and backfill ``symbols``."""
    ensure_ledger_schema(db_path)

    completed = set() if force else load_completed_checkpoints(segment="FNO", db_path=db_path)
    pending = [s for s in symbols if s not in completed]
    logger.info(
        "Universe=%d symbols | Already completed=%d | Remaining=%d",
        len(symbols),
        len(completed),
        len(pending),
    )

    # Step 1: Populate corporate_actions ledger via bounded pool + overrides
    if pending:
        ca_stats = sync_corporate_actions_for_universe(
            pending,
            start_date=start_date,
            end_date=end_date,
            max_workers=min(max_workers, 4),
            db_path=db_path,
        )
        logger.info("Corporate actions synced: %s", ca_stats)

    fb = fallback_fetcher or YFinanceHistoryFetcher()
    ok_count = 0
    fail_count = 0
    workers = max(1, min(max_workers, 4))

    def _worker(sym: str) -> dict[str, object]:
        upsert_backfill_checkpoint(symbol=sym, status="IN_PROGRESS", db_path=db_path)
        res = heal_single_symbol(
            sym,
            start_date=start_date,
            end_date=end_date,
            primary_fetcher=primary_fetcher,
            fallback_fetcher=fb,
            segments=("FNO", "CASH"),
            include_1h=include_1h,
            db_path=db_path,
        )
        upsert_backfill_checkpoint(
            symbol=sym,
            status="COMPLETED",
            last_interval="1H" if include_1h and int(res["bars_1h"]) > 0 else "1M",
            provider_used=str(res["provider"]),
            bars_1d=int(res["bars_1d"]),
            bars_1h=int(res["bars_1h"]),
            last_error=None,
            db_path=db_path,
        )
        set_symbol_health(
            symbol=sym,
            status="HEALTHY",
            reason=f"Healed {res['first_bar']}..{res['last_bar']} ({res['bars_1d']} 1D bars)",
            provider_source=str(res["provider"]),
            last_bar_date=str(res["last_bar"]),
            db_path=db_path,
        )
        return res

    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {pool.submit(_worker, sym): sym for sym in pending}
        for idx, fut in enumerate(as_completed(future_map), start=1):
            sym = future_map[fut]
            try:
                res = fut.result()
                ok_count += 1
                if idx % 20 == 0 or idx == len(pending):
                    logger.info(
                        "[%d/%d] %s -> %s 1D=%s 1H=%s (%s..%s)",
                        idx,
                        len(pending),
                        sym,
                        res["provider"],
                        res["bars_1d"],
                        res["bars_1h"],
                        res["first_bar"],
                        res["last_bar"],
                    )
            except Exception as exc:
                fail_count += 1
                err_msg = str(exc)[:300]
                logger.warning("[%d/%d] FAILED %s: %s", idx, len(pending), sym, err_msg)
                upsert_backfill_checkpoint(
                    symbol=sym,
                    status="FAILED",
                    last_error=err_msg,
                    db_path=db_path,
                )
                set_symbol_health(
                    symbol=sym,
                    status="SYNC_ERROR",
                    reason=err_msg,
                    db_path=db_path,
                )

    record_sync_event(
        symbol="UNIVERSE",
        event_type="BACKFILL_COMPLETE",
        details={
            "succeeded": ok_count,
            "failed": fail_count,
            "skipped_checkpoint": len(symbols) - len(pending),
            "completed_at_utc": datetime.now(UTC).isoformat(),
        },
        db_path=db_path,
    )
    return {
        "total": len(symbols),
        "skipped_checkpoint": len(symbols) - len(pending),
        "succeeded": ok_count,
        "failed": fail_count,
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = _parse_args()

    if not args.skip_backup:
        try:
            snap = backup_sqlite_db()
            logger.info("Safety SQLite backup created: %s", snap)
        except FileNotFoundError:
            pass

    start_dt = date.fromisoformat(args.start)
    end_dt = date.fromisoformat(args.end) if args.end else date.today()
    symbols = (
        sorted({s.strip().upper() for s in args.symbols.split(",") if s.strip()})
        if args.symbols
        else resolve_active_fno_universe()
    )
    primary = None if args.no_groww else GrowwHistoryFetcher.try_create()

    summary = run_backfill_swarm(
        symbols=symbols,
        start_date=start_dt,
        end_date=end_dt,
        max_workers=args.max_workers,
        include_1h=not args.no_1h,
        primary_fetcher=primary,
        force=args.force,
    )
    print(f"BACKFILL SUMMARY: {summary}")
    if summary["failed"] > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
