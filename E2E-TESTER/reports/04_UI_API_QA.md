# Pillar 4 — Live UI/UX & API Operational QA Report

- **Generated:** `2026-12-30 18:19:54 UTC`
- **Isolated Server:** `http://127.0.0.1:8017` (stopped cleanly after tests; live `data/quantpulse.db` untouched=`True`)
- **Peak Backend RSS:** `570.8 MB`
- **API Routes:** `32` tested / `53` registered (`ok=31`, `5xx=0`)
- **Security Middleware Checks:** **`6/6` PASS** (`unauth_bypass=0`)
- **Playwright Screenshots Captured:** **`16`** (`E2E-TESTER/ui_qa/screenshots/`)
- **Browser Health:** `console.error=0` | `pageerror=0` | `failed_req(>=400)=0` | `overflow=0` | `empty=0` | `Sahil leaks=0`

## 1. Security Middleware Enforcement

| Check | Expected | Actual | Result |
|---|---:|---:|---|
| Unauth POST /api/v1/screener/scan | 403 | 403 | PASS |
| Unauth PUT /api/v1/system/settings | 403 | 403 | PASS |
| Unauth DELETE /api/v1/paper/trades/1 | 403 | 403 | PASS |
| Bad Host header | 403 | 403 | PASS |
| Bad Origin header | 403 | 403 | PASS |
| Cross-site Sec-Fetch-Site | 403 | 403 | PASS |

## 2. Registered `/api/*` Route Audit

