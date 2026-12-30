"""Positional NSE F&O Options Buying Backtest Engine (V2.9 / V2.9.1).

Single Responsibility (`AGENT-013`):
Wraps an underlying ``BacktestReport`` from ``BacktestEngine`` (1D execution only)
and replays each trade on real historical NSE F&O Bhavcopy option chains stored in
``data/options/{exchange}/{segment}/{SYMBOL}.parquet`` with 5 realism guardrails:

1. **1D Positional Only:** Rejects intraday execution styles (``exec_tf != "1D"``;
   ``GFS`` strategies always run on ``1D``).
2. **Real Bhavcopy Fills + Unadjusted PCP Spot + Drift Fallback:** Infers unadjusted
   spot via Put-Call Parity (``S = K + (C - P) * exp(r*T)``) whenever adjusted 1D spot
   is missing or diverges ``> 12%`` from the option chain median strike (fixing
   pre-split/bonus mismatches). Matches exact exit rows (``BHAVCOPY_REAL``) or falls
   back to intrinsic-floored Black-Scholes (``BS_DRIFT_FALLBACK``).
3. **Liquidity Gate, Spread Slippage & Risk Controls:** Enforces ``min_entry_oi`` and
   ``min_entry_volume_contracts``, applies ``option_slippage_pct`` per side directly
   to fills (``slippage_value=0.0`` in ``IndianCostEngine("OPTIONS")``), supports
   Lot 1 partial profit-taking + runner breakeven trail, daily EOD premium stop-loss
   (``OPTION_PREMIUM_SL`` / ``OPTION_BE_TRAIL``), and ``max_hold_days`` time stop
   (``OPTION_TIME_STOP``).
4. **DTE Entry Roll & Physical-Delivery Cutoff:** Selects nearest expiry with
   ``DTE >= min_entry_dte`` and forces exit on latest trading bar ``<= expiry - forced_exit_dte``
   (``EXPIRY_CUTOFF``).
5. **Exact Historical Lot Sizing, 1R Sizing & Causal IVP Filter:** Uses entry-row
   historical ``lot_size`` (falling back to caller's ``default_lot_size`` on Legacy
   pre-UDiFF rows lacking ``NewBrdLotQty``), supports ``RISK_1R`` or ``CAPITAL_PCT``
   sizing capped at ``max_capital_per_trade_pct``, and enforces causal
   ``snapshot_date <= entry_date`` IV Percentile filtering.
"""

from __future__ import annotations

import logging
import math
from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import numpy as np
import pandas as pd

from backend.app.backtest.cost_engine import CostOverrides, IndianCostEngine
from backend.app.backtest.engine import BacktestReport, SimulatedBacktestTrade
from backend.app.backtest.metrics import TradeRecordForAudit, compute_split_performance
from backend.app.backtest.monte_carlo import MonteCarloResult, run_monte_carlo
from backend.app.risk.matrix import RiskCapitalMode, compute_one_r, resolve_risk_tier
from backend.app.storage.options_store import read_options_history
from backend.app.storage.parquet_store import read_candles
from backend.app.strategy.gfs_strategy import GFS_STRATEGY_KEYS
from backend.app.strategy.options_suggester import (
    bs_price_and_greeks,
    compute_daily_atm_iv_series,
    compute_historical_iv_context_from_series,
    infer_unadjusted_spot_from_chain,
    solve_implied_volatility,
)
from backend.app.strategy.sahil_5param import STYLE_MATRIX, StyleProfile

StrikeTier = Literal["ITM_1", "ATM", "OTM_1"]
ExitPricingSource = Literal["BHAVCOPY_REAL", "BS_DRIFT_FALLBACK"]
OptionSizingMode = Literal["RISK_1R", "CAPITAL_PCT"]

_SPLIT_DIVERGE_THRESHOLD = 0.12
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OptionsBacktestConfig:
    """User-configurable guardrails for positional options buying replay."""

    strike_tier: StrikeTier = "ATM"
    min_entry_dte: int = 10
    forced_exit_dte: int = 2
    option_slippage_pct: float = 1.0
    min_entry_oi: int = 500
    min_entry_volume_contracts: int = 25
    max_entry_ivp: float | None = None
    max_capital_per_trade_pct: float = 5.0
    ivp_lookback_days: int = 252
    # V2.9.1: Option-native TP1 (+100% premium) + free-roll runner & buyer risk controls
    option_tp1_pct: float | None = 100.0
    trail_runner_to_be_after_tp1: bool = True
    enable_lot1_partial_exit: bool = True
    trail_runner_option_to_be: bool = True
    option_sl_pct: float | None = 40.0
    max_hold_days: int | None = 15
    sizing_mode: OptionSizingMode = "RISK_1R"


@dataclass(frozen=True, slots=True)
class OptionsBacktestAudit:
    """Transparency metrics summarizing fill realism, risk exits & filter skips."""

    total_signals_replayed: int = 0
    trades_executed: int = 0
    real_bhavcopy_exit_count: int = 0
    real_bhavcopy_exit_pct: float = 0.0
    bs_drift_fallback_count: int = 0
    expiry_cutoff_count: int = 0
    tp1_hit_count: int = 0
    option_sl_exit_count: int = 0
    time_stop_exit_count: int = 0
    skipped_no_data_count: int = 0
    skipped_illiquid_count: int = 0
    skipped_ivp_count: int = 0
    skipped_capital_count: int = 0
    skipped_intraday_same_day_count: int = 0
    split_adjusted_trades_count: int = 0
    avg_entry_ivp: float | None = None
    avg_entry_dte: float | None = None
    avg_option_lots: float | None = None


@dataclass(frozen=True, slots=True)
class OptionTradeRecord:
    """Closed options trade preserving BacktestTrade fields + option metadata."""

    trade_id: int
    symbol: str
    segment: str
    direction: str
    signal_time_utc: str
    entry_time_utc: str
    exit_time_utc: str
    entry_price: float
    initial_sl: float
    lot1_target: float
    total_qty: int
    lot1_qty: int
    lot2_qty: int
    lot1_exit_price: float | None
    lot2_exit_price: float
    exit_reason: str
    breakeven_trailed: bool
    gross_pnl: float
    total_charges: float
    slippage_rupees: float
    net_pnl: float
    planned_r_rupees: float
    realized_r: float
    lot1_exit_time_utc: str | None = None
    r2_trigger_tag: str = "NONE"
    r5_confluence_grade: str = "C"
    candle_pattern: str = ""
    rsi_div_tag: str = "NONE"
    rsi_div_daily: str = "NONE"
    rsi_div_hourly: str = "NONE"
    rsi_div_weekly: str = "NONE"
    divergence_priority: int = 0
    divergence_suggestion: str = "NEUTRAL"
    divergence_note: str = ""
    is_open_mtm: bool = False
    rollover_count: int = 0
    rollover_charges: float = 0.0
    rollover_slippage: float = 0.0
    actual_risk_rupees: float = 0.0
    trade_r: float = 0.0
    # V2.9 Option Contract Columns
    contract_name: str = ""
    expiry_date: str = ""
    strike_price: float = 0.0
    option_type: str = "CE"
    option_lots: int = 0
    lot_size: int = 1
    entry_premium: float = 0.0
    exit_premium: float = 0.0
    entry_iv_pct: float = 0.0
    entry_ivp: float | None = None
    entry_dte: int = 0
    exit_pricing_source: str = "BHAVCOPY_REAL"


