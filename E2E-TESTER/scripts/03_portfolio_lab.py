"""Pillar 3 — Statistical Significance, Regime Splits & Portfolio Blend Lab.

Consumes EXACT real trade CSVs saved by Pillar 2 under E2E-TESTER/exports/trades/
(zero re-simulation mismatches, zero hardcoded footnotes, zero synthetic data).

Outputs:
- E2E-TESTER/exports/stats_summary.csv
- E2E-TESTER/reports/03_PORTFOLIO_LAB.md
"""

from __future__ import annotations

import csv
import math
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.backtest.metrics import TradeRecordForAudit, compute_12_metric_audit  # noqa: E402

E2E_ROOT = REPO_ROOT / "E2E-TESTER"
REPORTS_DIR = E2E_ROOT / "reports"
EXPORTS_DIR = E2E_ROOT / "exports"
TRADES_DIR = EXPORTS_DIR / "trades"

BOOT_RUNS = 5000
MC_RUNS = 2000
LIQUID_BEES_ANNUAL_YIELD = 0.065  # Conservative 6.5% p.a. idle-cash benchmark for comparison
REGIMES: tuple[tuple[str, str, str], ...] = (
    ("2015-2019", "2015-01-01", "2019-12-31"),
    ("2020-2021", "2020-01-01", "2021-12-31"),
    ("2022-2023", "2022-01-01", "2023-12-31"),
    ("2024-2026", "2024-01-01", "2026-12-31"),
)


def _benjamini_hochberg(pvals: list[float]) -> list[float]:
    m = len(pvals)
    if m == 0:
        return []
    order = np.argsort(pvals)
    qvals = np.empty(m, dtype=np.float64)
    prev = 1.0
    for rank_rev in range(m - 1, -1, -1):
        idx = int(order[rank_rev])
        rank = rank_rev + 1
        q = min(prev, pvals[idx] * m / rank)
        qvals[idx] = q
        prev = q
    return [float(x) for x in qvals]


