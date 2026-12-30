"""CASH vs. F&O Option Trade Suggester & Black-Scholes IV/Greeks Engine (V2.7).

Single Responsibility (`AGENT-013`):
- Pure Black-Scholes pricing, Greeks, bounded Newton-Raphson + bisection IV solver,
  and 20-day annualized log-return realized volatility estimator (Tier 3 fallback).
- 3-tier pricing waterfall evaluated strictly on demand in Setup Advisor:
  1. ``LIVE_GROWW`` (connected Groww adapter quotes)
  2. ``EOD_BHAVCOPY`` (``data/options/latest_fno_options.parquet``)
  3. ``ESTIMATED_HV_BS`` (HV20 * 1.15 Black-Scholes estimate for F&O symbols)
- Reads statutory option & cash delivery rates directly from
  ``config/cost_schedules.yaml`` (AGENT-012; Budget 2026 schedule).
"""

from __future__ import annotations

import logging
import math
import re
import threading
from calendar import monthrange
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

import numpy as np
import pandas as pd
import yaml

from backend.app.core.config import REPO_ROOT
from backend.app.storage.options_store import (
    options_history_path,
    read_latest_options_snapshot,
    read_options_history,
)
from backend.app.storage.parquet_store import read_candles

logger = logging.getLogger(__name__)

DEFAULT_RISK_FREE_RATE = 0.065
OptionType = Literal["CE", "PE"]
PriceSource = Literal["LIVE_GROWW", "EOD_BHAVCOPY", "ESTIMATED_HV_BS", "NONE"]
LiquidityGrade = Literal["LIQUID", "MODERATE", "ILLIQUID", "UNKNOWN"]
RecommendedVehicle = Literal["OPTION_ATM", "OPTION_1OTM", "CASH_EQUITY", "SKIP"]
ExpiryPreference = Literal["auto", "current_month", "next_month"]

_CONTRACT_STRIKE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(CE|PE)$", re.IGNORECASE)
_SQRT_2 = math.sqrt(2.0)
_SQRT_2PI = math.sqrt(2.0 * math.pi)
_COST_CACHE: dict[str, dict[str, Any]] | None = None
_IVP_CACHE_LOCK = threading.Lock()
_IVP_CACHE: OrderedDict[tuple[str, int, int, int], list[float]] = OrderedDict()


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / _SQRT_2))


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / _SQRT_2PI


@dataclass(frozen=True, slots=True)
class BSResult:
    """Black-Scholes theoretical premium and first/second-order Greeks."""

    price: float
    delta: float
    gamma: float
    theta_per_day: float
    vega: float


def bs_price_and_greeks(
    spot: float,
    strike: float,
    t_years: float,
    iv: float,
    option_type: OptionType,
    *,
    r: float = DEFAULT_RISK_FREE_RATE,
) -> BSResult:
    """Compute Black-Scholes European option price and Greeks (q = 0.0)."""
    s = max(1e-6, float(spot))
    k = max(1e-6, float(strike))
    t = max(1.0 / 365.0, float(t_years))
    sigma = max(1e-4, float(iv))
    sqrt_t = math.sqrt(t)
    sig_sqrt_t = sigma * sqrt_t

    d1 = (math.log(s / k) + (r + 0.5 * sigma * sigma) * t) / sig_sqrt_t
    d2 = d1 - sig_sqrt_t
    df_r = math.exp(-r * t)
    pdf_d1 = _norm_pdf(d1)

    if option_type == "CE":
        nd1 = _norm_cdf(d1)
        nd2 = _norm_cdf(d2)
        price = s * nd1 - k * df_r * nd2
        delta = nd1
        theta_year = -(s * pdf_d1 * sigma) / (2.0 * sqrt_t) - r * k * df_r * nd2
    else:
        n_neg_d1 = _norm_cdf(-d1)
        n_neg_d2 = _norm_cdf(-d2)
        price = k * df_r * n_neg_d2 - s * n_neg_d1
        delta = -n_neg_d1  # -N(-d1) == N(d1) - 1
        theta_year = -(s * pdf_d1 * sigma) / (2.0 * sqrt_t) + r * k * df_r * n_neg_d2

    gamma = pdf_d1 / (s * sig_sqrt_t)
    vega = s * pdf_d1 * sqrt_t  # per +1.00 vol (divide by 100 for +1% vol)
    return BSResult(
        price=max(0.0, float(price)),
        delta=float(delta),
        gamma=float(gamma),
        theta_per_day=float(theta_year / 365.0),
        vega=float(vega),
    )


def solve_implied_volatility(
    market_price: float,
    spot: float,
    strike: float,
    t_years: float,
    option_type: OptionType,
    *,
    r: float = DEFAULT_RISK_FREE_RATE,
    lo: float = 0.08,
    hi: float = 1.80,
) -> float:
    """Solve Black-Scholes IV via bounded Newton-Raphson with bisection fallback."""
    t = max(1.0 / 365.0, float(t_years))
    target = float(market_price)
    if target <= 0.0 or spot <= 0.0 or strike <= 0.0:
        return lo

    intrinsic = (
        max(0.0, spot - strike * math.exp(-r * t))
        if option_type == "CE"
        else max(0.0, strike * math.exp(-r * t) - spot)
    )
    if target <= intrinsic + 1e-6:
        return lo

    p_lo = bs_price_and_greeks(spot, strike, t, lo, option_type, r=r).price
    if target <= p_lo:
        return lo
    p_hi = bs_price_and_greeks(spot, strike, t, hi, option_type, r=r).price
    if target >= p_hi:
        return hi

    sigma = max(lo, min(hi, 0.30))
    for _ in range(25):
        res = bs_price_and_greeks(spot, strike, t, sigma, option_type, r=r)
        diff = res.price - target
        if abs(diff) < 1e-6:
            return sigma
        if res.vega < 1e-8:
            break
        nxt = sigma - diff / res.vega
        if nxt < lo or nxt > hi or not math.isfinite(nxt):
            break
        if abs(nxt - sigma) < 1e-7:
            return nxt
        sigma = nxt

    # Bisection fallback guarantees convergence inside [lo, hi]
    a, b = lo, hi
    mid = 0.5 * (a + b)
    for _ in range(60):
        mid = 0.5 * (a + b)
        diff = bs_price_and_greeks(spot, strike, t, mid, option_type, r=r).price - target
        if abs(diff) < 1e-6 or (b - a) < 1e-6:
            return mid
        if diff > 0:
            b = mid
        else:
            a = mid
    return max(lo, min(hi, mid))


