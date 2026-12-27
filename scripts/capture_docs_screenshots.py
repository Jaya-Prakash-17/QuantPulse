"""Capture real 1440x900 documentation screenshots for QuantPulse V2.6.1.

Strictly local-only against http://127.0.0.1:8000 (EXECUTION_MODE=PAPER_ONLY).
Never fabricates mock data or prints secrets. Saves PNGs into assets/screenshots/.
"""

from __future__ import annotations

import contextlib
import json
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "assets" / "screenshots"
BASE_URL = "http://127.0.0.1:8000"


def _wait_for_health(timeout_s: float = 30.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout_s
    last_err = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"{BASE_URL}/api/v1/system/health", timeout=3) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    if data.get("execution_mode") != "PAPER_ONLY":
                        raise RuntimeError(
                            f"Refusing to capture: execution_mode={data.get('execution_mode')!r}"
                        )
                    return dict(data)
        except Exception as exc:
            last_err = str(exc)
            time.sleep(0.5)
    raise RuntimeError(f"QuantPulse backend did not become healthy at {BASE_URL}: {last_err}")


def _settle(page: Page, ms: int = 800) -> None:
    with contextlib.suppress(Exception):
        page.wait_for_load_state("networkidle", timeout=10000)
    page.wait_for_timeout(ms)


def _save(page: Page, filename: str, *, full_page: bool = False) -> Path:
    dest = OUT_DIR / filename
    page.screenshot(path=str(dest), full_page=full_page, animations="disabled")
    size_kb = dest.stat().st_size / 1024.0
    print(f"SAVED {filename}: {size_kb:.1f} KB")
    if size_kb < 20.0:
        raise RuntimeError(f"Screenshot {filename} looks unexpectedly empty ({size_kb:.1f} KB)")
    return dest


