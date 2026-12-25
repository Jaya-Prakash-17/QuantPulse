# `config/` — Effective-Dated Cost & Corporate-Action Overrides

YAML/CSV configuration loaded at runtime without patching core engines (`AGENT-013` Open/Closed).

## Files
- `cost_schedules.yaml` — Effective-dated Indian statutory transaction cost schedules (including April 1, 2026 Futures STT `0.05%`, Cash Delivery STT `0.10%`, stamp duty, exchange txn fees, SEBI fee, GST, Groww brokerage, DP charges).
- `corporate_actions_overrides.csv` — Optional local override table for pinning edge-case splits, bonuses, or demergers (e.g., same-day combined events like `BOSCHLTD` 20x).
