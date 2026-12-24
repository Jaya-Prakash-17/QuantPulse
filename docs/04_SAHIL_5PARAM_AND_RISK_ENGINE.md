# Volume 4: Sahil 5-Parameter MTF Strategy & 13-Tier Statistical Risk Engine

**Version:** `2.0.1` | **Last Verified:** `2026-12-24`

> **Preservation Policy:** Sahil Rohmehtra's 5-Parameter framework, 5 style profiles, and the owner's 13-tier statistical risk table are preserved faithfully. Objective mathematical conventions, Short-side symmetry, and honest labeling of unvalidated heuristics have been added without altering intended trading logic.

## 4.1 Deterministic Indicator Conventions (`STRAT-001`)
All indicators **MUST** follow explicit, reproducible calculation rules and pass golden-fixture unit tests:
- **ADX(14) & DMI(14):** Wilder's RMA smoothing (`alpha = 1/14`), minimum **28 warm-up bars**. Guard zero `TR` / zero `(+DI + -DI)` denominators by returning `NaN` (never divide by zero).
- **EMA(20), EMA(50), SMA(20), SMA(21):** Standard recursive EMA (`alpha = 2/(N+1)`) initialized on SMA; minimum `N` warm-up bars.
- **RSI(5) & Stochastic(5):** Wilder's RMA for `RSI(5)` (handle zero avg-loss -> `100.0`, zero avg-gain -> `0.0`); `Stochastic(5)` `%K = 100 * (Close - LowestLow(5)) / (HighestHigh(5) - LowestLow(5))` (guard `HH == LL` -> `50.0`).
- **ATR(5) & ATR(14):** True Range = `max(H-L, |H-PrevC|, |L-PrevC|)`, Wilder's RMA smoothing. Round all derived entry/SL prices to instrument `tick_size` (e.g., `0.05` on NSE).
- **OBV (On-Balance Volume):** Cumulative sum (`+Volume` if `Close > PrevClose`, `-Volume` if `Close < PrevClose`, `0` if equal). Computed strictly on `is_closed = TRUE` bars with non-null volume (`DATA-006`).
- **Higher-Timeframe Alignment (`STRAT-002`):** When evaluating an execution bar with `bar_close_time = T`, Trend and Momentum timeframes **MUST** read only bars where `htf.bar_close_time <= T`. Live forming bars are tagged `PROVISIONAL` and **MUST NEVER** trigger a confirmed backtest entry.

## 4.2 5-Parameter Sequential Checklist — Symmetric Long & Short Rules (`STRAT-003`)
| Rank | Parameter | Long Qualification Rule | Short Qualification Rule (Futures) | Rejection / Precedence |
| :---: | :--- | :--- | :--- | :--- |
| **#1** | **Trend** | Strict `ADX(14) > 25` AND `<= 75`, **`+DI(14) > 25`**, AND **`-DI(14) < 20`** (no EMA20>EMA50 fallback). | Strict `ADX(14) > 25` AND `<= 75`, **`-DI(14) > 25`**, AND **`+DI(14) < 20`** (no EMA20<EMA50 fallback). | **Precedence:** `ADX < 20` = Range (no trend entries); `20 <= ADX <= 25` = Watchlist only; `ADX > 75` = Exhaustion cap. All 4 thresholds (`adx_min=25`, `adx_max=75`, `di_dom_min=25`, `di_opp_max=20`) exposed in Backtest Properties. |
| **#2** | **Momentum** *(1 TF below Trend)* | `RSI(5)` (default F&O) or `Stoch(5)`/`StochRSI(5,5)`: **Direct** `RSI(5) <= 30.0` (`R2_DIRECT_OVERSOLD`), **OR Reclaim Hook** (`min(RSI(5)[t-3:t]) <= 32.0` + Bullish Reversal Candle & `RSI(5)[t] <= 45.0`, tagged `R2_OVERSOLD_RECLAIM`). Reject if `RSI(5) > 70`. | Symmetric **Direct** `RSI(5) >= 70.0` (`R2_DIRECT_OVERBOUGHT`), **OR Reclaim Hook** (`max(RSI(5)[t-3:t]) >= 68.0` + Bearish Reversal Candle & `RSI(5)[t] >= 55.0`, tagged `R2_OVERBOUGHT_RECLAIM`). Reject if `RSI(5) < 30`. | Wait for pullback/throwback exhaustion; `reclaim_lookback=3` toggleable. |
| **#3** | **Volatility & S/R** | Identify Signal Candle on Exec TF. **`Buy Stop = High + 1 * ATR(5)`**. **`Initial SL = Low - 1 * ATR(5)`** (or `Close - 3 * ATR(14)` in `adx_3atr_swing` single-TF). | **`Sell Stop = Low - 1 * ATR(5)`**. **`Initial SL = High + 1 * ATR(5)`**. | Hard floor: Carry-forward SL **MUST** be `>= 1 * Daily ATR(5)`. Rank #3 ATR SL strictly overrides pattern stops. |
| **#4** | **Volume (OBV)** | Compare OBV at current 20–60 bar swing high vs prior swing high. Price HH / Double Top + OBV LH -> **REJECT**. | Compare OBV at current 20–60 bar swing low vs prior swing low. Price LL / Double Bottom + OBV HL -> **REJECT**. | Strictly a rejection filter; positive divergence keeps standard `1.0R` size. |
| **#5** | **Price Action** | Deterministic V1 triggers (`STRAT-005`): Hammer, Piercing, **Bullish Engulfing**, Doji + Gap-Up; Fib `<= 38.2%` / `<= 61.8%`. Surfaced as **Confluence Grade** (`A+`/`A`/`B`/`C`); optional hard gate (`require_r5_candle=False` default). | Symmetric Shooting Star, Dark Cloud Cover, **Bearish Engulfing**, Doji + Gap-Down. | Macro patterns (Cup & Handle, Saucer, Flag & Pole, Inv H&S) are **Manual / Advisory Tags** in V1 (`DEC-05`). |

