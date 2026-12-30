# Phase 0 — Mandatory Real-Data Pre-Flight Report

- **Generated:** `2026-12-30 18:09:01 UTC`
- **Overall Gate:** **PASS**
- **Repo Root:** `D:\QuantPulse\QuantPluse`
- **Git Branch:** `quant-tester`
- **Git HEAD:** `1a2ff3f45883bb68741c2b1fa540f974eb3cf5c9`
- **Modified Tracked Files Outside `E2E-TESTER/`:** `0`
- **Untracked Files Outside `E2E-TESTER/`:** `1`

## 1. Real Data Lake Coverage

| Path | Exists | Files | Total MB | Min Date | Max Date | Read Errors |
|---|---|---:|---:|---|---|---:|
| `data\parquet\NSE\CASH\15m` | True | 2 | 2.75 | 2020-01-01 | 2026-06-03 | 0 |
| `data\parquet\NSE\CASH\1D` | True | 3533 | 126.48 | 2015-01-01 | 2026-12-30 | 0 |
| `data\parquet\NSE\CASH\1H` | True | 223 | 25.65 | 2020-01-01 | 2026-12-24 | 0 |
| `data\parquet\NSE\CASH\1M` | True | 3533 | 27.68 | 2015-01-01 | 2026-12-30 | 0 |
| `data\parquet\NSE\CASH\1W` | True | 3533 | 46.00 | 2015-01-01 | 2026-12-30 | 0 |
| `data\parquet\NSE\FNO\15m` | True | 2 | 2.75 | 2020-01-01 | 2026-06-03 | 0 |
| `data\parquet\NSE\FNO\1D` | True | 313 | 23.29 | 2015-01-01 | 2026-12-29 | 0 |
| `data\parquet\NSE\FNO\1H` | True | 223 | 25.65 | 2020-01-01 | 2026-12-24 | 0 |
| `data\parquet\NSE\FNO\1M` | True | 313 | 3.04 | 2015-01-01 | 2026-12-01 | 0 |
| `data\parquet\NSE\FNO\1W` | True | 313 | 6.52 | 2015-01-01 | 2026-12-28 | 0 |
| `data\parquet\BSE\CASH\15m` | True | 1 | 0.82 | 2022-09-01 | 2026-06-03 | 0 |
| `data\parquet\BSE\CASH\1D` | True | 1 | 0.03 | 2022-09-01 | 2026-06-03 | 0 |
| `data\parquet\BSE\CASH\1H` | True | 1 | 0.23 | 2022-09-01 | 2026-06-03 | 0 |
| `data\parquet\BSE\CASH\1M` | True | 1 | 0.01 | 2022-09-01 | 2026-06-01 | 0 |
| `data\parquet\BSE\CASH\1W` | True | 1 | 0.01 | 2022-09-01 | 2026-06-01 | 0 |
| `data\parquet\BSE\FNO\15m` | True | 1 | 0.82 | 2022-09-01 | 2026-06-03 | 0 |
| `data\parquet\BSE\FNO\1D` | True | 1 | 0.03 | 2022-09-01 | 2026-06-03 | 0 |
| `data\parquet\BSE\FNO\1H` | True | 1 | 0.23 | 2022-09-01 | 2026-06-03 | 0 |
| `data\parquet\BSE\FNO\1M` | True | 1 | 0.01 | 2022-09-01 | 2026-06-01 | 0 |
| `data\parquet\BSE\FNO\1W` | True | 1 | 0.01 | 2022-09-01 | 2026-06-01 | 0 |
| `data\options\NSE\FNO` | True | 324 | 143.89 | 2020-01-01 | 2026-12-29 | 0 |

- `data/options/latest_fno_options.parquet`: exists=`True`, size=`0.44 MB`
- `data/quantpulse.db`: exists=`True`, size=`28.38 MB`

## 2. Hardware & Toolchain

- **Total RAM:** `15.68 GB`
- **Available RAM:** `3.42 GB` (78.2% used)
- **Repo Drive Free Disk (`D:`):** `19.61 GB`
- **Home Drive Free Disk (`C:`):** `271.24 GB`
- **Python:** `3.13.7 (tags/v3.13.7:bcee1c3, Aug 14 2025, 14:15:11) [MSC v.1944 64 bit (AMD64)]`
- **Node:** `v25.9.0`
- **npm:** `11.12.1`
- **`frontend/package.json`:** exists=`True`
- **`frontend/dist/index.html`:** exists=`True`

## 3. Gate Failures & Warnings

- Failures: `0`
- **WARN:** Pre-existing untracked files outside E2E-TESTER/: ['?? scripts/run_executive_audit.py']
