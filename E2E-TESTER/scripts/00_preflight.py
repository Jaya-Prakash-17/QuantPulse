"""Phase 0 — Mandatory Real-Data Pre-Flight Abort Gate.

Verifies branch state, workspace cleanliness outside E2E-TESTER/, real Parquet
Data Lake coverage (file counts, MB, min/max timestamps), RAM/disk budgets,
Python/Node/npm versions, and frontend bundle availability.

Aborts with non-zero exit code if any mandatory check fails.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import psutil
import pyarrow.parquet as pq

REPO_ROOT = Path(__file__).resolve().parents[2]
E2E_ROOT = REPO_ROOT / "E2E-TESTER"
REPORTS_DIR = E2E_ROOT / "reports"
DATA_DIR = REPO_ROOT / "data"


def _run_cmd(args: list[str], cwd: Path = REPO_ROOT) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        return proc.returncode, out if out else err
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def _scan_parquet_dir(folder: Path, ts_candidates: tuple[str, ...]) -> dict[str, Any]:
    if not folder.exists():
        return {
            "path": str(folder.relative_to(REPO_ROOT)),
            "exists": False,
            "file_count": 0,
            "total_mb": 0.0,
            "min_date": None,
            "max_date": None,
            "sample_errors": 0,
        }
    files = sorted(folder.glob("*.parquet"))
    total_bytes = sum(f.stat().st_size for f in files)
    min_dt: pd.Timestamp | None = None
    max_dt: pd.Timestamp | None = None
    sample_errors = 0

    for f in files:
        try:
            pf = pq.ParquetFile(f)
            schema_names = pf.schema_arrow.names
            col = next((c for c in ts_candidates if c in schema_names), None)
            if col is None:
                continue
            tbl = pf.read(columns=[col])
            s = pd.to_datetime(tbl.column(0).to_pandas(), errors="coerce", utc=True).dropna()
            if s.empty:
                continue
            cur_min = s.min()
            cur_max = s.max()
            if min_dt is None or cur_min < min_dt:
                min_dt = cur_min
            if max_dt is None or cur_max > max_dt:
                max_dt = cur_max
        except Exception:
            sample_errors += 1

    return {
        "path": str(folder.relative_to(REPO_ROOT)),
        "exists": True,
        "file_count": len(files),
        "total_mb": round(total_bytes / (1024 * 1024), 2),
        "min_date": min_dt.strftime("%Y-%m-%d") if min_dt is not None else None,
        "max_date": max_dt.strftime("%Y-%m-%d") if max_dt is not None else None,
        "sample_errors": sample_errors,
    }


def _discover_data_folders() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    ts_ohlcv = ("bar_open_time", "timestamp", "date", "trade_date")
    ts_opt = ("snapshot_date", "trade_date", "date", "bar_open_time")

    for ex in ("NSE", "BSE"):
        for seg in ("CASH", "FNO"):
            seg_dir = DATA_DIR / "parquet" / ex / seg
            if not seg_dir.exists():
                continue
            for tf_dir in sorted(p for p in seg_dir.iterdir() if p.is_dir()):
                rows.append(_scan_parquet_dir(tf_dir, ts_ohlcv))

    opt_fno_dir = DATA_DIR / "options" / "NSE" / "FNO"
    rows.append(_scan_parquet_dir(opt_fno_dir, ts_opt))
    return rows


def main() -> int:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []
    warnings: list[str] = []

    _, branch = _run_cmd(["git", "branch", "--show-current"])
    _, head_sha = _run_cmd(["git", "rev-parse", "HEAD"])
    _, git_status_raw = _run_cmd(["git", "status", "--porcelain"])

    modified_outside: list[str] = []
    untracked_outside: list[str] = []
    for line in git_status_raw.splitlines():
        if not line.strip():
            continue
        code = line[:2]
        path_str = line[3:].strip().replace("\\", "/")
        if path_str.startswith("E2E-TESTER/") or path_str == "E2E-TESTER":
            continue
        if code == "??":
            untracked_outside.append(line)
        else:
            modified_outside.append(line)

    if branch != "quant-tester":
        failures.append(f"Expected branch 'quant-tester', got '{branch}'.")
    if modified_outside:
        failures.append(f"Modified tracked files outside E2E-TESTER/: {modified_outside}")
    if untracked_outside:
        warnings.append(f"Pre-existing untracked files outside E2E-TESTER/: {untracked_outside}")

    data_rows = _discover_data_folders()
    row_by_path = {r["path"].replace("\\", "/"): r for r in data_rows}
    required_paths = [
        "data/parquet/NSE/CASH/1D",
        "data/parquet/NSE/FNO/1D",
        "data/options/NSE/FNO",
    ]
    for req in required_paths:
        info = row_by_path.get(req)
        if not info or not info["exists"] or info["file_count"] == 0:
            failures.append(f"Missing real Parquet data at required path: {req}")

    latest_opt = DATA_DIR / "options" / "latest_fno_options.parquet"
    latest_opt_mb = round(latest_opt.stat().st_size / (1024 * 1024), 2) if latest_opt.exists() else 0.0
    sqlite_db = DATA_DIR / "quantpulse.db"
    sqlite_mb = round(sqlite_db.stat().st_size / (1024 * 1024), 2) if sqlite_db.exists() else 0.0

    vm = psutil.virtual_memory()
    disk_repo = shutil.disk_usage(REPO_ROOT)
    disk_sys = shutil.disk_usage(Path.home())

    py_ver = sys.version.replace("\n", " ")
    node_rc, node_ver = _run_cmd(["node", "--version"])
    npm_cmd = shutil.which("npm.cmd") or shutil.which("npm") or "npm"
    npm_rc, npm_ver = _run_cmd([npm_cmd, "--version"])

    fe_pkg = REPO_ROOT / "frontend" / "package.json"
    fe_dist = REPO_ROOT / "frontend" / "dist" / "index.html"
    if not fe_pkg.exists():
        failures.append(f"Missing frontend/package.json at {fe_pkg}")

    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    status_label = "FAIL" if failures else "PASS"

    lines = [
        "# Phase 0 — Mandatory Real-Data Pre-Flight Report",
        "",
        f"- **Generated:** `{now_iso}`",
        f"- **Overall Gate:** **{status_label}**",
        f"- **Repo Root:** `{REPO_ROOT}`",
        f"- **Git Branch:** `{branch}`",
        f"- **Git HEAD:** `{head_sha}`",
        f"- **Modified Tracked Files Outside `E2E-TESTER/`:** `{len(modified_outside)}`",
        f"- **Untracked Files Outside `E2E-TESTER/`:** `{len(untracked_outside)}`",
        "",
        "## 1. Real Data Lake Coverage",
        "",
        "| Path | Exists | Files | Total MB | Min Date | Max Date | Read Errors |",
        "|---|---|---:|---:|---|---|---:|",
    ]
    for r in data_rows:
        lines.append(
            f"| `{r['path']}` | {r['exists']} | {r['file_count']} | {r['total_mb']:.2f} "
            f"| {r['min_date'] or 'N/A'} | {r['max_date'] or 'N/A'} | {r['sample_errors']} |"
        )
    lines.extend(
        [
            "",
            f"- `data/options/latest_fno_options.parquet`: exists=`{latest_opt.exists()}`, size=`{latest_opt_mb:.2f} MB`",
            f"- `data/quantpulse.db`: exists=`{sqlite_db.exists()}`, size=`{sqlite_mb:.2f} MB`",
            "",
            "## 2. Hardware & Toolchain",
            "",
            f"- **Total RAM:** `{vm.total / (1024**3):.2f} GB`",
            f"- **Available RAM:** `{vm.available / (1024**3):.2f} GB` ({vm.percent:.1f}% used)",
            f"- **Repo Drive Free Disk (`{REPO_ROOT.drive or REPO_ROOT}`):** `{disk_repo.free / (1024**3):.2f} GB`",
            f"- **Home Drive Free Disk (`{Path.home().drive or Path.home()}`):** `{disk_sys.free / (1024**3):.2f} GB`",
            f"- **Python:** `{py_ver}`",
            f"- **Node:** `{node_ver if node_rc == 0 else 'MISSING'}`",
            f"- **npm:** `{npm_ver if npm_rc == 0 else 'MISSING'}`",
            f"- **`frontend/package.json`:** exists=`{fe_pkg.exists()}`",
            f"- **`frontend/dist/index.html`:** exists=`{fe_dist.exists()}`",
            "",
            "## 3. Gate Failures & Warnings",
            "",
        ]
    )
    if failures:
        lines.extend(f"- **FAIL:** {f}" for f in failures)
    else:
        lines.append("- Failures: `0`")
    if warnings:
        lines.extend(f"- **WARN:** {w}" for w in warnings)
    else:
        lines.append("- Warnings: `0`")

    out_path = REPORTS_DIR / "00_PREFLIGHT.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