| Method | Path | Tested | HTTP | Valid JSON | p50 (ms) | p95 (ms) | Note |
|---|---|---|---:|---|---:|---:|---|
| `GET` | `/api/catalog/indicators` | True | 200 | True | 1.3 | 1.4 |  |
| `GET` | `/api/catalog/strategies` | True | 200 | True | 1.2 | 1.6 |  |
| `GET` | `/api/docs` | True | 200 | False | 1.0 | 1.1 |  |
| `GET` | `/api/openapi.json` | True | 200 | True | 1.7 | 53.3 |  |
| `POST` | `/api/v1/backtest/batch` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/backtest/batch/cancel/{job_id}` | True | 404 | True | 1.0 | 1.0 | expected 404 for dummy id |
| `POST` | `/api/v1/backtest/batch/export` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/backtest/batch/start` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `GET` | `/api/v1/backtest/batch/status/{job_id}` | True | 404 | True | 0.8 | 1.0 | expected 404 for dummy id |
| `POST` | `/api/v1/backtest/export` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/backtest/run` | True | 200 | True | 2750.6 | 2750.6 |  |
| `GET` | `/api/v1/backtest/runs` | True | 200 | True | 7.1 | 9.6 |  |
| `GET` | `/api/v1/catalog/indicators` | True | 200 | True | 1.5 | 1.7 |  |
| `GET` | `/api/v1/catalog/strategies` | True | 200 | True | 1.4 | 1.4 |  |
| `GET` | `/api/v1/charts/{exchange}/{segment}/{interval}/{symbol}` | True | 200 | True | 25.7 | 30.4 |  |
| `GET` | `/api/v1/paper/export` | True | 200 | True | 46.5 | 69.6 |  |
| `POST` | `/api/v1/paper/import-csv` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/paper/simulate-eod` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/paper/stage` | True | 200 | True | 22.9 | 22.9 |  |
| `GET` | `/api/v1/paper/trades` | True | 200 | True | 3.1 | 4.3 |  |
| `POST` | `/api/v1/paper/trades/bulk-delete` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/paper/trades/manual` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `DELETE` | `/api/v1/paper/trades/{trade_id}` | True | 404 | True | 9.7 | 9.7 | deleted_id=999999 |
| `POST` | `/api/v1/paper/trades/{trade_id}/close` | True | 404 | True | 9.4 | 9.4 | expected 404 for dummy id |
| `POST` | `/api/v1/risk/size-preview` | True | 200 | True | 7.8 | 7.8 |  |
| `GET` | `/api/v1/risk/state` | True | 200 | True | 5.3 | 6.0 |  |
| `POST` | `/api/v1/risk/unlock-capa` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/screener/backfill` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/screener/evaluate` | True | 200 | True | 721.2 | 721.2 |  |
| `GET` | `/api/v1/screener/lot-sizes` | True | 200 | True | 6.6 | 7.7 |  |
| `GET` | `/api/v1/screener/lot-sizes/{symbol}` | True | 200 | True | 3.3 | 3.4 |  |
| `GET` | `/api/v1/screener/margins` | True | 200 | True | 7.6 | 8.2 |  |
| `GET` | `/api/v1/screener/margins/{symbol}` | True | 200 | True | 3.1 | 3.8 |  |
| `GET` | `/api/v1/screener/options-coverage` | True | 200 | True | 1.9 | 203.5 |  |
| `POST` | `/api/v1/screener/scan` | True | 200 | True | 482.5 | 482.5 |  |
| `GET` | `/api/v1/screener/signals` | True | 200 | True | 12.9 | 22.6 |  |
| `GET` | `/api/v1/screener/strategies` | True | 200 | True | 0.9 | 1.1 |  |
| `POST` | `/api/v1/screener/sync-bhavcopy` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/screener/sync-lot-sizes` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/screener/sync-margins` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/screener/sync-options-history` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/screener/sync-options-snapshot` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `GET` | `/api/v1/screener/universe` | True | 200 | True | 2.9 | 3.2 |  |
| `GET` | `/api/v1/screener/watchlists` | True | 200 | True | 2.3 | 3.2 |  |
| `POST` | `/api/v1/screener/watchlists` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/system/alerts/test` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/system/backup` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/system/credentials` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `POST` | `/api/v1/system/groww/connect` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |
| `GET` | `/api/v1/system/health` | True | 200 | True | 5.8 | 6.0 |  |
| `GET` | `/api/v1/system/session` | True | 200 | True | 0.8 | 0.9 |  |
| `GET` | `/api/v1/system/settings` | True | 200 | True | 0.8 | 0.8 |  |
| `PUT` | `/api/v1/system/settings` | False | — | — | — | — | SKIPPED_EXTERNAL_OR_MUTATING |

## 3. Playwright Viewport Matrix (`1440×900` & `1024×768`)

| Viewport | Screen | Bytes | Text Len | Overflow | Empty | `Sahil` Leaks | `PAPER` Pill | EOD Default | Canvases |
|---|---|---:|---:|---|---|---:|---|---|---|
| `desktop` | `screener` | 175,366 | 17963 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `NSE` | 0/0 |
| `desktop` | `advisor` | 58,275 | 807 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |
| `desktop` | `charts` | 218,688 | 2425 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 15/15 |
| `desktop` | `backtest` | 91,370 | 1209 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |
| `desktop` | `risk_journal` | 133,960 | 2249 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |
| `desktop` | `strategies` | 184,690 | 11399 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |
| `desktop` | `datalake` | 136,637 | 1907 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |
| `narrow` | `screener` | 120,223 | 17963 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `NSE` | 0/0 |
| `narrow` | `advisor` | 57,431 | 807 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |
| `narrow` | `charts` | 125,492 | 2425 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 15/15 |
| `narrow` | `backtest` | 79,675 | 1209 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |
| `narrow` | `risk_journal` | 91,725 | 2249 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |
| `narrow` | `strategies` | 136,021 | 11399 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |
| `narrow` | `datalake` | 95,192 | 1907 | False | False | 0 | `PAPER MODE • PAPER_ONLY` | `None` | 0/0 |

## 4. Live Interactive Flows

| Flow | Result | Detail | Screenshot |
|---|---|---|---|
| Setup Advisor Evaluate | PASS | Verdict rendered from real Parquet | `desktop_advisor_evaluated.png` |
| Backtest Lab Real 1D Run (RELIANCE) | PASS | Real backtest metrics & UI rendered | `desktop_backtest_result.png` |
| Charts Lightweight Charts Canvas | PASS | canvases=15, visible=6 | `—` |

## 5. Console Errors, Page Errors & Failed Requests

- None observed (`0` console errors, `0` page errors, `0` HTTP `>= 400` responses).

## 6. Manual Visual Screenshot Inspection Findings (All 7 Desktop & Narrow Screens)

- **Screener (`desktop_screener.png`, `narrow_screener.png`):** Table card clips `Entry` column on the right at `1440×900` (and clips columns past `Score` at `1024×768`) inside its `overflow-x-auto` wrapper due to the right Split Inspector panel width. `FINNIFTY` renders as row #1 in `Swing Core` while `NSE/FNO/1H/FINNIFTY.parquet` is absent, producing `"No historical candles in Parquet lake yet"`. Status strip shows `Feed: Live Groww` even while the `EOD MODE` banner states `"Live WebSocket disabled"`.
- **Setup Advisor (`desktop_advisor_evaluated.png`):** Real Bhavcopy options data rendered cleanly (`RELIANCE 25JAN 1230 CE`, `IVP 24%`, `2026-12-29`), though `1H` trigger bar is `2026-12-24` (5-day skew vs `2026-12-29` option chain) and the 1-OTM CE panel reported `"No 1-OTM CE contract available for RELIANCE"`.
- **Charts (`desktop_charts.png`):** All 15/15 Lightweight Charts canvases rendered cleanly with TradingView-style `Bull` / `Bear` / `H-Bull` / `H-Bear` divergence pills; minor label density near the right edge of the candle pane (`T2 TT`/`T1 BM` clustering).
- **Backtest Lab (`desktop_backtest_result.png`):** Rendered `RELIANCE 1H` (`SWING_CORE`, `Apr 1, 2026` STT `0.05`, `Rollover ON 0.55%`, `0 trades across 3445 bars`, `regime_gate_blocked (1415 bars)`).
- **Paper Book (`desktop_risk_journal.png`):** Sub-header displays `30-Loss Lock (157/30 closed losses)` from cumulative `risk_state` while the `CLOSED TRADES` KPI card displays `0` (confusing state/history mismatch). Also note: in API QA, `POST /api/v1/paper/stage` returned `200` and created isolated temp DB row `#16`, while our script checked `id` instead of `trade_id`, so `DELETE` hit `999999` (`404`).
- **Strategies (`desktop_strategies.png`):** Cleanly displays active primary MTF cards; raw internal key badge `sahil_5param` appears beside `MASTER 5-Param MTF` (backwards-compat identifier, not prose branding leak).
- **Data Lake (`desktop_datalake.png`):** `WebSocket & Quote Poller` displays green **`STREAMING`** badge even in offline `MOCK_MODE` (`Ticks Processed: 0`, `"Live WebSocket disabled"`). App RSS RAM bar shows `319.12 / 350 MB` (`~91%`) at idle.
