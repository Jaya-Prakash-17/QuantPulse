# Volume 1: Product Requirements Document (PRD) & Scope Boundaries

**Version:** `2.0.0` | **Last Verified:** `2026-11-26`

## 1.1 Product Vision & Honest Positioning
**QuantPulse** is a local-first, white-box quantitative trading workstation for a single retail Indian equity and futures trader running on a Windows laptop (target hardware: 8 GB RAM, constrained SSD). It separates **live market-data ingestion and alerts** from **broker order execution**, keeping V1 strictly **paper-only** for orders while providing systematic multi-timeframe screening, realistic Indian-cost backtesting, statistical loss-streak risk tracking, and disciplined trade journaling.

## 1.2 Release Scope & Explicit Out-of-Scope Boundaries
| Requirement ID | Rule | Acceptance / Verification |
| :--- | :--- | :--- |
| **`PRD-001`** | V1 **MUST** enforce `EXECUTION_MODE=PAPER_ONLY` at configuration, service, and UI layers. Live market-data ingestion and Telegram/desktop alerts are permitted; real-money broker order placement **MUST** raise `PaperOnlyGuardError`. | Automated unit test confirms any broker order call raises `PaperOnlyGuardError`; UI displays persistent `PAPER MODE` badge. |
| **`PRD-002`** | V1 **MUST** support NSE Cash Equities and NSE Equity/Index Futures for screening, charting, backtesting, paper trading, and journaling. | End-to-end test runs Sahil 5-Param scan and backtest on Cash + Futures fixtures. |
| **`PRD-003`** | V1 **MUST** treat Options Buying/Writing (`ADX < 20` Short Strangle vs `ADX > 25` Option Buying) as **regime-alert only**; option-chain ingestion, strike selection, Greeks, and option margin simulation are **OUT OF SCOPE in V1** (see `DEC-06`). | Spec & UI clearly label Options strategies as `Regime Alert Only (V2 Execution)`. |
| **`PRD-004`** | V2 Semi-Auto Live Execution (Groww Smart Orders GTT/OCO with manual confirm + Static IP) **MUST** be restricted to `CASH` (`CNC` GTT / `MIS` OCO) and `FNO` (`NRML` existing positions). **COMMODITY (MCX) Smart Orders are unsupported by Groww** (`SRC-05`). | Verified against `SOURCE_REGISTER.md` `SRC-05`. |
| **`PRD-005`** | V1 **MUST** design a broker-agnostic `BaseBrokerAdapter` so Zerodha/Dhan/Upstox can be added in V2 without modifying Screener, Backtest, Risk, or UI modules. | Static import check verifies only `backend/app/brokers/groww_adapter.py` imports `growwapi`. |
| **`PRD-006`** | **Regulatory & Commercial Honesty:** Documentation **MUST NOT** claim that local-first, BYOK, or white-box transparency automatically exempts V2/V3 commercial distribution or no-code strategy sharing from SEBI registration, exchange empanelment, or Research Analyst rules. Under SEBI's Feb 4, 2025 circular (`SRC-08`) and **NSE Circular 58/2026 (20 Nov 2026, `SRC-09`)**, Static IP access under the "Tech-Savvy Retail Client" category requires a signed undertaking confirming self-developed algos and waiving exchange grievance recourse for algo-logic losses. Any commercial/multi-user product path requires independent Indian securities-law review (`DEC-01`). | Audit check confirms zero regulatory-exemption claims across all docs. |

## 1.3 V1 vs. V2 vs. V3 Feature Matrix
- **V1 (Current Build Scope):** Groww API historical backfill (`get_historical_candles`) + live LTP feed + closed-bar reconciliation; DuckDB/Parquet local candle lake + SQLite state DB; Sahil 5-Parameter MTF Screener (Long + Short across Trend, Positional, Swing, Intraday, Scalp); Lightweight Charts v5 multi-pane UI; TradingView-style 4-tab Backtester + effective-dated Indian Cost Engine + seeded 10,000-run Monte Carlo; 13-tier Statistical Risk State Machine; Paper Book + SQLite/Excel Trade Journal; opt-in Desktop/Telegram alerts.
- **V2 (Future — Requires `DEC-01` & Static IP Undertaking):** One-click Groww GTT/OCO staging (`CASH`/`FNO` only), optional Static-IP VPS relay, Zerodha/Dhan/Upstox adapters, full Options chain/margin module (`DEC-06`).
- **V3 (Future — Requires Legal Review `DEC-01`):** Commercial desktop distribution, visual rule builder, encrypted sync.
