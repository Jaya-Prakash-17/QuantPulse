# QuantPulse Visual User Guide & Live Walkthroughs (`v2.6.1`)

> **Safety First (`PAPER_ONLY` Hard Lock):** QuantPulse never places real-money broker orders in V1. Every order ticket, fill, and P&L curve in this guide uses **simulated paper execution** against **real historical NSE F&O Parquet data** (`as of 2026-12-24`, zero mock prices).

This guide walks a brand-new user through every QuantPulse screen, explains how to read every badge, indicator, and **RSI divergence callout**, and dissects **two real live NSE F&O setups** from the exact same scan—one actionable setup and one classic trap that QuantPulse blocks.

---

## 1. Quick Orientation — The 5-Minute Daily Workflow

Run this five-step routine once each trading evening (after NSE EOD Bhavcopy publication) or before market open:

```text
1. Data Lake (Sync EOD)
      └─ Ensure Parquet candles, F&O lot sizes, and SPAN+ELM margins are current.
2. Screener (ALL-Strategies)
      └─ Scan all 224 active F&O symbols in ~10s against 2020–2026 audit-winning presets.
3. Setup Advisor (Verify Checklist)
      └─ Click any row (or type a symbol) to verify rule-by-rule PASS / WAIT / FAIL + sizing.
4. Charts (Inspect Divergences & Structure)
      └─ Confirm EMA trend stack, ADX/+DI/-DI, RSI(5) band, candle trigger, and Bull/Bear pills.
5. Paper Book (Size & Stage)
      └─ Stage a 2-Lot paper stop order with 13-Tier Risk Matrix sizing and watch the Circuit Breaker.
```

**Keyboard Shortcuts (Safe `UI-004`):** `Ctrl+K` Search F&O · `Alt+C` Quick Risk Calculator · `/` Focus Filter · `1–5` Switch Style (`Trend` / `Positional` / `Swing` / `Intraday` / `Scalp`) · `↑`/`↓` Step Symbols · `Esc` Return / Close Popover.

---

## 2. Screen-by-Screen Visual Tour (All 7 Screens)

### 2.1 Screener (`ALL-Strategies` Single-Pass F&O Scan)
![QuantPulse Screener ALL-Strategies Mode](../assets/screenshots/01_screener_all_strategies.png)

- **What it does:** Scans the entire active NSE F&O universe (`224` symbols in this run) against **each strategy's 2020–2026 audit-winning default preset** in a single parallel pass—here finishing in **`10.0s`** and returning **`140` ranked rows**.
- **Look here first:**
  1. **NIFTY Regime Pill:** `NIFTY: DRIFT (>50/200, <20)` warns that NIFTY (`25,280.40`) is above `EMA(50)` (`25,010.62`) and `EMA(200)` (`24,390.16`), yet below `EMA(20)` (`25,558.63`)—so strict expansion strategies pause while `ema_50_200` strategies remain active.
  2. **Timing & Row Filter Pills:** `All Ranked (140)`, `Signals Only`, `F&O + Cash (Score 3)`, `Cash Only`, and `Aligned RSI Div Only`.
  3. **Confluence Pills (`3x`):** Symbols like `APOLLOHOSP` and `BSE` matched **3 independent strategies** simultaneously (`MASTER 5-Param MTF`, `GFS Advance`, `GFS Standard`).
  4. **Split-View Mini Chart:** Right pane previews the highlighted row with `Trigger Date`, `Next Open`, inline editable `EMA/SMA/BB` legend chips, and a quick-stage `Paper Trade Ticket`.

---

### 2.2 Setup Advisor (Rule-by-Rule Trade Checklist)
![QuantPulse Setup Advisor — HDFCBANK Live Example](../assets/screenshots/02_setup_advisor_live_example.png)

