"""Standalone CASH-ONLY Healed F&O-220 Core & Risk-Scaling Simulation (5L / 10L / 1Cr).

Exact Cash Delivery (`segment="CASH"`, LONG-only, NO leverage, NO pledged collateral)
counterpart to `run_fut_next_month_premium_sim.py` across the identical Healed F&O-220
equity universe (2015-01-01..2026-12-28) using the April 1, 2026 NSE Cash Delivery cost
schedule (0.10% buy & sell STT, Rs 15.93 DP charge per sell incl. GST, NSE txn, SEBI,
stamp duty, GST).

Tests 4 engines x 2 risk modes (`STD_1R` vs `SCALED_2R`) x 3 capitals (`5L`, `10L`, `1Cr`)
= 24 scenarios, evaluated under both Cap-5 (20% max cash/position) and Cap-10 (10% max
cash/position) so concurrent positions never exceed 100% cash.

Outputs (gitignored under ``data/exports/cash_fno220_core_5L_10L_1Cr/``):
- ``scenarios/<01..24>_<5L|10L|1Cr>_<STD_1R|SCALED_2R>_<strategy>_<param_slug>_LONG.xlsx``
- ``CASH_FNO220_CORE_LEADERBOARD.xlsx``
- ``leaderboard.csv``
- ``CASH_FNO220_CORE_SUMMARY.md``
"""

from __future__ import annotations

