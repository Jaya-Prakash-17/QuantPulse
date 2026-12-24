"""Seeded 10,000-run Monte Carlo equity & streak simulator (BT-006, AUD-11).

Supports:
- ``bootstrap`` (with replacement, default)
- ``permutation`` (shuffle without replacement)
- ``fixed_R`` and ``compounded_OBS`` path-dependent sizing

Labels all streak probabilities strictly as simulated empirical estimates under
the i.i.d. trade assumption (never "exact probabilities").

Single Responsibility: Seeded vectorized Monte Carlo simulation.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt


@dataclass(frozen=True, slots=True)
class MonteCarloResult:
    """Aggregated Monte Carlo percentiles and empirical streak estimates."""

    n_runs: int
    mode: str  # bootstrap | permutation
    sizing_mode: str  # fixed_R | compounded_OBS
    random_seed: int
    initial_capital: float
    horizon_trades: int
    terminal_p5: float
    terminal_p25: float
    terminal_p50: float
    terminal_p75: float
    terminal_p95: float
    equity_band_p5: list[float]
    equity_band_p50: list[float]
    equity_band_p95: list[float]
    max_drawdown_p95_pct: float
    max_drawdown_p99_pct: float
    sim_p_alert_streak: float
    sim_p_react_streak: float
    sim_p_quit_streak: float
    methodology_note: str


def _max_consecutive_losses_batch(
    loss_mask: npt.NDArray[np.bool_],
) -> npt.NDArray[np.int32]:
    """Compute max consecutive True streak per row in a 2D bool array (N, T)."""
    n_runs, horizon = loss_mask.shape
    max_streaks: npt.NDArray[np.int32] = np.zeros(n_runs, dtype=np.int32)
    cur_streaks: npt.NDArray[np.int32] = np.zeros(n_runs, dtype=np.int32)
    for col in range(horizon):
        is_loss = loss_mask[:, col]
        cur_streaks = np.where(is_loss, cur_streaks + 1, 0).astype(np.int32)
        max_streaks = np.maximum(max_streaks, cur_streaks).astype(np.int32)
    return max_streaks


def run_monte_carlo(
    r_multiples: list[float],
    *,
    initial_capital: float,
    one_r_rupees: float,
    oas: int = 520,
    alert_at: int = 24,
    react_at: int = 33,
    quit_at: int = 52,
    n_runs: int = 10_000,
    random_seed: int = 42,
    mode: str = "bootstrap",
    sizing_mode: str = "fixed_R",
) -> MonteCarloResult:
    """Execute seeded vectorized Monte Carlo simulation over closed R-multiples."""
    if not (1_000 <= n_runs <= 25_000):
        raise ValueError("n_runs must be between 1,000 and 25,000 (BT-006).")
    if mode not in ("bootstrap", "permutation"):
        raise ValueError(f"Unsupported Monte Carlo mode: {mode!r}")
    if sizing_mode not in ("fixed_R", "compounded_OBS"):
        raise ValueError(f"Unsupported Monte Carlo sizing_mode: {sizing_mode!r}")

    if not r_multiples:
        flat = [round(initial_capital, 2)]
        return MonteCarloResult(
            n_runs=n_runs,
            mode=mode,
            sizing_mode=sizing_mode,
            random_seed=random_seed,
            initial_capital=initial_capital,
            horizon_trades=0,
            terminal_p5=initial_capital,
            terminal_p25=initial_capital,
            terminal_p50=initial_capital,
            terminal_p75=initial_capital,
            terminal_p95=initial_capital,
            equity_band_p5=flat,
            equity_band_p50=flat,
            equity_band_p95=flat,
            max_drawdown_p95_pct=0.0,
            max_drawdown_p99_pct=0.0,
            sim_p_alert_streak=0.0,
            sim_p_react_streak=0.0,
            sim_p_quit_streak=0.0,
            methodology_note=(
                "Simulated empirical estimates under i.i.d. trade assumption (empty trade sample)."
            ),
        )

    arr = np.asarray(r_multiples, dtype=np.float64)
    horizon = len(arr)
    rng = np.random.default_rng(random_seed)

    if mode == "bootstrap":
        idx = rng.integers(0, horizon, size=(n_runs, horizon))
        sampled = arr[idx]
    else:
        # Vectorized random permutation across all n_runs rows
        noise = rng.random((n_runs, horizon))
        order = np.argsort(noise, axis=1)
        sampled = np.take(arr, order)

    equity = np.empty((n_runs, horizon + 1), dtype=np.float64)
    equity[:, 0] = initial_capital

    if sizing_mode == "fixed_R":
        pnl_steps = sampled * one_r_rupees
        equity[:, 1:] = initial_capital + np.cumsum(pnl_steps, axis=1)
    else:
        obs_frac = (
            (one_r_rupees / initial_capital)
            if (one_r_rupees > 0.0 and initial_capital > 0.0)
            else (1.0 / max(1, oas))
        )
        cur: npt.NDArray[np.float64] = np.full(n_runs, initial_capital, dtype=np.float64)
        for col in range(horizon):
            cur = np.maximum(0.0, cur * (1.0 + obs_frac * sampled[:, col])).astype(np.float64)
            equity[:, col + 1] = cur

    # Compute running peak drawdown per path
    peaks = np.maximum.accumulate(equity, axis=1)
    dd_pct = np.where(peaks > 0.0, (peaks - equity) / peaks * 100.0, 0.0)
    max_dd = np.max(dd_pct, axis=1)

    max_streaks = _max_consecutive_losses_batch(sampled < 0.0)

    terminal = equity[:, -1]
    p5, p25, p50, p75, p95 = np.percentile(terminal, [5, 25, 50, 75, 95])
    band_p5 = np.percentile(equity, 5, axis=0)
    band_p50 = np.percentile(equity, 50, axis=0)
    band_p95 = np.percentile(equity, 95, axis=0)
    dd_p95, dd_p99 = np.percentile(max_dd, [95, 99])

    return MonteCarloResult(
        n_runs=n_runs,
        mode=mode,
        sizing_mode=sizing_mode,
        random_seed=random_seed,
        initial_capital=round(initial_capital, 2),
        horizon_trades=horizon,
        terminal_p5=round(float(p5), 2),
        terminal_p25=round(float(p25), 2),
        terminal_p50=round(float(p50), 2),
        terminal_p75=round(float(p75), 2),
        terminal_p95=round(float(p95), 2),
        equity_band_p5=[round(float(x), 2) for x in band_p5],
        equity_band_p50=[round(float(x), 2) for x in band_p50],
        equity_band_p95=[round(float(x), 2) for x in band_p95],
        max_drawdown_p95_pct=round(float(dd_p95), 4),
        max_drawdown_p99_pct=round(float(dd_p99), 4),
        sim_p_alert_streak=round(float(np.mean(max_streaks >= alert_at)), 6),
        sim_p_react_streak=round(float(np.mean(max_streaks >= react_at)), 6),
        sim_p_quit_streak=round(float(np.mean(max_streaks >= quit_at)), 6),
        methodology_note=(
            f"Simulated empirical estimate across {n_runs} seeded ({random_seed}) "
            f"{mode} runs under the i.i.d. trade assumption (not a live guarantee)."
        ),
    )