## 4.3 Multi-Timeframe Style Matrix & 3-TF EMA Score (`STRAT-004` to `STRAT-007`)
- **`STRAT-004` (5 Runnable Styles):**
  1. **Trend / Investing (Cash):** Monthly Trend -> Weekly Momentum (`RSI(5) < 30`) -> Daily Execution (`ATR(5)` / `BB 20, 1.0 SD`).
  2. **Positional (Cash / Futures):** Weekly Trend -> Daily Momentum -> Daily / 1H Execution.
  3. **Swing (Core Futures):** Daily Trend -> 1H / Daily Momentum -> 1H / Daily Execution.
  4. **Day Trading (Intraday):** 1H / 2H Trend -> 15m Momentum -> 3m / 15m Execution *(Options buying/writing is **Regime Alert Only** in V1; see `STRAT-006` / `DEC-06`)*.
  5. **Scalping (Intraday Futures):** 15m Trend -> 5m Momentum -> 1m / 3m Execution.
- **`STRAT-005` (3-TF EMA Scoring Matrix 0–3 & Modified BB Parity):** Score `1` per timeframe (Monthly, Weekly, Daily) if price holds above `EMA(20) > EMA(50)` with no bearish crossover. `Score = 3` routes to F&O + Cash; `Score = 1–2` routes to Cash **only when `Monthly == 1`** (else `EXCLUDED`); `Score = 0` excluded. `Modified BB (20, 1.0 SD)` uses population SD (`ddof=0`, TradingView parity) with `ADX(14) >= 20` guard and `FULL_ATH` / `HIGH_52W` / `HIGH_120D` extreme tags.
- **`STRAT-006` (Options Out-of-Scope Boundary):** V1 **MUST NOT** simulate or stage Options contracts (lacks strike/expiry selection, bid-ask spread, Greeks, and SPAN margin). Intraday 1H/2H `ADX < 20` vs `> 25` is surfaced strictly as a directional regime banner.
- **`STRAT-007` (Tax Separation):** Personal income-tax brackets (e.g., LTCG vs F&O business slab) are informational guidance only and **MUST NOT** override deterministic signal qualification.

