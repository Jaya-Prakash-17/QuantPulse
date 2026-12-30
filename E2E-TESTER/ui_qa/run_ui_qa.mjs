// Pillar 4 — Automated Playwright UI/UX & Interactive QA (Chromium).
// Strictly uses local E2E-TESTER/ui_qa/node_modules/playwright.
// Captures 1440x900 desktop & 1024x768 narrow screenshots across all 7 screens
// plus live interactive flows (Screener, Setup Advisor, Backtest Lab, Charts).

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const BASE_URL = process.env.QP_QA_URL || "http://127.0.0.1:8017";
const OUT_DIR = path.resolve(__dirname, "..", "exports");
const SHOTS_DIR = path.resolve(__dirname, "screenshots");

const SCREENS = [
  { id: "screener", label: "Screener" },
  { id: "advisor", label: "Setup Advisor" },
  { id: "charts", label: "Charts" },
  { id: "backtest", label: "Backtest" },
  { id: "risk_journal", label: "Paper Book" },
  { id: "strategies", label: "Strategies" },
  { id: "datalake", label: "Data Lake" },
];

const VIEWPORTS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "narrow", width: 1024, height: 768 },
];

async function waitStable(page, ms = 1200) {
  await page.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {});
  await page.waitForTimeout(ms);
}

async function inspectPage(page, screenId, vpName) {
  return page.evaluate(({ screenId, vpName }) => {
    const bodyText = (document.body.innerText || "").trim();
    const overflow = document.documentElement.scrollWidth > window.innerWidth + 1;
    const sahilMatches = bodyText.match(/\bsahil\b/gi) || [];
    const canvases = Array.from(document.querySelectorAll("canvas")).map((c) => {
      const r = c.getBoundingClientRect();
      return { w: Math.round(r.width), h: Math.round(r.height) };
    });
    const paperPill = document.querySelector('[data-testid="paper-mode-pill"]')?.textContent?.trim() || "";
    const eodSelect = document.querySelector('[data-testid="eod-source-select"]')?.value || null;
    return {
      screenId,
      vpName,
      textLen: bodyText.length,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
      horizontalOverflow: overflow,
      emptyRegression: bodyText.length < 50,
      sahilLeakCount: sahilMatches.length,
      paperPill,
      eodSourceDefault: eodSelect,
      canvasCount: canvases.length,
      nonZeroCanvases: canvases.filter((c) => c.w > 20 && c.h > 20).length,
    };
  }, { screenId, vpName });
}