- **What it does:** Evaluates any single symbol (`F&O` or `CASH`) across any of the 8 strategies and outputs a deterministic 4-state verdict: **`ENTER / CONFIRMED`**, **`WAIT FOR CONFIRMATION`**, **`ADD TO WATCHLIST`**, or **`IGNORE / AVOID`**.
- **Look here first:**
  1. **Verdict Banner:** Instant color-coded go / wait / avoid headline plus exact last close, trigger bar IST timestamp, and official NSE F&O lot size.
  2. **Trade Plan & Position Sizing:** Exact `Entry / Break`, `Stop-Loss` (with `SL%`), `Lot 1 Target`, `Qty / Lots` from the 13-Tier Risk Matrix, and one-click `Quick Risk Calc`, `Send to Paper Ticket`, and `Add to Watchlist`.
  3. **RSI(14) Divergence Priority Card:** Scores dual-TF divergence from **`+2`** (strong aligned boost) to **`-2`** (strong opposing caution).
  4. **Rule-by-Rule Audit Table:** Every gate (`R1`–`R5`, Regime Gate, `SL% Bounds`, Divergence Priority) marked **`PASS`**, **`WAIT`**, or **`FAIL`** with exact observed values.

---

### 2.3 Charts (3-Pane Chart Inspector & RSI Divergence Callouts)
![QuantPulse 3-Pane Chart Inspector with RSI Divergence Pills](../assets/screenshots/03_chart_inspector_divergences.png)

- **What it does:** Renders a Lightweight Charts v5 3-pane terminal (`Price + Overlays`, `RSI + RSI-MA + Shaded Band + Divergence Pills`, and `ADX / +DI / -DI` or `OBV` / `ATR`).
- **Look here first (`RELIANCE 1D` shown above):**
  1. **Top Trigger Banner:** `Trade Trigger Date: 24 Dec 2026 · 15:30 IST [CONFIRMED]` and `Plan Order: Next Open: 25 Dec 2026 (09:15 IST)`.
  2. **Price Pane (Pane 0):** Candlesticks, `EMA(20)` cyan (`1,277.23`), `EMA(50)` amber (`1,285.51`), `EMA(200)` purple (`1,311.15`), directional Volume histogram, ranked candle pattern markers (`T1 H`, `T2 DC`, `T2 BM`), and `Buy Stop` / `Initial SL` / `Lot 1 Target` price lines.
  3. **RSI Pane (Pane 1):** Purple `RSI(5)` (`11.26`), yellow `SMA(14)` signal line (`17.09`), shaded neutral `40–60` band with dashed boundaries, green/red OB/OS area tints, and **canvas-rendered `"Bull"` / `"Bear"` / `"H-Bull"` / `"H-Bear"` divergence trendlines & pill badges** (zero DOM drift on pan/zoom).
  4. **Right Rail HUD:** Live 5-Parameter checklist (`ADX(14): 36.3 PASS`, `RSI(5): 11.3 PASS`, `ATR(5): 19.06 READY`, `OBV: PASS`) plus the collapsible `2-Lot Paper Ticket`.

---

### 2.4 Charts — Inline Editable Indicators (`👁️` / `⚙️`)
![QuantPulse Inline Editable Indicator Popover](../assets/screenshots/04_chart_inline_indicator_editor.png)

- **What it does:** Clicking the **eye icon** toggles any indicator's visibility immediately; clicking the **gear icon** (or indicator label) opens a compact floating TradingView-style popover persisted in `localStorage`.
- **Two tabs inside every popover:**
  - **`Inputs`:** Numeric lengths, `Upper Band` / `Lower Band` (`40–60` default), **`Divergence Source` (`Active RSI (5)` vs `Canonical RSI (14)`)**, `Show RSI-MA Signal`, `Show Neutral Band`, `Show OB/OS Shading`, `Show Hidden Divs`, and `Mirror Lines on Price`. Numeric inputs are **debounced `250 ms`** so typing never spams backend requests.
  - **`Style`:** 8 curated color swatches, native `<input type="color">` picker, independent line widths (`1px` / `2px` / `3px`—including **separate `divBull` and `divBear` widths**), and **`Reset to Defaults`**. Color/width changes apply at 60 fps with **zero backend refetch and zero `setData()` churn**.
- **Important guarantee:** Editing chart indicators **never changes** Screener, Setup Advisor, or Backtest strategy math (`Chart only` badge in popover footer).