def estimate_hv20_iv(daily_df: pd.DataFrame | None) -> float:
    """Estimate implied vol as 20-day annualized log-return RV * 1.15 (clamped 0.15..1.20)."""
    if daily_df is None or daily_df.empty or "close" not in daily_df.columns:
        return 0.28
    work = (
        daily_df[daily_df["is_closed"].astype(bool)]
        if "is_closed" in daily_df.columns
        else daily_df
    )
    closes = pd.to_numeric(work["close"], errors="coerce").dropna().to_numpy(dtype=np.float64)
    closes = closes[closes > 0.0]
    if len(closes) < 21:
        return 0.28
    tail = closes[-21:]
    log_rets = np.diff(np.log(tail))
    hv = float(np.std(log_rets, ddof=1) * math.sqrt(252.0))
    if not math.isfinite(hv) or hv <= 0.0:
        return 0.28
    return max(0.15, min(1.20, hv * 1.15))


def nse_strike_step(spot: float) -> float:
    """Return realistic NSE strike-price interval based on spot price band."""
    if spot < 100:
        return 0.5 if spot < 25 else (1.0 if spot < 50 else 2.5)
    if spot < 250:
        return 2.5 if spot < 150 else 5.0
    if spot < 500:
        return 5.0
    if spot < 1000:
        return 10.0
    if spot < 2500:
        return 20.0
    if spot < 5000:
        return 50.0
    if spot < 10000:
        return 100.0
    return 100.0 if spot < 30000 else 100.0


def _last_weekday_of_month(year: int, month: int, target_weekday: int) -> date:
    last_day = monthrange(year, month)[1]
    d = date(year, month, last_day)
    while d.weekday() != target_weekday:
        d = date(year, month, d.day - 1)
    return d


def _synthetic_monthly_expiries(as_of: date, count: int = 3) -> list[date]:
    """Generate NSE monthly expiries (last Tue on/after 2025-09-01, else last Thu)."""
    out: list[date] = []
    yr, mo = as_of.year, as_of.month
    while len(out) < count:
        cutoff_wd = 1 if date(yr, mo, 1) >= date(2025, 9, 1) else 3
        exp = _last_weekday_of_month(yr, mo, cutoff_wd)
        if exp >= as_of:
            out.append(exp)
        mo += 1
        if mo > 12:
            mo = 1
            yr += 1
    return out


def select_target_expiry(
    expiries: list[date],
    as_of: date,
    *,
    expiry_preference: ExpiryPreference = "auto",
    rollover_dte_days: int = 7,
) -> date | None:
    """Pick target monthly expiry honoring DTE rollover & user override."""
    active = sorted({e for e in expiries if e >= as_of})
    if not active:
        return None
    if expiry_preference == "current_month":
        return active[0]
    if expiry_preference == "next_month":
        return active[1] if len(active) > 1 else active[0]
    for exp in active:
        if (exp - as_of).days > rollover_dte_days:
            return exp
    return active[-1]


def classify_liquidity(
    oi_lots: float | None,
    vol_lots: float | None,
    *,
    bid_ask_spread_pct: float | None = None,
    is_estimated: bool = False,
) -> tuple[LiquidityGrade, str | None]:
    """Classify option liquidity and emit explicit warning when illiquid."""
    if is_estimated:
        return "UNKNOWN", "Estimated HV-BS pricing — verify live chain liquidity before trading."
    oi_v = float(oi_lots or 0.0)
    vol_v = float(vol_lots or 0.0)
    spread_ok = bid_ask_spread_pct is None or bid_ask_spread_pct <= 2.5
    if oi_v >= 500.0 and vol_v >= 100.0 and spread_ok:
        return "LIQUID", None
    if oi_v >= 200.0 and vol_v >= 30.0:
        return "MODERATE", "Moderate liquidity — use limit orders strictly."
    return "ILLIQUID", "Low option liquidity — prefer CASH equity"


def _load_cost_segments() -> dict[str, dict[str, Any]]:
    global _COST_CACHE
    if _COST_CACHE is not None:
        return _COST_CACHE
    cfg_path = REPO_ROOT / "config" / "cost_schedules.yaml"
    try:
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        schedules = raw.get("schedules", [])
        segs = schedules[-1]["segments"] if schedules else {}
        _COST_CACHE = dict(segs)
    except Exception as exc:
        logger.warning("Falling back from cost_schedules.yaml: %s", exc)
        _COST_CACHE = {}
    return _COST_CACHE


def compute_option_roundtrip_charges(entry_prem: float, exit_prem: float, qty: int) -> float:
    """Compute NSE option round-trip charges from config/cost_schedules.yaml."""
    segs = _load_cost_segments()
    opt = segs.get("equity_options", {})
    brok_flat = float(opt.get("brokerage", {}).get("flat_per_order", 20.0))
    stt_sell_pct = float(opt.get("stt", {}).get("sell_pct", 0.0015))
    exch_pct = float(opt.get("exchange_txn_pct", 0.0003503))
    sebi_pct = float(opt.get("sebi_turnover_pct", 0.000001))
    stamp_buy_pct = float(opt.get("stamp_duty", {}).get("buy_pct", 0.00003))
    gst_pct = float(opt.get("gst_pct", 0.18))

    buy_val = max(0.0, entry_prem) * max(0, qty)
    sell_val = max(0.0, exit_prem) * max(0, qty)
    brokerage = brok_flat * 2.0
    stt = sell_val * stt_sell_pct
    exch = (buy_val + sell_val) * exch_pct
    sebi = (buy_val + sell_val) * sebi_pct
    stamp = buy_val * stamp_buy_pct
    gst = (brokerage + exch + sebi) * gst_pct
    return round(brokerage + stt + exch + sebi + stamp + gst, 2)


