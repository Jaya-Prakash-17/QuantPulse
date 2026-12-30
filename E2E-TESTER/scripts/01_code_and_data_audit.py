"""Pillar 1 — Real Data Hygiene, Causality, Accounting & Static Bug Audit.

Outputs: E2E-TESTER/reports/01_CODE_CAUSALITY_DATA_AUDIT.md
Strict sandbox: read-only against repo/data; writes ONLY inside E2E-TESTER/.
Zero synthetic data: loads real Parquet files and real cost_schedules.yaml.
"""

from __future__ import annotations

import ast
import gc
import re
import sqlite3
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.app.backtest.cost_engine import IndianCostEngine  # noqa: E402
from backend.app.backtest.engine import BacktestEngine, SimulatedBacktestTrade  # noqa: E402
from backend.app.backtest.options_backtest import (  # noqa: E402
    OptionsBacktestConfig,
    run_options_backtest,
)
from backend.app.risk.matrix import RiskCapitalMode  # noqa: E402
from backend.app.routers.backtest import _load_mtf_frames  # noqa: E402
from backend.app.storage.options_store import read_options_history  # noqa: E402
from backend.app.storage.parquet_store import clear_parquet_cache, read_candles  # noqa: E402
from backend.app.strategy.regime_gate import (  # noqa: E402
    load_nifty_daily_regime_df,
    precompute_regime_arrays,
)
from backend.app.strategy.sahil_5param import StyleProfile  # noqa: E402
from backend.data.fno_lots import get_fno_lot_map  # noqa: E402
from backend.data.historical_fno_lots import HistoricalFnoLotResolver  # noqa: E402

E2E_ROOT = REPO_ROOT / "E2E-TESTER"
REPORTS_DIR = E2E_ROOT / "reports"
DATA_DIR = REPO_ROOT / "data"

LIQUID_CANDIDATES = (
    "RELIANCE",
    "TCS",
    "HDFCBANK",
    "INFY",
    "ICICIBANK",
    "SBIN",
    "LT",
    "AXISBANK",
    "BHARTIARTL",
    "ITC",
)


def _scan_ohlcv_folder(folder: Path, label: str, check_gaps: bool = False) -> dict[str, Any]:
    files = sorted(folder.glob("*.parquet")) if folder.exists() else []
    total_rows = 0
    zero_neg_ohlc = 0
    nan_inf_rows = 0
    dup_ts_rows = 0
    inv_violations = 0
    gap_events: list[dict[str, Any]] = []
    offending_files: list[str] = []
    max_date_counts: dict[str, int] = {}

    for f in files:
        sym = f.stem
        try:
            df = pd.read_parquet(f)
        except Exception as exc:
            offending_files.append(f"{sym}: READ_ERR({exc})")
            continue
        if df.empty:
            continue
        total_rows += len(df)
        cols = [c for c in ("open", "high", "low", "close") if c in df.columns]
        if len(cols) < 4:
            offending_files.append(f"{sym}: MISSING_OHLC_COLS")
            continue

        arr = df[cols].to_numpy(dtype=np.float64, copy=False)
        bad_ni = ~np.isfinite(arr).all(axis=1)
        bad_ni_n = int(bad_ni.sum())
        nan_inf_rows += bad_ni_n

        finite_mask = ~bad_ni
        arr_f = arr[finite_mask]
        zn_n = int((arr_f <= 0.0).any(axis=1).sum()) if len(arr_f) else 0
        zero_neg_ohlc += zn_n

        if len(arr_f):
            o, h, l, c = arr_f[:, 0], arr_f[:, 1], arr_f[:, 2], arr_f[:, 3]
            inv_mask = (h < np.maximum(o, c) - 1e-5) | (l > np.minimum(o, c) + 1e-5) | (h < l - 1e-5)
            inv_n = int(inv_mask.sum())
        else:
            inv_n = 0
        inv_violations += inv_n

        dup_n = 0
        if "bar_open_time" in df.columns:
            ts = pd.to_datetime(df["bar_open_time"], utc=True, errors="coerce")
            dup_n = int(ts.duplicated().sum())
            dup_ts_rows += dup_n
            max_ts = ts.dropna().max()
            if max_ts is not None and pd.notna(max_ts):
                d_str = max_ts.strftime("%Y-%m-%d")
                max_date_counts[d_str] = max_date_counts.get(d_str, 0) + 1

            if check_gaps and len(df) >= 2:
                work = df.assign(_ts=ts).sort_values("_ts")
                closes = work["close"].to_numpy(dtype=np.float64, copy=False)
                prev_c = closes[:-1]
                cur_c = closes[1:]
                valid = np.isfinite(prev_c) & np.isfinite(cur_c) & (prev_c > 0) & (cur_c > 0)
                if valid.any():
                    ratios = np.where(valid, (cur_c - prev_c) / prev_c, 0.0)
                    big = np.where(np.abs(ratios) > 0.25)[0]
                    for idx in big:
                        dt_s = work["_ts"].iloc[idx + 1]
                        dt_iso = dt_s.strftime("%Y-%m-%d") if pd.notna(dt_s) else "UNK"
                        gap_events.append(
                            {
                                "symbol": sym,
                                "date": dt_iso,
                                "prev_close": round(float(prev_c[idx]), 2),
                                "close": round(float(cur_c[idx]), 2),
                                "pct_chg": round(float(ratios[idx] * 100.0), 2),
                            }
                        )

        if bad_ni_n or zn_n or inv_n or dup_n:
            offending_files.append(
                f"{sym}: nan_inf={bad_ni_n}, zero_neg={zn_n}, inv={inv_n}, dup={dup_n}"
            )

    gap_events.sort(key=lambda g: abs(g["pct_chg"]), reverse=True)
    return {
        "label": label,
        "files": len(files),
        "rows": total_rows,
        "zero_neg_ohlc": zero_neg_ohlc,
        "nan_inf_rows": nan_inf_rows,
        "dup_ts_rows": dup_ts_rows,
        "inv_violations": inv_violations,
        "offending_files": offending_files[:25],
        "offending_file_count": len(offending_files),
        "gap_count": len(gap_events),
        "top_gaps": gap_events[:20],
        "max_date_counts": dict(sorted(max_date_counts.items(), key=lambda kv: kv[0], reverse=True)[:8]),
    }