---

### 2.5 Backtest Lab (Audit-Backed Presets & April 2026 Costs)
![QuantPulse Backtest Lab — HAL GFS Advance SL4](../assets/screenshots/05_backtest_lab_presets.png)

- **What it does:** Runs deterministic, bar-close-causal single-symbol or full-F&O-batch backtests with April 1, 2026 Indian statutory costs, NSE monthly expiry rollover (last Thursday pre-`2025-09-01`, last Tuesday on/after), and 10,000-run Monte Carlo simulation.
- **Look here first (`HAL 1D`, `GFS Advance SL4 (Q2/Q4)`, `LONG`-only, `2020–2026`):**
  1. **5 Audit-Backed Preset Chips:** One-click load for `MASTER SL4 T12 Exp (PF 2.25)`, `MASTER V2.1 ADX25 R5 (PF 2.13)`, `MASTER TestB SL3 T1 (PF 1.88, -5.1% DD)`, `GFS Advance SL4 (Q2/Q4)`, and `GFS Standard SL4 (Q3)`.
  2. **Cost & Rollover Pills:** `Sell STT % 0.05` (Apr 1, 2026 Futures rate), `Slip: 0.05%`, and `Rollover: ON • 0.55%`.
  3. **Trade-Marked Strategy Tester Chart:** Exact `Entry #1 • 13 Oct 21` (`₹701.85`), `Exit • 20 Oct 21`, `Initial SL` (`₹662.60`), and `Lot 1 Target` (`₹780.35`).
  4. **Summary KPI Strip:** Realized **`Net Profit ₹16,808 (1.68%)`**, **`Win Rate 33.3% (6)`**, **`Profit Factor 1.35`**, **`Max Drawdown -2.88%`**, **`Skewness 1.935`**, **`Expense Ratio 40.64%`** across `Overview`, `Performance Summary`, `List of Trades`, `Risk & Monte Carlo`, and `Properties` tabs.

---

### 2.6 Paper Book & 13-Tier Statistical Risk Circuit Breaker
![QuantPulse Paper Book & Risk Circuit Breaker](../assets/screenshots/06_paper_book_risk_matrix.png)

- **What it does:** Tracks simulated `PENDING`, `OPEN`, `PARTIAL`, and `CLOSED` paper trades in SQLite (WAL), enforces the **13-Tier Statistical Risk Matrix** (`INDIFFERENT` → `ALERT` → `REACT` → `QUIT`), and provides **CAPA review + unlock** when a loss streak locks trading.
- **Look here first:**
  1. **Circuit State Bar:** `INDIFFERENT (1.0R Full)` active · `Loss Streak: 0` · `System Accuracy: 21%` · `OBS / OAS: 0.19% (OAS 520)` · `1R Value: ₹1,923` · `Size Multiplier: 1R`.
  2. **Paper Trade Journal:** Live pending simulated orders (`BHEL CASH #13`, `CIPLA FNO #12`) with `Import CSV`, `Export Excel (.xlsx)`, `Simulate Against Latest Candles`, and safe delete confirmation modal.
  3. **CAPA Review Panel:** Hard-locked when `QUIT` triggers until the trader logs a documented root-cause diagnosis.

---

### 2.7 Strategies Playbook (`2020–2026` Verified Performance)
![QuantPulse Strategies Playbook](../assets/screenshots/07_strategies_playbook.png)

- **What it does:** Introspects live Python strategy modules (`zero black-box docs`) and pairs every strategy with its **`2020–2026` LONG-only NSE F&O audit benchmark** (`₹1 Cr`, April 2026 costs), deployment calendar, instrument guidance, and must-follow rules.
- **Two Tier-S leaders visible above:**
  - **`MASTER MTF (Custom)` (`Tier S #1 Core`):** `138` trades (`76W/62L`, `55.1%`), `Net PF 2.25` (`Ex-Top-1 PF 2.17`), `+₹83.88L` / `-7.2%` Max DD, `6/7` profitable years.
  - **`MASTER 5-Param MTF` (`Tier S #2 Expectancy`):** `110` trades (`61W/49L`, `55.5%`), `Net PF 2.13` (`Ex-Top-1 PF 2.04`), `+₹82.81L` / `-7.8%` Max DD, `5/6` profitable years.
