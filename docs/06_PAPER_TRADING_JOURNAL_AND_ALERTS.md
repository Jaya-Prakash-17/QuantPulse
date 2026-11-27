# Volume 6: Paper Trading Sandbox, Trade Journal (SQLite + Excel) & Alerts

**Version:** `2.0.0` | **Last Verified:** `2026-11-26`

## 6.1 Paper Trading Fill Simulator & Honest Limitations (`PAPER-001` to `PAPER-002`)
- **`PAPER-001` (Simulated Fill Model):** Pending `BUY_STOP`, `SELL_STOP`, `BUY_LIMIT`, and `SELL_LIMIT` paper orders monitor live `ltp` ticks from Groww's WebSocket (`DATA-006`) and trigger when `ltp` crosses the trigger price, applying configurable virtual slippage (`2 ticks` default) and effective-dated Indian charges (`BT-004`).
- **`PAPER-002` (Fill-Realism Disclosure):** Because Groww's LTP stream does not provide exchange queue position or guaranteed liquidity, paper fills are **indicative simulations**, not guaranteed executable fills. UI **MUST** display a persistent `PAPER TRADING — SIMULATED FILLS` indicator.

## 6.2 Trade Journal & Formula-Injection-Safe Excel Exporter (`PAPER-003` to `PAPER-005`)
- **`PAPER-003` (SQLite Auto-Journal):** Every paper trade logs full Long/Short lifecycle timestamps (UTC), 5-Parameter checklist snapshot, `Planned R (₹)`, `Realized Net PnL (₹)`, `Realized R`, Lot 1 / Lot 2 exits, entry/exit chart PNG paths, and CAPA notes.
- **`PAPER-004` (Behavioral Discipline Flag):** Automatically sets `behavior_penalty = -1` if a closed losing trade has `abs(net_pnl) > planned_r_rupees * 1.05` (excluding documented gap-through stops if tagged `GAP_EVENT`).
- **`PAPER-005` (Formatted Excel `.xlsx` Export & CSV Import):** `openpyxl` exports `data/exports/QuantPulse_Journal_YYYYMMDD.xlsx` with 4 sheets (`Trade_Log`, `12_Metric_Audit`, `Risk_Circuit_Tracker`, `Monthly_Heatmap`). All free-text/symbol cells **MUST** pass `SEC-006` formula-injection sanitization (`'` prefix on leading `=`, `+`, `-`, `@`, `	`, ``). Groww Console P&L CSV import validates MIME/size (`<= 25 MB`) and parses strictly as text/numbers.

## 6.3 Opt-In Desktop & Telegram Alerts (`PAPER-006`)
- Disabled by default (`SEC-008`). When explicitly enabled by the user, sends concise alerts for `CONFIRMED_CLOSE` signals, `LOT1_TARGET_HIT`, `STALE_FEED`, and `CIRCUIT_BREAKER_TRANSITION` without exposing broker account IDs, capital totals, or secrets.
