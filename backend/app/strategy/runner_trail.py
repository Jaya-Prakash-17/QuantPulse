"""Shared pure runner trailing-stop helper for Backtest & Paper Trading parity.

Single Responsibility (`AGENT-013`):
Eliminates drift between ``BacktestEngine`` and ``PaperTradingSimulator`` by
centralizing:
- Timeframe-aware base / pivot lookback defaults (``5`` on 1D+, ``15`` on 1H/intraday)
- Causal Daily ``ATR(5)`` carry-forward floor (``max(exec_atr5, daily_atr5_floor)``)
- Monotonic Breakeven-Trailed Stop + pivotal runner ratchet (never moves backwards,
  never slips behind entry once breakeven is armed).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import pandas as pd

from backend.app.indicators.technical import atr, round_to_tick
from backend.app.risk.sizer import evaluate_breakeven_trailed_stop

RunnerTrailMode = Literal["atr_pivot", "daily_swing_low"]

_DAILY_OR_HIGHER_TFS = frozenset({"1D", "1W", "1M"})


@dataclass(frozen=True, slots=True)
class RunnerTrailResult:
    """Deterministic output of shared runner trailing-stop evaluation."""

    should_ratchet: bool
    new_sl: float
    breakeven_armed: bool
    stop_label: str
    effective_atr: float | None
    min_base_bars: int
    pivot_lookback: int


def runner_base_params(exec_tf: str) -> tuple[int, int]:
    """Return ``(min_base_bars, pivot_lookback)`` for the given execution timeframe."""
    n = 5 if exec_tf in _DAILY_OR_HIGHER_TFS else 15
    return n, n


def compute_effective_runner_atr(
    exec_atr5: float | None,
    daily_atr5_floor: float | None,
) -> float | None:
    """Return ``max(exec_atr5, daily_atr5_floor)`` across valid positive finite inputs."""
    exec_ok = exec_atr5 is not None and math.isfinite(exec_atr5) and exec_atr5 > 0.0
    floor_ok = (
        daily_atr5_floor is not None
        and math.isfinite(daily_atr5_floor)
        and daily_atr5_floor > 0.0
    )
    if exec_ok and floor_ok:
        assert exec_atr5 is not None and daily_atr5_floor is not None
        return max(float(exec_atr5), float(daily_atr5_floor))
    if exec_ok:
        return float(exec_atr5)  # type: ignore[arg-type]
    if floor_ok:
        return float(daily_atr5_floor)  # type: ignore[arg-type]
    return None


def compute_runner_trail_stop(
    *,
    direction: str,
    entry_price: float,
    current_sl: float,
    lot1_exited: bool,
    bars_since_lot1: pd.DataFrame,
    exec_tf: str,
    exec_atr5: float | None = None,
    daily_atr5_floor: float | None = None,
    breakeven_already_armed: bool = False,
    tick_size: float = 0.05,
    min_base_bars: int | None = None,
    pivot_lookback: int | None = None,
    immediate_breakeven_on_lot1: bool = True,
    runner_trail_mode: RunnerTrailMode = "atr_pivot",
    daily_closed: pd.DataFrame | None = None,
) -> RunnerTrailResult:
    """Compute monotonic Breakeven + ATR(5) pivotal or Daily-Swing runner trail."""
    default_min_base, default_pivot_lb = runner_base_params(exec_tf)
    eff_min_base = min_base_bars if min_base_bars is not None else default_min_base
    eff_pivot_lb = pivot_lookback if pivot_lookback is not None else default_pivot_lb
    eff_atr = compute_effective_runner_atr(exec_atr5, daily_atr5_floor)

    be_res = evaluate_breakeven_trailed_stop(
        direction=direction,
        entry_price=entry_price,
        current_sl=current_sl,
        lot1_exited=lot1_exited,
        recent_closed_bars=bars_since_lot1,
        min_base_bars=eff_min_base,
        max_base_bars=max(20, eff_min_base),
        atr5_value=eff_atr,
    )

    next_sl = current_sl
    armed = breakeven_already_armed
    if be_res.should_ratchet:
        next_sl = round_to_tick(be_res.new_sl, tick_size)
        armed = True

    if lot1_exited and immediate_breakeven_on_lot1:
        be_px = round_to_tick(entry_price, tick_size)
        armed = True
        if direction == "LONG":
            next_sl = max(next_sl, be_px)
        elif direction == "SHORT":
            next_sl = min(next_sl, be_px)

    # Monotonic runner trail once breakeven is armed and base bars mature
    pivot_ready = (
        be_res.should_ratchet
        or len(bars_since_lot1) >= eff_min_base
        or (not immediate_breakeven_on_lot1 and breakeven_already_armed)
    )
    use_daily_swing = (
        runner_trail_mode == "daily_swing_low"
        and armed
        and lot1_exited
        and pivot_ready
        and daily_closed is not None
        and not daily_closed.empty
    )
    if use_daily_swing and daily_closed is not None:
        d_tail = daily_closed.tail(5)
        # AUDIT20-03: Reuse precomputed causal daily_atr5_floor before recomputing ATR(5).
        d_atr_val: float | None = None
        if (
            daily_atr5_floor is not None
            and math.isfinite(daily_atr5_floor)
            and daily_atr5_floor > 0.0
        ):
            d_atr_val = float(daily_atr5_floor)
        elif len(daily_closed) >= 5:
            d_s = atr(daily_closed, period=5)
            if not d_s.empty and math.isfinite(float(d_s.iloc[-1])) and float(d_s.iloc[-1]) > 0.0:
                d_atr_val = float(d_s.iloc[-1])
        buf = 0.25 * d_atr_val if d_atr_val is not None else 0.0
        if direction == "LONG":
            swing_px = round_to_tick(float(d_tail["low"].min()) - buf, tick_size)
            next_sl = max(next_sl, entry_price, swing_px)
        elif direction == "SHORT":
            swing_px = round_to_tick(float(d_tail["high"].max()) + buf, tick_size)
            next_sl = min(next_sl, entry_price, swing_px)
    elif (
        armed
        and lot1_exited
        and pivot_ready
        and eff_atr is not None
        and eff_atr > 0.0
        and not bars_since_lot1.empty
    ):
        tail = bars_since_lot1.tail(eff_pivot_lb)
        if direction == "LONG":
            pivotal = round_to_tick(float(tail["low"].min()) - eff_atr, tick_size)
            next_sl = max(next_sl, entry_price, pivotal)
        elif direction == "SHORT":
            pivotal = round_to_tick(float(tail["high"].max()) + eff_atr, tick_size)
            next_sl = min(next_sl, entry_price, pivotal)

    if direction == "LONG":
        moved = next_sl > current_sl
    elif direction == "SHORT":
        moved = next_sl < current_sl
    else:
        raise ValueError(f"Unsupported direction: {direction!r}")

    if not moved:
        next_sl = current_sl

    label = "Breakeven-Trailed Stop" if armed else be_res.stop_label
    return RunnerTrailResult(
        should_ratchet=moved,
        new_sl=next_sl,
        breakeven_armed=armed,
        stop_label=label,
        effective_atr=eff_atr,
        min_base_bars=eff_min_base,
        pivot_lookback=eff_pivot_lb,
    )
