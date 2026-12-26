"""Strictly causal NIFTY 50 Daily EMA(50)/EMA(200) Index Regime Gate (V2.2a.1).

Single Responsibility (`AGENT-013`):
Load NIFTY 50 `1D` candles once per scan/backtest and evaluate whether prior
strictly closed index bars satisfy:
- LONG:  Close > EMA(50) AND Close > EMA(200)
- SHORT: Close < EMA(50) AND Close < EMA(200)

Fails open with explicit status (`REGIME_WARMUP_OR_UNAVAILABLE`) when index
history is missing or in EMA(200) warmup so isolated symbol tests never crash.
"""

from __future__ import annotations

from typing import Any, Literal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from backend.app.indicators.technical import ema
from backend.app.storage.duckdb_client import shared_live_connection
from backend.app.storage.parquet_store import parquet_path

_IST = ZoneInfo("Asia/Kolkata")

RegimeGateMode = Literal["off", "ema_50_200", "ema_20_50_200"]

RegimeArrays = tuple[
    NDArray[np.int64],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.float64],
]


def _empty_regime_arrays() -> RegimeArrays:
    return (
        np.empty(0, dtype="int64"),
        np.empty(0, dtype=np.float64),
        np.empty(0, dtype=np.float64),
        np.empty(0, dtype=np.float64),
        np.empty(0, dtype=np.float64),
    )