import csv
import gc
import heapq
import math
import sys
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from scipy import stats

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.backtest.cost_engine import IndianCostEngine  # noqa: E402
from backend.app.backtest.engine import (  # noqa: E402
    BacktestEngine,
    SimulatedBacktestTrade,
    _prepare_closed_htf,
)
from backend.app.indicators.technical import atr  # noqa: E402
from backend.app.risk.matrix import RiskCapitalMode  # noqa: E402
from backend.app.storage.parquet_store import clear_parquet_cache, read_candles  # noqa: E402
from backend.app.strategy.regime_gate import (  # noqa: E402
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import SahilParams, StyleProfile  # noqa: E402
from backend.data.corporate_actions import INDEX_YFINANCE_MAP  # noqa: E402
from backend.data.heal_engine import resolve_active_fno_universe  # noqa: E402

OUT_DIR = REPO_ROOT / "data" / "exports" / "cash_fno220_core_5L_10L_1Cr"
SCENARIOS_DIR = OUT_DIR / "scenarios"
OUT_LEADERBOARD_XLSX = OUT_DIR / "CASH_FNO220_CORE_LEADERBOARD.xlsx"
OUT_LEADERBOARD_CSV = OUT_DIR / "leaderboard.csv"
OUT_SUMMARY_MD = OUT_DIR / "CASH_FNO220_CORE_SUMMARY.md"
FUT_BENCH_CSV = (
    REPO_ROOT / "data" / "exports" / "fut_next_month_1pct_5L_10L_1Cr" / "leaderboard.csv"
)

START_DATE = date(2015, 1, 1)
END_DATE = date(2026, 12, 28)

CAPITAL_TIERS: tuple[tuple[str, float], ...] = (
    ("5L", 500_000.0),
    ("10L", 1_000_000.0),
    ("1Cr", 10_000_000.0),
)

_NON_EQUITY_INDICES: frozenset[str] = frozenset(
    {
        "NIFTY",
        "BANKNIFTY",
        "FINNIFTY",
        "MIDCPNIFTY",
        "NIFTYFPI",
        "NIFTYNXT50",
        "SENSEX",
        "BANKEX",
        "INDIAVIX",
        *INDEX_YFINANCE_MAP.keys(),
    }
)

_REGIME_SLICES: tuple[tuple[str, str, str], ...] = (
    ("2015-2019", "2015-01-01", "2019-12-31"),
    ("2020-2023", "2020-01-01", "2023-12-31"),
    ("2024-2026", "2024-01-01", "2026-12-28"),
)

_Z_ALPHA_1S = 1.6448536269514722
_Z_BETA_80 = 0.8416212335729143
_Z_PWR_SUM = _Z_ALPHA_1S + _Z_BETA_80


@dataclass(frozen=True, slots=True)
class CoreStrategyDef:
    strat_id: str
    strategy_key: str
    param_slug: str
    params: dict[str, Any]
    run_capitals: tuple[float, ...]


def build_core_strategies() -> list[CoreStrategyDef]:
    mmc_base: dict[str, Any] = {
        "sl_mode": "daily_swing_low",
        "swing_lookback": 5,
        "sl_buffer_atr": 0.25,
        "min_sl_pct": 3.0,
        "max_sl_pct": 8.0,
        "runner_trail_mode": "daily_swing_low",
        "candle_tier_filter": "TIER_1",
        "candle_confirm_mode": "high_break_stop",
        "regime_gate_enabled": True,
        "regime_gate_mode": "ema_20_50_200",
        "block_opposing_divergence": True,
        "skip_last_15m_entries": True,
        "skip_midday_chop": True,
        "morning_only_entries": False,
        "use_ranked_patterns": True,
        "adx_min": 25.0,
        "adx_max": 75.0,
        "lot1_rr": 2.0,
    }
    gfs_base: dict[str, Any] = {
        "sl_mode": "daily_swing_low",
        "swing_lookback": 5,
        "sl_buffer_atr": 0.25,
        "min_sl_pct": 3.0,
        "max_sl_pct": 8.0,
        "runner_trail_mode": "daily_swing_low",
        "lot1_rr": 2.0,
        "regime_gate_enabled": True,
        "regime_gate_mode": "ema_50_200",
        "block_opposing_divergence": True,
        "candle_tier_filter": "OFF",
        "candle_confirm_mode": "high_break_stop",
        "use_ranked_patterns": True,
    }
    return [
        CoreStrategyDef(
            strat_id="testb",
            strategy_key="master_mtf_custom",
            param_slug="testb_sl3_t1_exp",
            params=dict(mmc_base),
            run_capitals=(250_000.0, 500_000.0, 1_000_000.0, 5_000_000.0, 10_000_000.0),
        ),
        CoreStrategyDef(
            strat_id="atrtrail",
            strategy_key="master_mtf_custom",
            param_slug="sl3_t1_ema50200_atrtrail",
            params={
                **mmc_base,
                "runner_trail_mode": "atr_pivot",
                "regime_gate_mode": "ema_50_200",
            },
            run_capitals=(500_000.0, 1_000_000.0, 10_000_000.0),
        ),
        CoreStrategyDef(
            strat_id="gfs_std",
            strategy_key="gfs_standard",
            param_slug="gfs_default_sl3_ema50200",
            params=dict(gfs_base),
            run_capitals=(250_000.0, 500_000.0, 1_000_000.0, 5_000_000.0, 10_000_000.0),
        ),
    ]


def _resolve_healed_fno_220() -> tuple[list[str], list[str]]:
    full = resolve_active_fno_universe()
    skipped = sorted(s for s in full if s in _NON_EQUITY_INDICES)
    eqs = sorted(s for s in full if s not in _NON_EQUITY_INDICES)
    return eqs, skipped


def _size_and_cost_trade(
    t: SimulatedBacktestTrade,
    cost_engine: IndianCostEngine,
    *,
    strat_tag: str,
    cap_base: float,
    risk_pct: float | None,
    max_alloc_pct: float,
) -> dict[str, Any] | None:
    """Re-size and cost a Cash Delivery trade strictly respecting cash allocation cap.

    When ``risk_pct is None`` (STD_1R), retains the engine's DEDICATED_RISK quantity
    unless ``position_value > cap_base * max_alloc_pct`` (enforced strictly for Cap-10
    10% per-slot cash funding). When ``risk_pct`` is provided (SCALED_2R = 0.02),
    sizes to ``floor(cap_base * risk_pct / stop_dist)`` capped by
    ``floor(cap_base * max_alloc_pct / entry_price)``.
    """
    entry_px = float(t.entry_price)
    if entry_px <= 0.0:
        return None
    entry_dt = date.fromisoformat(t.entry_time_utc[:10])
    exit_dt = date.fromisoformat(t.exit_time_utc[:10])
    hold_days = max(0, (exit_dt - entry_dt).days)
    per_unit_risk = max(0.05, abs(entry_px - float(t.initial_sl)))
    max_qty = math.floor((cap_base * max_alloc_pct) / entry_px)

    if risk_pct is None:
        raw_qty = int(t.total_qty)
        capped_by_alloc = raw_qty > max_qty
        qty = min(raw_qty, max_qty)
        planned_r = float(t.planned_r_rupees)
    else:
        raw_qty_risk = math.floor((cap_base * risk_pct) / per_unit_risk)
        capped_by_alloc = raw_qty_risk > max_qty
        qty = min(raw_qty_risk, max_qty)
        planned_r = cap_base * risk_pct

    if qty <= 0:
        return None

    # Exact fast-path when quantity matches engine output unchanged
    if qty == t.total_qty:
        gross_pnl = round(t.gross_pnl, 2)
        charges = round(t.total_charges, 2)
        net_pnl = round(t.net_pnl, 2)
        r_mult = round(net_pnl / planned_r, 4) if planned_r > 0 else round(t.realized_r, 4)
        acct_diff = round(abs((gross_pnl - charges) - net_pnl), 4)
        return {
            "trade_id": t.trade_id,
            "strat_tag": strat_tag,
            "symbol": t.symbol,
            "entry_date": entry_dt.isoformat(),
            "exit_date": exit_dt.isoformat(),
            "hold_days": hold_days,
            "entry_price": round(entry_px, 4),
            "exit_price": round(float(t.lot2_exit_price), 4),
            "qty": qty,
            "position_value_inr": round(qty * entry_px, 2),
            "gross_pnl": gross_pnl,
            "charges": charges,
            "net_pnl": net_pnl,
            "r_multiple": r_mult,
            "exit_reason": t.exit_reason,
            "capped_by_alloc": capped_by_alloc,
            "acct_diff": acct_diff,
            "entry_time_utc": t.entry_time_utc,
            "exit_time_utc": t.exit_time_utc,
        }

    # Recompute split-lot quantities & exact April 2026 Cash Delivery statutory charges
    has_l1 = t.lot1_exit_price is not None and t.lot1_qty > 0
    if has_l1 and t.lot1_exit_price is not None and qty >= 2:
        l1_qty = qty // 2
        l2_qty = qty - l1_qty
        l1_px = float(t.lot1_exit_price)
        l2_px = float(t.lot2_exit_price)
        l1_dt = (
            date.fromisoformat(t.lot1_exit_time_utc[:10])
            if t.lot1_exit_time_utc
            else exit_dt
        )
        gross_raw = (l1_px - entry_px) * l1_qty + (l2_px - entry_px) * l2_qty
        separate = t.lot1_exit_time_utc is None or t.lot1_exit_time_utc != t.exit_time_utc
        if separate:
            exit_legs = [(l1_px, l1_qty, l1_dt), (l2_px, l2_qty, exit_dt)]
        else:
            w_px = (l1_px * l1_qty + l2_px * l2_qty) / qty
            exit_legs = [(w_px, qty, exit_dt)]
    else:
        l2_px = float(t.lot2_exit_price)
        gross_raw = (l2_px - entry_px) * qty
        exit_legs = [(l2_px, qty, exit_dt)]

    costs = cost_engine.compute_split_round_trip(
        direction="LONG",
        entry_price=entry_px,
        entry_date=entry_dt,
        total_qty=qty,
        exit_legs=exit_legs,
        segment="CASH",
        tick_size=0.05,
        exchange="NSE",
    )
    gross_pnl = round(gross_raw, 2)
    charges = round(costs.total_charges, 2)
    net_pnl = round(gross_pnl - charges, 2)
    r_mult = round(net_pnl / planned_r, 4) if planned_r > 0 else 0.0
    acct_diff = round(abs((gross_pnl - charges) - net_pnl), 4)

    return {
        "trade_id": t.trade_id,
        "strat_tag": strat_tag,
        "symbol": t.symbol,
        "entry_date": entry_dt.isoformat(),
        "exit_date": exit_dt.isoformat(),
        "hold_days": hold_days,
        "entry_price": round(entry_px, 4),
        "exit_price": round(float(t.lot2_exit_price), 4),
        "qty": qty,
        "position_value_inr": round(qty * entry_px, 2),
        "gross_pnl": gross_pnl,
        "charges": charges,
        "net_pnl": net_pnl,
        "r_multiple": r_mult,
        "exit_reason": t.exit_reason,
        "capped_by_alloc": capped_by_alloc,
        "acct_diff": acct_diff,
        "entry_time_utc": t.entry_time_utc,
        "exit_time_utc": t.exit_time_utc,
    }


def _compute_pf(nets: list[float]) -> float | None:
    if not nets:
        return None
    gw = sum(x for x in nets if x > 0.0)
    gl = sum(abs(x) for x in nets if x < 0.0)
    if gl > 0.0:
        return round(gw / gl, 4)
    return 999.0 if gw > 0.0 else None


def _compute_equity_curve(
    trades: list[dict[str, Any]],
    initial_capital: float,
) -> tuple[list[dict[str, Any]], float, float, float | None]:
    ordered = sorted(
        trades,
        key=lambda t: (
            str(t["exit_time_utc"]),
            str(t["symbol"]),
            str(t["strat_tag"]),
            int(t["trade_id"]),
        ),
    )
    eq = initial_capital
    peak = initial_capital
    max_dd = 0.0
    curve: list[dict[str, Any]] = []
    returns: list[float] = []
    for idx, tr in enumerate(ordered, start=1):
        prev_eq = eq
        net = float(tr["net_pnl"])
        eq = max(0.0, eq + net)
        if prev_eq > 0.0:
            returns.append(net / prev_eq)
        peak = max(peak, eq)
        dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
        max_dd = max(max_dd, dd)
        curve.append(
            {
                "trade_num": idx,
                "exit_date": str(tr["exit_date"]),
                "symbol": str(tr["symbol"]),
                "strat_tag": str(tr["strat_tag"]),
                "net_pnl": round(net, 2),
                "equity": round(eq, 2),
                "peak_equity": round(peak, 2),
                "drawdown_pct": round(dd, 4),
            }
        )
    sharpe: float | None = None
    if len(returns) >= 2:
        arr = np.asarray(returns, dtype=np.float64)
        std = float(np.std(arr, ddof=1))
        if std > 1e-12:
            # Annualize by average closed trades per year (approx 11.87 yrs)
            ann_factor = math.sqrt(max(1.0, len(returns) / 11.87))
            sharpe = round(float(np.mean(arr)) / std * ann_factor, 2)
    return curve, round(eq, 2), round(max_dd, 4), sharpe


def _filter_cap_n(trades: list[dict[str, Any]], max_concurrent: int) -> list[dict[str, Any]]:
    ordered = sorted(
        trades,
        key=lambda t: (
            str(t["entry_time_utc"]),
            str(t["symbol"]),
            str(t["strat_tag"]),
            int(t["trade_id"]),
        ),
    )
    active_exits: list[str] = []
    kept: list[dict[str, Any]] = []
    for tr in ordered:
        et = str(tr["entry_time_utc"])
        xt = str(tr["exit_time_utc"])
        while active_exits and active_exits[0] <= et:
            heapq.heappop(active_exits)
        if len(active_exits) < max_concurrent:
            heapq.heappush(active_exits, xt)
            kept.append(tr)
    return kept


def _compute_metrics(
    trades: list[dict[str, Any]],
    *,
    initial_capital: float,
    years: float,
) -> dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {
            "n": 0,
            "wr_pct": 0.0,
            "pf": None,
            "ex_top1_pf": None,
            "ex_top3_pf": None,
            "avg_r": 0.0,
            "avg_hold_days": 0.0,
            "gross_pnl": 0.0,
            "charges": 0.0,
            "charges_pct_of_gross": None,
            "net_pnl": 0.0,
            "cagr_pct": 0.0,
            "max_dd_pct": 0.0,
            "calmar": 0.0,
            "sharpe": None,
            "p_value_1s": None,
            "wr_z_score": None,
            "n_req_80pwr": None,
            "capped_pct": 0.0,
            "max_acct_diff": 0.0,
        }

    nets = [float(t["net_pnl"]) for t in trades]
    grosses = [float(t["gross_pnl"]) for t in trades]
    charges = [float(t["charges"]) for t in trades]
    r_vals = [float(t["r_multiple"]) for t in trades]
    holds = [float(t["hold_days"]) for t in trades]

    wins = [x for x in nets if x > 0.0]
    losses = [abs(x) for x in nets if x < 0.0]
    n_win, n_loss = len(wins), len(losses)
    wr_pct = round(n_win / n * 100.0, 2)
    pf = _compute_pf(nets)
    desc = sorted(nets, reverse=True)
    ex_top1_pf = _compute_pf(desc[1:]) if len(desc) > 1 else None
    ex_top3_pf = _compute_pf(desc[3:]) if len(desc) > 3 else None

    _, final_eq, max_dd_pct, sharpe = _compute_equity_curve(trades, initial_capital)
    cagr_pct = (
        round(((final_eq / initial_capital) ** (1.0 / years) - 1.0) * 100.0, 2)
        if years > 0.0 and final_eq > 0.0
        else (-100.0 if final_eq <= 0.0 else 0.0)
    )
    calmar = round(cagr_pct / max_dd_pct, 2) if max_dd_pct > 0.0 else 0.0

    gross_sum = round(sum(grosses), 2)
    chg_sum = round(sum(charges), 2)
    net_sum = round(sum(nets), 2)
    chg_pct = round(chg_sum / abs(gross_sum) * 100.0, 2) if abs(gross_sum) > 0.01 else None

    r_arr = np.asarray(r_vals, dtype=np.float64)
    mean_r = float(np.mean(r_arr))
    std_r = float(np.std(r_arr, ddof=1)) if n >= 2 else 0.0
    p_val_1s: float | None = None
    n_req: int | None = None
    if n >= 2 and std_r > 1e-12:
        t_res = stats.ttest_1samp(r_arr, popmean=0.0, alternative="greater")
        p_raw = float(t_res.pvalue)
        if math.isfinite(p_raw):
            p_val_1s = round(p_raw, 6)
        cohen_d = mean_r / std_r
        if cohen_d > 1e-6:
            n_req = math.ceil((_Z_PWR_SUM / cohen_d) ** 2)

    wr_z: float | None = None
    if n_win > 0 and n_loss > 0:
        avg_win = sum(wins) / n_win
        avg_loss = sum(losses) / n_loss
        payoff = avg_win / avg_loss if avg_loss > 0 else 0.0
        if payoff > 0.0:
            n_dec = n_win + n_loss
            p0 = 1.0 / (1.0 + payoff)
            denom = math.sqrt(n_dec * p0 * (1.0 - p0))
            if denom > 1e-12:
                wr_z = round((n_win - n_dec * p0) / denom, 3)

    capped_pct = round(sum(1 for t in trades if t["capped_by_alloc"]) / n * 100.0, 1)
    max_acct_diff = round(max(float(t["acct_diff"]) for t in trades), 4)
    return {
        "n": n,
        "wr_pct": wr_pct,
        "pf": pf,
        "ex_top1_pf": ex_top1_pf,
        "ex_top3_pf": ex_top3_pf,
        "avg_r": round(mean_r, 4),
        "avg_hold_days": round(float(np.mean(holds)), 1),
        "gross_pnl": gross_sum,
        "charges": chg_sum,
        "charges_pct_of_gross": chg_pct,
        "net_pnl": net_sum,
        "cagr_pct": cagr_pct,
        "max_dd_pct": round(max_dd_pct, 2),
        "calmar": calmar,
        "sharpe": sharpe,
        "p_value_1s": p_val_1s,
        "wr_z_score": wr_z,
        "n_req_80pwr": n_req,
        "capped_pct": capped_pct,
        "max_acct_diff": max_acct_diff,
    }


def _style_header(ws: Any, row_idx: int = 1, fill_hex: str = "1E293B") -> None:
    fill = PatternFill(start_color=fill_hex, end_color=fill_hex, fill_type="solid")
    font = Font(bold=True, color="FFFFFF")
    for cell in ws[row_idx]:
        cell.fill = fill
        cell.font = font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _autosize_columns(ws: Any, max_width: int = 34) -> None:
    for col_idx, col_cells in enumerate(ws.columns, start=1):
        width = 10
        for cell in col_cells[:200]:
            val = "" if cell.value is None else str(cell.value)
            width = max(width, min(max_width, len(val) + 2))
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def _write_scenario_xlsx(
    path: Path,
    summary_row: dict[str, Any],
    trades: list[dict[str, Any]],
    regime_rows: list[dict[str, Any]],
    cap5_curve: list[dict[str, Any]],
    cap10_curve: list[dict[str, Any]],
) -> None:
    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "Summary"
    ws_sum.append(["Metric / Field", "Value"])
    _style_header(ws_sum, 1)
    for k, v in [
        ("Scenario #", summary_row["idx"]),
        ("Scenario Stem", summary_row["scenario_stem"]),
        ("Capital Tier", summary_row["cap_label"]),
        ("Initial Capital (INR)", summary_row["initial_capital"]),
        ("Risk Mode", summary_row["risk_mode"]),
        ("Strategy Key", summary_row["strategy_key"]),
        ("Param Slug", summary_row["param_slug"]),
        ("Data Span", f"{summary_row['data_start_date']}..{summary_row['data_end_date']}"),
        ("Span Years", summary_row["span_years"]),
        ("Universe", "Healed F&O-220 Equities in NSE/CASH/1D"),
        ("Leverage / Yield", "100% Cash-Funded (0% borrowing, 0% idle yield)"),
        ("Cost Schedule", "2026-04-01 Cash Delivery (0.10% Buy/Sell STT, Rs 15.93 DP/sell)"),
        ("Closed Trades (N)", summary_row["n"]),
        ("Win Rate %", summary_row["wr_pct"]),
        ("Profit Factor (All)", summary_row["pf"]),
        ("Avg R", summary_row["avg_r"]),
        ("Avg Hold Days", summary_row["avg_hold_days"]),
        ("Gross P&L (INR)", summary_row["gross_pnl"]),
        ("Total Charges (INR)", summary_row["charges"]),
        ("Charges % of |Gross|", summary_row["charges_pct_of_gross"]),
        ("Net P&L (INR)", summary_row["net_pnl"]),
        ("CAGR % (All Trades)", summary_row["cagr_pct"]),
        ("% Trades Hit 20% Alloc Cap", summary_row["capped_20_pct"]),
        (
            "Cap-5 (20% max/pos) N / PF / CAGR / MaxDD / Sharpe / Calmar",
            f"{summary_row['cap5_n']} / {summary_row['cap5_pf']} / "
            f"{summary_row['cap5_cagr_pct']}% / -{summary_row['cap5_max_dd_pct']}% / "
            f"{summary_row['cap5_sharpe']} / {summary_row['cap5_calmar']}",
        ),
        (
            "Cap-10 (10% max/pos) N / PF / CAGR / MaxDD / Sharpe / Calmar",
            f"{summary_row['cap10_n']} / {summary_row['cap10_pf']} / "
            f"{summary_row['cap10_cagr_pct']}% / -{summary_row['cap10_max_dd_pct']}% / "
            f"{summary_row['cap10_sharpe']} / {summary_row['cap10_calmar']}",
        ),
        ("One-Sided t-test p-value", summary_row["p_value_1s"]),
        ("Binomial WR z-score", summary_row["wr_z_score"]),
        ("80%-Power N_req", summary_row["n_req_80pwr"]),
        ("Ex-Top-1 PF", summary_row["ex_top1_pf"]),
        ("Ex-Top-3 PF", summary_row["ex_top3_pf"]),
        ("Blocked by Capital Sizing", summary_row["blocked_by_capital_sizing"]),
        ("Max Accounting Diff |Gross-Chg-Net|", summary_row["max_acct_diff"]),
        (
            "Survivorship Bias Disclosure",
            "Replays current active Healed F&O-220 equities in NSE/CASH/1D "
            "(delisted stocks excluded; CASH/1D/PATANJALI carries pre-IBC 2020-01-27 gap).",
        ),
    ]:
        ws_sum.append([k, v])
    _autosize_columns(ws_sum, 56)

    ws_tr = wb.create_sheet("Trade_Log")
    tr_cols = [
        "symbol",
        "strat_tag",
        "entry_date",
        "exit_date",
        "hold_days",
        "entry_price",
        "exit_price",
        "qty",
        "position_value_inr",
        "gross_pnl",
        "charges",
        "net_pnl",
        "r_multiple",
        "exit_reason",
        "capped_by_alloc",
        "acct_diff",
    ]
    ws_tr.append(tr_cols)
    _style_header(ws_tr, 1)
    for t in trades:
        ws_tr.append([t[c] for c in tr_cols])
    ws_tr.freeze_panes = "A2"
    _autosize_columns(ws_tr, 22)

    ws_reg = wb.create_sheet("Regime_Breakdown")
    reg_cols = [
        "regime",
        "window",
        "scope",
        "n",
        "wr_pct",
        "pf",
        "avg_r",
        "net_pnl",
        "max_dd_pct",
    ]
    ws_reg.append(reg_cols)
    _style_header(ws_reg, 1)
    for r in regime_rows:
        ws_reg.append([r[c] for c in reg_cols])
    _autosize_columns(ws_reg, 22)

    eq_cols = [
        "trade_num",
        "exit_date",
        "symbol",
        "strat_tag",
        "net_pnl",
        "equity",
        "peak_equity",
        "drawdown_pct",
    ]
    for title, curve in (("Cap5_Equity_Curve", cap5_curve), ("Cap10_Equity_Curve", cap10_curve)):
        ws_eq = wb.create_sheet(title)
        ws_eq.append(eq_cols)
        _style_header(ws_eq, 1)
        for pt in curve:
            ws_eq.append([pt[c] for c in eq_cols])
        ws_eq.freeze_panes = "A2"
        _autosize_columns(ws_eq, 18)

    wb.save(path)


def _fmt_pf(v: Any) -> str:
    return "-" if v is None else f"{float(v):.2f}"


def _fmt_p(v: Any) -> str:
    return "-" if v is None else f"{float(v):.4f}"


def _fmt_pct(v: Any) -> str:
    return "-" if v is None else f"{float(v):.2f}%"


def _load_futures_1cr_benchmark() -> dict[tuple[str, str], dict[str, str]]:
    out: dict[tuple[str, str], dict[str, str]] = {}
    if not FUT_BENCH_CSV.is_file():
        return out
    with FUT_BENCH_CSV.open("r", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            if row["mode"] == "NEAR_MONTH_CONTROL" and row["cap_label"] == "1Cr":
                out[(row["strategy_key"], row["param_slug"])] = row
    return out


def _write_master_outputs(
    rows: list[dict[str, Any]],
    skipped_indices: list[str],
    eq_count: int,
    total_sec: float,
) -> None:
    csv_cols = list(rows[0].keys()) if rows else []
    with OUT_LEADERBOARD_CSV.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=csv_cols)
        writer.writeheader()
        writer.writerows(rows)

    wb = Workbook()
    ws_lb = wb.active
    ws_lb.title = "Leaderboard"
    lb_cols = [
        "idx",
        "cap_label",
        "risk_mode",
        "strategy_key",
        "param_slug",
        "n",
        "wr_pct",
        "pf",
        "avg_r",
        "avg_hold_days",
        "charges_pct_of_gross",
        "net_pnl",
        "cagr_pct",
        "capped_20_pct",
        "cap5_n",
        "cap5_pf",
        "cap5_cagr_pct",
        "cap5_max_dd_pct",
        "cap5_calmar",
        "cap5_sharpe",
        "cap10_n",
        "cap10_pf",
        "cap10_cagr_pct",
        "cap10_max_dd_pct",
        "cap10_calmar",
        "cap10_sharpe",
        "n_2015_2019",
        "pf_2015_2019",
        "n_2020_2023",
        "pf_2020_2023",
        "n_2024_2026",
        "pf_2024_2026",
        "p_value_1s",
        "ex_top1_pf",
        "ex_top3_pf",
        "blocked_by_capital_sizing",
        "max_acct_diff",
    ]
    ws_lb.append(lb_cols)
    _style_header(ws_lb, 1)
    for r in rows:
        ws_lb.append([r[c] for c in lb_cols])
    ws_lb.freeze_panes = "A2"
    _autosize_columns(ws_lb, 22)

    by_key = {(r["strategy_key"], r["param_slug"], r["cap_label"], r["risk_mode"]): r for r in rows}
    uniq_groups: list[tuple[str, str, str]] = []
    for r in rows:
        g = (r["strategy_key"], r["param_slug"], r["cap_label"])
        if g not in uniq_groups:
            uniq_groups.append(g)

    ws_d = wb.create_sheet("Delta_STD_vs_SCALED2R")
    d_cols = [
        "cap_label",
        "strategy_key",
        "param_slug",
        "std_c5_cagr",
        "s2r_c5_cagr",
        "std_c5_pf",
        "s2r_c5_pf",
        "std_c5_dd",
        "s2r_c5_dd",
        "std_c10_cagr",
        "s2r_c10_cagr",
        "std_c10_pf",
        "s2r_c10_pf",
        "std_c10_dd",
        "s2r_c10_dd",
        "capped_20_pct_std",
        "capped_20_pct_s2r",
    ]
    ws_d.append(d_cols)
    _style_header(ws_d, 1)
    delta_rows: list[dict[str, Any]] = []
    for sk, slug, cap in uniq_groups:
        s1 = by_key[(sk, slug, cap, "STD_1R")]
        s2 = by_key[(sk, slug, cap, "SCALED_2R")]
        item = {
            "cap_label": cap,
            "strategy_key": sk,
            "param_slug": slug,
            "std_c5_cagr": s1["cap5_cagr_pct"],
            "s2r_c5_cagr": s2["cap5_cagr_pct"],
            "std_c5_pf": s1["cap5_pf"],
            "s2r_c5_pf": s2["cap5_pf"],
            "std_c5_dd": s1["cap5_max_dd_pct"],
            "s2r_c5_dd": s2["cap5_max_dd_pct"],
            "std_c10_cagr": s1["cap10_cagr_pct"],
            "s2r_c10_cagr": s2["cap10_cagr_pct"],
            "std_c10_pf": s1["cap10_pf"],
            "s2r_c10_pf": s2["cap10_pf"],
            "std_c10_dd": s1["cap10_max_dd_pct"],
            "s2r_c10_dd": s2["cap10_max_dd_pct"],
            "capped_20_pct_std": s1["capped_20_pct"],
            "capped_20_pct_s2r": s2["capped_20_pct"],
        }
        delta_rows.append(item)
        ws_d.append([item[c] for c in d_cols])
    _autosize_columns(ws_d, 20)

    fut_bench = _load_futures_1cr_benchmark()
    ws_cf = wb.create_sheet("Cash_vs_Futures_1Cr")
    cf_cols = [
        "strategy_key",
        "param_slug",
        "cash_n",
        "cash_pf",
        "cash_c5_cagr",
        "cash_c5_dd",
        "cash_c10_cagr",
        "cash_c10_dd",
        "fut_n",
        "fut_pf",
        "fut_c5_cagr",
        "fut_c5_dd",
        "fut_c10_cagr",
        "fut_c10_dd",
    ]
    ws_cf.append(cf_cols)
    _style_header(ws_cf, 1)
    cf_rows: list[dict[str, Any]] = []
    for sk, slug in [
        ("master_mtf_custom", "testb_sl3_t1_exp"),
        ("master_mtf_custom", "sl3_t1_ema50200_atrtrail"),
        ("gfs_standard", "gfs_default_sl3_ema50200"),
        ("blend_50_50", "testb_plus_gfs_std"),
    ]:
        cr = by_key[(sk, slug, "1Cr", "STD_1R")]
        fr = fut_bench.get((sk, slug), {})
        cf_item = {
            "strategy_key": sk,
            "param_slug": slug,
            "cash_n": cr["n"],
            "cash_pf": cr["pf"],
            "cash_c5_cagr": cr["cap5_cagr_pct"],
            "cash_c5_dd": cr["cap5_max_dd_pct"],
            "cash_c10_cagr": cr["cap10_cagr_pct"],
            "cash_c10_dd": cr["cap10_max_dd_pct"],
            "fut_n": fr.get("n", ""),
            "fut_pf": fr.get("pf", ""),
            "fut_c5_cagr": fr.get("cap5_cagr_pct", ""),
            "fut_c5_dd": fr.get("cap5_max_dd_pct", ""),
            "fut_c10_cagr": fr.get("cap10_cagr_pct", ""),
            "fut_c10_dd": fr.get("cap10_max_dd_pct", ""),
        }
        cf_rows.append(cf_item)
        ws_cf.append([cf_item[c] for c in cf_cols])
    _autosize_columns(ws_cf, 20)

    ws_n = wb.create_sheet("Methodology_Notes")
    ws_n.append(["Topic", "Detail"])
    _style_header(ws_n, 1)
    for k, v in [
        (
            "Universe",
            f"Healed F&O-{eq_count} equities in NSE/CASH/1D "
            f"(excl. {', '.join(skipped_indices)}, NIFTYFPI)",
        ),
        (
            "STD_1R vs SCALED_2R",
            "STD_1R uses QuantPulse DEDICATED_RISK (capital/quit_at = 1/52 = 1.923% at 21% tier) "
            "w/ 20% max single-stock allocation cap. SCALED_2R uses fixed 2.0% risk per trade "
            "w/ hard 20% Cap-5 / 10% Cap-10 Cash allocation cap (no borrowing).",
        ),
        (
            "Why STD_1R & SCALED_2R Converge",
            "With min_sl_pct >= 3% and a hard 20% single-stock Cash ceiling, both 1.923% and 2.0% "
            "risk budgets saturate the 20% Cash cap on most trades (see capped_20_pct).",
        ),
        (
            "PATANJALI CASH Note",
            "NSE/CASH/1D/PATANJALI retains pre-IBC Ruchi Soya gap (2020-01-27); "
            "disclosed openly rather than silently excluded.",
        ),
        ("Runtime (sec)", round(total_sec, 1)),
    ]:
        ws_n.append([k, v])
    _autosize_columns(ws_n, 72)
    wb.save(OUT_LEADERBOARD_XLSX)

    # Markdown Summary
    lines = [
        "# QuantPulse Standalone CASH-ONLY Healed F&O-220 Core & Risk-Scaling Simulation",
        "",
        f"- **Generated (UTC):** `{datetime.now(UTC).isoformat()}` "
        f"| **Runtime:** `{total_sec:.1f}s`",
        f"- **Universe:** Healed **F&O-{eq_count}** equities in `NSE/CASH/1D` "
        f"(excluded indices: `{', '.join(skipped_indices)}`, plus quarantined `NIFTYFPI`)",
        "- **Capital & Costs:** `5L` / `10L` / `1Cr`, 100% cash-funded "
        "(**0% leverage, 0% idle yield**), April 1, 2026 Cash Delivery cost schedule "
        "(`0.10%` buy & sell STT, `Rs 15.93` DP/sell incl. GST)",
        "",
        "> **Survivorship-Bias & Data Note:** Replays today's active Healed F&O-220 equities "
        "backward (`2015-01-01..2026-12-28`, delisted stocks omitted). `NSE/CASH/1D/PATANJALI` "
        "retains its pre-IBC 2020-01-27 gap (not silently dropped). `Cap-5` enforces a hard `20%` "
        "max single-stock cash ceiling; `Cap-10` enforces `10%` so concurrent positions never "
        "exceed `100%` cash.",
        "",
        "## `STD_1R` vs. `SCALED_2R` Delta Table",
        "",
        "| Cap | Strategy | Param Slug | STD C5 CAGR/PF/DD | 2R C5 CAGR/PF/DD "
        "| STD C10 CAGR/PF/DD | 2R C10 CAGR/PF/DD | Hit 20% Cap (STD / 2R) |",
        "| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
    ]
    for d in delta_rows:
        lines.append(
            f"| `{d['cap_label']}` | `{d['strategy_key']}` | `{d['param_slug']}` "
            f"| {d['std_c5_cagr']:.2f}% / {_fmt_pf(d['std_c5_pf'])} / -{d['std_c5_dd']:.1f}% "
            f"| {d['s2r_c5_cagr']:.2f}% / {_fmt_pf(d['s2r_c5_pf'])} / -{d['s2r_c5_dd']:.1f}% "
            f"| {d['std_c10_cagr']:.2f}% / {_fmt_pf(d['std_c10_pf'])} / -{d['std_c10_dd']:.1f}% "
            f"| {d['s2r_c10_cagr']:.2f}% / {_fmt_pf(d['s2r_c10_pf'])} / -{d['s2r_c10_dd']:.1f}% "
            f"| {d['capped_20_pct_std']:.1f}% / {d['capped_20_pct_s2r']:.1f}% |"
        )

    lines.extend(
        [
            "",
            "## Full 24-Scenario Leaderboard",
            "",
            "| # | Cap | Risk | Strategy | Param Slug | N | WR% | PF | HoldD | Chg%Gr "
            "| C5 CAGR/PF/DD/Calmar/Shp | C10 CAGR/PF/DD/Calmar/Shp "
            "| `15-19` | `20-23` | `24-26` | p-val | ExT1 | ExT3 | Blkd | Diff |",
            "| :---: | :---: | :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: "
            "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    )
    for r in rows:
        lines.append(
            f"| {r['idx']:02d} | `{r['cap_label']}` | `{r['risk_mode']}` "
            f"| `{r['strategy_key']}` | `{r['param_slug']}` | {r['n']} "
            f"| {r['wr_pct']:.1f}% | {_fmt_pf(r['pf'])} | {r['avg_hold_days']:.1f} "
            f"| {_fmt_pct(r['charges_pct_of_gross'])} "
            f"| {r['cap5_cagr_pct']:.2f}%/{_fmt_pf(r['cap5_pf'])}/-{r['cap5_max_dd_pct']:.1f}%/"
            f"{r['cap5_calmar']:.2f}/{r['cap5_sharpe']} "
            f"| {r['cap10_cagr_pct']:.2f}%/{_fmt_pf(r['cap10_pf'])}/-{r['cap10_max_dd_pct']:.1f}%/"
            f"{r['cap10_calmar']:.2f}/{r['cap10_sharpe']} "
            f"| {_fmt_pf(r['pf_2015_2019'])}({r['n_2015_2019']}) "
            f"| {_fmt_pf(r['pf_2020_2023'])}({r['n_2020_2023']}) "
            f"| {_fmt_pf(r['pf_2024_2026'])}({r['n_2024_2026']}) "
            f"| {_fmt_p(r['p_value_1s'])} | {_fmt_pf(r['ex_top1_pf'])} "
            f"| {_fmt_pf(r['ex_top3_pf'])} | {r['blocked_by_capital_sizing']} "
            f"| {r['max_acct_diff']:.2f} |"
        )

    lines.extend(
        [
            "",
            "## Capital-Scaling Table (`5L` vs `10L` vs `1Cr` — `STD_1R`)",
            "",
            "| Strategy | Param Slug | Cap | N | Blocked | Chg%Gross | PF | C5 CAGR | C10 CAGR "
            "| C5 MaxDD | C10 MaxDD |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: "
            "| :---: | :---: | :---: |",
        ]
    )
    for r in rows:
        if r["risk_mode"] != "STD_1R":
            continue
        lines.append(
            f"| `{r['strategy_key']}` | `{r['param_slug']}` | `{r['cap_label']}` "
            f"| {r['n']} | **{r['blocked_by_capital_sizing']}** "
            f"| {_fmt_pct(r['charges_pct_of_gross'])} | {_fmt_pf(r['pf'])} "
            f"| {r['cap5_cagr_pct']:.2f}% | {r['cap10_cagr_pct']:.2f}% "
            f"| -{r['cap5_max_dd_pct']:.2f}% | -{r['cap10_max_dd_pct']:.2f}% |"
        )

    lines.extend(
        [
            "",
            "## Cash (`STD_1R`) vs. Near-Month Futures Control (`1Cr`)",
            "",
            "| Strategy | Param Slug | Cash N/PF | Cash C5 CAGR/DD | Cash C10 CAGR/DD "
            "| Fut N/PF | Fut C5 CAGR/DD | Fut C10 CAGR/DD |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    )
    for c in cf_rows:
        lines.append(
            f"| `{c['strategy_key']}` | `{c['param_slug']}` "
            f"| {c['cash_n']} / {_fmt_pf(c['cash_pf'])} "
            f"| {c['cash_c5_cagr']:.2f}% / -{c['cash_c5_dd']:.1f}% "
            f"| {c['cash_c10_cagr']:.2f}% / -{c['cash_c10_dd']:.1f}% "
            f"| {c['fut_n']} / {c['fut_pf']} "
            f"| {c['fut_c5_cagr']}% / -{c['fut_c5_dd']}% "
            f"| {c['fut_c10_cagr']}% / -{c['fut_c10_dd']}% |"
        )

    OUT_SUMMARY_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    t_all = time.perf_counter()
    SCENARIOS_DIR.mkdir(parents=True, exist_ok=True)

    symbols, skipped_indices = _resolve_healed_fno_220()
    nifty_reg = precompute_regime_arrays(load_nifty_daily_regime_df("NSE"))
    engine = BacktestEngine()
    cost_engine = IndianCostEngine()
    core_defs = build_core_strategies()

    print(
        f"Starting CASH-ONLY Healed F&O-220 sim | equities={len(symbols)} "
        f"| skipped_indices={skipped_indices}",
        flush=True,
    )

    raw_trades: dict[tuple[str, float], list[tuple[SimulatedBacktestTrade, str]]] = {}
    blocked_map: dict[tuple[str, float], int] = {}
    span_map: dict[tuple[str, float], tuple[str, str]] = {}

    for cdef in core_defs:
        for cap_val in cdef.run_capitals:
            raw_trades[(cdef.strat_id, cap_val)] = []
            blocked_map[(cdef.strat_id, cap_val)] = 0
            span_map[(cdef.strat_id, cap_val)] = ("2099-12-31", "1900-01-01")

    for sym_i, sym in enumerate(symbols, start=1):
        d_df = read_candles("NSE", "CASH", "1D", sym)
        if d_df.empty or len(d_df) < 31:
            continue
        w_df = read_candles("NSE", "CASH", "1W", sym)
        mo_df = read_candles("NSE", "CASH", "1M", sym)
        if w_df.empty:
            continue

        e_cl, e_ns = _prepare_closed_htf(d_df)
        w_cl, w_ns = _prepare_closed_htf(w_df)
        mo_cl, mo_ns = (
            _prepare_closed_htf(mo_df)
            if not mo_df.empty
            else (pd.DataFrame(), np.empty(0, "int64"))
        )
        if len(e_cl) < 31:
            continue
        atr5 = atr(e_cl, 5)
        atr14 = atr(e_cl, 14)
        close_ts = pd.to_datetime(e_cl["bar_close_time"], utc=True).tolist()
        ti_w = (
            np.searchsorted(w_ns, e_ns, side="right") - 1
            if len(w_ns)
            else np.full(len(e_cl), -1, dtype=np.int64)
        )
        e_len = len(e_cl)

        for cdef in core_defs:
            params = SahilParams(**cdef.params)
            is_gfs = cdef.strategy_key in ("gfs_standard", "gfs_advance")
            t_df_use = d_df if is_gfs else w_df
            t_cl_use = e_cl if is_gfs else w_cl
            ti_use = np.arange(e_len, dtype=np.int64) if is_gfs else ti_w
            mi_use = np.arange(e_len, dtype=np.int64)

            sig_cache = engine._build_fast_signal_cache(
                strategy_key=cdef.strategy_key,
                style=StyleProfile.POSITIONAL,
                trend_closed=t_cl_use,
                mom_closed=e_cl,
                exec_closed=e_cl,
                atr_series=atr5,
                atr_14_series=atr14,
                daily_closed=e_cl,
                daily_close_ns=e_ns,
                weekly_closed=w_cl,
                weekly_close_ns=w_ns,
                monthly_closed=mo_cl,
                monthly_close_ns=mo_ns,
                exec_close_ns=e_ns,
                atr_period=5,
                cfg=params,
                nifty_regime_arrays=nifty_reg,
            )
            sigs: dict[int, Any] = {}
            for i in range(30, e_len - 1):
                sig, _ = engine._eval_fast_bar(
                    symbol=sym,
                    segment="CASH",
                    strategy_key=cdef.strategy_key,
                    style=StyleProfile.POSITIONAL,
                    directions=("LONG",),
                    bar_idx=i,
                    bar_close_t=close_ts[i],
                    t_idx=int(ti_use[i]),
                    m_idx=int(mi_use[i]),
                    tick_size=0.05,
                    cache=sig_cache,
                    cfg=params,
                )
                if sig is not None and sig.is_confirmed_entry:
                    sigs[i] = sig

            for cap_val in cdef.run_capitals:
                rep = engine.run(
                    symbol=sym,
                    segment="CASH",
                    exchange="NSE",
                    strategy_key=cdef.strategy_key,
                    style=StyleProfile.POSITIONAL,
                    trend_df=t_df_use,
                    momentum_df=d_df,
                    exec_df=d_df,
                    initial_capital=cap_val,
                    lot_size=1,
                    directions=("LONG",),
                    run_mc=False,
                    start_date=START_DATE,
                    end_date=END_DATE,
                    cash_fallback_on_oversized=False,
                    simulate_fno_rollover=False,
                    precomputed_signals=sigs,
                    sahil_params=params,
                    daily_df=d_df,
                    weekly_df=w_df,
                    monthly_df=mo_df if not mo_df.empty else None,
                    risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                    nifty_regime_arrays=nifty_reg,
                )
                k = (cdef.strat_id, cap_val)
                diag = rep.overview["diagnostic"]
                blocked_map[k] += int(diag.get("blocked_by_capital_sizing", 0))
                sd = str(rep.properties.get("start_date") or "")
                ed = str(rep.properties.get("end_date") or "")
                cur_lo, cur_hi = span_map[k]
                if sd and sd < cur_lo:
                    cur_lo = sd
                if ed and ed > cur_hi:
                    cur_hi = ed
                span_map[k] = (cur_lo, cur_hi)
                for tr in rep.list_of_trades:
                    raw_trades[k].append((tr, cdef.strat_id))

        if sym_i % 55 == 0 or sym_i == len(symbols):
            print(
                f"  [{sym_i:3d}/{len(symbols)}] {time.perf_counter() - t_all:5.1f}s elapsed",
                flush=True,
            )

    clear_parquet_cache()
    gc.collect()

    scenario_specs: list[
        tuple[
            str,
            float,
            str,
            str,
            str,
            list[tuple[SimulatedBacktestTrade, str, float]],
            int,
            str,
            str,
        ]
    ] = []
    for cdef in core_defs:
        for rmode in ("STD_1R", "SCALED_2R"):
            for cap_lbl, cap_val in CAPITAL_TIERS:
                k = (cdef.strat_id, cap_val)
                lo, hi = span_map[k]
                scenario_specs.append(
                    (
                        cap_lbl,
                        cap_val,
                        rmode,
                        cdef.strategy_key,
                        cdef.param_slug,
                        [(t, stag, cap_val) for t, stag in raw_trades[k]],
                        blocked_map[k],
                        lo if lo <= hi else START_DATE.isoformat(),
                        hi if hi >= lo else END_DATE.isoformat(),
                    )
                )

    for rmode in ("STD_1R", "SCALED_2R"):
        for cap_lbl, cap_val in CAPITAL_TIERS:
            half_cap = cap_val / 2.0
            k1 = ("testb", half_cap)
            k2 = ("gfs_std", half_cap)
            combined = [(t, stag, half_cap) for t, stag in raw_trades[k1]] + [
                (t, stag, half_cap) for t, stag in raw_trades[k2]
            ]
            blk = blocked_map[k1] + blocked_map[k2]
            lo = min(span_map[k1][0], span_map[k2][0])
            hi = max(span_map[k1][1], span_map[k2][1])
            scenario_specs.append(
                (
                    cap_lbl,
                    cap_val,
                    rmode,
                    "blend_50_50",
                    "testb_plus_gfs_std",
                    combined,
                    blk,
                    lo if lo <= hi else START_DATE.isoformat(),
                    hi if hi >= lo else END_DATE.isoformat(),
                )
            )

    assert len(scenario_specs) == 24, f"Expected 24 scenarios, got {len(scenario_specs)}"

    leaderboard_rows: list[dict[str, Any]] = []
    for idx, (cap_lbl, cap_val, rmode, skey, slug, tr_triples, blk_cnt, d_lo, d_hi) in enumerate(
        scenario_specs, start=1
    ):
        risk_pct: float | None = None if rmode == "STD_1R" else 0.02
        # Build 20%-capped trade set (Trade_Log + Cap-5) and 10%-capped set (Cap-10)
        trades_20: list[dict[str, Any]] = []
        trades_10: list[dict[str, Any]] = []
        for t, stag, leg_cap in tr_triples:
            d20 = _size_and_cost_trade(
                t,
                cost_engine,
                strat_tag=stag,
                cap_base=leg_cap,
                risk_pct=risk_pct,
                max_alloc_pct=0.20,
            )
            if d20 is not None:
                trades_20.append(d20)
            d10 = _size_and_cost_trade(
                t,
                cost_engine,
                strat_tag=stag,
                cap_base=leg_cap,
                risk_pct=risk_pct,
                max_alloc_pct=0.10,
            )
            if d10 is not None:
                trades_10.append(d10)

        trades_20.sort(
            key=lambda t: (
                str(t["entry_time_utc"]),
                str(t["symbol"]),
                str(t["strat_tag"]),
                int(t["trade_id"]),
            )
        )
        trades_10.sort(
            key=lambda t: (
                str(t["entry_time_utc"]),
                str(t["symbol"]),
                str(t["strat_tag"]),
                int(t["trade_id"]),
            )
        )

        span_days = max(1, (date.fromisoformat(d_hi) - date.fromisoformat(d_lo)).days)
        span_years = round(span_days / 365.25, 3)

        all_m = _compute_metrics(trades_20, initial_capital=cap_val, years=span_years)
        cap5_tr = _filter_cap_n(trades_20, 5)
        cap10_tr = _filter_cap_n(trades_10, 10)
        cap5_m = _compute_metrics(cap5_tr, initial_capital=cap_val, years=span_years)
        cap10_m = _compute_metrics(cap10_tr, initial_capital=cap_val, years=span_years)
        cap5_curve, _, _, _ = _compute_equity_curve(cap5_tr, cap_val)
        cap10_curve, _, _, _ = _compute_equity_curve(cap10_tr, cap_val)

        regime_rows: list[dict[str, Any]] = []
        reg_map: dict[str, tuple[int, float | None]] = {}
        for reg_label, r_lo, r_hi in _REGIME_SLICES:
            r_yrs = max(
                0.25, (date.fromisoformat(r_hi) - date.fromisoformat(r_lo)).days / 365.25
            )
            for scope, src in (("UNCAPPED", trades_20), ("CAP5", cap5_tr), ("CAP10", cap10_tr)):
                sub = [t for t in src if r_lo <= t["entry_date"] <= r_hi]
                m_sub = _compute_metrics(sub, initial_capital=cap_val, years=r_yrs)
                if scope == "UNCAPPED":
                    reg_map[reg_label] = (m_sub["n"], m_sub["pf"])
                regime_rows.append(
                    {
                        "regime": reg_label,
                        "window": f"{r_lo}..{r_hi}",
                        "scope": scope,
                        "n": m_sub["n"],
                        "wr_pct": m_sub["wr_pct"],
                        "pf": m_sub["pf"],
                        "avg_r": m_sub["avg_r"],
                        "net_pnl": m_sub["net_pnl"],
                        "max_dd_pct": m_sub["max_dd_pct"],
                    }
                )

        max_diff = max(all_m["max_acct_diff"], cap10_m["max_acct_diff"])
        stem = f"{idx:02d}_{cap_lbl}_{rmode}_{skey}_{slug}_LONG"
        row_sum: dict[str, Any] = {
            "idx": idx,
            "scenario_stem": stem,
            "cap_label": cap_lbl,
            "initial_capital": cap_val,
            "risk_mode": rmode,
            "strategy_key": skey,
            "param_slug": slug,
            "data_start_date": d_lo,
            "data_end_date": d_hi,
            "span_years": span_years,
            "n": all_m["n"],
            "wr_pct": all_m["wr_pct"],
            "pf": all_m["pf"],
            "avg_r": all_m["avg_r"],
            "avg_hold_days": all_m["avg_hold_days"],
            "gross_pnl": all_m["gross_pnl"],
            "charges": all_m["charges"],
            "charges_pct_of_gross": all_m["charges_pct_of_gross"],
            "net_pnl": all_m["net_pnl"],
            "cagr_pct": all_m["cagr_pct"],
            "capped_20_pct": all_m["capped_pct"],
            "cap5_n": cap5_m["n"],
            "cap5_pf": cap5_m["pf"],
            "cap5_net_pnl": cap5_m["net_pnl"],
            "cap5_cagr_pct": cap5_m["cagr_pct"],
            "cap5_max_dd_pct": cap5_m["max_dd_pct"],
            "cap5_calmar": cap5_m["calmar"],
            "cap5_sharpe": cap5_m["sharpe"],
            "cap10_n": cap10_m["n"],
            "cap10_pf": cap10_m["pf"],
            "cap10_net_pnl": cap10_m["net_pnl"],
            "cap10_cagr_pct": cap10_m["cagr_pct"],
            "cap10_max_dd_pct": cap10_m["max_dd_pct"],
            "cap10_calmar": cap10_m["calmar"],
            "cap10_sharpe": cap10_m["sharpe"],
            "n_2015_2019": reg_map["2015-2019"][0],
            "pf_2015_2019": reg_map["2015-2019"][1],
            "n_2020_2023": reg_map["2020-2023"][0],
            "pf_2020_2023": reg_map["2020-2023"][1],
            "n_2024_2026": reg_map["2024-2026"][0],
            "pf_2024_2026": reg_map["2024-2026"][1],
            "p_value_1s": all_m["p_value_1s"],
            "wr_z_score": all_m["wr_z_score"],
            "n_req_80pwr": all_m["n_req_80pwr"],
            "ex_top1_pf": all_m["ex_top1_pf"],
            "ex_top3_pf": all_m["ex_top3_pf"],
            "blocked_by_capital_sizing": blk_cnt,
            "max_acct_diff": max_diff,
        }
        leaderboard_rows.append(row_sum)

        _write_scenario_xlsx(
            SCENARIOS_DIR / f"{stem}.xlsx",
            row_sum,
            trades_20,
            regime_rows,
            cap5_curve,
            cap10_curve,
        )
        print(
            f"[{idx:02d}/24] {cap_lbl:3s} {rmode:9s} {skey:17s} {slug:24s} "
            f"| N={all_m['n']:3d} PF={_fmt_pf(all_m['pf']):>5s} "
            f"C5={cap5_m['cagr_pct']:5.2f}%/-{cap5_m['max_dd_pct']:4.1f}% "
            f"C10={cap10_m['cagr_pct']:5.2f}%/-{cap10_m['max_dd_pct']:4.1f}% "
            f"Cap20={all_m['capped_pct']:4.1f}% Diff={max_diff:.2f}",
            flush=True,
        )
        del trades_20, trades_10, cap5_tr, cap10_tr, cap5_curve, cap10_curve, regime_rows
        gc.collect()

    total_sec = time.perf_counter() - t_all
    _write_master_outputs(leaderboard_rows, skipped_indices, len(symbols), total_sec)
    print(f"DONE: 24 scenarios completed in {total_sec:.1f}s -> {OUT_DIR}", flush=True)


if __name__ == "__main__":
    main()
