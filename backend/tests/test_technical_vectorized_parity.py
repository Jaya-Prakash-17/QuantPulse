"""Parity tests for vectorized indicators vs. reference pure-Python loops (V2.5.1 OPT-1)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from backend.app.indicators.technical import adx_dmi, atr, ema, rsi, wilder_rma


def _first_valid_start(vals: np.ndarray, length: int) -> int | None:
    run = 0
    for idx, val in enumerate(vals):
        if np.isfinite(val):
            run += 1
            if run == length:
                return idx - length + 1
        else:
            run = 0
    return None


def _ref_ema(series: pd.Series, period: int) -> np.ndarray:
    vals = series.astype(float).to_numpy(dtype=np.float64, copy=False)
    out = np.full(len(vals), np.nan, dtype=np.float64)
    start = _first_valid_start(vals, period)
    if start is None:
        return out
    seed_end = start + period
    prev = float(np.mean(vals[start:seed_end]))
    out[seed_end - 1] = prev
    alpha = 2.0 / (period + 1.0)
    for i in range(seed_end, len(vals)):
        if np.isnan(vals[i]):
            out[i] = np.nan
        else:
            prev = alpha * vals[i] + (1.0 - alpha) * prev
            out[i] = prev
    return out


def _ref_wilder_rma(series: pd.Series, period: int) -> np.ndarray:
    vals = series.astype(float).to_numpy(dtype=np.float64, copy=False)
    out = np.full(len(vals), np.nan, dtype=np.float64)
    start = _first_valid_start(vals, period)
    if start is None:
        return out
    seed_end = start + period
    prev = float(np.mean(vals[start:seed_end]))
    out[seed_end - 1] = prev
    for i in range(seed_end, len(vals)):
        if np.isnan(vals[i]):
            out[i] = np.nan
        else:
            prev = (prev * (period - 1) + vals[i]) / period
            out[i] = prev
    return out


def _ref_adx_dmi(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    high = df["high"].astype(float).to_numpy(dtype=np.float64)
    low = df["low"].astype(float).to_numpy(dtype=np.float64)
    close = df["close"].astype(float).to_numpy(dtype=np.float64)
    n = len(df)
    plus_dm = np.full(n, np.nan, dtype=np.float64)
    minus_dm = np.full(n, np.nan, dtype=np.float64)
    tr_arr = np.full(n, np.nan, dtype=np.float64)
    for i in range(1, n):
        up_move = high[i] - high[i - 1]
        down_move = low[i - 1] - low[i]
        plus_dm[i] = up_move if (up_move > down_move and up_move > 0.0) else 0.0
        minus_dm[i] = down_move if (down_move > up_move and down_move > 0.0) else 0.0
        tr_arr[i] = max(
            high[i] - low[i],
            abs(high[i] - close[i - 1]),
            abs(low[i] - close[i - 1]),
        )
    s_tr = _ref_wilder_rma(pd.Series(tr_arr, index=df.index), period)
    s_p = _ref_wilder_rma(pd.Series(plus_dm, index=df.index), period)
    s_m = _ref_wilder_rma(pd.Series(minus_dm, index=df.index), period)
    pdi = np.full(n, np.nan, dtype=np.float64)
    mdi = np.full(n, np.nan, dtype=np.float64)
    dx = np.full(n, np.nan, dtype=np.float64)
    for i in range(n):
        if np.isnan(s_tr[i]) or s_tr[i] == 0.0:
            continue
        p = 100.0 * s_p[i] / s_tr[i]
        m = 100.0 * s_m[i] / s_tr[i]
        pdi[i] = p
        mdi[i] = m
        denom = p + m
        if denom == 0.0:
            continue
        dx[i] = 100.0 * abs(p - m) / denom
    adx_arr = _ref_wilder_rma(pd.Series(dx, index=df.index), period)
    adx_arr[: max(0, 2 * period - 1)] = np.nan
    return pd.DataFrame(
        {"adx": adx_arr, "plus_di": pdi, "minus_di": mdi},
        index=df.index,
    )


def _assert_close_nan(actual: np.ndarray, expected: np.ndarray, tol: float = 1e-11) -> None:
    np.testing.assert_allclose(actual, expected, rtol=tol, atol=tol, equal_nan=True)


def _make_ohlc(n: int = 320, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 1000.0 + np.cumsum(rng.normal(0.15, 6.5, size=n))
    spread = np.abs(rng.normal(4.0, 2.0, size=n)) + 0.5
    high = close + spread * rng.uniform(0.3, 1.0, size=n)
    low = close - spread * rng.uniform(0.3, 1.0, size=n)
    open_ = np.roll(close, 1)
    open_[0] = close[0] - 0.5
    high = np.maximum.reduce([high, open_, close])
    low = np.minimum.reduce([low, open_, close])
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close})


def test_vectorized_ema_wilder_rsi_atr_adx_normal_series() -> None:
    df = _make_ohlc(320, seed=42)
    for period in (5, 14, 20, 50, 200):
        _assert_close_nan(ema(df["close"], period).to_numpy(), _ref_ema(df["close"], period))
        _assert_close_nan(
            wilder_rma(df["close"], period).to_numpy(), _ref_wilder_rma(df["close"], period)
        )

    # Exact RSI & ATR check against reference Wilder smoothing
    delta = df["close"].diff()
    ag = _ref_wilder_rma(delta.clip(lower=0.0), 14)
    al = _ref_wilder_rma((-delta).clip(lower=0.0), 14)
    ref_rsi = np.where(
        np.isnan(ag) | np.isnan(al),
        np.nan,
        np.where(al == 0.0, 100.0, np.where(ag == 0.0, 0.0, 100.0 - 100.0 / (1.0 + ag / al))),
    )
    _assert_close_nan(rsi(df["close"], 14).to_numpy(), ref_rsi)

    tr_s = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - df["close"].shift(1)).abs(),
            (df["low"] - df["close"].shift(1)).abs(),
        ],
        axis=1,
    ).max(axis=1, skipna=True)
    _assert_close_nan(atr(df, 5).to_numpy(), _ref_wilder_rma(tr_s, 5))

    got_adx = adx_dmi(df, 14)
    ref_adx = _ref_adx_dmi(df, 14)
    for col in ("adx", "plus_di", "minus_di"):
        _assert_close_nan(got_adx[col].to_numpy(), ref_adx[col].to_numpy())


def test_vectorized_indicators_flat_zero_range_and_zero_dm() -> None:
    n = 60
    flat_df = pd.DataFrame(
        {
            "open": np.full(n, 250.0),
            "high": np.full(n, 250.0),
            "low": np.full(n, 250.0),
            "close": np.full(n, 250.0),
        }
    )
    got_adx = adx_dmi(flat_df, 14)
    ref_adx = _ref_adx_dmi(flat_df, 14)
    for col in ("adx", "plus_di", "minus_di"):
        _assert_close_nan(got_adx[col].to_numpy(), ref_adx[col].to_numpy())
        assert got_adx[col].isna().all()

    # Non-zero TR with equal up/down moves -> zero (+DI + -DI) -> dx=NaN
    n_sym = 80
    sym_df = pd.DataFrame(
        {
            "open": np.full(n_sym, 100.0),
            "high": np.where(np.arange(n_sym) % 2 == 0, 105.0, 105.0),
            "low": np.where(np.arange(n_sym) % 2 == 0, 95.0, 95.0),
            "close": np.full(n_sym, 100.0),
        }
    )
    got_sym = adx_dmi(sym_df, 14)
    ref_sym = _ref_adx_dmi(sym_df, 14)
    for col in ("adx", "plus_di", "minus_di"):
        _assert_close_nan(got_sym[col].to_numpy(), ref_sym[col].to_numpy())


def test_vectorized_indicators_leading_and_interior_nans() -> None:
    s = pd.Series([np.nan, np.nan, 10.0, 11.0, 12.0, 13.0, 14.0, np.nan, 16.0, 17.0, 18.0, 19.0])
    _assert_close_nan(ema(s, 5).to_numpy(), _ref_ema(s, 5))
    _assert_close_nan(wilder_rma(s, 5).to_numpy(), _ref_wilder_rma(s, 5))

    exact_seed = pd.Series([10.0, 11.0, 12.0, 13.0, 14.0])
    _assert_close_nan(ema(exact_seed, 5).to_numpy(), _ref_ema(exact_seed, 5))
    _assert_close_nan(wilder_rma(exact_seed, 5).to_numpy(), _ref_wilder_rma(exact_seed, 5))
    assert ema(exact_seed.iloc[:3], 5).isna().all()
    assert wilder_rma(exact_seed.iloc[:3], 5).isna().all()
