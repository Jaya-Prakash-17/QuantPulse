"""Standalone FUT-ONLY Next-Month Contract (+1.0% Premium) Simulation (5L / 10L / 1Cr).

Compares NEXT_MONTH_1PCT (enters at spot_entry * 1.01, decays +1.0% basis linearly
toward 0% over 45 calendar days, 0 rollovers if hold_days < 45 else floor(hold_days/30)
rollovers at 0.55% basis, plus 0.15% round-trip liquidity spread sensitivity) against
NEAR_MONTH_CONTROL (standard 0.55% monthly rollover) across the Healed F&O-220 equity
universe (2015-01-01..2026-12-28) with CA-adjusted historical F&O lot sizing,
STRICT_FNO_LOT, April 1, 2026 Futures cost schedule (0.05% STT), and 0% idle-cash yield.

Outputs (gitignored under ``data/exports/fut_next_month_1pct_5L_10L_1Cr/``):
- ``scenarios/<01..24>_<5L|10L|1Cr>_<mode>_<strategy>_<param_slug>_LONG.xlsx``
- ``FUT_NEXT_MONTH_1PCT_LEADERBOARD.xlsx``
- ``leaderboard.csv``
- ``FUT_NEXT_MONTH_1PCT_SUMMARY.md``
"""

from __future__ import annotations

import csv
import gc
import heapq
import math
import sys
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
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
from backend.data.fno_lots import get_fno_lot_map  # noqa: E402
from backend.data.heal_engine import resolve_active_fno_universe  # noqa: E402
from backend.data.historical_fno_lots import (  # noqa: E402
    SOURCE_EXACT_OPTIONS_CA_LOT,
    HistoricalFnoLotResolver,
)

OUT_DIR = REPO_ROOT / "data" / "exports" / "fut_next_month_1pct_5L_10L_1Cr"
SCENARIOS_DIR = OUT_DIR / "scenarios"
OUT_LEADERBOARD_XLSX = OUT_DIR / "FUT_NEXT_MONTH_1PCT_LEADERBOARD.xlsx"
OUT_LEADERBOARD_CSV = OUT_DIR / "leaderboard.csv"
OUT_SUMMARY_MD = OUT_DIR / "FUT_NEXT_MONTH_1PCT_SUMMARY.md"

START_DATE = date(2015, 1, 1)
END_DATE = date(2026, 12, 28)
ROLLOVER_BASIS_PCT = 0.0055
NEXT_MONTH_ENTRY_PREMIUM = 0.01
NEXT_MONTH_DECAY_DAYS = 45.0
NEXT_MONTH_SPREAD_RT_PCT = 0.0015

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
    # 2.5L & 50L are used strictly as 50% legs of the 5L & 1Cr 50/50 Core Blends;
    # 5L is reused for both standalone 5L and the 50% leg of the 10L Blend.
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


def _convert_near_trade(t: SimulatedBacktestTrade, strat_tag: str) -> dict[str, Any]:
    e_iso = t.entry_time_utc[:10]
    x_iso = t.exit_time_utc[:10]
    hold_days = max(0, (date.fromisoformat(x_iso) - date.fromisoformat(e_iso)).days)
    lot_sz = max(1, int(t.lot_size))
    lots = t.total_qty // lot_sz if lot_sz > 0 else t.total_qty
    acct_diff = round(abs((t.gross_pnl - t.total_charges) - t.net_pnl), 4)
    return {
        "trade_id": t.trade_id,
        "strat_tag": strat_tag,
        "symbol": t.symbol,
        "entry_date": e_iso,
        "exit_date": x_iso,
        "hold_days": hold_days,
        "lot_size": lot_sz,
        "lot_source": t.lot_source,
        "lots": lots,
        "qty": t.total_qty,
        "spot_entry": round(t.entry_price, 4),
        "fut_entry": round(t.entry_price, 4),
        "spot_exit": round(t.lot2_exit_price, 4),
        "fut_exit": round(t.lot2_exit_price, 4),
        "basis_drag_inr": 0.0,
        "rollover_count": t.rollover_count,
        "rollover_charges": round(t.rollover_charges, 2),
        "rollover_slippage": round(t.rollover_slippage, 2),
        "rollover_inr": round(t.rollover_charges + t.rollover_slippage, 2),
        "gross_pnl": round(t.gross_pnl, 2),
        "charges": round(t.total_charges, 2),
        "net_pnl": round(t.net_pnl, 2),
        "spread_cost_inr": 0.0,
        "net_pnl_after_spread": round(t.net_pnl, 2),
        "r_multiple": round(t.realized_r, 4),
        "exit_reason": t.exit_reason,
        "acct_diff": acct_diff,
        "entry_time_utc": t.entry_time_utc,
        "exit_time_utc": t.exit_time_utc,
    }


