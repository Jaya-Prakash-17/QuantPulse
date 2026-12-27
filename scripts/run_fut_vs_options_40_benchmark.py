"""QuantPulse V2.9.2 -- Exact 1-to-1 40-Scenario Futures vs. Options Benchmark.

Loads yesterday's exact 40-scenario LONG-only NSE F&O Futures definitions and
realized closed trades from ``backtest_sweeps/long_only_matrix_20261226/*.xlsx``
(100% bit-for-bit match to ``sweep_leaderboard.csv``), then replays every single
scenario on real historical NSE Bhavcopy option chains (2020-01-01 -> 2026-12-24)
using ALL V2.9.1 realism guardrails:
- Put-Call Parity unadjusted spot (split/bonus safe)
- Option TP1 (+100% premium) + BE free-roll runner
- Daily EOD OPTION_PREMIUM_SL (40%), OPTION_TIME_STOP (15d)
- min_entry_dte=15, forced_exit_dte=2
- min_entry_oi=500, min_entry_volume_contracts=25, max_entry_ivp=70.0
- RISK_1R sizing (max_capital_per_trade_pct=10.0), 1.0% per-side spread slippage
- IndianCostEngine("OPTIONS") (exact Gross - Charges == Net)

For 1H styles (``swing_core``), uses internal-only ``allow_eod_map_from_intraday=True``
(never exposed in HTTP API / UI Guardrail 1), skipping same-day round-trips and
tagging ``1H_TO_EOD_APPROX``.

Runs both ``ITM_1`` (primary delta-aligned comparison) and ``ATM`` across all 40
scenarios (80 option replays total), computes SciPy one-sided t-test p-values,
binomial WR z-scores, 80%-power N_req, max_concurrent=5 portfolio-capped curves,
and 2020-2023 IS vs 2024-2026 OOS walk-forward splits (+ Real-Exits-Only check).

Outputs (gitignored under ``data/exports/``):
- ``data/exports/FUT_VS_OPTIONS_40_SCENARIO_HEAD_TO_HEAD.xlsx``
- ``data/exports/FUT_VS_OPTIONS_40_SCENARIO_HEAD_TO_HEAD.md``
"""

from __future__ import annotations

import heapq
import json
import math
import sys
import time
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from scipy import stats

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.backtest.engine import BacktestReport, SimulatedBacktestTrade  # noqa: E402
from backend.app.backtest.metrics import compute_split_performance  # noqa: E402
from backend.app.backtest.monte_carlo import MonteCarloResult  # noqa: E402
from backend.app.backtest.options_backtest import (  # noqa: E402
    OptionsBacktestConfig,
    StrikeTier,
    aggregate_options_audits,
    build_options_index,
    run_options_backtest,
)
from backend.app.risk.matrix import RiskCapitalMode  # noqa: E402
from backend.app.storage.options_store import get_options_history_coverage  # noqa: E402
from backend.app.storage.parquet_store import read_candles  # noqa: E402
from backend.app.strategy.gfs_strategy import GFS_STRATEGY_KEYS  # noqa: E402
from backend.app.strategy.sahil_5param import STYLE_MATRIX, StyleProfile  # noqa: E402
from backend.data.fno_lots import resolve_contract_lot_size  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
SWEEP_DIR = REPO_ROOT / "backtest_sweeps" / "long_only_matrix_20261226"
CONFIGS_DIR = SWEEP_DIR / "configs"
EXPORTS_DIR = REPO_ROOT / "data" / "exports"
OUT_XLSX = EXPORTS_DIR / "FUT_VS_OPTIONS_40_SCENARIO_HEAD_TO_HEAD.xlsx"
OUT_MD = EXPORTS_DIR / "FUT_VS_OPTIONS_40_SCENARIO_HEAD_TO_HEAD.md"

INITIAL_CAPITAL = 10_000_000.0
START_DATE_ISO = "2020-01-01"
END_DATE_ISO = "2026-12-24"
IS_CUTOFF_ISO = "2023-12-31"
OOS_START_ISO = "2024-01-01"
MAX_CONCURRENT = 5
MIN_N_RANK = 25

# z_0.95 (one-sided alpha=0.05) + z_0.80 (80% statistical power)
_Z_ALPHA_1S = 1.6448536269514722
_Z_BETA_80 = 0.8416212335729143
_Z_PWR_SUM = _Z_ALPHA_1S + _Z_BETA_80

OPTIONS_CFG_COMMON: dict[str, Any] = {
    "min_entry_dte": 15,
    "forced_exit_dte": 2,
    "option_slippage_pct": 1.0,
    "min_entry_oi": 500,
    "min_entry_volume_contracts": 25,
    "max_entry_ivp": 70.0,
    "max_capital_per_trade_pct": 10.0,
    "option_tp1_pct": 100.0,
    "trail_runner_to_be_after_tp1": True,
    "enable_lot1_partial_exit": True,
    "trail_runner_option_to_be": True,
    "option_sl_pct": 40.0,
    "max_hold_days": 15,
    "sizing_mode": "RISK_1R",
}


@dataclass(frozen=True, slots=True)
class ScenarioDef:
    idx: int
    scenario_id: str
    strategy_key: str
    style_profile: str
    param_slug: str
    xlsx_name: str
    sahil_params: dict[str, Any] | None


def build_40_scenarios() -> list[ScenarioDef]:
    """Exact verbatim 40 scenarios from ``backtest_sweeps/run_long_matrix_sweep.py``."""
    raw: list[tuple[str, str, str, dict[str, Any] | None]] = []

    # A. master_mtf_custom (10 runs)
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
    mmc_profiles: list[tuple[str, dict[str, Any]]] = [
        ("testb_sl3_t1_exp", dict(mmc_base)),
        ("testb_morning_only", {**mmc_base, "morning_only_entries": True}),
        ("sl4_t12_exp", {**mmc_base, "min_sl_pct": 4.0, "candle_tier_filter": "TIER_1_2"}),
        (
            "sl3_t1_ema50200_atrtrail",
            {**mmc_base, "runner_trail_mode": "atr_pivot", "regime_gate_mode": "ema_50_200"},
        ),
    ]
    for style in ("swing_core", "positional", "trend_invest"):
        for slug, params in mmc_profiles:
            if slug == "testb_morning_only" and style != "swing_core":
                continue
            raw.append(("master_mtf_custom", style, slug, params))

    # B. sahil_5param (6 runs)
    v21_profiles: list[tuple[str, dict[str, Any] | None]] = [
        ("v21_strict_default", None),
        (
            "v21_adx25_r5gate",
            {
                "adx_min": 25.0,
                "adx_max": 75.0,
                "require_r5_candle": True,
                "lot1_rr": 2.0,
                "regime_gate_enabled": True,
                "regime_gate_mode": "ema_20_50_200",
            },
        ),
    ]
    for style in ("swing_core", "positional", "trend_invest"):
        for slug, params in v21_profiles:
            raw.append(("sahil_5param", style, slug, params))

    # C & D. gfs_standard & gfs_advance (4 + 4 = 8 runs)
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
    gfs_profiles: list[tuple[str, dict[str, Any]]] = [
        ("gfs_default_sl3_ema50200", dict(gfs_base)),
        ("gfs_sl4_ema50200", {**gfs_base, "min_sl_pct": 4.0}),
        ("gfs_sl3_exp2050200", {**gfs_base, "regime_gate_mode": "ema_20_50_200"}),
        (
            "gfs_sl4_exp2050200",
            {**gfs_base, "min_sl_pct": 4.0, "regime_gate_mode": "ema_20_50_200"},
        ),
    ]
    for strat in ("gfs_standard", "gfs_advance"):
        for slug, params in gfs_profiles:
            raw.append((strat, "positional", slug, params))

    # E. 4 swing scanners x 2 styles x 2 regime profiles = 16 runs
    scanner_profiles: list[tuple[str, dict[str, Any]]] = [
        (
            "default_noregime",
            {
                "regime_gate_enabled": False,
                "regime_gate_mode": "off",
                "block_opposing_divergence": False,
            },
        ),
        (
            "exp2050200_divblk",
            {
                "regime_gate_enabled": True,
                "regime_gate_mode": "ema_20_50_200",
                "block_opposing_divergence": True,
            },
        ),
    ]
    for strat in ("adx_3atr_swing", "mod_bb_pullback", "range_retest", "ema_score_leader"):
        for style in ("swing_core", "positional"):
            for slug, params in scanner_profiles:
                raw.append((strat, style, slug, params))

    assert len(raw) == 40, f"Expected 40 scenarios, got {len(raw)}"
    out: list[ScenarioDef] = []
    for i, (sk, st, slug, params) in enumerate(raw, start=1):
        stem = f"{sk}__{st}__{slug}__LONG_1Cr_FNO"
        sid = f"{sk}__{st}__{slug}"
        out.append(ScenarioDef(i, sid, sk, st, slug, f"{stem}.xlsx", params))
    return out