- Click **`Activate & Scan`** on any strategy card to jump straight into the Screener with its rules loaded.

---

### 2.8 Data Lake Health & Storage Caps
![QuantPulse Data Lake Health](../assets/screenshots/08_data_lake_health.png)

- **What it does:** Monitors laptop RAM/disk budgets, local ZSTD Parquet storage, Bhavcopy/Groww sync status, official NSE F&O lot sizes, SPAN+ELM margins, and the self-healed corporate-action split ledger.
- **Security verified:** Credential inputs (`API Key`, `API Secret`, `TOTP Secret`, `Telegram Bot Token`) are **strictly write-only**—stored in Windows OS Credential Manager and never returned by REST APIs or pre-filled in the UI.
- **Key numbers in this live capture:** `0.331 / 2.0 GB` Parquet lake, `86` corporate actions tracked (e.g., `AUTO_HEALED_SPLIT BOSCHLTD`), `224` official NSE F&O lots, `18,999` margin entries (`2026-12-24`), `286.66 / 350 MB` app RSS, `19.85 GB` free OS disk.

---

## 3. Two Actual Live Trade Examples (`2026-12-24` NSE F&O Data)

Both examples below come **verbatim** from the same real local F&O scan (`224` symbols, `as of 2026-12-24 15:30 IST`, **NIFTY Regime:** `BULL` on `EMA50/200` [`25,280.40 > 25,010.62 > 24,390.16`], **NOT** in expansion [`25,280.40 < EMA20 25,558.63`]).

### Live Example 1 — Actionable Setup: `HDFCBANK` (`LONG`, `MASTER 5-Param MTF`, `Positional`)

