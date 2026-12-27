"""Positional NSE F&O Options Buying Backtest Engine (V2.9).

Single Responsibility (`AGENT-013`):
Wraps an underlying ``BacktestReport`` from ``BacktestEngine`` (1D execution only)
and replays each trade on real historical NSE F&O Bhavcopy option chains stored in
``data/options/{exchange}/{segment}/{SYMBOL}.parquet`` with 5 realism guardrails:

1. **1D Positional Only:** Rejects intraday execution styles (``exec_tf != "1D"``;
   ``GFS`` strategies always run on ``1D``). Exits trigger strictly from underlying
   ``1D`` trade exit dates or Guardrail 4's expiry cutoff.
2. **Real Bhavcopy Fills + Transparent Drift Fallback:** Maps ``LONG -> CE`` /
   ``SHORT -> PE``, selects ``ITM_1`` / ``ATM`` / ``OTM_1`` on entry date, matches
   exact ``(exit_date, expiry_date, strike_price, option_type)`` row on exit
   (``BHAVCOPY_REAL``), or falls back to Black-Scholes floored at intrinsic
   (``BS_DRIFT_FALLBACK``).
3. **Liquidity Gate & Spread Slippage:** Enforces ``min_entry_oi`` and
   ``min_entry_volume_contracts``, applies ``option_slippage_pct`` per side directly
   to fills, and passes ``slippage_value=0.0`` to ``IndianCostEngine("OPTIONS")`` so
   slippage is never double-counted.
4. **DTE Entry Roll & Physical-Delivery Cutoff:** Selects nearest expiry with
   ``DTE >= min_entry_dte`` and forces exit on latest trading bar ``<= expiry - forced_exit_dte``
   (``EXPIRY_CUTOFF``).
5. **Exact Historical Lot Sizing & Causal IVP Filter:** Uses entry-row historical
   ``lot_size`` (falling back to caller's ``default_lot_size`` on Legacy pre-UDiFF
   rows lacking ``NewBrdLotQty``), caps capital outlay per trade, and enforces causal
   ``snapshot_date <= entry_date`` IV Percentile filtering.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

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
    solve_implied_volatility,
)
from backend.app.strategy.sahil_5param import STYLE_MATRIX, StyleProfile

StrikeTier = Literal["ITM_1", "ATM", "OTM_1"]
ExitPricingSource = Literal["BHAVCOPY_REAL", "BS_DRIFT_FALLBACK"]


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


@dataclass(frozen=True, slots=True)
class OptionsBacktestAudit:
    """Transparency metrics summarizing fill realism & filter skips."""

    total_signals_replayed: int = 0
    trades_executed: int = 0
    real_bhavcopy_exit_count: int = 0
    real_bhavcopy_exit_pct: float = 0.0
    bs_drift_fallback_count: int = 0
    expiry_cutoff_count: int = 0
    skipped_no_data_count: int = 0
    skipped_illiquid_count: int = 0
    skipped_ivp_count: int = 0
    skipped_capital_count: int = 0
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
    """Pre-indexed per-symbol options & spot lookup for fast multi-scenario sweeps."""

    symbol: str
    exact_map: dict[tuple[str, str, float, str], dict[str, Any]]
    chain_by_day_type: dict[tuple[str, str], dict[str, list[dict[str, Any]]]]
    spot_by_day: dict[str, float]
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


def build_options_index(
    symbol: str,
    *,
    options_df: pd.DataFrame | None = None,
    daily_df: pd.DataFrame | None = None,
    exchange: str = "NSE",
    segment: str = "FNO",
) -> OptionsBacktestIndex:
    """Build O(1) lookup index + causal daily ATM IV series once per symbol."""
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
        records = opt_df.to_dict(orient="records")
        for rec in records:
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

    all_trading_dates = sorted(set(spot_by_day.keys()) | opt_dates)
    iv_series = compute_daily_atm_iv_series(opt_df, spot_by_day) if not opt_df.empty else []
    iv_dates = [d for d, _ in iv_series]
    iv_values = [v for _, v in iv_series]
    atm_iv_by_date = {d: v / 100.0 for d, v in iv_series}

    return OptionsBacktestIndex(
        symbol=clean_sym,
        exact_map=exact_map,
        chain_by_day_type=chain_by_day_type,
        spot_by_day=spot_by_day,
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
    tot_nodata = sum(int(a.get("skipped_no_data_count", 0)) for a in audits)
    tot_illiq = sum(int(a.get("skipped_illiquid_count", 0)) for a in audits)
    tot_ivp_skip = sum(int(a.get("skipped_ivp_count", 0)) for a in audits)
    tot_cap_skip = sum(int(a.get("skipped_capital_count", 0)) for a in audits)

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
        "skipped_no_data_count": tot_nodata,
        "skipped_illiquid_count": tot_illiq,
        "skipped_ivp_count": tot_ivp_skip,
        "skipped_capital_count": tot_cap_skip,
        "avg_entry_ivp": round(ivp_num / ivp_den, 1) if ivp_den > 0 else None,
        "avg_entry_dte": round(dte_num / tot_exec, 1) if tot_exec > 0 else None,
        "avg_option_lots": round(lots_num / tot_exec, 2) if tot_exec > 0 else None,
    }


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
) -> tuple[OptionTradeRecord | None, str | None, str]:
    """Replay one underlying 1D trade on real Bhavcopy options chains.

    Returns ``(option_trade, skip_reason_key, exit_pricing_source)``.
    """
    entry_date_iso = _iso_date(tr.entry_time_utc)
    raw_exit_date_iso = _iso_date(tr.exit_time_utc)
    try:
        entry_dt = date.fromisoformat(entry_date_iso)
        date.fromisoformat(raw_exit_date_iso)
    except ValueError:
        return None, "skipped_no_data_count", ""

    opt_type: Literal["CE", "PE"] = "CE" if tr.direction == "LONG" else "PE"
    exp_map = index.chain_by_day_type.get((entry_date_iso, opt_type))
    if not exp_map:
        return None, "skipped_no_data_count", ""

    selected_exp = _select_expiry_iso(list(exp_map.keys()), entry_dt, config.min_entry_dte)
    if selected_exp is None:
        return None, "skipped_no_data_count", ""
    exp_iso, exp_dt, entry_dte = selected_exp

    spot_entry = float(index.spot_by_day.get(entry_date_iso) or tr.entry_price)
    entry_row = _select_strike_row(exp_map[exp_iso], spot_entry, opt_type, config.strike_tier)
    if entry_row is None:
        return None, "skipped_no_data_count", ""

    raw_entry = _extract_raw_price(entry_row)
    if raw_entry is None or raw_entry <= 0.0:
        return None, "skipped_no_data_count", ""

    # Guardrail 5a: Exact historical lot size (fallback on Legacy pre-UDiFF rows lacking it)
    raw_lot = entry_row.get("lot_size")
    if raw_lot is not None and pd.notna(raw_lot) and int(raw_lot) > 1:
        lot_sz = int(raw_lot)
    else:
        lot_sz = int(default_lot_size)
    if lot_sz <= 1:
        return None, "skipped_no_data_count", ""

    # Guardrail 3a: Liquidity gate
    entry_oi = _extract_oi(entry_row)
    entry_vol_contracts = _extract_volume_contracts(entry_row, lot_sz)
    if entry_oi < config.min_entry_oi or entry_vol_contracts < config.min_entry_volume_contracts:
        return None, "skipped_illiquid_count", ""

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
        return None, "skipped_ivp_count", ""

    # Guardrail 3b: Per-side spread slippage baked into fill prices
    entry_fill = round(raw_entry * (1.0 + slip_frac), 2)
    cost_per_lot = entry_fill * lot_sz
    if cost_per_lot <= 0.0:
        return None, "skipped_capital_count", ""

    max_deploy = min(
        current_equity * (config.max_capital_per_trade_pct / 100.0),
        current_equity * 0.95,
    )
    option_lots = int(max_deploy // cost_per_lot)
    if option_lots < 1:
        return None, "skipped_capital_count", ""

    # Guardrail 4: Physical-delivery expiry cutoff
    cutoff_dt = exp_dt - timedelta(days=max(0, config.forced_exit_dte))
    cutoff_iso = cutoff_dt.isoformat()
    eff_exit_iso = raw_exit_date_iso
    exit_reason = tr.exit_reason
    exit_time_utc = tr.exit_time_utc
    if raw_exit_date_iso > cutoff_iso:
        rolled_exit = _latest_trading_date_le(index.trading_dates, cutoff_iso)
        if rolled_exit is None or rolled_exit < entry_date_iso:
            eff_exit_iso = entry_date_iso
        else:
            eff_exit_iso = rolled_exit
        exit_reason = "EXPIRY_CUTOFF"
        exit_time_utc = datetime.fromisoformat(f"{eff_exit_iso}T10:00:00+00:00").isoformat()

    try:
        eff_exit_dt = date.fromisoformat(eff_exit_iso)
    except ValueError:
        eff_exit_dt = entry_dt

    # Guardrail 2: Exact Bhavcopy exit fill or Black-Scholes drift fallback
    exit_row = index.exact_map.get((eff_exit_iso, exp_iso, round(strike_k, 2), opt_type))
    raw_exit = _extract_raw_price(exit_row) if exit_row is not None else None
    if raw_exit is not None and raw_exit > 0.0:
        exit_pricing_source: ExitPricingSource = "BHAVCOPY_REAL"
    else:
        exit_pricing_source = "BS_DRIFT_FALLBACK"
        spot_exit = float(index.spot_by_day.get(eff_exit_iso) or tr.lot2_exit_price)
        intrinsic = (
            max(0.0, spot_exit - strike_k) if opt_type == "CE" else max(0.0, strike_k - spot_exit)
        )
        exit_iv = float(index.atm_iv_by_date.get(eff_exit_iso, entry_iv))
        t_rem = max((exp_dt - eff_exit_dt).days, 1) / 365.0
        bs_px = bs_price_and_greeks(spot_exit, strike_k, t_rem, exit_iv, opt_type).price
        raw_exit = max(0.05, intrinsic, bs_px)

    exit_fill = round(max(0.05, raw_exit * (1.0 - slip_frac)), 2)
    total_qty = option_lots * lot_sz

    # Accounting identity: slippage baked into entry_fill/exit_fill; pass slippage_value=0.0
    # to IndianCostEngine("OPTIONS") so slippage is NEVER double-counted.
    gross_pnl = round((exit_fill - entry_fill) * total_qty, 2)
    slip_rupees = round(((entry_fill - raw_entry) + (raw_exit - exit_fill)) * total_qty, 2)
    costs = cost_engine.compute_round_trip(
        direction="LONG",  # Always buying CE or PE options
        entry_price=entry_fill,
        exit_price=exit_fill,
        quantity=total_qty,
        segment="OPTIONS",
        trade_date=eff_exit_dt,
        entry_date=entry_dt,
        exit_date=eff_exit_dt,
        tick_size=0.05,
        exchange=exchange,
        overrides=CostOverrides(slippage_mode="rupees", slippage_value=0.0),
    )
    total_charges = round(costs.total_charges, 2)
    net_pnl = round(gross_pnl - total_charges, 2)
    outlay_inr = round(entry_fill * total_qty, 2)
    realized_r = round(net_pnl / one_r, 4) if one_r > 0.0 else 0.0
    trade_r = round(net_pnl / outlay_inr, 4) if outlay_inr > 0.0 else 0.0

    opt_rec = OptionTradeRecord(
        trade_id=tr.trade_id,
        symbol=tr.symbol,
        segment="OPTIONS",
        direction=tr.direction,
        signal_time_utc=tr.signal_time_utc,
        entry_time_utc=tr.entry_time_utc,
        exit_time_utc=exit_time_utc,
        entry_price=entry_fill,
        initial_sl=tr.initial_sl,
        lot1_target=tr.lot1_target,
        total_qty=total_qty,
        lot1_qty=0,
        lot2_qty=total_qty,
        lot1_exit_price=None,
        lot2_exit_price=exit_fill,
        exit_reason=exit_reason,
        breakeven_trailed=False,
        gross_pnl=gross_pnl,
        total_charges=total_charges,
        slippage_rupees=slip_rupees,
        net_pnl=net_pnl,
        planned_r_rupees=round(one_r, 2),
        realized_r=realized_r,
        lot1_exit_time_utc=None,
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
        contract_name=_format_contract_name(tr.symbol, exp_dt, strike_k, opt_type),
        expiry_date=exp_iso,
        strike_price=round(strike_k, 2),
        option_type=opt_type,
        option_lots=option_lots,
        lot_size=lot_sz,
        entry_premium=entry_fill,
        exit_premium=exit_fill,
        entry_iv_pct=entry_iv_pct,
        entry_ivp=entry_ivp,
        entry_dte=entry_dte,
        exit_pricing_source=exit_pricing_source,
    )
    return opt_rec, None, exit_pricing_source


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
) -> BacktestReport:
    """Replay an underlying 1D BacktestReport as historical CE/PE option buys."""
    assert_positional_1d_allowed(style_profile, strategy_key)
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
    if underlying_report.overview.get("start_date") or underlying_report.properties.get(
        "start_date"
    ):
        s_dt = str(
            underlying_report.properties.get("start_date")
            or underlying_report.overview.get("start_date")
        )
        equity_curve.append(
            {
                "time": datetime.fromisoformat(f"{s_dt[:10]}T03:45:00+00:00")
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
    }
    real_exit_count = 0
    bs_drift_count = 0
    expiry_cutoff_count = 0
    ivp_samples: list[float] = []
    dte_samples: list[int] = []
    lots_samples: list[int] = []

    for tr in ordered_trades:
        rec, skip_key, src = _replay_single_trade(
            tr,
            index=idx,
            config=cfg,
            cost_engine=ce,
            exchange=exchange,
            default_lot_size=default_lot_size,
            current_equity=equity,
            one_r=one_r,
            slip_frac=slip_frac,
        )
        if rec is None:
            if skip_key is not None and skip_key in skip_counts:
                skip_counts[skip_key] += 1
            continue
        executed.append(rec)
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
        skipped_no_data_count=skip_counts["skipped_no_data_count"],
        skipped_illiquid_count=skip_counts["skipped_illiquid_count"],
        skipped_ivp_count=skip_counts["skipped_ivp_count"],
        skipped_capital_count=skip_counts["skipped_capital_count"],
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
            "sizing_mode": "OPTIONS_BUY_CAPITAL_PCT",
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
        }
    )

    warnings = list(underlying_report.warnings)
    warnings.append(
        f"OPTIONS_BUY Replay (V2.9): {n_exec}/{len(ordered_trades)} trades executed "
        f"({audit.real_bhavcopy_exit_pct:.1f}% real Bhavcopy exits, "
        f"{audit.bs_drift_fallback_count} BS drift fallbacks, "
        f"{audit.expiry_cutoff_count} expiry cutoffs)."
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