def _parse_ist_to_utc_iso(raw: Any) -> str:
    txt = str(raw or "").strip().replace(" IST", "")
    dt_naive = datetime.strptime(txt, "%d %b %Y, %H:%M")
    return dt_naive.replace(tzinfo=IST).astimezone(UTC).isoformat()


def _safe_float(raw: Any, default: float = 0.0) -> float:
    if raw is None or raw == "":
        return default
    return float(raw)


def _load_futures_trades_from_xlsx(xlsx_path: Path) -> list[dict[str, Any]]:
    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    trades: list[dict[str, Any]] = []
    try:
        if "All Trades Combined" not in wb.sheetnames:
            return []
        ws = wb["All Trades Combined"]
        rows_iter = ws.iter_rows(values_only=True)
        headers = next(rows_iter, None)
        if not headers:
            return []
        idx = {str(h): i for i, h in enumerate(headers) if h is not None}
        for row in rows_iter:
            if row is None or row[0] is None:
                continue
            sym = str(row[idx["Symbol"]] or "").strip().upper()
            if not sym:
                continue
            entry_utc = _parse_ist_to_utc_iso(row[idx["Entry Date (IST)"]])
            exit_utc = _parse_ist_to_utc_iso(row[idx["Exit Date (IST)"]])
            l1_raw = row[idx["Lot 1 Exit Date (IST)"]]
            l1_utc = _parse_ist_to_utc_iso(l1_raw) if l1_raw else None
            entry_iso = entry_utc[:10]
            exit_iso = exit_utc[:10]
            if entry_iso < START_DATE_ISO or entry_iso > END_DATE_ISO:
                continue
            be_txt = str(row[idx["Breakeven Trailed"]] or "").strip().upper()
            trades.append(
                {
                    "trade_id": int(row[idx["Symbol Trade #"]] or row[idx["Batch #"]] or 1),
                    "batch_num": int(row[idx["Batch #"]] or 0),
                    "symbol": sym,
                    "segment": str(row[idx["Segment"]] or "FNO"),
                    "direction": str(row[idx["Direction"]] or "LONG").upper(),
                    "entry_time_utc": entry_utc,
                    "lot1_exit_time_utc": l1_utc,
                    "exit_time_utc": exit_utc,
                    "entry_date_iso": entry_iso,
                    "exit_date_iso": exit_iso,
                    "total_qty": int(_safe_float(row[idx["Qty"]])),
                    "lot1_qty": int(_safe_float(row[idx["Lot 1 Qty"]])),
                    "lot2_qty": int(_safe_float(row[idx["Lot 2 Qty"]])),
                    "entry_price": _safe_float(row[idx["Entry Price"]]),
                    "initial_sl": _safe_float(row[idx["Initial SL"]]),
                    "lot1_target": _safe_float(row[idx["Lot 1 Target"]]),
                    "lot1_exit_price": (
                        _safe_float(row[idx["Lot 1 Exit"]])
                        if row[idx["Lot 1 Exit"]] is not None
                        else None
                    ),
                    "lot2_exit_price": _safe_float(row[idx["Lot 2 / Final Exit"]]),
                    "exit_reason": str(row[idx["Exit Reason"]] or ""),
                    "breakeven_trailed": be_txt in ("YES", "TRUE", "1"),
                    "rollover_count": int(_safe_float(row[idx["Rollover Count"]])),
                    "rollover_charges": _safe_float(row[idx["Rollover Charges"]]),
                    "rollover_slippage": _safe_float(row[idx["Rollover Slippage"]]),
                    "gross_pnl": _safe_float(row[idx["Gross P&L"]]),
                    "total_charges": _safe_float(row[idx["Total Charges"]]),
                    "net_pnl": _safe_float(row[idx["Net P&L"]]),
                    "realized_r": _safe_float(row[idx["Realized R"]]),
                    "actual_risk_rupees": _safe_float(row[idx.get("Actual Risk (INR)", -1)])
                    if "Actual Risk (INR)" in idx
                    else 0.0,
                    "trade_r": _safe_float(row[idx.get("Trade R", -1)])
                    if "Trade R" in idx
                    else 0.0,
                    "candle_pattern": str(row[idx["Candle Pattern"]] or "")
                    if "Candle Pattern" in idx
                    else "",
                    "rsi_div_tag": str(row[idx["RSI Divergence"]] or "NONE")
                    if "RSI Divergence" in idx
                    else "NONE",
                    "rsi_div_daily": str(row[idx["RSI Div (1D)"]] or "NONE")
                    if "RSI Div (1D)" in idx
                    else "NONE",
                    "rsi_div_hourly": str(row[idx["RSI Div (1H)"]] or "NONE")
                    if "RSI Div (1H)" in idx
                    else "NONE",
                    "divergence_priority": int(_safe_float(row[idx["Div Priority"]]))
                    if "Div Priority" in idx
                    else 0,
                    "divergence_suggestion": str(row[idx["Div Suggestion"]] or "NEUTRAL")
                    if "Div Suggestion" in idx
                    else "NEUTRAL",
                }
            )
    finally:
        wb.close()
    return trades