def compute_cash_delivery_charges(entry_px: float, exit_px: float, qty: int) -> float:
    """Compute NSE CNC cash delivery round-trip charges from config/cost_schedules.yaml."""
    segs = _load_cost_segments()
    cnc = segs.get("cash_delivery", {})
    brok_cfg = cnc.get("brokerage", {})
    flat = float(brok_cfg.get("flat_per_order", 20.0))
    pct = float(brok_cfg.get("pct_of_turnover", 0.001))
    min_b = float(brok_cfg.get("minimum", 5.0))
    stt_buy_pct = float(cnc.get("stt", {}).get("buy_pct", 0.001))
    stt_sell_pct = float(cnc.get("stt", {}).get("sell_pct", 0.001))
    exch_pct = float(cnc.get("exchange_txn_pct", 0.0000297))
    sebi_pct = float(cnc.get("sebi_turnover_pct", 0.000001))
    stamp_buy_pct = float(cnc.get("stamp_duty", {}).get("buy_pct", 0.00015))
    gst_pct = float(cnc.get("gst_pct", 0.18))
    dp_cfg = cnc.get("dp_charges", {})
    dp = (
        float(dp_cfg.get("per_sell_scrip", 13.5)) * (1.0 + float(dp_cfg.get("gst_on_dp_pct", 0.18)))
        if dp_cfg.get("enabled", True)
        else 0.0
    )

    buy_val = max(0.0, entry_px) * max(0, qty)
    sell_val = max(0.0, exit_px) * max(0, qty)
    b_buy = max(min_b, min(flat, buy_val * pct)) if buy_val > 0 else 0.0
    b_sell = max(min_b, min(flat, sell_val * pct)) if sell_val > 0 else 0.0
    brokerage = b_buy + b_sell
    stt = buy_val * stt_buy_pct + sell_val * stt_sell_pct
    exch = (buy_val + sell_val) * exch_pct
    sebi = (buy_val + sell_val) * sebi_pct
    stamp = buy_val * stamp_buy_pct
    gst = (brokerage + exch + sebi) * gst_pct
    return round(brokerage + stt + exch + sebi + stamp + gst + dp, 2)


def _format_contract_name(symbol: str, expiry: date, strike: float, opt_type: OptionType) -> str:
    st_txt = f"{int(strike)}" if float(strike).is_integer() else f"{strike:g}"
    return f"{symbol} {expiry.strftime('%d%b').upper()} {st_txt} {opt_type}"


def _build_option_card(
    *,
    role: Literal["ATM", "1OTM"],
    symbol: str,
    expiry: date,
    dte_days: int,
    strike: float,
    option_type: OptionType,
    lot_size: int,
    option_lots: int,
    entry_premium: float,
    spot_entry: float,
    spot_sl: float,
    spot_tp1: float,
    oi_raw: int | None,
    vol_raw: int | None,
    vol_contracts_raw: int | None = None,
    bid_ask_spread_pct: float | None,
    price_source: PriceSource,
    forced_iv: float | None = None,
) -> dict[str, Any]:
    t_years = max(dte_days, 1) / 365.0
    if forced_iv is not None:
        iv = forced_iv
        greeks = bs_price_and_greeks(spot_entry, strike, t_years, iv, option_type)
    else:
        iv = solve_implied_volatility(entry_premium, spot_entry, strike, t_years, option_type)
        greeks = bs_price_and_greeks(spot_entry, strike, t_years, iv, option_type)

    t_sl = max(t_years - 2.0 / 365.0, 1.0 / 365.0)
    t_tp = max(t_years - 5.0 / 365.0, 1.0 / 365.0)
    proj_sl_prem = round(
        bs_price_and_greeks(spot_sl, strike, t_sl, iv, option_type).price, 2
    )
    tp1_100 = round(entry_premium * 2.0, 2)
    tp1_spot_mapped = round(
        bs_price_and_greeks(spot_tp1, strike, t_tp, iv, option_type).price, 2
    )

    total_qty = max(1, lot_size) * max(1, option_lots)
    total_outlay = round(entry_premium * total_qty, 2)
    proj_sl_loss = round(max(0.0, entry_premium - proj_sl_prem) * total_qty, 2)
    est_charges = compute_option_roundtrip_charges(entry_premium, tp1_spot_mapped, total_qty)

    # OI is reported in shares (normalize when >= lot_size). Volume uses explicit
    # volume_contracts (UDiFF shares // lot_size vs Legacy CONTRACTS) when present (V2.8).
    oi_lots = (
        round(oi_raw / lot_size, 1)
        if (oi_raw is not None and lot_size > 1 and oi_raw >= lot_size)
        else (float(oi_raw) if oi_raw is not None else None)
    )
    if vol_contracts_raw is not None:
        vol_lots: float | None = float(vol_contracts_raw)
    else:
        vol_lots = (
            round(vol_raw / lot_size, 1)
            if (vol_raw is not None and lot_size > 1 and vol_raw >= lot_size)
            else (float(vol_raw) if vol_raw is not None else None)
        )
    liq_grade, liq_warn = classify_liquidity(
        oi_lots,
        vol_lots,
        bid_ask_spread_pct=bid_ask_spread_pct,
        is_estimated=(price_source == "ESTIMATED_HV_BS"),
    )

    return {
        "role": role,
        "contract_name": _format_contract_name(symbol, expiry, strike, option_type),
        "expiry_date": expiry.isoformat(),
        "dte_days": dte_days,
        "strike_price": round(float(strike), 2),
        "option_type": option_type,
        "lot_size": lot_size,
        "option_lots": option_lots,
        "total_qty": total_qty,
        "entry_premium": round(entry_premium, 2),
        "total_outlay_inr": total_outlay,
        "hard_zero_risk_inr": total_outlay,
        "spot_mapped_sl_price": proj_sl_prem,
        "spot_mapped_sl_loss_inr": proj_sl_loss,
        "tp1_100pct_price": tp1_100,
        "tp1_spot_mapped_price": tp1_spot_mapped,
        "est_charges_inr": est_charges,
        "iv_pct": round(iv * 100.0, 2),
        "delta": round(greeks.delta, 3),
        "gamma": round(greeks.gamma, 5),
        "theta_per_day": round(greeks.theta_per_day, 2),
        "oi": oi_raw,
        "volume": vol_raw,
        "oi_lots": oi_lots,
        "volume_lots": vol_lots,
        "bid_ask_spread_pct": (
            round(bid_ask_spread_pct, 2) if bid_ask_spread_pct is not None else None
        ),
        "liquidity_grade": liq_grade,
        "liquidity_warning": liq_warn,
        "sl_trigger_note": "Trigger SL on Spot level, not option noise.",
    }