def _scan_options_folder(folder: Path) -> dict[str, Any]:
    files = sorted(folder.glob("*.parquet")) if folder.exists() else []
    total_rows = 0
    zero_neg_close = 0
    nan_inf_close = 0
    neg_strike = 0
    dup_keys = 0
    offenders: list[str] = []
    max_dates: dict[str, int] = {}

    for f in files:
        sym = f.stem
        try:
            pf = pq.ParquetFile(f)
            avail = set(pf.schema_arrow.names)
            want = [
                c
                for c in (
                    "snapshot_date",
                    "expiry_date",
                    "strike_price",
                    "option_type",
                    "close",
                    "open",
                    "high",
                    "low",
                    "lot_size",
                )
                if c in avail
            ]
            df = pf.read(columns=want).to_pandas()
        except Exception as exc:
            offenders.append(f"{sym}: READ_ERR({exc})")
            continue
        if df.empty:
            continue
        total_rows += len(df)
        zn_n = 0
        ni_n = 0
        if "close" in df.columns:
            cl = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=np.float64, copy=False)
            ni_n = int((~np.isfinite(cl)).sum())
            zn_n = int((np.isfinite(cl) & (cl <= 0.0)).sum())
            nan_inf_close += ni_n
            zero_neg_close += zn_n
        ns_n = 0
        if "strike_price" in df.columns:
            st = pd.to_numeric(df["strike_price"], errors="coerce").to_numpy(dtype=np.float64, copy=False)
            ns_n = int((np.isfinite(st) & (st <= 0.0)).sum())
            neg_strike += ns_n
        dk_n = 0
        key_cols = [c for c in ("snapshot_date", "expiry_date", "strike_price", "option_type") if c in df.columns]
        if len(key_cols) == 4:
            dk_n = int(df.duplicated(subset=key_cols).sum())
            dup_keys += dk_n
        if "snapshot_date" in df.columns:
            mx = pd.to_datetime(df["snapshot_date"], errors="coerce").dropna().max()
            if mx is not None and pd.notna(mx):
                ds = mx.strftime("%Y-%m-%d")
                max_dates[ds] = max_dates.get(ds, 0) + 1
        if ni_n or zn_n or ns_n or dk_n:
            offenders.append(f"{sym}: nan_inf_cls={ni_n}, <=0_cls={zn_n}, <=0_k={ns_n}, dup_key={dk_n}")

    return {
        "files": len(files),
        "rows": total_rows,
        "zero_neg_close": zero_neg_close,
        "nan_inf_close": nan_inf_close,
        "neg_strike": neg_strike,
        "dup_keys": dup_keys,
        "offender_count": len(offenders),
        "offenders": offenders[:20],
        "max_date_counts": dict(sorted(max_dates.items(), key=lambda kv: kv[0], reverse=True)[:8]),
    }


def _slice_df_closed_le(df: pd.DataFrame, cutoff_utc: pd.Timestamp) -> pd.DataFrame:
    if df is None or df.empty:
        return df
    col = "bar_close_time" if "bar_close_time" in df.columns else "bar_open_time"
    ts = pd.to_datetime(df[col], utc=True)
    return df.loc[ts <= cutoff_utc].reset_index(drop=True)


def _trade_sig(t: SimulatedBacktestTrade) -> tuple[Any, ...]:
    return (
        t.direction,
        t.entry_time_utc,
        t.exit_time_utc,
        round(float(t.entry_price), 4),
        round(float(t.initial_sl), 4),
        round(float(t.lot1_target), 4),
        round(float(t.gross_pnl), 2),
        round(float(t.total_charges), 2),
        round(float(t.net_pnl), 2),
    )