def main() -> int:
    only_set: set[str] | None = None
    if "--only" in sys.argv:
        idx = sys.argv.index("--only")
        if idx + 1 < len(sys.argv):
            only_set = {x.strip() for x in sys.argv[idx + 1].split(",") if x.strip()}

    def _want(tag: str) -> bool:
        return only_set is None or tag in only_set

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    health = _wait_for_health()
    print(
        f"HEALTH OK: execution_mode={health.get('execution_mode')} "
        f"rss_mb={health.get('process_rss_mb')} version={health.get('version')}"
    )

    with sync_playwright() as p:
        launch_err: Exception | None = None
        browser = None
        for ch in ("chrome", "msedge", None):
            try:
                browser = (
                    p.chromium.launch(headless=True, channel=ch)
                    if ch is not None
                    else p.chromium.launch(headless=True)
                )
                print(f"BROWSER OK: channel={ch or 'bundled'}")
                break
            except Exception as exc:
                launch_err = exc
        if browser is None:
            raise RuntimeError(f"Could not launch Chromium/Chrome/Edge: {launch_err}")
        context = browser.new_context(
            viewport={"width": 1440, "height": 900},
            color_scheme="dark",
            device_scale_factor=1,
        )
        page = context.new_page()

        # Pre-seed crisp V2.6 chart indicator defaults (EMA20/50/200, RSI 5 + MA14, ADX, Divs)
        page.add_init_script(
            """
            window.localStorage.setItem("quantpulse-fx-v2", JSON.stringify({
              ema20: true,
              ema50: true,
              ema200: true,
              sma20: false,
              bbMod: false,
              rsi: true,
              obv: false,
              adxDmi: true,
              atr: false,
              stoch: false,
              volume: true,
              fib: false,
              candlePatterns: true,
              rsiDivergence: true,
              emaFastPeriod: 20,
              emaSlowPeriod: 50,
              smaPeriod: 20,
              bbPeriod: 20,
              bbStd: 1.0,
              rsiPeriod: 5,
              rsiMaPeriod: 14,
              rsiUpperBand: 60,
              rsiLowerBand: 40,
              divRsiSource: "active",
              showRsiMa: true,
              showRsiBands: true,
              rsiShading: true,
              showHiddenDivergences: true,
              showPriceDivLines: false,
              adxPeriod: 14,
              atrPeriod: 5,
              indicatorStyles: {
                emaFast: { color: "#06B6D4", lineWidth: 2 },
                emaSlow: { color: "#F59E0B", lineWidth: 2 },
                ema200: { color: "#A855F7", lineWidth: 1 },
                sma: { color: "#E2E8F0", lineWidth: 1 },
                bb: { color: "#64748B", lineWidth: 1 },
                rsi: { color: "#A855F7", lineWidth: 2 },
                rsiMa: { color: "#EAB308", lineWidth: 1 },
                divBull: { color: "#22C55E", lineWidth: 2 },
                divBear: { color: "#EF4444", lineWidth: 2 },
                adx: { color: "#F59E0B", lineWidth: 2 },
                plusDi: { color: "#10B981", lineWidth: 1 },
                minusDi: { color: "#EF4444", lineWidth: 1 },
                atr: { color: "#06B6D4", lineWidth: 1 }
              }
            }));
            """
        )

        # 1. Screener (ALL_STRATEGIES real F&O scan)
        if _want("01"):
            page.goto(BASE_URL, wait_until="domcontentloaded")
            _settle(page, 1200)
            pos_btn = page.get_by_role("button", name="Positional", exact=True)
            if pos_btn.count() > 0:
                pos_btn.first.click()
                _settle(page, 300)
            strat_sel = page.get_by_test_id("scanner-strategy-select")
            strat_sel.wait_for(state="visible", timeout=10000)
            strat_sel.select_option("ALL_STRATEGIES")
            _settle(page, 400)
            scan_btn = page.get_by_test_id("run-scan-btn")
            scan_btn.click()
            page.wait_for_function(
                """() => {
                  const btn = document.querySelector('[data-testid="run-scan-btn"]');
                  return btn && !btn.disabled && /Scanned\\s+\\d+/i.test(document.body.innerText);
                }""",
                timeout=60000,
            )
            _settle(page, 1200)
            _save(page, "01_screener_all_strategies.png")

        # 2. Setup Advisor — Live Example #1 (HDFCBANK, sahil_5param, Positional, LONG, ₹20L)
        if _want("02"):
            page.goto(BASE_URL, wait_until="domcontentloaded") if only_set else None
            page.get_by_role("button", name="Setup Advisor", exact=True).click()
            _settle(page, 600)
            page.get_by_test_id("advisor-symbol-input").fill("HDFCBANK")
            page.get_by_test_id("advisor-seg-FNO").click()
            page.get_by_test_id("advisor-strategy-select").select_option("sahil_5param")
            page.get_by_test_id("advisor-style-positional").click()
            page.get_by_test_id("advisor-dir-LONG").click()
            page.get_by_test_id("advisor-capital-input").fill("2000000")
            page.get_by_test_id("advisor-evaluate-btn").click()
            page.get_by_test_id("advisor-verdict-banner").wait_for(state="visible", timeout=15000)
            _settle(page, 800)
            _save(page, "02_setup_advisor_live_example.png")

        # 9. Bonus: Setup Advisor — Example #2 (CUB, master_mtf_custom, Trap Avoided)
        if _want("09"):
            if only_set and not _want("02"):
                page.goto(BASE_URL, wait_until="domcontentloaded")
                page.get_by_role("button", name="Setup Advisor", exact=True).click()
                _settle(page, 600)
            page.get_by_test_id("advisor-symbol-input").fill("CUB")
            page.get_by_test_id("advisor-strategy-select").select_option("master_mtf_custom")
            page.get_by_test_id("advisor-capital-input").fill("1000000")
            page.get_by_test_id("advisor-evaluate-btn").click()
            page.get_by_test_id("advisor-verdict-banner").wait_for(state="visible", timeout=15000)
            _settle(page, 800)
            _save(page, "09_live_example_2_trap_avoided.png")

        # 3. Chart Inspector (3-Pane, RELIANCE 1D: Bull/Bear pills + RSI-MA + 40-60 band)
        if _want("03") or _want("04"):
            if only_set:
                page.goto(BASE_URL, wait_until="domcontentloaded")
                _settle(page, 600)
            page.get_by_role("button", name="Charts", exact=True).click()
            _settle(page, 800)
            sym_input = page.locator(
                'input[aria-label*="Symbol"], input[placeholder*="Symbol"]'
            ).first
            if sym_input.count() > 0:
                sym_input.fill("RELIANCE")
                sym_input.press("Enter")
                _settle(page, 1000)
            tf_1d = page.get_by_role("button", name="1D", exact=True)
            if tf_1d.count() > 0:
                tf_1d.first.click()
                _settle(page, 1500)
            page.get_by_test_id("chart-rsi-legend").wait_for(state="visible", timeout=15000)
            _settle(page, 1000)
            if _want("03"):
                _save(page, "03_chart_inspector_divergences.png")
            if _want("04"):
                page.get_by_test_id("legend-gear-rsi").click()
                page.get_by_test_id("indicator-popover-rsi").wait_for(state="visible", timeout=5000)
                _settle(page, 500)
                _save(page, "04_chart_inline_indicator_editor.png")
                page.keyboard.press("Escape")
                _settle(page, 300)

        # 5. Backtest Lab (real GFS Advance SL4 run on HAL — 6 trades + equity/drawdown + presets)
        if _want("05"):
            if only_set and not _want("01"):
                page.goto(BASE_URL, wait_until="domcontentloaded")
                _settle(page, 800)
            page.get_by_role("button", name="Backtest", exact=True).click()
            _settle(page, 800)
            preset_bar = page.get_by_test_id("backtest-presets-bar")
            preset_bar.wait_for(state="visible", timeout=10000)
            gfs_chip = preset_bar.get_by_role("button", name="GFS Advance SL4 (Q2/Q4)")
            if gfs_chip.count() > 0:
                gfs_chip.click()
                _settle(page, 400)
            else:
                page.get_by_test_id("backtest-strategy-select").select_option("gfs_advance")
                _settle(page, 400)
            # Switch to LONG-only matching audit benchmark
            short_cb = page.locator('label:has-text("SHORT") input[type="checkbox"]').first
            if short_cb.count() > 0 and short_cb.is_checked():
                short_cb.uncheck()
            bt_sym = page.get_by_label("Backtest Symbol")
            bt_sym.fill("HAL")
            run_bt = page.get_by_test_id("run-backtest-btn")
            run_bt.click()
            page.wait_for_function(
                """() => {
                  const b = document.querySelector('[data-testid="run-backtest-btn"]');
                  return b && !b.disabled && /\\b[1-9]\\d*\\s+trade/i.test(document.body.innerText);
                }""",
                timeout=60000,
            )
            _settle(page, 1400)
            _save(page, "05_backtest_lab_presets.png")

        # 6. Paper Book & 13-Tier Risk Matrix
        if _want("06"):
            if only_set:
                page.goto(BASE_URL, wait_until="domcontentloaded")
                _settle(page, 600)
            page.get_by_role("button", name="Paper Book", exact=True).click()
            _settle(page, 1000)
            _save(page, "06_paper_book_risk_matrix.png")

        # 7. Strategies Playbook (2020-2026 Audit Benchmarks)
        if _want("07"):
            if only_set:
                page.goto(BASE_URL, wait_until="domcontentloaded")
                _settle(page, 600)
            page.get_by_role("button", name="Strategies", exact=True).click()
            _settle(page, 1000)
            _save(page, "07_strategies_playbook.png")

        # 8. Data Lake Health (verify all password inputs are strictly empty!)
        if _want("08"):
            if only_set:
                page.goto(BASE_URL, wait_until="domcontentloaded")
                _settle(page, 600)
            page.get_by_role("button", name="Data Lake", exact=True).click()
            _settle(page, 1000)
            pw_vals = page.evaluate(
                """() => Array.from(document.querySelectorAll('input[type="password"]'))
                         .map(el => (el.value || '').length)"""
            )
            if any(v > 0 for v in pw_vals):
                raise RuntimeError("SECURITY ABORT: password input on Data Lake is non-empty!")
            _save(page, "08_data_lake_health.png")

        browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