def _pick_atm_and_otm_strikes(
    strikes: list[float], spot: float, option_type: OptionType
) -> tuple[float | None, float | None]:
    uniq = sorted({float(k) for k in strikes if k > 0.0})
    if not uniq:
        return None, None
    atm = min(uniq, key=lambda k: abs(k - spot))
    if option_type == "CE":
        otm_cands = [k for k in uniq if k > spot]
        otm = otm_cands[0] if otm_cands else atm
    else:
        otm_cands = [k for k in uniq if k < spot]
        otm = otm_cands[-1] if otm_cands else atm
    return atm, (otm if otm != atm else None)


async def _try_tier1_groww_live(
    *,
    runtime: Any,
    symbol: str,
    exchange: str,
    option_type: OptionType,
    spot_entry: float,
    as_of: date,
    expiry_preference: ExpiryPreference,
    rollover_dte_days: int,
) -> tuple[date, list[dict[str, Any]]] | None:
    if runtime is None or not getattr(runtime, "broker_connected", False):
        return None
    if str(getattr(runtime, "broker_mode", "MOCK")).upper() == "MOCK":
        return None
    adapter = getattr(runtime, "adapter", None)
    if adapter is None:
        return None
    if not (
        hasattr(adapter, "get_expiries")
        and hasattr(adapter, "get_contracts")
        and hasattr(adapter, "get_quote")
    ):
        return None

    try:
        raw_exps = await adapter.get_expiries(exchange=exchange, underlying_symbol=symbol)
        parsed_exps: list[date] = []
        for s in raw_exps:
            try:
                parsed_exps.append(date.fromisoformat(str(s)[:10]))
            except ValueError:
                logger.debug("Skipping malformed live expiry date %r for %s", s, symbol)
                continue
        target_exp = select_target_expiry(
            parsed_exps,
            as_of,
            expiry_preference=expiry_preference,
            rollover_dte_days=rollover_dte_days,
        )
        if target_exp is None:
            return None
        contracts = await adapter.get_contracts(
            exchange=exchange,
            underlying_symbol=symbol,
            expiry_date=target_exp.isoformat(),
        )
        parsed_c: list[tuple[float, str]] = []
        for sym_str in contracts:
            m = _CONTRACT_STRIKE_RE.search(sym_str.strip())
            if m and m.group(2).upper() == option_type:
                parsed_c.append((float(m.group(1)), sym_str))
        if not parsed_c:
            return None
        strikes = [k for k, _ in parsed_c]
        atm_k, otm_k = _pick_atm_and_otm_strikes(strikes, spot_entry, option_type)
        by_k = {k: csym for k, csym in parsed_c}
        picked: list[dict[str, Any]] = []
        for role, k_val in (("ATM", atm_k), ("1OTM", otm_k)):
            if k_val is None or k_val not in by_k:
                continue
            q = await adapter.get_quote(
                exchange=exchange,
                segment="FNO",
                trading_symbol=by_k[k_val],
            )
            ltp = float(getattr(q, "ltp", 0.0) or 0.0)
            if ltp <= 0.0:
                continue
            picked.append(
                {
                    "role": role,
                    "strike_price": k_val,
                    "entry_premium": ltp,
                    "oi": getattr(q, "oi", None),
                    "volume": getattr(q, "volume", None),
                    "volume_contracts": None,
                    "bid_ask_spread_pct": None,
                }
            )
        if not picked:
            return None
        return target_exp, picked
    except Exception as exc:
        logger.warning("Tier 1 LIVE_GROWW option chain failed for %s: %s", symbol, exc)
        return None


