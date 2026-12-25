# `frontend/src/hooks/` — WebSocket & Keyboard Hooks

Reusable React hooks managing live tick streams and terminal keyboard ergonomics.

## Files
- `useQuantPulseWs.ts` — Resilient `/ws/live` WebSocket client with automatic CSRF session re-bootstrap on `1008` policy closes and exponential backoff (`useQuantPulseWs.test.ts`).
- `useSafeShortcuts.ts` — Keyboard shortcut handler (`↑/↓` row step, `1-5` style switching, `/` search focus, `T` ticket focus) safely suppressed inside form inputs.
