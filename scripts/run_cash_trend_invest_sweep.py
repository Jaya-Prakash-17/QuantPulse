"""Full-History (2015-2026) NSE Cash Equity Long-Only Trend-Following Matrix Sweep.

Evaluates 10 LONG-only Cash Delivery profiles across 3 capital tiers
(`5L`, `10L`, `1Cr` = 30 scenarios total) over all active non-index,
non-quarantined symbols in `NSE/CASH/1D` (2015-01-01..2026-12-28) using the
April 1, 2026 Indian Cash Delivery cost schedule (0.10% buy & sell STT,
Rs 15.93 DP charge per sell, NSE txn, SEBI, stamp duty, GST).

Outputs (gitignored under ``data/exports/cash_trend_invest_2015_2026/``):
- ``scenarios/<01..30>_<5L|10L|1Cr>_<strategy>_<style>_<param_slug>_LONG.xlsx``
- ``CASH_TREND_INVEST_LEADERBOARD.xlsx``
- ``leaderboard.csv``
- ``CASH_TREND_INVEST_SUMMARY.md``
"""

from __future__ import annotations

import csv
import gc
import heapq
import math
import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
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

from backend.app.backtest.engine import BacktestEngine, _prepare_closed_htf  # noqa: E402
from backend.app.indicators.technical import atr  # noqa: E402
from backend.app.risk.matrix import RiskCapitalMode  # noqa: E402
from backend.app.storage.parquet_store import clear_parquet_cache, read_candles  # noqa: E402
from backend.app.strategy.regime_gate import (  # noqa: E402
    RegimeArrays,
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import SahilParams, StyleProfile  # noqa: E402
from backend.data.corporate_actions import INDEX_YFINANCE_MAP  # noqa: E402

OUT_DIR = REPO_ROOT / "data" / "exports" / "cash_trend_invest_2015_2026"
SCENARIOS_DIR = OUT_DIR / "scenarios"
OUT_LEADERBOARD_XLSX = OUT_DIR / "CASH_TREND_INVEST_LEADERBOARD.xlsx"
OUT_LEADERBOARD_CSV = OUT_DIR / "leaderboard.csv"
OUT_SUMMARY_MD = OUT_DIR / "CASH_TREND_INVEST_SUMMARY.md"

START_DATE = date(2015, 1, 1)
END_DATE = date(2026, 12, 28)
MAX_WORKERS = 2
CHUNK_SIZE = 160

CAPITAL_TIERS: tuple[tuple[str, float], ...] = (
    ("5L", 500_000.0),
    ("10L", 1_000_000.0),
    ("1Cr", 10_000_000.0),
)

_NON_TRADEABLE_INDICES: frozenset[str] = frozenset(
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
class ProfileDef:
    profile_idx: int
    strategy_key: str
    style_profile: str
    param_slug: str
    sahil_params: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class ScenarioMeta:
    idx: int
    profile_idx: int
    cap_label: str
    initial_capital: float
    strategy_key: str
    style_profile: str
    param_slug: str

    @property
    def file_stem(self) -> str:
        return (
            f"{self.idx:02d}_{self.cap_label}_{self.strategy_key}"
            f"_{self.style_profile}_{self.param_slug}_LONG"
        )


def build_profiles() -> list[ProfileDef]:
    """Exact 10 LONG-only Cash Trend-Following & GFS benchmark profiles."""
    base: dict[str, Any] = {
        "sl_mode": "daily_swing_low",
        "swing_lookback": 5,
        "sl_buffer_atr": 0.25,
        "candle_confirm_mode": "high_break_stop",
        "block_opposing_divergence": True,
        "use_ranked_patterns": True,
        "adx_min": 25.0,
        "adx_max": 75.0,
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
    raw: list[tuple[str, str, str, dict[str, Any] | None]] = [
        # A. master_mtf_custom -- trend_invest (1M/1W/1D, 6 profiles)
        (
            "master_mtf_custom",
            "trend_invest",
            "ti_sl3_t1_exp",
            {
                **base,
                "min_sl_pct": 3.0,
                "max_sl_pct": 8.0,
                "candle_tier_filter": "TIER_1",
                "regime_gate_enabled": True,
                "regime_gate_mode": "ema_20_50_200",
                "runner_trail_mode": "daily_swing_low",
                "lot1_rr": 2.0,
            },
        ),
        (
            "master_mtf_custom",
            "trend_invest",
            "ti_sl4_t12_exp",
            {
                **base,
                "min_sl_pct": 4.0,
                "max_sl_pct": 10.0,
                "candle_tier_filter": "TIER_1_2",
                "regime_gate_enabled": True,
                "regime_gate_mode": "ema_20_50_200",
                "runner_trail_mode": "daily_swing_low",
                "lot1_rr": 2.0,
            },
        ),
        (
            "master_mtf_custom",
            "trend_invest",
            "ti_sl3_t1_ema50200_atrtrail",
            {
                **base,
                "min_sl_pct": 3.0,
                "max_sl_pct": 8.0,
                "candle_tier_filter": "TIER_1",
                "regime_gate_enabled": True,
                "regime_gate_mode": "ema_50_200",
                "runner_trail_mode": "atr_pivot",
                "lot1_rr": 2.0,
            },
        ),
        (
            "master_mtf_custom",
            "trend_invest",
            "ti_wide_sl5_12_atrtrail",
            {
                **base,
                "min_sl_pct": 5.0,
                "max_sl_pct": 12.0,
                "candle_tier_filter": "TIER_1_2",
                "regime_gate_enabled": True,
                "regime_gate_mode": "ema_50_200",
                "runner_trail_mode": "atr_pivot",
                "lot1_rr": 2.5,
            },
        ),
        (
            "master_mtf_custom",
            "trend_invest",
            "ti_sl4_t1_rr3_runner",
            {
                **base,
                "min_sl_pct": 4.0,
                "max_sl_pct": 10.0,
                "candle_tier_filter": "TIER_1",
                "regime_gate_enabled": True,
                "regime_gate_mode": "ema_50_200",
                "runner_trail_mode": "atr_pivot",
                "lot1_rr": 3.0,
            },
        ),
        (
            "master_mtf_custom",
            "trend_invest",
            "ti_sl4_t12_noregime",
            {
                **base,
                "min_sl_pct": 4.0,
                "max_sl_pct": 10.0,
                "candle_tier_filter": "TIER_1_2",
                "regime_gate_enabled": False,
                "regime_gate_mode": "off",
                "runner_trail_mode": "daily_swing_low",
                "lot1_rr": 2.0,
            },
        ),
        # B. sahil_5param -- trend_invest (1M/1W/1D, 2 profiles)
        ("sahil_5param", "trend_invest", "v21_strict_default", None),
        (
            "sahil_5param",
            "trend_invest",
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
        # C. Cash MTF Benchmark Reference -- positional 1D (2 profiles)
        ("gfs_standard", "positional", "gfs_default_sl3_ema50200", dict(gfs_base)),
        ("gfs_advance", "positional", "gfs_default_sl3_ema50200", dict(gfs_base)),
    ]
    return [ProfileDef(i, sk, st, slug, params) for i, (sk, st, slug, params) in enumerate(raw)]


def build_30_scenarios(profiles: list[ProfileDef]) -> list[ScenarioMeta]:
    out: list[ScenarioMeta] = []
    idx = 0
    for prof in profiles:
        for cap_label, cap_val in CAPITAL_TIERS:
            idx += 1
            out.append(
                ScenarioMeta(
                    idx=idx,
                    profile_idx=prof.profile_idx,
                    cap_label=cap_label,
                    initial_capital=cap_val,
                    strategy_key=prof.strategy_key,
                    style_profile=prof.style_profile,
                    param_slug=prof.param_slug,
                )
            )
    assert len(out) == 30, f"Expected 30 scenarios, got {len(out)}"
    return out


# ---- Worker process globals (initialized once per spawned process) ----
_W_ENGINE: BacktestEngine | None = None
_W_NIFTY_REG: RegimeArrays | None = None
_W_PROFILES: list[ProfileDef] = []
_W_PARAMS: list[SahilParams] = []
_W_FNO_HEALTHY: set[str] = set()


def _init_worker(fno_healthy_list: list[str]) -> None:
    global _W_ENGINE, _W_NIFTY_REG, _W_PROFILES, _W_PARAMS, _W_FNO_HEALTHY
    _W_ENGINE = BacktestEngine()
    _W_NIFTY_REG = precompute_regime_arrays(load_nifty_daily_regime_df("NSE"))
    _W_PROFILES = build_profiles()
    _W_PARAMS = [
        SahilParams(**p.sahil_params) if p.sahil_params is not None else SahilParams()
        for p in _W_PROFILES
    ]
    _W_FNO_HEALTHY = set(fno_healthy_list)


def _symbol_has_gt45_gap(df_1d: pd.DataFrame) -> bool:
    if len(df_1d) < 2:
        return False
    op = df_1d["open"].to_numpy(dtype=np.float64)
    cl = df_1d["close"].to_numpy(dtype=np.float64)
    prev_c = cl[:-1]
    mask = prev_c > 0.0
    if not np.any(mask):
        return False
    gaps = np.abs(op[1:][mask] - prev_c[mask]) / prev_c[mask]
    return bool(np.any(gaps > 0.45))


def _process_symbol_chunk(symbols: list[str]) -> dict[str, Any]:
    """Run all 10 profiles x 3 capital tiers on a chunk of Cash equities.

    Reads 1D/1W/1M Parquet once per symbol and precomputes signals once per
    (symbol, profile), then executes full independent BacktestEngine.run()
    sizing & statutory cost accounting for 5L, 10L, and 1Cr.
    """
    global _W_ENGINE, _W_NIFTY_REG, _W_PROFILES, _W_PARAMS
    if _W_ENGINE is None:
        _init_worker(list(_W_FNO_HEALTHY))
    assert _W_ENGINE is not None and _W_NIFTY_REG is not None

    eng = _W_ENGINE
    nifty_reg = _W_NIFTY_REG

    # Key: (profile_idx, cap_label) -> list of trade dicts / blocked / min_dt / max_dt
    trades_out: dict[tuple[int, str], list[dict[str, Any]]] = {
        (p.profile_idx, cap_lbl): []
        for p in _W_PROFILES
        for cap_lbl, _ in CAPITAL_TIERS
    }
    blocked_out: dict[tuple[int, str], int] = {
        (p.profile_idx, cap_lbl): 0
        for p in _W_PROFILES
        for cap_lbl, _ in CAPITAL_TIERS
    }
    min_dt_out: dict[int, str | None] = {p.profile_idx: None for p in _W_PROFILES}
    max_dt_out: dict[int, str | None] = {p.profile_idx: None for p in _W_PROFILES}
    split_flag_syms: list[str] = []
    sym_errors = 0

    for sym in symbols:
        d_df = read_candles("NSE", "CASH", "1D", sym)
        if d_df.empty or len(d_df) < 31:
            continue
        w_df = read_candles("NSE", "CASH", "1W", sym)
        mo_df = read_candles("NSE", "CASH", "1M", sym)
        if w_df.empty or mo_df.empty:
            continue

        has_split_gap = _symbol_has_gt45_gap(d_df)
        if has_split_gap:
            split_flag_syms.append(sym)
        is_fno_220 = sym in _W_FNO_HEALTHY

        # Prepare closed frames & ATR once per symbol
        e_cl, e_ns = _prepare_closed_htf(d_df)
        w_cl, w_ns = _prepare_closed_htf(w_df)
        mo_cl, mo_ns = _prepare_closed_htf(mo_df)
        if len(e_cl) < 31:
            continue
        atr5 = atr(e_cl, 5)
        atr14 = atr(e_cl, 14)
        close_ts = pd.to_datetime(e_cl["bar_close_time"], utc=True).tolist()
        ti_mo = (
            np.searchsorted(mo_ns, e_ns, side="right") - 1
            if len(mo_ns)
            else np.full(len(e_cl), -1, dtype=np.int64)
        )
        mi_w = (
            np.searchsorted(w_ns, e_ns, side="right") - 1
            if len(w_ns)
            else np.full(len(e_cl), -1, dtype=np.int64)
        )
        e_len = len(e_cl)

        for prof, params in zip(_W_PROFILES, _W_PARAMS, strict=True):
            style = StyleProfile(prof.style_profile)
            is_gfs = prof.strategy_key in ("gfs_standard", "gfs_advance")
            if is_gfs:
                t_df_use, m_df_use = d_df, d_df
                t_cl_use, m_cl_use = e_cl, e_cl
                ti_use = np.arange(e_len, dtype=np.int64)
                mi_use = ti_use
            else:
                t_df_use, m_df_use = mo_df, w_df
                t_cl_use, m_cl_use = mo_cl, w_cl
                ti_use, mi_use = ti_mo, mi_w

            try:
                sig_cache = eng._build_fast_signal_cache(
                    strategy_key=prof.strategy_key,
                    style=style,
                    trend_closed=t_cl_use,
                    mom_closed=m_cl_use,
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
                    sig, _ = eng._eval_fast_bar(
                        symbol=sym,
                        segment="CASH",
                        strategy_key=prof.strategy_key,
                        style=style,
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
            except Exception:
                sym_errors += 1
                continue

            for cap_lbl, cap_val in CAPITAL_TIERS:
                try:
                    rep = eng.run(
                        symbol=sym,
                        segment="CASH",
                        exchange="NSE",
                        strategy_key=prof.strategy_key,
                        style=style,
                        trend_df=t_df_use,
                        momentum_df=m_df_use,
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
                        monthly_df=mo_df,
                        risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                        nifty_regime_arrays=nifty_reg,
                    )
                except Exception:
                    sym_errors += 1
                    continue

                key = (prof.profile_idx, cap_lbl)
                diag = rep.overview["diagnostic"]
                blocked_out[key] += int(diag.get("blocked_by_capital_sizing", 0))
                if cap_lbl == "1Cr":
                    sd = str(rep.properties.get("start_date") or "")
                    ed = str(rep.properties.get("end_date") or "")
                    pid = prof.profile_idx
                    if sd and (min_dt_out[pid] is None or sd < str(min_dt_out[pid])):
                        min_dt_out[pid] = sd
                    if ed and (max_dt_out[pid] is None or ed > str(max_dt_out[pid])):
                        max_dt_out[pid] = ed

                bucket = trades_out[key]
                for tr in rep.list_of_trades:
                    e_iso = tr.entry_time_utc[:10]
                    x_iso = tr.exit_time_utc[:10]
                    hold_days = max(
                        0, (date.fromisoformat(x_iso) - date.fromisoformat(e_iso)).days
                    )
                    acct_diff = round(abs((tr.gross_pnl - tr.total_charges) - tr.net_pnl), 4)
                    bucket.append(
                        {
                            "trade_id": tr.trade_id,
                            "symbol": tr.symbol,
                            "direction": tr.direction,
                            "entry_date": e_iso,
                            "exit_date": x_iso,
                            "hold_days": hold_days,
                            "entry_price": round(tr.entry_price, 4),
                            "exit_price": round(tr.lot2_exit_price, 4),
                            "qty": tr.total_qty,
                            "gross_pnl": round(tr.gross_pnl, 2),
                            "charges": round(tr.total_charges, 2),
                            "net_pnl": round(tr.net_pnl, 2),
                            "r_multiple": round(tr.realized_r, 4),
                            "exit_reason": tr.exit_reason,
                            "has_unadj_split_sym": has_split_gap,
                            "is_fno_220": is_fno_220,
                            "acct_diff": acct_diff,
                            "entry_time_utc": tr.entry_time_utc,
                            "exit_time_utc": tr.exit_time_utc,
                        }
                    )

        del d_df, w_df, mo_df, e_cl, w_cl, mo_cl, atr5, atr14

    clear_parquet_cache()
    gc.collect()
    return {
        "trades": trades_out,
        "blocked": blocked_out,
        "min_dt": min_dt_out,
        "max_dt": max_dt_out,
        "split_flag_syms": split_flag_syms,
        "sym_errors": sym_errors,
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
        key=lambda t: (str(t["exit_time_utc"]), str(t["symbol"]), int(t["trade_id"])),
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
                "direction": str(tr["direction"]),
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
        key=lambda t: (str(t["entry_time_utc"]), str(t["symbol"]), int(t["trade_id"])),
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
            "p_value_1s": None,
            "wr_z_score": None,
            "n_req_80pwr": None,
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

    desc_nets = sorted(nets, reverse=True)
    ex_top1_pf = _compute_pf(desc_nets[1:]) if len(desc_nets) > 1 else None
    ex_top3_pf = _compute_pf(desc_nets[3:]) if len(desc_nets) > 3 else None

    _, final_eq, max_dd_pct = _compute_equity_curve(trades, initial_capital)
    if years > 0.0 and final_eq > 0.0:
        cagr_pct = round(((final_eq / initial_capital) ** (1.0 / years) - 1.0) * 100.0, 2)
    elif final_eq <= 0.0:
        cagr_pct = -100.0
    else:
        cagr_pct = 0.0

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
    sc: ScenarioMeta,
    row_summary: dict[str, Any],
    trades: list[dict[str, Any]],
    regime_rows: list[dict[str, Any]],
    cap5_curve: list[dict[str, Any]],
    cap10_curve: list[dict[str, Any]],
    active_count: int,
) -> None:
    wb = Workbook()

    # 1. Summary
    ws_sum = wb.active
    ws_sum.title = "Summary"
    ws_sum.append(["Metric / Field", "Value"])
    _style_header(ws_sum, 1)
    kv_rows: list[tuple[str, Any]] = [
        ("Scenario #", sc.idx),
        ("Scenario Stem", sc.file_stem),
        ("Capital Tier", sc.cap_label),
        ("Initial Capital (INR)", sc.initial_capital),
        ("Strategy Key", sc.strategy_key),
        ("Style Profile", sc.style_profile),
        ("Param Slug", sc.param_slug),
        ("Segment / Direction", "CASH / LONG"),
        ("Active Equity Symbols", active_count),
        ("Data Start Date", row_summary["data_start_date"]),
        ("Data End Date", row_summary["data_end_date"]),
        ("Span Years", row_summary["span_years"]),
        ("Cost Schedule", "2026-04-01 Cash Delivery (0.10% Buy/Sell STT, Rs 15.93 DP/sell)"),
        ("Risk Mode", "DEDICATED_RISK"),
        ("Closed Trades (N)", row_summary["n"]),
        ("Win Rate %", row_summary["wr_pct"]),
        ("Profit Factor (All)", row_summary["pf"]),
        ("Avg R", row_summary["avg_r"]),
        ("Avg Hold Days", row_summary["avg_hold_days"]),
        ("Gross P&L (INR)", row_summary["gross_pnl"]),
        ("Total Charges (INR)", row_summary["charges"]),
        ("Charges % of |Gross|", row_summary["charges_pct_of_gross"]),
        ("Net P&L (INR)", row_summary["net_pnl"]),
        ("CAGR % (Uncapped)", row_summary["cagr_pct"]),
        ("Cap-5 N / PF / Net / CAGR% / MaxDD%", (
            f"{row_summary['cap5_n']} / {row_summary['cap5_pf']} / "
            f"{row_summary['cap5_net_pnl']} / {row_summary['cap5_cagr_pct']}% / "
            f"-{row_summary['cap5_max_dd_pct']}%"
        )),
        ("Cap-10 N / PF / Net / CAGR% / MaxDD%", (
            f"{row_summary['cap10_n']} / {row_summary['cap10_pf']} / "
            f"{row_summary['cap10_net_pnl']} / {row_summary['cap10_cagr_pct']}% / "
            f"-{row_summary['cap10_max_dd_pct']}%"
        )),
        ("Clean Split-Free Subset N / PF / Cap10 PF", (
            f"{row_summary['clean_n']} / {row_summary['clean_pf']} / "
            f"{row_summary['clean_cap10_pf']}"
        )),
        ("Healed F&O-220 Subset N / PF / Cap10 PF", (
            f"{row_summary['fno220_n']} / {row_summary['fno220_pf']} / "
            f"{row_summary['fno220_cap10_pf']}"
        )),
        ("One-Sided t-test p-value", row_summary["p_value_1s"]),
        ("Binomial WR z-score", row_summary["wr_z_score"]),
        ("80%-Power N_req", row_summary["n_req_80pwr"]),
        ("Ex-Top-1 PF", row_summary["ex_top1_pf"]),
        ("Ex-Top-3 PF", row_summary["ex_top3_pf"]),
        ("Blocked by Capital Sizing", row_summary["blocked_by_capital_sizing"]),
        ("Max Accounting Diff |Gross-Chg-Net|", row_summary["max_acct_diff"]),
        (
            "Survivorship Bias Disclosure",
            "Replays current active NSE/CASH/1D equity universe; delisted stocks excluded. "
            "735 non-F&O Cash symbols contain >45% unadjusted split/bonus gaps "
            "(see Clean Split-Free & F&O-220 subsets).",
        ),
    ]
    for k, v in kv_rows:
        ws_sum.append([k, v])
    _autosize_columns(ws_sum, 56)

    # 2. Trade_Log
    ws_tr = wb.create_sheet("Trade_Log")
    tr_cols = [
        "symbol",
        "direction",
        "entry_date",
        "exit_date",
        "hold_days",
        "entry_price",
        "exit_price",
        "qty",
        "gross_pnl",
        "charges",
        "net_pnl",
        "r_multiple",
        "exit_reason",
        "has_unadj_split_sym",
        "is_fno_220",
        "acct_diff",
        "entry_time_utc",
        "exit_time_utc",
    ]
    ws_tr.append(tr_cols)
    _style_header(ws_tr, 1)
    for t in trades:
        ws_tr.append([t[c] for c in tr_cols])
    ws_tr.freeze_panes = "A2"
    _autosize_columns(ws_tr, 24)

    # 3. Regime_Breakdown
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
    _autosize_columns(ws_reg, 24)

    # 4. Cap5_Equity_Curve & 5. Cap10_Equity_Curve
    eq_cols = [
        "trade_num",
        "exit_date",
        "symbol",
        "direction",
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


def _write_master_outputs(
    rows: list[dict[str, Any]],
    universe_info: dict[str, Any],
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
        "strategy_key",
        "style_profile",
        "param_slug",
        "n",
        "wr_pct",
        "pf",
        "avg_r",
        "avg_hold_days",
        "net_pnl",
        "cagr_pct",
        "charges",
        "charges_pct_of_gross",
        "cap5_n",
        "cap5_pf",
        "cap5_net_pnl",
        "cap5_cagr_pct",
        "cap5_max_dd_pct",
        "cap10_n",
        "cap10_pf",
        "cap10_net_pnl",
        "cap10_cagr_pct",
        "cap10_max_dd_pct",
        "n_2015_2019",
        "pf_2015_2019",
        "n_2020_2023",
        "pf_2020_2023",
        "n_2024_2026",
        "pf_2024_2026",
        "p_value_1s",
        "wr_z_score",
        "n_req_80pwr",
        "ex_top1_pf",
        "ex_top3_pf",
        "blocked_by_capital_sizing",
        "max_acct_diff",
    ]
    ws_lb.append(lb_cols)
    _style_header(ws_lb, 1)
    ranked = sorted(
        rows,
        key=lambda r: (
            -(float(r["cap10_pf"]) if r["cap10_pf"] is not None and r["cap10_n"] >= 25 else -1.0),
            -(float(r["pf"]) if r["pf"] is not None else -1.0),
            -float(r["net_pnl"]),
        ),
    )
    for r in ranked:
        ws_lb.append([r[c] for c in lb_cols])
    ws_lb.freeze_panes = "A2"
    _autosize_columns(ws_lb, 24)

    # Regime Matrix sheet
    ws_rm = wb.create_sheet("Regime_Matrix")
    rm_cols = [
        "idx",
        "cap_label",
        "strategy_key",
        "style_profile",
        "param_slug",
        "n_2015_2019",
        "pf_2015_2019",
        "n_2020_2023",
        "pf_2020_2023",
        "n_2024_2026",
        "pf_2024_2026",
        "cap5_pf",
        "cap10_pf",
        "p_value_1s",
    ]
    ws_rm.append(rm_cols)
    _style_header(ws_rm, 1)
    for r in ranked:
        ws_rm.append([r[c] for c in rm_cols])
    ws_rm.freeze_panes = "A2"
    _autosize_columns(ws_rm, 24)

    # Capital Scaling sheet
    ws_cs = wb.create_sheet("Capital_Scaling_5L_10L_1Cr")
    cs_cols = [
        "strategy_key",
        "param_slug",
        "cap_label",
        "n",
        "blocked_by_capital_sizing",
        "charges_pct_of_gross",
        "pf",
        "cagr_pct",
        "cap5_pf",
        "cap5_cagr_pct",
        "cap5_max_dd_pct",
        "cap10_pf",
        "cap10_cagr_pct",
        "cap10_max_dd_pct",
    ]
    ws_cs.append(cs_cols)
    _style_header(ws_cs, 1)
    for r in rows:
        ws_cs.append([r[c] for c in cs_cols])
    ws_cs.freeze_panes = "A2"
    _autosize_columns(ws_cs, 24)

    # Clean vs All vs F&O-220 Universe diagnostic sheet
    ws_cl = wb.create_sheet("Clean_vs_All_Universe")
    cl_cols = [
        "idx",
        "cap_label",
        "strategy_key",
        "param_slug",
        "n",
        "pf",
        "cap10_pf",
        "cap10_max_dd_pct",
        "clean_n",
        "clean_pf",
        "clean_cap10_pf",
        "clean_cap10_max_dd_pct",
        "fno220_n",
        "fno220_pf",
        "fno220_cap10_pf",
        "fno220_cap10_max_dd_pct",
    ]
    ws_cl.append(cl_cols)
    _style_header(ws_cl, 1)
    for r in ranked:
        ws_cl.append([r[c] for c in cl_cols])
    ws_cl.freeze_panes = "A2"
    _autosize_columns(ws_cl, 24)

    # Methodology Notes
    ws_n = wb.create_sheet("Methodology_Notes")
    ws_n.append(["Topic", "Detail"])
    _style_header(ws_n, 1)
    notes = [
        ("Survivorship Bias", "Replays active NSE/CASH/1D symbols; delisted equities omitted."),
        ("Total Parquet Files", universe_info["total_files"]),
        ("Active Equity Universe", universe_info["active_count"]),
        ("Skipped Indices", ", ".join(universe_info["skipped_indices"]) or "None"),
        ("Skipped Quarantined", ", ".join(universe_info["skipped_quarantined"]) or "None"),
        ("Symbols w/ >45% Split Gaps", universe_info["split_flag_count"]),
        ("Runtime (sec)", round(total_sec, 1)),
    ]
    for k, v in notes:
        ws_n.append([k, v])
    _autosize_columns(ws_n, 64)

    wb.save(OUT_LEADERBOARD_XLSX)

    # Markdown Summary
    lines = [
        "# QuantPulse Full-History (`2015-2026`) Cash-Segment LONG-Only Trend-Following Matrix",
        "",
        f"- **Generated (UTC):** `{datetime.now(UTC).isoformat()}` "
        f"| **Runtime:** `{total_sec:.1f}s`",
        "- **Cost Schedule:** April 1, 2026 NSE Cash Delivery (`0.10%` buy & sell STT, "
        "`Rs 15.93` DP charge/sell incl. GST, NSE txn, SEBI, stamp duty, GST)",
        "- **Capital Mode:** `DEDICATED_RISK` across `5L` (`Rs 5,00,000`), "
        "`10L` (`Rs 10,00,000`), and `1Cr` (`Rs 1,00,00,000`), `lot_size=1`, "
        "no F&O rollover",
        f"- **Universe Audit:** `{universe_info['total_files']}` Parquet files | "
        f"**`{universe_info['active_count']}`** active non-index equity symbols | "
        f"Skipped indices (`{len(universe_info['skipped_indices'])}`): "
        f"`{', '.join(universe_info['skipped_indices'])}` | "
        f"Skipped quarantined (`{len(universe_info['skipped_quarantined'])}`): "
        f"`{', '.join(universe_info['skipped_quarantined'])}` | "
        f"Symbols flagged w/ `>45%` unadjusted gap: **`{universe_info['split_flag_count']}`**",
        "",
        "> **Survivorship-Bias & Data-Quality Disclosure:** Replays today's active "
        "`NSE/CASH/1D` universe (delisted equities omitted). Only ~`187` F&O stocks have "
        "`2015-2019` history; broader Cash stocks start `2020-01-01+`, and "
        f"`{universe_info['split_flag_count']}` symbols (incl. `CASH/1D/PATANJALI` pre-IBC) "
        "carry unadjusted `>45%` split/bonus gaps. Always cross-check the **Clean Split-Free** "
        "and **Healed F&O-220** diagnostic columns below before acting on raw Cash stats.",
        "",
        "## Full 30-Scenario Leaderboard (Ranked by `Cap-10` PF for `N >= 25`)",
        "",
        (
            "| # | Cap | Strategy | Style | Param Slug | N | WR% | PF | AvgR | HoldD "
            "| Net PnL (INR) | CAGR% | Chg%Gr | Cap5 PF / DD | Cap10 N / PF / CAGR / DD "
            "| `15-19` PF(N) | `20-23` PF(N) | `24-26` PF(N) | p-val | ExT1 | ExT3 "
            "| Blkd | Diff |"
        ),
        (
            "| :---: | :---: | :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: "
            "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: "
            "| :---: | :---: | :---: |"
        ),
    ]
    for r in ranked:
        c5_str = f"{_fmt_pf(r['cap5_pf'])} / -{r['cap5_max_dd_pct']:.1f}%"
        c10_str = (
            f"{r['cap10_n']} / {_fmt_pf(r['cap10_pf'])} / "
            f"{r['cap10_cagr_pct']:.1f}% / -{r['cap10_max_dd_pct']:.1f}%"
        )
        lines.append(
            f"| {r['idx']:02d} | `{r['cap_label']}` | `{r['strategy_key']}` "
            f"| `{r['style_profile']}` | `{r['param_slug']}` | {r['n']} "
            f"| {r['wr_pct']:.1f}% | {_fmt_pf(r['pf'])} | {r['avg_r']:.3f} "
            f"| {r['avg_hold_days']:.1f} | {r['net_pnl']:+,.0f} | {r['cagr_pct']:.2f}% "
            f"| {_fmt_pct(r['charges_pct_of_gross'])} | {c5_str} | {c10_str} "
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
            "## Capital-Scaling Friction (`5L` vs `10L` vs `1Cr`)",
            "",
            "| Strategy | Param Slug | Cap | N | Blocked | Chg%Gross | PF | CAGR% "
            "| Cap-5 PF / CAGR | Cap-10 PF / CAGR |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
    )
    for r in rows:
        lines.append(
            f"| `{r['strategy_key']}` | `{r['param_slug']}` | `{r['cap_label']}` "
            f"| {r['n']} | {r['blocked_by_capital_sizing']} "
            f"| {_fmt_pct(r['charges_pct_of_gross'])} | {_fmt_pf(r['pf'])} "
            f"| {r['cagr_pct']:.2f}% "
            f"| {_fmt_pf(r['cap5_pf'])} / {r['cap5_cagr_pct']:.2f}% "
            f"| {_fmt_pf(r['cap10_pf'])} / {r['cap10_cagr_pct']:.2f}% |"
        )

    lines.extend(
        [
            "",
            "## Clean Split-Free & Healed F&O-220 Subset Sanity Check (`1Cr` Tier Only)",
            "",
            "| Strategy | Param Slug | All N / PF / C10 PF | Clean Split-Free N / PF / C10 PF "
            "| Healed F&O-220 N / PF / C10 PF |",
            "| :--- | :--- | :---: | :---: | :---: |",
        ]
    )
    for r in rows:
        if r["cap_label"] != "1Cr":
            continue
        lines.append(
            f"| `{r['strategy_key']}` | `{r['param_slug']}` "
            f"| {r['n']} / {_fmt_pf(r['pf'])} / {_fmt_pf(r['cap10_pf'])} "
            f"| {r['clean_n']} / {_fmt_pf(r['clean_pf'])} / {_fmt_pf(r['clean_cap10_pf'])} "
            f"| {r['fno220_n']} / {_fmt_pf(r['fno220_pf'])} / {_fmt_pf(r['fno220_cap10_pf'])} |"
        )

    OUT_SUMMARY_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _discover_cash_universe() -> tuple[list[str], dict[str, Any], list[str]]:
    cash_dir = REPO_ROOT / "data" / "parquet" / "NSE" / "CASH" / "1D"
    files = sorted(cash_dir.glob("*.parquet"))
    conn = sqlite3.connect(REPO_ROOT / "data" / "quantpulse.db")
    health = {
        str(r[0]).upper(): str(r[1]).upper()
        for r in conn.execute("SELECT symbol, status FROM symbol_health").fetchall()
    }
    conn.close()

    active_syms: list[str] = []
    skipped_indices: list[str] = []
    skipped_quarantined: list[str] = []
    for f in files:
        sym = f.stem.upper()
        if sym in _NON_TRADEABLE_INDICES:
            skipped_indices.append(sym)
            continue
        if health.get(sym) == "QUARANTINED":
            skipped_quarantined.append(sym)
            continue
        active_syms.append(sym)

    fno_healthy = sorted(
        s for s, st in health.items() if st == "HEALTHY" and s not in _NON_TRADEABLE_INDICES
    )
    info: dict[str, Any] = {
        "total_files": len(files),
        "active_count": len(active_syms),
        "skipped_indices": skipped_indices,
        "skipped_quarantined": skipped_quarantined,
        "split_flag_count": 0,
    }
    return active_syms, info, fno_healthy


def main() -> None:
    t_all = time.perf_counter()
    SCENARIOS_DIR.mkdir(parents=True, exist_ok=True)

    active_syms, universe_info, fno_healthy = _discover_cash_universe()
    profiles = build_profiles()
    scenarios = build_30_scenarios(profiles)
    chunks = [
        active_syms[i : i + CHUNK_SIZE] for i in range(0, len(active_syms), CHUNK_SIZE)
    ]

    print(
        f"Starting 30-scenario Cash trend-following sweep | active={len(active_syms)} "
        f"| skipped_idx={len(universe_info['skipped_indices'])} "
        f"| chunks={len(chunks)} | workers={MAX_WORKERS}",
        flush=True,
    )

    all_trades: dict[tuple[int, str], list[dict[str, Any]]] = {
        (p.profile_idx, cap_lbl): []
        for p in profiles
        for cap_lbl, _ in CAPITAL_TIERS
    }
    all_blocked: dict[tuple[int, str], int] = {
        (p.profile_idx, cap_lbl): 0
        for p in profiles
        for cap_lbl, _ in CAPITAL_TIERS
    }
    min_dt_global: dict[int, str | None] = {p.profile_idx: None for p in profiles}
    max_dt_global: dict[int, str | None] = {p.profile_idx: None for p in profiles}
    split_flag_set: set[str] = set()
    total_errors = 0

    def _merge_chunk(res: dict[str, Any]) -> None:
        nonlocal total_errors
        total_errors += int(res["sym_errors"])
        split_flag_set.update(res["split_flag_syms"])
        for k, tr_list in res["trades"].items():
            if tr_list:
                all_trades[k].extend(tr_list)
        for k, blk in res["blocked"].items():
            all_blocked[k] += int(blk)
        for pid, sd in res["min_dt"].items():
            if sd and (min_dt_global[pid] is None or sd < str(min_dt_global[pid])):
                min_dt_global[pid] = sd
        for pid, ed in res["max_dt"].items():
            if ed and (max_dt_global[pid] is None or ed > str(max_dt_global[pid])):
                max_dt_global[pid] = ed

    done_chunks = 0
    try:
        with ProcessPoolExecutor(
            max_workers=MAX_WORKERS,
            initializer=_init_worker,
            initargs=(fno_healthy,),
        ) as pool:
            for res in pool.map(_process_symbol_chunk, chunks):
                _merge_chunk(res)
                done_chunks += 1
                elapsed = time.perf_counter() - t_all
                print(
                    f"  [chunk {done_chunks:02d}/{len(chunks)}] {elapsed:6.1f}s elapsed "
                    f"| split_syms={len(split_flag_set)} | errs={total_errors}",
                    flush=True,
                )
                gc.collect()
    except (BrokenProcessPool, OSError, PermissionError) as exc:
        print(f"  [WARN] Pool fallback to sequential: {exc}", flush=True)
        _init_worker(fno_healthy)
        for ch in chunks[done_chunks:]:
            _merge_chunk(_process_symbol_chunk(ch))
            done_chunks += 1
            gc.collect()

    universe_info["split_flag_count"] = len(split_flag_set)
    print(
        f"Simulation finished in {time.perf_counter() - t_all:.1f}s | "
        f"Writing 30 Excel workbooks + master summaries...",
        flush=True,
    )

    leaderboard_rows: list[dict[str, Any]] = []
    for sc in scenarios:
        key = (sc.profile_idx, sc.cap_label)
        trades = all_trades[key]
        trades.sort(
            key=lambda t: (str(t["entry_time_utc"]), str(t["symbol"]), int(t["trade_id"]))
        )
        d_start = min_dt_global[sc.profile_idx] or START_DATE.isoformat()
        d_end = max_dt_global[sc.profile_idx] or END_DATE.isoformat()
        span_days = max(1, (date.fromisoformat(d_end) - date.fromisoformat(d_start)).days)
        span_years = round(span_days / 365.25, 3)

        all_m = _compute_metrics(trades, initial_capital=sc.initial_capital, years=span_years)
        cap5_tr = _filter_cap_n(trades, 5)
        cap10_tr = _filter_cap_n(trades, 10)
        cap5_m = _compute_metrics(cap5_tr, initial_capital=sc.initial_capital, years=span_years)
        cap10_m = _compute_metrics(cap10_tr, initial_capital=sc.initial_capital, years=span_years)
        cap5_curve, _, _ = _compute_equity_curve(cap5_tr, sc.initial_capital)
        cap10_curve, _, _ = _compute_equity_curve(cap10_tr, sc.initial_capital)

        # Clean split-free & Healed F&O-220 diagnostic subsets
        clean_tr = [t for t in trades if not t["has_unadj_split_sym"]]
        clean_c10 = _filter_cap_n(clean_tr, 10)
        clean_m = _compute_metrics(clean_tr, initial_capital=sc.initial_capital, years=span_years)
        clean_c10_m = _compute_metrics(
            clean_c10, initial_capital=sc.initial_capital, years=span_years
        )

        fno_tr = [t for t in trades if t["is_fno_220"]]
        fno_c10 = _filter_cap_n(fno_tr, 10)
        fno_m = _compute_metrics(fno_tr, initial_capital=sc.initial_capital, years=span_years)
        fno_c10_m = _compute_metrics(
            fno_c10, initial_capital=sc.initial_capital, years=span_years
        )

        regime_rows: list[dict[str, Any]] = []
        reg_map: dict[str, tuple[int, float | None]] = {}
        for reg_label, r_lo, r_hi in _REGIME_SLICES:
            r_yrs = max(
                0.25, (date.fromisoformat(r_hi) - date.fromisoformat(r_lo)).days / 365.25
            )
            for scope, src_list in (("UNCAPPED", trades), ("CAP5", cap5_tr), ("CAP10", cap10_tr)):
                sub = [t for t in src_list if r_lo <= t["entry_date"] <= r_hi]
                m_sub = _compute_metrics(
                    sub, initial_capital=sc.initial_capital, years=r_yrs
                )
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

        row_summary: dict[str, Any] = {
            "idx": sc.idx,
            "scenario_stem": sc.file_stem,
            "cap_label": sc.cap_label,
            "initial_capital": sc.initial_capital,
            "strategy_key": sc.strategy_key,
            "style_profile": sc.style_profile,
            "param_slug": sc.param_slug,
            "data_start_date": d_start,
            "data_end_date": d_end,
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
            "clean_n": clean_m["n"],
            "clean_pf": clean_m["pf"],
            "clean_cap10_pf": clean_c10_m["pf"],
            "clean_cap10_max_dd_pct": clean_c10_m["max_dd_pct"],
            "fno220_n": fno_m["n"],
            "fno220_pf": fno_m["pf"],
            "fno220_cap10_pf": fno_c10_m["pf"],
            "fno220_cap10_max_dd_pct": fno_c10_m["max_dd_pct"],
            "blocked_by_capital_sizing": all_blocked[key],
            "max_acct_diff": all_m["max_acct_diff"],
        }
        leaderboard_rows.append(row_summary)

        xlsx_path = SCENARIOS_DIR / f"{sc.file_stem}.xlsx"
        _write_scenario_xlsx(
            xlsx_path,
            sc,
            row_summary,
            trades,
            regime_rows,
            cap5_curve,
            cap10_curve,
            len(active_syms),
        )
        print(
            f"[{sc.idx:02d}/30] {sc.cap_label:3s} {sc.strategy_key:17s} {sc.param_slug:26s} "
            f"| N={all_m['n']:5d} PF={_fmt_pf(all_m['pf']):>5s} "
            f"C10PF={_fmt_pf(cap10_m['pf']):>5s} "
            f"C10DD=-{cap10_m['max_dd_pct']:5.1f}% Diff={all_m['max_acct_diff']:.2f}",
            flush=True,
        )
        del trades, cap5_tr, cap10_tr, cap5_curve, cap10_curve, clean_tr, fno_tr
        all_trades[key] = []
        gc.collect()

    total_sec = time.perf_counter() - t_all
    _write_master_outputs(leaderboard_rows, universe_info, total_sec)
    print(f"DONE: 30 scenarios completed in {total_sec:.1f}s -> {OUT_DIR}", flush=True)


if __name__ == "__main__":
    main()