def _try_tier2_eod_bhavcopy(
    *,
    symbol: str,
    option_type: OptionType,
    spot_entry: float,
    lot_size: int,
    expiry_preference: ExpiryPreference,
    rollover_dte_days: int,
    exchange: str = "NSE",
    segment: str = "FNO",
) -> tuple[date, str, int, list[dict[str, Any]]] | None:
    df = read_latest_options_snapshot()
    sub = (
        df[(df["symbol"] == symbol.upper()) & (df["option_type"] == option_type)]
        if not df.empty
        else pd.DataFrame()
    )
    # V2.8: Fall back to latest date in per-symbol historical options lake before Tier 3
    if sub.empty:
        hist_tail = read_options_history(
            symbol, tail_days=5, exchange=exchange, segment=segment
        )
        if not hist_tail.empty:
            latest_dt = str(hist_tail["snapshot_date"].max())
            sub = hist_tail[
                (hist_tail["snapshot_date"] == latest_dt)
                & (hist_tail["option_type"] == option_type)
            ]
    if sub.empty:
        return None
    snap_str = str(sub["snapshot_date"].max())
    try:
        snap_dt = date.fromisoformat(snap_str[:10])
    except ValueError:
        snap_dt = date.today()

    exps: list[date] = []
    for e_s in sub["expiry_date"].unique().tolist():
        try:
            exps.append(date.fromisoformat(str(e_s)[:10]))
        except ValueError:
            logger.debug("Skipping malformed snapshot expiry date %r", e_s)
            continue
    target_exp = select_target_expiry(
        exps,
        snap_dt,
        expiry_preference=expiry_preference,
        rollover_dte_days=rollover_dte_days,
    )
    if target_exp is None:
        return None

    chain = sub[sub["expiry_date"] == target_exp.isoformat()]
    if chain.empty:
        return None
    atm_k, otm_k = _pick_atm_and_otm_strikes(
        chain["strike_price"].astype(float).tolist(), spot_entry, option_type
    )
    picked: list[dict[str, Any]] = []
    eff_lot = lot_size
    for role, k_val in (("ATM", atm_k), ("1OTM", otm_k)):
        if k_val is None:
            continue
        hit = chain[chain["strike_price"].astype(float) == float(k_val)].iloc[0]
        raw_lot = hit.get("lot_size")
        if pd.notna(raw_lot) and int(raw_lot) > 1:
            eff_lot = int(raw_lot)
        raw_vc = hit.get("volume_contracts")
        picked.append(
            {
                "role": role,
                "strike_price": float(k_val),
                "entry_premium": float(hit["close"]),
                "oi": None if pd.isna(hit["oi"]) else int(hit["oi"]),
                "volume": None if pd.isna(hit["volume"]) else int(hit["volume"]),
                "volume_contracts": (
                    int(raw_vc) if (raw_vc is not None and pd.notna(raw_vc)) else None
                ),
                "bid_ask_spread_pct": None,
            }
        )
    if not picked:
        return None
    return target_exp, snap_dt.isoformat(), eff_lot, picked


def _extract_chain_price_map(rows: list[dict[str, Any]] | pd.DataFrame) -> dict[float, float]:
    out: dict[float, float] = {}
    records = rows.to_dict(orient="records") if isinstance(rows, pd.DataFrame) else rows
    for rec in records:
        k_raw = rec.get("strike_price")
        if k_raw is None or pd.isna(k_raw):
            continue
        cl = rec.get("close")
        px: float | None = None
        if cl is not None and pd.notna(cl) and float(cl) > 0.0:
            px = float(cl)
        else:
            st = rec.get("settle_price")
            if st is not None and pd.notna(st) and float(st) > 0.0:
                px = float(st)
        if px is not None and math.isfinite(px):
            out[round(float(k_raw), 2)] = px
    return out


def infer_unadjusted_spot_from_chain(
    day_ce_rows: list[dict[str, Any]] | pd.DataFrame,
    day_pe_rows: list[dict[str, Any]] | pd.DataFrame,
    dte_days: int,
    *,
    r: float = DEFAULT_RISK_FREE_RATE,
) -> float | None:
    """Infer unadjusted underlying spot via Put-Call Parity: S = K + (C - P) * exp(r*T).

    Matches strikes present in both CE and PE with valid positive close/settle,
    picking the strike minimizing ``|C - P|``. Falls back to median strike across
    available rows when no matched CE/PE pair exists.
    """
    ce_map = _extract_chain_price_map(day_ce_rows)
    pe_map = _extract_chain_price_map(day_pe_rows)
    common = sorted(set(ce_map) & set(pe_map))
    if common:
        k_atm = min(common, key=lambda k: abs(ce_map[k] - pe_map[k]))
        t_years = max(int(dte_days), 1) / 365.0
        s_pcp = k_atm + (ce_map[k_atm] - pe_map[k_atm]) * math.exp(r * t_years)
        if math.isfinite(s_pcp) and s_pcp > 0.0:
            return float(s_pcp)
    all_strikes = sorted(set(ce_map) | set(pe_map))
    if all_strikes:
        return float(np.median(np.asarray(all_strikes, dtype=np.float64)))
    return None


def compute_daily_atm_iv_series(
    hist_df: pd.DataFrame,
    spot_by_day: dict[str, float],
    *,
    min_dte_days: int = 5,
    split_diverge_threshold: float = 0.12,
) -> list[tuple[str, float]]:
    """Compute sorted ``(snapshot_date_iso, atm_ce_iv_pct)`` series from options history.

    Guards against corporate-action (split/bonus) mismatches between adjusted 1D spot
    and raw unadjusted NSE Bhavcopy strikes using Put-Call Parity (V2.9.1).
    """
    if hist_df.empty:
        return []

    out: list[tuple[str, float]] = []
    for snap_str, day_grp in hist_df.groupby("snapshot_date", sort=True):
        iso_key = str(snap_str)[:10]
        try:
            snap_dt = date.fromisoformat(iso_key)
        except ValueError:
            logger.debug("Skipping malformed options snapshot date %r", iso_key)
            continue
        exps: list[date] = []
        for e_s in day_grp["expiry_date"].unique().tolist():
            try:
                e_dt = date.fromisoformat(str(e_s)[:10])
                if (e_dt - snap_dt).days > min_dte_days:
                    exps.append(e_dt)
            except ValueError:
                logger.debug("Skipping malformed history expiry date %r", e_s)
                continue
        if not exps:
            continue
        target_exp = min(exps)
        dte = (target_exp - snap_dt).days
        exp_chain = day_grp[day_grp["expiry_date"] == target_exp.isoformat()]
        ce_chain = exp_chain[exp_chain["option_type"] == "CE"]
        if ce_chain.empty:
            continue
        pe_chain = exp_chain[exp_chain["option_type"] == "PE"]

        strikes_all = exp_chain["strike_price"].astype(float).to_numpy()
        med_strike = float(np.median(strikes_all)) if len(strikes_all) > 0 else 0.0
        raw_spot = spot_by_day.get(iso_key)
        use_pcp = (
            raw_spot is None
            or raw_spot <= 0.0
            or (
                med_strike > 0.0
                and abs(raw_spot - med_strike) / med_strike > split_diverge_threshold
            )
        )
        if use_pcp:
            eff_spot = infer_unadjusted_spot_from_chain(ce_chain, pe_chain, dte)
        else:
            eff_spot = raw_spot
        if eff_spot is None or eff_spot <= 0.0:
            continue

        strikes = ce_chain["strike_price"].astype(float).tolist()
        atm_k = min(strikes, key=lambda k: abs(k - eff_spot))
        hit = ce_chain[ce_chain["strike_price"].astype(float) == atm_k].iloc[0]
        prem = float(hit["close"])
        if prem <= 0:
            settle = hit.get("settle_price")
            if settle is not None and pd.notna(settle) and float(settle) > 0:
                prem = float(settle)
            else:
                continue
        iv = solve_implied_volatility(prem, eff_spot, atm_k, dte / 365.0, "CE")
        if math.isfinite(iv):
            out.append((iso_key, iv * 100.0))
    return out