def _replay_next_month_trade(
    t: SimulatedBacktestTrade,
    cost_engine: IndianCostEngine,
    strat_tag: str,
) -> dict[str, Any]:
    """Replay one realized trade with +1.0% next-month entry premium & 45d linear decay."""
    entry_dt = date.fromisoformat(t.entry_time_utc[:10])
    exit_dt = date.fromisoformat(t.exit_time_utc[:10])
    hold_days = max(0, (exit_dt - entry_dt).days)
    lot_sz = max(1, int(t.lot_size))
    lots = t.total_qty // lot_sz if lot_sz > 0 else t.total_qty

    spot_entry = float(t.entry_price)
    fut_entry = spot_entry * (1.0 + NEXT_MONTH_ENTRY_PREMIUM)

    spot_exit_l2 = float(t.lot2_exit_price)
    rem_basis_l2 = max(
        0.0, 1.0 - (min(hold_days, NEXT_MONTH_DECAY_DAYS) / NEXT_MONTH_DECAY_DAYS)
    ) * NEXT_MONTH_ENTRY_PREMIUM
    fut_exit_l2 = spot_exit_l2 * (1.0 + rem_basis_l2)

    has_l1 = t.lot1_exit_price is not None and t.lot1_qty > 0
    if has_l1 and t.lot1_exit_price is not None:
        l1_dt = (
            date.fromisoformat(t.lot1_exit_time_utc[:10])
            if t.lot1_exit_time_utc
            else exit_dt
        )
        l1_hold = max(0, (l1_dt - entry_dt).days)
        rem_basis_l1 = max(
            0.0, 1.0 - (min(l1_hold, NEXT_MONTH_DECAY_DAYS) / NEXT_MONTH_DECAY_DAYS)
        ) * NEXT_MONTH_ENTRY_PREMIUM
        spot_exit_l1 = float(t.lot1_exit_price)
        fut_exit_l1 = spot_exit_l1 * (1.0 + rem_basis_l1)

        price_gross_spot = (
            (spot_exit_l1 - spot_entry) * t.lot1_qty
            + (spot_exit_l2 - spot_entry) * t.lot2_qty
        )
        price_gross_fut = (
            (fut_exit_l1 - fut_entry) * t.lot1_qty
            + (fut_exit_l2 - fut_entry) * t.lot2_qty
        )
        separate = t.lot1_exit_time_utc is None or t.lot1_exit_time_utc != t.exit_time_utc
        if separate:
            exit_legs = [(fut_exit_l1, t.lot1_qty, l1_dt), (fut_exit_l2, t.lot2_qty, exit_dt)]
        else:
            w_exit = (fut_exit_l1 * t.lot1_qty + fut_exit_l2 * t.lot2_qty) / t.total_qty
            exit_legs = [(w_exit, t.total_qty, exit_dt)]
        weighted_fut_exit = (
            fut_exit_l1 * t.lot1_qty + fut_exit_l2 * t.lot2_qty
        ) / t.total_qty
    else:
        l1_dt = exit_dt
        price_gross_spot = (spot_exit_l2 - spot_entry) * t.total_qty
        price_gross_fut = (fut_exit_l2 - fut_entry) * t.total_qty
        exit_legs = [(fut_exit_l2, t.total_qty, exit_dt)]
        weighted_fut_exit = fut_exit_l2

    basis_drag_inr = round(price_gross_spot - price_gross_fut, 2)

    costs = cost_engine.compute_split_round_trip(
        direction="LONG",
        entry_price=fut_entry,
        entry_date=entry_dt,
        total_qty=t.total_qty,
        exit_legs=exit_legs,
        segment="FNO",
        tick_size=0.05,
        exchange="NSE",
    )

    roll_count = 0 if hold_days < 45 else (hold_days // 30)
    roll_chg_total = 0.0
    roll_slip_total = 0.0
    mid_px = (fut_entry + weighted_fut_exit) / 2.0
    for k in range(1, roll_count + 1):
        roll_dt = entry_dt + timedelta(days=30 * k)
        if roll_dt > exit_dt:
            roll_dt = exit_dt
        roll_qty = t.lot2_qty if (has_l1 and roll_dt > l1_dt and t.lot2_qty > 0) else t.total_qty
        r_chg, r_slip = cost_engine.compute_rollover_cost(
            direction="LONG",
            price=mid_px,
            quantity=roll_qty,
            trade_date=roll_dt,
            lot_size=lot_sz,
            tick_size=0.05,
            exchange="NSE",
            basis_pct=ROLLOVER_BASIS_PCT,
        )
        roll_chg_total += r_chg
        roll_slip_total += r_slip

    roll_chg_total = round(roll_chg_total, 2)
    roll_slip_total = round(roll_slip_total, 2)
    gross_pnl = round(price_gross_fut - roll_slip_total, 2)
    charges = round(costs.total_charges + roll_chg_total, 2)
    net_pnl = round(gross_pnl - charges, 2)
    spread_cost_inr = round(NEXT_MONTH_SPREAD_RT_PCT * mid_px * t.total_qty, 2)
    net_pnl_after_spread = round(net_pnl - spread_cost_inr, 2)

    r_denom = t.planned_r_rupees if t.planned_r_rupees > 0 else t.actual_risk_rupees
    r_mult = round(net_pnl / r_denom, 4) if r_denom > 0 else 0.0
    acct_diff = round(abs((gross_pnl - charges) - net_pnl), 4)

    return {
        "trade_id": t.trade_id,
        "strat_tag": strat_tag,
        "symbol": t.symbol,
        "entry_date": entry_dt.isoformat(),
        "exit_date": exit_dt.isoformat(),
        "hold_days": hold_days,
        "lot_size": lot_sz,
        "lot_source": t.lot_source,
        "lots": lots,
        "qty": t.total_qty,
        "spot_entry": round(spot_entry, 4),
        "fut_entry": round(fut_entry, 4),
        "spot_exit": round(spot_exit_l2, 4),
        "fut_exit": round(fut_exit_l2, 4),
        "basis_drag_inr": basis_drag_inr,
        "rollover_count": roll_count,
        "rollover_charges": roll_chg_total,
        "rollover_slippage": roll_slip_total,
        "rollover_inr": round(roll_chg_total + roll_slip_total, 2),
        "gross_pnl": gross_pnl,
        "charges": charges,
        "net_pnl": net_pnl,
        "spread_cost_inr": spread_cost_inr,
        "net_pnl_after_spread": net_pnl_after_spread,
        "r_multiple": r_mult,
        "exit_reason": t.exit_reason,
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
) -> tuple[list[dict[str, Any]], float, float]:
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
    for idx, tr in enumerate(ordered, start=1):
        net = float(tr["net_pnl"])
        eq = max(0.0, eq + net)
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
    return curve, round(eq, 2), round(max_dd, 4)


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
            "basis_drag_inr": 0.0,
            "rollover_inr": 0.0,
            "spread_cost_inr": 0.0,
            "net_pnl": 0.0,
            "net_pnl_after_spread": 0.0,
            "cagr_pct": 0.0,
            "cagr_after_spread_pct": 0.0,
            "max_dd_pct": 0.0,
            "p_value_1s": None,
            "wr_z_score": None,
            "n_req_80pwr": None,
            "max_acct_diff": 0.0,
        }

    nets = [float(t["net_pnl"]) for t in trades]
    nets_sp = [float(t["net_pnl_after_spread"]) for t in trades]
    grosses = [float(t["gross_pnl"]) for t in trades]
    charges = [float(t["charges"]) for t in trades]
    basis_drags = [float(t["basis_drag_inr"]) for t in trades]
    rollovers = [float(t["rollover_inr"]) for t in trades]
    spreads = [float(t["spread_cost_inr"]) for t in trades]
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

    _, final_eq, max_dd_pct = _compute_equity_curve(trades, initial_capital)
    final_eq_sp = max(0.0, initial_capital + sum(nets_sp))
    cagr_pct = (
        round(((final_eq / initial_capital) ** (1.0 / years) - 1.0) * 100.0, 2)
        if years > 0.0 and final_eq > 0.0
        else (-100.0 if final_eq <= 0.0 else 0.0)
    )
    cagr_sp_pct = (
        round(((final_eq_sp / initial_capital) ** (1.0 / years) - 1.0) * 100.0, 2)
        if years > 0.0 and final_eq_sp > 0.0
        else (-100.0 if final_eq_sp <= 0.0 else 0.0)
    )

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

    max_acct_diff = round(max(float(t["acct_diff"]) for t in trades), 4)
    return {
        "n": n,
        "wr_pct": wr_pct,
        "pf": pf,
        "ex_top1_pf": ex_top1_pf,
        "ex_top3_pf": ex_top3_pf,
        "avg_r": round(mean_r, 4),
        "avg_hold_days": round(float(np.mean(holds)), 1),
        "gross_pnl": round(sum(grosses), 2),
        "charges": round(sum(charges), 2),
        "basis_drag_inr": round(sum(basis_drags), 2),
        "rollover_inr": round(sum(rollovers), 2),
        "spread_cost_inr": round(sum(spreads), 2),
        "net_pnl": round(sum(nets), 2),
        "net_pnl_after_spread": round(sum(nets_sp), 2),
        "cagr_pct": cagr_pct,
        "cagr_after_spread_pct": cagr_sp_pct,
        "max_dd_pct": round(max_dd_pct, 2),
        "p_value_1s": p_val_1s,
        "wr_z_score": wr_z,
        "n_req_80pwr": n_req,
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
    kv_rows: list[tuple[str, Any]] = [
        ("Scenario #", summary_row["idx"]),
        ("Scenario Stem", summary_row["scenario_stem"]),
        ("Capital Tier", summary_row["cap_label"]),
        ("Initial Capital (INR)", summary_row["initial_capital"]),
        ("Contract Mode", summary_row["mode"]),
        ("Strategy Key", summary_row["strategy_key"]),
        ("Param Slug", summary_row["param_slug"]),
        ("Data Span", f"{summary_row['data_start_date']}..{summary_row['data_end_date']}"),
        ("Span Years", summary_row["span_years"]),
        ("Universe", "Healed F&O-220 Equities (excl. BANKNIFTY, NIFTY, NIFTYNXT50, NIFTYFPI)"),
        ("Idle Cash Yield", "0% (Pure Standalone FUT-ONLY, NO pledged collateral)"),
        ("Lot Sizing", "historical (EXACT_OPTIONS_CA_LOT + SEBI_REGIME_FALLBACK), STRICT_FNO_LOT"),
        ("Closed Trades (N)", summary_row["n"]),
        ("Win Rate %", summary_row["wr_pct"]),
        ("Profit Factor (All)", summary_row["pf"]),
        ("Avg R", summary_row["avg_r"]),
        ("Avg Hold Days", summary_row["avg_hold_days"]),
        ("Gross P&L (INR)", summary_row["gross_pnl"]),
        ("Total Charges (INR)", summary_row["charges"]),
        ("Basis Drag (INR)", summary_row["basis_drag_inr"]),
        ("Rollover Total (INR, chg+slip)", summary_row["rollover_inr"]),
        ("Net P&L (INR)", summary_row["net_pnl"]),
        ("Spread Cost 0.15% RT (INR)", summary_row["spread_cost_inr"]),
        ("Net P&L After Spread (INR)", summary_row["net_pnl_after_spread"]),
        ("CAGR % (Uncapped)", summary_row["cagr_pct"]),
        ("CAGR % After Spread", summary_row["cagr_after_spread_pct"]),
        (
            "Cap-5 N / PF / Net / CAGR% / MaxDD%",
            f"{summary_row['cap5_n']} / {summary_row['cap5_pf']} / {summary_row['cap5_net_pnl']} "
            f"/ {summary_row['cap5_cagr_pct']}% / -{summary_row['cap5_max_dd_pct']}%",
        ),
        (
            "Cap-10 N / PF / Net / CAGR% / MaxDD%",
            f"{summary_row['cap10_n']} / {summary_row['cap10_pf']} / "
            f"{summary_row['cap10_net_pnl']} / {summary_row['cap10_cagr_pct']}% / "
            f"-{summary_row['cap10_max_dd_pct']}%",
        ),
        ("One-Sided t-test p-value", summary_row["p_value_1s"]),
        ("Binomial WR z-score", summary_row["wr_z_score"]),
        ("80%-Power N_req", summary_row["n_req_80pwr"]),
        ("Ex-Top-1 PF", summary_row["ex_top1_pf"]),
        ("Ex-Top-3 PF", summary_row["ex_top3_pf"]),
        ("Exact Options CA Lot %", summary_row["exact_lot_pct"]),
        ("Blocked by Capital Sizing", summary_row["blocked_by_capital_sizing"]),
        ("Max Accounting Diff |Gross-Chg-Net|", summary_row["max_acct_diff"]),
        (
            "Survivorship Bias Disclosure",
            "Replays current active Healed F&O-220 equities backward; delisted stocks excluded.",
        ),
    ]
    for k, v in kv_rows:
        ws_sum.append([k, v])
    _autosize_columns(ws_sum, 56)

    ws_tr = wb.create_sheet("Trade_Log")
    tr_cols = [
        "symbol",
        "strat_tag",
        "entry_date",
        "exit_date",
        "hold_days",
        "lot_size",
        "lot_source",
        "lots",
        "qty",
        "spot_entry",
        "fut_entry",
        "spot_exit",
        "fut_exit",
        "basis_drag_inr",
        "rollover_count",
        "rollover_inr",
        "gross_pnl",
        "charges",
        "net_pnl",
        "net_pnl_after_spread",
        "r_multiple",
        "exit_reason",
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
        "mode",
        "strategy_key",
        "param_slug",
        "n",
        "wr_pct",
        "pf",
        "avg_r",
        "avg_hold_days",
        "basis_drag_inr",
        "rollover_inr",
        "charges",
        "net_pnl",
        "net_pnl_after_spread",
        "cagr_pct",
        "cagr_after_spread_pct",
        "cap5_n",
        "cap5_pf",
        "cap5_cagr_pct",
        "cap5_max_dd_pct",
        "cap10_n",
        "cap10_pf",
        "cap10_cagr_pct",
        "cap10_max_dd_pct",
        "n_2015_2019",
        "pf_2015_2019",
        "n_2020_2023",
        "pf_2020_2023",
        "n_2024_2026",
        "pf_2024_2026",
        "p_value_1s",
        "ex_top1_pf",
        "ex_top3_pf",
        "exact_lot_pct",
        "blocked_by_capital_sizing",
        "max_acct_diff",
    ]
    ws_lb.append(lb_cols)
    _style_header(ws_lb, 1)
    for r in rows:
        ws_lb.append([r[c] for c in lb_cols])
    ws_lb.freeze_panes = "A2"
    _autosize_columns(ws_lb, 22)

    # Delta sheet: NEXT_MONTH_1PCT vs NEAR_MONTH_CONTROL
    by_key = {(r["strategy_key"], r["param_slug"], r["cap_label"], r["mode"]): r for r in rows}
    delta_rows: list[dict[str, Any]] = []
    seen_groups = [(r["strategy_key"], r["param_slug"], r["cap_label"]) for r in rows]
    uniq_groups: list[tuple[str, str, str]] = []
    for g in seen_groups:
        if g not in uniq_groups:
            uniq_groups.append(g)

    ws_d = wb.create_sheet("Delta_Next_vs_Near")
    d_cols = [
        "cap_label",
        "strategy_key",
        "param_slug",
        "near_cagr_pct",
        "next_cagr_pct",
        "delta_cagr_pp",
        "near_pf",
        "next_pf",
        "delta_pf",
        "near_cap10_dd_pct",
        "next_cap10_dd_pct",
        "rollover_saved_inr",
        "basis_drag_inr",
        "net_pnl_after_spread",
        "near_net_pnl",
    ]
    ws_d.append(d_cols)
    _style_header(ws_d, 1)
    for sk, slug, cap in uniq_groups:
        near_r = by_key[(sk, slug, cap, "NEAR_MONTH_CONTROL")]
        next_r = by_key[(sk, slug, cap, "NEXT_MONTH_1PCT")]
        d_cagr = round(float(next_r["cagr_pct"]) - float(near_r["cagr_pct"]), 2)
        d_pf = (
            round(float(next_r["pf"]) - float(near_r["pf"]), 4)
            if next_r["pf"] is not None and near_r["pf"] is not None
            else None
        )
        roll_saved = round(float(near_r["rollover_inr"]) - float(next_r["rollover_inr"]), 2)
        d_item = {
            "cap_label": cap,
            "strategy_key": sk,
            "param_slug": slug,
            "near_cagr_pct": near_r["cagr_pct"],
            "next_cagr_pct": next_r["cagr_pct"],
            "delta_cagr_pp": d_cagr,
            "near_pf": near_r["pf"],
            "next_pf": next_r["pf"],
            "delta_pf": d_pf,
            "near_cap10_dd_pct": near_r["cap10_max_dd_pct"],
            "next_cap10_dd_pct": next_r["cap10_max_dd_pct"],
            "rollover_saved_inr": roll_saved,
            "basis_drag_inr": next_r["basis_drag_inr"],
            "net_pnl_after_spread": next_r["net_pnl_after_spread"],
            "near_net_pnl": near_r["net_pnl"],
        }
        delta_rows.append(d_item)
        ws_d.append([d_item[c] for c in d_cols])
    _autosize_columns(ws_d, 22)

    ws_n = wb.create_sheet("Methodology_Notes")
    ws_n.append(["Topic", "Detail"])
    _style_header(ws_n, 1)
    for k, v in [
        (
            "Universe",
            f"Healed F&O-{eq_count} equities (excl. {', '.join(skipped_indices)}, NIFTYFPI)",
        ),
        ("Idle Cash Yield", "0% (Pure standalone FUT-ONLY, NO pledged collateral)."),
        (
            "Next-Month Pricing",
            "fut_entry = spot_entry * 1.01; linear decay to 0% over 45 calendar days; "
            "0 rollovers if hold_days < 45 else floor(hold_days/30) at 0.55% basis.",
        ),
        (
            "Spread Stress",
            "0.15% round-trip liquidity spread deducted on mid notional in net_pnl_after_spread.",
        ),
        (
            "50/50 Core Blend",
            "True capital-split blend: each leg receives 50% of tier capital "
            "(2.5L/2.5L for 5L, 5L/5L for 10L, 50L/50L for 1Cr).",
        ),
        (
            "Survivorship Bias",
            "Replays current active Healed F&O-220 equities backward; delisted stocks excluded.",
        ),
        ("Runtime (sec)", round(total_sec, 1)),
    ]:
        ws_n.append([k, v])
    _autosize_columns(ws_n, 72)
    wb.save(OUT_LEADERBOARD_XLSX)

    # Markdown summary
    lines = [
        "# QuantPulse Standalone FUT-ONLY Next-Month (`+1.0%` Premium) Simulation",
        "",
        f"- **Generated (UTC):** `{datetime.now(UTC).isoformat()}` "
        f"| **Runtime:** `{total_sec:.1f}s`",
        f"- **Universe:** Healed **F&O-{eq_count}** equities "
        f"(excluded indices: `{', '.join(skipped_indices)}`, plus quarantined `NIFTYFPI`)",
        "- **Capital & Costs:** `5L` / `10L` / `1Cr`, `DEDICATED_RISK`, `STRICT_FNO_LOT`, "
        "`historical` CA-adjusted lot sizing, **0% idle-cash yield (no pledged collateral)**, "
        "April 1, 2026 Futures cost schedule (`0.05%` STT)",
        "",
        "> **Survivorship-Bias Disclosure:** Replays today's active Healed F&O-220 equities "
        "backward (`2015-01-01..2026-12-28`, excluding delisted/exited stocks). Next-month "
        "contract pricing replays realized `BacktestEngine` fills at `spot * 1.01` with 45-day "
        "linear basis convergence, keeping signals and lot sizes identical for clean "
        "apples-to-apples comparison.",
        "",
        "## Next-Month (`+1.0%`) vs. Near-Month Control Delta Table",
        "",
        "| Cap | Strategy | Param Slug | Near CAGR | Next CAGR | Δ CAGR | Near PF | Next PF "
        "| Δ PF | Near C10 DD | Next C10 DD | Rollover Saved (₹) | Basis Drag (₹) "
        "| Near Net (₹) | Next Net+Spread (₹) |",
        "| :---: | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: "
        "| :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for d in delta_rows:
        dpf_s = "-" if d["delta_pf"] is None else f"{float(d['delta_pf']):+.2f}"
        lines.append(
            f"| `{d['cap_label']}` | `{d['strategy_key']}` | `{d['param_slug']}` "
            f"| {d['near_cagr_pct']:.2f}% | {d['next_cagr_pct']:.2f}% "
            f"| {d['delta_cagr_pp']:+.2f} pp | {_fmt_pf(d['near_pf'])} "
            f"| {_fmt_pf(d['next_pf'])} | {dpf_s} "
            f"| -{d['near_cap10_dd_pct']:.2f}% | -{d['next_cap10_dd_pct']:.2f}% "
            f"| {d['rollover_saved_inr']:+,.0f} | {d['basis_drag_inr']:+,.0f} "
            f"| {d['near_net_pnl']:+,.0f} | {d['net_pnl_after_spread']:+,.0f} |"
        )

    lines.extend(
        [
            "",
            "## Full 24-Scenario Leaderboard",
            "",
            "| # | Cap | Mode | Strategy | Param Slug | N | WR% | PF | HoldD "
            "| Net (₹) | Net+Sprd (₹) | CAGR% | C5 PF/DD | C10 PF/DD "
            "| `15-19` | `20-23` | `24-26` | p-val | ExT1 | ExT3 | ExactLot% | Blocked | Diff |",
            "| :---: | :---: | :---: | :--- | :--- | :---: | :---: | :---: | :---: "
            "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: "
            "| :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    )
    for r in rows:
        lines.append(
            f"| {r['idx']:02d} | `{r['cap_label']}` | `{r['mode']}` "
            f"| `{r['strategy_key']}` | `{r['param_slug']}` | {r['n']} "
            f"| {r['wr_pct']:.1f}% | {_fmt_pf(r['pf'])} | {r['avg_hold_days']:.1f} "
            f"| {r['net_pnl']:+,.0f} | {r['net_pnl_after_spread']:+,.0f} "
            f"| {r['cagr_pct']:.2f}% "
            f"| {_fmt_pf(r['cap5_pf'])}/-{r['cap5_max_dd_pct']:.1f}% "
            f"| {_fmt_pf(r['cap10_pf'])}/-{r['cap10_max_dd_pct']:.1f}% "
            f"| {_fmt_pf(r['pf_2015_2019'])}({r['n_2015_2019']}) "
            f"| {_fmt_pf(r['pf_2020_2023'])}({r['n_2020_2023']}) "
            f"| {_fmt_pf(r['pf_2024_2026'])}({r['n_2024_2026']}) "
            f"| {_fmt_p(r['p_value_1s'])} | {_fmt_pf(r['ex_top1_pf'])} "
            f"| {_fmt_pf(r['ex_top3_pf'])} | {r['exact_lot_pct']:.1f}% "
            f"| {r['blocked_by_capital_sizing']} | {r['max_acct_diff']:.2f} |"
        )

    lines.extend(
        [
            "",
            "## Capital-Scaling Feasibility (`5L` vs `10L` vs `1Cr` — `NEAR_MONTH_CONTROL`)",
            "",
            "| Strategy | Param Slug | Cap | N | Blocked (Oversized) | ExactLot% "
            "| PF | Cap-10 PF | CAGR% | Cap-10 DD% |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    )
    for r in rows:
        if r["mode"] != "NEAR_MONTH_CONTROL":
            continue
        lines.append(
            f"| `{r['strategy_key']}` | `{r['param_slug']}` | `{r['cap_label']}` "
            f"| {r['n']} | **{r['blocked_by_capital_sizing']}** | {r['exact_lot_pct']:.1f}% "
            f"| {_fmt_pf(r['pf'])} | {_fmt_pf(r['cap10_pf'])} "
            f"| {r['cagr_pct']:.2f}% | -{r['cap10_max_dd_pct']:.2f}% |"
        )

    OUT_SUMMARY_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    t_all = time.perf_counter()
    SCENARIOS_DIR.mkdir(parents=True, exist_ok=True)

    symbols, skipped_indices = _resolve_healed_fno_220()
    lot_map = get_fno_lot_map(symbols=symbols)
    nifty_reg = precompute_regime_arrays(load_nifty_daily_regime_df("NSE"))
    lot_resolver = HistoricalFnoLotResolver(exchange="NSE", segment="FNO")
    engine = BacktestEngine()
    cost_engine = IndianCostEngine()
    core_defs = build_core_strategies()

    print(
        f"Starting FUT-ONLY Next-Month (+1%) vs Near-Month sim | equities={len(symbols)} "
        f"| skipped_indices={skipped_indices}",
        flush=True,
    )

    # Storage keyed by (strat_id, cap_val)
    raw_trades: dict[tuple[str, float], list[tuple[SimulatedBacktestTrade, str]]] = {}
    blocked_map: dict[tuple[str, float], int] = {}
    span_map: dict[tuple[str, float], tuple[str, str]] = {}

    for cdef in core_defs:
        for cap_val in cdef.run_capitals:
            raw_trades[(cdef.strat_id, cap_val)] = []
            blocked_map[(cdef.strat_id, cap_val)] = 0
            span_map[(cdef.strat_id, cap_val)] = ("2099-12-31", "1900-01-01")

    for sym_i, sym in enumerate(symbols, start=1):
        d_df = read_candles("NSE", "FNO", "1D", sym)
        if d_df.empty or len(d_df) < 31:
            continue
        w_df = read_candles("NSE", "FNO", "1W", sym)
        mo_df = read_candles("NSE", "FNO", "1M", sym)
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

        lot_meta = lot_map.get(sym)
        static_lot = int(lot_meta["lot_size"]) if lot_meta else 1
        sym_cb = lot_resolver.make_symbol_resolver(sym, default_lot_size=static_lot)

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
                    segment="FNO",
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
                    segment="FNO",
                    exchange="NSE",
                    strategy_key=cdef.strategy_key,
                    style=StyleProfile.POSITIONAL,
                    trend_df=t_df_use,
                    momentum_df=d_df,
                    exec_df=d_df,
                    initial_capital=cap_val,
                    lot_size=static_lot,
                    directions=("LONG",),
                    run_mc=False,
                    start_date=START_DATE,
                    end_date=END_DATE,
                    cash_fallback_on_oversized=False,
                    simulate_fno_rollover=True,
                    rollover_basis_pct=ROLLOVER_BASIS_PCT,
                    precomputed_signals=sigs,
                    sahil_params=params,
                    daily_df=d_df,
                    weekly_df=w_df,
                    monthly_df=mo_df if not mo_df.empty else None,
                    risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                    nifty_regime_arrays=nifty_reg,
                    historical_lot_mode="historical",
                    lot_size_resolver=sym_cb,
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

    # Build the 24 scenarios (18 core + 6 50/50 Core Blends)
    scenario_specs: list[
        tuple[
            str,
            float,
            str,
            str,
            str,
            list[tuple[SimulatedBacktestTrade, str]],
            int,
            str,
            str,
        ]
    ] = []
    for cdef in core_defs:
        for mode in ("NEAR_MONTH_CONTROL", "NEXT_MONTH_1PCT"):
            for cap_lbl, cap_val in CAPITAL_TIERS:
                k = (cdef.strat_id, cap_val)
                lo, hi = span_map[k]
                scenario_specs.append(
                    (
                        cap_lbl,
                        cap_val,
                        mode,
                        cdef.strategy_key,
                        cdef.param_slug,
                        raw_trades[k],
                        blocked_map[k],
                        lo if lo <= hi else START_DATE.isoformat(),
                        hi if hi >= lo else END_DATE.isoformat(),
                    )
                )

    for mode in ("NEAR_MONTH_CONTROL", "NEXT_MONTH_1PCT"):
        for cap_lbl, cap_val in CAPITAL_TIERS:
            half_cap = cap_val / 2.0
            k1 = ("testb", half_cap)
            k2 = ("gfs_std", half_cap)
            combined = raw_trades[k1] + raw_trades[k2]
            blk = blocked_map[k1] + blocked_map[k2]
            lo = min(span_map[k1][0], span_map[k2][0])
            hi = max(span_map[k1][1], span_map[k2][1])
            scenario_specs.append(
                (
                    cap_lbl,
                    cap_val,
                    mode,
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
    for idx, (cap_lbl, cap_val, mode, skey, slug, tr_pairs, blk_cnt, d_lo, d_hi) in enumerate(
        scenario_specs, start=1
    ):
        trades = [
            _convert_near_trade(t, stag)
            if mode == "NEAR_MONTH_CONTROL"
            else _replay_next_month_trade(t, cost_engine, stag)
            for t, stag in tr_pairs
        ]
        trades.sort(
            key=lambda t: (
                str(t["entry_time_utc"]),
                str(t["symbol"]),
                str(t["strat_tag"]),
                int(t["trade_id"]),
            )
        )

        span_days = max(1, (date.fromisoformat(d_hi) - date.fromisoformat(d_lo)).days)
        span_years = round(span_days / 365.25, 3)

        all_m = _compute_metrics(trades, initial_capital=cap_val, years=span_years)
        cap5_tr = _filter_cap_n(trades, 5)
        cap10_tr = _filter_cap_n(trades, 10)
        cap5_m = _compute_metrics(cap5_tr, initial_capital=cap_val, years=span_years)
        cap10_m = _compute_metrics(cap10_tr, initial_capital=cap_val, years=span_years)
        cap5_curve, _, _ = _compute_equity_curve(cap5_tr, cap_val)
        cap10_curve, _, _ = _compute_equity_curve(cap10_tr, cap_val)

        regime_rows: list[dict[str, Any]] = []
        reg_map: dict[str, tuple[int, float | None]] = {}
        for reg_label, r_lo, r_hi in _REGIME_SLICES:
            r_yrs = max(
                0.25, (date.fromisoformat(r_hi) - date.fromisoformat(r_lo)).days / 365.25
            )
            for scope, src_list in (("UNCAPPED", trades), ("CAP5", cap5_tr), ("CAP10", cap10_tr)):
                sub = [t for t in src_list if r_lo <= t["entry_date"] <= r_hi]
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

        exact_cnt = sum(1 for t in trades if t["lot_source"] == SOURCE_EXACT_OPTIONS_CA_LOT)
        exact_pct = round(exact_cnt / len(trades) * 100.0, 1) if trades else 0.0
        stem = f"{idx:02d}_{cap_lbl}_{mode}_{skey}_{slug}_LONG"
        row_sum: dict[str, Any] = {
            "idx": idx,
            "scenario_stem": stem,
            "cap_label": cap_lbl,
            "initial_capital": cap_val,
            "mode": mode,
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
            "basis_drag_inr": all_m["basis_drag_inr"],
            "rollover_inr": all_m["rollover_inr"],
            "spread_cost_inr": all_m["spread_cost_inr"],
            "net_pnl": all_m["net_pnl"],
            "net_pnl_after_spread": all_m["net_pnl_after_spread"],
            "cagr_pct": all_m["cagr_pct"],
            "cagr_after_spread_pct": all_m["cagr_after_spread_pct"],
            "cap5_n": cap5_m["n"],
            "cap5_pf": cap5_m["pf"],
            "cap5_net_pnl": cap5_m["net_pnl"],
            "cap5_cagr_pct": cap5_m["cagr_pct"],
            "cap5_max_dd_pct": cap5_m["max_dd_pct"],
            "cap10_n": cap10_m["n"],
            "cap10_pf": cap10_m["pf"],
            "cap10_net_pnl": cap10_m["net_pnl"],
            "cap10_cagr_pct": cap10_m["cagr_pct"],
            "cap10_max_dd_pct": cap10_m["max_dd_pct"],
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
            "exact_lot_pct": exact_pct,
            "blocked_by_capital_sizing": blk_cnt,
            "max_acct_diff": all_m["max_acct_diff"],
        }
        leaderboard_rows.append(row_sum)

        _write_scenario_xlsx(
            SCENARIOS_DIR / f"{stem}.xlsx",
            row_sum,
            trades,
            regime_rows,
            cap5_curve,
            cap10_curve,
        )
        print(
            f"[{idx:02d}/24] {cap_lbl:3s} {mode:18s} {skey:17s} {slug:24s} "
            f"| N={all_m['n']:3d} PF={_fmt_pf(all_m['pf']):>5s} "
            f"CAGR={all_m['cagr_pct']:6.2f}% Blk={blk_cnt:4d} Diff={all_m['max_acct_diff']:.2f}",
            flush=True,
        )
        del trades, cap5_tr, cap10_tr, cap5_curve, cap10_curve, regime_rows
        gc.collect()

    total_sec = time.perf_counter() - t_all
    _write_master_outputs(leaderboard_rows, skipped_indices, len(symbols), total_sec)
    print(f"DONE: 24 scenarios completed in {total_sec:.1f}s -> {OUT_DIR}", flush=True)


if __name__ == "__main__":
    main()