(async () => {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  fs.mkdirSync(SHOTS_DIR, { recursive: true });

  const consoleErrors = [];
  const pageErrors = [];
  const failedRequests = [];
  const screenChecks = [];
  const flowResults = [];

  const browser = await chromium.launch({ headless: true });
  try {
    for (const vp of VIEWPORTS) {
      const context = await browser.newContext({
        viewport: { width: vp.width, height: vp.height },
      });
      const page = await context.newPage();

      page.on("console", (msg) => {
        if (msg.type() === "error") {
          consoleErrors.push({ vp: vp.name, url: page.url(), text: msg.text() });
        }
      });
      page.on("pageerror", (err) => {
        pageErrors.push({ vp: vp.name, url: page.url(), text: String(err) });
      });
      page.on("response", (resp) => {
        if (resp.status() >= 400) {
          failedRequests.push({
            vp: vp.name,
            status: resp.status(),
            method: resp.request().method(),
            url: resp.url(),
          });
        }
      });

      await page.goto(BASE_URL, { waitUntil: "domcontentloaded", timeout: 30000 });
      await waitStable(page, 1800);

      for (const sc of SCREENS) {
        const navBtn = page.getByRole("button", { name: sc.label, exact: true });
        await navBtn.click();
        await waitStable(page, 1300);

        const shotPath = path.join(SHOTS_DIR, `${vp.name}_${sc.id}.png`);
        await page.screenshot({ path: shotPath, fullPage: false });
        const stats = await inspectPage(page, sc.id, vp.name);
        stats.screenshot = path.basename(shotPath);
        stats.screenshotBytes = fs.statSync(shotPath).size;
        screenChecks.push(stats);
      }

      // Live interactive flows on Desktop viewport
      if (vp.name === "desktop") {
        // Flow 1: Setup Advisor evaluation on real data
        try {
          await page.getByRole("button", { name: "Setup Advisor", exact: true }).click();
          await waitStable(page, 800);
          const evalBtn = page.locator('[data-testid="advisor-evaluate-btn"]');
          await evalBtn.click({ timeout: 10000 });
          await page.waitForTimeout(4500);
          await waitStable(page, 800);
          const shot = path.join(SHOTS_DIR, "desktop_advisor_evaluated.png");
          await page.screenshot({ path: shot, fullPage: false });
          const txt = await page.evaluate(() => (document.body.innerText || "").trim());
          const hasVerdict = /(ENTER|WAIT|WATCHLIST|IGNORE|AVOID)/i.test(txt);
          flowResults.push({
            flow: "Setup Advisor Evaluate",
            pass: hasVerdict,
            detail: hasVerdict ? "Verdict rendered from real Parquet" : "No verdict keyword detected",
            screenshot: path.basename(shot),
          });
        } catch (err) {
          flowResults.push({ flow: "Setup Advisor Evaluate", pass: false, detail: String(err) });
        }

        // Flow 2: Backtest Lab real 1D run & results rendering
        try {
          await page.getByRole("button", { name: "Backtest", exact: true }).click();
          await waitStable(page, 800);
          const symInput = page.locator('[data-testid="backtest-symbol-input"]');
          await symInput.fill("RELIANCE");
          const runBtn = page.locator('[data-testid="run-backtest-btn"]');
          await runBtn.click({ timeout: 10000 });
          await page.waitForTimeout(7000);
          await waitStable(page, 1000);
          const shot = path.join(SHOTS_DIR, "desktop_backtest_result.png");
          await page.screenshot({ path: shot, fullPage: false });
          const txt = await page.evaluate(() => (document.body.innerText || "").trim());
          const hasMetrics = /(Net Profit|Profit Factor|Total Trades|List of Trades)/i.test(txt);
          flowResults.push({
            flow: "Backtest Lab Real 1D Run (RELIANCE)",
            pass: hasMetrics,
            detail: hasMetrics ? "Real backtest metrics & UI rendered" : "Expected result labels not visible",
            screenshot: path.basename(shot),
          });
        } catch (err) {
          flowResults.push({ flow: "Backtest Lab Real 1D Run (RELIANCE)", pass: false, detail: String(err) });
        }

        // Flow 3: Verify Charts canvas rendered non-zero
        try {
          await page.getByRole("button", { name: "Charts", exact: true }).click();
          await waitStable(page, 1500);
          const cInfo = await page.evaluate(() => {
            const arr = Array.from(document.querySelectorAll("canvas")).map((c) => {
              const r = c.getBoundingClientRect();
              return { w: Math.round(r.width), h: Math.round(r.height) };
            });
            return { total: arr.length, visible: arr.filter((c) => c.w > 100 && c.h > 80).length };
          });
          flowResults.push({
            flow: "Charts Lightweight Charts Canvas",
            pass: cInfo.visible > 0,
            detail: `canvases=${cInfo.total}, visible=${cInfo.visible}`,
          });
        } catch (err) {
          flowResults.push({ flow: "Charts Lightweight Charts Canvas", pass: false, detail: String(err) });
        }
      }

      await context.close();
    }
  } finally {
    await browser.close();
  }

  const shots = fs.readdirSync(SHOTS_DIR).filter((f) => f.endsWith(".png"));
  const result = {
    baseUrl: BASE_URL,
    screenshotCount: shots.length,
    screenshots: shots.sort(),
    screenChecks,
    flowResults,
    consoleErrors,
    pageErrors,
    failedRequests,
  };
  const outPath = path.join(OUT_DIR, "ui_qa_results.json");
  fs.writeFileSync(outPath, JSON.stringify(result, null, 2), "utf-8");
  console.log(
    `[UI QA] Screenshots=${shots.length} | ConsoleErr=${consoleErrors.length} | PageErr=${pageErrors.length} | FailedReq=${failedRequests.length}`
  );
})().catch((err) => {
  console.error("[UI QA] FATAL:", err);
  process.exit(1);
});