@dataclass(frozen=True, slots=True)
class OptionsBacktestIndex:
    """Pre-indexed per-symbol options & unadjusted PCP spot lookup."""

    symbol: str
    exact_map: dict[tuple[str, str, float, str], dict[str, Any]]
    chain_by_day_type: dict[tuple[str, str], dict[str, list[dict[str, Any]]]]
    spot_by_day: dict[str, float]
    unadj_spot_by_day: dict[str, float]
    trading_dates: list[str]
    iv_dates: list[str]
    iv_values: list[float]
    atm_iv_by_date: dict[str, float]


def assert_positional_1d_allowed(style_profile: StyleProfile, strategy_key: str) -> None:
    """Guardrail 1: OPTIONS_BUY mode supports strictly 1D positional execution."""
    eff_tf = "1D" if strategy_key in GFS_STRATEGY_KEYS else STYLE_MATRIX[style_profile].exec_tf
    if eff_tf != "1D":
        raise ValueError(
            f"OPTIONS_BUY requires a 1D positional execution timeframe "
            f"(POSITIONAL or TREND_INVEST; GFS always uses 1D). "
            f"Got style={style_profile.value!r} (exec_tf={eff_tf!r})."
        )


def _iso_date(val: Any) -> str:
    txt = str(val or "")
    return txt[:10]


def _format_contract_name(symbol: str, expiry_dt: date, strike: float, opt_type: str) -> str:
    st_txt = f"{int(strike)}" if float(strike).is_integer() else f"{strike:g}"
    return f"{symbol} {expiry_dt.strftime('%d%b%y').upper()} {st_txt} {opt_type}"


def _extract_raw_price(row: dict[str, Any]) -> float | None:
    cl = row.get("close")
    if cl is not None and pd.notna(cl) and float(cl) > 0.0:
        return float(cl)
    st = row.get("settle_price")
    if st is not None and pd.notna(st) and float(st) > 0.0:
        return float(st)
    return None


def _extract_volume_contracts(row: dict[str, Any], eff_lot_size: int) -> int:
    vc = row.get("volume_contracts")
    if vc is not None and pd.notna(vc):
        return max(0, int(vc))
    vol = row.get("volume")
    if vol is None or pd.isna(vol):
        return 0
    v_int = max(0, int(vol))
    if eff_lot_size > 1 and v_int >= eff_lot_size:
        return v_int // eff_lot_size
    return v_int


def _extract_oi(row: dict[str, Any]) -> int:
    oi = row.get("oi")
    if oi is None or pd.isna(oi):
        return 0
    return max(0, int(oi))


def _spot_close_map(daily_df: pd.DataFrame | None) -> dict[str, float]:
    out: dict[str, float] = {}
    if daily_df is None or daily_df.empty or "bar_open_time" not in daily_df.columns:
        return out
    closed = (
        daily_df[daily_df["is_closed"].astype(bool)]
        if "is_closed" in daily_df.columns
        else daily_df
    )
    dates_s = pd.to_datetime(closed["bar_open_time"], utc=True).dt.strftime("%Y-%m-%d")
    for d_iso, cl_v in zip(dates_s.tolist(), closed["close"].tolist(), strict=True):
        if cl_v is not None and math.isfinite(float(cl_v)) and float(cl_v) > 0.0:
            out[str(d_iso)] = float(cl_v)
    return out


def _resolve_unadjusted_spot_for_day(
    snap_iso: str,
    spot_by_day: dict[str, float],
    ce_exp_map: dict[str, list[dict[str, Any]]],
    pe_exp_map: dict[str, list[dict[str, Any]]],
) -> float | None:
    """Return unadjusted spot for ``snap_iso`` using PCP whenever adjusted spot diverges > 12%."""
    all_exps = sorted(set(ce_exp_map) | set(pe_exp_map))
    if not all_exps:
        return spot_by_day.get(snap_iso)

    target_exp = all_exps[0]
    ce_rows = ce_exp_map.get(target_exp, [])
    pe_rows = pe_exp_map.get(target_exp, [])
    all_strikes = [float(r["strike_price"]) for r in (*ce_rows, *pe_rows)]
    med_strike = float(np.median(np.asarray(all_strikes, dtype=np.float64))) if all_strikes else 0.0

    raw_spot = spot_by_day.get(snap_iso)
    diverges = (
        raw_spot is None
        or raw_spot <= 0.0
        or (
            med_strike > 0.0
            and abs(raw_spot - med_strike) / med_strike > _SPLIT_DIVERGE_THRESHOLD
        )
    )
    if not diverges:
        return raw_spot

    try:
        dte = max(1, (date.fromisoformat(target_exp) - date.fromisoformat(snap_iso)).days)
    except ValueError:
        dte = 15
    inferred = infer_unadjusted_spot_from_chain(ce_rows, pe_rows, dte)
    if inferred is not None and inferred > 0.0:
        return inferred
    return med_strike if med_strike > 0.0 else raw_spot


def build_options_index(
    symbol: str,
    *,
    options_df: pd.DataFrame | None = None,
    daily_df: pd.DataFrame | None = None,
    exchange: str = "NSE",
    segment: str = "FNO",
) -> OptionsBacktestIndex:
    """Build O(1) lookup index + unadjusted PCP spot map + causal daily ATM IV series."""
    clean_sym = symbol.strip().upper()
    opt_df = (
        options_df
        if options_df is not None
        else read_options_history(clean_sym, exchange=exchange, segment=segment)
    )
    spot_df = (
        daily_df if daily_df is not None else read_candles(exchange, segment, "1D", clean_sym)
    )
    spot_by_day = _spot_close_map(spot_df)

    exact_map: dict[tuple[str, str, float, str], dict[str, Any]] = {}
    chain_by_day_type: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = {}
    opt_dates: set[str] = set()

    if not opt_df.empty:
        for rec in opt_df.to_dict(orient="records"):
            snap_iso = _iso_date(rec.get("snapshot_date"))
            exp_iso = _iso_date(rec.get("expiry_date"))
            opt_t = str(rec.get("option_type") or "").upper()
            strike_raw = rec.get("strike_price")
            if not snap_iso or not exp_iso or opt_t not in ("CE", "PE") or strike_raw is None:
                continue
            strike_k = round(float(strike_raw), 2)
            row_dict: dict[str, Any] = {
                "snapshot_date": snap_iso,
                "expiry_date": exp_iso,
                "strike_price": strike_k,
                "option_type": opt_t,
                "close": rec.get("close"),
                "settle_price": rec.get("settle_price"),
                "oi": rec.get("oi"),
                "volume": rec.get("volume"),
                "volume_contracts": rec.get("volume_contracts"),
                "lot_size": rec.get("lot_size"),
            }
            exact_map[(snap_iso, exp_iso, strike_k, opt_t)] = row_dict
            day_exp = chain_by_day_type.setdefault((snap_iso, opt_t), {})
            day_exp.setdefault(exp_iso, []).append(row_dict)
            opt_dates.add(snap_iso)

        for exp_map in chain_by_day_type.values():
            for rows in exp_map.values():
                rows.sort(key=lambda r: float(r["strike_price"]))

    # V2.9.1: Build unadjusted spot map for every options date (PCP fallback on split mismatch)
    unadj_spot_by_day: dict[str, float] = dict(spot_by_day)
    for snap_iso in opt_dates:
        ce_exps = chain_by_day_type.get((snap_iso, "CE"), {})
        pe_exps = chain_by_day_type.get((snap_iso, "PE"), {})
        u_spot = _resolve_unadjusted_spot_for_day(snap_iso, spot_by_day, ce_exps, pe_exps)
        if u_spot is not None and u_spot > 0.0:
            unadj_spot_by_day[snap_iso] = u_spot

    all_trading_dates = sorted(set(spot_by_day.keys()) | opt_dates)
    iv_series = compute_daily_atm_iv_series(opt_df, unadj_spot_by_day) if not opt_df.empty else []
    iv_dates = [d for d, _ in iv_series]
    iv_values = [v for _, v in iv_series]
    atm_iv_by_date = {d: v / 100.0 for d, v in iv_series}

    return OptionsBacktestIndex(
        symbol=clean_sym,
        exact_map=exact_map,
        chain_by_day_type=chain_by_day_type,
        spot_by_day=spot_by_day,
        unadj_spot_by_day=unadj_spot_by_day,
        trading_dates=all_trading_dates,
        iv_dates=iv_dates,
        iv_values=iv_values,
        atm_iv_by_date=atm_iv_by_date,
    )


