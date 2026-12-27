"""Deterministic technical indicators with Wilder RMA smoothing (STRAT-001).

All functions are pure (NumPy/Pandas only, zero I/O or broker dependencies)
and enforce explicit warm-up periods and zero-denominator guards.

Single Responsibility: Vectorized technical indicator computation.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

import numpy as np
import numpy.typing as npt
import pandas as pd


def round_to_tick(price: float, tick_size: float = 0.05) -> float:
    """Round ``price`` to the nearest exchange ``tick_size`` without float drift."""
    if tick_size <= 0 or math.isnan(price):
        return price
    d_price = Decimal(str(price))
    d_tick = Decimal(str(tick_size))
    rounded = (d_price / d_tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * d_tick
    return float(rounded)


def sma(series: pd.Series, period: int) -> pd.Series:
    """Simple Moving Average with explicit ``period`` warm-up."""
    if period <= 0:
        raise ValueError("period must be positive")
    return series.astype(float).rolling(window=period, min_periods=period).mean()


def ema(series: pd.Series, period: int) -> pd.Series:
    """Recursive EMA (alpha = 2/(N+1)) initialized on SMA(period) (STRAT-001)."""
    if period <= 0:
        raise ValueError("period must be positive")
    vals = series.astype(float).to_numpy(dtype=np.float64, copy=False)
    n = len(vals)
    out = np.full(n, np.nan, dtype=np.float64)

    first_valid = _first_contiguous_valid_start(vals, period)
    if first_valid is None:
        return pd.Series(out, index=series.index, dtype=float)

    seed_end = first_valid + period
    seed = float(np.mean(vals[first_valid:seed_end]))
    out[seed_end - 1] = seed
    alpha = 2.0 / (period + 1.0)
    if seed_end < n and not np.isnan(vals[seed_end:]).any():
        work = np.empty(n - seed_end + 1, dtype=np.float64)
        work[0] = seed
        work[1:] = vals[seed_end:]
        out[seed_end - 1 :] = (
            pd.Series(work)
            .ewm(alpha=alpha, adjust=False)
            .mean()
            .to_numpy(dtype=np.float64, copy=False)
        )
    elif seed_end < n:
        prev = seed
        for i in range(seed_end, n):
            if np.isnan(vals[i]):
                out[i] = np.nan
            else:
                prev = alpha * vals[i] + (1.0 - alpha) * prev
                out[i] = prev
    return pd.Series(out, index=series.index, dtype=float)


def wilder_rma(series: pd.Series, period: int) -> pd.Series:
    """Wilder's Running Moving Average (alpha = 1/N) seeded on SMA(period)."""
    if period <= 0:
        raise ValueError("period must be positive")
    vals = series.astype(float).to_numpy(dtype=np.float64, copy=False)
    n = len(vals)
    out = np.full(n, np.nan, dtype=np.float64)

    first_valid = _first_contiguous_valid_start(vals, period)
    if first_valid is None:
        return pd.Series(out, index=series.index, dtype=float)

    seed_end = first_valid + period
    seed = float(np.mean(vals[first_valid:seed_end]))
    out[seed_end - 1] = seed
    if seed_end < n and not np.isnan(vals[seed_end:]).any():
        work = np.empty(n - seed_end + 1, dtype=np.float64)
        work[0] = seed
        work[1:] = vals[seed_end:]
        out[seed_end - 1 :] = (
            pd.Series(work)
            .ewm(alpha=1.0 / period, adjust=False)
            .mean()
            .to_numpy(dtype=np.float64, copy=False)
        )
    elif seed_end < n:
        prev = seed
        for i in range(seed_end, n):
            if np.isnan(vals[i]):
                out[i] = np.nan
            else:
                prev = (prev * (period - 1) + vals[i]) / period
                out[i] = prev
    return pd.Series(out, index=series.index, dtype=float)