## 4.4 13-Tier Statistical Risk Management Matrix & Circuit Breaker (`RISK-001` to `RISK-007`)
> **Honest Statistical Labeling (`RISK-001`):** The 13-tier table below is an **Owner-Specified Heuristic Sizing Matrix** (preserved verbatim from the owner's Upsurge/Sahil reference). Independent recomputation confirms `OAS = 10 × Quit`, `OBS = 100 / OAS` (rounded to 2 decimals, e.g., `1/520 = 0.1923% -> 0.19%`), simple linear drawdown `Quit × (1/OAS) = 10.00%`, and geometric compounded drawdown `9.52%–9.57%` **ONLY under idealized assumptions** (zero overnight gaps, zero slippage/costs, stationary win rate, uncorrelated positions). It is **NOT** a mathematically guaranteed drawdown cap in live markets.

| Accuracy | Indifferent (1.0R) | Alert (Audit) | React (0.5R) | Quit (Lock) | Table OBS (%) | Exact `100/OAS` (%) | OAS (`10×Quit`) | R (per ₹1 Cr) |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **81%** | 4 | 5 | 7 | 8 | 1.25% | 1.2500% | 80 | ₹1,25,000 |
| **76%** | 4 | 6 | 8 | 10 | 1.00% | 1.0000% | 100 | ₹1,00,000 |
| **71%** | 4 | 7 | 9 | 11 | 0.91% | 0.9091% | 110 | ₹90,909 |
| **66%** | 5 | 8 | 10 | 14 | 0.71% | 0.7143% | 140 | ₹71,429 |
| **61%** | 6 | 8 | 11 | 15 | 0.67% | 0.6667% | 150 | ₹66,667 |
| **56%** | 6 | 9 | 12 | 17 | 0.59% | 0.5882% | 170 | ₹58,824 |
| **51%** | 7 | 10 | 13 | 20 | 0.50% | 0.5000% | 200 | ₹50,000 |
| **46%** | 8 | 11 | 15 | 23 | 0.43% | 0.4348% | 230 | ₹43,478 |
| **41%** | 9 | 13 | 17 | 25 | 0.40% | 0.4000% | 250 | ₹40,000 |
| **36%** | 10 | 15 | 20 | 35 | 0.29% | 0.2857% | 350 | ₹28,571 |
| **31%** | 12 | 17 | 23 | 39 | 0.26% | 0.2564% | 390 | ₹25,641 |
| **26%** | 14 | 20 | 27 | 42 | 0.24% | 0.2381% | 420 | ₹23,810 |
| **21% (Default)** | **16** | **24** | **33** | **52** | **0.19%** | **0.1923%** | **520** | **₹19,231** |

- **`RISK-002` (30-Loss Sample Rule):** Until `logged_losses_count >= 30` closed losing trades for a `(strategy_key, style_profile)`, accuracy **MUST** stay locked at `21%` (`DEC-03`).
- **`RISK-003` (Sizing Formula & Portfolio Caps):**
  - Cash Equities: `qty = floor((Capital / OAS * size_multiplier) / abs(Entry - SL))` (subject to `max_notional_pct` and `max_concurrent_positions` in `config.yaml`).
  - Futures: `lots = min(2, floor((Capital / OAS * size_multiplier) / (abs(Entry - SL) * lot_size)))`. If `lots == 0`, reject trade as oversized for account capital (`DEC-04`).
- **`RISK-004` (State Machine & Persistence):** State transitions (`INDIFFERENT -> ALERT -> REACT (0.5R) -> QUIT (0.0R Hard Lock)`) **MUST** persist in SQLite `risk_state` + `risk_audit_log` across restarts. A single winning trade resets `current_loss_streak = 0` only from `INDIFFERENT`/`ALERT`; unlocking `QUIT` **MUST** require an explicit logged CAPA review note (`POST /api/v1/risk/unlock-capa`).
- **`RISK-005` (2-Lot Split & Odd-Lot Handling):** Book Lot 1 (`floor(total_qty / 2)` for Cash, `1 lot` for 2-lot Futures) at `1:1–2:1 R:R` or Upper Modified BB (`20 SMA + 1.0 SD`). Single-lot fallback skips split and trails directly (`DEC-04`).
- **`RISK-006` (Breakeven-Trailed Stop — Residual Risk Disclosure):** Once Lot 1 exits and a new 5–20 bar base or higher pivotal low forms, ratchet Lot 2 SL to `max(current_sl, entry_price, pivotal_low - 1.0 * ATR(5))` (mirrored for Shorts). Documentation and UI **MUST** label this **`Breakeven-Trailed Stop`** (NEVER "zero risk" or "risk-free"), because overnight gaps, slippage, and statutory charges still create residual loss risk.
- **`RISK-007` (Official NSE Clearing Margin vs. 1R Stop-Loss Risk Separation):** Position sizing enforces **both** exchange margin affordability and `1R` stop-loss risk limits cleanly across segments (`docs/SOURCE_REGISTER.md` `SRC-12`, `SRC-13`):
  - **F&O Futures (`FNO`):** Upfront margin uses official NSE Clearing `FOVOLT` SPAN + ELM (`Index: max(9.30%, 6*sqrt(2)*sigma*100) + 2.00% >= 11.30%`; `Stocks: max(14.20%, 6*sqrt(2)*sigma*100) + 3.50% >= 17.70%`, fallback `20.0%` baseline offline). Rejects with `INSUFFICIENT_MARGIN_FOR_1_LOT` if `1-lot margin > capital`; keeps `OVERSIZED_FOR_ACCOUNT_CAPITAL` when margin is affordable (`1-lot margin <= capital`) but `1-lot SL risk > 1R`.
  - **Cash Equities (`CASH`):** Delivery (`CNC`) requires `100.0%` funding (bounded by `max_notional_pct`), while exposing official `C_VAR1` SEBI upfront reference `max(20.0%, VaR + ELM)`.
  - **`DEC-02` Mode Selection:** `CONSERVATIVE` (`Capital / OAS`) remains V1 default in API/UI while allowing explicit `DEDICATED_RISK` (`Capital / Quit`) override in Paper Trade sizing & staging.