def _spot_close_map_from_daily(daily_df: pd.DataFrame | None) -> dict[str, float]:
    spot_by_day: dict[str, float] = {}
    if daily_df is None or daily_df.empty or "bar_open_time" not in daily_df.columns:
        return spot_by_day
    closed_s = (
        daily_df[daily_df["is_closed"].astype(bool)]
        if "is_closed" in daily_df.columns
        else daily_df
    )
    dates_s = pd.to_datetime(closed_s["bar_open_time"], utc=True).dt.strftime("%Y-%m-%d")
    for d_iso, cl_v in zip(dates_s.tolist(), closed_s["close"].tolist(), strict=True):
        if cl_v is not None and math.isfinite(float(cl_v)) and float(cl_v) > 0:
            spot_by_day[str(d_iso)] = float(cl_v)
    return spot_by_day


def _load_historical_atm_ivs(
    symbol: str,
    *,
    lookback_days: int = 252,
    exchange: str = "NSE",
    segment: str = "FNO",
    daily_df: pd.DataFrame | None = None,
    as_of_date: str | None = None,
) -> list[float]:
    """Compute/cache historical nearest-expiry (>5 DTE) ATM CE implied vols."""
    try:
        h_path = options_history_path(symbol, exchange=exchange, segment=segment)
    except ValueError:
        return []
    if not h_path.is_file():
        return []
    eff_as_of = str(as_of_date)[:10] if as_of_date else None
    try:
        st = h_path.stat()
        cache_key = (
            str(h_path.resolve()),
            int(st.st_mtime_ns),
            int(st.st_size),
            int(lookback_days),
        )
    except OSError:
        return []

    if eff_as_of is None:
        with _IVP_CACHE_LOCK:
            cached = _IVP_CACHE.get(cache_key)
            if cached is not None:
                _IVP_CACHE.move_to_end(cache_key)
                return list(cached)

    hist_df = read_options_history(
        symbol,
        end_date=eff_as_of,
        tail_days=lookback_days,
        exchange=exchange,
        segment=segment,
    )
    if hist_df.empty:
        return []

    spot_df = daily_df if daily_df is not None else read_candles(exchange, segment, "1D", symbol)
    spot_by_day = _spot_close_map_from_daily(spot_df)
    if eff_as_of is not None:
        spot_by_day = {k: v for k, v in spot_by_day.items() if k <= eff_as_of}

    ivs = [iv_pct for _, iv_pct in compute_daily_atm_iv_series(hist_df, spot_by_day)]

    if eff_as_of is None:
        with _IVP_CACHE_LOCK:
            _IVP_CACHE[cache_key] = list(ivs)
            _IVP_CACHE.move_to_end(cache_key)
            while len(_IVP_CACHE) > 64:
                _IVP_CACHE.popitem(last=False)
    return ivs


def compute_historical_iv_context_from_series(
    hist_ivs: list[float] | np.ndarray[Any, np.dtype[np.float64]],
    current_iv_pct: float,
) -> dict[str, Any] | None:
    """Compute IVP, IVR, and regime from a pre-filtered causal IV sample (>= 15 days)."""
    if len(hist_ivs) < 15:
        return None
    arr = np.asarray(hist_ivs, dtype=np.float64)
    iv_min = float(np.min(arr))
    iv_max = float(np.max(arr))
    iv_med = float(np.median(arr))
    ivp = float(np.sum(arr < float(current_iv_pct)) / len(arr) * 100.0)
    span = iv_max - iv_min
    ivr = float(((float(current_iv_pct) - iv_min) / span) * 100.0) if span > 1e-6 else 50.0
    ivr = max(0.0, min(100.0, ivr))
    if ivp <= 30.0:
        regime: Literal["CHEAP", "FAIR", "EXPENSIVE"] = "CHEAP"
    elif ivp >= 70.0:
        regime = "EXPENSIVE"
    else:
        regime = "FAIR"
    return {
        "iv_percentile": round(ivp, 1),
        "iv_rank": round(ivr, 1),
        "iv_regime": regime,
        "sample_days": int(len(arr)),
        "iv_min_pct": round(iv_min, 2),
        "iv_max_pct": round(iv_max, 2),
        "iv_median_pct": round(iv_med, 2),
    }


def compute_historical_iv_context(
    symbol: str,
    current_iv_pct: float,
    *,
    lookback_days: int = 252,
    exchange: str = "NSE",
    segment: str = "FNO",
    daily_df: pd.DataFrame | None = None,
    as_of_date: str | None = None,
) -> dict[str, Any] | None:
    """Compute real Historical IV Percentile, IV Rank & regime (>= 15 days required).

    When ``as_of_date`` (ISO ``YYYY-MM-DD``) is provided, strictly filters
    ``snapshot_date <= as_of_date`` for zero look-ahead bias (V2.9).
    """
    hist_ivs = _load_historical_atm_ivs(
        symbol,
        lookback_days=lookback_days,
        exchange=exchange,
        segment=segment,
        daily_df=daily_df,
        as_of_date=as_of_date,
    )
    return compute_historical_iv_context_from_series(hist_ivs, current_iv_pct)