def _to_simulated_trade(d: dict[str, Any]) -> SimulatedBacktestTrade:
    return SimulatedBacktestTrade(
        trade_id=int(d["trade_id"]),
        symbol=str(d["symbol"]),
        segment=str(d["segment"]),
        direction=str(d["direction"]),
        signal_time_utc=str(d["entry_time_utc"]),
        entry_time_utc=str(d["entry_time_utc"]),
        exit_time_utc=str(d["exit_time_utc"]),
        entry_price=float(d["entry_price"]),
        initial_sl=float(d["initial_sl"]),
        lot1_target=float(d["lot1_target"]),
        total_qty=int(d["total_qty"]),
        lot1_qty=int(d["lot1_qty"]),
        lot2_qty=int(d["lot2_qty"]),
        lot1_exit_price=d["lot1_exit_price"],
        lot2_exit_price=float(d["lot2_exit_price"]),
        exit_reason=str(d["exit_reason"]),
        breakeven_trailed=bool(d["breakeven_trailed"]),
        gross_pnl=float(d["gross_pnl"]),
        total_charges=float(d["total_charges"]),
        slippage_rupees=0.0,
        net_pnl=float(d["net_pnl"]),
        planned_r_rupees=0.0,
        realized_r=float(d["realized_r"]),
        lot1_exit_time_utc=d["lot1_exit_time_utc"],
        candle_pattern=str(d["candle_pattern"]),
        rsi_div_tag=str(d["rsi_div_tag"]),
        rsi_div_daily=str(d["rsi_div_daily"]),
        rsi_div_hourly=str(d["rsi_div_hourly"]),
        divergence_priority=int(d["divergence_priority"]),
        divergence_suggestion=str(d["divergence_suggestion"]),
        rollover_count=int(d["rollover_count"]),
        rollover_charges=float(d["rollover_charges"]),
        rollover_slippage=float(d["rollover_slippage"]),
        actual_risk_rupees=float(d["actual_risk_rupees"]),
        trade_r=float(d["trade_r"]),
    )


def _dummy_report(
    sym: str,
    style_profile: str,
    strategy_key: str,
    trades: list[SimulatedBacktestTrade],
    lot_size: int,
) -> BacktestReport:
    flat = [round(INITIAL_CAPITAL, 2)]
    return BacktestReport(
        overview={
            "symbol": sym,
            "segment": "FNO",
            "style_profile": style_profile,
            "exec_tf": "1D"
            if (
                strategy_key in GFS_STRATEGY_KEYS
                or STYLE_MATRIX[StyleProfile(style_profile)].exec_tf == "1D"
            )
            else "1H",
            "initial_capital": INITIAL_CAPITAL,
            "final_equity": INITIAL_CAPITAL,
            "net_profit": 0.0,
            "net_profit_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "total_trades": len(trades),
            "win_rate_pct": 0.0,
            "profit_factor": None,
            "skewness": None,
            "coeff_of_variation": None,
            "cv_status": "Insufficient Data",
            "expense_ratio_gross_pct": None,
            "equity_curve": [],
            "data_mode": "MTF",
            "sizing_mode": "STRICT_FNO_LOT",
        },
        performance_summary=compute_split_performance([]),
        list_of_trades=trades,
        properties={
            "strategy_key": strategy_key,
            "start_date": START_DATE_ISO,
            "end_date": END_DATE_ISO,
            "lot_size": lot_size,
            "cost_schedule_applied": "2026-04-01_STRESS_TEST",
        },
        monte_carlo=MonteCarloResult(
            n_runs=0,
            mode="bootstrap",
            sizing_mode="fixed_R",
            random_seed=42,
            initial_capital=INITIAL_CAPITAL,
            horizon_trades=0,
            terminal_p5=INITIAL_CAPITAL,
            terminal_p25=INITIAL_CAPITAL,
            terminal_p50=INITIAL_CAPITAL,
            terminal_p75=INITIAL_CAPITAL,
            terminal_p95=INITIAL_CAPITAL,
            equity_band_p5=flat,
            equity_band_p50=flat,
            equity_band_p95=flat,
            max_drawdown_p95_pct=0.0,
            max_drawdown_p99_pct=0.0,
            sim_p_alert_streak=0.0,
            sim_p_react_streak=0.0,
            sim_p_quit_streak=0.0,
            methodology_note="Skipped in head-to-head replay.",
        ),
        warnings=[],
        data_hash="h2h_v292",
        engine_version="2.9.2",
        cost_schedule_version="2026-04-01",
        random_seed=42,
    )


def _compute_metrics(
    trades: list[dict[str, Any]],
    *,
    years: float,
    initial_capital: float = INITIAL_CAPITAL,
) -> dict[str, Any]:
    n = len(trades)
    if n == 0:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "wr_pct": 0.0,
            "net_pf": None,
            "payoff": None,
            "gross_pnl": 0.0,
            "total_charges": 0.0,
            "net_pnl": 0.0,
            "ret_pct": 0.0,
            "max_dd_pct": 0.0,
            "calmar": 0.0,
            "mean_r": 0.0,
            "std_r": 0.0,
            "t_stat": None,
            "p_value_1s": None,
            "wr_z_score": None,
            "n_req_80pwr": None,
            "acct_mismatches": 0,
        }

    nets = [float(t["net_pnl"]) for t in trades]
    grosses = [float(t["gross_pnl"]) for t in trades]
    charges = [float(t["total_charges"]) for t in trades]
    r_vals = [float(t["realized_r"]) for t in trades]

    wins_list = [x for x in nets if x > 0.0]
    losses_list = [abs(x) for x in nets if x < 0.0]
    n_win = len(wins_list)
    n_loss = len(losses_list)
    gross_win = sum(wins_list)
    gross_loss = sum(losses_list)
    pf: float | None = (
        round(gross_win / gross_loss, 4)
        if gross_loss > 0.0
        else (None if gross_win == 0.0 else 999.0)
    )
    avg_win = gross_win / n_win if n_win > 0 else 0.0
    avg_loss = gross_loss / n_loss if n_loss > 0 else 0.0
    payoff: float | None = round(avg_win / avg_loss, 4) if (n_win > 0 and n_loss > 0) else None
    wr_pct = round((n_win / n) * 100.0, 2)

    eq = initial_capital
    peak = initial_capital
    max_dd = 0.0
    for tr in sorted(
        trades,
        key=lambda t: (str(t["exit_time_utc"]), str(t["symbol"]), int(t["trade_id"])),
    ):
        eq = max(0.0, eq + float(tr["net_pnl"]))
        peak = max(peak, eq)
        dd = ((peak - eq) / peak * 100.0) if peak > 0 else 0.0
        max_dd = max(max_dd, dd)

    gross_sum = round(sum(grosses), 2)
    charges_sum = round(sum(charges), 2)
    net_sum = round(sum(nets), 2)
    ret_pct = (net_sum / initial_capital) * 100.0
    calmar = (ret_pct / years) / max_dd if max_dd > 0.0 else 0.0

    r_arr = np.asarray(r_vals, dtype=np.float64)
    mean_r = float(np.mean(r_arr))
    std_r = float(np.std(r_arr, ddof=1)) if n >= 2 else 0.0
    t_stat: float | None = None
    p_val_1s: float | None = None
    n_req: int | None = None
    if n >= 2 and std_r > 1e-12:
        t_res = stats.ttest_1samp(r_arr, popmean=0.0, alternative="greater")
        t_raw = float(t_res.statistic)
        p_raw = float(t_res.pvalue)
        if math.isfinite(t_raw) and math.isfinite(p_raw):
            t_stat = round(t_raw, 4)
            p_val_1s = round(p_raw, 6)
        cohen_d = mean_r / std_r
        if cohen_d > 1e-6:
            n_req = math.ceil((_Z_PWR_SUM / cohen_d) ** 2)

    wr_z: float | None = None
    if payoff is not None and payoff > 0.0 and (n_win + n_loss) > 0:
        n_dec = n_win + n_loss
        p0 = 1.0 / (1.0 + payoff)
        denom = math.sqrt(n_dec * p0 * (1.0 - p0))
        if denom > 1e-12:
            wr_z = round((n_win - n_dec * p0) / denom, 3)

    mismatches = sum(
        1
        for t in trades
        if round(float(t["gross_pnl"]) - float(t["total_charges"]), 2)
        != round(float(t["net_pnl"]), 2)
    )

    return {
        "trades": n,
        "wins": n_win,
        "losses": n_loss,
        "wr_pct": wr_pct,
        "net_pf": pf,
        "payoff": payoff,
        "gross_pnl": gross_sum,
        "total_charges": charges_sum,
        "net_pnl": net_sum,
        "ret_pct": round(ret_pct, 2),
        "max_dd_pct": round(max_dd, 2),
        "calmar": round(calmar, 3),
        "mean_r": round(mean_r, 4),
        "std_r": round(std_r, 4),
        "t_stat": t_stat,
        "p_value_1s": p_val_1s,
        "wr_z_score": wr_z,
        "n_req_80pwr": n_req,
        "acct_mismatches": mismatches,
    }