def _load_1d_w_m(segment: str, sym: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    d_df = read_candles("NSE", segment, "1D", sym)
    w_df = read_candles("NSE", segment, "1W", sym)
    m_df = read_candles("NSE", segment, "1M", sym)
    return d_df, w_df, m_df


def _run_causality_checks(symbols: list[str], nifty_df: pd.DataFrame) -> dict[str, Any]:
    engine = BacktestEngine()
    cutoff_1d = pd.Timestamp("2024-12-31T23:59:59+00:00")
    cutoff_1h = pd.Timestamp("2025-06-30T23:59:59+00:00")
    nifty_cut_1d = _slice_df_closed_le(nifty_df, cutoff_1d)
    nifty_cut_1h = _slice_df_closed_le(nifty_df, cutoff_1h)
    reg_full = precompute_regime_arrays(nifty_df)
    reg_cut_1d = precompute_regime_arrays(nifty_cut_1d)
    reg_cut_1h = precompute_regime_arrays(nifty_cut_1h)

    tests: list[dict[str, Any]] = []
    strategies_1d = ("sahil_5param", "master_mtf_custom", "gfs_standard", "gfs_advance")
    for sym in symbols:
        d_df, w_df, mo_df = _load_1d_w_m("FNO", sym)
        if d_df.empty:
            tests.append({"symbol": sym, "strategy": "LOAD", "style": "positional", "pass": False, "detail": "empty 1D"})
            continue

        d_cut = _slice_df_closed_le(d_df, cutoff_1d)
        w_cut = _slice_df_closed_le(w_df, cutoff_1d)
        mo_cut = _slice_df_closed_le(mo_df, cutoff_1d)

        for sk in strategies_1d:
            is_gfs = sk in ("gfs_standard", "gfs_advance")
            tf_t = mo_df if is_gfs else w_df
            tf_m = w_df if is_gfs else d_df
            tc_t = mo_cut if is_gfs else w_cut
            tc_m = w_cut if is_gfs else d_cut
            r_full = engine.run(
                symbol=sym,
                segment="FNO",
                strategy_key=sk,
                style=StyleProfile.POSITIONAL,
                trend_df=tf_t,
                momentum_df=tf_m,
                exec_df=d_df,
                daily_df=d_df,
                weekly_df=w_df if not w_df.empty else None,
                monthly_df=mo_df if not mo_df.empty else None,
                initial_capital=10_000_000.0,
                lot_size=1,
                directions=("LONG",),
                run_mc=False,
                risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                nifty_regime_arrays=reg_full,
                start_date=date(2015, 1, 1),
                end_date=date(2026, 12, 29),
            )
            r_trunc = engine.run(
                symbol=sym,
                segment="FNO",
                strategy_key=sk,
                style=StyleProfile.POSITIONAL,
                trend_df=tc_t,
                momentum_df=tc_m,
                exec_df=d_cut,
                daily_df=d_cut,
                weekly_df=w_cut if not w_cut.empty else None,
                monthly_df=mo_cut if not mo_cut.empty else None,
                initial_capital=10_000_000.0,
                lot_size=1,
                directions=("LONG",),
                run_mc=False,
                risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                nifty_regime_arrays=reg_cut_1d,
                start_date=date(2015, 1, 1),
                end_date=date(2024, 12, 31),
            )
            full_closed = [
                _trade_sig(tr)
                for tr in r_full.list_of_trades
                if pd.Timestamp(tr.exit_time_utc) <= cutoff_1d
            ]
            trunc_closed = [
                _trade_sig(tr)
                for tr in r_trunc.list_of_trades
                if pd.Timestamp(tr.exit_time_utc) <= cutoff_1d
            ]
            ok = full_closed == trunc_closed
            tests.append(
                {
                    "symbol": sym,
                    "strategy": sk,
                    "style": "positional(1D)",
                    "trades_compared": len(trunc_closed),
                    "full_trades_le_cut": len(full_closed),
                    "pass": ok,
                    "detail": "EXACT_MATCH" if ok else f"DIFF full={len(full_closed)} trunc={len(trunc_closed)}",
                }
            )

        del d_df, w_df, mo_df, d_cut, w_cut, mo_cut
        gc.collect()

    # Also check SWING_CORE (1H) on first 5 symbols
    for sym in symbols[:5]:
        try:
            t_df, m_df, e_df, eod_fb, d_df, w_df, mo_df = _load_mtf_frames(
                exchange="NSE", segment="FNO", symbol=sym, style=StyleProfile.SWING_CORE
            )
        except Exception as exc:
            tests.append(
                {"symbol": sym, "strategy": "LOAD_1H", "style": "swing_core(1H)", "pass": False, "detail": str(exc)}
            )
            continue
        if e_df.empty or eod_fb:
            continue
        t_cut = _slice_df_closed_le(t_df, cutoff_1h)
        m_cut = _slice_df_closed_le(m_df, cutoff_1h)
        e_cut = _slice_df_closed_le(e_df, cutoff_1h)
        d_cut = _slice_df_closed_le(d_df, cutoff_1h) if d_df is not None else None
        w_cut = _slice_df_closed_le(w_df, cutoff_1h) if w_df is not None else None
        mo_cut = _slice_df_closed_le(mo_df, cutoff_1h) if mo_df is not None else None
        for sk in ("sahil_5param", "master_mtf_custom"):
            r_full = engine.run(
                symbol=sym,
                segment="FNO",
                strategy_key=sk,
                style=StyleProfile.SWING_CORE,
                trend_df=t_df,
                momentum_df=m_df,
                exec_df=e_df,
                daily_df=d_df,
                weekly_df=w_df,
                monthly_df=mo_df,
                initial_capital=10_000_000.0,
                lot_size=1,
                directions=("LONG",),
                run_mc=False,
                risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                nifty_regime_arrays=reg_full,
                start_date=date(2020, 1, 1),
                end_date=date(2026, 12, 24),
            )
            r_trunc = engine.run(
                symbol=sym,
                segment="FNO",
                strategy_key=sk,
                style=StyleProfile.SWING_CORE,
                trend_df=t_cut,
                momentum_df=m_cut,
                exec_df=e_cut,
                daily_df=d_cut,
                weekly_df=w_cut,
                monthly_df=mo_cut,
                initial_capital=10_000_000.0,
                lot_size=1,
                directions=("LONG",),
                run_mc=False,
                risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                nifty_regime_arrays=reg_cut_1h,
                start_date=date(2020, 1, 1),
                end_date=date(2025, 6, 30),
            )
            full_closed = [
                _trade_sig(tr)
                for tr in r_full.list_of_trades
                if pd.Timestamp(tr.exit_time_utc) <= cutoff_1h
            ]
            trunc_closed = [
                _trade_sig(tr)
                for tr in r_trunc.list_of_trades
                if pd.Timestamp(tr.exit_time_utc) <= cutoff_1h
            ]
            ok = full_closed == trunc_closed
            tests.append(
                {
                    "symbol": sym,
                    "strategy": sk,
                    "style": "swing_core(1H)",
                    "trades_compared": len(trunc_closed),
                    "full_trades_le_cut": len(full_closed),
                    "pass": ok,
                    "detail": "EXACT_MATCH" if ok else f"DIFF full={len(full_closed)} trunc={len(trunc_closed)}",
                }
            )
        del t_df, m_df, e_df, d_df, w_df, mo_df, t_cut, m_cut, e_cut, d_cut, w_cut, mo_cut
        gc.collect()

    clear_parquet_cache()
    passed = sum(1 for t in tests if t["pass"])
    return {"total": len(tests), "passed": passed, "failed": len(tests) - passed, "rows": tests}


def _run_accounting_checks(symbols: list[str], nifty_df: pd.DataFrame) -> dict[str, Any]:
    engine = BacktestEngine()
    cost_engine = IndianCostEngine()
    lot_map = get_fno_lot_map()
    lot_resolver = HistoricalFnoLotResolver()
    reg = precompute_regime_arrays(nifty_df)

    yaml_raw = yaml.safe_load((REPO_ROOT / "config" / "cost_schedules.yaml").read_text(encoding="utf-8"))
    sched_2026 = yaml_raw["schedules"][-1]

    seg_stats: dict[str, dict[str, Any]] = {
        "CASH": {"trades": 0, "max_diff": 0.0, "total_gross": 0.0, "total_chg": 0.0, "total_roll": 0.0, "total_net": 0.0},
        "FNO": {"trades": 0, "max_diff": 0.0, "total_gross": 0.0, "total_chg": 0.0, "total_roll": 0.0, "total_net": 0.0},
        "OPTIONS": {"trades": 0, "max_diff": 0.0, "total_gross": 0.0, "total_chg": 0.0, "total_roll": 0.0, "total_net": 0.0},
    }

    for sym in symbols:
        # CASH
        try:
            d_df, w_df, mo_df = _load_1d_w_m("CASH", sym)
            if not d_df.empty:
                rep_c = engine.run(
                    symbol=sym,
                    segment="CASH",
                    strategy_key="gfs_standard",
                    style=StyleProfile.POSITIONAL,
                    trend_df=mo_df,
                    momentum_df=w_df,
                    exec_df=d_df,
                    daily_df=d_df,
                    weekly_df=w_df if not w_df.empty else None,
                    monthly_df=mo_df if not mo_df.empty else None,
                    initial_capital=10_000_000.0,
                    lot_size=1,
                    directions=("LONG",),
                    simulate_fno_rollover=False,
                    run_mc=False,
                    risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                    nifty_regime_arrays=reg,
                    start_date=date(2020, 1, 1),
                    end_date=date(2026, 12, 29),
                )
                for tr in rep_c.list_of_trades:
                    diff = abs(round(tr.gross_pnl - tr.total_charges, 2) - round(tr.net_pnl, 2))
                    s = seg_stats["CASH"]
                    s["trades"] += 1
                    s["max_diff"] = max(s["max_diff"], diff)
                    s["total_gross"] += tr.gross_pnl
                    s["total_chg"] += tr.total_charges
                    s["total_roll"] += tr.rollover_slippage
                    s["total_net"] += tr.net_pnl
            del d_df, w_df, mo_df
        except Exception:
            pass

        # FNO + OPTIONS
        try:
            d_df, w_df, mo_df = _load_1d_w_m("FNO", sym)
            if not d_df.empty:
                lot_entry = lot_map.get(sym)
                sym_lot = int(lot_entry.get("lot_size", 1)) if isinstance(lot_entry, dict) else int(lot_entry or 1)
                rep_f = engine.run(
                    symbol=sym,
                    segment="FNO",
                    strategy_key="gfs_standard",
                    style=StyleProfile.POSITIONAL,
                    trend_df=mo_df,
                    momentum_df=w_df,
                    exec_df=d_df,
                    daily_df=d_df,
                    weekly_df=w_df if not w_df.empty else None,
                    monthly_df=mo_df if not mo_df.empty else None,
                    initial_capital=10_000_000.0,
                    lot_size=sym_lot,
                    directions=("LONG",),
                    simulate_fno_rollover=True,
                    historical_lot_mode="historical",
                    lot_size_resolver=lot_resolver.make_symbol_resolver(sym, sym_lot),
                    cash_fallback_on_oversized=False,
                    run_mc=False,
                    risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                    nifty_regime_arrays=reg,
                    start_date=date(2020, 1, 1),
                    end_date=date(2026, 12, 29),
                )
                for tr in rep_f.list_of_trades:
                    diff = abs(round(tr.gross_pnl - tr.total_charges, 2) - round(tr.net_pnl, 2))
                    s = seg_stats["FNO"]
                    s["trades"] += 1
                    s["max_diff"] = max(s["max_diff"], diff)
                    s["total_gross"] += tr.gross_pnl
                    s["total_chg"] += tr.total_charges
                    s["total_roll"] += tr.rollover_slippage
                    s["total_net"] += tr.net_pnl

                opt_df = read_options_history(sym, exchange="NSE", segment="FNO")
                if not opt_df.empty and rep_f.list_of_trades:
                    opt_rep = run_options_backtest(
                        rep_f,
                        config=OptionsBacktestConfig(
                            strike_tier="ATM",
                            min_entry_dte=15,
                            forced_exit_dte=2,
                            option_slippage_pct=1.0,
                            max_capital_per_trade_pct=10.0,
                            max_entry_ivp=None,
                        ),
                        style_profile=StyleProfile.POSITIONAL,
                        strategy_key="gfs_standard",
                        default_lot_size=sym_lot,
                        initial_capital=10_000_000.0,
                        risk_capital_mode=RiskCapitalMode.DEDICATED_RISK,
                        run_mc=False,
                        cost_engine=cost_engine,
                        options_df=opt_df,
                        daily_df=d_df,
                    )
                    for tr in opt_rep.list_of_trades:
                        diff = abs(round(tr.gross_pnl - tr.total_charges, 2) - round(tr.net_pnl, 2))
                        s = seg_stats["OPTIONS"]
                        s["trades"] += 1
                        s["max_diff"] = max(s["max_diff"], diff)
                        s["total_gross"] += tr.gross_pnl
                        s["total_chg"] += tr.total_charges
                        s["total_roll"] += tr.rollover_slippage
                        s["total_net"] += tr.net_pnl
                del opt_df
            del d_df, w_df, mo_df
        except Exception as exc:
            print(f"[P1] WARN FNO/OPT accounting {sym}: {exc}")
        gc.collect()

    clear_parquet_cache()
    return {
        "effective_from": sched_2026["effective_from"],
        "segments_yaml": sched_2026["segments"],
        "options_default_cfg_slippage_pct": OptionsBacktestConfig().option_slippage_pct,
        "reconciliation": seg_stats,
    }


def _static_bug_scan() -> dict[str, Any]:
    targets = [
        REPO_ROOT / "backend" / "app" / "strategy",
        REPO_ROOT / "backend" / "app" / "backtest",
        REPO_ROOT / "backend" / "app" / "routers",
        REPO_ROOT / "backend" / "app" / "indicators",
    ]
    silent_excepts: list[str] = []
    hardcoded_paths: list[str] = []
    groww_leaks: list[str] = []
    module_dicts: list[str] = []
    path_pat = re.compile(r'(["\'])(?:[A-Za-z]:\\|/Users/|/home/)')

    for folder in targets:
        for py in sorted(folder.rglob("*.py")):
            rel = str(py.relative_to(REPO_ROOT)).replace("\\", "/")
            src = py.read_text(encoding="utf-8", errors="ignore")
            try:
                tree = ast.parse(src, filename=rel)
            except SyntaxError:
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler):
                    body = node.body
                    is_silent = len(body) == 1 and isinstance(body[0], (ast.Pass, ast.Continue))
                    if is_silent:
                        exc_name = ast.unparse(node.type) if node.type else "BARE_EXCEPT"
                        silent_excepts.append(f"`{rel}:{node.lineno}` — `except {exc_name}: {type(body[0]).__name__.lower()}`")
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    mod = getattr(node, "module", "") or ""
                    names = [a.name for a in node.names]
                    if "growwapi" in mod or "growwapi" in names:
                        groww_leaks.append(f"`{rel}:{node.lineno}`")

            # Module-level mutable dict declarations (potential unbounded cache check)
            for stmt in tree.body:
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    ann_s = ast.unparse(stmt.annotation) if stmt.annotation else ""
                    if ann_s.startswith("dict[") and stmt.target.id.isupper() and "CACHE" in stmt.target.id:
                        module_dicts.append(f"`{rel}:{stmt.lineno}` — `{stmt.target.id}: {ann_s}`")
                elif isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Dict):
                    for tgt in stmt.targets:
                        if isinstance(tgt, ast.Name) and "CACHE" in tgt.id.upper():
                            module_dicts.append(f"`{rel}:{stmt.lineno}` — `{tgt.id} = {{...}}`")

            for i, line in enumerate(src.splitlines(), start=1):
                if path_pat.search(line) and "example" not in line.lower():
                    hardcoded_paths.append(f"`{rel}:{i}` — `{line.strip()[:90]}`")

    # Also check metrics.py edge case: wins>0, losses==0
    metrics_py = REPO_ROOT / "backend" / "app" / "backtest" / "metrics.py"
    metrics_note = "unknown"
    if metrics_py.exists():
        msrc = metrics_py.read_text(encoding="utf-8", errors="ignore")
        if "profit_factor = (sum_wins / sum_losses_abs) if sum_losses_abs > 0.0 else None" in msrc:
            metrics_note = "profit_factor returns None (not inf or 0.0) when sum_losses_abs == 0.0 (metrics.py:104)"
        else:
            metrics_note = "Inspect metrics.py profit_factor formula manually."

    # Check if live broker order keywords exist in routers/backtest/strategy
    order_hits: list[str] = []
    order_pat = re.compile(r"\b(place_order|modify_order|cancel_order)\s*\(")
    for folder in targets:
        for py in sorted(folder.rglob("*.py")):
            rel = str(py.relative_to(REPO_ROOT)).replace("\\", "/")
            for i, line in enumerate(py.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                if order_pat.search(line) and not line.strip().startswith("#"):
                    order_hits.append(f"`{rel}:{i}` — `{line.strip()[:80]}`")

    return {
        "silent_excepts": silent_excepts,
        "hardcoded_paths": hardcoded_paths,
        "groww_leaks": groww_leaks,
        "module_caches": module_dicts,
        "metrics_note": metrics_note,
        "live_order_hits": order_hits,
    }


def _check_sqlite_health() -> dict[str, Any]:
    db_path = DATA_DIR / "quantpulse.db"
    if not db_path.exists():
        return {"exists": False}
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        ic = conn.execute("PRAGMA integrity_check;").fetchall()
        fk = conn.execute("PRAGMA foreign_key_check;").fetchall()
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        counts: dict[str, int] = {}
        for t in tables:
            counts[t] = int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
        sh = []
        if "symbol_health" in tables:
            sh = conn.execute("SELECT status, COUNT(*) FROM symbol_health GROUP BY status").fetchall()
        return {
            "exists": True,
            "integrity_check": [r[0] for r in ic],
            "fk_violations": len(fk),
            "table_counts": counts,
            "symbol_health": sh,
        }
    finally:
        conn.close()


def main() -> int:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    print("[P1] Scanning real Parquet lake...")
    ohlcv_scans = [
        _scan_ohlcv_folder(DATA_DIR / "parquet" / "NSE" / "CASH" / "1D", "NSE/CASH/1D", check_gaps=True),
        _scan_ohlcv_folder(DATA_DIR / "parquet" / "NSE" / "CASH" / "1H", "NSE/CASH/1H", check_gaps=False),
        _scan_ohlcv_folder(DATA_DIR / "parquet" / "NSE" / "CASH" / "15m", "NSE/CASH/15m", check_gaps=False),
        _scan_ohlcv_folder(DATA_DIR / "parquet" / "NSE" / "FNO" / "1D", "NSE/FNO/1D", check_gaps=True),
        _scan_ohlcv_folder(DATA_DIR / "parquet" / "NSE" / "FNO" / "1H", "NSE/FNO/1H", check_gaps=False),
        _scan_ohlcv_folder(DATA_DIR / "parquet" / "NSE" / "FNO" / "15m", "NSE/FNO/15m", check_gaps=False),
    ]
    opt_scan = _scan_options_folder(DATA_DIR / "options" / "NSE" / "FNO")

    # Identify liquid symbols that actually exist in NSE/FNO/1D
    fno_syms = {p.stem.upper() for p in (DATA_DIR / "parquet" / "NSE" / "FNO" / "1D").glob("*.parquet")}
    chosen_syms = [s for s in LIQUID_CANDIDATES if s in fno_syms]
    if len(chosen_syms) < 10:
        for s in sorted(fno_syms):
            if s not in chosen_syms and s not in {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "NIFTYFPI"}:
                chosen_syms.append(s)
            if len(chosen_syms) >= 10:
                break

    print(f"[P1] Running causality prefix-truncation on {len(chosen_syms)} real symbols: {chosen_syms}")
    nifty_df = load_nifty_daily_regime_df()
    causality = _run_causality_checks(chosen_syms, nifty_df)

    print("[P1] Running exact accounting reconciliation across Cash / Futures / Options...")
    accounting = _run_accounting_checks(chosen_syms, nifty_df)

    print("[P1] Running static AST & hygiene scan...")
    static_scan = _static_bug_scan()
    sqlite_info = _check_sqlite_health()

    # Check which CASH/1D files are at 2026-12-30 vs 2026-12-29
    cash_1d_max = ohlcv_scans[0]["max_date_counts"]
    fno_1d_max = ohlcv_scans[3]["max_date_counts"]

    # Build Markdown report dynamically
    now_iso = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# Pillar 1 — Code, Causality & Real Data Hygiene Audit",
        "",
        f"- **Generated:** `{now_iso}`",
        f"- **Causality Prefix-Truncation:** **{causality['passed']}/{causality['total']} PASS** (`failed={causality['failed']}`)",
        f"- **Accounting Max Abs Diff:** CASH=`{accounting['reconciliation']['CASH']['max_diff']:.6f}`, "
        f"FNO=`{accounting['reconciliation']['FNO']['max_diff']:.6f}`, "
        f"OPTIONS=`{accounting['reconciliation']['OPTIONS']['max_diff']:.6f}`",
        f"- **Live `growwapi` Imports Outside `groww_adapter.py`:** `{len(static_scan['groww_leaks'])}`",
        f"- **SQLite Integrity Check:** `{sqlite_info.get('integrity_check')}` (`fk_violations={sqlite_info.get('fk_violations')}`)",
        "",
        "## 1. Real Data Lake Integrity Scan",
        "",
        "| Segment/TF | Files | Rows | <=0 OHLC | NaN/Inf | Dup TS | OHLC Inv Viol | >25% 1D Gaps | Offending Files |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in ohlcv_scans:
        lines.append(
            f"| `{s['label']}` | {s['files']} | {s['rows']:,} | {s['zero_neg_ohlc']} | {s['nan_inf_rows']} "
            f"| {s['dup_ts_rows']} | {s['inv_violations']} | {s['gap_count']} | {s['offending_file_count']} |"
        )
    lines.extend(
        [
            "",
            f"- **`NSE/CASH/1D` Max Date Distribution (Top):** `{cash_1d_max}`",
            f"- **`NSE/FNO/1D` Max Date Distribution (Top):** `{fno_1d_max}`",
            "",
            "### Options Lake (`data/options/NSE/FNO`)",
            "",
            f"- Files: `{opt_scan['files']}` | Rows: `{opt_scan['rows']:,}` | `<=0` close: `{opt_scan['zero_neg_close']}` "
            f"| `NaN/Inf` close: `{opt_scan['nan_inf_close']}` | `<=0` strike: `{opt_scan['neg_strike']}` "
            f"| Duplicate keys: `{opt_scan['dup_keys']}` | Offending files: `{opt_scan['offender_count']}`",
            f"- Max Date Distribution (Top): `{opt_scan['max_date_counts']}`",
        ]
    )
    if opt_scan["offenders"]:
        lines.append("- Top Options Offenders:")
        for off in opt_scan["offenders"][:10]:
            lines.append(f"  - `{off}`")

    for s in ohlcv_scans:
        if s["offending_files"]:
            lines.extend(["", f"### Offending OHLCV Files — `{s['label']}` (up to 25 of {s['offending_file_count']})", ""])
            for off in s["offending_files"]:
                lines.append(f"- `{off}`")
        if s["top_gaps"]:
            lines.extend(["", f"### Top >25% 1D Overnight Gaps — `{s['label']}` (total `{s['gap_count']}`)", "", "| Symbol | Date | Prev Close | Close | % Change |", "|---|---|---:|---:|---:|"])
            for g in s["top_gaps"][:15]:
                lines.append(f"| `{g['symbol']}` | `{g['date']}` | {g['prev_close']:.2f} | {g['close']:.2f} | {g['pct_chg']:+.2f}% |")

    lines.extend(
        [
            "",
            "### Read-Only SQLite Health (`data/quantpulse.db`)",
            "",
            f"- Integrity: `{sqlite_info.get('integrity_check')}` | Foreign Key Violations: `{sqlite_info.get('fk_violations')}`",
            f"- Symbol Health Distribution: `{sqlite_info.get('symbol_health')}`",
            f"- Table Row Counts: `{sqlite_info.get('table_counts')}`",
            "",
            "## 2. Prefix-Truncation Look-Ahead & Causality Verification",
            "",
            f"Tested on **{len(chosen_syms)} real liquid symbols**: `{', '.join(chosen_syms)}` "
            "(`1D` cutoff `2024-12-31`, `1H` cutoff `2025-06-30`). All input frames (`exec`, `daily`, `weekly`, `monthly`, `NIFTY`) truncated strictly to `bar_close_time <= T_cut`.",
            "",
            "| Symbol | Strategy | Style | Closed Trades <= Cut | Full <= Cut | Result |",
            "|---|---|---|---:|---:|---|",
        ]
    )
    for r in causality["rows"]:
        lines.append(
            f"| `{r['symbol']}` | `{r['strategy']}` | `{r['style']}` | {r.get('trades_compared', 0)} "
            f"| {r.get('full_trades_le_cut', 0)} | {'PASS' if r['pass'] else 'FAIL'} ({r['detail']}) |"
        )

    segs_y = accounting["segments_yaml"]
    lines.extend(
        [
            "",
            "## 3. April 1, 2026 Cost Schedule & Accounting Reconciliation",
            "",
            f"- Loaded `config/cost_schedules.yaml` `effective_from={accounting['effective_from']}`:",
            f"  - `cash_delivery`: STT buy `{segs_y['cash_delivery']['stt']['buy_pct']*100:.3f}%`, sell `{segs_y['cash_delivery']['stt']['sell_pct']*100:.3f}%`, DP `₹{segs_y['cash_delivery']['dp_charges']['per_sell_scrip']:.2f}` + `{segs_y['cash_delivery']['dp_charges']['gst_on_dp_pct']*100:.0f}%` GST (`₹{segs_y['cash_delivery']['dp_charges']['per_sell_scrip']*(1+segs_y['cash_delivery']['dp_charges']['gst_on_dp_pct']):.2f}`/sell), default slippage `{segs_y['cash_delivery']['slippage']['default_value']} {segs_y['cash_delivery']['slippage']['default_mode']}`",
            f"  - `equity_futures`: STT sell `{segs_y['equity_futures']['stt']['sell_pct']*100:.3f}%`, brokerage flat `₹{segs_y['equity_futures']['brokerage']['flat_per_order']:.2f}`, default slippage `{segs_y['equity_futures']['slippage']['default_value']} {segs_y['equity_futures']['slippage']['default_mode']}`",
            f"  - `equity_options`: STT sell `{segs_y['equity_options']['stt']['sell_pct']*100:.3f}%`, `cost_schedules.yaml` default slippage `{segs_y['equity_options']['slippage']['default_value']*100:.2f}%` vs `OptionsBacktestConfig.option_slippage_pct` default **`{accounting['options_default_cfg_slippage_pct']:.2f}%`** (documented config mismatch — backtest engine applies `1.0%` per side directly to fills and passes `0.0` to `IndianCostEngine`)",
            "",
            "| Segment | Real Trades | Gross PnL (₹) | Total Charges (₹) | Rollover Slip (₹, in Gross) | Net PnL (₹) | Max `|round(G-C,2)-N|` |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for seg_k in ("CASH", "FNO", "OPTIONS"):
        st = accounting["reconciliation"][seg_k]
        lines.append(
            f"| `{seg_k}` | {st['trades']} | {st['total_gross']:,.2f} | {st['total_chg']:,.2f} "
            f"| {st['total_roll']:,.2f} | {st['total_net']:,.2f} | `{st['max_diff']:.6f}` |"
        )

    lines.extend(
        [
            "",
            "## 4. Static Bug, Edge-Case & Architecture Scan",
            "",
            f"- **12-Metric `profit_factor` edge case:** {static_scan['metrics_note']}",
            f"- **`growwapi` imports outside `groww_adapter.py`:** `{len(static_scan['groww_leaks'])}` "
            f"{static_scan['groww_leaks'][:5] if static_scan['groww_leaks'] else ''}",
            f"- **Direct live order calls (`place_order`/`modify_order`/`cancel_order`) in scanned dirs:** `{len(static_scan['live_order_hits'])}`",
            f"- **Hardcoded OS paths (`D:\\`, `C:\\`, `/Users/`, `/home/`):** `{len(static_scan['hardcoded_paths'])}`",
            f"- **Module-level `*CACHE*` dict declarations:** `{len(static_scan['module_caches'])}`",
            f"- **Silent exception handlers (`except ...: pass/continue`):** `{len(static_scan['silent_excepts'])}`",
        ]
    )
    if static_scan["live_order_hits"]:
        lines.extend(["", "### Live Order Call Hits", ""])
        lines.extend(f"- {h}" for h in static_scan["live_order_hits"])
    if static_scan["hardcoded_paths"]:
        lines.extend(["", "### Hardcoded Local Paths", ""])
        lines.extend(f"- {h}" for h in static_scan["hardcoded_paths"][:20])
    if static_scan["module_caches"]:
        lines.extend(["", "### Module-Level Cache Dicts (RAM Review)", ""])
        lines.extend(f"- {h}" for h in static_scan["module_caches"])
    if static_scan["silent_excepts"]:
        lines.extend(["", f"### Silent Exception Handlers (showing up to 30 of {len(static_scan['silent_excepts'])})", ""])
        lines.extend(f"- {h}" for h in static_scan["silent_excepts"][:30])

    out_path = REPORTS_DIR / "01_CODE_CAUSALITY_DATA_AUDIT.md"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[P1] Wrote {out_path} ({len(lines)} lines)")
    return 0 if causality["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
