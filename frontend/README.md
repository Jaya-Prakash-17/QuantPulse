# `frontend/` — QuantPulse React + Vite + TradingView Terminal

Local-first dark-mode trading workstation UI compiled with Vite into `dist/` and served directly by FastAPI on `127.0.0.1:8000` (no Electron).

## Key Files & Subdirectories
- `package.json` / `package-lock.json` — Pinned dependencies (`react`, `lightweight-charts` v5, `@tanstack/react-table`, `zustand`, `react-resizable-panels`, `lucide-react`, `tailwindcss`, `vitest`).
- `vite.config.ts` / `vitest.config.ts` / `tsconfig.json` — Build, test, and strict TypeScript config.
- `index.html` — HTML shell.
- [`src/`](./src/README.md) — Application source code and tests.

## Commands
```powershell
npm --prefix frontend run typecheck
npm --prefix frontend test -- --run
npm --prefix frontend run build
```
