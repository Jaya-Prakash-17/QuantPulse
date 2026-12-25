# `frontend/src/store/` — Client Session & Chart State

Lightweight Zustand state store persisting workspace context and `fx` indicator preferences across reloads.

## Files
- `useQuantStore.ts` — Holds active screen, strategy/style/segment/universe selection, preserved Screener results & scroll position, inspected symbol, `fx` drawer state, and `DEFAULT_CHART_FX` (including `candlePatterns` and `rsiDivergence` toggles saved to `localStorage`).