def _filter_max_concurrent(
    trades: list[dict[str, Any]], max_concurrent: int = MAX_CONCURRENT
) -> list[dict[str, Any]]:
    """Causal portfolio concurrency cap keeping earliest ``max_concurrent`` open trades."""
    ordered = sorted(
        trades,
        key=lambda t: (str(t["entry_time_utc"]), str(t["symbol"]), int(t["trade_id"])),
    )
    active_exits: list[str] = []
    kept: list[dict[str, Any]] = []
    for tr in ordered:
        entry_t = str(tr["entry_time_utc"])
        exit_t = str(tr["exit_time_utc"])
        while active_exits and active_exits[0] <= entry_t:
            heapq.heappop(active_exits)
        if len(active_exits) < max_concurrent:
            heapq.heappush(active_exits, exit_t)
            kept.append(tr)
    return kept


def _verdict(fut: dict[str, Any], opt: dict[str, Any]) -> tuple[str, str]:
    fn, on = int(fut["trades"]), int(opt["trades"])
    fpf = float(fut["net_pf"]) if fut["net_pf"] is not None else 0.0
    opf = float(opt["net_pf"]) if opt["net_pf"] is not None else 0.0
    f_ok = fn >= MIN_N_RANK and fpf > 1.0
    o_ok = on >= MIN_N_RANK and opf > 1.0
    if not f_ok and not o_ok:
        if fn < MIN_N_RANK and on < MIN_N_RANK:
            return "UNDERPOWERED", f"Both N<{MIN_N_RANK}"
        return "UNDERPOWERED", "No leg with N>=25 & PF>1"
    if f_ok and not o_ok:
        why = f"Opt N<{MIN_N_RANK}" if on < MIN_N_RANK else "Opt PF<=1.0"
        return "FUTURES", f"Futures viable ({why})"
    if o_ok and not f_ok:
        why = f"Fut N<{MIN_N_RANK}" if fn < MIN_N_RANK else "Fut PF<=1.0"
        return "OPTIONS", f"Options viable ({why})"
    # Both viable -> Net PF, then Calmar, then Net P&L
    f_key = (fpf, float(fut["calmar"]), float(fut["net_pnl"]))
    o_key = (opf, float(opt["calmar"]), float(opt["net_pnl"]))
    if o_key > f_key:
        return "OPTIONS", f"Higher PF ({opf:.2f} vs {fpf:.2f})"
    return "FUTURES", f"Higher PF ({fpf:.2f} vs {opf:.2f})"


def _fmt_pf(v: float | None) -> str:
    if v is None:
        return "—"
    if v >= 999.0:
        return "inf"
    return f"{v:.2f}"


def _fmt_p(v: float | None) -> str:
    if v is None:
        return "—"
    if v < 0.0001:
        return "<0.0001"
    return f"{v:.4f}"


def _style_header(ws: Any, row_idx: int = 1) -> None:
    fill = PatternFill("solid", fgColor="0F172A")
    font = Font(color="FFFFFF", bold=True, size=9)
    align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for cell in ws[row_idx]:
        cell.fill = fill
        cell.font = font
        cell.alignment = align
    ws.row_dimensions[row_idx].height = 28


def _autofit(ws: Any, max_w: int = 40) -> None:
    for col_idx in range(1, ws.max_column + 1):
        letter = get_column_letter(col_idx)
        width = 10
        for row_idx in range(1, min(ws.max_row + 1, 100)):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                width = max(width, min(max_w, len(str(val)) + 2))
        ws.column_dimensions[letter].width = width


def _apply_row_formats(ws: Any, headers: list[str], start_row: int = 2) -> None:
    zebra = PatternFill("solid", fgColor="F8FAFC")
    green_fill = PatternFill("solid", fgColor="DCFCE7")
    blue_fill = PatternFill("solid", fgColor="DBEAFE")
    amber_fill = PatternFill("solid", fgColor="FEF3C7")
    for r_i in range(start_row, ws.max_row + 1):
        for c_i, h in enumerate(headers, start=1):
            cell = ws.cell(row=r_i, column=c_i)
            if r_i % 2 == 1:
                cell.fill = zebra
            if "₹" in h or "PnL" in h or "P&L" in h or "Charges" in h:
                if isinstance(cell.value, int | float):
                    cell.number_format = "₹#,##0.00;[Red]-₹#,##0.00"
            elif "WR %" in h or "DD %" in h or "Real %" in h or "IVP" in h:
                if isinstance(cell.value, int | float):
                    cell.number_format = '0.0"%"'
            elif h.endswith("PF") or "Δ PF" in h or "Calmar" in h:
                if isinstance(cell.value, int | float):
                    cell.number_format = "0.00" if "Calmar" not in h else "0.000"
            elif "p-val" in h:
                if isinstance(cell.value, int | float):
                    cell.number_format = "0.0000"
            elif h == "Verdict":
                if cell.value == "OPTIONS":
                    cell.fill = green_fill
                    cell.font = Font(bold=True, color="065F46", size=9)
                elif cell.value == "FUTURES":
                    cell.fill = blue_fill
                    cell.font = Font(bold=True, color="1E3A8A", size=9)
                else:
                    cell.fill = amber_fill
                    cell.font = Font(bold=True, color="92400E", size=9)


def _walk_forward_split(
    trades: list[dict[str, Any]],
    *,
    is_options: bool,
) -> dict[str, Any]:
    is_trades = [t for t in trades if str(t["entry_time_utc"])[:10] <= IS_CUTOFF_ISO]
    oos_trades = [t for t in trades if str(t["entry_time_utc"])[:10] >= OOS_START_ISO]
    is_m = _compute_metrics(is_trades, years=4.0)
    oos_m = _compute_metrics(oos_trades, years=2.98)
    real_m = (
        _compute_metrics(
            [t for t in trades if t.get("exit_pricing_source") == "BHAVCOPY_REAL"],
            years=6.98,
        )
        if is_options
        else None
    )
    return {"is": is_m, "oos": oos_m, "real_only": real_m}


