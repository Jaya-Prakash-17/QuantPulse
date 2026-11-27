# Volume 7: 2026 UI/UX Design System, States, Accessibility & 5-Screen Blueprint

**Version:** `2.0.0` | **Last Verified:** `2026-11-26`

## 7.1 Visual System & Lightweight Charts v5 Integration (`UI-001` to `UI-002`)
- **`UI-001` (Obsidian Dark Bento-Grid):** Background `#0B0F17`, Card `#111827`, Border `#1F2937`, Emerald `#10B981`, Cyan `#06B6D4`, Amber `#F59E0B`, Orange `#F97316`, Crimson `#EF4444`. Tabular monospace (`JetBrains Mono`, `font-variant-numeric: tabular-nums`) on all numeric cells; WCAG AA `>= 4.5:1` text contrast.
- **`UI-002` (TradingView Lightweight Charts v5 — Apache 2.0):** Uses `lightweight-charts` v5 (`addPane()`, `SRC-11`) with `attributionLogo: true` (license compliance). Pane 0: Candles + `20/50 EMA` + `Modified BB (20, 1.0 SD)` + horizontal `Entry / Initial SL / Lot 1 Target / Breakeven Trail` lines; Pane 1: `RSI(5)`; Pane 2: `OBV` (or `ADX/DMI`).

## 7.2 Mandatory Operational & Failure States (`UI-003`)
Every screen **MUST** explicitly render:
1. **Persistent `PAPER MODE` Header Pill** (distinct amber/cyan badge so V1 is never mistaken for live trading).
2. **Feed Disconnected / Stale Banner:** Amber warning if Groww WebSocket disconnects or `> 15 s` stale during market hours, disabling `PROVISIONAL` live triggers.
3. **Risk Circuit-Breaker Lock Banner:** Crimson banner on `QUIT` state disabling all `Stage Paper Trade` buttons until CAPA unlock is logged.
4. **Loading Skeletons, Empty Watchlist CTA, Partial-Fill / Missing-Data Badges** (`OBV: PENDING CLOSE` on forming bars), and **Insufficient Capital / 0-Lot Rejection** inline errors.

## 7.3 Safe Keyboard Shortcuts & Accessibility (`UI-004` to `UI-005`)
- **`UI-004` (Safe Shortcuts):** All shortcuts **MUST** be ignored when focus is inside `<input>`, `<textarea>`, or `<select>`. `J/K` moves screener selection, `1–5` switches style tabs, `/` focuses symbol search, `T` opens the Paper Trade Ticket drawer. **No keyboard shortcut may ever submit or stage an order directly** — staging requires an explicit button click.
- **`UI-005` (Accessibility):** Visible keyboard focus rings (`outline: 2px solid #06B6D4`), `aria-label` on icon-only sidebar buttons, semantic `<table>` headers, and non-color-only status labels (`PASS` / `REJECT` / `QUIT`) for colorblind users.

## 7.4 The 5 Reference Mockups & Explicit V1 Alignment Notes (`UI-006`)
Mockups in `assets/mockups/` define visual layout and dark Bento styling only (not literal copy or V2 features):
1. `01_screener_dashboard.jpg` — Opportunity Screener + Paper Trade Ticket. *(V1 note: displays `PAPER MODE` badge and supports both `LONG` and `SHORT` rows.)*
2. `02_mtf_chart_inspector.jpg` — Multi-Pane Lightweight Charts v5 + Sahil 5-Parameter HUD. *(V1 note: OBV pane labels forming bar as `PENDING CLOSE` until closed-bar reconciliation.)*
3. `03_backtest_monte_carlo.jpg` — 4-Tab Backtest Lab + Monte Carlo Fan + Cost Drawer. *(V1 note: Cost Drawer default Futures STT is **`0.05%`** effective April 1, 2026 per `BT-004`; Monte Carlo callout reads `Sim. P(Quit Streak)`.)*
4. `04_risk_journal.jpg` — 4-Stage Risk Circuit Breaker + Trade Journal + Excel Export. *(V1 note: placeholder text in mockup's CAPA box is illustrative only; production renders empty guided CAPA prompt; "Zero-Risk Runner" badge renders as **`Breakeven-Trailed`** per `RISK-006`.)*
5. `05_datalake_health.jpg` — Groww API Status, NATS WS Counter, 8 GB RAM Telemetry & 2.0 GB `data/` Storage Cap Slider. *(V1 note: Zerodha/Dhan/Upstox slots are explicitly marked `V2 Planned`.)*
