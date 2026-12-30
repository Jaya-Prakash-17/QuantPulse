# Pillar 3 — Statistical Significance & Portfolio Lab

- **Generated:** `2026-12-30 18:56:04 UTC`
- **Trade Source:** Exact real trade CSVs from `E2E-TESTER/exports/trades/` (`max_concurrent=5` chronological cap).
- **Combos Loaded:** `83` | **Tested (`N >= 20`):** `76` | **BH-FDR Pass (`q < 0.05`):** **`0`**
- **Resampling Specs:** Wilcoxon signed-rank (`H0: median net PnL <= 0`), BH-FDR across all `76` tested combos, Bootstrap PF (`5000` resamples), Monte Carlo DD (`2000` trade-order shuffles).
- **Idle-Cash Benchmark Assumption:** `6.5%` p.a. pre-tax (LiquidBees proxy, stated explicitly).

## 1. 12-Metric Audit Edge-Case Check

- `sahil_5param__FUT__1D__pos__L__5L`: 1W/0L -> `compute_12_metric_audit().profit_factor` returned `None` (no `inf` guard).
- `sahil_5param__FUT__1D__pos__B__5L`: 1W/0L -> `compute_12_metric_audit().profit_factor` returned `None` (no `inf` guard).

## 2. FDR-Passing Combos (`BH q < 0.05`, `cap5_trades >= 20`)

- **0 combos passed BH-FDR `q < 0.05`.** Top lowest-`p` combos shown below for inspection.

## 3. All Tested Combos — Anti-Luck & Stability Summary (Top 30 by `wilcoxon_p`)