def _first_contiguous_valid_start(vals: npt.NDArray[np.float64], length: int) -> int | None:
    """Find earliest index with ``length`` consecutive finite values."""
    run = 0
    for idx, val in enumerate(vals):
        if np.isfinite(val):
            run += 1
            if run == length:
                return idx - length + 1
        else:
            run = 0
    return None


def true_range(df: pd.DataFrame) -> pd.Series:
    """True Range: max(H-L, |H-PrevC|, |L-PrevC|)."""
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    prev_close = df["close"].astype(float).shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    return pd.concat([tr1, tr2, tr3], axis=1).max(axis=1, skipna=True)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Average True Range with Wilder's RMA smoothing (STRAT-001)."""
    tr = true_range(df)
    return wilder_rma(tr, period)


def adx_dmi(df: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Wilder ADX(14) & DMI(14) with 28-bar warm-up and zero-denominator NaN guards."""
    high = df["high"].astype(float).to_numpy(dtype=np.float64)
    low = df["low"].astype(float).to_numpy(dtype=np.float64)
    close = df["close"].astype(float).to_numpy(dtype=np.float64)
    n = len(df)

    plus_dm = np.full(n, np.nan, dtype=np.float64)
    minus_dm = np.full(n, np.nan, dtype=np.float64)
    tr_arr = np.full(n, np.nan, dtype=np.float64)

    if n > 1:
        up_move = high[1:] - high[:-1]
        down_move = low[:-1] - low[1:]
        plus_dm[1:] = np.where((up_move > down_move) & (up_move > 0.0), up_move, 0.0)
        minus_dm[1:] = np.where((down_move > up_move) & (down_move > 0.0), down_move, 0.0)
        hl = high[1:] - low[1:]
        hc = np.abs(high[1:] - close[:-1])
        lc = np.abs(low[1:] - close[:-1])
        tr_arr[1:] = np.maximum(np.maximum(hl, hc), lc)

    smooth_tr = wilder_rma(pd.Series(tr_arr, index=df.index), period).to_numpy(dtype=np.float64)
    smooth_plus = wilder_rma(pd.Series(plus_dm, index=df.index), period).to_numpy(
        dtype=np.float64
    )
    smooth_minus = wilder_rma(pd.Series(minus_dm, index=df.index), period).to_numpy(
        dtype=np.float64
    )

    plus_di = np.full(n, np.nan, dtype=np.float64)
    minus_di = np.full(n, np.nan, dtype=np.float64)
    dx = np.full(n, np.nan, dtype=np.float64)

    with np.errstate(divide="ignore", invalid="ignore"):
        # STRAT-001: Zero TR denominator -> NaN (never divide by zero)
        valid_tr = (~np.isnan(smooth_tr)) & (smooth_tr != 0.0)
        plus_di[valid_tr] = 100.0 * smooth_plus[valid_tr] / smooth_tr[valid_tr]
        minus_di[valid_tr] = 100.0 * smooth_minus[valid_tr] / smooth_tr[valid_tr]
        denom = plus_di + minus_di
        # STRAT-001: Zero (+DI + -DI) -> NaN
        valid_denom = valid_tr & (~np.isnan(denom)) & (denom != 0.0)
        dx[valid_denom] = (
            100.0
            * np.abs(plus_di[valid_denom] - minus_di[valid_denom])
            / denom[valid_denom]
        )

    adx_series = wilder_rma(pd.Series(dx, index=df.index), period)
    # Enforce explicit >= 2*period (28) warm-up bars for ADX(14)
    warmup = 2 * period
    adx_arr = adx_series.to_numpy(dtype=np.float64, copy=True)
    adx_arr[: max(0, warmup - 1)] = np.nan

    return pd.DataFrame(
        {
            "adx": pd.Series(adx_arr, index=df.index, dtype=float),
            "plus_di": pd.Series(plus_di, index=df.index, dtype=float),
            "minus_di": pd.Series(minus_di, index=df.index, dtype=float),
        },
        index=df.index,
    )


def rsi(series: pd.Series, period: int = 5) -> pd.Series:
    """Wilder's RSI(5) with zero avg-loss -> 100.0 and zero avg-gain -> 0.0 (STRAT-001)."""
    if period <= 0:
        raise ValueError("period must be positive")
    delta = series.astype(float).diff()
    gains = delta.clip(lower=0.0)
    losses = (-delta).clip(lower=0.0)

    avg_gain = wilder_rma(gains, period).to_numpy(dtype=np.float64)
    avg_loss = wilder_rma(losses, period).to_numpy(dtype=np.float64)

    out = np.full(len(series), np.nan, dtype=np.float64)
    valid = (~np.isnan(avg_gain)) & (~np.isnan(avg_loss))
    both_zero = valid & (avg_loss == 0.0) & (avg_gain == 0.0)
    loss_zero = valid & (avg_loss == 0.0) & (~both_zero)
    gain_zero = valid & (avg_gain == 0.0) & (~both_zero)
    normal = valid & (~both_zero) & (~loss_zero) & (~gain_zero)
    out[both_zero] = 50.0
    out[loss_zero] = 100.0
    out[gain_zero] = 0.0
    if np.any(normal):
        rs = avg_gain[normal] / avg_loss[normal]
        out[normal] = 100.0 - (100.0 / (1.0 + rs))
    return pd.Series(out, index=series.index, dtype=float)


def stochastic_k(df: pd.DataFrame, period: int = 5) -> pd.Series:
    """Stochastic %K = 100 * (Close - LL(N)) / (HH(N) - LL(N)), HH==LL -> 50.0."""
    if period <= 0:
        raise ValueError("period must be positive")
    hh = df["high"].astype(float).rolling(window=period, min_periods=period).max()
    ll = df["low"].astype(float).rolling(window=period, min_periods=period).min()
    close = df["close"].astype(float)

    span = hh - ll
    raw = 100.0 * (close - ll) / span.replace(0.0, np.nan)
    # Guard HH == LL -> 50.0 where window is complete
    flat_mask = (span == 0.0) & hh.notna()
    raw = raw.where(~flat_mask, 50.0)
    return raw.astype(float)


def stoch_rsi(series: pd.Series, rsi_period: int = 5, stoch_period: int = 5) -> pd.Series:
    """Stochastic Oscillator applied to RSI values (0-100 scale)."""
    rsi_vals = rsi(series, period=rsi_period)
    hh = rsi_vals.rolling(window=stoch_period, min_periods=stoch_period).max()
    ll = rsi_vals.rolling(window=stoch_period, min_periods=stoch_period).min()
    span = hh - ll
    raw = 100.0 * (rsi_vals - ll) / span.replace(0.0, np.nan)
    flat_mask = (span == 0.0) & hh.notna()
    return raw.where(~flat_mask, 50.0).astype(float)


def cci(df: pd.DataFrame, period: int = 20) -> pd.Series:
    """Commodity Channel Index (CCI) with zero mean-deviation guard."""
    tp = (df["high"].astype(float) + df["low"].astype(float) + df["close"].astype(float)) / 3.0
    tp_sma = tp.rolling(window=period, min_periods=period).mean()
    mean_dev = tp.rolling(window=period, min_periods=period).apply(
        lambda x: float(np.mean(np.abs(x - np.mean(x)))),
        raw=True,
    )
    denom = 0.015 * mean_dev
    raw = (tp - tp_sma) / denom.replace(0.0, np.nan)
    flat_mask = (denom == 0.0) & tp_sma.notna()
    return raw.where(~flat_mask, 0.0).astype(float)


def modified_bollinger(
    series: pd.Series, period: int = 20, num_std: float = 1.0
) -> pd.DataFrame:
    """Modified Bollinger Bands (SMA(20), 1.0 SD per §4.3 / RISK-005)."""
    mid = sma(series, period)
    std = series.astype(float).rolling(window=period, min_periods=period).std(ddof=0)
    return pd.DataFrame(
        {
            "mid": mid,
            "upper": mid + num_std * std,
            "lower": mid - num_std * std,
        },
        index=series.index,
    )


def obv(df: pd.DataFrame, *, closed_only: bool = True) -> pd.Series:
    """On-Balance Volume computed strictly on closed non-null bars (DATA-006).

    Provisional bars (is_closed=False) or NULL volume rows return NaN
    (PENDING_CLOSE) without corrupting the cumulative OBV baseline.
    """
    close = df["close"].astype(float).to_numpy(dtype=np.float64)
    vol_series = pd.to_numeric(df["volume"], errors="coerce").to_numpy(dtype=np.float64)
    is_closed = (
        df["is_closed"].astype(bool).to_numpy()
        if "is_closed" in df.columns
        else np.ones(len(df), dtype=bool)
    )

    n = len(df)
    out = np.full(n, np.nan, dtype=np.float64)
    running = 0.0
    prev_close: float | None = None

    for i in range(n):
        if closed_only and not is_closed[i]:
            continue
        if np.isnan(vol_series[i]) or np.isnan(close[i]):
            continue

        if prev_close is None:
            out[i] = running
        elif close[i] > prev_close:
            running += vol_series[i]
            out[i] = running
        elif close[i] < prev_close:
            running -= vol_series[i]
            out[i] = running
        else:
            out[i] = running
        prev_close = close[i]

    return pd.Series(out, index=df.index, dtype=float)


def check_obv_divergence(
    df: pd.DataFrame,
    *,
    direction: str,
    lookback: int = 40,
    tolerance_pct: float = 0.002,
) -> tuple[bool, str]:
    """Rank #4 OBV divergence rejection filter on closed bars (STRAT-003).

    Returns ``(passed, obv_status_label)``.
    - LONG: Price HH / Double Top + OBV LH -> REJECT.
    - SHORT: Price LL / Double Bottom + OBV HL -> REJECT.
    """
    closed_df = df[df["is_closed"].astype(bool)] if "is_closed" in df.columns else df
    closed_df = closed_df.dropna(subset=["volume"])
    window = closed_df.tail(max(20, min(lookback, 60)))
    if len(window) < 10:
        return True, "PASS_INSUFFICIENT_HISTORY"

    obv_vals = obv(window, closed_only=True)
    valid = obv_vals.dropna()
    if len(valid) < 10:
        return True, "PASS_INSUFFICIENT_OBV"

    mid = len(window) // 2
    prior = window.iloc[:mid]
    recent = window.iloc[mid:]
    prior_obv = obv_vals.iloc[:mid]
    recent_obv = obv_vals.iloc[mid:]

    if direction == "LONG":
        prior_high = float(prior["high"].max())
        recent_high = float(recent["high"].max())
        prior_obv_peak = float(prior_obv.max())
        recent_obv_peak = float(recent_obv.max())
        price_hh_or_double_top = recent_high >= prior_high * (1.0 - tolerance_pct)
        obv_lh = recent_obv_peak < prior_obv_peak
        if price_hh_or_double_top and obv_lh:
            return False, "REJECT_BEARISH_DIV"
        return True, "PASS"

    if direction == "SHORT":
        prior_low = float(prior["low"].min())
        recent_low = float(recent["low"].min())
        prior_obv_trough = float(prior_obv.min())
        recent_obv_trough = float(recent_obv.min())
        price_ll_or_double_bottom = recent_low <= prior_low * (1.0 + tolerance_pct)
        obv_hl = recent_obv_trough > prior_obv_trough
        if price_ll_or_double_bottom and obv_hl:
            return False, "REJECT_BULLISH_DIV"
        return True, "PASS"

    raise ValueError(f"Unsupported direction: {direction!r}")