def _select_expiry_iso(
    available_exps: list[str],
    entry_dt: date,
    min_entry_dte: int,
) -> tuple[str, date, int] | None:
    eligible: list[tuple[date, str, int]] = []
    for exp_iso in available_exps:
        try:
            exp_dt = date.fromisoformat(exp_iso)
        except ValueError:
            logger.debug("Skipping malformed option expiry date %r", exp_iso)
            continue
        dte = (exp_dt - entry_dt).days
        if dte >= min_entry_dte:
            eligible.append((exp_dt, exp_iso, dte))
    if not eligible:
        return None
    eligible.sort(key=lambda item: item[0])
    best_dt, best_iso, best_dte = eligible[0]
    return best_iso, best_dt, best_dte


def _select_strike_row(
    rows: list[dict[str, Any]],
    spot_entry: float,
    opt_type: str,
    strike_tier: StrikeTier,
) -> dict[str, Any] | None:
    valid_rows = [r for r in rows if _extract_raw_price(r) is not None]
    if not valid_rows:
        return None
    atm_idx = min(
        range(len(valid_rows)),
        key=lambda i: abs(float(valid_rows[i]["strike_price"]) - spot_entry),
    )
    if strike_tier == "ATM":
        idx = atm_idx
    elif strike_tier == "ITM_1":
        idx = max(0, atm_idx - 1) if opt_type == "CE" else min(len(valid_rows) - 1, atm_idx + 1)
    else:  # OTM_1
        idx = min(len(valid_rows) - 1, atm_idx + 1) if opt_type == "CE" else max(0, atm_idx - 1)
    return valid_rows[idx]


def _latest_trading_date_le(trading_dates: list[str], target_iso: str) -> str | None:
    pos = bisect_right(trading_dates, target_iso) - 1
    if pos < 0:
        return None
    return trading_dates[pos]


def _trading_dates_between(
    trading_dates: list[str], start_excl_iso: str, end_incl_iso: str
) -> list[str]:
    lo = bisect_right(trading_dates, start_excl_iso)
    hi = bisect_right(trading_dates, end_incl_iso)
    return trading_dates[lo:hi]


def _price_option_on_date(
    *,
    index: OptionsBacktestIndex,
    day_iso: str,
    exp_iso: str,
    exp_dt: date,
    strike_k: float,
    opt_type: str,
    entry_iv: float,
    fallback_spot: float,
) -> tuple[float, ExitPricingSource]:
    row = index.exact_map.get((day_iso, exp_iso, round(strike_k, 2), opt_type))
    raw_px = _extract_raw_price(row) if row is not None else None
    if raw_px is not None and raw_px > 0.0:
        return raw_px, "BHAVCOPY_REAL"

    # V2.9.1: Use unadjusted PCP spot when available for accurate intrinsic/BS fallback
    spot_d = float(index.unadj_spot_by_day.get(day_iso) or fallback_spot)
    intrinsic = max(0.0, spot_d - strike_k) if opt_type == "CE" else max(0.0, strike_k - spot_d)
    exit_iv = float(index.atm_iv_by_date.get(day_iso, entry_iv))
    try:
        d_dt = date.fromisoformat(day_iso)
    except ValueError:
        d_dt = exp_dt
    t_rem = max((exp_dt - d_dt).days, 1) / 365.0
    bs_px = bs_price_and_greeks(spot_d, strike_k, t_rem, exit_iv, opt_type).price  # type: ignore[arg-type]
    return max(0.05, intrinsic, bs_px), "BS_DRIFT_FALLBACK"


def _causal_ivp(
    idx: OptionsBacktestIndex,
    entry_date_iso: str,
    entry_iv_pct: float,
    lookback_days: int,
) -> float | None:
    end_pos = bisect_right(idx.iv_dates, entry_date_iso)
    if end_pos < 15:
        return None
    start_pos = max(0, end_pos - max(15, lookback_days))
    sample = idx.iv_values[start_pos:end_pos]
    ctx = compute_historical_iv_context_from_series(sample, entry_iv_pct)
    return float(ctx["iv_percentile"]) if ctx is not None else None


