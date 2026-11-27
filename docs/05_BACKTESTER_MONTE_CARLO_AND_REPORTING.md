# Volume 5: Backtesting Engine, Effective-Dated Indian Cost Model & Monte Carlo Lab

**Version:** `2.0.0` | **Last Verified:** `2026-11-26`

## 5.1 Bias Controls & Execution Realism (`BT-001` to `BT-003`)
- **`BT-001` (Explicit Bias Disclosures & Controls):**
  - *Look-Ahead Bias:* Prevented via `htf.bar_close_time <= exec_bar.bar_close_time` (`STRAT-002`).
  - *Same-Bar Ambiguity:* If both Stop-Loss and Target fall inside the same bar's `[Low, High]` range, the engine **MUST** adopt the **conservative worst-case fill order** (Stop-Loss hit before Target) unless lower-timeframe bars resolve sequence.
  - *Gap-Through Stops:* If `Open < SL` (Long) or `Open > SL` (Short), fill at `Open` minus/plus slippage, NEVER at the idealized SL price.
  - *Survivorship & Corporate Actions:* V1 backtest reports **MUST** display an explicit warning banner whenever run on a current constituent watchlist (survivorship bias) or unadjusted historical prices.
- **`BT-002` (Reproducibility Freeze):** Every `backtest_runs` record **MUST** freeze `strategy_version`, `engine_version`, `data_hash` (SHA-256 of input Parquet metadata), `cost_schedule_version`, `random_seed`, and full `properties_json`.
- **`BT-003` (2-Lot Lifecycle Replay):** Must simulate Long & Short Buy-Stop/Sell-Stop/Limit fills, Lot 1 partial exit, Breakeven-Trailed Stop ratchet, and `Pivotal_Low/High +/- 1 ATR` runner exit.

## 5.2 Effective-Dated Indian Cost & Slippage Schedule (`BT-004`)
> **Verified `2026-11-26` (`SRC-06`):** Union Budget 2026 revised F&O STT effective **April 1, 2026** (Futures sell `0.05%`, Options sell premium `0.15%`). Cost schedules **MUST** be stored in `config/cost_schedules.yaml` keyed by `effective_from` date, exchange (`NSE`/`BSE`), segment, and side — never hardcoded as permanent constants.

| Charge Component | NSE Cash Delivery (`2026-04-01`) | NSE Cash Intraday (`2026-04-01`) | NSE Equity Futures (`2026-04-01`) | NSE Equity Options *(V2)* (`2026-04-01`) |
| :--- | :--- | :--- | :--- | :--- |
| **Groww Brokerage** | Lower of ₹20 or 0.1% (min ₹5)/order | Lower of ₹20 or 0.1%/order | Flat ₹20 / order | Flat ₹20 / order |
| **STT** | `0.10%` Buy & Sell | `0.025%` Sell only | **`0.05%` Sell only** *(Budget 2026)* | **`0.15%` Sell premium** *(Budget 2026)* |
| **Exchange Txn (NSE)** | `0.00297%` | `0.00297%` | `0.00173%` | `0.03503%` on premium |
| **SEBI Turnover + IPFT** | ₹10/Cr (`0.0001%`) + NSE IPFT | ₹10/Cr + IPFT | ₹10/Cr + IPFT | ₹10/Cr + IPFT |
| **Stamp Duty (Buy)** | `0.015%` | `0.003%` | `0.002%` | `0.003%` |
| **GST** | `18%` on (Brokerage + Exch + SEBI + IPFT) | `18%` | `18%` | `18%` |
| **Slippage (Editable)** | Default `2 Ticks` (ticks / ₹ / `%`) | Default `2 Ticks` | Default `2 Ticks` | Default `0.5%` |

*Note: All rates above are user-tweakable in the Backtest Lab Cost Drawer; DP charges (~₹16.5+GST on delivery sell) are included as an optional configurable line item.*

## 5.3 TradingView-Style 4-Tab Report & Exact 12-Metric P&L Audit (`BT-005`)
Backtest API returns 4 tabs (`Overview`, `Performance Summary` split `All | Long | Short`, `List of Trades`, `Properties`) plus **all 12 enumerated Sahil P&L Audit metrics** with defined edge cases:
1. **Total Contracts / Trades (`N`):** Count of closed trades.
2. **Win Rate (`Win %`):** `N_win / N * 100` (`0.0` if `N == 0`).
3. **Average Gain:** Mean net PnL of winning trades (`0.0` if `N_win == 0`).
4. **Average Loss:** Mean absolute net PnL of losing trades (`0.0` if `N_loss == 0`).
5. **Gain-to-Loss Ratio:** `Avg_Gain / Avg_Loss` (`NULL` if `Avg_Loss == 0`; target `> 1.5`).
6. **Max Gain & Max Loss:** Largest single-trade net profit and largest single-trade net loss.
7. **Profit Factor:** `Sum(Wins) / abs(Sum(Losses))` (`NULL` if zero losses).
8. **Mean Trade PnL (`μ`)** and **Median Trade PnL** (`₹` and `R`).
9. **Sample Standard Deviation (`σ`):** `ddof=1` (`NULL` if `N < 2`).
10. **Sample Skewness (`g1`):** Fisher-Pearson adjusted skewness (`scipy.stats.skew(bias=False)` / exact formula; `NULL` if `N < 3` or `σ == 0`; target `> +0.5`, strong `> +1.0`).
11. **Coefficient of Variation (`CV`):** `σ / μ` when `μ > 0`; return `NULL` / `"Negative Mean"` if `μ <= 0` (never misreport negative CV as good; target `< 10`, strong `< 5`).
12. **Expense Ratio:** `Total_Charges / Gross_Profit * 100` (and `% of Net_Profit` when `Net_Profit > 0`; target `< 10%`).

## 5.4 Seeded Monte Carlo Simulation Specification (`BT-006`)
- **Method:** **Bootstrap with replacement** (default, tests streak/drawdown uncertainty) + optional **Permutation / Shuffle** toggle (preserves exact terminal return, tests path-order drawdown).
- **Inputs:** `n_runs = 10000` (configurable `1,000–25,000`), explicit `random_seed` (stored in `backtest_runs`), sampling unit = closed trade `R`-multiple sequence, path-dependent sizing (`fixed_R` or `compounded_OBS`).
- **Outputs (Honest Labeling):** 5th/25th/50th/75th/95th percentile equity bands, 95th/99th percentile Max Drawdown, and **simulated empirical probabilities** (NEVER "exact probabilities") of encountering `Alert`, `React`, and `Quit` consecutive-loss streaks under the i.i.d. trade assumption.