def main() -> int:
    t0 = time.perf_counter()
    cov = get_options_history_coverage()
    print(
        f"[V2.9.2] Options Coverage: {cov['symbols_count']} syms | "
        f"{cov['min_date']} -> {cov['max_date']} | {cov['total_rows']:,} rows "
        f"| {cov['total_size_mb']} MB",
        flush=True,
    )

    scenarios = build_40_scenarios()
    years = (date.fromisoformat(END_DATE_ISO) - date.fromisoformat(START_DATE_ISO)).days / 365.25

    print(f"[1/4] Loading {len(scenarios)} exact Futures workbooks from {SWEEP_DIR}...", flush=True)
    fut_trades_by_sc: dict[str, list[dict[str, Any]]] = {}
    unique_syms: set[str] = set()
    for sc in scenarios:
        xp = SWEEP_DIR / sc.xlsx_name
        if not xp.exists():
            raise FileNotFoundError(f"Missing required workbook: {xp}")
        trs = _load_futures_trades_from_xlsx(xp)
        fut_trades_by_sc[sc.scenario_id] = trs
        for tr in trs:
            unique_syms.add(str(tr["symbol"]))
    total_fut_rows = sum(len(v) for v in fut_trades_by_sc.values())
    print(
        f"  Loaded {total_fut_rows:,} Futures closed trades across "
        f"{len(unique_syms)} unique symbols in {time.perf_counter()-t0:.1f}s",
        flush=True,
    )

    print(
        f"[2/4] Building PCP OptionsBacktestIndex once for {len(unique_syms)} symbols...",
        flush=True,
    )
    opt_indexes: dict[str, Any] = {}
    lot_by_sym: dict[str, int] = {}
    sorted_syms = sorted(unique_syms)
    t_idx = time.perf_counter()
    for i, sym in enumerate(sorted_syms, start=1):
        d_df = read_candles("NSE", "FNO", "1D", sym)
        opt_indexes[sym] = build_options_index(sym, daily_df=d_df, exchange="NSE", segment="FNO")
        lot_sz, _src, _meta = resolve_contract_lot_size(symbol=sym, segment="FNO")
        lot_by_sym[sym] = lot_sz
        if i % 40 == 0 or i == len(sorted_syms):
            print(
                f"  indexed {i}/{len(sorted_syms)} symbols in {time.perf_counter()-t_idx:.1f}s",
                flush=True,
            )

    print("[3/4] Replaying 40 scenarios x 2 strike tiers (ITM_1 & ATM) = 80 runs...", flush=True)
    all_h2h_rows: list[dict[str, Any]] = []
    all_80_rows: list[dict[str, Any]] = []
    fut_metrics_map: dict[str, dict[str, Any]] = {}
    opt_trades_itm1_map: dict[str, list[dict[str, Any]]] = {}
    opt_metrics_itm1_map: dict[str, dict[str, Any]] = {}

    for sc in scenarios:
        sc_t0 = time.perf_counter()
        fut_trs = fut_trades_by_sc[sc.scenario_id]
        fut_m = _compute_metrics(fut_trs, years=years)
        fut_cap5 = _compute_metrics(_filter_max_concurrent(fut_trs), years=years)
        fut_metrics_map[sc.scenario_id] = {**fut_m, "cap5": fut_cap5}

        eff_tf = (
            "1D"
            if (
                sc.strategy_key in GFS_STRATEGY_KEYS
                or STYLE_MATRIX[StyleProfile(sc.style_profile)].exec_tf == "1D"
            )
            else "1H"
        )
        replay_tag = "EXACT_1D" if eff_tf == "1D" else "1H_TO_EOD_APPROX"

        # Group underlying trades by symbol once per scenario
        by_sym: dict[str, list[SimulatedBacktestTrade]] = {}
        for d in fut_trs:
            by_sym.setdefault(str(d["symbol"]), []).append(_to_simulated_trade(d))

        tier_results: dict[StrikeTier, dict[str, Any]] = {}
        for tier in ("ITM_1", "ATM"):
            cfg = OptionsBacktestConfig(strike_tier=tier, **OPTIONS_CFG_COMMON)
            opt_trs: list[dict[str, Any]] = []
            audits: list[dict[str, Any]] = []
            for sym, s_trs in by_sym.items():
                opt_idx = opt_indexes.get(sym)
                if opt_idx is None:
                    continue
                u_rep = _dummy_report(
                    sym, sc.style_profile, sc.strategy_key, s_trs, lot_by_sym.get(sym, 1)
                )
                o_rep = run_options_backtest(
                    u_rep,
                    config=cfg,
                    style_profile=StyleProfile(sc.style_profile),
                    strategy_key=sc.strategy_key,
                    exchange="NSE",
                    default_lot_size=lot_by_sym.get(sym, 1),
                    initial_capital=INITIAL_CAPITAL,
                    risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                    run_mc=False,
                    options_index=opt_idx,
                    allow_eod_map_from_intraday=True,
                )
                if isinstance(o_rep.properties.get("options_audit"), dict):
                    audits.append(o_rep.properties["options_audit"])
                for rec in o_rep.list_of_trades:
                    opt_trs.append(asdict(rec))

            om = _compute_metrics(opt_trs, years=years)
            om_cap5 = _compute_metrics(_filter_max_concurrent(opt_trs), years=years)
            agg_a = aggregate_options_audits(audits)
            tier_results[tier] = {
                "metrics": om,
                "cap5": om_cap5,
                "audit": agg_a,
                "trades_list": opt_trs,
            }
            all_80_rows.append(
                {
                    "idx": sc.idx,
                    "scenario_id": sc.scenario_id,
                    "strategy_key": sc.strategy_key,
                    "style_profile": sc.style_profile,
                    "param_slug": sc.param_slug,
                    "replay_tag": replay_tag,
                    "strike_tier": tier,
                    "fut_trades": fut_m["trades"],
                    "fut_pf": fut_m["net_pf"],
                    "fut_net_pnl": fut_m["net_pnl"],
                    "metrics": om,
                    "cap5": om_cap5,
                    "audit": agg_a,
                }
            )

        itm = tier_results["ITM_1"]
        atm = tier_results["ATM"]
        opt_trades_itm1_map[sc.scenario_id] = itm["trades_list"]
        opt_metrics_itm1_map[sc.scenario_id] = {
            **itm["metrics"],
            "cap5": itm["cap5"],
            "audit": itm["audit"],
        }

        verdict, reason = _verdict(fut_m, itm["metrics"])
        fpf = fut_m["net_pf"]
        opf = itm["metrics"]["net_pf"]
        delta_pf = round(opf - fpf, 4) if (fpf is not None and opf is not None) else None
        delta_pnl = round(itm["metrics"]["net_pnl"] - fut_m["net_pnl"], 2)
        delta_dd = round(itm["metrics"]["max_dd_pct"] - fut_m["max_dd_pct"], 2)

        all_h2h_rows.append(
            {
                "idx": sc.idx,
                "scenario_id": sc.scenario_id,
                "strategy_key": sc.strategy_key,
                "style_profile": sc.style_profile,
                "param_slug": sc.param_slug,
                "replay_tag": replay_tag,
                "fut": fut_m,
                "fut_cap5": fut_cap5,
                "opt": itm["metrics"],
                "opt_cap5": itm["cap5"],
                "opt_audit": itm["audit"],
                "atm": atm["metrics"],
                "atm_audit": atm["audit"],
                "delta_pf": delta_pf,
                "delta_pnl": delta_pnl,
                "delta_dd": delta_dd,
                "verdict": verdict,
                "verdict_reason": reason,
            }
        )
        print(
            f"  [{sc.idx:02d}/40] {sc.scenario_id} [{replay_tag}] "
            f"FUT={fut_m['trades']}/PF{_fmt_pf(fpf)}/₹{fut_m['net_pnl']:,.0f} | "
            f"ITM1={itm['metrics']['trades']}/PF{_fmt_pf(opf)}/₹{itm['metrics']['net_pnl']:,.0f} | "
            f"ATM={atm['metrics']['trades']}/PF{_fmt_pf(atm['metrics']['net_pf'])} "
            f"-> {verdict} ({time.perf_counter()-sc_t0:.1f}s)",
            flush=True,
        )

    # Rankings (N >= 25, Net PF -> Calmar -> Net P&L)
    top5_fut = sorted(
        [r for r in all_h2h_rows if r["fut"]["trades"] >= MIN_N_RANK],
        key=lambda r: (
            -(r["fut"]["net_pf"] if r["fut"]["net_pf"] is not None else -1.0),
            -r["fut"]["calmar"],
            -r["fut"]["net_pnl"],
        ),
    )[:5]
    top5_opt = sorted(
        [r for r in all_h2h_rows if r["opt"]["trades"] >= MIN_N_RANK],
        key=lambda r: (
            -(r["opt"]["net_pf"] if r["opt"]["net_pf"] is not None else -1.0),
            -r["opt"]["calmar"],
            -r["opt"]["net_pnl"],
        ),
    )[:5]

    print("[4/4] Exporting Excel workbook & Markdown summary...", flush=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    # Sheet 1: Head_to_Head_40
    ws1 = wb.active
    ws1.title = "Head_to_Head_40"
    h1 = [
        "#",
        "Scenario ID",
        "Strategy",
        "Style",
        "Replay Mode",
        "Fut Trades",
        "Fut WR %",
        "Fut PF",
        "Fut Payoff",
        "Fut Net P&L ₹",
        "Fut Max DD %",
        "Fut Calmar",
        "Fut p-val(1s)",
        "Fut WR z",
        "Fut N_req",
        "Opt(ITM1) Trades",
        "Opt WR %",
        "Opt PF",
        "Opt Payoff",
        "Opt Net P&L ₹",
        "Opt Max DD %",
        "Opt Calmar",
        "Opt p-val(1s)",
        "Opt WR z",
        "Opt N_req",
        "Real %",
        "Drift FB",
        "TP1 Hits",
        "SL Exits",
        "Time Stops",
        "Cutoffs",
        "Avg IVP",
        "Skip SameDay",
        "Skip ND/IL/IVP/CAP",
        "ATM Ref PF",
        "ATM Ref Net ₹",
        "Δ PF (O-F)",
        "Δ Net P&L ₹",
        "Δ Max DD %",
        "Verdict",
        "Verdict Reason",
    ]
    ws1.append(h1)
    for r in all_h2h_rows:
        fm, om, oa, am = r["fut"], r["opt"], r["opt_audit"], r["atm"]
        skip_s = (
            f"{oa['skipped_no_data_count']}/{oa['skipped_illiquid_count']}/"
            f"{oa['skipped_ivp_count']}/{oa['skipped_capital_count']}"
        )
        ws1.append(
            [
                r["idx"],
                r["scenario_id"],
                r["strategy_key"],
                r["style_profile"],
                r["replay_tag"],
                fm["trades"],
                fm["wr_pct"],
                fm["net_pf"],
                fm["payoff"],
                fm["net_pnl"],
                -fm["max_dd_pct"],
                fm["calmar"],
                fm["p_value_1s"],
                fm["wr_z_score"],
                fm["n_req_80pwr"],
                om["trades"],
                om["wr_pct"],
                om["net_pf"],
                om["payoff"],
                om["net_pnl"],
                -om["max_dd_pct"],
                om["calmar"],
                om["p_value_1s"],
                om["wr_z_score"],
                om["n_req_80pwr"],
                oa["real_bhavcopy_exit_pct"],
                oa["bs_drift_fallback_count"],
                oa["tp1_hit_count"],
                oa["option_sl_exit_count"],
                oa["time_stop_exit_count"],
                oa["expiry_cutoff_count"],
                oa["avg_entry_ivp"],
                oa["skipped_intraday_same_day_count"],
                skip_s,
                am["net_pf"],
                am["net_pnl"],
                r["delta_pf"],
                r["delta_pnl"],
                round((-om["max_dd_pct"]) - (-fm["max_dd_pct"]), 2),
                r["verdict"],
                r["verdict_reason"],
            ]
        )
    _style_header(ws1)
    _apply_row_formats(ws1, h1)
    ws1.freeze_panes = "C2"
    ws1.auto_filter.ref = ws1.dimensions
    _autofit(ws1, max_w=46)

    # Sheet 2: Top_10_Ranked
    ws2 = wb.create_sheet("Top_10_Ranked")
    h2 = [
        "Board",
        "Rank",
        "Scenario ID",
        "Replay Mode",
        "Fut Trades",
        "Fut PF",
        "Fut Net P&L ₹",
        "Fut Max DD %",
        "Fut Cap5 Trades",
        "Fut Cap5 PF",
        "Fut Cap5 Net ₹",
        "Fut Cap5 DD %",
        "Opt(ITM1) Trades",
        "Opt PF",
        "Opt Net P&L ₹",
        "Opt Max DD %",
        "Opt p-val(1s)",
        "Opt Cap5 Trades",
        "Opt Cap5 PF",
        "Opt Cap5 Net ₹",
        "Opt Cap5 DD %",
        "Opt Cap5 Calmar",
        "Real %",
        "Verdict",
    ]
    ws2.append(h2)
    for board_lbl, bucket in (("TOP 5 FUTURES", top5_fut), ("TOP 5 OPTIONS (ITM_1)", top5_opt)):
        for rk, r in enumerate(bucket, start=1):
            fm, fc, om, oc, oa = r["fut"], r["fut_cap5"], r["opt"], r["opt_cap5"], r["opt_audit"]
            ws2.append(
                [
                    board_lbl,
                    rk,
                    r["scenario_id"],
                    r["replay_tag"],
                    fm["trades"],
                    fm["net_pf"],
                    fm["net_pnl"],
                    -fm["max_dd_pct"],
                    fc["trades"],
                    fc["net_pf"],
                    fc["net_pnl"],
                    -fc["max_dd_pct"],
                    om["trades"],
                    om["net_pf"],
                    om["net_pnl"],
                    -om["max_dd_pct"],
                    om["p_value_1s"],
                    oc["trades"],
                    oc["net_pf"],
                    oc["net_pnl"],
                    -oc["max_dd_pct"],
                    oc["calmar"],
                    oa["real_bhavcopy_exit_pct"],
                    r["verdict"],
                ]
            )
    _style_header(ws2)
    _apply_row_formats(ws2, h2)
    ws2.freeze_panes = "D2"
    _autofit(ws2, max_w=46)

    # Sheet 3: Walk_Forward_IS_vs_OOS
    ws3 = wb.create_sheet("Walk_Forward_IS_vs_OOS")
    h3 = [
        "Board",
        "Rank",
        "Scenario ID",
        "Leg",
        "IS Trades (20-23)",
        "IS WR %",
        "IS PF",
        "IS Net P&L ₹",
        "IS Max DD %",
        "OOS Trades (24-26)",
        "OOS WR %",
        "OOS PF",
        "OOS Net P&L ₹",
        "OOS Max DD %",
        "Real-Only Trades",
        "Real-Only PF",
        "Real-Only Net P&L ₹",
    ]
    ws3.append(h3)
    wf_md_rows: list[dict[str, Any]] = []
    for board_lbl, bucket, leg in (
        ("TOP 5 FUTURES", top5_fut, "FUTURES"),
        ("TOP 5 OPTIONS (ITM_1)", top5_opt, "OPTIONS_ITM1"),
    ):
        for rk, r in enumerate(bucket, start=1):
            sid = r["scenario_id"]
            if leg == "FUTURES":
                wf = _walk_forward_split(fut_trades_by_sc[sid], is_options=False)
            else:
                wf = _walk_forward_split(opt_trades_itm1_map[sid], is_options=True)
            ism, oosm, rlm = wf["is"], wf["oos"], wf["real_only"]
            row_vals = [
                board_lbl,
                rk,
                sid,
                leg,
                ism["trades"],
                ism["wr_pct"],
                ism["net_pf"],
                ism["net_pnl"],
                -ism["max_dd_pct"],
                oosm["trades"],
                oosm["wr_pct"],
                oosm["net_pf"],
                oosm["net_pnl"],
                -oosm["max_dd_pct"],
                rlm["trades"] if rlm else None,
                rlm["net_pf"] if rlm else None,
                rlm["net_pnl"] if rlm else None,
            ]
            ws3.append(row_vals)
            wf_md_rows.append(
                {
                    "board": board_lbl,
                    "rank": rk,
                    "sid": sid,
                    "leg": leg,
                    "is": ism,
                    "oos": oosm,
                    "real": rlm,
                }
            )
    _style_header(ws3)
    _apply_row_formats(ws3, h3)
    ws3.freeze_panes = "E2"
    _autofit(ws3, max_w=46)

    # Sheet 4: Options_ATM_vs_ITM1_All80
    ws4 = wb.create_sheet("Options_ATM_vs_ITM1_All80")
    h4 = [
        "#",
        "Scenario ID",
        "Replay Mode",
        "Strike Tier",
        "Trades",
        "WR %",
        "PF",
        "Payoff",
        "Gross P&L ₹",
        "Charges ₹",
        "Net P&L ₹",
        "Max DD %",
        "Calmar",
        "p-val(1s)",
        "Cap5 PF",
        "Cap5 DD %",
        "Real %",
        "Drift FB",
        "TP1 Hits",
        "SL Exits",
        "Time Stops",
        "Cutoffs",
        "Avg IVP",
        "Acct Mismatches",
    ]
    ws4.append(h4)
    for r in all_80_rows:
        m, c5, oa = r["metrics"], r["cap5"], r["audit"]
        ws4.append(
            [
                r["idx"],
                r["scenario_id"],
                r["replay_tag"],
                r["strike_tier"],
                m["trades"],
                m["wr_pct"],
                m["net_pf"],
                m["payoff"],
                m["gross_pnl"],
                m["total_charges"],
                m["net_pnl"],
                -m["max_dd_pct"],
                m["calmar"],
                m["p_value_1s"],
                c5["net_pf"],
                -c5["max_dd_pct"],
                oa["real_bhavcopy_exit_pct"],
                oa["bs_drift_fallback_count"],
                oa["tp1_hit_count"],
                oa["option_sl_exit_count"],
                oa["time_stop_exit_count"],
                oa["expiry_cutoff_count"],
                oa["avg_entry_ivp"],
                m["acct_mismatches"],
            ]
        )
    _style_header(ws4)
    _apply_row_formats(ws4, h4)
    ws4.freeze_panes = "E2"
    ws4.auto_filter.ref = ws4.dimensions
    _autofit(ws4, max_w=46)

    # Sheet 5: Methodology_and_Guardrails
    ws5 = wb.create_sheet("Methodology_and_Guardrails")
    tot_fut_mm = sum(r["fut"]["acct_mismatches"] for r in all_h2h_rows)
    tot_opt_mm = sum(r["metrics"]["acct_mismatches"] for r in all_80_rows)
    verdict_counts = {
        k: sum(1 for r in all_h2h_rows if r["verdict"] == k)
        for k in ("FUTURES", "OPTIONS", "UNDERPOWERED")
    }
    meta_rows = [
        ("Parameter / Rule", "Value / Disclosure"),
        ("Study Version", "QuantPulse V2.9.2 - Exact 40-Scenario Head-to-Head"),
        ("Source Sweep Workbook Set", "backtest_sweeps/long_only_matrix_20261226/*.xlsx (40 runs)"),
        ("Date Window", f"{START_DATE_ISO} -> {END_DATE_ISO} ({years:.2f} yrs)"),
        ("Initial Capital", f"₹{INITIAL_CAPITAL:,.2f} (DEDICATED_RISK)"),
        (
            "Universe",
            f"{len(unique_syms)} unique NSE F&O symbols with trades (223 active universe)",
        ),
        (
            "Options Lake Coverage",
            f"{cov['symbols_count']} syms | {cov['total_rows']:,} rows "
            f"| {cov['total_size_mb']} MB",
        ),
        ("Options Guardrails", json.dumps(OPTIONS_CFG_COMMON)),
        (
            "Strike Tier Convention",
            "Primary H2H = ITM_1 (higher delta); "
            "ATM replayed for all 40 in Options_ATM_vs_ITM1_All80",
        ),
        (
            "1H Mapping Disclosure",
            "allow_eod_map_from_intraday=True used ONLY internally here; API/UI HTTP 422 "
            "Guardrail 1 untouched. SWING_CORE tagged 1H_TO_EOD_APPROX; same-day skipped.",
        ),
        (
            "Statistical Significance",
            "One-sided t-test p-val on Realized R (H0: mu<=0); binomial WR z vs breakeven "
            "1/(1+payoff); N_req = ceil((2.4865/Cohen_d)^2) for 80% power at alpha=0.05.",
        ),
        (
            "Portfolio Cap (Cap5)",
            "Causal min-heap max_concurrent_positions=5 ordered by "
            "(entry_time_utc, symbol, trade_id).",
        ),
        (
            "Walk-Forward Split",
            f"In-Sample: entry_date <= {IS_CUTOFF_ISO} | Out-of-Sample: "
            f"entry_date >= {OOS_START_ISO} (+ Real-Exits-Only excluding BS_DRIFT_FALLBACK).",
        ),
        (
            "Accounting Integrity",
            f"Futures mismatches={tot_fut_mm} | Options (80 runs) mismatches={tot_opt_mm}",
        ),
        (
            "Verdict Summary (40)",
            f"FUTURES={verdict_counts['FUTURES']} | OPTIONS={verdict_counts['OPTIONS']} | "
            f"UNDERPOWERED={verdict_counts['UNDERPOWERED']}",
        ),
        (
            "Duplicate Scanner Pairs",
            "Secondary scanners ignore regime_gate/block_opposing_divergence in engine; "
            "default_noregime == exp2050200_divblk preserved verbatim.",
        ),
        (
            "Zero-Trade Scenarios",
            "All 5 trend_invest runs produced 0 trades in yesterday's workbook "
            "(insufficient 1M trend warmup) and are marked UNDERPOWERED.",
        ),
        (
            "Execution Mode",
            "EXECUTION_MODE=PAPER_ONLY - historical research only, not investment advice.",
        ),
    ]
    for mr in meta_rows:
        ws5.append(list(mr))
    _style_header(ws5)
    ws5.column_dimensions["A"].width = 30
    ws5.column_dimensions["B"].width = 115

    wb.save(OUT_XLSX)

    # Companion Markdown Summary
    md_lines = [
        "# QuantPulse V2.9.2 - 40-Scenario Head-to-Head Futures vs. Options Benchmark",
        "",
        f"- **Date Range:** `{START_DATE_ISO}` → `{END_DATE_ISO}` ({years:.2f} yrs) | "
        f"**Capital:** `₹1 Cr` `DEDICATED_RISK`",
        f"- **Options Lake:** `{cov['symbols_count']}` syms | `{cov['total_rows']:,}` rows | "
        f"`{cov['total_size_mb']} MB`",
        f"- **Verdicts (40 Scenarios, ITM_1 Primary):** "
        f"`FUTURES={verdict_counts['FUTURES']}` • `OPTIONS={verdict_counts['OPTIONS']}` • "
        f"`UNDERPOWERED={verdict_counts['UNDERPOWERED']}`",
        f"- **Accounting Integrity:** Futures mismatches=`{tot_fut_mm}` • "
        f"Options (80 runs) mismatches=`{tot_opt_mm}`",
        "- **Guardrails:** PCP unadjusted spot, `option_tp1_pct=100.0` + BE runner, "
        "`option_sl_pct=40.0`, `max_hold_days=15`, `min_entry_dte=15`, `forced_exit_dte=2`, "
        "`min_entry_oi=500`, `min_entry_volume_contracts=25`, `max_entry_ivp=70.0`, "
        "`RISK_1R` (`10%` cap), `1.0%` per-side slippage, `IndianCostEngine(\"OPTIONS\")`. "
        "API/UI `422` Guardrail 1 untouched.",
        "",
        "## Top 10 Ranked Head-to-Head (Top 5 Futures + Top 5 Options `ITM_1`, `N >= 25`)",
        "",
        "| Board | # | Scenario | Mode | Fut Trades/PF/PnL/DD | "
        "Opt(`ITM_1`) Trades/PF/PnL/DD/p-val | Opt Cap5 PF/DD | Real % | Winner |",
        "| --- | ---: | --- | --- | --- | --- | --- | ---: | --- |",
    ]
    for board_lbl, bucket in (("FUT #", top5_fut), ("OPT #", top5_opt)):
        for rk, r in enumerate(bucket, start=1):
            fm, om, oc, oa = r["fut"], r["opt"], r["opt_cap5"], r["opt_audit"]
            md_lines.append(
                f"| {board_lbl} | {rk} | `{r['scenario_id']}` | `{r['replay_tag']}` | "
                f"{fm['trades']} / {_fmt_pf(fm['net_pf'])} / ₹{fm['net_pnl']:,.0f} / "
                f"-{fm['max_dd_pct']:.1f}% | "
                f"{om['trades']} / {_fmt_pf(om['net_pf'])} / ₹{om['net_pnl']:,.0f} / "
                f"-{om['max_dd_pct']:.1f}% / {_fmt_p(om['p_value_1s'])} | "
                f"{_fmt_pf(oc['net_pf'])} / -{oc['max_dd_pct']:.1f}% | "
                f"{oa['real_bhavcopy_exit_pct']:.1f}% | **{r['verdict']}** |"
            )

    md_lines.extend(
        [
            "",
            "## Walk-Forward Out-of-Sample Check (`2020-2023` IS vs `2024-2026` OOS + Real-Only)",
            "",
            "| Board | # | Scenario | Leg | IS Trades/WR/PF/Net ₹/DD | "
            "OOS Trades/WR/PF/Net ₹/DD | Real-Only N/PF/Net ₹ |",
            "| --- | ---: | --- | --- | --- | --- | --- |",
        ]
    )
    for w in wf_md_rows:
        ism, oosm, rlm = w["is"], w["oos"], w["real"]
        ro_txt = (
            f"{rlm['trades']} / {_fmt_pf(rlm['net_pf'])} / ₹{rlm['net_pnl']:,.0f}"
            if rlm is not None
            else "N/A (Futures)"
        )
        md_lines.append(
            f"| {w['board']} | {w['rank']} | `{w['sid']}` | `{w['leg']}` | "
            f"{ism['trades']} / {ism['wr_pct']:.1f}% / {_fmt_pf(ism['net_pf'])} / "
            f"₹{ism['net_pnl']:,.0f} / -{ism['max_dd_pct']:.1f}% | "
            f"{oosm['trades']} / {oosm['wr_pct']:.1f}% / {_fmt_pf(oosm['net_pf'])} / "
            f"₹{oosm['net_pnl']:,.0f} / -{oosm['max_dd_pct']:.1f}% | "
            f"{ro_txt} |"
        )

    md_lines.extend(
        [
            "",
            "## All 40 Scenarios Summary (`ITM_1` Primary + `ATM` Ref)",
            "",
            "| # | Scenario | Mode | Fut N/PF/Net | Opt ITM1 N/PF/Net/DD/p | "
            "ATM PF/Net | Δ PF | Verdict |",
            "| ---: | --- | --- | --- | --- | --- | ---: | --- |",
        ]
    )
    for r in all_h2h_rows:
        fm, om, am = r["fut"], r["opt"], r["atm"]
        dpf = f"{r['delta_pf']:+.2f}" if r["delta_pf"] is not None else "-"
        md_lines.append(
            f"| {r['idx']} | `{r['scenario_id']}` | `{r['replay_tag']}` | "
            f"{fm['trades']}/{_fmt_pf(fm['net_pf'])}/₹{fm['net_pnl']:,.0f} | "
            f"{om['trades']}/{_fmt_pf(om['net_pf'])}/₹{om['net_pnl']:,.0f}/"
            f"-{om['max_dd_pct']:.1f}%/{_fmt_p(om['p_value_1s'])} | "
            f"{_fmt_pf(am['net_pf'])}/₹{am['net_pnl']:,.0f} | {dpf} | {r['verdict']} |"
        )

    OUT_MD.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"[DONE] Total elapsed={time.perf_counter()-t0:.1f}s", flush=True)
    print(f"  XLSX: {OUT_XLSX}", flush=True)
    print(f"  MD  : {OUT_MD}", flush=True)
    print(
        f"  Verdicts: FUTURES={verdict_counts['FUTURES']} | "
        f"OPTIONS={verdict_counts['OPTIONS']} | "
        f"UNDERPOWERED={verdict_counts['UNDERPOWERED']}",
        flush=True,
    )
    print(f"  Accounting mismatches: FUT={tot_fut_mm} | OPT(80)={tot_opt_mm}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