def aggregate_options_audits(audits: list[dict[str, Any]]) -> dict[str, Any]:
    """Combine per-symbol ``OptionsBacktestAudit`` dicts into a portfolio summary."""
    tot_replayed = sum(int(a.get("total_signals_replayed", 0)) for a in audits)
    tot_exec = sum(int(a.get("trades_executed", 0)) for a in audits)
    tot_real = sum(int(a.get("real_bhavcopy_exit_count", 0)) for a in audits)
    tot_bs = sum(int(a.get("bs_drift_fallback_count", 0)) for a in audits)
    tot_cutoff = sum(int(a.get("expiry_cutoff_count", 0)) for a in audits)
    tot_tp1 = sum(int(a.get("tp1_hit_count", 0)) for a in audits)
    tot_opt_sl = sum(int(a.get("option_sl_exit_count", 0)) for a in audits)
    tot_time_stop = sum(int(a.get("time_stop_exit_count", 0)) for a in audits)
    tot_nodata = sum(int(a.get("skipped_no_data_count", 0)) for a in audits)
    tot_illiq = sum(int(a.get("skipped_illiquid_count", 0)) for a in audits)
    tot_ivp_skip = sum(int(a.get("skipped_ivp_count", 0)) for a in audits)
    tot_cap_skip = sum(int(a.get("skipped_capital_count", 0)) for a in audits)
    tot_same_day = sum(int(a.get("skipped_intraday_same_day_count", 0)) for a in audits)
    tot_split_adj = sum(int(a.get("split_adjusted_trades_count", 0)) for a in audits)

    ivp_num = 0.0
    ivp_den = 0
    dte_num = 0.0
    lots_num = 0.0
    for a in audits:
        n = int(a.get("trades_executed", 0))
        if n <= 0:
            continue
        if a.get("avg_entry_ivp") is not None:
            ivp_num += float(a["avg_entry_ivp"]) * n
            ivp_den += n
        if a.get("avg_entry_dte") is not None:
            dte_num += float(a["avg_entry_dte"]) * n
        if a.get("avg_option_lots") is not None:
            lots_num += float(a["avg_option_lots"]) * n

    return {
        "total_signals_replayed": tot_replayed,
        "trades_executed": tot_exec,
        "real_bhavcopy_exit_count": tot_real,
        "real_bhavcopy_exit_pct": round((tot_real / tot_exec) * 100.0, 2) if tot_exec > 0 else 0.0,
        "bs_drift_fallback_count": tot_bs,
        "expiry_cutoff_count": tot_cutoff,
        "tp1_hit_count": tot_tp1,
        "option_sl_exit_count": tot_opt_sl,
        "time_stop_exit_count": tot_time_stop,
        "skipped_no_data_count": tot_nodata,
        "skipped_illiquid_count": tot_illiq,
        "skipped_ivp_count": tot_ivp_skip,
        "skipped_capital_count": tot_cap_skip,
        "skipped_intraday_same_day_count": tot_same_day,
        "split_adjusted_trades_count": tot_split_adj,
        "avg_entry_ivp": round(ivp_num / ivp_den, 1) if ivp_den > 0 else None,
        "avg_entry_dte": round(dte_num / tot_exec, 1) if tot_exec > 0 else None,
        "avg_option_lots": round(lots_num / tot_exec, 2) if tot_exec > 0 else None,
    }


def _load_symbol_split_factors(symbol: str) -> dict[str, float]:
    """Load persisted SPLIT/BONUS/SPLIT_BONUS ratios (old/new >= 1.2) keyed by ex_date ISO."""
    try:
        from backend.data.corporate_actions import get_corporate_actions

        actions = get_corporate_actions(symbol=symbol)
    except Exception:
        return {}
    out: dict[str, float] = {}
    for act in actions:
        if act.action_type in ("SPLIT", "BONUS", "SPLIT_BONUS") and act.factor >= 1.2:
            out[act.ex_date.isoformat()] = float(act.factor)
    return out


def _match_post_split_strike(
    *,
    index: OptionsBacktestIndex,
    day_iso: str,
    exp_iso: str,
    opt_type: str,
    target_strike: float,
    tol_pct: float = 0.02,
) -> float | None:
    """Return nearest valid strike within +/- ``tol_pct`` of ``target_strike`` on ``day_iso``."""
    day_rows = index.chain_by_day_type.get((day_iso, opt_type), {}).get(exp_iso, [])
    if not day_rows or target_strike <= 0.0:
        return None
    best_k: float | None = None
    best_rel = tol_pct + 1e-9
    for row in day_rows:
        if _extract_raw_price(row) is None:
            continue
        k_val = float(row["strike_price"])
        rel = abs(k_val - target_strike) / target_strike
        if rel <= tol_pct and rel < best_rel:
            best_rel = rel
            best_k = k_val
    return best_k