def _build_tier3_hv_bs(
    *,
    spot_entry: float,
    option_type: OptionType,
    as_of: date,
    expiry_preference: ExpiryPreference,
    rollover_dte_days: int,
    daily_df: pd.DataFrame | None,
) -> tuple[date, float, list[dict[str, Any]]]:
    exps = _synthetic_monthly_expiries(as_of, count=3)
    target_exp = select_target_expiry(
        exps,
        as_of,
        expiry_preference=expiry_preference,
        rollover_dte_days=rollover_dte_days,
    ) or exps[0]
    step = nse_strike_step(spot_entry)
    atm_k = round(spot_entry / step) * step
    otm_k = atm_k + step if option_type == "CE" else max(step, atm_k - step)
    hv_iv = estimate_hv20_iv(daily_df)
    dte = max((target_exp - as_of).days, 1)
    t_years = dte / 365.0
    picked = []
    for role, k_val in (("ATM", atm_k), ("1OTM", otm_k)):
        bs = bs_price_and_greeks(spot_entry, k_val, t_years, hv_iv, option_type)
        picked.append(
            {
                "role": role,
                "strike_price": float(k_val),
                "entry_premium": round(max(0.05, bs.price), 2),
                "oi": None,
                "volume": None,
                "volume_contracts": None,
                "bid_ask_spread_pct": None,
            }
        )
    return target_exp, hv_iv, picked


def _decide_vehicle(
    *,
    verdict: str,
    lot_size: int,
    capital: float,
    one_r_inr: float,
    atm_card: dict[str, Any] | None,
    otm_card: dict[str, Any] | None,
    option_type: OptionType,
    option_lots: int,
) -> tuple[RecommendedVehicle, str]:
    if verdict == "IGNORE_AVOID":
        return "SKIP", "Setup Advisor verdict is IGNORE/AVOID — preserve capital."
    if lot_size <= 1 or atm_card is None:
        return "CASH_EQUITY", "Symbol has no active NSE F&O options — trade CASH equity."

    atm_liq = atm_card["liquidity_grade"]
    otm_liq = otm_card["liquidity_grade"] if otm_card is not None else "ILLIQUID"
    if atm_liq == "ILLIQUID" and otm_liq == "ILLIQUID":
        return "CASH_EQUITY", "Low option liquidity — prefer CASH equity."

    budget_cap = max(capital * 0.10, one_r_inr * 3.0)
    atm_outlay = float(atm_card["total_outlay_inr"])
    if atm_liq != "ILLIQUID" and atm_outlay <= budget_cap:
        return (
            "OPTION_ATM",
            f"ATM {option_type} ({option_lots} lot) fits budget ({atm_liq.lower()} liquidity).",
        )

    if otm_card is not None and otm_liq != "ILLIQUID":
        otm_outlay = float(otm_card["total_outlay_inr"])
        if otm_outlay <= budget_cap and abs(float(otm_card["delta"])) >= 0.35:
            return (
                "OPTION_1OTM",
                f"ATM outlay exceeds budget; 1-OTM {option_type} fits cleanly "
                f"(Δ={otm_card['delta']:.2f}).",
            )

    one_lot_atm = atm_outlay / max(1, option_lots)
    hint = (
        " (consider switching to 1 lot)"
        if (option_lots > 1 and one_lot_atm <= budget_cap)
        else ""
    )
    return (
        "CASH_EQUITY",
        f"Option outlay (₹{atm_outlay:,.0f}) exceeds 10% capital / 3R cap{hint} — prefer CASH.",
    )


