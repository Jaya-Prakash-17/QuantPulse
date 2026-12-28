"""Automated DB Consistency, Price-Cliff & Golden Split Auditor.

Scans every F&O symbol's `1D` history (`2020-01-01 -> present`) with strict
DuckDB (`memory_limit='256MB'`, `threads=2`) & PyArrow discipline:
- Unexplained overnight cliffs (>25% open-vs-prev_close or close-vs-prev_close)
- Duplicate timestamps, NaNs, <=0 prices, OHLC invariant violations
- Pre/post corporate-action volume scaling checks
- Mandatory golden assertions:
  * CANBK smooth across 2024-05-15 (5:1 split)
  * RELIANCE smooth across 2024-10-28 (1:1 bonus)
  * BAJFINANCE smooth across 2025-06-16 (2:1 split)
  * BOSCHLTD checked around 2026-12-22 / 2026-12-23 (1:5 split + 3:1 bonus; flagged if unreflected)

Writes Markdown & JSON audit reports to `data/reports/db_consistency_audit.{md,json}`.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import psutil

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.app.core.config import REPO_ROOT, settings  # noqa: E402
from backend.app.storage.duckdb_client import DuckDBMode, duckdb_connection  # noqa: E402
from backend.app.storage.parquet_store import read_candles  # noqa: E402
from backend.app.storage.storage_guard import get_data_dir_size_bytes  # noqa: E402
from backend.data.corporate_actions import INDEX_YFINANCE_MAP, get_corporate_actions  # noqa: E402
from backend.data.heal_engine import resolve_active_fno_universe  # noqa: E402

logger = logging.getLogger("audit_db_consistency")

GOLDEN_SPLIT_CHECKS: tuple[dict[str, Any], ...] = (
    {
        "symbol": "BOSCHLTD",
        "ex_date": "2026-12-22",
        "description": "1:5 split + 3:1 bonus (2026-12-22 / 2026-12-23)",
        "allow_feed_lag": True,
    },
    {
        "symbol": "VEDL",
        "ex_date": "2026-04-30",
        "description": "1:1 demerger SPOS adjustment",
        "allow_feed_lag": False,
    },
    {
        "symbol": "TATAMOTORS",
        "ex_date": "2025-10-14",
        "description": "1:1 TMLCV demerger (NSE/FAOP/70615)",
        "allow_feed_lag": False,
    },
    {
        "symbol": "TMPV",
        "ex_date": "2025-10-14",
        "description": "1:1 TMLCV demerger (renamed ticker)",
        "allow_feed_lag": False,
    },
    {
        "symbol": "HDFCBANK",
        "ex_date": "2025-08-26",
        "description": "1:1 bonus issue (2x)",
        "allow_feed_lag": False,
    },
    {
        "symbol": "BAJFINANCE",
        "ex_date": "2025-06-16",
        "description": "2:1 split + 4:1 bonus (10x)",
        "allow_feed_lag": False,
    },
    {
        "symbol": "ITC",
        "ex_date": "2025-01-06",
        "description": "1:10 ITC Hotels demerger",
        "allow_feed_lag": False,
    },
    {
        "symbol": "RELIANCE",
        "ex_date": "2024-10-28",
        "description": "1:1 bonus issue (2x)",
        "allow_feed_lag": False,
    },
    {
        "symbol": "CANBK",
        "ex_date": "2024-05-15",
        "description": "5:1 stock split",
        "allow_feed_lag": False,
    },
    {
        "symbol": "RELIANCE",
        "ex_date": "2023-07-20",
        "description": "1:1 Jio Financial Services demerger",
        "allow_feed_lag": False,
    },
    {
        "symbol": "TATASTEEL",
        "ex_date": "2022-07-28",
        "description": "10:1 stock split",
        "allow_feed_lag": False,
    },
)


def _check_window_cliff(
    df: pd.DataFrame,
    target_date: str,
    window_days: int = 7,
    threshold: float = 0.25,
) -> dict[str, Any]:
    """Check whether price jumps > threshold around ``target_date``."""
    if df.empty:
        return {"status": "MISSING_DATA", "max_jump_pct": None, "bars_found": 0}

    work = df.sort_values("bar_open_time").reset_index(drop=True)
    dates = pd.to_datetime(work["bar_open_time"], utc=True).dt.date
    t_dt = date.fromisoformat(target_date)

    # Locate bars within +/- window_days of ex_date
    max_jump = 0.0
    max_jump_date = None
    bars_in_win = 0
    for i in range(1, len(work)):
        d_curr = dates.iloc[i]
        if abs((d_curr - t_dt).days) <= window_days:
            bars_in_win += 1
            prev_c = float(work["close"].iloc[i - 1])
            curr_o = float(work["open"].iloc[i])
            curr_c = float(work["close"].iloc[i])
            if prev_c > 0:
                jump = max(abs(curr_o - prev_c) / prev_c, abs(curr_c - prev_c) / prev_c)
                if jump > max_jump:
                    max_jump = jump
                    max_jump_date = d_curr.isoformat()

    latest_date = dates.iloc[-1].isoformat()
    if bars_in_win == 0:
        return {
            "status": "NO_BARS_IN_WINDOW",
            "max_jump_pct": None,
            "latest_db_date": latest_date,
        }
    return {
        "status": "FAIL_CLIFF" if max_jump > threshold else "PASS",
        "max_jump_pct": round(max_jump * 100.0, 2),
        "max_jump_date": max_jump_date,
        "latest_db_date": latest_date,
    }


def _audit_symbol_df(
    symbol: str,
    df_fno: pd.DataFrame,
    df_cash: pd.DataFrame,
    ca_records: list[Any],
    *,
    cliff_threshold: float = 0.25,
) -> dict[str, Any]:
    issues: list[str] = []
    cliffs: list[dict[str, Any]] = []

    if df_fno.empty:
        return {
            "symbol": symbol,
            "status": "MISSING",
            "bars": 0,
            "issues": ["MISSING_1D_PARQUET"],
            "cliffs": [],
            "volume_checks": [],
        }

    work = df_fno.sort_values("bar_open_time").reset_index(drop=True)
    dup_count = int(work["bar_open_time"].duplicated().sum())
    if dup_count > 0:
        issues.append(f"DUPLICATE_TIMESTAMPS:{dup_count}")

    nan_count = int(work[["open", "high", "low", "close"]].isna().sum().sum())
    if nan_count > 0:
        issues.append(f"NAN_OHLC:{nan_count}")

    nonpos = int(
        (
            (work["open"] <= 0)
            | (work["high"] <= 0)
            | (work["low"] <= 0)
            | (work["close"] <= 0)
        ).sum()
    )
    if nonpos > 0:
        issues.append(f"NON_POSITIVE_PRICE:{nonpos}")

    ohlc_bad = int(
        (
            (work["high"] < work[["open", "close"]].max(axis=1) - 1e-6)
            | (work["low"] > work[["open", "close"]].min(axis=1) + 1e-6)
        ).sum()
    )
    if ohlc_bad > 0:
        issues.append(f"OHLC_INVARIANT_VIOLATION:{ohlc_bad}")

    # FNO vs CASH close parity check
    if not df_cash.empty:
        latest_fno = float(work["close"].iloc[-1])
        latest_cash = float(df_cash.sort_values("bar_open_time")["close"].iloc[-1])
        if abs(latest_fno - latest_cash) > 1e-2:
            issues.append(f"FNO_CASH_MISMATCH:{latest_fno:.2f}!={latest_cash:.2f}")
    else:
        issues.append("MISSING_CASH_PARQUET")

    # Overnight cliffs (>25%)
    for i in range(1, len(work)):
        prev_c = float(work["close"].iloc[i - 1])
        curr_o = float(work["open"].iloc[i])
        curr_c = float(work["close"].iloc[i])
        if prev_c <= 0:
            continue
        open_gap = abs(curr_o - prev_c) / prev_c
        close_gap = abs(curr_c - prev_c) / prev_c
        if open_gap > cliff_threshold or close_gap > cliff_threshold:
            bar_dt = str(pd.Timestamp(work["bar_open_time"].iloc[i]).date())
            kind = (
                "OVERNIGHT_OPEN_CLIFF"
                if open_gap > cliff_threshold
                else "INTRADAY_CIRCUIT_OR_NEWS"
            )
            cliffs.append(
                {
                    "date": bar_dt,
                    "kind": kind,
                    "prev_close": round(prev_c, 2),
                    "open": round(curr_o, 2),
                    "close": round(curr_c, 2),
                    "open_gap_pct": round(open_gap * 100.0, 2),
                    "close_gap_pct": round(close_gap * 100.0, 2),
                }
            )

    if cliffs:
        issues.append(f"UNEXPLAINED_PRICE_CLIFFS:{len(cliffs)}")

    # Corporate-action ex-date volume scaling check (only equities)
    volume_checks: list[dict[str, Any]] = []
    if symbol not in INDEX_YFINANCE_MAP and ca_records:
        dates = pd.to_datetime(work["bar_open_time"], utc=True).dt.date
        vols = pd.to_numeric(work["volume"], errors="coerce")
        for ca in ca_records:
            pre_mask = (dates < ca.ex_date) & (dates >= ca.ex_date - pd.Timedelta(days=45))
            post_mask = (dates >= ca.ex_date) & (dates <= ca.ex_date + pd.Timedelta(days=45))
            pre_vols = vols[pre_mask].dropna()
            post_vols = vols[post_mask].dropna()
            if len(pre_vols) >= 5 and len(post_vols) >= 5:
                pre_med = float(pre_vols.median())
                post_med = float(post_vols.median())
                # If pre-split volume scaled up by factor, pre_med/post_med is typically ~0.2..5x
                # rather than tiny (< 0.15/factor) which signals raw unadjusted pre-split volume
                suspicious_unscaled = (
                    ca.factor >= 3.0
                    and post_med > 0
                    and (pre_med / post_med) < (0.15 / ca.factor)
                )
                if suspicious_unscaled:
                    issues.append(f"SUSPECT_UNSCALED_VOLUME_{ca.ex_date.isoformat()}")
                volume_checks.append(
                    {
                        "ex_date": ca.ex_date.isoformat(),
                        "factor": ca.factor,
                        "pre_median_vol": int(pre_med),
                        "post_median_vol": int(post_med),
                        "ok": not suspicious_unscaled,
                    }
                )

    return {
        "symbol": symbol,
        "status": "FAIL" if issues else "PASS",
        "bars": len(work),
        "first_date": str(pd.Timestamp(work["bar_open_time"].iloc[0]).date()),
        "last_date": str(pd.Timestamp(work["bar_open_time"].iloc[-1]).date()),
        "issues": issues,
        "cliffs": cliffs,
        "volume_checks": volume_checks,
    }


def _scan_lake_hygiene(
    *,
    cas_by_sym: dict[str, list[Any]],
    jump_threshold: float = 0.45,
) -> dict[str, Any]:
    """Scan all NSE/FNO & NSE/CASH 1D Parquets for NaN/<=0 OHLC and unhealed >45% gaps."""
    lake_root = REPO_ROOT / settings.storage.data_dir / "parquet" / "NSE"
    bad_ohlc: dict[str, list[dict[str, Any]]] = {"FNO": [], "CASH": []}
    unhealed_gaps: dict[str, list[dict[str, Any]]] = {"FNO": [], "CASH": []}

    for seg in ("FNO", "CASH"):
        seg_dir = lake_root / seg / "1D"
        if not seg_dir.is_dir():
            continue
        for pq in sorted(seg_dir.glob("*.parquet")):
            sym = pq.stem.upper()
            try:
                df = pd.read_parquet(
                    pq, columns=["bar_open_time", "open", "high", "low", "close"]
                )
            except Exception as exc:
                bad_ohlc[seg].append({"symbol": sym, "error": str(exc)})
                continue
            if df.empty:
                continue
            nan_c = int(df[["open", "high", "low", "close"]].isna().sum().sum())
            nonpos_c = int(
                (
                    (df["open"] <= 0)
                    | (df["high"] <= 0)
                    | (df["low"] <= 0)
                    | (df["close"] <= 0)
                ).sum()
            )
            if nan_c > 0 or nonpos_c > 0:
                bad_ohlc[seg].append(
                    {"symbol": sym, "nan_ohlc": nan_c, "nonpos_rows": nonpos_c}
                )
            if len(df) >= 2:
                w = df.sort_values("bar_open_time").reset_index(drop=True)
                prev_c = w["close"].shift(1)
                op = w["open"]
                valid = (prev_c > 0) & (op > 0)
                gap_pct = (op - prev_c).abs() / prev_c
                hits = w[valid & (gap_pct > jump_threshold)]
                if not hits.empty:
                    sym_cas = cas_by_sym.get(sym, [])
                    for idx, hr in hits.iterrows():
                        bar_dt = pd.Timestamp(hr["bar_open_time"]).date()
                        has_ca = any(abs((c.ex_date - bar_dt).days) <= 7 for c in sym_cas)
                        if not has_ca:
                            pc = float(prev_c.iloc[idx])
                            ov = float(op.iloc[idx])
                            unhealed_gaps[seg].append(
                                {
                                    "symbol": sym,
                                    "date": bar_dt.isoformat(),
                                    "prev_close": round(pc, 2),
                                    "open": round(ov, 2),
                                    "open_gap_pct": round((ov - pc) / pc * 100.0, 2),
                                }
                            )

    return {
        "fno_bad_ohlc": bad_ohlc["FNO"],
        "cash_bad_ohlc": bad_ohlc["CASH"],
        "fno_unhealed_jumps_gt45": unhealed_gaps["FNO"],
        "cash_unhealed_jumps_gt45_info_count": len(unhealed_gaps["CASH"]),
    }


def run_db_audit(
    *,
    symbols: list[str] | None = None,
    cliff_threshold: float = 0.25,
    db_path: Path | None = None,
    report_dir: Path | None = None,
) -> dict[str, Any]:
    """Audit all active F&O symbols + Golden Split assertions and write Markdown/JSON reports."""
    target_symbols = symbols or resolve_active_fno_universe(db_path=db_path)

    # Measure DuckDB memory limit strictly configured in live mode (<= 256 MB)
    duckdb_mem_limit = "unknown"
    with duckdb_connection(mode=DuckDBMode.LIVE) as conn:
        row = conn.execute(
            "SELECT current_setting('memory_limit')"
        ).fetchone()
        if row:
            duckdb_mem_limit = str(row[0])

    all_cas = get_corporate_actions(db_path=db_path)
    cas_by_sym: dict[str, list[Any]] = {}
    for rec in all_cas:
        cas_by_sym.setdefault(rec.symbol, []).append(rec)

    symbol_results: list[dict[str, Any]] = []
    symbol_frames: dict[str, pd.DataFrame] = {}

    for sym in target_symbols:
        df_fno = read_candles("NSE", "FNO", "1D", sym)
        df_cash = read_candles("NSE", "CASH", "1D", sym)
        symbol_frames[sym] = df_fno
        res = _audit_symbol_df(
            sym,
            df_fno,
            df_cash,
            cas_by_sym.get(sym, []),
            cliff_threshold=cliff_threshold,
        )
        symbol_results.append(res)

    golden_results: list[dict[str, Any]] = []
    for g in GOLDEN_SPLIT_CHECKS:
        sym = str(g["symbol"])
        df_g = symbol_frames.get(sym)
        if df_g is None or df_g.empty:
            df_g = read_candles("NSE", "FNO", "1D", sym)
        chk = _check_window_cliff(df_g, str(g["ex_date"]), threshold=cliff_threshold)
        target_ex = date.fromisoformat(str(g["ex_date"]))
        ca_hits = [
            c for c in cas_by_sym.get(sym, []) if abs((c.ex_date - target_ex).days) <= 7
        ]
        feed_lag = sym == "BOSCHLTD" and not ca_hits
        golden_results.append(
            {
                "symbol": sym,
                "ex_date": g["ex_date"],
                "description": g["description"],
                "ca_recorded_in_ledger": len(ca_hits) > 0,
                "feed_lag_flag": feed_lag,
                **chk,
            }
        )

    passed = sum(1 for r in symbol_results if r["status"] == "PASS")
    failed = [r for r in symbol_results if r["status"] != "PASS"]
    hygiene = _scan_lake_hygiene(cas_by_sym=cas_by_sym, jump_threshold=0.45)
    data_mb = round(get_data_dir_size_bytes() / (1024 * 1024), 2)
    rss_mb = round(psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024), 2)

    report = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "total_symbols": len(symbol_results),
        "passed_symbols": passed,
        "failed_symbols": len(failed),
        "pass_rate_pct": round(100.0 * passed / max(1, len(symbol_results)), 2),
        "corporate_actions_in_ledger": len(all_cas),
        "data_dir_mb": data_mb,
        "storage_cap_mb": round(settings.storage.data_storage_cap_gb * 1024, 1),
        "duckdb_memory_limit": duckdb_mem_limit,
        "auditor_process_rss_mb": rss_mb,
        "lake_hygiene": hygiene,
        "golden_assertions": golden_results,
        "failures": failed,
    }

    out_dir = report_dir or (REPO_ROOT / settings.storage.data_dir / "reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "db_consistency_audit.json"
    md_path = out_dir / "db_consistency_audit.md"

    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    md_lines = [
        "# QuantPulse DB Consistency Audit Report",
        "",
        f"- **Generated (UTC):** `{report['generated_at_utc']}`",
        f"- **Symbols Audited:** `{report['total_symbols']}` "
        f"(Passed: `{passed}`, Failed: `{len(failed)}`, Pass Rate: `{report['pass_rate_pct']}%`)",
        f"- **Corporate Actions in SQLite Ledger:** `{report['corporate_actions_in_ledger']}`",
        f"- **Total `data/` Footprint:** `{data_mb} MB` / `{report['storage_cap_mb']} MB` cap",
        f"- **DuckDB Limit / Process RSS:** `{duckdb_mem_limit}` / `{rss_mb} MB`",
        "",
        "## Golden Corporate-Action Continuity Assertions",
        "",
        "| Symbol | Ex-Date Target | Description | Ledger CA | Window Status | Max Jump % | Note |",
        "| :--- | :--- | :--- | :---: | :--- | :---: | :--- |",
    ]
    for g in golden_results:
        note = "FLAG: Feed lag on BOSCHLTD 2026-12-22/23" if g["feed_lag_flag"] else "OK"
        md_lines.append(
            f"| `{g['symbol']}` | `{g['ex_date']}` | {g['description']} | "
            f"{'YES' if g['ca_recorded_in_ledger'] else 'NO'} | `{g['status']}` | "
            f"`{g.get('max_jump_pct')}` | {note} |"
        )

    md_lines.extend(["", "## Detected Corporate Actions in SQLite Ledger", ""])
    if not all_cas:
        md_lines.append("- None recorded.")
    else:
        md_lines.append("| Symbol | Ex-Date | Type | Factor | Source | Applied |")
        md_lines.append("| :--- | :--- | :--- | :---: | :--- | :---: |")
        for ca in all_cas:
            md_lines.append(
                f"| `{ca.symbol}` | `{ca.ex_date.isoformat()}` | `{ca.action_type}` "
                f"| `{ca.factor}` | `{ca.source}` | {'YES' if ca.applied_to_db else 'NO'} |"
            )

    md_lines.extend(
        [
            "",
            "## Data Lake Hygiene Guard (V2.9.4)",
            "",
            f"- **`NSE/FNO/1D` `NaN/<=0` OHLC symbols:** `{len(hygiene['fno_bad_ohlc'])}`",
            f"- **`NSE/CASH/1D` `NaN/<=0` OHLC symbols:** `{len(hygiene['cash_bad_ohlc'])}`",
            "- **`NSE/FNO/1D` unhealed `>45%` overnight gaps (no CA):** "
            f"`{len(hygiene['fno_unhealed_jumps_gt45'])}`",
            "- **`NSE/CASH/1D` unhealed `>45%` overnight gaps (info, incl. non-F&O):** "
            f"`{hygiene['cash_unhealed_jumps_gt45_info_count']}`",
        ]
    )
    for item in hygiene["fno_bad_ohlc"]:
        md_lines.append(f"  - FNO BAD OHLC: `{item}`")
    for item in hygiene["cash_bad_ohlc"]:
        md_lines.append(f"  - CASH BAD OHLC: `{item}`")
    for item in hygiene["fno_unhealed_jumps_gt45"]:
        md_lines.append(f"  - FNO UNHEALED >45% GAP: `{item}`")

    md_lines.extend(["", "## Flagged Symbols / Remaining Anomalies", ""])
    if not failed:
        md_lines.append("- None — 0 unexplained cliffs or OHLC invariant violations.")
    else:
        for item in failed[:100]:
            issues_str = ", ".join(item["issues"])
            md_lines.append(
                f"- **`{item['symbol']}`** (`{item['status']}`): "
                f"{issues_str} | cliffs={item['cliffs'][:3]}"
            )

    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    logger.info("Audit written to %s and %s", md_path, json_path)
    return report


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Audit QuantPulse Parquet DB consistency.")
    parser.add_argument(
        "--symbols", type=str, default=None, help="Optional comma-separated symbols."
    )
    parser.add_argument(
        "--cliff-threshold", type=float, default=0.25, help="Overnight jump threshold."
    )
    return parser.parse_args()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = _parse_args()
    syms = (
        sorted({s.strip().upper() for s in args.symbols.split(",") if s.strip()})
        if args.symbols
        else None
    )
    rep = run_db_audit(symbols=syms, cliff_threshold=args.cliff_threshold)
    hyg = rep["lake_hygiene"]
    print(
        f"AUDIT COMPLETE: {rep['passed_symbols']}/{rep['total_symbols']} PASS "
        f"({rep['pass_rate_pct']}%) | data/={rep['data_dir_mb']} MB | "
        f"duckdb_limit={rep['duckdb_memory_limit']} | rss={rep['auditor_process_rss_mb']} MB"
    )
    print(
        f"  LAKE HYGIENE: FNO bad_ohlc={len(hyg['fno_bad_ohlc'])} | "
        f"CASH bad_ohlc={len(hyg['cash_bad_ohlc'])} | "
        f"FNO >45% unhealed_gaps={len(hyg['fno_unhealed_jumps_gt45'])} | "
        f"CASH >45% info={hyg['cash_unhealed_jumps_gt45_info_count']}"
    )
    for g in rep["golden_assertions"]:
        print(
            f"  GOLDEN {g['symbol']} ({g['ex_date']}): {g['status']} "
            f"max_jump={g.get('max_jump_pct')}% ledger={g['ca_recorded_in_ledger']} "
            f"lag={g['feed_lag_flag']}"
        )
    if (
        hyg["fno_bad_ohlc"]
        or hyg["cash_bad_ohlc"]
        or hyg["fno_unhealed_jumps_gt45"]
    ):
        sys.exit(1)
