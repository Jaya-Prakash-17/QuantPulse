"""Pillar 2 — Fast Parallel Real-Data Strategy x Segment x TF x Profile x Capital Matrix.

Zero synthetic data: loads real NSE Parquet files from data/parquet/ and data/options/.
Discovers ALL registered strategies dynamically from SCANNER_CATALOG.
Parallelized safely across 4 bounded workers (ProcessPoolExecutor) with:
- 1 symbol loaded at a time per worker + gc.collect()
- OptionsBacktestIndex built ONCE per symbol (reused across all option combos)
- precomputed_signals reused across 5L / 10L / 1Cr capital tiers (exact same math)

Outputs:
- E2E-TESTER/exports/matrix_leaderboard.csv (compact, committed)
- E2E-TESTER/exports/matrix_leaderboard.xlsx (local, gitignored)
- E2E-TESTER/exports/trades/<combo_id>.csv (local, gitignored — consumed by Pillar 3)
- E2E-TESTER/reports/02_STRATEGY_COMBO_MATRIX.md
"""

from __future__ import annotations

import concurrent.futures
import csv
import gc
import math
import sys
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import psutil
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.backtest.cost_engine import IndianCostEngine  # noqa: E402
from backend.app.backtest.engine import (  # noqa: E402
    BacktestEngine,
    SimulatedBacktestTrade,
    _prepare_closed_htf,
)
from backend.app.backtest.options_backtest import (  # noqa: E402
    OptionsBacktestConfig,
    build_options_index,
    run_options_backtest,
)
from backend.app.indicators.technical import atr  # noqa: E402
from backend.app.risk.matrix import RiskCapitalMode  # noqa: E402
from backend.app.risk.nse_margin import resolve_symbol_margin_rate  # noqa: E402
from backend.app.routers.backtest import _load_mtf_frames  # noqa: E402
from backend.app.storage.options_store import read_options_history  # noqa: E402
from backend.app.storage.parquet_store import clear_parquet_cache, read_candles  # noqa: E402
from backend.app.strategy.gfs_strategy import GFS_DEFAULT_PARAMS, GFS_STRATEGY_KEYS  # noqa: E402
from backend.app.strategy.regime_gate import (  # noqa: E402
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import (  # noqa: E402
    MASTER_CUSTOM_DEFAULT_PARAMS,
    STYLE_MATRIX,
    SahilParams,
    StyleProfile,
)
from backend.app.strategy.swing_scanners import SCANNER_CATALOG  # noqa: E402
from backend.data.fno_lots import get_fno_lot_map  # noqa: E402
from backend.data.heal_engine import resolve_active_fno_universe  # noqa: E402
from backend.data.historical_fno_lots import HistoricalFnoLotResolver  # noqa: E402

E2E_ROOT = REPO_ROOT / "E2E-TESTER"
REPORTS_DIR = E2E_ROOT / "reports"
EXPORTS_DIR = E2E_ROOT / "exports"
TRADES_DIR = EXPORTS_DIR / "trades"

INDICES_EXCLUDE = frozenset(
    {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "NIFTYFPI"}
)
CAPITAL_TIERS: tuple[tuple[str, float], ...] = (
    ("5L", 500_000.0),
    ("10L", 1_000_000.0),
    ("1Cr", 10_000_000.0),
)
MAX_CONCURRENT = 5
MAX_WORKERS = 4
START_1D = date(2015, 1, 1)
END_1D = date(2026, 12, 29)
START_1H = date(2020, 1, 1)
END_1H = date(2026, 12, 24)
START_OPT = date(2020, 1, 1)
END_OPT = date(2026, 12, 29)


@dataclass(frozen=True, slots=True)
class ComboSpec:
    combo_id: str
    strategy: str
    segment: str  # CASH | FUTURES | OPTIONS
    timeframe: str  # 1D | 1H
    profile: str  # positional | trend_invest | swing_core
    direction: str  # LONG | BOTH
    capital_label: str
    capital: float
    strike_tier: str = ""


def _extract_lot(lot_map: dict[str, Any], sym: str) -> int:
    entry = lot_map.get(sym)
    if isinstance(entry, dict):
        return max(1, int(entry.get("lot_size", 1)))
    return max(1, int(entry or 1))


def _default_params_for(strategy_key: str, style: StyleProfile) -> SahilParams:
    if strategy_key == "master_mtf_custom":
        return MASTER_CUSTOM_DEFAULT_PARAMS
    if strategy_key in GFS_STRATEGY_KEYS:
        return GFS_DEFAULT_PARAMS
    return SahilParams(atr_period=STYLE_MATRIX[style].atr_period)


def _build_combos() -> tuple[list[ComboSpec], list[str]]:
    discovered = [m.key for m in SCANNER_CATALOG]
    combos: list[ComboSpec] = []
    skipped_notes: list[str] = []

    for st in StyleProfile:
        tf = STYLE_MATRIX[st].exec_tf
        if tf in ("3m", "1m"):
            skipped_notes.append(
                f"Style `{st.value}` (`exec_tf={tf}`) skipped: 0 real `{tf}` Parquet files exist in `data/parquet/NSE/`."
            )
    skipped_notes.append(
        "Timeframe `15m` skipped for full matrix: only 2 symbols exist under `data/parquet/NSE/*/15m`."
    )
    skipped_notes.append(
        "GFS strategies (`gfs_standard`, `gfs_advance`) always execute on `1M/1W/1D -> 1D`; "
        "not duplicated under `trend_invest` (identical timeframe stack)."
    )

    for sk in discovered:
        for cap_lbl, cap_val in CAPITAL_TIERS:
            combos.append(
                ComboSpec(f"{sk}__CASH__1D__pos__L__{cap_lbl}", sk, "CASH", "1D", "positional", "LONG", cap_lbl, cap_val)
            )
    for sk in ("sahil_5param", "master_mtf_custom", "ema_score_leader"):
        if sk in discovered:
            for cap_lbl, cap_val in CAPITAL_TIERS:
                combos.append(
                    ComboSpec(f"{sk}__CASH__1D__ti__L__{cap_lbl}", sk, "CASH", "1D", "trend_invest", "LONG", cap_lbl, cap_val)
                )
    for sk in discovered:
        dirs = ("LONG", "SHORT") if sk in ("sahil_5param", "master_mtf_custom") else ("LONG",)
        for d in dirs:
            d_tag = "L" if d == "LONG" else "B"
            d_lbl = "LONG" if d == "LONG" else "BOTH"
            for cap_lbl, cap_val in CAPITAL_TIERS:
                combos.append(
                    ComboSpec(f"{sk}__FUT__1D__pos__{d_tag}__{cap_lbl}", sk, "FUTURES", "1D", "positional", d_lbl, cap_lbl, cap_val)
                )
    for sk in ("sahil_5param", "master_mtf_custom"):
        if sk in discovered:
            for cap_lbl, cap_val in CAPITAL_TIERS:
                combos.append(
                    ComboSpec(f"{sk}__FUT__1H__swing__L__{cap_lbl}", sk, "FUTURES", "1H", "swing_core", "LONG", cap_lbl, cap_val)
                )
    for sk in ("sahil_5param", "master_mtf_custom", "gfs_standard", "gfs_advance"):
        if sk in discovered:
            tiers = ("ATM", "ITM_1") if sk in ("sahil_5param", "master_mtf_custom") else ("ATM",)
            for stier in tiers:
                for cap_lbl, cap_val in CAPITAL_TIERS:
                    combos.append(
                        ComboSpec(f"{sk}__OPT_{stier}__1D__pos__L__{cap_lbl}", sk, "OPTIONS", "1D", "positional", "LONG", cap_lbl, cap_val, stier)
                    )
    return combos, skipped_notes


def _trade_to_dict(tr: SimulatedBacktestTrade, *, combo_id: str, segment: str, margin_rate: float) -> dict[str, Any]:
    if segment == "CASH":
        deployed = float(tr.entry_price) * int(tr.total_qty)
    elif segment == "OPTIONS":
        deployed = float(getattr(tr, "actual_risk_rupees", 0.0) or (tr.entry_price * tr.total_qty))
    else:
        deployed = float(tr.entry_price) * int(tr.total_qty) * max(0.05, margin_rate)
    return {
        "combo_id": combo_id,
        "symbol": tr.symbol,
        "segment": segment,
        "direction": tr.direction,
        "entry_time_utc": tr.entry_time_utc,
        "exit_time_utc": tr.exit_time_utc,
        "entry_price": round(float(tr.entry_price), 4),
        "initial_sl": round(float(tr.initial_sl), 4),
        "lot1_target": round(float(tr.lot1_target), 4),
        "total_qty": int(tr.total_qty),
        "lot_size": int(getattr(tr, "lot_size", 1)),
        "lot_source": str(getattr(tr, "lot_source", "STATIC")),
        "deployed_inr": round(deployed, 2),
        "exit_reason": tr.exit_reason,
        "gross_pnl": round(float(tr.gross_pnl), 2),
        "total_charges": round(float(tr.total_charges), 2),
        "rollover_slippage": round(float(tr.rollover_slippage), 2),
        "slippage_rupees": round(float(tr.slippage_rupees), 2),
        "net_pnl": round(float(tr.net_pnl), 2),
        "realized_r": round(float(tr.realized_r), 4),
    }


def _compute_signals_once(
    eng: BacktestEngine,
    *,
    sym: str,
    segment: str,
    strategy_key: str,
    style: StyleProfile,
    directions: tuple[str, ...],
    t_cl: pd.DataFrame,
    t_ns: Any,
    m_cl: pd.DataFrame,
    m_ns: Any,
    e_cl: pd.DataFrame,
    e_ns: Any,
    d_cl: pd.DataFrame,
    d_ns: Any,
    w_cl: pd.DataFrame,
    w_ns: Any,
    mo_cl: pd.DataFrame,
    mo_ns: Any,
    e_atr5: pd.Series,
    e_atr14: pd.Series,
    close_ts: list[Any],
    params: SahilParams,
    nifty_reg: Any,
) -> dict[int, Any]:
    e_len = len(e_cl)
    if e_len < 32:
        return {}
    ti = np.searchsorted(t_ns, e_ns, side="right") - 1 if len(t_ns) else np.full(e_len, -1)
    mi = np.searchsorted(m_ns, e_ns, side="right") - 1 if len(m_ns) else np.full(e_len, -1)
    sig_cache = eng._build_fast_signal_cache(
        strategy_key=strategy_key,
        style=style,
        trend_closed=t_cl,
        mom_closed=m_cl,
        exec_closed=e_cl,
        atr_series=e_atr5,
        atr_14_series=e_atr14,
        daily_closed=d_cl,
        daily_close_ns=d_ns,
        weekly_closed=w_cl,
        weekly_close_ns=w_ns,
        monthly_closed=mo_cl,
        monthly_close_ns=mo_ns,
        exec_close_ns=e_ns,
        atr_period=params.atr_period,
        cfg=params,
        nifty_regime_arrays=nifty_reg,
    )
    sigs: dict[int, Any] = {}
    for i in range(30, e_len - 1):
        sig, _ = eng._eval_fast_bar(
            symbol=sym,
            segment=segment,
            strategy_key=strategy_key,
            style=style,
            directions=directions,
            bar_idx=i,
            bar_close_t=close_ts[i],
            t_idx=int(ti[i]),
            m_idx=int(mi[i]),
            tick_size=0.05,
            cache=sig_cache,
            cfg=params,
        )
        if sig is not None and sig.is_confirmed_entry:
            sigs[i] = sig
    return sigs


def _prep_closed_exec(df: pd.DataFrame) -> tuple[pd.DataFrame, Any, pd.Series, pd.Series, list[Any]]:
    if df.empty:
        return df, np.empty(0, dtype="int64"), pd.Series(dtype=float), pd.Series(dtype=float), []
    closed = df[df["is_closed"].astype(bool)].copy() if "is_closed" in df.columns else df.copy()
    closed = closed.sort_values("bar_open_time").reset_index(drop=True)
    ns = pd.to_datetime(closed["bar_close_time"], utc=True).dt.as_unit("ns").astype("int64").to_numpy()
    a5 = atr(closed, 5)
    a14 = atr(closed, 14)
    cts = [pd.Timestamp(x).tz_convert("UTC").to_pydatetime() if pd.Timestamp(x).tzinfo else pd.Timestamp(x, tz="UTC").to_pydatetime() for x in closed["bar_close_time"]]
    return closed, ns, a5, a14, cts


def _process_symbol_batch(symbols: list[str], combos: list[ComboSpec]) -> dict[str, Any]:
    """Worker processing a disjoint batch of symbols with zero cross-worker contention."""
    nifty_df = load_nifty_daily_regime_df()
    reg_arrays = precompute_regime_arrays(nifty_df)
    lot_map = get_fno_lot_map()
    lot_resolver = HistoricalFnoLotResolver()
    cost_engine = IndianCostEngine()
    engine = BacktestEngine(cost_engine=cost_engine)

    b_trades: dict[str, list[dict[str, Any]]] = {c.combo_id: [] for c in combos}
    b_blocked: dict[str, int] = {c.combo_id: 0 for c in combos}
    b_raw: dict[str, int] = {c.combo_id: 0 for c in combos}
    b_diff: dict[str, float] = {c.combo_id: 0.0 for c in combos}
    warns: list[str] = []

    # Group combos by (segment, timeframe, profile, strategy, direction) so signals compute ONCE!
    def _grp(pred: Any) -> dict[tuple[str, str], list[ComboSpec]]:
        g: dict[tuple[str, str], list[ComboSpec]] = {}
        for c in combos:
            if pred(c):
                g.setdefault((c.strategy, c.direction), []).append(c)
        return g

    cash_pos_g = _grp(lambda c: c.segment == "CASH" and c.profile == "positional")
    cash_ti_g = _grp(lambda c: c.segment == "CASH" and c.profile == "trend_invest")
    fut_1d_g = _grp(lambda c: c.segment == "FUTURES" and c.timeframe == "1D")
    fut_1h_g = _grp(lambda c: c.segment == "FUTURES" and c.timeframe == "1H")
    opt_g = _grp(lambda c: c.segment == "OPTIONS")

    for sym in symbols:
        mr_obj = resolve_symbol_margin_rate(symbol=sym, segment="FNO")
        margin_rate = float(mr_obj.fno_margin_pct) / 100.0 if mr_obj and mr_obj.fno_margin_pct else 0.20
        sym_lot = _extract_lot(lot_map, sym)
        sym_resolver = lot_resolver.make_symbol_resolver(sym, sym_lot)

        # ---- A. CASH 1D ----
        try:
            d_df = read_candles("NSE", "CASH", "1D", sym)
            w_df = read_candles("NSE", "CASH", "1W", sym)
            mo_df = read_candles("NSE", "CASH", "1M", sym)
            if not d_df.empty:
                d_cl, d_ns, d_a5, d_a14, d_cts = _prep_closed_exec(d_df)
                w_cl, w_ns = _prepare_closed_htf(w_df)
                mo_cl, mo_ns = _prepare_closed_htf(mo_df)

                for (sk, _), c_list in cash_pos_g.items():
                    use_mwm = sk in GFS_STRATEGY_KEYS or sk == "ema_score_leader"
                    t_df, m_df = (mo_df, w_df) if use_mwm else (w_df, d_df)
                    t_cl, t_ns, m_cl, m_ns = (mo_cl, mo_ns, w_cl, w_ns) if use_mwm else (w_cl, w_ns, d_cl, d_ns)
                    params = _default_params_for(sk, StyleProfile.POSITIONAL)
                    sigs = _compute_signals_once(
                        engine, sym=sym, segment="CASH", strategy_key=sk, style=StyleProfile.POSITIONAL,
                        directions=("LONG",), t_cl=t_cl, t_ns=t_ns, m_cl=m_cl, m_ns=m_ns,
                        e_cl=d_cl, e_ns=d_ns, d_cl=d_cl, d_ns=d_ns, w_cl=w_cl, w_ns=w_ns,
                        mo_cl=mo_cl, mo_ns=mo_ns, e_atr5=d_a5, e_atr14=d_a14, close_ts=d_cts,
                        params=params, nifty_reg=reg_arrays,
                    )
                    for c in c_list:
                        rep = engine.run(
                            symbol=sym, segment="CASH", strategy_key=sk, style=StyleProfile.POSITIONAL,
                            trend_df=t_df, momentum_df=m_df, exec_df=d_df, daily_df=d_df,
                            weekly_df=w_df if not w_df.empty else None, monthly_df=mo_df if not mo_df.empty else None,
                            initial_capital=c.capital, lot_size=1, directions=("LONG",),
                            simulate_fno_rollover=False, run_mc=False, precomputed_signals=sigs, sahil_params=params,
                            risk_capital_mode=RiskCapitalMode.DEDICATED_RISK, nifty_regime_arrays=reg_arrays,
                            start_date=START_1D, end_date=END_1D,
                        )
                        b_blocked[c.combo_id] += int(rep.overview["diagnostic"]["blocked_by_capital_sizing"])
                        b_raw[c.combo_id] += len(rep.list_of_trades)
                        for tr in rep.list_of_trades:
                            b_diff[c.combo_id] = max(b_diff[c.combo_id], abs(round(tr.gross_pnl - tr.total_charges, 2) - round(tr.net_pnl, 2)))
                            b_trades[c.combo_id].append(_trade_to_dict(tr, combo_id=c.combo_id, segment="CASH", margin_rate=1.0))

                for (sk, _), c_list in cash_ti_g.items():
                    params = _default_params_for(sk, StyleProfile.TREND_INVEST)
                    sigs = _compute_signals_once(
                        engine, sym=sym, segment="CASH", strategy_key=sk, style=StyleProfile.TREND_INVEST,
                        directions=("LONG",), t_cl=mo_cl, t_ns=mo_ns, m_cl=w_cl, m_ns=w_ns,
                        e_cl=d_cl, e_ns=d_ns, d_cl=d_cl, d_ns=d_ns, w_cl=w_cl, w_ns=w_ns,
                        mo_cl=mo_cl, mo_ns=mo_ns, e_atr5=d_a5, e_atr14=d_a14, close_ts=d_cts,
                        params=params, nifty_reg=reg_arrays,
                    )
                    for c in c_list:
                        rep = engine.run(
                            symbol=sym, segment="CASH", strategy_key=sk, style=StyleProfile.TREND_INVEST,
                            trend_df=mo_df, momentum_df=w_df, exec_df=d_df, daily_df=d_df,
                            weekly_df=w_df if not w_df.empty else None, monthly_df=mo_df if not mo_df.empty else None,
                            initial_capital=c.capital, lot_size=1, directions=("LONG",),
                            simulate_fno_rollover=False, run_mc=False, precomputed_signals=sigs, sahil_params=params,
                            risk_capital_mode=RiskCapitalMode.DEDICATED_RISK, nifty_regime_arrays=reg_arrays,
                            start_date=START_1D, end_date=END_1D,
                        )
                        b_blocked[c.combo_id] += int(rep.overview["diagnostic"]["blocked_by_capital_sizing"])
                        b_raw[c.combo_id] += len(rep.list_of_trades)
                        for tr in rep.list_of_trades:
                            b_diff[c.combo_id] = max(b_diff[c.combo_id], abs(round(tr.gross_pnl - tr.total_charges, 2) - round(tr.net_pnl, 2)))
                            b_trades[c.combo_id].append(_trade_to_dict(tr, combo_id=c.combo_id, segment="CASH", margin_rate=1.0))
            del d_df, w_df, mo_df
        except Exception as exc:
            warns.append(f"CASH {sym}: {exc}")

        # ---- B. FUTURES 1D + OPTIONS 1D ----
        try:
            d_df = read_candles("NSE", "FNO", "1D", sym)
            w_df = read_candles("NSE", "FNO", "1W", sym)
            mo_df = read_candles("NSE", "FNO", "1M", sym)
            opt_df = read_options_history(sym, exchange="NSE", segment="FNO")
            if not d_df.empty:
                d_cl, d_ns, d_a5, d_a14, d_cts = _prep_closed_exec(d_df)
                w_cl, w_ns = _prepare_closed_htf(w_df)
                mo_cl, mo_ns = _prepare_closed_htf(mo_df)
                fno_sigs_cache: dict[tuple[str, str], dict[int, Any]] = {}

                for (sk, d_lbl), c_list in fut_1d_g.items():
                    dirs = ("LONG", "SHORT") if d_lbl == "BOTH" else ("LONG",)
                    use_mwm = sk in GFS_STRATEGY_KEYS or sk == "ema_score_leader"
                    t_df, m_df = (mo_df, w_df) if use_mwm else (w_df, d_df)
                    t_cl, t_ns, m_cl, m_ns = (mo_cl, mo_ns, w_cl, w_ns) if use_mwm else (w_cl, w_ns, d_cl, d_ns)
                    params = _default_params_for(sk, StyleProfile.POSITIONAL)
                    sigs = _compute_signals_once(
                        engine, sym=sym, segment="FNO", strategy_key=sk, style=StyleProfile.POSITIONAL,
                        directions=dirs, t_cl=t_cl, t_ns=t_ns, m_cl=m_cl, m_ns=m_ns,
                        e_cl=d_cl, e_ns=d_ns, d_cl=d_cl, d_ns=d_ns, w_cl=w_cl, w_ns=w_ns,
                        mo_cl=mo_cl, mo_ns=mo_ns, e_atr5=d_a5, e_atr14=d_a14, close_ts=d_cts,
                        params=params, nifty_reg=reg_arrays,
                    )
                    fno_sigs_cache[(sk, d_lbl)] = sigs
                    for c in c_list:
                        rep = engine.run(
                            symbol=sym, segment="FNO", strategy_key=sk, style=StyleProfile.POSITIONAL,
                            trend_df=t_df, momentum_df=m_df, exec_df=d_df, daily_df=d_df,
                            weekly_df=w_df if not w_df.empty else None, monthly_df=mo_df if not mo_df.empty else None,
                            initial_capital=c.capital, lot_size=sym_lot, directions=dirs,
                            simulate_fno_rollover=True, historical_lot_mode="historical",
                            lot_size_resolver=sym_resolver, cash_fallback_on_oversized=False,
                            run_mc=False, precomputed_signals=sigs, sahil_params=params,
                            risk_capital_mode=RiskCapitalMode.DEDICATED_RISK, nifty_regime_arrays=reg_arrays,
                            start_date=START_1D, end_date=END_1D,
                        )
                        b_blocked[c.combo_id] += int(rep.overview["diagnostic"]["blocked_by_capital_sizing"])
                        b_raw[c.combo_id] += len(rep.list_of_trades)
                        for tr in rep.list_of_trades:
                            b_diff[c.combo_id] = max(b_diff[c.combo_id], abs(round(tr.gross_pnl - tr.total_charges, 2) - round(tr.net_pnl, 2)))
                            b_trades[c.combo_id].append(_trade_to_dict(tr, combo_id=c.combo_id, segment="FUTURES", margin_rate=margin_rate))

                if not opt_df.empty and opt_g:
                    sym_opt_idx = build_options_index(sym, options_df=opt_df, daily_df=d_df)
                    for (sk, _), o_list in opt_g.items():
                        use_mwm = sk in GFS_STRATEGY_KEYS or sk == "ema_score_leader"
                        t_df, m_df = (mo_df, w_df) if use_mwm else (w_df, d_df)
                        params = _default_params_for(sk, StyleProfile.POSITIONAL)
                        base_rep = engine.run(
                            symbol=sym, segment="FNO", strategy_key=sk, style=StyleProfile.POSITIONAL,
                            trend_df=t_df, momentum_df=m_df, exec_df=d_df, daily_df=d_df,
                            weekly_df=w_df if not w_df.empty else None, monthly_df=mo_df if not mo_df.empty else None,
                            initial_capital=10_000_000.0, lot_size=sym_lot, directions=("LONG",),
                            simulate_fno_rollover=False, historical_lot_mode="historical",
                            lot_size_resolver=sym_resolver, cash_fallback_on_oversized=False,
                            run_mc=False, precomputed_signals=fno_sigs_cache.get((sk, "LONG")),
                            sahil_params=params, risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                            nifty_regime_arrays=reg_arrays, start_date=START_OPT, end_date=END_OPT,
                        )
                        if not base_rep.list_of_trades:
                            continue
                        for oc in o_list:
                            orep = run_options_backtest(
                                base_rep,
                                config=OptionsBacktestConfig(
                                    strike_tier=oc.strike_tier or "ATM",  # type: ignore[arg-type]
                                    min_entry_dte=15, forced_exit_dte=2, option_slippage_pct=1.0,
                                    min_entry_oi=500, min_entry_volume_contracts=25,
                                    max_entry_ivp=70.0, max_capital_per_trade_pct=10.0,
                                ),
                                style_profile=StyleProfile.POSITIONAL, strategy_key=sk,
                                default_lot_size=sym_lot, initial_capital=oc.capital,
                                risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                                run_mc=False, cost_engine=cost_engine, options_index=sym_opt_idx, daily_df=d_df,
                            )
                            oa = orep.overview.get("options_audit", {})
                            b_blocked[oc.combo_id] += int(oa.get("skipped_capital_count", 0))
                            b_raw[oc.combo_id] += len(orep.list_of_trades)
                            for tr in orep.list_of_trades:
                                b_diff[oc.combo_id] = max(b_diff[oc.combo_id], abs(round(tr.gross_pnl - tr.total_charges, 2) - round(tr.net_pnl, 2)))
                                b_trades[oc.combo_id].append(_trade_to_dict(tr, combo_id=oc.combo_id, segment="OPTIONS", margin_rate=1.0))
                    del sym_opt_idx
            del d_df, w_df, mo_df, opt_df
        except Exception as exc:
            warns.append(f"FNO/OPT {sym}: {exc}")

        # ---- C. FUTURES 1H (SWING_CORE, 2020-2026) ----
        f1h_path = REPO_ROOT / "data" / "parquet" / "NSE" / "FNO" / "1H" / f"{sym}.parquet"
        if f1h_path.exists():
            try:
                t_df, m_df, e_df, eod_fb, d_df, w_df, mo_df = _load_mtf_frames(
                    exchange="NSE", segment="FNO", symbol=sym, style=StyleProfile.SWING_CORE
                )
                if not e_df.empty and not eod_fb:
                    e_cl, e_ns, e_a5, e_a14, e_cts = _prep_closed_exec(e_df)
                    d_cl, d_ns = _prepare_closed_htf(d_df) if d_df is not None else (pd.DataFrame(), np.empty(0, dtype="int64"))
                    w_cl, w_ns = _prepare_closed_htf(w_df) if w_df is not None else (pd.DataFrame(), np.empty(0, dtype="int64"))
                    mo_cl, mo_ns = _prepare_closed_htf(mo_df) if mo_df is not None else (pd.DataFrame(), np.empty(0, dtype="int64"))
                    for (sk, _), c_list in fut_1h_g.items():
                        params = _default_params_for(sk, StyleProfile.SWING_CORE)
                        sigs = _compute_signals_once(
                            engine, sym=sym, segment="FNO", strategy_key=sk, style=StyleProfile.SWING_CORE,
                            directions=("LONG",), t_cl=d_cl, t_ns=d_ns, m_cl=e_cl, m_ns=e_ns,
                            e_cl=e_cl, e_ns=e_ns, d_cl=d_cl, d_ns=d_ns, w_cl=w_cl, w_ns=w_ns,
                            mo_cl=mo_cl, mo_ns=mo_ns, e_atr5=e_a5, e_atr14=e_a14, close_ts=e_cts,
                            params=params, nifty_reg=reg_arrays,
                        )
                        for c in c_list:
                            rep = engine.run(
                                symbol=sym, segment="FNO", strategy_key=sk, style=StyleProfile.SWING_CORE,
                                trend_df=t_df, momentum_df=m_df, exec_df=e_df, daily_df=d_df,
                                weekly_df=w_df, monthly_df=mo_df, initial_capital=c.capital,
                                lot_size=sym_lot, directions=("LONG",), simulate_fno_rollover=True,
                                historical_lot_mode="historical", lot_size_resolver=sym_resolver,
                                cash_fallback_on_oversized=False, run_mc=False, precomputed_signals=sigs,
                                sahil_params=params, risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                                nifty_regime_arrays=reg_arrays, start_date=START_1H, end_date=END_1H,
                            )
                            b_blocked[c.combo_id] += int(rep.overview["diagnostic"]["blocked_by_capital_sizing"])
                            b_raw[c.combo_id] += len(rep.list_of_trades)
                            for tr in rep.list_of_trades:
                                b_diff[c.combo_id] = max(b_diff[c.combo_id], abs(round(tr.gross_pnl - tr.total_charges, 2) - round(tr.net_pnl, 2)))
                                b_trades[c.combo_id].append(_trade_to_dict(tr, combo_id=c.combo_id, segment="FUTURES", margin_rate=margin_rate))
                del t_df, m_df, e_df, d_df, w_df, mo_df
            except Exception as exc:
                warns.append(f"FNO_1H {sym}: {exc}")

        clear_parquet_cache()
        gc.collect()

    return {
        "trades": b_trades,
        "blocked": b_blocked,
        "raw": b_raw,
        "diff": b_diff,
        "warns": warns,
        "count": len(symbols),
        "rss_mb": psutil.Process().memory_info().rss / (1024 * 1024),
    }


def _evaluate_cap5_portfolio(
    trades: list[dict[str, Any]], *, initial_capital: float, span_start: date, span_end: date
) -> dict[str, Any]:
    if not trades:
        return {
            "cap5_trades": 0, "win_rate_pct": 0.0, "profit_factor": 0.0, "profit_factor_status": "NO_TRADES",
            "gross_pnl": 0.0, "total_charges": 0.0, "rollover_slippage": 0.0, "net_pnl": 0.0,
            "cagr_pct": 0.0, "return_on_deployed_capital_pct": 0.0, "avg_capital_utilization_pct": 0.0,
            "max_drawdown_pct": 0.0, "sharpe": 0.0, "acct_max_abs_diff": 0.0,
        }
    ordered = sorted(trades, key=lambda r: (r["entry_time_utc"], r["exit_time_utc"], r["symbol"]))
    active: list[str] = []
    admitted: list[dict[str, Any]] = []
    for r in ordered:
        ent = r["entry_time_utc"]
        active = [x for x in active if x > ent]
        if len(active) >= MAX_CONCURRENT:
            continue
        active.append(r["exit_time_utc"])
        admitted.append(r)

    nets = np.array([float(r["net_pnl"]) for r in admitted], dtype=np.float64)
    grosses = np.array([float(r["gross_pnl"]) for r in admitted], dtype=np.float64)
    chgs = np.array([float(r["total_charges"]) for r in admitted], dtype=np.float64)
    rolls = np.array([float(r["rollover_slippage"]) for r in admitted], dtype=np.float64)
    wins = nets[nets > 0.0]
    losses = nets[nets < 0.0]
    wr = float(len(wins) / len(nets) * 100.0)
    sum_w = float(wins.sum()) if len(wins) else 0.0
    sum_l = float(np.abs(losses).sum()) if len(losses) else 0.0
    if sum_l > 0.0:
        pf: float | str = round(sum_w / sum_l, 4)
        pf_status = "FINITE"
    elif sum_w > 0.0:
        pf = "inf"
        pf_status = "NO_LOSSES_INF"
    else:
        pf = 0.0
        pf_status = "NO_WINS"

    max_diff = max(
        abs(round(float(r["gross_pnl"]) - float(r["total_charges"]), 2) - round(float(r["net_pnl"]), 2))
        for r in admitted
    )

    bdays = pd.bdate_range(span_start, span_end)
    idx_map = {d.strftime("%Y-%m-%d"): i for i, d in enumerate(bdays)}
    n_days = len(bdays)
    realized_delta = np.zeros(n_days, dtype=np.float64)
    deployed_delta = np.zeros(n_days + 1, dtype=np.float64)
    for r in admitted:
        ed = r["entry_time_utc"][:10]
        xd = r["exit_time_utc"][:10]
        dep = float(r["deployed_inr"])
        i_ent = idx_map.get(ed, min(int(np.searchsorted(bdays, pd.Timestamp(ed))), n_days - 1))
        i_ext = idx_map.get(xd, min(int(np.searchsorted(bdays, pd.Timestamp(xd))), n_days - 1))
        if i_ext < i_ent:
            i_ext = i_ent
        realized_delta[i_ext] += float(r["net_pnl"])
        deployed_delta[i_ent] += dep
        deployed_delta[min(i_ext + 1, n_days)] -= dep

    eq = initial_capital + np.cumsum(realized_delta)
    dep_daily = np.maximum(0.0, np.cumsum(deployed_delta[:-1]))
    avg_dep = float(dep_daily.mean()) if n_days else 0.0
    active_days = dep_daily[dep_daily > 0.0]
    mean_active_dep = float(active_days.mean()) if len(active_days) else 0.0
    net_tot = float(nets.sum())
    rodc = (net_tot / mean_active_dep * 100.0) if mean_active_dep > 0 else 0.0
    peaks = np.maximum.accumulate(np.maximum(eq, 1e-6))
    max_dd = float(((eq - peaks) / peaks * 100.0).min()) if len(eq) else 0.0
    years = max(1.0, (span_end - span_start).days / 365.25)
    final_eq = float(eq[-1]) if n_days else initial_capital
    cagr = ((final_eq / initial_capital) ** (1.0 / years) - 1.0) * 100.0 if final_eq > 0.0 and initial_capital > 0.0 else -100.0
    prev_eq = np.concatenate(([initial_capital], eq[:-1]))
    drets = np.where(prev_eq > 0.0, realized_delta / np.where(prev_eq > 0.0, prev_eq, 1.0), 0.0)
    sd = float(np.std(drets, ddof=1)) if len(drets) >= 2 else 0.0
    sharpe = (float(np.mean(drets)) / sd * math.sqrt(252.0)) if sd > 1e-12 else 0.0

    return {
        "cap5_trades": len(admitted),
        "win_rate_pct": round(wr, 2),
        "profit_factor": pf,
        "profit_factor_status": pf_status,
        "gross_pnl": round(float(grosses.sum()), 2),
        "total_charges": round(float(chgs.sum()), 2),
        "rollover_slippage": round(float(rolls.sum()), 2),
        "net_pnl": round(net_tot, 2),
        "cagr_pct": round(cagr, 2),
        "return_on_deployed_capital_pct": round(rodc, 2),
        "avg_capital_utilization_pct": round((avg_dep / initial_capital * 100.0) if initial_capital > 0 else 0.0, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "sharpe": round(sharpe, 2),
        "acct_max_abs_diff": round(max_diff, 6),
    }


def _find_min_viable_capitals(
    summary_rows: list[dict[str, Any]], universe: list[str]
) -> dict[str, str]:
    by_base: dict[str, dict[str, dict[str, Any]]] = {}
    for r in summary_rows:
        by_base.setdefault(r["combo_id"].rsplit("__", 1)[0], {})[r["capital_label"]] = r
    min_cap_map: dict[str, str] = {}
    for base, tier_map in by_base.items():
        found = "NONE_VIABLE"
        for lbl in ("5L", "10L", "1Cr"):
            rr = tier_map.get(lbl)
            if rr and int(rr["total_trades"]) >= 10 and float(rr["blocked_pct"]) <= 25.0 and float(rr["net_pnl"]) > 0.0:
                found = f"<= {lbl}"
                break
        min_cap_map[base] = found

    # Probe finer floors for top 4 profitable bases on deterministic 74-sym slice
    prof = [
        r for r in summary_rows
        if r["capital_label"] == "1Cr"
        and int(r["total_trades"]) >= 20
        and float(r["net_pnl"]) > 0.0
        and (r["profit_factor"] == "inf" or float(r["profit_factor"]) >= 1.15)
    ]
    prof.sort(key=lambda x: (0 if x["profit_factor"] == "inf" else -float(x["profit_factor"]), -float(x["net_pnl"])))
    probe_syms = universe[::3]
    nifty_reg = precompute_regime_arrays(load_nifty_daily_regime_df())
    lot_map = get_fno_lot_map()
    lot_res = HistoricalFnoLotResolver()
    cost_eng = IndianCostEngine()
    eng = BacktestEngine(cost_engine=cost_eng)

    for r in prof[:4]:
        base = r["combo_id"].rsplit("__", 1)[0]
        cur = min_cap_map.get(base, "NONE_VIABLE")
        to_test = (100_000.0, 250_000.0) if cur == "<= 5L" else ((2_000_000.0, 5_000_000.0) if cur == "<= 1Cr" else ())
        if not to_test:
            continue
        seg, sk, prof_st = r["segment"], r["strategy"], StyleProfile(r["profile"])
        eq_seg = "CASH" if seg == "CASH" else "FNO"
        dirs = ("LONG", "SHORT") if r["direction"] == "BOTH" else ("LONG",)
        for cap_val in to_test:
            tn = bn = 0
            nsum = 0.0
            for sym in probe_syms:
                try:
                    d_df = read_candles("NSE", eq_seg, "1D", sym)
                    w_df = read_candles("NSE", eq_seg, "1W", sym)
                    mo_df = read_candles("NSE", eq_seg, "1M", sym)
                    if d_df.empty:
                        continue
                    use_mwm = sk in GFS_STRATEGY_KEYS or prof_st == StyleProfile.TREND_INVEST or sk == "ema_score_leader"
                    t_df, m_df = (mo_df, w_df) if use_mwm else (w_df, d_df)
                    sl = _extract_lot(lot_map, sym)
                    rep = eng.run(
                        symbol=sym, segment=eq_seg, strategy_key=sk, style=prof_st,
                        trend_df=t_df, momentum_df=m_df, exec_df=d_df, daily_df=d_df,
                        weekly_df=w_df if not w_df.empty else None, monthly_df=mo_df if not mo_df.empty else None,
                        initial_capital=cap_val, lot_size=1 if seg == "CASH" else sl, directions=dirs,
                        simulate_fno_rollover=(seg == "FUTURES"),
                        historical_lot_mode="historical" if seg != "CASH" else "static",
                        lot_size_resolver=lot_res.make_symbol_resolver(sym, sl) if seg != "CASH" else None,
                        cash_fallback_on_oversized=(seg == "CASH"), run_mc=False,
                        risk_capital_mode=RiskCapitalMode.DEDICATED_RISK, nifty_regime_arrays=nifty_reg,
                        start_date=START_OPT if seg == "OPTIONS" else START_1D, end_date=END_1D,
                    )
                    if seg == "OPTIONS":
                        odf = read_options_history(sym, exchange="NSE", segment="FNO")
                        if odf.empty or not rep.list_of_trades:
                            continue
                        oidx = build_options_index(sym, options_df=odf, daily_df=d_df)
                        rep = run_options_backtest(
                            rep,
                            config=OptionsBacktestConfig(
                                strike_tier=r["strike_tier"] or "ATM",  # type: ignore[arg-type]
                                min_entry_dte=15, forced_exit_dte=2, option_slippage_pct=1.0,
                                min_entry_oi=500, min_entry_volume_contracts=25,
                                max_entry_ivp=70.0, max_capital_per_trade_pct=10.0,
                            ),
                            style_profile=prof_st, strategy_key=sk, default_lot_size=sl,
                            initial_capital=cap_val, risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                            run_mc=False, cost_engine=cost_eng, options_index=oidx, daily_df=d_df,
                        )
                        bn += int(rep.overview.get("options_audit", {}).get("skipped_capital_count", 0))
                    else:
                        bn += int(rep.overview["diagnostic"]["blocked_by_capital_sizing"])
                    tn += len(rep.list_of_trades)
                    nsum += sum(tr.net_pnl for tr in rep.list_of_trades)
                except Exception:
                    continue
            clear_parquet_cache()
            gc.collect()
            bpct = (bn / (tn + bn) * 100.0) if (tn + bn) else 100.0
            if tn >= 10 and bpct <= 25.0 and nsum > 0.0:
                min_cap_map[base] = f"<= ₹{int(cap_val):,} (probe {len(probe_syms)} syms, blk={bpct:.1f}%)"
                break
    return min_cap_map


def _write_xlsx(rows: list[dict[str, Any]], path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Matrix Leaderboard"
    if not rows:
        wb.save(path)
        return
    cols = list(rows[0].keys())
    hdr_fill = PatternFill("solid", fgColor="1E293B")
    hdr_font = Font(bold=True, color="FFFFFF")
    ws.append(cols)
    for ci in range(1, len(cols) + 1):
        cell = ws.cell(row=1, column=ci)
        cell.fill = hdr_fill
        cell.font = hdr_font
    for r in rows:
        ws.append([r[c] for c in cols])
    ws.freeze_panes = "B2"
    wb.save(path)


def main() -> int:
    t0 = time.time()
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    TRADES_DIR.mkdir(parents=True, exist_ok=True)

    combos, skipped_notes = _build_combos()
    raw_univ = resolve_active_fno_universe()
    cash_dir = REPO_ROOT / "data" / "parquet" / "NSE" / "CASH" / "1D"
    fno_dir = REPO_ROOT / "data" / "parquet" / "NSE" / "FNO" / "1D"
    universe = sorted(
        s for s in raw_univ
        if s.upper() not in INDICES_EXCLUDE
        and (cash_dir / f"{s}.parquet").exists()
        and (fno_dir / f"{s}.parquet").exists()
    )
    print(f"[P2] Combos={len(combos)} | Universe={len(universe)} | Workers={MAX_WORKERS}", flush=True)

    # Split into small 11-symbol chunks (~20 chunks total) for smooth progress & balanced load
    chunk_sz = 11
    chunks = [universe[i : i + chunk_sz] for i in range(0, len(universe), chunk_sz)]
    combo_trades: dict[str, list[dict[str, Any]]] = {c.combo_id: [] for c in combos}
    combo_blocked: dict[str, int] = {c.combo_id: 0 for c in combos}
    combo_raw: dict[str, int] = {c.combo_id: 0 for c in combos}
    combo_diff: dict[str, float] = {c.combo_id: 0.0 for c in combos}
    all_warns: list[str] = []
    done_syms = 0
    peak_worker_rss = 0.0

    with concurrent.futures.ProcessPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futs = [pool.submit(_process_symbol_batch, ch, combos) for ch in chunks]
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            done_syms += int(res["count"])
            peak_worker_rss = max(peak_worker_rss, float(res["rss_mb"]))
            all_warns.extend(res["warns"])
            for c in combos:
                cid = c.combo_id
                combo_trades[cid].extend(res["trades"][cid])
                combo_blocked[cid] += int(res["blocked"][cid])
                combo_raw[cid] += int(res["raw"][cid])
                combo_diff[cid] = max(combo_diff[cid], float(res["diff"][cid]))
            print(
                f"[P2] {done_syms}/{len(universe)} symbols done ({time.time() - t0:.1f}s, worker_peak_RSS={peak_worker_rss:.0f} MB, warns={len(all_warns)})",
                flush=True,
            )

    summary_rows: list[dict[str, Any]] = []
    for c in combos:
        tr_list = combo_trades[c.combo_id]
        if tr_list:
            with open(TRADES_DIR / f"{c.combo_id}.csv", "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=list(tr_list[0].keys()))
                w.writeheader()
                w.writerows(tr_list)
        s_dt = START_1H if c.timeframe == "1H" else (START_OPT if c.segment == "OPTIONS" else START_1D)
        e_dt = END_1H if c.timeframe == "1H" else END_1D
        pf_m = _evaluate_cap5_portfolio(tr_list, initial_capital=c.capital, span_start=s_dt, span_end=e_dt)
        raw_n = combo_raw[c.combo_id]
        blk_n = combo_blocked[c.combo_id]
        blk_pct = round(blk_n / (raw_n + blk_n) * 100.0, 2) if (raw_n + blk_n) else 0.0
        summary_rows.append(
            {
                "combo_id": c.combo_id,
                "strategy": c.strategy,
                "segment": c.segment,
                "strike_tier": c.strike_tier,
                "universe": f"HEALED_FNO_EQ_{len(universe)}",
                "timeframe": c.timeframe,
                "profile": c.profile,
                "direction": c.direction,
                "capital_label": c.capital_label,
                "capital": int(c.capital),
                "total_trades": raw_n,
                "cap5_trades": pf_m["cap5_trades"],
                "blocked_trades": blk_n,
                "blocked_pct": blk_pct,
                "win_rate_pct": pf_m["win_rate_pct"],
                "profit_factor": pf_m["profit_factor"],
                "profit_factor_status": pf_m["profit_factor_status"],
                "gross_pnl": pf_m["gross_pnl"],
                "total_charges": pf_m["total_charges"],
                "rollover_slippage": pf_m["rollover_slippage"],
                "net_pnl": pf_m["net_pnl"],
                "cagr_pct": pf_m["cagr_pct"],
                "return_on_deployed_capital_pct": pf_m["return_on_deployed_capital_pct"],
                "avg_capital_utilization_pct": pf_m["avg_capital_utilization_pct"],
                "max_drawdown_pct": pf_m["max_drawdown_pct"],
                "sharpe": pf_m["sharpe"],
                "acct_max_abs_diff": round(max(combo_diff[c.combo_id], pf_m["acct_max_abs_diff"]), 6),
            }
        )

    print("[P2] Running fine-grained minimum viable capital probes...", flush=True)
    min_cap_map = _find_min_viable_capitals(summary_rows, universe)
    for r in summary_rows:
        r["min_viable_capital"] = min_cap_map.get(r["combo_id"].rsplit("__", 1)[0], "N/A")

    csv_path = EXPORTS_DIR / "matrix_leaderboard.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(summary_rows[0].keys()))
        w.writeheader()
        w.writerows(summary_rows)
    _write_xlsx(summary_rows, EXPORTS_DIR / "matrix_leaderboard.xlsx")

    def _sort_key(r: dict[str, Any]) -> tuple[int, float, float]:
        pf_n = 999.0 if r["profit_factor"] == "inf" else float(r["profit_factor"])
        return (0 if r["cap5_trades"] >= 20 else 1, -pf_n, -float(r["net_pnl"]))

    ranked = sorted(summary_rows, key=_sort_key)
    max_diff_all = max(float(r["acct_max_abs_diff"]) for r in summary_rows) if summary_rows else 0.0
    total_runtime = time.time() - t0
    now_iso = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines = [
        "# Pillar 2 — Real-Data Strategy × Segment × Timeframe × Capital Matrix",
        "",
        f"- **Generated:** `{now_iso}`",
        f"- **Universe:** `HEALED_FNO_EQ_{len(universe)}` (`{len(universe)}` healed NSE equities; indices excluded for apples-to-apples Cash/Futures/Options comparison)",
        f"- **Combos Evaluated:** `{len(summary_rows)}` | **Workers:** `{MAX_WORKERS}`",
        f"- **Runtime:** `{total_runtime:.1f}s` | **Peak Single-Worker RSS:** `{peak_worker_rss:.0f} MB` | **Warnings:** `{len(all_warns)}`",
        f"- **Global Accounting Max Abs Diff:** `{max_diff_all:.6f}`",
        "- **Portfolio Model:** Chronological `max_concurrent=5` slot cap (`cap5_trades`), `DEDICATED_RISK`, April 1, 2026 Indian cost schedule (`0.10%` Cash STT + `₹15.93` DP; `0.05%` Futures STT + `0.55%` monthly rollover; `0.15%` Options STT + `1.0%` slippage per side).",
        "",
        "## Skipped / Unavailable Timeframes & Styles (Honest Scope)",
        "",
    ]
    lines.extend(f"- {n}" for n in skipped_notes)
    lines.extend(
        [
            "",
            "## Full Matrix Leaderboard (Sorted by `cap5_trades >= 20`, PF, Net P&L)",
            "",
            "| combo_id | total_tr | cap5_tr | blk% | WR% | PF | Gross (₹) | Charges (₹) | RollSlip (₹) | Net (₹) | CAGR% | RoDC% | Util% | MaxDD% | Sharpe | Min Cap | Diff |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|",
        ]
    )
    for r in ranked:
        pf_s = "∞" if r["profit_factor"] == "inf" else f"{float(r['profit_factor']):.2f}"
        lines.append(
            f"| `{r['combo_id']}` | {r['total_trades']} | {r['cap5_trades']} | {r['blocked_pct']:.1f} "
            f"| {r['win_rate_pct']:.1f} | {pf_s} | {r['gross_pnl']:,.0f} | {r['total_charges']:,.0f} "
            f"| {r['rollover_slippage']:,.0f} | {r['net_pnl']:,.0f} | {r['cagr_pct']:.2f} "
            f"| {r['return_on_deployed_capital_pct']:.1f} | {r['avg_capital_utilization_pct']:.1f} "
            f"| {r['max_drawdown_pct']:.2f} | {r['sharpe']:.2f} | `{r['min_viable_capital']}` | `{r['acct_max_abs_diff']:.4f}` |"
        )
    if all_warns:
        lines.extend(["", "## Worker Warnings (Top 20)", ""])
        lines.extend(f"- `{w}`" for w in all_warns[:20])

    out_md = REPORTS_DIR / "02_STRATEGY_COMBO_MATRIX.md"
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[P2] COMPLETE in {total_runtime:.1f}s -> {out_md} ({len(lines)} lines)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
