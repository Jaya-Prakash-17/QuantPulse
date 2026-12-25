# `frontend/src/types/` — TypeScript API Contracts

Strict TypeScript interfaces mirroring FastAPI request/response and WebSocket JSON payloads.

## Files
- `api.ts` — All DTOs for screener rows (`pattern_badge`, `confirm_status`, `rsi_div_tag`), chart candles & overlays (`rsi14`, `ChartCandleMarker`, `ChartRsiDivergenceEvent`, `ChartFxConfig`), backtest requests/responses (`SahilParamsPayload` V2.2a fields, `candle_pattern`, `rsi_div_tag`), paper trades, risk matrix, NSE margins, lot sizes, catalog items, and live ticks.