def _prepare_closed_daily(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    closed = (
        df[df["is_closed"].astype(bool)].copy()
        if "is_closed" in df.columns
        else df.copy()
    )
    if closed.empty:
        return closed
    return closed.sort_values("bar_close_time").reset_index(drop=True)


def load_nifty_daily_regime_df(exchange: str = "NSE") -> pd.DataFrame:
    """Load NIFTY 50 `1D` candles once from Parquet via shared LIVE DuckDB."""
    path = parquet_path(exchange, "FNO", "1D", "NIFTY")
    if not path.is_file():
        path = parquet_path(exchange, "CASH", "1D", "NIFTY")
    if not path.is_file():
        return pd.DataFrame()
    try:
        with shared_live_connection() as conn:
            df = conn.execute(
                "SELECT * FROM read_parquet(?) ORDER BY bar_open_time ASC",
                [str(path.resolve())],
            ).fetchdf()
    except Exception:
        return pd.DataFrame()
    return df


def precompute_regime_arrays(nifty_daily_df: pd.DataFrame | None) -> RegimeArrays:
    """Precompute closed-bar UTC close timestamps, Close, EMA(20), EMA(50), and EMA(200)."""
    if nifty_daily_df is None or nifty_daily_df.empty:
        return _empty_regime_arrays()
    closed = _prepare_closed_daily(nifty_daily_df)
    if closed.empty:
        return _empty_regime_arrays()
    close_ns = (
        pd.to_datetime(closed["bar_close_time"], utc=True)
        .dt.as_unit("ns")
        .astype("int64")
        .to_numpy()
    )
    close_arr = closed["close"].to_numpy(dtype=np.float64)
    ema20_arr = (
        ema(closed["close"], 20).to_numpy(dtype=np.float64)
        if len(closed) >= 20
        else np.full(len(closed), np.nan, dtype=np.float64)
    )
    ema50_arr = (
        ema(closed["close"], 50).to_numpy(dtype=np.float64)
        if len(closed) >= 50
        else np.full(len(closed), np.nan, dtype=np.float64)
    )
    ema200_arr = (
        ema(closed["close"], 200).to_numpy(dtype=np.float64)
        if len(closed) >= 200
        else np.full(len(closed), np.nan, dtype=np.float64)
    )
    return close_ns, close_arr, ema20_arr, ema50_arr, ema200_arr


def evaluate_regime_arrays_vectorized(
    exec_close_ns: NDArray[np.int64],
    arrays: RegimeArrays | None,
    mode: RegimeGateMode = "ema_50_200",
) -> tuple[NDArray[np.bool_], NDArray[np.bool_]]:
    """Vectorized strictly causal regime gate masks for all exec bar close timestamps.

    Matches `evaluate_regime_at(..., direction, mode)` element-for-element,
    failing open (`True`) when index history is missing or in EMA warmup.
    """
    n = len(exec_close_ns)
    if n == 0:
        empty = np.empty(0, dtype=bool)
        return empty, empty
    long_ok = np.ones(n, dtype=bool)
    short_ok = np.ones(n, dtype=bool)
    if mode == "off" or arrays is None:
        return long_ok, short_ok
    close_ns, close_arr, ema20_arr, ema50_arr, ema200_arr = arrays
    if len(close_ns) == 0:
        return long_ok, short_ok

    idx = np.searchsorted(close_ns, exec_close_ns, side="right") - 1
    in_range = idx >= 0
    safe_idx = np.where(in_range, idx, 0)
    c_vals = close_arr[safe_idx]
    e20_vals = ema20_arr[safe_idx]
    e50_vals = ema50_arr[safe_idx]
    e200_vals = ema200_arr[safe_idx]

    ready = (
        in_range
        & np.isfinite(c_vals)
        & np.isfinite(e50_vals)
        & np.isfinite(e200_vals)
    )
    if mode == "ema_20_50_200":
        ready &= np.isfinite(e20_vals)
        long_pass = (c_vals > e20_vals) & (e20_vals > e50_vals) & (c_vals > e200_vals)
        short_pass = (c_vals < e20_vals) & (e20_vals < e50_vals) & (c_vals < e200_vals)
    else:
        long_pass = (c_vals > e50_vals) & (c_vals > e200_vals)
        short_pass = (c_vals < e50_vals) & (c_vals < e200_vals)

    long_ok[ready] = long_pass[ready]
    short_ok[ready] = short_pass[ready]
    return long_ok, short_ok


def evaluate_regime_at(
    ts_ns: int,
    arrays: RegimeArrays | None,
    direction: Literal["LONG", "SHORT"] | str,
    mode: RegimeGateMode = "ema_50_200",
) -> tuple[bool, str]:
    """Evaluate strictly causal NIFTY 50 regime gate at UTC ``ts_ns``."""
    if mode == "off":
        return True, "BYPASSED"
    if arrays is None:
        return True, "REGIME_WARMUP_OR_UNAVAILABLE"
    close_ns, close_arr, ema20_arr, ema50_arr, ema200_arr = arrays
    if len(close_ns) == 0:
        return True, "REGIME_WARMUP_OR_UNAVAILABLE"
    idx = int(np.searchsorted(close_ns, ts_ns, side="right")) - 1
    if (
        idx < 0
        or not np.isfinite(close_arr[idx])
        or not np.isfinite(ema50_arr[idx])
        or not np.isfinite(ema200_arr[idx])
        or (mode == "ema_20_50_200" and not np.isfinite(ema20_arr[idx]))
    ):
        return True, "REGIME_WARMUP_OR_UNAVAILABLE"

    c_val = float(close_arr[idx])
    e20 = float(ema20_arr[idx])
    e50 = float(ema50_arr[idx])
    e200 = float(ema200_arr[idx])
    if mode == "ema_20_50_200":
        if direction == "LONG":
            if c_val > e20 and e20 > e50 and c_val > e200:
                return True, "REGIME_OK"
            return False, "NIFTY_NOT_IN_EXPANSION"
        if c_val < e20 and e20 < e50 and c_val < e200:
            return True, "REGIME_OK"
        return False, "NIFTY_NOT_IN_DOWNTREND"

    if direction == "LONG":
        if c_val > e50 and c_val > e200:
            return True, "REGIME_OK"
        return False, "NIFTY_BELOW_EMA50_OR_200"
    if c_val < e50 and c_val < e200:
        return True, "REGIME_OK"
    return False, "NIFTY_ABOVE_EMA50_OR_200"


def get_latest_nifty_regime_status(
    nifty_daily_df: pd.DataFrame | None,
) -> dict[str, Any]:
    """Return latest closed-bar NIFTY 50 regime snapshot for Screener status strip."""
    close_ns, close_arr, ema20_arr, ema50_arr, ema200_arr = precompute_regime_arrays(
        nifty_daily_df
    )
    if len(close_ns) == 0:
        return {
            "status": "UNAVAILABLE",
            "close": None,
            "ema20": None,
            "ema50": None,
            "ema200": None,
            "expansion_bull": False,
            "expansion_bear": False,
            "as_of_date": None,
        }
    last = len(close_ns) - 1
    c_val = float(close_arr[last])
    e20 = float(ema20_arr[last])
    e50 = float(ema50_arr[last])
    e200 = float(ema200_arr[last])
    as_of_dt = pd.Timestamp(int(close_ns[last]), tz="UTC").tz_convert(_IST)
    as_of_date = as_of_dt.strftime("%Y-%m-%d")
    if not (np.isfinite(c_val) and np.isfinite(e50) and np.isfinite(e200)):
        return {
            "status": "UNAVAILABLE",
            "close": round(c_val, 2) if np.isfinite(c_val) else None,
            "ema20": round(e20, 2) if np.isfinite(e20) else None,
            "ema50": round(e50, 2) if np.isfinite(e50) else None,
            "ema200": round(e200, 2) if np.isfinite(e200) else None,
            "expansion_bull": False,
            "expansion_bear": False,
            "as_of_date": as_of_date,
        }
    expansion_bull = bool(np.isfinite(e20) and c_val > e20 and e20 > e50 and c_val > e200)
    expansion_bear = bool(np.isfinite(e20) and c_val < e20 and e20 < e50 and c_val < e200)
    if c_val > e50 and c_val > e200:
        status = "BULL"
    elif c_val < e50 and c_val < e200:
        status = "BEAR"
    else:
        status = "NEUTRAL"
    return {
        "status": status,
        "close": round(c_val, 2),
        "ema20": round(e20, 2) if np.isfinite(e20) else None,
        "ema50": round(e50, 2),
        "ema200": round(e200, 2),
        "expansion_bull": expansion_bull,
        "expansion_bear": expansion_bear,
        "as_of_date": as_of_date,
    }