| combo_id | N | PF | Mean R | p | BH q | FDR | P(PF>1) | 15-19 PF | 20-21 PF | 22-23 PF | 24-26 PF |
|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|
| `adx_3atr_swing__CASH__1D__pos__L__1Cr` | 318 | 1.28 | +0.142 | 0.00208 | 0.06141 | FAIL | 0.976 | 1.00 (128) | 2.28 (57) | 2.43 (50) | 0.79 (83) |
| `adx_3atr_swing__CASH__1D__pos__L__10L` | 318 | 1.28 | +0.138 | 0.00270 | 0.06141 | FAIL | 0.979 | 0.99 (128) | 2.27 (57) | 2.45 (50) | 0.79 (83) |
| `adx_3atr_swing__CASH__1D__pos__L__5L` | 318 | 1.27 | +0.134 | 0.00353 | 0.06141 | FAIL | 0.977 | 0.98 (128) | 2.25 (57) | 2.44 (50) | 0.78 (83) |
| `sahil_5param__CASH__1D__ti__L__1Cr` | 232 | 1.30 | +0.140 | 0.00402 | 0.06141 | FAIL | 0.966 | 1.01 (51) | 1.68 (45) | 1.61 (45) | 1.16 (91) |
| `gfs_standard__CASH__1D__pos__L__1Cr` | 279 | 1.50 | +0.160 | 0.00464 | 0.06141 | FAIL | 0.998 | 1.54 (83) | 1.71 (78) | 1.80 (45) | 1.10 (73) |
| `sahil_5param__CASH__1D__ti__L__10L` | 232 | 1.29 | +0.135 | 0.00485 | 0.06141 | FAIL | 0.964 | 1.01 (51) | 1.67 (45) | 1.61 (45) | 1.15 (91) |
| `gfs_standard__CASH__1D__pos__L__10L` | 279 | 1.48 | +0.156 | 0.00660 | 0.06414 | FAIL | 0.996 | 1.53 (83) | 1.69 (78) | 1.79 (45) | 1.08 (73) |
| `sahil_5param__CASH__1D__ti__L__5L` | 232 | 1.28 | +0.130 | 0.00675 | 0.06414 | FAIL | 0.955 | 1.00 (51) | 1.66 (45) | 1.61 (45) | 1.13 (91) |
| `gfs_standard__CASH__1D__pos__L__5L` | 279 | 1.47 | +0.151 | 0.01028 | 0.08361 | FAIL | 0.997 | 1.53 (83) | 1.67 (78) | 1.77 (45) | 1.07 (73) |
| `sahil_5param__CASH__1D__pos__L__1Cr` | 251 | 1.24 | +0.121 | 0.01100 | 0.08361 | FAIL | 0.942 | 1.07 (89) | 1.54 (52) | 2.22 (40) | 0.85 (70) |
| `sahil_5param__CASH__1D__pos__L__10L` | 251 | 1.24 | +0.118 | 0.01235 | 0.08534 | FAIL | 0.938 | 1.06 (89) | 1.54 (52) | 2.21 (40) | 0.84 (70) |
| `sahil_5param__CASH__1D__pos__L__5L` | 251 | 1.24 | +0.116 | 0.01431 | 0.09063 | FAIL | 0.938 | 1.05 (89) | 1.54 (52) | 2.20 (40) | 0.84 (70) |
| `gfs_advance__CASH__1D__pos__L__1Cr` | 300 | 1.20 | +0.085 | 0.04656 | 0.27221 | FAIL | 0.918 | 1.20 (97) | 1.78 (61) | 1.37 (64) | 0.74 (78) |
| `gfs_advance__CASH__1D__pos__L__10L` | 300 | 1.19 | +0.081 | 0.05149 | 0.27951 | FAIL | 0.903 | 1.19 (97) | 1.76 (61) | 1.36 (64) | 0.74 (78) |
| `gfs_advance__CASH__1D__pos__L__5L` | 300 | 1.18 | +0.076 | 0.05781 | 0.29292 | FAIL | 0.894 | 1.18 (97) | 1.74 (61) | 1.35 (64) | 0.73 (78) |
| `gfs_standard__FUT__1D__pos__L__1Cr` | 279 | 1.41 | +0.118 | 0.09140 | 0.43414 | FAIL | 0.989 | 1.46 (83) | 1.57 (78) | 1.69 (45) | 1.07 (73) |
| `master_mtf_custom__CASH__1D__pos__L__1Cr` | 224 | 1.44 | +0.123 | 0.15179 | 0.67857 | FAIL | 0.983 | 0.81 (83) | 1.58 (59) | 4.42 (33) | 1.36 (49) |
| `master_mtf_custom__CASH__1D__pos__L__10L` | 224 | 1.42 | +0.119 | 0.17834 | 0.75300 | FAIL | 0.978 | 0.80 (83) | 1.57 (59) | 4.37 (33) | 1.34 (49) |
| `master_mtf_custom__CASH__1D__pos__L__5L` | 224 | 1.40 | +0.114 | 0.20122 | 0.80490 | FAIL | 0.975 | 0.79 (83) | 1.55 (59) | 4.33 (33) | 1.32 (49) |
| `range_retest__CASH__1D__pos__L__1Cr` | 288 | 1.02 | +0.008 | 0.34220 | 1.00000 | FAIL | 0.558 | 0.79 (126) | 1.17 (37) | 2.00 (48) | 0.88 (77) |
| `gfs_advance__FUT__1D__pos__L__1Cr` | 300 | 1.06 | +0.023 | 0.34887 | 1.00000 | FAIL | 0.642 | 0.98 (97) | 1.59 (61) | 1.19 (64) | 0.70 (78) |
| `range_retest__CASH__1D__pos__L__10L` | 288 | 1.01 | +0.004 | 0.37252 | 1.00000 | FAIL | 0.534 | 0.79 (126) | 1.16 (37) | 2.00 (48) | 0.87 (77) |
| `range_retest__CASH__1D__pos__L__5L` | 288 | 1.00 | +0.000 | 0.40640 | 1.00000 | FAIL | 0.502 | 0.78 (126) | 1.15 (37) | 1.97 (48) | 0.86 (77) |
| `range_retest__FUT__1D__pos__L__10L` | 28 | 1.92 | +0.405 | 0.44209 | 1.00000 | FAIL | 0.886 | 0.55 (20) | inf (1) | 6.47 (6) | inf (1) |
| `adx_3atr_swing__FUT__1D__pos__L__1Cr` | 316 | 1.13 | +0.057 | 0.44787 | 1.00000 | FAIL | 0.835 | 0.81 (128) | 2.26 (55) | 2.14 (50) | 0.71 (83) |
| `master_mtf_custom__FUT__1D__pos__L__1Cr` | 224 | 1.35 | +0.086 | 0.51027 | 1.00000 | FAIL | 0.949 | 0.70 (83) | 1.42 (59) | 4.45 (33) | 1.41 (49) |
| `sahil_5param__OPT_ITM_1__1D__pos__L__5L` | 71 | 2.07 | +0.607 | 0.51371 | 1.00000 | FAIL | 0.984 | N/A (0) | 2.04 (36) | 2.04 (28) | 2.26 (7) |
| `sahil_5param__FUT__1D__pos__L__1Cr` | 251 | 1.07 | +0.029 | 0.55560 | 1.00000 | FAIL | 0.683 | 0.89 (89) | 1.33 (52) | 2.14 (40) | 0.71 (70) |
| `sahil_5param__OPT_ATM__1D__pos__L__5L` | 85 | 1.96 | +0.585 | 0.60622 | 1.00000 | FAIL | 0.985 | N/A (0) | 1.48 (41) | 2.55 (35) | 1.61 (9) |
| `sahil_5param__OPT_ATM__1D__pos__L__10L` | 100 | 1.69 | +0.446 | 0.64992 | 1.00000 | FAIL | 0.973 | N/A (0) | 1.13 (46) | 2.41 (38) | 1.33 (16) |