> Seen in [Screener (`01`)](#21-screener-all-strategies-single-pass-fo-scan) as row #1 (`WAIT_BREAKOUT`) and verified in [Setup Advisor (`02`)](#22-setup-advisor-rule-by-rule-trade-checklist) with **`ENTER / CONFIRMED`** (`₹20,00,000` capital).

| Field | Exact Live Value (`2026-12-24`) |
|---|---|
| **Symbol / Segment** | `HDFCBANK` · `NSE F&O` (Lot Size: **`650`**) |
| **Strategy / Style** | `MASTER 5-Param MTF` (`sahil_5param`) · `positional` (`1W / 1D / 1D`) |
| **Direction / Verdict** | `LONG` · **`ENTER / CONFIRMED`** (Screener: `PULLBACK_READY` / `WAIT_BREAKOUT`) |
| **Entry (Buy Stop)** | **`₹879.25`** (plan for next session open `09:15 IST`) |
| **Initial Stop-Loss** | **`₹839.75`** (`₹39.50/sh` · **`4.49%`**) |
| **Lot-1 Target (`1.5R`)** | **`₹938.50`** (+`₹59.25/sh`) · TP2 (`3.0R` ref): `₹997.75` |
| **Position Sizing (`₹20L` acct)** | `1R = ₹38,461.54` → **`1` F&O lot (`650` qty, `₹5,71,512.50` notional, `SINGLE_LOT_FALLBACK`)** |
| **Capital Guard on `₹10L` acct** | QuantPulse warns **`0` qty (`OVERSIZED_FOR_ACCOUNT_CAPITAL`)** because 1-lot risk (`₹25,675`) exceeds the `₹19,231` `1R` cap! |
| **NIFTY Regime** | `BYPASSED` (on `sahil_5param` Advisor default; on `ema_50_200` `BULL` passes since `25,280.4 > 25,010.6 > 24,390.2`) |
| **Candle / Fib Context** | `WAIT_CANDLE_CONFIRM (STRONG_FIB_38)` |
| **Dual-TF RSI(14) Divergence** | **`1W: NONE | 1D: BEAR_DIV (Prio -1)`** — `[WAIT]` caution flag |

**Why it passed — and the exact caveat QuantPulse flags:**
1. **R1 Trend (`PASS`):** `ADX(14) = 25.6` cleared the `> 25` threshold on strictly closed `1D`/`1W` bars.
2. **R2 Pullback (`PASS`):** `RSI(5) = 29.2` pulled back into the oversold entry zone (`<= 30`).
3. **R3 Volatility (`PASS`):** `ATR(5) = 14.23` computed a clean, realistic stop distance (`4.49%`, well inside the `8.0%` cap).
4. **R4 Volume (`PASS`):** No opposing 20–60 bar OBV bearish divergence.
5. **Risk / Nuance (`WAIT`):** QuantPulse *does not hide* the `1D: BEAR_DIV (Prio -1)` warning—telling you to either **wait for candle confirmation above `₹879.25`**, keep strict sizing (`1` lot max on `₹20L`), or inspect `HDFCBANK` under the stricter `MASTER MTF (Custom)` engine (which actually marks `HDFCBANK` **`IGNORE / AVOID`** due to `NIFTY_NOT_IN_EXPANSION`, `SL 1.88% < 4.0%`, and `BEAR_DIV` blocked!).

---

### Live Example 2 — Trap Avoided: `CUB` (`LONG`, `MASTER MTF Custom`, `Positional`)

![QuantPulse Setup Advisor — CUB Trap Avoided](../assets/screenshots/09_live_example_2_trap_avoided.png)

On a naked candlestick chart, `CUB` looks tempting: it printed a **bullish `INVERTED_HAMMER` reversal inside a deep retracement** (`BUY STOP > ₹201.65`) with a `2.0R` target at `₹233.75`. Here is what QuantPulse catches before you risk a rupee:

| Gate | Observed Value | Verdict | Why It Protects Capital |
|---|---|---|---|
| **NIFTY 50 Regime (`ema_20_50_200`)** | `NIFTY_NOT_IN_EXPANSION` | **`FAIL`** | NIFTY (`25,280.40`) is below `EMA(20)` (`25,558.63`)—low follow-through environment for breakout longs. |
| **R1 Trend (`ADX`)** | `ADX = 20.7` | **`FAIL`** | Below `25` means sideways chop rather than institutional momentum. |
| **R2 Pullback (`RSI(5)`)** | `RSI(5) = 41.8` | **`FAIL`** | Not deeply oversold (`<= 30`) and failed regime expansion gate. |
| **RSI(14) Divergence (`1W + 1D`)** | **`1W: BEAR_DIV | 1D: NONE (Prio -1)`** | **`FAIL`** | Higher-timeframe **Weekly bearish divergence** opposes a `LONG` trade—classic bull trap. |
| **Position Sizing (`₹10L` acct)** | `1-lot risk = ₹37,316` vs `1R cap = ₹19,231` | **`0 qty`** | Hard-blocked as `OVERSIZED_FOR_ACCOUNT_CAPITAL` (would risk nearly **2×** your allowed `1R`!). |
| **SL Distance (`3%–8%` bounds)** | `₹185.60` (`7.96%`) | `PASS` | Even though SL width barely squeezed under `8.0%`, **4 other gates failed** → **`IGNORE / AVOID`**. |

**Takeaway:** A single pretty reversal candle (`INVERTED_HAMMER`) is *never* enough. QuantPulse stacks **regime + trend + momentum + HTF divergence + 1R lot sizing** so traps like `CUB` are skipped automatically in `< 150 ms`.

---

## 4. How to Read RSI Divergences (Visual Cheat Sheet)

QuantPulse renders TradingView-style divergence lines and pill callouts directly on the RSI canvas (`RsiDivergencePrimitive` in `frontend/src/components/chartPrimitives.ts`)—and you can see all four types live in [Screenshot 03 (`RELIANCE 1D`)](#23-charts-3-pane-chart-inspector--rsi-divergence-callouts).

| Pill / Style | Type | Price vs. RSI Structure | Trading Meaning |
|---|---|---|---|
| **Solid Green Pill `Bull`** + solid green line | Regular Bullish (`REG_BULL`) | Price: **Lower Low** · RSI: **Higher Low** | Selling momentum fading → reversal / **`LONG` tailwind**. |
| **Solid Red Pill `Bear`** + solid red line | Regular Bearish (`REG_BEAR`) | Price: **Higher High** · RSI: **Lower High** | Buying momentum exhausting → caution on longs / **`SHORT` tailwind**. |
| **Outlined Pill `H-Bull`** + dashed green line | Hidden Bullish (`HID_BULL`) | Price: **Higher Low** · RSI: **Lower Low** | Healthy pullback reset inside uptrend → **continuation `LONG`**. |
| **Outlined Pill `H-Bear`** + dashed red line | Hidden Bearish (`HID_BEAR`) | Price: **Lower High** · RSI: **Higher High** | Dead-cat rally inside downtrend → **continuation `SHORT`**. |

### Zero-Repaint Causality (`pivot + 5`)
- Every pivot uses `pivot_left = 5`, `pivot_right = 5`, and pair distance `5..60` closed bars.
- A divergence is **only confirmed at `pivot_idx + 5`**—never earlier! That means live bars never repaint past signals, and backtests have **zero look-ahead bias** (mathematically verified by `backend/tests/test_lookahead_invariance.py`).

### Universal Dual-TF Divergence Priority Score (`+2` to `-2`)
- **Positional / Daily strategies** compare **`1W` (HTF) + `1D` (LTF)**; **Swing (`1H`) strategies** compare **`1D` (HTF) + `1H` (LTF)**.
- `+1` for each timeframe with a divergence **aligned** with your trade direction; `-1` for each timeframe **opposing** it:

| Score | Label | Meaning |
|---|---|---|
| **`+2`** | `STRONG_CONFLUENCE_DUAL_TF` | Both timeframes align with trade direction — highest priority boost. |
| **`+1`** | `CONFLUENCE_SINGLE_TF` | One timeframe aligns — tailwind boost. |
| **`0`** | `NEUTRAL` | No active divergence (or conflicting signals cancel out). |
| **`-1`** | `CAUTION_OPPOSING_SINGLE_TF` | One timeframe opposes — tighten risk, wait for confirmation, or skip (`master_mtf_custom` blocks by default). |
| **`-2`** | `CAUTION_OPPOSING_DUAL_TF` | Both timeframes oppose — strong avoid signal. |

### `Active RSI` vs `Canonical RSI(14)` on Charts
- Inside the RSI popover (`⚙️`), **`Divergence Source = Active RSI`** draws pills directly on whatever period you plot (e.g., `RSI(5)` for sharp short-term swings, as seen on `RELIANCE 1D` with `13` divergences).
- Switching to **`Canonical RSI (14)`** plots the exact `RSI(14)` divergence set used by the Screener, Setup Advisor, and Backtest engines (`7` divergences on the same `RELIANCE 1D` window).

---

## 5. How to Read Every Badge, Indicator & Risk Value

### 5.1 Screener Columns & Status Badges

| Badge / Term | Plain-English Meaning |
|---|---|
| `SIGNAL_FIRED` | Entry trigger and filters satisfied on the latest closed bar — ready to inspect/stage. |
| `PULLBACK_READY` | Trend & momentum aligned inside pullback zone; awaiting final trigger/breakout (`WAIT_BREAKOUT` or `WAIT_CLOSE_CONFIRM`). |
| `WATCHING` | Early candidate (e.g., `ADX 20–25` or HTF RSI aligned on GFS); keep on watchlist. |
| `REJECTED` | Failed a mandatory filter (e.g., `DI_DIRECTION_MISMATCH`, `OBV_BEARISH_DIVERGENCE`, `SL_TOO_WIDE`). |
| `TIER S / A / B / C / F` | 2020–2026 audit-verified strategy grade (shown in Playbook). |
| `3x` / `2x` Confluence | Number of distinct strategies flagging the same `(symbol, direction)` on the same day. |
| `T1` / `T2` / `T3` Candles | Reversal pattern rank: **T1** (`A+`, e.g., Morning Star, Bullish Engulfing), **T2** (`A`, e.g., Hammer, Piercing), **T3** (`B`, e.g., Inverted Hammer, Harami). |
| `HIGH_BREAK_STOP` vs `CLOSE_ABOVE_HIGH` | Stop entry placed `1 tick` above signal bar high (3-bar TTL) vs strict wait for next bar to **close** above signal high. |
| `NIFTY: DRIFT` / `BULL` / `BEAR` | Live closed-bar index regime gate: `BULL` (`Close > EMA50 & EMA200`), `EXPANSION` (`Close > EMA20 > EMA50 & > EMA200`), `DRIFT` (mixed), `BEAR` (mirrored). |

### 5.2 Chart Indicators (Inline Editable via `👁️` / `⚙️`)

| Indicator | Default Color / Params | How to Read It |
|---|---|---|
| **`EMA(20 / 50 / 200)`** | Cyan / Amber / Purple | Trend stack: `20 > 50 > 200` with price above = healthy uptrend; flat/tangled = chop. |
| **`Modified BB (20, 1.0 SD)`** | Slate dashed (`ddof=0`) | Tighter than classic `2.0 SD` Bollinger Bands—used for mean-reversion pullback zones & Lot-1 exits. |
| **`RSI(5) + SMA(14)`** | Purple line + Yellow signal + `40–60` shaded band | Fast Wilder momentum oscillator (`<= 30` oversold pullback for Longs; `>= 70` overbought for Shorts). Crossing above/below `SMA(14)` confirms turn; green/red OB/OS tints highlight extremes. |
| **`ADX(14) / +DI / -DI`** | Amber / Green / Red | **`ADX >= 25`** = real trend (`<= 20` = choppy range). For Longs, **`+DI > 25` & `-DI < 20`** confirms directional control (mirrored for Shorts). |
| **`ATR(5)`** | Cyan | Average True Range over 5 bars—measures current volatility for `1×ATR` entry/SL buffers. Daily `ATR(5)` floors `1H` runner trailing stops so overnight noise doesn't shake out winners. |
| **`OBV`** | Cyan | Cumulative volume on closed bars only (`PENDING_CLOSE` badge shown on live forming bars). Opposing 20–60 bar OBV divergence rejects low-conviction moves. |

### 5.3 Risk, Position Sizing & Circuit Breaker

- **`1R` (One Unit of Risk):** Maximum rupee loss allowed on one trade (`DEDICATED_RISK` default = `1.923%` of capital on `INDIFFERENT`, e.g., `₹19,231` on `₹10L`, `₹38,462` on `₹20L`).
- **13-Tier Statistical Risk Matrix:** Automatically steps risk down across **`INDIFFERENT` (`1.0R`) → `ALERT` (`1.0R` audit) → `REACT` (`0.5R` half-risk) → `QUIT` (`0.0R` hard lock)** based on empirical accuracy and consecutive losses (`OBS / OAS`).
- **2-Lot Split-Exit Execution:**
  - **Lot 1 (50%):** Exits at `Lot 1 Target` (`1.5R` on `sahil_5param`, `2.0R` on `master_mtf_custom`) and immediately ratchets Lot 2's stop to **Breakeven**.
  - **Lot 2 (50% Runner):** Trails using either `ATR(5)` pivotal stops (with Daily `ATR(5)` floor) or causal 5-bar `Daily Swing Low/High`.
  - **Single-Lot Fallback (`DEC-04`):** When capital supports exactly `1` F&O lot, QuantPulse skips the partial split and manages the single lot via `TRAIL_AFTER_T1` (default) or `EXIT_AT_T1`.
  - **Oversized Guard:** If even `1` F&O lot risks more than your `1R` cap, sizing returns **`0 qty (OVERSIZED_FOR_ACCOUNT_CAPITAL)`**—never silently over-leveraging your account.

---

*For architecture, resource caps, April 1, 2026 cost tables, and developer setup, return to [`README.md`](../README.md).*
