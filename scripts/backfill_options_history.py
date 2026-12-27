"""CLI resumable backfill for compact historical NSE F&O options Parquet lake (V2.8).

Never modifies or re-downloads existing Cash/Futures 2020-2026 Parquet files.
Uses isolated ``FO_OPTIONS`` checkpoint inside ``data/bhavcopy_state.json``.

Usage:
  .\\.venv\\Scripts\\python.exe scripts\\backfill_options_history.py --days 365
  .\\.venv\\Scripts\\python.exe scripts\\backfill_options_history.py \\
    --start 2020-01-01 --end 2026-12-31
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.brokers.nse_bhavcopy_adapter import NSEBhavcopyClient  # noqa: E402


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backfill compact ATM+/-5 historical NSE F&O options Parquet lake."
    )
    parser.add_argument("--days", type=int, default=90, help="Days back from today (default: 90).")
    parser.add_argument("--start", type=str, default=None, help="ISO start date (YYYY-MM-DD).")
    parser.add_argument("--end", type=str, default=None, help="ISO end date (YYYY-MM-DD).")
    parser.add_argument(
        "--symbols",
        type=str,
        default=None,
        help="Optional comma-separated symbol subset (e.g. RELIANCE,TCS,NIFTY).",
    )
    parser.add_argument(
        "--strikes-each-side",
        type=int,
        default=5,
        help="Strikes kept on each side of ATM (default: 5).",
    )
    parser.add_argument("--delay", type=float, default=0.4, help="Delay between requests (sec).")
    return parser.parse_args()


def _on_progress(done: int, total: int, iso: str, rows_queued: int) -> None:
    pct = (done / max(1, total)) * 100.0
    print(f"\r[{done:>4}/{total}] {pct:5.1f}%  {iso}  rows={rows_queued:,}", end="", flush=True)


async def _main() -> int:
    args = _parse_args()
    end_dt = date.fromisoformat(args.end) if args.end else date.today()
    start_dt = (
        date.fromisoformat(args.start)
        if args.start
        else (end_dt - timedelta(days=max(1, args.days)))
    )
    sym_filter = (
        {s.strip().upper() for s in args.symbols.split(",") if s.strip()}
        if args.symbols
        else None
    )
    client = NSEBhavcopyClient(delay_sec=args.delay)
    res = await client.sync_options_history(
        start_date=start_dt,
        end_date=end_dt,
        symbols_filter=sym_filter,
        strikes_each_side=max(1, min(args.strikes_each_side, 15)),
        flush_every_days=20,
        progress_cb=_on_progress,
    )
    print()
    cov = res.get("coverage") or {}
    print(
        f"Done ({res['start_date']} -> {res['end_date']}): "
        f"attempted={res['dates_attempted']} skipped={res['dates_skipped_checkpoint']} "
        f"holidays={res['dates_holiday_or_404']} failed={res['dates_failed']} "
        f"rows_appended={res['rows_appended']}"
    )
    print(f"Coverage: {cov}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
