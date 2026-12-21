"""Resumable CLI for 5-year official NSE Bhavcopy EOD backfill (Legacy + UDiFF).

Usage (from repo root):
    .venv\\Scripts\\python.exe -m backend.scripts.backfill_nse_bhavcopy --years 5 --segment BOTH
    .venv\\Scripts\\python.exe -m backend.scripts.backfill_nse_bhavcopy \\
        --start 2024-07-01 --end 2024-07-31 --symbols RELIANCE,TCS,SBIN

Re-running the same command resumes cleanly from data/bhavcopy_state.json.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from datetime import date, timedelta
from typing import Literal

from backend.app.brokers.nse_bhavcopy_adapter import NSEBhavcopyClient


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download official NSE CM/FO Bhavcopy EOD archives into ZSTD Parquet."
    )
    parser.add_argument("--years", type=float, default=5.0, help="Lookback years (default: 5).")
    parser.add_argument("--start", type=str, default=None, help="Start date YYYY-MM-DD.")
    parser.add_argument("--end", type=str, default=None, help="End date YYYY-MM-DD.")
    parser.add_argument(
        "--segment",
        choices=("CM", "FO", "BOTH"),
        default="BOTH",
        help="Archive segment(s) to sync (default: BOTH).",
    )
    parser.add_argument(
        "--symbols",
        type=str,
        default=None,
        help="Optional comma-separated NSE symbol filter (e.g., RELIANCE,SBIN,NIFTY).",
    )
    parser.add_argument(
        "--delay-sec",
        type=float,
        default=0.6,
        help="Polite delay between requests in seconds (default: 0.6).",
    )
    parser.add_argument(
        "--no-htf-rebuild",
        action="store_true",
        help="Skip rebuilding 1W and 1M Parquet files after 1D ingestion.",
    )
    return parser.parse_args()


async def _main_async() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = _parse_args()

    end_dt = date.fromisoformat(args.end) if args.end else date.today()
    start_dt = (
        date.fromisoformat(args.start)
        if args.start
        else end_dt - timedelta(days=int(round(args.years * 365.25)))
    )
    segments: tuple[Literal["CM", "FO"], ...] = (
        ("CM", "FO") if args.segment == "BOTH" else (args.segment,)
    )
    symbols_filter = (
        {s.strip().upper() for s in args.symbols.split(",") if s.strip()}
        if args.symbols
        else None
    )

    client = NSEBhavcopyClient(delay_sec=args.delay_sec)
    report = await client.sync_date_range(
        start_date=start_dt,
        end_date=end_dt,
        segments=segments,
        symbols_filter=symbols_filter,
        rebuild_htf=not args.no_htf_rebuild,
    )
    print(
        f"Done ({start_dt} -> {end_dt}): "
        f"attempted={report.dates_attempted}, skipped_ckpt={report.dates_skipped_checkpoint}, "
        f"holidays_404={report.dates_holiday_or_404}, failed={report.dates_failed}, "
        f"cm_rows={report.rows_written_cm} ({len(report.symbols_touched_cm)} syms), "
        f"fo_rows={report.rows_written_fo} ({len(report.symbols_touched_fo)} syms)"
    )


if __name__ == "__main__":
    asyncio.run(_main_async())