def _bootstrap_pf(nets: np.ndarray, rng: np.random.Generator, n_boot: int = BOOT_RUNS) -> dict[str, Any]:
    n = len(nets)
    if n < 2:
        return {"median": None, "ci_lo": None, "ci_hi": None, "p_gt_1": None}
    wins = np.where(nets > 0.0, nets, 0.0)
    losses = np.where(nets < 0.0, -nets, 0.0)
    pfs = np.empty(n_boot, dtype=np.float64)
    batch = 500
    pos = 0
    while pos < n_boot:
        b = min(batch, n_boot - pos)
        idx = rng.integers(0, n, size=(b, n))
        sw = wins[idx].sum(axis=1)
        sl = losses[idx].sum(axis=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.where(sl > 0.0, sw / sl, np.where(sw > 0.0, np.inf, 0.0))
        pfs[pos : pos + b] = ratio
        pos += b

    finite = pfs[np.isfinite(pfs)]
    p_gt_1 = float((pfs > 1.0).mean())
    if len(finite) == 0:
        return {"median": "inf", "ci_lo": "inf", "ci_hi": "inf", "p_gt_1": round(p_gt_1, 4)}
    med = float(np.median(pfs))
    lo, hi = np.quantile(pfs, [0.025, 0.975])
    return {
        "median": "inf" if not math.isfinite(med) else round(med, 3),
        "ci_lo": "inf" if not math.isfinite(lo) else round(float(lo), 3),
        "ci_hi": "inf" if not math.isfinite(hi) else round(float(hi), 3),
        "p_gt_1": round(p_gt_1, 4),
    }


def _mc_drawdown(nets: np.ndarray, init_cap: float, rng: np.random.Generator, n_runs: int = MC_RUNS) -> dict[str, Any]:
    n = len(nets)
    if n < 2 or init_cap <= 0:
        return {"p95_max_dd_pct": 0.0, "ruin_prob_pct": 0.0}
    max_dds = np.empty(n_runs, dtype=np.float64)
    ruins = 0
    for i in range(n_runs):
        perm = rng.permutation(nets)
        eq = init_cap + np.cumsum(perm)
        if np.any(eq <= 0.0):
            ruins += 1
        peaks = np.maximum.accumulate(np.maximum(np.concatenate(([init_cap], eq)), 1e-6))[1:]
        dds = (eq - peaks) / peaks * 100.0
        max_dds[i] = float(dds.min())
    p95_dd = float(np.quantile(max_dds, 0.05))  # 5th percentile is worst 95% drawdown
    return {
        "p95_max_dd_pct": round(p95_dd, 2),
        "ruin_prob_pct": round(ruins / n_runs * 100.0, 2),
    }


def _pf_numeric(nets: np.ndarray) -> tuple[str, float]:
    w = float(nets[nets > 0.0].sum())
    l = float(np.abs(nets[nets < 0.0]).sum())
    if l > 0.0:
        v = w / l
        return f"{v:.2f}", v
    if w > 0.0:
        return "inf", float("inf")
    return "0.00", 0.0


def _admit_cap5(df: pd.DataFrame, max_concurrent: int = 5) -> pd.DataFrame:
    if df.empty:
        return df
    work = df.sort_values(["entry_time_utc", "exit_time_utc", "symbol"]).reset_index(drop=True)
    active: list[str] = []
    keep_idx: list[int] = []
    for i, row in work.iterrows():
        ent = str(row["entry_time_utc"])
        active = [x for x in active if x > ent]
        if len(active) >= max_concurrent:
            continue
        active.append(str(row["exit_time_utc"]))
        keep_idx.append(int(i))
    return work.iloc[keep_idx].reset_index(drop=True)


def _daily_pnl_series(df: pd.DataFrame, start_s: str, end_s: str) -> pd.Series:
    idx = pd.bdate_range(start_s, end_s)
    s = pd.Series(0.0, index=idx)
    if df.empty:
        return s
    ex = pd.to_datetime(df["exit_time_utc"].astype(str).str[:10])
    grp = df.groupby(ex)["net_pnl"].sum()
    for dt_k, val in grp.items():
        pos = idx.searchsorted(dt_k)
        pos = min(int(pos), len(idx) - 1)
        s.iloc[pos] += float(val)
    return s


def _blend_eval(
    name: str,
    legs: list[tuple[str, float, pd.DataFrame]],
    total_cap: float,
    start_s: str,
    end_s: str,
) -> dict[str, Any]:
    """Blend 2 or 3 strategies by scaling each leg's P&L to its allocated capital share."""
    idx = pd.bdate_range(start_s, end_s)
    total_daily = pd.Series(0.0, index=idx)
    deployed_daily = pd.Series(0.0, index=idx)
    total_trades = 0
    wins = 0
    sum_w = 0.0
    sum_l = 0.0
    for _, weight, leg_df in legs:
        # Assume leg_df was generated at total_cap OR scale proportionally to weight
        scaled_pnl = leg_df["net_pnl"].to_numpy(dtype=np.float64) * weight
        total_trades += len(scaled_pnl)
        wins += int((scaled_pnl > 0.0).sum())
        sum_w += float(scaled_pnl[scaled_pnl > 0.0].sum())
        sum_l += float(np.abs(scaled_pnl[scaled_pnl < 0.0]).sum())
        sub = leg_df.copy()
        sub["net_pnl"] = scaled_pnl
        total_daily += _daily_pnl_series(sub, start_s, end_s)
        for _, r in sub.iterrows():
            i0 = min(int(idx.searchsorted(pd.Timestamp(str(r["entry_time_utc"])[:10]))), len(idx) - 1)
            i1 = min(int(idx.searchsorted(pd.Timestamp(str(r["exit_time_utc"])[:10]))), len(idx) - 1)
            if i1 < i0:
                i1 = i0
            deployed_daily.iloc[i0 : i1 + 1] += float(r["deployed_inr"]) * weight

    eq = total_cap + total_daily.cumsum().to_numpy(dtype=np.float64)
    peaks = np.maximum.accumulate(np.maximum(eq, 1e-6))
    max_dd = float(((eq - peaks) / peaks * 100.0).min())
    net_tot = float(total_daily.sum())
    years = max(1.0, (date.fromisoformat(end_s) - date.fromisoformat(start_s)).days / 365.25)
    cagr = (((total_cap + net_tot) / total_cap) ** (1.0 / years) - 1.0) * 100.0 if total_cap + net_tot > 0 else -100.0
    # Add idle-cash LiquidBees yield on undeployed cash
    idle_daily = np.maximum(0.0, total_cap - deployed_daily.to_numpy(dtype=np.float64))
    idle_yield = float(idle_daily.sum() * (LIQUID_BEES_ANNUAL_YIELD / 252.0))
    net_with_idle = net_tot + idle_yield
    cagr_idle = (((total_cap + net_with_idle) / total_cap) ** (1.0 / years) - 1.0) * 100.0 if total_cap + net_with_idle > 0 else -100.0
    prev_eq = np.concatenate(([total_cap], eq[:-1]))
    drets = total_daily.to_numpy(dtype=np.float64) / np.where(prev_eq > 0, prev_eq, 1.0)
    sd = float(np.std(drets, ddof=1)) if len(drets) >= 2 else 0.0
    sharpe = (float(np.mean(drets)) / sd * math.sqrt(252.0)) if sd > 1e-12 else 0.0
    pf_s = f"{sum_w / sum_l:.2f}" if sum_l > 0 else ("inf" if sum_w > 0 else "0.00")
    avg_util = float(deployed_daily.mean() / total_cap * 100.0) if total_cap > 0 else 0.0
    return {
        "name": name,
        "capital": int(total_cap),
        "trades": total_trades,
        "wr_pct": round(wins / total_trades * 100.0, 1) if total_trades else 0.0,
        "pf": pf_s,
        "net_pnl": round(net_tot, 0),
        "cagr_pct": round(cagr, 2),
        "idle_yield_est": round(idle_yield, 0),
        "cagr_with_idle_pct": round(cagr_idle, 2),
        "avg_util_pct": round(avg_util, 1),
        "max_dd_pct": round(max_dd, 2),
        "sharpe": round(sharpe, 2),
    }


def main() -> int:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    lb_path = EXPORTS_DIR / "matrix_leaderboard.csv"
    if not lb_path.exists():
        print(f"ERROR: Missing Pillar 2 leaderboard at {lb_path}")
        return 1

    lb_df = pd.read_csv(lb_path)
    rng = np.random.default_rng(42)

    stats_rows: list[dict[str, Any]] = []
    raw_pvals: list[float] = []
    pval_indices: list[int] = []
    edge_flags: list[str] = []
    cap5_frames: dict[str, pd.DataFrame] = {}

    for _, row in lb_df.iterrows():
        cid = str(row["combo_id"])
        init_cap = float(row["capital"])
        t_csv = TRADES_DIR / f"{cid}.csv"
        if not t_csv.exists():
            continue
        tdf = pd.read_csv(t_csv)
        c5 = _admit_cap5(tdf, max_concurrent=5)
        cap5_frames[cid] = c5
        n = len(c5)
        if n == 0:
            continue

        # 12-metric audit verification
        audit_recs = [
            TradeRecordForAudit(
                direction=str(r["direction"]),
                gross_pnl=float(r["gross_pnl"]),
                total_charges=float(r["total_charges"]),
                net_pnl=float(r["net_pnl"]),
                realized_r=float(r["realized_r"]),
            )
            for _, r in c5.iterrows()
        ]
        m12 = compute_12_metric_audit(audit_recs)
        nets = c5["net_pnl"].to_numpy(dtype=np.float64)
        wins_n = int((nets > 0).sum())
        losses_n = int((nets < 0).sum())
        if losses_n == 0 and wins_n > 0 and m12.profit_factor is None:
            edge_flags.append(f"`{cid}`: {wins_n}W/0L -> `compute_12_metric_audit().profit_factor` returned `None` (no `inf` guard).")

        pf_str, _ = _pf_numeric(nets)
        entry: dict[str, Any] = {
            "combo_id": cid,
            "strategy": str(row["strategy"]),
            "segment": str(row["segment"]),
            "timeframe": str(row["timeframe"]),
            "profile": str(row["profile"]),
            "direction": str(row["direction"]),
            "capital_label": str(row["capital_label"]),
            "capital": int(init_cap),
            "cap5_trades": n,
            "wr_pct": round(m12.win_rate_pct, 2),
            "pf": pf_str,
            "mean_pnl": round(m12.mean_trade_pnl, 2),
            "median_pnl": round(m12.median_trade_pnl, 2),
            "mean_r": round(m12.mean_trade_r, 4),
            "skewness": m12.skewness,
            "cv_status": m12.cv_status,
            "wilcoxon_stat": None,
            "wilcoxon_p": None,
            "bh_q": None,
            "fdr_pass_5pct": False,
            "boot_pf_med": None,
            "boot_pf_ci_lo": None,
            "boot_pf_ci_hi": None,
            "boot_p_pf_gt_1": None,
            "mc_p95_max_dd_pct": None,
            "mc_ruin_prob_pct": None,
        }

        if n >= 20 and np.any(nets != 0.0):
            w_res = stats.wilcoxon(nets, alternative="greater", zero_method="wilcox")
            p_val = float(w_res.pvalue)
            entry["wilcoxon_stat"] = round(float(w_res.statistic), 2)
            entry["wilcoxon_p"] = round(p_val, 6)
            raw_pvals.append(p_val)
            pval_indices.append(len(stats_rows))

            boot = _bootstrap_pf(nets, rng, n_boot=BOOT_RUNS)
            entry["boot_pf_med"] = boot["median"]
            entry["boot_pf_ci_lo"] = boot["ci_lo"]
            entry["boot_pf_ci_hi"] = boot["ci_hi"]
            entry["boot_p_pf_gt_1"] = boot["p_gt_1"]

            mc = _mc_drawdown(nets, init_cap, rng, n_runs=MC_RUNS)
            entry["mc_p95_max_dd_pct"] = mc["p95_max_dd_pct"]
            entry["mc_ruin_prob_pct"] = mc["ruin_prob_pct"]

        # Regime splits
        for reg_lbl, rs, re_s in REGIMES:
            ent_dates = c5["entry_time_utc"].astype(str).str[:10]
            sub = c5[(ent_dates >= rs) & (ent_dates <= re_s)]
            sn = len(sub)
            if sn == 0:
                entry[f"r_{reg_lbl}_n"] = 0
                entry[f"r_{reg_lbl}_pf"] = "N/A"
                entry[f"r_{reg_lbl}_net"] = 0.0
            else:
                snets = sub["net_pnl"].to_numpy(dtype=np.float64)
                spf_s, _ = _pf_numeric(snets)
                entry[f"r_{reg_lbl}_n"] = sn
                entry[f"r_{reg_lbl}_pf"] = spf_s
                entry[f"r_{reg_lbl}_net"] = round(float(snets.sum()), 0)

        stats_rows.append(entry)

    # Apply Benjamini-Hochberg FDR across ALL tested combos (m = len(raw_pvals))
    qvals = _benjamini_hochberg(raw_pvals)
    for idx_in_rows, qv in zip(pval_indices, qvals, strict=True):
        stats_rows[idx_in_rows]["bh_q"] = round(qv, 6)
        stats_rows[idx_in_rows]["fdr_pass_5pct"] = bool(qv < 0.05)

    # Save stats_summary.csv
    stats_csv = EXPORTS_DIR / "stats_summary.csv"
    if stats_rows:
        cols = list(stats_rows[0].keys())
        with open(stats_csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            w.writerows(stats_rows)

    fdr_passers = [r for r in stats_rows if r["fdr_pass_5pct"]]
    fdr_passers.sort(key=lambda r: (float(r["bh_q"] or 1.0), -float(r["mean_r"] or 0.0)))

    # Select distinct top 1Cr strategy-segment combos for correlation & blend lab
    unique_top: list[dict[str, Any]] = []
    seen_base: set[str] = set()
    pool = fdr_passers if fdr_passers else sorted(
        [r for r in stats_rows if r["cap5_trades"] >= 20],
        key=lambda r: float(r["wilcoxon_p"] if r["wilcoxon_p"] is not None else 1.0),
    )
    for r in pool:
        base = r["combo_id"].rsplit("__", 1)[0]
        if base in seen_base or r["capital_label"] != "1Cr":
            continue
        seen_base.add(base)
        unique_top.append(r)
        if len(unique_top) >= 5:
            break

    corr_md: list[str] = []
    if len(unique_top) >= 2:
        monthly_map: dict[str, pd.Series] = {}
        for r in unique_top:
            ds = _daily_pnl_series(cap5_frames[r["combo_id"]], "2015-01-01", "2026-12-29")
            monthly_map[r["combo_id"]] = ds.resample("ME").sum()
        corr_df = pd.DataFrame(monthly_map).corr().round(2)
        hdr = "| combo_id | " + " | ".join(f"`{c}`" for c in corr_df.columns) + " |"
        sep = "|---|" + "---|" * len(corr_df.columns)
        corr_md.extend([hdr, sep])
        for idx_c in corr_df.index:
            vals = " | ".join(f"{corr_df.loc[idx_c, col]:.2f}" for col in corr_df.columns)
            corr_md.append(f"| `{idx_c}` | {vals} |")

    # Realistic 2-combo and 3-combo blends at 5L, 10L, 1Cr
    blend_rows: list[dict[str, Any]] = []
    for cap_lbl, cap_val in (("5L", 500_000.0), ("10L", 1_000_000.0), ("1Cr", 10_000_000.0)):
        cands = [
            f"master_mtf_custom__CASH__1D__pos__L__{cap_lbl}",
            f"gfs_standard__CASH__1D__pos__L__{cap_lbl}",
            f"sahil_5param__CASH__1D__pos__L__{cap_lbl}",
        ]
        avail = [c for c in cands if c in cap5_frames and not cap5_frames[c].empty]
        if len(avail) >= 2:
            blend_rows.append(
                _blend_eval(
                    f"2-Combo CASH (50/50): {avail[0].split('__')[0]} + {avail[1].split('__')[0]}",
                    [(avail[0], 0.5, cap5_frames[avail[0]]), (avail[1], 0.5, cap5_frames[avail[1]])],
                    cap_val,
                    "2015-01-01",
                    "2026-12-29",
                )
            )
        if len(avail) == 3:
            blend_rows.append(
                _blend_eval(
                    "3-Combo CASH (40/35/25): master_mtf + gfs_std + sahil_5param",
                    [
                        (avail[0], 0.40, cap5_frames[avail[0]]),
                        (avail[1], 0.35, cap5_frames[avail[1]]),
                        (avail[2], 0.25, cap5_frames[avail[2]]),
                    ],
                    cap_val,
                    "2015-01-01",
                    "2026-12-29",
                )
            )
        # Also include LiquidBees-only baseline for direct comparison
        years = (date(2026, 12, 29) - date(2015, 1, 1)).days / 365.25
        lb_net = cap_val * ((1.0 + LIQUID_BEES_ANNUAL_YIELD) ** years - 1.0)
        blend_rows.append(
            {
                "name": "Baseline: 100% LiquidBees (~6.5% p.a. pre-tax)",
                "capital": int(cap_val),
                "trades": 0,
                "wr_pct": 0.0,
                "pf": "N/A",
                "net_pnl": round(lb_net, 0),
                "cagr_pct": round(LIQUID_BEES_ANNUAL_YIELD * 100.0, 2),
                "idle_yield_est": round(lb_net, 0),
                "cagr_with_idle_pct": round(LIQUID_BEES_ANNUAL_YIELD * 100.0, 2),
                "avg_util_pct": 0.0,
                "max_dd_pct": 0.0,
                "sharpe": 0.0,
            }
        )

    now_iso = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    tested_m = len(raw_pvals)
    lines = [
        "# Pillar 3 — Statistical Significance & Portfolio Lab",
        "",
        f"- **Generated:** `{now_iso}`",
        f"- **Trade Source:** Exact real trade CSVs from `E2E-TESTER/exports/trades/` (`max_concurrent=5` chronological cap).",
        f"- **Combos Loaded:** `{len(stats_rows)}` | **Tested (`N >= 20`):** `{tested_m}` | **BH-FDR Pass (`q < 0.05`):** **`{len(fdr_passers)}`**",
        f"- **Resampling Specs:** Wilcoxon signed-rank (`H0: median net PnL <= 0`), BH-FDR across all `{tested_m}` tested combos, Bootstrap PF (`{BOOT_RUNS}` resamples), Monte Carlo DD (`{MC_RUNS}` trade-order shuffles).",
        f"- **Idle-Cash Benchmark Assumption:** `{LIQUID_BEES_ANNUAL_YIELD*100:.1f}%` p.a. pre-tax (LiquidBees proxy, stated explicitly).",
        "",
        "## 1. 12-Metric Audit Edge-Case Check",
        "",
    ]
    if edge_flags:
        lines.extend(f"- {ef}" for ef in edge_flags)
    else:
        lines.append("- No `wins > 0 / losses == 0` PF-null edge cases observed across executed Cap-5 combos.")

    lines.extend(
        [
            "",
            "## 2. FDR-Passing Combos (`BH q < 0.05`, `cap5_trades >= 20`)",
            "",
        ]
    )
    if fdr_passers:
        lines.extend(
            [
                "| combo_id | N | WR% | PF | Mean R | Wilcoxon p | BH q | Boot PF [95% CI] | P(PF>1) | MC p95 DD% | Ruin% |",
                "|---|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|",
            ]
        )
        for r in fdr_passers:
            lines.append(
                f"| `{r['combo_id']}` | {r['cap5_trades']} | {r['wr_pct']:.1f} | {r['pf']} | {r['mean_r']:+.3f} "
                f"| {r['wilcoxon_p']:.5f} | {r['bh_q']:.5f} | {r['boot_pf_med']} [{r['boot_pf_ci_lo']}, {r['boot_pf_ci_hi']}] "
                f"| {r['boot_p_pf_gt_1']:.3f} | {r['mc_p95_max_dd_pct']:.2f} | {r['mc_ruin_prob_pct']:.2f} |"
            )
    else:
        lines.append("- **0 combos passed BH-FDR `q < 0.05`.** Top lowest-`p` combos shown below for inspection.")

    lines.extend(
        [
            "",
            "## 3. All Tested Combos — Anti-Luck & Stability Summary (Top 30 by `wilcoxon_p`)",
            "",
            "| combo_id | N | PF | Mean R | p | BH q | FDR | P(PF>1) | 15-19 PF | 20-21 PF | 22-23 PF | 24-26 PF |",
            "|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|",
        ]
    )
    tested_sorted = sorted(
        [r for r in stats_rows if r["wilcoxon_p"] is not None],
        key=lambda r: float(r["wilcoxon_p"]),
    )
    for r in tested_sorted[:30]:
        lines.append(
            f"| `{r['combo_id']}` | {r['cap5_trades']} | {r['pf']} | {r['mean_r']:+.3f} "
            f"| {r['wilcoxon_p']:.5f} | {r['bh_q']:.5f} | {'PASS' if r['fdr_pass_5pct'] else 'FAIL'} "
            f"| {r['boot_p_pf_gt_1']:.3f} | {r['r_2015-2019_pf']} ({r['r_2015-2019_n']}) "
            f"| {r['r_2020-2021_pf']} ({r['r_2020-2021_n']}) | {r['r_2022-2023_pf']} ({r['r_2022-2023_n']}) "
            f"| {r['r_2024-2026_pf']} ({r['r_2024-2026_n']}) |"
        )

    lines.extend(["", "## 4. Monthly Return Correlation Matrix (Top Distinct `1Cr` Combos)", ""])
    lines.extend(corr_md if corr_md else ["- Insufficient combos with `>= 20` trades for correlation matrix."])

    lines.extend(
        [
            "",
            "## 5. Blended Portfolios vs. LiquidBees Baseline (`5L` / `10L` / `1Cr`)",
            "",
            "| Portfolio | Capital (₹) | Trades | WR% | PF | Net PnL (₹) | CAGR% | Est Idle Yield (₹) | CAGR+Idle% | Avg Util% | MaxDD% | Sharpe |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for b in blend_rows:
        lines.append(
            f"| {b['name']} | {b['capital']:,} | {b['trades']} | {b['wr_pct']:.1f} | {b['pf']} "
            f"| {b['net_pnl']:,.0f} | {b['cagr_pct']:.2f} | {b['idle_yield_est']:,.0f} | {b['cagr_with_idle_pct']:.2f} "
            f"| {b['avg_util_pct']:.1f} | {b['max_dd_pct']:.2f} | {b['sharpe']:.2f} |"
        )

    out_md = REPORTS_DIR / "03_PORTFOLIO_LAB.md"
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[P3] Wrote {out_md} ({len(lines)} lines) | FDR passers={len(fdr_passers)}/{tested_m}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
