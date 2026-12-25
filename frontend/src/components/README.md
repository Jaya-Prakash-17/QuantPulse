# `frontend/src/components/` — Terminal UI Screens & Chart Panels

Modular, high-density React components implementing the QuantPulse local workstation.

## Screens
- `ScreenerDashboard.tsx` — MTF F&O Screener with resizable split chart/ticket, `MASTER MTF (Custom)` inline controls, `Candle Pattern` & `RSI Div` badges, 5-Rank audit accordion, and Sync EOD/Groww actions.
- `ChartInspector.tsx` — Full 3-pane Lightweight Charts v5 terminal with `Patterns` & `RSI Div` toggles, `fx` drawer button, Trade Trigger Date banner, 5-Parameter HUD, and active Paper Book position card.
- `BacktestLab.tsx` — Single Symbol & F&O Batch backtester with `MASTER MTF (Custom)` auto-preset, global Properties drawer, April 2026 cost/slippage/rollover controls, loading overlays, interactive trade chart, and CSV/XLSX exports.
- `RiskJournalScreen.tsx` — Paper Book, 13-tier statistical risk matrix, circuit-breaker CAPA unlock, EOD replay, delete confirmation modal, and Excel journal export.
- `DataLakeHealthScreen.tsx` — Process RSS, DuckDB/storage cap telemetry, Groww connection status, sync events, and split-suspect quarantine panel.
- `StrategiesCatalogPage.tsx` — Dynamic reference view of implemented strategies and indicator formulas.

## Shared Components
- `AppShell.tsx`, `CommandPalette.tsx`, `OperationalBanners.tsx`, `PaperTradeTicket.tsx`, `FxCatalogDrawer.tsx`, `LightweightChartPanel.tsx`, `BacktestTradeChart.tsx`, `BacktestChartsSvg.tsx`, `ChartZoomControls.tsx` (`ChartZoomControls.test.tsx`).
