"""Automated API & Security QA across all registered /api/* routes (Pillar 4).

Targets isolated QA server (http://127.0.0.1:8017) backed by temp SQLite copy.
Outputs JSON results to E2E-TESTER/exports/api_qa_results.json.
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

BASE_URL = os.environ.get("QP_QA_URL", "http://127.0.0.1:8017")
OUT_JSON = REPO_ROOT / "E2E-TESTER" / "exports" / "api_qa_results.json"

# External-network or destructive/heavy endpoints we explicitly skip against live servers
EXTERNAL_SKIP = {
    "/api/v1/screener/backfill",
    "/api/v1/screener/sync-bhavcopy",
    "/api/v1/screener/sync-lot-sizes",
    "/api/v1/screener/sync-margins",
    "/api/v1/screener/sync-options-history",
    "/api/v1/screener/sync-options-snapshot",
    "/api/v1/system/groww/connect",
    "/api/v1/system/alerts/test",
    "/api/v1/system/credentials",
    "/api/v1/system/backup",
    "/api/v1/backtest/batch",
    "/api/v1/backtest/batch/start",
    "/api/v1/backtest/batch/export",
    "/api/v1/backtest/export",
    "/api/v1/paper/import-csv",
    "/api/v1/paper/simulate-eod",
    "/api/v1/paper/trades/bulk-delete",
    "/api/v1/paper/trades/manual",
    "/api/v1/risk/unlock-capa",
    "/api/v1/screener/watchlists",
    "/api/v1/system/settings",
}


def _discover_routes() -> list[tuple[str, str]]:
    from backend.app.main import create_app

    app = create_app(
        enable_lockfile=False,
        auto_connect_broker=False,
        reconcile_paper_on_startup=False,
    )
    out: list[tuple[str, str]] = []
    for r in app.routes:
        if not hasattr(r, "methods") or not r.path.startswith("/api/"):
            continue
        for m in sorted(r.methods or ()):
            if m in ("HEAD", "OPTIONS"):
                continue
            out.append((m, r.path))
    return sorted(set(out), key=lambda x: (x[1], x[0]))


def _fill_path(path: str) -> str:
    return (
        path.replace("{exchange}", "NSE")
        .replace("{segment}", "FNO")
        .replace("{interval}", "1D")
        .replace("{symbol}", "RELIANCE")
        .replace("{job_id}", "qa-nonexistent-job")
        .replace("{trade_id}", "999999")
    )


def _measure_get(client: httpx.Client, path: str, headers: dict[str, str], repeats: int = 3) -> dict[str, Any]:
    url = f"{BASE_URL}{path}"
    lats: list[float] = []
    last_status = 0
    valid_json = False
    err_note = ""
    for _ in range(repeats):
        t0 = time.perf_counter()
        try:
            resp = client.get(url, headers=headers, timeout=30.0)
            lats.append((time.perf_counter() - t0) * 1000.0)
            last_status = resp.status_code
            try:
                resp.json()
                valid_json = True
            except ValueError:
                valid_json = path.endswith("/export") or "text/csv" in resp.headers.get("content-type", "")
        except Exception as exc:
            lats.append((time.perf_counter() - t0) * 1000.0)
            err_note = str(exc)
            last_status = 0
    lats.sort()
    p50 = statistics.median(lats) if lats else 0.0
    p95 = lats[min(len(lats) - 1, int(round(0.95 * (len(lats) - 1))))] if lats else 0.0
    return {
        "status": last_status,
        "valid_json": valid_json,
        "p50_ms": round(p50, 1),
        "p95_ms": round(p95, 1),
        "note": err_note,
    }


def main() -> int:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    routes = _discover_routes()
    security_checks: list[dict[str, Any]] = []
    route_results: list[dict[str, Any]] = []

    with httpx.Client(trust_env=False) as client:
        # 1. Fetch session token (NEVER print token value)
        s_resp = client.get(f"{BASE_URL}/api/v1/system/session", timeout=10.0)
        assert s_resp.status_code == 200, f"Session endpoint failed: {s_resp.status_code}"
        token = str(s_resp.json()["csrf_token"])
        auth_headers = {"X-QuantPulse-Token": token}

        # 2. Security middleware enforcement checks
        sec_cases = [
            ("Unauth POST /api/v1/screener/scan", "POST", "/api/v1/screener/scan", {}, {"symbols": ["RELIANCE"]}, 403),
            ("Unauth PUT /api/v1/system/settings", "PUT", "/api/v1/system/settings", {}, {}, 403),
            ("Unauth DELETE /api/v1/paper/trades/1", "DELETE", "/api/v1/paper/trades/1", {}, None, 403),
            ("Bad Host header", "GET", "/api/v1/system/health", {"Host": "evil.example.com"}, None, 403),
            ("Bad Origin header", "GET", "/api/v1/system/health", {"Origin": "https://evil.example.com"}, None, 403),
            ("Cross-site Sec-Fetch-Site", "GET", "/api/v1/system/health", {"Sec-Fetch-Site": "cross-site"}, None, 403),
        ]
        for label, method, path, hdrs, body, exp in sec_cases:
            r = client.request(method, f"{BASE_URL}{path}", headers=hdrs, json=body, timeout=10.0)
            security_checks.append(
                {"check": label, "expected": exp, "actual": r.status_code, "pass": r.status_code == exp}
            )

        # 3. Safe round-trip POST/DELETE fixtures on isolated temp DB
        staged_trade_id: int | None = None

        for method, raw_path in routes:
            filled = _fill_path(raw_path)
            if method == "GET":
                m = _measure_get(client, filled, auth_headers, repeats=3)
                # 404 is expected for dummy nonexistent job_id
                ok = (m["status"] == 404) if "{job_id}" in raw_path else (200 <= m["status"] < 400)
                route_results.append(
                    {
                        "method": method,
                        "path": raw_path,
                        "tested": True,
                        "status": m["status"],
                        "ok": ok,
                        "valid_json": m["valid_json"],
                        "p50_ms": m["p50_ms"],
                        "p95_ms": m["p95_ms"],
                        "note": m["note"] or ("expected 404 for dummy id" if "{job_id}" in raw_path else ""),
                    }
                )
            elif raw_path in EXTERNAL_SKIP:
                route_results.append(
                    {
                        "method": method,
                        "path": raw_path,
                        "tested": False,
                        "status": None,
                        "ok": True,
                        "valid_json": None,
                        "p50_ms": None,
                        "p95_ms": None,
                        "note": "SKIPPED_EXTERNAL_OR_MUTATING",
                    }
                )
            else:
                t0 = time.perf_counter()
                resp_status = 0
                valid_j = False
                note = ""
                try:
                    if raw_path == "/api/v1/screener/scan":
                        r = client.post(
                            f"{BASE_URL}{raw_path}",
                            headers=auth_headers,
                            json={
                                "exchange": "NSE",
                                "segment": "FNO",
                                "strategy_key": "ALL_STRATEGIES",
                                "style_profile": "positional",
                                "symbols": ["RELIANCE", "TCS", "HDFCBANK", "INFY"],
                            },
                            timeout=60.0,
                        )
                    elif raw_path == "/api/v1/screener/evaluate":
                        r = client.post(
                            f"{BASE_URL}{raw_path}",
                            headers=auth_headers,
                            json={
                                "exchange": "NSE",
                                "segment": "FNO",
                                "symbol": "RELIANCE",
                                "strategy_key": "master_mtf_custom",
                                "style_profile": "positional",
                            },
                            timeout=60.0,
                        )
                    elif raw_path == "/api/v1/risk/size-preview":
                        r = client.post(
                            f"{BASE_URL}{raw_path}",
                            headers=auth_headers,
                            json={
                                "symbol": "RELIANCE",
                                "segment": "CASH",
                                "style_profile": "positional",
                                "direction": "LONG",
                                "entry_price": 1300.0,
                                "stop_loss": 1240.0,
                                "lot_size": 1,
                                "capital": 500000.0,
                            },
                            timeout=20.0,
                        )
                    elif raw_path == "/api/v1/backtest/run":
                        r = client.post(
                            f"{BASE_URL}{raw_path}",
                            headers=auth_headers,
                            json={
                                "exchange": "NSE",
                                "segment": "FNO",
                                "symbol": "RELIANCE",
                                "strategy_key": "sahil_5param",
                                "style_profile": "positional",
                                "initial_capital": 1000000.0,
                                "directions": ["LONG"],
                                "mc_runs": 1000,
                            },
                            timeout=60.0,
                        )
                    elif raw_path == "/api/v1/paper/stage":
                        r = client.post(
                            f"{BASE_URL}{raw_path}",
                            headers=auth_headers,
                            json={
                                "symbol": "RELIANCE",
                                "segment": "CASH",
                                "strategy_key": "sahil_5param",
                                "style_profile": "positional",
                                "direction": "LONG",
                                "order_type": "BUY_STOP",
                                "trigger_price": 1300.0,
                                "initial_sl": 1240.0,
                                "lot1_target": 1390.0,
                                "total_capital": 500000.0,
                            },
                            timeout=20.0,
                        )
                        if r.status_code == 200:
                            data = r.json()
                            staged_trade_id = int(data.get("id") or data.get("trade", {}).get("id") or 0) or None
                    elif raw_path == "/api/v1/paper/trades/{trade_id}" and method == "DELETE":
                        tid = staged_trade_id or 999999
                        r = client.delete(f"{BASE_URL}/api/v1/paper/trades/{tid}", headers=auth_headers, timeout=20.0)
                        note = f"deleted_id={tid}"
                    elif raw_path == "/api/v1/paper/trades/{trade_id}/close":
                        r = client.post(
                            f"{BASE_URL}/api/v1/paper/trades/999999/close",
                            headers=auth_headers,
                            json={"exit_price": 1310.0, "exit_reason": "MANUAL_EXIT"},
                            timeout=20.0,
                        )
                        note = "expected 404 for dummy id"
                    elif raw_path == "/api/v1/backtest/batch/cancel/{job_id}":
                        r = client.post(f"{BASE_URL}{filled}", headers=auth_headers, timeout=20.0)
                        note = "expected 404 for dummy id"
                    else:
                        route_results.append(
                            {
                                "method": method,
                                "path": raw_path,
                                "tested": False,
                                "status": None,
                                "ok": True,
                                "valid_json": None,
                                "p50_ms": None,
                                "p95_ms": None,
                                "note": "UNMAPPED_MUTATION",
                            }
                        )
                        continue
                    ms = (time.perf_counter() - t0) * 1000.0
                    resp_status = r.status_code
                    try:
                        r.json()
                        valid_j = True
                    except ValueError:
                        valid_j = False
                    ok = (resp_status == 404) if "expected 404" in note else (200 <= resp_status < 400)
                    route_results.append(
                        {
                            "method": method,
                            "path": raw_path,
                            "tested": True,
                            "status": resp_status,
                            "ok": ok,
                            "valid_json": valid_j,
                            "p50_ms": round(ms, 1),
                            "p95_ms": round(ms, 1),
                            "note": note,
                        }
                    )
                except Exception as exc:
                    ms = (time.perf_counter() - t0) * 1000.0
                    route_results.append(
                        {
                            "method": method,
                            "path": raw_path,
                            "tested": True,
                            "status": 0,
                            "ok": False,
                            "valid_json": False,
                            "p50_ms": round(ms, 1),
                            "p95_ms": round(ms, 1),
                            "note": str(exc),
                        }
                    )

    payload = {
        "base_url": BASE_URL,
        "total_routes": len(routes),
        "security_checks": security_checks,
        "route_results": route_results,
    }
    OUT_JSON.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    sec_pass = sum(1 for c in security_checks if c["pass"])
    api_5xx = sum(1 for r in route_results if r["tested"] and (r["status"] or 0) >= 500)
    api_fail = sum(1 for r in route_results if r["tested"] and not r["ok"])
    print(f"[API QA] Routes={len(routes)} | Sec={sec_pass}/{len(security_checks)} | Fail={api_fail} | 5xx={api_5xx}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