async def build_trade_suggester(
    *,
    symbol: str,
    exchange: str = "NSE",
    direction: str = "LONG",
    verdict: str = "WAIT_FOR_CONFIRMATION",
    lot_size: int = 1,
    capital: float = 1_000_000.0,
    one_r_inr: float = 19_230.77,
    spot_entry: float | None = None,
    spot_sl: float | None = None,
    spot_tp1: float | None = None,
    option_lots: int = 2,
    expiry_preference: ExpiryPreference = "auto",
    rollover_dte_days: int = 7,
    runtime: Any = None,
    daily_df: pd.DataFrame | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Build side-by-side CASH Equity vs ATM Option vs 1-OTM Option comparison."""
    clean_sym = symbol.strip().upper()
    as_of = as_of_date or date.today()
    opt_type: OptionType = "PE" if direction.upper() == "SHORT" else "CE"

    # Build CASH Equity baseline comparison card
    cash_card: dict[str, Any] | None = None
    if spot_entry is not None and spot_sl is not None and spot_entry > 0:
        risk_sh = abs(spot_entry - spot_sl)
        eff_tp1 = (
            spot_tp1
            if spot_tp1 is not None
            else (
                spot_entry + 2.0 * risk_sh
                if opt_type == "CE"
                else max(0.05, spot_entry - 2.0 * risk_sh)
            )
        )
        if risk_sh > 0:
            raw_sh = int(math.floor(one_r_inr / risk_sh))
            cap_sh = int(math.floor(capital / spot_entry))
            shares = max(0, min(raw_sh, cap_sh))
            cap_req = round(shares * spot_entry, 2)
            net_risk = round(shares * risk_sh, 2)
            cash_chg = (
                compute_cash_delivery_charges(spot_entry, eff_tp1, shares) if shares > 0 else 0.0
            )
            cash_card = {
                "shares": shares,
                "capital_required_inr": cap_req,
                "entry_price": round(spot_entry, 2),
                "stop_loss": round(spot_sl, 2),
                "target_1": round(eff_tp1, 2),
                "risk_per_share": round(risk_sh, 2),
                "net_1r_risk_inr": net_risk,
                "est_charges_inr": cash_chg,
            }

    if spot_entry is None or spot_sl is None or spot_entry <= 0 or abs(spot_entry - spot_sl) <= 0:
        return {
            "symbol": clean_sym,
            "direction": direction.upper(),
            "option_type": opt_type,
            "price_source": "NONE",
            "snapshot_date": None,
            "expiry_date": None,
            "dte_days": None,
            "rollover_dte_days": rollover_dte_days,
            "expiry_preference": expiry_preference,
            "option_lots": option_lots,
            "recommended_vehicle": "SKIP" if verdict == "IGNORE_AVOID" else "CASH_EQUITY",
            "recommendation_reason": "Spot entry/stop-loss levels unavailable for option pricing.",
            "cash": cash_card,
            "atm_option": None,
            "otm_option": None,
            "stt_sell_pct_used": float(
                _load_cost_segments()
                .get("equity_options", {})
                .get("stt", {})
                .get("sell_pct", 0.0015)
            ),
        }

    eff_tp1 = (
        spot_tp1
        if spot_tp1 is not None
        else (
            spot_entry + 2.0 * abs(spot_entry - spot_sl)
            if opt_type == "CE"
            else max(0.05, spot_entry - 2.0 * abs(spot_entry - spot_sl))
        )
    )

    price_source: PriceSource = "NONE"
    snapshot_date: str | None = None
    target_exp: date | None = None
    dte_days: int | None = None
    atm_card: dict[str, Any] | None = None
    otm_card: dict[str, Any] | None = None

    if lot_size > 1:
        # Tier 1: LIVE_GROWW
        t1 = await _try_tier1_groww_live(
            runtime=runtime,
            symbol=clean_sym,
            exchange=exchange,
            option_type=opt_type,
            spot_entry=spot_entry,
            as_of=as_of,
            expiry_preference=expiry_preference,
            rollover_dte_days=rollover_dte_days,
        )
        raw_picked: list[dict[str, Any]] = []
        forced_iv: float | None = None
        eff_lot = lot_size

        if t1 is not None:
            target_exp, raw_picked = t1
            price_source = "LIVE_GROWW"
            snapshot_date = as_of.isoformat()
            dte_days = max((target_exp - as_of).days, 1)
        else:
            # Tier 2: EOD_BHAVCOPY (latest snapshot, else latest date in options history)
            t2 = _try_tier2_eod_bhavcopy(
                symbol=clean_sym,
                option_type=opt_type,
                spot_entry=spot_entry,
                lot_size=lot_size,
                expiry_preference=expiry_preference,
                rollover_dte_days=rollover_dte_days,
                exchange=exchange,
            )
            if t2 is not None:
                target_exp, snapshot_date, eff_lot, raw_picked = t2
                price_source = "EOD_BHAVCOPY"
                snap_d = date.fromisoformat(snapshot_date)
                dte_days = max((target_exp - snap_d).days, 1)
            else:
                # Tier 3: ESTIMATED_HV_BS
                if daily_df is None:
                    daily_df = read_candles(exchange, "FNO", "1D", clean_sym, tail_rows=60)
                target_exp, forced_iv, raw_picked = _build_tier3_hv_bs(
                    spot_entry=spot_entry,
                    option_type=opt_type,
                    as_of=as_of,
                    expiry_preference=expiry_preference,
                    rollover_dte_days=rollover_dte_days,
                    daily_df=daily_df,
                )
                price_source = "ESTIMATED_HV_BS"
                snapshot_date = as_of.isoformat()
                dte_days = max((target_exp - as_of).days, 1)

        if target_exp is not None and dte_days is not None:
            for item in raw_picked:
                card = _build_option_card(
                    role=item["role"],
                    symbol=clean_sym,
                    expiry=target_exp,
                    dte_days=dte_days,
                    strike=item["strike_price"],
                    option_type=opt_type,
                    lot_size=eff_lot,
                    option_lots=option_lots,
                    entry_premium=item["entry_premium"],
                    spot_entry=spot_entry,
                    spot_sl=spot_sl,
                    spot_tp1=eff_tp1,
                    oi_raw=item["oi"],
                    vol_raw=item["volume"],
                    vol_contracts_raw=item.get("volume_contracts"),
                    bid_ask_spread_pct=item["bid_ask_spread_pct"],
                    price_source=price_source,
                    forced_iv=forced_iv,
                )
                if item["role"] == "ATM":
                    atm_card = card
                else:
                    otm_card = card

    rec_vehicle, rec_reason = _decide_vehicle(
        verdict=verdict,
        lot_size=lot_size,
        capital=capital,
        one_r_inr=one_r_inr,
        atm_card=atm_card,
        otm_card=otm_card,
        option_type=opt_type,
        option_lots=option_lots,
    )
    hist_iv_ctx: dict[str, Any] | None = None
    if atm_card is not None:
        hist_iv_ctx = compute_historical_iv_context(
            clean_sym,
            float(atm_card["iv_pct"]),
            lookback_days=252,
            exchange=exchange,
            daily_df=daily_df,
        )
    stt_rate = float(
        _load_cost_segments().get("equity_options", {}).get("stt", {}).get("sell_pct", 0.0015)
    )
    return {
        "symbol": clean_sym,
        "direction": direction.upper(),
        "option_type": opt_type,
        "price_source": price_source,
        "snapshot_date": snapshot_date,
        "expiry_date": target_exp.isoformat() if target_exp is not None else None,
        "dte_days": dte_days,
        "rollover_dte_days": rollover_dte_days,
        "expiry_preference": expiry_preference,
        "option_lots": option_lots,
        "recommended_vehicle": rec_vehicle,
        "recommendation_reason": rec_reason,
        "cash": cash_card,
        "atm_option": atm_card,
        "otm_option": otm_card,
        "historical_iv_context": hist_iv_ctx,
        "stt_sell_pct_used": stt_rate,
    }
