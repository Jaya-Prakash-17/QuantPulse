"""Pillar 4 Orchestrator — Isolated Temp DB Server, API QA, Playwright QA & Report.

Spawns qa_server.py on 127.0.0.1:8017 against a copy of data/quantpulse.db in
E2E-TESTER/tmp/, tracks peak RSS RAM, runs run_api_qa.py + run_ui_qa.mjs, shuts
down cleanly, verifies live DB was untouched, and writes:
- E2E-TESTER/reports/04_UI_API_QA.md
- E2E-TESTER/exports/ui_api_qa_summary.json
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psutil

REPO_ROOT = Path(__file__).resolve().parents[2]
E2E_ROOT = REPO_ROOT / "E2E-TESTER"
TMP_DIR = E2E_ROOT / "tmp"
UI_QA_DIR = E2E_ROOT / "ui_qa"
EXPORTS_DIR = E2E_ROOT / "exports"
REPORTS_DIR = E2E_ROOT / "reports"

LIVE_DB = REPO_ROOT / "data" / "quantpulse.db"
TEMP_DB = TMP_DIR / "quantpulse_qa.db"
QA_PORT = 8017
QA_URL = f"http://127.0.0.1:{QA_PORT}"


def _tree_rss_mb(pid: int) -> float:
    try:
        proc = psutil.Process(pid)
        total = proc.memory_info().rss
        for child in proc.children(recursive=True):
            try:
                total += child.memory_info().rss
            except psutil.Error:
                pass
        return total / (1024 * 1024)
    except psutil.Error:
        return 0.0


def main() -> int:
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    live_size_before = LIVE_DB.stat().st_size if LIVE_DB.exists() else 0
    live_mtime_before = LIVE_DB.stat().st_mtime if LIVE_DB.exists() else 0.0
    if TEMP_DB.exists():
        TEMP_DB.unlink()
    for suf in ("-wal", "-shm"):
        p = Path(str(TEMP_DB) + suf)
        if p.exists():
            p.unlink()
    shutil.copy2(LIVE_DB, TEMP_DB)

    env = os.environ.copy()
    env["EXECUTION_MODE"] = "PAPER_ONLY"
    env["QP_QA_TEMP_DB"] = str(TEMP_DB)
    env["QP_QA_PORT"] = str(QA_PORT)
    env["QP_QA_URL"] = QA_URL

    print(f"[P4] Starting isolated QA server on {QA_URL} using temp DB copy...")
    srv = subprocess.Popen(
        [sys.executable, str(UI_QA_DIR / "qa_server.py")],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    peak_rss_mb = 0.0
    stop_mon = threading.Event()

    def _monitor() -> None:
        nonlocal peak_rss_mb
        while not stop_mon.is_set():
            rss = _tree_rss_mb(srv.pid)
            if rss > peak_rss_mb:
                peak_rss_mb = rss
            time.sleep(0.5)

    mon = threading.Thread(target=_monitor, daemon=True)
    mon.start()

    try:
        ready = False
        with httpx.Client(trust_env=False) as client:
            for _ in range(60):
                try:
                    r = client.get(f"{QA_URL}/api/v1/system/health", timeout=2.0)
                    if r.status_code == 200:
                        ready = True
                        break
                except Exception:
                    pass
                if srv.poll() is not None:
                    break
                time.sleep(0.5)
        if not ready:
            out, err = srv.communicate(timeout=5)
            print(f"[P4] Server failed to start! stdout={out[:500]} stderr={err[:1000]}")
            return 1

        print("[P4] Server healthy. Running API & Security QA...")
        api_proc = subprocess.run(
            [sys.executable, str(UI_QA_DIR / "run_api_qa.py")],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
        print(api_proc.stdout.strip())
        if api_proc.returncode != 0:
            print(f"[P4] API QA stderr: {api_proc.stderr[:500]}")

        print("[P4] Running Playwright UI/UX QA (1440x900 + 1024x768)...")
        ui_proc = subprocess.run(
            ["node", str(UI_QA_DIR / "run_ui_qa.mjs")],
            cwd=str(UI_QA_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
        print(ui_proc.stdout.strip())
        if ui_proc.returncode != 0:
            print(f"[P4] UI QA stderr: {ui_proc.stderr[:800]}")
    finally:
        stop_mon.set()
        mon.join(timeout=3)
        if srv.poll() is None:
            try:
                parent = psutil.Process(srv.pid)
                for ch in parent.children(recursive=True):
                    ch.terminate()
                parent.terminate()
                parent.wait(timeout=8)
            except Exception:
                srv.kill()

    live_size_after = LIVE_DB.stat().st_size if LIVE_DB.exists() else 0
    live_mtime_after = LIVE_DB.stat().st_mtime if LIVE_DB.exists() else 0.0
    live_db_untouched = (live_size_before == live_size_after) and (live_mtime_before == live_mtime_after)

    api_data: dict[str, Any] = json.loads((EXPORTS_DIR / "api_qa_results.json").read_text(encoding="utf-8")) if (EXPORTS_DIR / "api_qa_results.json").exists() else {}
    ui_data: dict[str, Any] = json.loads((EXPORTS_DIR / "ui_qa_results.json").read_text(encoding="utf-8")) if (EXPORTS_DIR / "ui_qa_results.json").exists() else {}

    sec_checks = api_data.get("security_checks", [])
    route_results = api_data.get("route_results", [])
    unauth_bypass = sum(1 for c in sec_checks if "Unauth" in c["check"] and not c["pass"])
    api_5xx = sum(1 for r in route_results if r.get("tested") and (r.get("status") or 0) >= 500)
    api_tested = sum(1 for r in route_results if r.get("tested"))
    api_ok = sum(1 for r in route_results if r.get("tested") and r.get("ok"))

    screen_checks = ui_data.get("screenChecks", [])
    flows = ui_data.get("flowResults", [])
    console_errs = ui_data.get("consoleErrors", [])
    page_errs = ui_data.get("pageErrors", [])
    failed_reqs = ui_data.get("failedRequests", [])
    overflow_cnt = sum(1 for s in screen_checks if s.get("horizontalOverflow"))
    empty_cnt = sum(1 for s in screen_checks if s.get("emptyRegression"))
    sahil_leaks = sum(int(s.get("sahilLeakCount", 0)) for s in screen_checks)
    shot_cnt = int(ui_data.get("screenshotCount", 0))

    summary = {
        "api_total": api_data.get("total_routes", 0),
        "api_tested": api_tested,
        "api_ok": api_ok,
        "api_5xx_count": api_5xx,
        "security_passed": sum(1 for c in sec_checks if c["pass"]),
        "security_total": len(sec_checks),
        "unauth_mutating_bypass_count": unauth_bypass,
        "screenshot_count": shot_cnt,
        "console_error_count": len(console_errs),
        "page_error_count": len(page_errs),
        "failed_request_count": len(failed_reqs),
        "overflow_pages_count": overflow_cnt,
        "empty_regression_count": empty_cnt,
        "sahil_branding_leak_count": sahil_leaks,
        "peak_rss_mb": round(peak_rss_mb, 1),
        "live_db_untouched": live_db_untouched,
    }
    (EXPORTS_DIR / "ui_api_qa_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    now_iso = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# Pillar 4 — Live UI/UX & API Operational QA Report",
        "",
        f"- **Generated:** `{now_iso}`",
        f"- **Isolated Server:** `{QA_URL}` (stopped cleanly after tests; live `data/quantpulse.db` untouched=`{live_db_untouched}`)",
        f"- **Peak Backend RSS:** `{peak_rss_mb:.1f} MB`",
        f"- **API Routes:** `{api_tested}` tested / `{api_data.get('total_routes', 0)}` registered (`ok={api_ok}`, `5xx={api_5xx}`)",
        f"- **Security Middleware Checks:** **`{summary['security_passed']}/{summary['security_total']}` PASS** (`unauth_bypass={unauth_bypass}`)",
        f"- **Playwright Screenshots Captured:** **`{shot_cnt}`** (`E2E-TESTER/ui_qa/screenshots/`)",
        f"- **Browser Health:** `console.error={len(console_errs)}` | `pageerror={len(page_errs)}` | `failed_req(>=400)={len(failed_reqs)}` | `overflow={overflow_cnt}` | `empty={empty_cnt}` | `Sahil leaks={sahil_leaks}`",
        "",
        "## 1. Security Middleware Enforcement",
        "",
        "| Check | Expected | Actual | Result |",
        "|---|---:|---:|---|",
    ]
    for c in sec_checks:
        lines.append(f"| {c['check']} | {c['expected']} | {c['actual']} | {'PASS' if c['pass'] else 'FAIL'} |")

    lines.extend(
        [
            "",
            "## 2. Registered `/api/*` Route Audit",
            "",
            "| Method | Path | Tested | HTTP | Valid JSON | p50 (ms) | p95 (ms) | Note |",
            "|---|---|---|---:|---|---:|---:|---|",
        ]
    )
    for r in route_results:
        lines.append(
            f"| `{r['method']}` | `{r['path']}` | {r['tested']} | {r['status'] if r['status'] is not None else '—'} "
            f"| {r['valid_json'] if r['valid_json'] is not None else '—'} "
            f"| {r['p50_ms'] if r['p50_ms'] is not None else '—'} "
            f"| {r['p95_ms'] if r['p95_ms'] is not None else '—'} | {r.get('note', '')} |"
        )

    lines.extend(
        [
            "",
            "## 3. Playwright Viewport Matrix (`1440×900` & `1024×768`)",
            "",
            "| Viewport | Screen | Bytes | Text Len | Overflow | Empty | `Sahil` Leaks | `PAPER` Pill | EOD Default | Canvases |",
            "|---|---|---:|---:|---|---|---:|---|---|---|",
        ]
    )
    for s in screen_checks:
        lines.append(
            f"| `{s['vpName']}` | `{s['screenId']}` | {s['screenshotBytes']:,} | {s['textLen']} "
            f"| {s['horizontalOverflow']} | {s['emptyRegression']} | {s['sahilLeakCount']} "
            f"| `{s['paperPill']}` | `{s['eodSourceDefault']}` | {s['nonZeroCanvases']}/{s['canvasCount']} |"
        )

    lines.extend(["", "## 4. Live Interactive Flows", "", "| Flow | Result | Detail | Screenshot |", "|---|---|---|---|"])
    for fl in flows:
        lines.append(f"| {fl['flow']} | {'PASS' if fl['pass'] else 'FAIL'} | {fl.get('detail', '')} | `{fl.get('screenshot', '—')}` |")

    lines.extend(["", "## 5. Console Errors, Page Errors & Failed Requests", ""])
    if not console_errs and not page_errs and not failed_reqs:
        lines.append("- None observed (`0` console errors, `0` page errors, `0` HTTP `>= 400` responses).")
    else:
        for e in console_errs[:20]:
            lines.append(f"- **CONSOLE ({e['vp']}):** `{e['text'][:180]}`")
        for e in page_errs[:20]:
            lines.append(f"- **PAGEERROR ({e['vp']}):** `{e['text'][:180]}`")
        for f in failed_reqs[:20]:
            lines.append(f"- **HTTP {f['status']} ({f['vp']}):** `{f['method']} {f['url']}`")

    out_md = REPORTS_DIR / "04_UI_API_QA.md"
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[P4] Wrote {out_md} ({len(lines)} lines) | Live DB untouched={live_db_untouched}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