## 4. Monthly Return Correlation Matrix (Top Distinct `1Cr` Combos)

| combo_id | `adx_3atr_swing__CASH__1D__pos__L__1Cr` | `sahil_5param__CASH__1D__ti__L__1Cr` | `gfs_standard__CASH__1D__pos__L__1Cr` | `sahil_5param__CASH__1D__pos__L__1Cr` | `gfs_advance__CASH__1D__pos__L__1Cr` |
|---|---|---|---|---|---|
| `adx_3atr_swing__CASH__1D__pos__L__1Cr` | 1.00 | 0.22 | 0.23 | 0.12 | 0.25 |
| `sahil_5param__CASH__1D__ti__L__1Cr` | 0.22 | 1.00 | 0.15 | 0.31 | 0.08 |
| `gfs_standard__CASH__1D__pos__L__1Cr` | 0.23 | 0.15 | 1.00 | 0.07 | 0.23 |
| `sahil_5param__CASH__1D__pos__L__1Cr` | 0.12 | 0.31 | 0.07 | 1.00 | 0.10 |
| `gfs_advance__CASH__1D__pos__L__1Cr` | 0.25 | 0.08 | 0.23 | 0.10 | 1.00 |

## 5. Blended Portfolios vs. LiquidBees Baseline (`5L` / `10L` / `1Cr`)

| Portfolio | Capital (₹) | Trades | WR% | PF | Net PnL (₹) | CAGR% | Est Idle Yield (₹) | CAGR+Idle% | Avg Util% | MaxDD% | Sharpe |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2-Combo CASH (50/50): master_mtf_custom + gfs_standard | 500,000 | 503 | 41.4 | 1.44 | 325,152 | 4.27 | 266,443 | 6.73 | 34.0 | -15.34 | 0.82 |
| 3-Combo CASH (40/35/25): master_mtf + gfs_std + sahil_5param | 500,000 | 754 | 42.8 | 1.37 | 312,410 | 4.13 | 241,087 | 6.41 | 40.3 | -10.87 | 0.85 |
| Baseline: 100% LiquidBees (~6.5% p.a. pre-tax) | 500,000 | 0 | 0.0 | N/A | 563,998 | 6.50 | 563,998 | 6.50 | 0.0 | 0.00 | 0.00 |
| 2-Combo CASH (50/50): master_mtf_custom + gfs_standard | 1,000,000 | 503 | 41.4 | 1.46 | 674,527 | 4.39 | 531,846 | 6.82 | 34.1 | -15.09 | 0.84 |
| 3-Combo CASH (40/35/25): master_mtf + gfs_std + sahil_5param | 1,000,000 | 754 | 42.8 | 1.38 | 645,579 | 4.24 | 480,943 | 6.49 | 40.4 | -10.85 | 0.87 |
| Baseline: 100% LiquidBees (~6.5% p.a. pre-tax) | 1,000,000 | 0 | 0.0 | N/A | 1,127,995 | 6.50 | 1,127,995 | 6.50 | 0.0 | 0.00 | 0.00 |
| 2-Combo CASH (50/50): master_mtf_custom + gfs_standard | 10,000,000 | 503 | 41.4 | 1.47 | 6,936,092 | 4.49 | 5,309,414 | 6.89 | 34.2 | -14.85 | 0.86 |
| 3-Combo CASH (40/35/25): master_mtf + gfs_std + sahil_5param | 10,000,000 | 754 | 42.8 | 1.39 | 6,636,603 | 4.34 | 4,797,763 | 6.56 | 40.6 | -10.77 | 0.89 |
| Baseline: 100% LiquidBees (~6.5% p.a. pre-tax) | 10,000,000 | 0 | 0.0 | N/A | 11,279,953 | 6.50 | 11,279,953 | 6.50 | 0.0 | 0.00 | 0.00 |