def _replay_single_trade(
    tr: SimulatedBacktestTrade,
    *,
    index: OptionsBacktestIndex,
    config: OptionsBacktestConfig,
    cost_engine: IndianCostEngine,
    exchange: str,
    default_lot_size: int,
    current_equity: float,
    one_r: float,
    slip_frac: float,
    corporate_action_factors: dict[str, float] | None = None,
) -> tuple[OptionTradeRecord | None, str | None, str, bool, bool]:
    """Replay one underlying 1D trade on real Bhavcopy options chains.

    Returns ``(option_trade, skip_reason_key, exit_pricing_source, tp1_hit, split_adjusted)``.
    """
    entry_date_iso = _iso_date(tr.entry_time_utc)
    raw_exit_date_iso = _iso_date(tr.exit_time_utc)
    try:
        entry_dt = date.fromisoformat(entry_date_iso)
        date.fromisoformat(raw_exit_date_iso)
    except ValueError:
        return None, "skipped_no_data_count", "", False, False

    opt_type: Literal["CE", "PE"] = "CE" if tr.direction == "LONG" else "PE"
    exp_map = index.chain_by_day_type.get((entry_date_iso, opt_type))
    if not exp_map:
        return None, "skipped_no_data_count", "", False, False

    selected_exp = _select_expiry_iso(list(exp_map.keys()), entry_dt, config.min_entry_dte)
    if selected_exp is None:
        return None, "skipped_no_data_count", "", False, False
    exp_iso, exp_dt, entry_dte = selected_exp

    # V2.9.1: Unadjusted PCP spot fixes pre-split/bonus strike & IV distortion
    spot_entry = float(
        index.unadj_spot_by_day.get(entry_date_iso)
        or index.spot_by_day.get(entry_date_iso)
        or tr.entry_price
    )
    entry_row = _select_strike_row(exp_map[exp_iso], spot_entry, opt_type, config.strike_tier)
    if entry_row is None:
        return None, "skipped_no_data_count", "", False, False

    raw_entry = _extract_raw_price(entry_row)
    if raw_entry is None or raw_entry <= 0.0:
        return None, "skipped_no_data_count", "", False, False

    # Guardrail 5a: Exact historical lot size (fallback on Legacy pre-UDiFF rows lacking it)
    raw_lot = entry_row.get("lot_size")
    if raw_lot is not None and pd.notna(raw_lot) and int(raw_lot) > 1:
        lot_sz = int(raw_lot)
    else:
        lot_sz = int(default_lot_size)
    if lot_sz <= 1:
        return None, "skipped_no_data_count", "", False, False

    # Guardrail 3a: Liquidity gate
    entry_oi = _extract_oi(entry_row)
    entry_vol_contracts = _extract_volume_contracts(entry_row, lot_sz)
    if entry_oi < config.min_entry_oi or entry_vol_contracts < config.min_entry_volume_contracts:
        return None, "skipped_illiquid_count", "", False, False

    strike_k = float(entry_row["strike_price"])
    t_entry_years = max(entry_dte, 1) / 365.0
    entry_iv = solve_implied_volatility(raw_entry, spot_entry, strike_k, t_entry_years, opt_type)
    entry_iv_pct = round(entry_iv * 100.0, 2)

    # Guardrail 5b: Causal IVP filter (snapshot_date <= entry_date)
    entry_ivp = _causal_ivp(index, entry_date_iso, entry_iv_pct, config.ivp_lookback_days)
    if (
        config.max_entry_ivp is not None
        and entry_ivp is not None
        and entry_ivp > config.max_entry_ivp
    ):
        return None, "skipped_ivp_count", "", False, False

    # Guardrail 3b: Per-side spread slippage baked into fill prices
    entry_fill = round(raw_entry * (1.0 + slip_frac), 2)
    cost_per_lot = entry_fill * lot_sz
    if cost_per_lot <= 0.0:
        return None, "skipped_capital_count", "", False, False

    max_deploy = min(
        current_equity * (config.max_capital_per_trade_pct / 100.0),
        current_equity * 0.95,
    )
    cap_lots = int(max_deploy // cost_per_lot)
    if config.sizing_mode == "RISK_1R" and one_r > 0.0:
        sl_frac_for_size = (config.option_sl_pct or 50.0) / 100.0
        risk_per_lot = cost_per_lot * max(0.05, sl_frac_for_size)
        risk_lots = int(one_r // risk_per_lot)
        option_lots = min(risk_lots, cap_lots)
    else:
        option_lots = cap_lots
    if option_lots < 1:
        return None, "skipped_capital_count", "", False, False

    # Guardrail 4: Physical-delivery expiry cutoff
    cutoff_dt = exp_dt - timedelta(days=max(0, config.forced_exit_dte))
    cutoff_iso = cutoff_dt.isoformat()
    eff_exit_iso = raw_exit_date_iso
    exit_reason = tr.exit_reason
    exit_time_utc = tr.exit_time_utc
    if raw_exit_date_iso > cutoff_iso:
        rolled_exit = _latest_trading_date_le(index.trading_dates, cutoff_iso)
        eff_exit_iso = (
            rolled_exit
            if (rolled_exit is not None and rolled_exit >= entry_date_iso)
            else entry_date_iso
        )
        exit_reason = "EXPIRY_CUTOFF"
        exit_time_utc = datetime.fromisoformat(f"{eff_exit_iso}T10:00:00+00:00").isoformat()

    # Check underlying Lot-1 exit fallback (used ONLY when option_tp1_pct is None)
    raw_l1_iso = _iso_date(tr.lot1_exit_time_utc) if tr.lot1_exit_time_utc else ""
    eligible_l1_iso: str | None = (
        raw_l1_iso
        if (
            config.option_tp1_pct is None
            and config.enable_lot1_partial_exit
            and option_lots >= 2
            and raw_l1_iso
            and entry_date_iso <= raw_l1_iso < eff_exit_iso
        )
        else None
    )

    # Walk daily trading bars strictly after entry_date for TP1, SL, BE trail & time stop
    walk_dates = _trading_dates_between(index.trading_dates, entry_date_iso, eff_exit_iso)
    tp1_threshold = (
        entry_fill * (1.0 + float(config.option_tp1_pct) / 100.0)
        if config.option_tp1_pct is not None
        else None
    )
    sl_threshold = (
        raw_entry * (1.0 - float(config.option_sl_pct) / 100.0)
        if config.option_sl_pct is not None
        else None
    )

    tp1_armed = False
    lot1_booked = False
    lot1_lots = 0
    lot1_raw_exit: float | None = None
    lot1_exit_fill: float | None = None
    lot1_exit_iso_final: str | None = None
    lot1_exit_time_utc_final: str | None = None
    breakeven_trailed = False

    final_exit_iso = eff_exit_iso
    final_exit_reason = exit_reason
    final_exit_time_utc = exit_time_utc
    final_raw_exit: float | None = None
    final_pricing_src: ExitPricingSource = "BHAVCOPY_REAL"

    # Handle same-day Lot 1 exit on entry day (only when option_tp1_pct is None)
    if eligible_l1_iso == entry_date_iso:
        lot1_lots = option_lots // 2
        lot1_raw_exit = raw_entry
        lot1_exit_fill = round(max(0.05, raw_entry * (1.0 - slip_frac)), 2)
        lot1_exit_iso_final = entry_date_iso
        lot1_exit_time_utc_final = tr.lot1_exit_time_utc
        lot1_booked = True
        tp1_armed = True
        breakeven_trailed = config.trail_runner_option_to_be

    # V2.9.3: Mid-trade corporate-action (split/bonus) strike & lot continuity state
    active_strike_k = strike_k
    cumulative_split_ratio = 1.0
    active_lot_sz = lot_sz
    lot1_lot_sz = lot_sz
    split_adjusted = False
    prev_unadj_spot = spot_entry
    prev_d_iso = entry_date_iso
    applied_ex_dates: set[str] = set()
    ca_factors = corporate_action_factors or {}

    for hold_idx, d_iso in enumerate(walk_dates, start=1):
        curr_spot = float(index.unadj_spot_by_day.get(d_iso) or 0.0)
        pending_ca_ratio = 0.0
        for ex_d, raw_factor in sorted(ca_factors.items()):
            f_val = float(raw_factor)
            if (
                ex_d not in applied_ex_dates
                and prev_d_iso < ex_d <= d_iso
                and f_val >= 1.2
            ):
                applied_ex_dates.add(ex_d)
                pending_ca_ratio = (
                    f_val if pending_ca_ratio <= 0.0 else pending_ca_ratio * f_val
                )
        if pending_ca_ratio >= 1.2:
            matched_k = _match_post_split_strike(
                index=index,
                day_iso=d_iso,
                exp_iso=exp_iso,
                opt_type=opt_type,
                target_strike=active_strike_k / pending_ca_ratio,
            )
            active_strike_k = (
                matched_k
                if matched_k is not None
                else round(active_strike_k / pending_ca_ratio, 2)
            )
            cumulative_split_ratio *= pending_ca_ratio
            active_lot_sz = round(lot_sz * cumulative_split_ratio)
            split_adjusted = True
        elif (
            index.exact_map.get((d_iso, exp_iso, round(active_strike_k, 2), opt_type)) is None
            and prev_unadj_spot > 0.0
            and curr_spot > 0.0
            and (prev_unadj_spot / curr_spot) >= 1.8
        ):
            cand_ratio = prev_unadj_spot / curr_spot
            matched_k = _match_post_split_strike(
                index=index,
                day_iso=d_iso,
                exp_iso=exp_iso,
                opt_type=opt_type,
                target_strike=active_strike_k / cand_ratio,
            )
            if matched_k is not None and matched_k > 0.0:
                eff_ratio = active_strike_k / matched_k
                active_strike_k = matched_k
                cumulative_split_ratio *= eff_ratio
                active_lot_sz = round(lot_sz * cumulative_split_ratio)
                split_adjusted = True

        if curr_spot > 0.0:
            prev_unadj_spot = curr_spot
        prev_d_iso = d_iso

        d_raw, d_src = _price_option_on_date(
            index=index,
            day_iso=d_iso,
            exp_iso=exp_iso,
            exp_dt=exp_dt,
            strike_k=active_strike_k,
            opt_type=opt_type,
            entry_iv=entry_iv,
            fallback_spot=curr_spot if curr_spot > 0.0 else spot_entry,
        )
        # Normalize post-split option premium back to entry-equivalent per-unit scale
        d_raw_equiv = d_raw * cumulative_split_ratio

        if not tp1_armed:
            # 1) Option-native TP1 (+100% premium default) -> book 50% (or arm BE on 1-lot)
            if tp1_threshold is not None and d_raw_equiv >= tp1_threshold:
                tp1_armed = True
                breakeven_trailed = config.trail_runner_to_be_after_tp1
                if option_lots >= 2:
                    lot1_lots = option_lots // 2
                    lot1_lot_sz = active_lot_sz
                    lot1_raw_exit = d_raw
                    lot1_exit_fill = round(max(0.05, d_raw * (1.0 - slip_frac)), 2)
                    lot1_exit_iso_final = d_iso
                    lot1_exit_time_utc_final = datetime.fromisoformat(
                        f"{d_iso}T10:00:00+00:00"
                    ).isoformat()
                    lot1_booked = True
                if d_iso == eff_exit_iso:
                    final_raw_exit = d_raw
                    final_pricing_src = d_src
                continue

            # 2) Underlying Lot-1 partial booking fallback when option_tp1_pct is disabled
            if eligible_l1_iso is not None and d_iso == eligible_l1_iso:
                lot1_lots = option_lots // 2
                lot1_lot_sz = active_lot_sz
                lot1_raw_exit = d_raw
                lot1_exit_fill = round(max(0.05, d_raw * (1.0 - slip_frac)), 2)
                lot1_exit_iso_final = d_iso
                lot1_exit_time_utc_final = tr.lot1_exit_time_utc
                lot1_booked = True
                tp1_armed = True
                breakeven_trailed = config.trail_runner_option_to_be
                continue

            # 3) Daily EOD Option Premium SL
            if sl_threshold is not None and d_raw_equiv <= sl_threshold:
                final_exit_iso = d_iso
                final_exit_reason = "OPTION_PREMIUM_SL"
                final_exit_time_utc = datetime.fromisoformat(f"{d_iso}T10:00:00+00:00").isoformat()
                final_raw_exit = d_raw
                final_pricing_src = d_src
                break

            # 4) Max hold days time stop (only before TP1 is hit)
            if (
                config.max_hold_days is not None
                and hold_idx >= int(config.max_hold_days)
                and d_iso < eff_exit_iso
            ):
                final_exit_iso = d_iso
                final_exit_reason = "OPTION_TIME_STOP"
                final_exit_time_utc = datetime.fromisoformat(f"{d_iso}T10:00:00+00:00").isoformat()
                final_raw_exit = d_raw
                final_pricing_src = d_src
                break
        else:
            # Runner phase (post-TP1): exit remaining lots at breakeven if reversed
            if breakeven_trailed and d_raw_equiv <= entry_fill:
                final_exit_iso = d_iso
                final_exit_reason = "OPTION_BE_TRAIL"
                final_exit_time_utc = datetime.fromisoformat(f"{d_iso}T10:00:00+00:00").isoformat()
                final_raw_exit = d_raw
                final_pricing_src = d_src
                break

        if d_iso == eff_exit_iso:
            final_raw_exit = d_raw
            final_pricing_src = d_src

    if final_raw_exit is None:
        final_raw_exit, final_pricing_src = _price_option_on_date(
            index=index,
            day_iso=final_exit_iso,
            exp_iso=exp_iso,
            exp_dt=exp_dt,
            strike_k=active_strike_k,
            opt_type=opt_type,
            entry_iv=entry_iv,
            fallback_spot=(
                prev_unadj_spot
                if split_adjusted and prev_unadj_spot > 0.0
                else float(tr.lot2_exit_price)
            ),
        )

    final_exit_fill = round(max(0.05, final_raw_exit * (1.0 - slip_frac)), 2)
    try:
        final_exit_dt = date.fromisoformat(final_exit_iso)
    except ValueError:
        final_exit_dt = entry_dt

    entry_total_qty = option_lots * lot_sz
    zero_slip = CostOverrides(slippage_mode="rupees", slippage_value=0.0)

    if lot1_booked and lot1_lots > 0 and lot1_exit_fill is not None and lot1_raw_exit is not None:
        lot1_qty = lot1_lots * lot1_lot_sz
        lot2_lots = option_lots - lot1_lots
        lot2_qty = lot2_lots * active_lot_sz
        total_qty = lot1_qty + lot2_qty
        try:
            l1_dt = date.fromisoformat(lot1_exit_iso_final or entry_date_iso)
        except ValueError:
            l1_dt = entry_dt
        gross_pnl = round(
            lot1_exit_fill * lot1_qty
            + final_exit_fill * lot2_qty
            - entry_fill * entry_total_qty,
            2,
        )
        slip_rupees = round(
            (entry_fill - raw_entry) * entry_total_qty
            + (lot1_raw_exit - lot1_exit_fill) * lot1_qty
            + (final_raw_exit - final_exit_fill) * lot2_qty,
            2,
        )
        entry_leg = cost_engine.compute_leg_cost(
            side="BUY",
            price=entry_fill,
            quantity=entry_total_qty,
            segment="OPTIONS",
            trade_date=entry_dt,
            exchange=exchange,
            overrides=zero_slip,
        )
        l1_leg = cost_engine.compute_leg_cost(
            side="SELL",
            price=lot1_exit_fill,
            quantity=lot1_qty,
            segment="OPTIONS",
            trade_date=l1_dt,
            exchange=exchange,
            overrides=zero_slip,
        )
        l2_leg = cost_engine.compute_leg_cost(
            side="SELL",
            price=final_exit_fill,
            quantity=lot2_qty,
            segment="OPTIONS",
            trade_date=final_exit_dt,
            exchange=exchange,
            overrides=zero_slip,
        )
        total_charges = round(entry_leg.total + l1_leg.total + l2_leg.total, 2)
    else:
        exit_total_qty = option_lots * active_lot_sz
        lot1_qty = 0
        lot2_qty = exit_total_qty
        total_qty = exit_total_qty
        lot1_exit_fill = None
        lot1_exit_time_utc_final = None
        gross_pnl = round(final_exit_fill * exit_total_qty - entry_fill * entry_total_qty, 2)
        slip_rupees = round(
            (entry_fill - raw_entry) * entry_total_qty
            + (final_raw_exit - final_exit_fill) * exit_total_qty,
            2,
        )
        if entry_total_qty == exit_total_qty:
            costs = cost_engine.compute_round_trip(
                direction="LONG",
                entry_price=entry_fill,
                exit_price=final_exit_fill,
                quantity=entry_total_qty,
                segment="OPTIONS",
                trade_date=final_exit_dt,
                entry_date=entry_dt,
                exit_date=final_exit_dt,
                tick_size=0.05,
                exchange=exchange,
                overrides=zero_slip,
            )
            total_charges = round(costs.total_charges, 2)
        else:
            entry_leg = cost_engine.compute_leg_cost(
                side="BUY",
                price=entry_fill,
                quantity=entry_total_qty,
                segment="OPTIONS",
                trade_date=entry_dt,
                exchange=exchange,
                overrides=zero_slip,
            )
            exit_leg = cost_engine.compute_leg_cost(
                side="SELL",
                price=final_exit_fill,
                quantity=exit_total_qty,
                segment="OPTIONS",
                trade_date=final_exit_dt,
                exchange=exchange,
                overrides=zero_slip,
            )
            total_charges = round(entry_leg.total + exit_leg.total, 2)

    net_pnl = round(gross_pnl - total_charges, 2)
    outlay_inr = round(entry_fill * entry_total_qty, 2)
    realized_r = round(net_pnl / one_r, 4) if one_r > 0.0 else 0.0
    trade_r = round(net_pnl / outlay_inr, 4) if outlay_inr > 0.0 else 0.0

    opt_rec = OptionTradeRecord(
        trade_id=tr.trade_id,
        symbol=tr.symbol,
        segment="OPTIONS",
        direction=tr.direction,
        signal_time_utc=tr.signal_time_utc,
        entry_time_utc=tr.entry_time_utc,
        exit_time_utc=final_exit_time_utc,
        entry_price=entry_fill,
        initial_sl=tr.initial_sl,
        lot1_target=tr.lot1_target,
        total_qty=total_qty,
        lot1_qty=lot1_qty,
        lot2_qty=lot2_qty,
        lot1_exit_price=lot1_exit_fill,
        lot2_exit_price=final_exit_fill,
        exit_reason=final_exit_reason,
        breakeven_trailed=breakeven_trailed,
        gross_pnl=gross_pnl,
        total_charges=total_charges,
        slippage_rupees=slip_rupees,
        net_pnl=net_pnl,
        planned_r_rupees=round(one_r, 2),
        realized_r=realized_r,
        lot1_exit_time_utc=lot1_exit_time_utc_final,
        r2_trigger_tag=tr.r2_trigger_tag,
        r5_confluence_grade=tr.r5_confluence_grade,
        candle_pattern=tr.candle_pattern,
        rsi_div_tag=tr.rsi_div_tag,
        rsi_div_daily=tr.rsi_div_daily,
        rsi_div_hourly=tr.rsi_div_hourly,
        rsi_div_weekly=tr.rsi_div_weekly,
        divergence_priority=tr.divergence_priority,
        divergence_suggestion=tr.divergence_suggestion,
        divergence_note=tr.divergence_note,
        is_open_mtm=False,
        rollover_count=0,
        rollover_charges=0.0,
        rollover_slippage=0.0,
        actual_risk_rupees=outlay_inr,
        trade_r=trade_r,
        contract_name=_format_contract_name(tr.symbol, exp_dt, active_strike_k, opt_type),
        expiry_date=exp_iso,
        strike_price=round(active_strike_k, 2),
        option_type=opt_type,
        option_lots=option_lots,
        lot_size=active_lot_sz,
        entry_premium=entry_fill,
        exit_premium=final_exit_fill,
        entry_iv_pct=entry_iv_pct,
        entry_ivp=entry_ivp,
        entry_dte=entry_dte,
        exit_pricing_source=final_pricing_src,
    )
    return opt_rec, None, final_pricing_src, tp1_armed, split_adjusted


def run_options_backtest(
    underlying_report: BacktestReport,
    *,
    config: OptionsBacktestConfig | None = None,
    style_profile: StyleProfile = StyleProfile.POSITIONAL,
    strategy_key: str = "master_mtf_custom",
    exchange: str = "NSE",
    default_lot_size: int = 1,
    initial_capital: float | None = None,
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.DEDICATED_RISK,
    run_mc: bool = True,
    mc_runs: int = 10_000,
    mc_mode: str = "bootstrap",
    random_seed: int = 42,
    cost_engine: IndianCostEngine | None = None,
    options_index: OptionsBacktestIndex | None = None,
    options_df: pd.DataFrame | None = None,
    daily_df: pd.DataFrame | None = None,
    allow_eod_map_from_intraday: bool = False,
    corporate_action_factors: dict[str, float] | None = None,
) -> BacktestReport:
    """Replay an underlying BacktestReport as historical CE/PE option buys.

    ``allow_eod_map_from_intraday`` is strictly an internal research flag (never exposed
    in HTTP API / UI Guardrail 1). When True on 1H styles, same-day round-trips are
    skipped and multi-day trades are approximated onto EOD Bhavcopy daily closes.
    """
    eff_tf = "1D" if strategy_key in GFS_STRATEGY_KEYS else STYLE_MATRIX[style_profile].exec_tf
    if not allow_eod_map_from_intraday:
        assert_positional_1d_allowed(style_profile, strategy_key)
    replay_mapping_tag = "EXACT_1D" if eff_tf == "1D" else "1H_TO_EOD_APPROX"
    cfg = config or OptionsBacktestConfig()
    ce = cost_engine or IndianCostEngine()
    symbol = str(underlying_report.overview.get("symbol") or "").strip().upper()
    init_cap = float(
        initial_capital
        if initial_capital is not None
        else underlying_report.overview.get("initial_capital", 1_000_000.0)
    )
    slip_frac = max(0.0, float(cfg.option_slippage_pct)) / 100.0

    idx = (
        options_index
        if options_index is not None
        else build_options_index(
            symbol,
            options_df=options_df,
            daily_df=daily_df,
            exchange=exchange,
            segment="FNO",
        )
    )

    initial_tier = resolve_risk_tier(empirical_accuracy_pct=21.0, logged_losses_count=0)
    one_r = compute_one_r(
        total_capital=init_cap, tier=initial_tier, risk_capital_mode=risk_capital_mode
    )

    ordered_trades = sorted(
        underlying_report.list_of_trades,
        key=lambda t: (str(t.entry_time_utc), int(t.trade_id)),
    )

    equity = init_cap
    peak_equity = init_cap
    max_dd_pct = 0.0
    equity_curve: list[dict[str, Any]] = []
    start_ref = underlying_report.properties.get("start_date") or underlying_report.overview.get(
        "start_date"
    )
    if start_ref:
        equity_curve.append(
            {
                "time": datetime.fromisoformat(f"{str(start_ref)[:10]}T03:45:00+00:00")
                .astimezone(UTC)
                .isoformat(),
                "equity": round(equity, 2),
                "drawdown_pct": 0.0,
            }
        )

    executed: list[OptionTradeRecord] = []
    skip_counts: dict[str, int] = {
        "skipped_no_data_count": 0,
        "skipped_illiquid_count": 0,
        "skipped_ivp_count": 0,
        "skipped_capital_count": 0,
        "skipped_intraday_same_day_count": 0,
    }
    real_exit_count = 0
    bs_drift_count = 0
    expiry_cutoff_count = 0
    tp1_hit_count = 0
    option_sl_count = 0
    time_stop_count = 0
    split_adjusted_count = 0
    ivp_samples: list[float] = []
    dte_samples: list[int] = []
    lots_samples: list[int] = []
    ca_factors = (
        corporate_action_factors
        if corporate_action_factors is not None
        else _load_symbol_split_factors(symbol)
    )

    for tr in ordered_trades:
        if (
            replay_mapping_tag == "1H_TO_EOD_APPROX"
            and _iso_date(tr.entry_time_utc) == _iso_date(tr.exit_time_utc)
        ):
            skip_counts["skipped_intraday_same_day_count"] += 1
            continue
        rec, skip_key, src, tp1_hit, split_adj = _replay_single_trade(
            tr,
            index=idx,
            config=cfg,
            cost_engine=ce,
            exchange=exchange,
            default_lot_size=default_lot_size,
            current_equity=equity,
            one_r=one_r,
            slip_frac=slip_frac,
            corporate_action_factors=ca_factors,
        )
        if rec is None:
            if skip_key is not None and skip_key in skip_counts:
                skip_counts[skip_key] += 1
            continue
        executed.append(rec)
        if tp1_hit:
            tp1_hit_count += 1
        if split_adj:
            split_adjusted_count += 1
        equity = max(0.0, equity + rec.net_pnl)
        peak_equity = max(peak_equity, equity)
        dd_now = ((peak_equity - equity) / peak_equity * 100.0) if peak_equity > 0 else 0.0
        max_dd_pct = max(max_dd_pct, dd_now)
        equity_curve.append(
            {
                "time": rec.exit_time_utc,
                "equity": round(equity, 2),
                "drawdown_pct": round(dd_now, 4),
            }
        )
        if src == "BHAVCOPY_REAL":
            real_exit_count += 1
        else:
            bs_drift_count += 1
        if rec.exit_reason == "EXPIRY_CUTOFF":
            expiry_cutoff_count += 1
        elif rec.exit_reason in ("OPTION_PREMIUM_SL", "OPTION_BE_TRAIL"):
            option_sl_count += 1
        elif rec.exit_reason == "OPTION_TIME_STOP":
            time_stop_count += 1
        if rec.entry_ivp is not None:
            ivp_samples.append(rec.entry_ivp)
        dte_samples.append(rec.entry_dte)
        lots_samples.append(rec.option_lots)

    n_exec = len(executed)
    audit = OptionsBacktestAudit(
        total_signals_replayed=len(ordered_trades),
        trades_executed=n_exec,
        real_bhavcopy_exit_count=real_exit_count,
        real_bhavcopy_exit_pct=round((real_exit_count / n_exec) * 100.0, 2) if n_exec > 0 else 0.0,
        bs_drift_fallback_count=bs_drift_count,
        expiry_cutoff_count=expiry_cutoff_count,
        tp1_hit_count=tp1_hit_count,
        option_sl_exit_count=option_sl_count,
        time_stop_exit_count=time_stop_count,
        skipped_no_data_count=skip_counts["skipped_no_data_count"],
        skipped_illiquid_count=skip_counts["skipped_illiquid_count"],
        skipped_ivp_count=skip_counts["skipped_ivp_count"],
        skipped_capital_count=skip_counts["skipped_capital_count"],
        skipped_intraday_same_day_count=skip_counts["skipped_intraday_same_day_count"],
        split_adjusted_trades_count=split_adjusted_count,
        avg_entry_ivp=round(sum(ivp_samples) / len(ivp_samples), 1) if ivp_samples else None,
        avg_entry_dte=round(sum(dte_samples) / len(dte_samples), 1) if dte_samples else None,
        avg_option_lots=round(sum(lots_samples) / len(lots_samples), 2) if lots_samples else None,
    )

    audit_inputs = [
        TradeRecordForAudit(
            direction=t.direction,
            gross_pnl=t.gross_pnl,
            total_charges=t.total_charges,
            net_pnl=t.net_pnl,
            realized_r=t.realized_r,
        )
        for t in executed
    ]
    perf_split = compute_split_performance(audit_inputs)
    all_audit = perf_split["all"]

    if run_mc:
        mc_res = run_monte_carlo(
            [t.realized_r for t in executed],
            initial_capital=init_cap,
            one_r_rupees=one_r,
            oas=initial_tier.oas,
            alert_at=initial_tier.alert_at,
            react_at=initial_tier.react_at,
            quit_at=initial_tier.quit_at,
            n_runs=mc_runs,
            random_seed=random_seed,
            mode=mc_mode,
        )
    else:
        flat_band = [round(init_cap, 2)]
        mc_res = MonteCarloResult(
            n_runs=0,
            mode=mc_mode,
            sizing_mode="fixed_R",
            random_seed=random_seed,
            initial_capital=init_cap,
            horizon_trades=0,
            terminal_p5=init_cap,
            terminal_p25=init_cap,
            terminal_p50=init_cap,
            terminal_p75=init_cap,
            terminal_p95=init_cap,
            equity_band_p5=flat_band,
            equity_band_p50=flat_band,
            equity_band_p95=flat_band,
            max_drawdown_p95_pct=0.0,
            max_drawdown_p99_pct=0.0,
            sim_p_alert_streak=0.0,
            sim_p_react_streak=0.0,
            sim_p_quit_streak=0.0,
            methodology_note="Skipped in batch mode (run_mc=False).",
        )

    audit_dict = asdict(audit)
    overview = dict(underlying_report.overview)
    overview.update(
        {
            "segment": "OPTIONS",
            "instrument_mode": "OPTIONS_BUY",
            "initial_capital": round(init_cap, 2),
            "final_equity": round(equity, 2),
            "net_profit": round(equity - init_cap, 2),
            "net_profit_pct": round((equity - init_cap) / init_cap * 100.0, 2)
            if init_cap > 0
            else 0.0,
            "max_drawdown_pct": round(max_dd_pct, 4),
            "total_trades": all_audit.total_trades,
            "win_rate_pct": all_audit.win_rate_pct,
            "profit_factor": all_audit.profit_factor,
            "skewness": all_audit.skewness,
            "coeff_of_variation": all_audit.coeff_of_variation,
            "cv_status": all_audit.cv_status,
            "expense_ratio_gross_pct": all_audit.expense_ratio_gross_pct,
            "equity_curve": equity_curve,
            "sizing_mode": f"OPTIONS_BUY_{cfg.sizing_mode}",
            "open_position_mtm": None,
            "options_audit": audit_dict,
        }
    )

    properties = dict(underlying_report.properties)
    properties.update(
        {
            "instrument_mode": "OPTIONS_BUY",
            "options_config": asdict(cfg),
            "options_audit": audit_dict,
            "replay_mapping_tag": replay_mapping_tag,
        }
    )

    warnings = list(underlying_report.warnings)
    warnings.append(
        f"OPTIONS_BUY Replay (V2.9.1): {n_exec}/{len(ordered_trades)} trades executed "
        f"({audit.real_bhavcopy_exit_pct:.1f}% real Bhavcopy exits, "
        f"{audit.bs_drift_fallback_count} BS drift fallbacks, "
        f"{audit.expiry_cutoff_count} expiry cutoffs, "
        f"{audit.option_sl_exit_count} SL exits, "
        f"{audit.time_stop_exit_count} time stops)."
    )

    return BacktestReport(
        overview=overview,
        performance_summary=perf_split,
        list_of_trades=executed,  # type: ignore[arg-type]
        properties=properties,
        monte_carlo=mc_res,
        warnings=warnings,
        data_hash=underlying_report.data_hash,
        engine_version=underlying_report.engine_version,
        cost_schedule_version=underlying_report.cost_schedule_version,
        random_seed=random_seed,
        open_position_mtm=None,
    )
