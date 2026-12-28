"""Look-ahead-free Multi-Timeframe Backtest Engine (BT-001 to BT-006).

Execution Realism Enforced:
- Zero look-ahead (htf.bar_close_time <= exec_bar.bar_close_time, STRAT-002)
- Pending entry trigger from closed signal bar i executes starting bar i+1
- Conservative same-bar ambiguity: Stop-Loss evaluated BEFORE Target (BT-001)
- Gap-through Stop-Loss: fills at bar Open +/- slippage, NEVER idealized SL
- 2-Lot replay: Lot 1 partial booking -> 5-20 bar base -> Breakeven-Trailed Stop
  -> runner trailing via Pivotal Low/High +/- 1 ATR (BT-003, RISK-006)
- Survivorship & unadjusted corporate-action warning banners (BT-001)
- Frozen reproducibility hash (SHA-256), cost_schedule_version, random_seed (BT-002)

Single Responsibility: Deterministic trade simulation & 4-tab report builder.
"""

from __future__ import annotations

import calendar
import copy
import hashlib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from backend.app.backtest.cost_engine import CostOverrides, IndianCostEngine
from backend.app.backtest.metrics import (
    TradeRecordForAudit,
    TwelveMetricAudit,
    compute_split_performance,
)
from backend.app.backtest.monte_carlo import MonteCarloResult, run_monte_carlo
from backend.app.indicators.divergence import (
    classify_universal_divergence,
    divergence_tags_by_bar,
)
from backend.app.indicators.technical import (
    adx_dmi,
    atr,
    check_obv_divergence,
    ema,
    modified_bollinger,
    round_to_tick,
    rsi,
    stoch_rsi,
    stochastic_k,
)
from backend.app.risk.matrix import RiskCapitalMode, compute_one_r, resolve_risk_tier
from backend.app.risk.nse_margin import resolve_symbol_margin_rate
from backend.app.risk.sizer import calculate_position_size
from backend.app.strategy.gfs_strategy import (
    GFS_DEFAULT_PARAMS,
    GFS_STRATEGY_KEYS,
    GfsArrays,
    evaluate_gfs_bar,
    precompute_gfs_arrays,
)
from backend.app.strategy.price_action import (
    ALL_REVERSAL_PATTERNS,
    evaluate_price_action,
    tier_passes_filter,
)
from backend.app.strategy.regime_gate import (
    RegimeArrays,
    evaluate_regime_arrays_vectorized,
    precompute_regime_arrays,
)
from backend.app.strategy.runner_trail import (
    RunnerTrailMode,
    compute_runner_trail_stop,
    runner_base_params,
)
from backend.app.strategy.sahil_5param import (
    MASTER_CUSTOM_DEFAULT_PARAMS,
    STRATEGY_REGISTRY,
    STYLE_MATRIX,
    BaseStrategy,
    SahilParams,
    StrategySignalResult,
    StyleProfile,
    compute_custom_trade_levels,
    compute_divergence_alignment,
    is_last_15m_ist,
    is_midday_chop_ist,
    is_morning_session_ist,
    resolve_regime_gate_mode,
)
from backend.app.strategy.swing_scanners import VALID_SCANNER_KEYS

ENGINE_VERSION = "2.0.0"
_EVAL_WINDOW_BARS = 300
_NSE_TUESDAY_EXPIRY_EFFECTIVE = date(2025, 9, 1)


def nse_monthly_expiry_date(year: int, month: int) -> date:
    """Return NSE monthly equity F&O expiry date for (year, month).

    - Prior to 2025-09-01: last Thursday of the month (weekday == 3).
    - On or after 2025-09-01: last Tuesday of the month (weekday == 1).
    """
    last_dom = calendar.monthrange(year, month)[1]
    candidate = date(year, month, last_dom)
    target_weekday = 1 if candidate >= _NSE_TUESDAY_EXPIRY_EFFECTIVE else 3
    delta = (candidate.weekday() - target_weekday) % 7
    return candidate - timedelta(days=delta)


def nse_rollover_target_date(expiry: date) -> date:
    """Return expiry minus 1 weekday trading day (skips Sat/Sun)."""
    roll = expiry - timedelta(days=1)
    while roll.weekday() >= 5:
        roll -= timedelta(days=1)
    return roll


def _prepare_closed_htf(df: pd.DataFrame) -> tuple[pd.DataFrame, NDArray[np.int64]]:
    """Pre-sort closed HTF bars once with nanosecond UTC keys for O(log N) slicing."""
    if df.empty:
        return df, np.empty(0, dtype="int64")
    closed = (
        df[df["is_closed"].astype(bool)].copy()
        if "is_closed" in df.columns
        else df.copy()
    )
    closed = closed.sort_values("bar_close_time").reset_index(drop=True)
    close_ns = (
        pd.to_datetime(closed["bar_close_time"], utc=True)
        .dt.as_unit("ns")
        .astype("int64")
        .to_numpy()
    )
    return closed, close_ns


@dataclass(frozen=True, slots=True)
class SimulatedBacktestTrade:
    """One closed trade emitted to the TradingView-style List of Trades tab."""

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
    lot_size: int = 1
    lot_source: str = "STATIC"


@dataclass(frozen=True, slots=True)
class BacktestReport:
    """TradingView-style 4-Tab Backtest Payload + Monte Carlo + Reproducibility."""

    overview: dict[str, Any]
    performance_summary: dict[str, TwelveMetricAudit]
    list_of_trades: list[SimulatedBacktestTrade]
    properties: dict[str, Any]
    monte_carlo: MonteCarloResult
    warnings: list[str]
    data_hash: str
    engine_version: str
    cost_schedule_version: str
    random_seed: int
    open_position_mtm: SimulatedBacktestTrade | None = None


@dataclass(slots=True)
class _PendingOrder:
    direction: str
    trigger_price: float
    initial_sl: float
    lot1_target: float
    signal_time_utc: datetime
    valid_from_idx: int
    expires_at_idx: int = 10**9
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
    pattern_invalidation_level: float | None = None


@dataclass(slots=True)
class _OpenPosition:
    trade_id: int
    symbol: str
    segment: str
    direction: str
    signal_time_utc: datetime
    entry_time_utc: datetime
    entry_price: float
    initial_sl: float
    current_sl: float
    lot1_target: float
    total_qty: int
    lot1_qty: int
    lot2_qty: int
    lot1_exited: bool
    lot1_exit_price: float | None
    lot1_exit_idx: int | None
    breakeven_trailed: bool
    planned_r_rupees: float
    entry_bar_idx: int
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
    rollover_count: int = 0
    rollover_charges: float = 0.0
    rollover_slippage: float = 0.0
    actual_risk_rupees: float = 0.0
    trade_r: float = 0.0
    lot_size: int = 1
    lot_source: str = "STATIC"
    rolled_expiries: set[date] = field(default_factory=set)


def compute_candles_sha256(exec_df: pd.DataFrame) -> str:
    """Deterministic SHA-256 fingerprint of input candle data (BT-002)."""
    if exec_df.empty:
        return hashlib.sha256(b"EMPTY").hexdigest()
    cols = [
        c
        for c in ("bar_open_time", "bar_close_time", "open", "high", "low", "close", "volume", "oi")
        if c in exec_df.columns
    ]
    csv_bytes = exec_df[cols].to_csv(index=False).encode("utf-8")
    return hashlib.sha256(csv_bytes).hexdigest()


class BacktestEngine:
    """Deterministic, look-ahead-free MTF backtester with Indian cost model."""

    def __init__(
        self,
        *,
        cost_engine: IndianCostEngine | None = None,
        strategy_registry: dict[str, BaseStrategy] | None = None,
    ) -> None:
        self._cost_engine = cost_engine or IndianCostEngine()
        self._strategies = strategy_registry or STRATEGY_REGISTRY

    def run(
        self,
        *,
        symbol: str,
        segment: str,
        exchange: str = "NSE",
        strategy_key: str = "sahil_5param",
        style: StyleProfile = StyleProfile.SWING_CORE,
        trend_df: pd.DataFrame,
        momentum_df: pd.DataFrame,
        exec_df: pd.DataFrame,
        initial_capital: float = 1_000_000.0,
        tick_size: float = 0.05,
        lot_size: int = 1,
        directions: tuple[str, ...] = ("LONG", "SHORT"),
        random_seed: int = 42,
        mc_runs: int = 10_000,
        mc_mode: str = "bootstrap",
        cost_overrides: CostOverrides | None = None,
        warmup_bars: int = 30,
        include_survivorship_warning: bool = True,
        precomputed_signals: dict[int, StrategySignalResult] | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        cash_fallback_on_oversized: bool = True,
        eod_fallback_used: bool = False,
        sahil_params: SahilParams | None = None,
        daily_df: pd.DataFrame | None = None,
        weekly_df: pd.DataFrame | None = None,
        monthly_df: pd.DataFrame | None = None,
        single_lot_exit_mode: Literal["TRAIL_AFTER_T1", "EXIT_AT_T1"] = "TRAIL_AFTER_T1",
        max_pending_bars: int | None = None,
        max_entry_gap_r: float = 0.5,
        simulate_circuit_breaker: bool = True,
        quit_cooldown_bars: int = 20,
        simulate_fno_rollover: bool = True,
        rollover_basis_pct: float = 0.0055,
        rollover_flat_inr_per_lot: float | None = None,
        skip_rollover_within_days: int = 3,
        immediate_breakeven_on_lot1: bool = True,
        run_mc: bool = True,
        risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE,
        nifty_daily_df: pd.DataFrame | None = None,
        nifty_regime_arrays: RegimeArrays | None = None,
        historical_lot_mode: Literal["static", "historical"] = "static",
        lot_size_resolver: Callable[[date, float], tuple[int, str]] | None = None,
    ) -> BacktestReport:
        """Execute full historical replay over closed execution bars."""
        if sahil_params is not None:
            cfg = sahil_params
        elif strategy_key == "master_mtf_custom":
            cfg = MASTER_CUSTOM_DEFAULT_PARAMS
        elif strategy_key in GFS_STRATEGY_KEYS:
            cfg = GFS_DEFAULT_PARAMS
        else:
            cfg = SahilParams(atr_period=STYLE_MATRIX[style].atr_period)
        if strategy_key not in self._strategies and strategy_key not in VALID_SCANNER_KEYS:
            raise ValueError(f"Unknown strategy_key: {strategy_key!r}")

        exec_tf = STYLE_MATRIX[style].exec_tf
        if eod_fallback_used or strategy_key in GFS_STRATEGY_KEYS:
            exec_tf = "1D"
        runner_min_base_bars, runner_pivot_lookback = runner_base_params(exec_tf)
        if max_pending_bars is not None:
            eff_max_pending_bars = max_pending_bars
        elif exec_tf in ("1D", "1W", "1M"):
            eff_max_pending_bars = 3
        elif exec_tf == "1H":
            eff_max_pending_bars = 14
        else:
            eff_max_pending_bars = 10

        # P2-2: Keep full history for indicator warmup BEFORE slicing loop to [start_date, end_date]
        exec_closed = (
            exec_df[exec_df["is_closed"].astype(bool)].copy()
            if "is_closed" in exec_df.columns
            else exec_df.copy()
        )
        exec_closed = exec_closed.sort_values("bar_open_time").reset_index(drop=True)
        first_available_date = (
            pd.Timestamp(exec_closed["bar_open_time"].iloc[0]).date()
            if not exec_closed.empty
            else None
        )
        if not exec_closed.empty:
            bar_dates_arr = pd.to_datetime(exec_closed["bar_open_time"], utc=True).dt.date.tolist()
            date_start_idx = 0
            date_end_idx = len(exec_closed) - 1
            if start_date is not None:
                while (
                    date_start_idx < len(exec_closed)
                    and bar_dates_arr[date_start_idx] < start_date
                ):
                    date_start_idx += 1
            if end_date is not None:
                while date_end_idx >= 0 and bar_dates_arr[date_end_idx] > end_date:
                    date_end_idx -= 1
        else:
            date_start_idx = 0
            date_end_idx = -1

        data_hash = compute_candles_sha256(exec_closed)
        if strategy_key == "master_mtf_custom":
            eff_rmode = resolve_regime_gate_mode(cfg)
            cfg_tag = (
                f"|sl_mode={cfg.sl_mode}"
                f"|min_sl_pct={cfg.min_sl_pct}"
                f"|regime={eff_rmode}"
                f"|midday={cfg.skip_midday_chop}"
                f"|morning={cfg.morning_only_entries}"
                f"|div_block={cfg.block_opposing_divergence}"
            )
            data_hash = hashlib.sha256(f"{data_hash}{cfg_tag}".encode()).hexdigest()
        elif strategy_key in GFS_STRATEGY_KEYS:
            eff_rmode = resolve_regime_gate_mode(cfg)
            cfg_tag = (
                f"|gfs={strategy_key}"
                f"|min_sl_pct={cfg.min_sl_pct}"
                f"|max_sl_pct={cfg.max_sl_pct}"
                f"|lot1_rr={cfg.lot1_rr}"
                f"|regime={eff_rmode}"
                f"|trail={cfg.runner_trail_mode}"
                f"|div_block={cfg.block_opposing_divergence}"
            )
            data_hash = hashlib.sha256(f"{data_hash}{cfg_tag}".encode()).hexdigest()
        trend_closed, trend_close_ns = _prepare_closed_htf(trend_df)
        mom_closed, mom_close_ns = _prepare_closed_htf(momentum_df)
        daily_closed, daily_close_ns = (
            _prepare_closed_htf(daily_df)
            if daily_df is not None and not daily_df.empty
            else (exec_closed, np.empty(0, dtype="int64"))
        )
        weekly_closed, weekly_close_ns = (
            _prepare_closed_htf(weekly_df)
            if weekly_df is not None and not weekly_df.empty
            else (pd.DataFrame(), np.empty(0, dtype="int64"))
        )
        monthly_closed, monthly_close_ns = (
            _prepare_closed_htf(monthly_df)
            if monthly_df is not None and not monthly_df.empty
            else (pd.DataFrame(), np.empty(0, dtype="int64"))
        )
        exec_close_ns = (
            pd.to_datetime(exec_closed["bar_close_time"], utc=True)
            .dt.as_unit("ns")
            .astype("int64")
            .to_numpy()
            if not exec_closed.empty
            else np.empty(0, dtype="int64")
        )

        atr_period = max(2, int(cfg.atr_period))
        atr_series = (
            atr(exec_closed, period=atr_period)
            if len(exec_closed) >= atr_period
            else pd.Series(np.nan, index=exec_closed.index)
        )
        atr_14_series = (
            atr(exec_closed, period=14)
            if len(exec_closed) >= 14
            else pd.Series(np.nan, index=exec_closed.index)
        )

        # Precompute vector arrays once across FULL history (preserves warmup before start_date)
        pre_eval = (
            self._build_fast_signal_cache(
                strategy_key=strategy_key,
                style=style,
                trend_closed=trend_closed,
                mom_closed=mom_closed,
                exec_closed=exec_closed,
                atr_series=atr_series,
                atr_14_series=atr_14_series,
                daily_closed=daily_closed if daily_df is not None and not daily_df.empty else None,
                daily_close_ns=daily_close_ns,
                weekly_closed=(
                    weekly_closed if weekly_df is not None and not weekly_df.empty else None
                ),
                weekly_close_ns=weekly_close_ns,
                monthly_closed=(
                    monthly_closed if monthly_df is not None and not monthly_df.empty else None
                ),
                monthly_close_ns=monthly_close_ns,
                exec_close_ns=exec_close_ns,
                atr_period=atr_period,
                cfg=cfg,
                nifty_daily_df=nifty_daily_df,
                nifty_regime_arrays=nifty_regime_arrays,
            )
            if precomputed_signals is None and not exec_closed.empty
            else None
        )

        # Causal Daily ATR(5) carry-forward floor available even when precomputed_signals is set
        if pre_eval is not None:
            daily_atr_floor_arr: NDArray[np.float64] = pre_eval["d_atr_floor"]
        elif (
            daily_df is not None
            and not daily_df.empty
            and len(daily_closed) >= atr_period + 1
            and len(daily_close_ns) > 0
            and len(exec_close_ns) == len(exec_closed)
        ):
            d_vals = atr(daily_closed, period=atr_period).to_numpy(dtype=float)
            d_idx = np.searchsorted(daily_close_ns, exec_close_ns, side="right") - 1
            daily_atr_floor_arr = np.full(len(exec_closed), np.nan)
            d_valid = d_idx >= 0
            daily_atr_floor_arr[d_valid] = d_vals[d_idx[d_valid]]
        else:
            daily_atr_floor_arr = np.full(len(exec_closed), np.nan)

        tier = resolve_risk_tier(empirical_accuracy_pct=21.0, logged_losses_count=0)
        initial_tier = copy.deepcopy(tier)
        one_r = compute_one_r(
            total_capital=initial_capital,
            tier=initial_tier,
            risk_capital_mode=risk_capital_mode,
        )
        margin_rate = resolve_symbol_margin_rate(symbol=symbol, segment=segment)
        equity = initial_capital
        peak_equity = initial_capital
        max_dd_pct = 0.0
        equity_curve: list[dict[str, Any]] = []

        # P1-3: Dynamic circuit-breaker simulation state
        cb_state = "INDIFFERENT"
        cb_loss_streak = 0
        cb_logged_losses = 0
        cb_wins = 0
        cb_react_wins = 0
        cb_size_mult = 1.0
        cb_quit_until_idx = -1
        cb_events: list[dict[str, Any]] = []

        pending: _PendingOrder | None = None
        position: _OpenPosition | None = None
        closed_trades: list[SimulatedBacktestTrade] = []
        open_position_mtm: SimulatedBacktestTrade | None = None
        trade_seq = 0
        total_slippage = 0.0
        signals_fired = 0
        blocked_by_capital_sizing = 0
        cash_fallback_used_count = 0
        pending_expired_count = 0
        pending_invalidated_sl_count = 0
        gap_chase_rejected_count = 0
        blocked_counts: dict[str, int] = {
            "trend_adx_lt_20": 0,
            "trend_di_or_exhaustion": 0,
            "momentum_no_pullback": 0,
            "obv_divergence": 0,
            "price_action_wait": 0,
            "scope_guard": 0,
            "quit_lock": 0,
            "missing_htf_data": 0,
            "sl_too_wide": 0,
            "sl_too_tight": 0,
            "last_15m_skipped": 0,
            "midday_chop_skipped": 0,
            "afternoon_skipped": 0,
            "regime_gate_blocked": 0,
            "opposing_divergence_blocked": 0,
        }

        cost_sched_version = str(
            self._cost_engine.resolve_schedule(
                trade_date=pd.Timestamp(exec_closed["bar_open_time"].iloc[0]).date()
                if not exec_closed.empty
                else datetime.now(UTC).date(),
                exchange=exchange,
            )["effective_from"]
        )

        # Warmup uses full history; replay loop covers [sim_start_idx..date_end_idx]
        sim_start_idx = max(date_start_idx, min(warmup_bars, max(0, len(exec_closed) - 1)))
        sim_end_idx = date_end_idx
        clamped_start_date = (
            pd.Timestamp(exec_closed["bar_open_time"].iloc[sim_start_idx]).date()
            if not exec_closed.empty and sim_start_idx <= sim_end_idx
            else None
        )
        start_idx = sim_start_idx

        def _record_cb_close(net_pnl_val: float, bar_idx_val: int, bar_ts: pd.Timestamp) -> None:
            nonlocal tier, cb_state, cb_loss_streak, cb_logged_losses, cb_wins
            nonlocal cb_react_wins, cb_size_mult, cb_quit_until_idx
            if not simulate_circuit_breaker:
                return
            # BUG-01: Increment wins/losses FIRST; breakeven (== 0) must NOT inflate total_c.
            if net_pnl_val < 0:
                cb_logged_losses += 1
                cb_loss_streak += 1
                cb_react_wins = 0
            elif net_pnl_val > 0:
                cb_wins += 1
                if cb_state in ("INDIFFERENT", "ALERT"):
                    cb_loss_streak = 0
                    cb_react_wins = 0
                    cb_state = "INDIFFERENT"
                    cb_size_mult = 1.0
                elif cb_state == "REACT":
                    cb_react_wins += 1
                    if cb_react_wins >= 2:
                        cb_state = "ALERT"
                        cb_loss_streak = max(0, tier.alert_at)
                        cb_react_wins = 0
                        cb_size_mult = 1.0
            total_c = cb_logged_losses + cb_wins
            emp_acc = (cb_wins / total_c * 100.0) if total_c > 0 else 21.0
            tier = resolve_risk_tier(
                empirical_accuracy_pct=emp_acc,
                logged_losses_count=cb_logged_losses,
            )
            if net_pnl_val < 0:
                prev_cb = cb_state
                if cb_loss_streak >= tier.quit_at:
                    cb_state = "QUIT"
                    cb_size_mult = 0.0
                    cb_quit_until_idx = bar_idx_val + max(1, quit_cooldown_bars)
                elif cb_loss_streak >= tier.react_at:
                    cb_state = "REACT"
                    cb_size_mult = 0.5
                elif cb_loss_streak >= tier.alert_at:
                    cb_state = "ALERT"
                    cb_size_mult = 1.0
                if cb_state != prev_cb:
                    cb_events.append(
                        {
                            "time": bar_ts.isoformat(),
                            "prev_state": prev_cb,
                            "new_state": cb_state,
                            "streak": cb_loss_streak,
                        }
                    )

        # V2.2c: Pre-extract NumPy arrays & UTC timestamps once before the bar loop
        n_exec = len(exec_closed)
        open_arr = exec_closed["open"].to_numpy(dtype=np.float64) if n_exec else np.empty(0)
        high_arr = exec_closed["high"].to_numpy(dtype=np.float64) if n_exec else np.empty(0)
        low_arr = exec_closed["low"].to_numpy(dtype=np.float64) if n_exec else np.empty(0)
        close_arr = exec_closed["close"].to_numpy(dtype=np.float64) if n_exec else np.empty(0)
        atr_arr = atr_series.to_numpy(dtype=np.float64) if n_exec else np.empty(0)
        open_ts_list: list[pd.Timestamp] = (
            pd.to_datetime(exec_closed["bar_open_time"], utc=True).tolist() if n_exec else []
        )
        close_ts_list: list[pd.Timestamp] = (
            pd.to_datetime(exec_closed["bar_close_time"], utc=True).tolist() if n_exec else []
        )
        trade_dates_list: list[date] = [ts.date() for ts in close_ts_list]
        has_daily_for_trail = (
            cfg.runner_trail_mode == "daily_swing_low"
            and not daily_closed.empty
            and len(daily_close_ns) > 0
            and len(exec_close_ns) > 0
        )
        t_idx_arr: NDArray[np.int64] | None = None
        m_idx_arr: NDArray[np.int64] | None = None
        if precomputed_signals is None and pre_eval is not None and len(exec_close_ns) > 0:
            t_idx_arr = (
                np.asarray(
                    np.searchsorted(trend_close_ns, exec_close_ns, side="right") - 1,
                    dtype=np.int64,
                )
                if len(trend_close_ns) > 0
                else np.full(n_exec, -1, dtype=np.int64)
            )
            m_idx_arr = (
                np.asarray(
                    np.searchsorted(mom_close_ns, exec_close_ns, side="right") - 1,
                    dtype=np.int64,
                )
                if len(mom_close_ns) > 0
                else np.full(n_exec, -1, dtype=np.int64)
            )

        def _get_daily_closed_as_of(idx_val: int) -> pd.DataFrame | None:
            if not has_daily_for_trail or idx_val >= len(exec_close_ns):
                return None
            d_end_pos = int(
                np.searchsorted(daily_close_ns, int(exec_close_ns[idx_val]), side="right")
            )
            return daily_closed.iloc[:d_end_pos] if d_end_pos > 0 else None

        for i in range(sim_start_idx, sim_end_idx + 1):
            bar_open_t = open_ts_list[i]
            bar_close_t = close_ts_list[i]
            if simulate_circuit_breaker and cb_state == "QUIT" and i >= cb_quit_until_idx:
                cb_events.append(
                    {
                        "time": bar_close_t.isoformat(),
                        "prev_state": "QUIT",
                        "new_state": "INDIFFERENT",
                        "reason": "HISTORICAL_COOLDOWN_RESET",
                    }
                )
                cb_state = "INDIFFERENT"
                cb_loss_streak = 0
                cb_react_wins = 0
                cb_size_mult = 1.0

            b_open = float(open_arr[i])
            b_high = float(high_arr[i])
            b_low = float(low_arr[i])
            b_close = float(close_arr[i])
            trade_dt = trade_dates_list[i]
            atr_raw_i = float(atr_arr[i])
            exec_atr_i = atr_raw_i if np.isfinite(atr_raw_i) else None
            d_floor_i = (
                float(daily_atr_floor_arr[i])
                if i < len(daily_atr_floor_arr) and np.isfinite(daily_atr_floor_arr[i])
                else None
            )
            # Only slice daily_closed when an open position can trail (Lot 1 already exited)
            daily_closed_as_of: pd.DataFrame | None = (
                _get_daily_closed_as_of(i)
                if position is not None and position.lot1_exited and has_daily_for_trail
                else None
            )

            # 1. Manage existing open position (conservative SL-before-Target, gap-through SL)
            if position is not None:
                closed_trade = self._step_open_position(
                    pos=position,
                    bar_idx=i,
                    bar_open=b_open,
                    bar_high=b_high,
                    bar_low=b_low,
                    bar_close=b_close,
                    bar_close_t=bar_close_t,
                    exec_closed=exec_closed,
                    exec_atr5=exec_atr_i,
                    daily_atr5_floor=d_floor_i,
                    exec_tf=exec_tf,
                    exchange=exchange,
                    tick_size=tick_size,
                    overrides=cost_overrides,
                    force_close=(i == sim_end_idx),
                    single_lot_exit_mode=single_lot_exit_mode,
                    min_base_bars=runner_min_base_bars,
                    pivot_lookback=runner_pivot_lookback,
                    immediate_breakeven_on_lot1=immediate_breakeven_on_lot1,
                    runner_trail_mode=cfg.runner_trail_mode,
                    daily_closed_as_of=daily_closed_as_of,
                )
                if closed_trade is None and simulate_fno_rollover and position.segment == "FNO":
                    exp_dt = nse_monthly_expiry_date(trade_dt.year, trade_dt.month)
                    roll_dt = nse_rollover_target_date(exp_dt)
                    next_dt = bar_dates_arr[i + 1] if i < sim_end_idx else None
                    entry_dt_val = position.entry_time_utc.date()
                    days_to_exp = (exp_dt - entry_dt_val).days
                    near_expiry_open = (
                        skip_rollover_within_days > 0
                        and 0 <= days_to_exp <= skip_rollover_within_days
                    )
                    crossed_roll = (
                        exp_dt not in position.rolled_expiries
                        and not near_expiry_open
                        and entry_dt_val <= roll_dt
                        and (
                            (next_dt is not None and trade_dt <= roll_dt < next_dt)
                            or (trade_dt > roll_dt and entry_dt_val < exp_dt)
                        )
                    )
                    if crossed_roll:
                        open_qty = (
                            position.lot2_qty
                            if position.lot1_exited and position.lot1_qty > 0
                            else position.total_qty
                        )
                        roll_chg, roll_slip = self._cost_engine.compute_rollover_cost(
                            direction=position.direction,
                            price=b_close,
                            quantity=open_qty,
                            trade_date=trade_dt,
                            lot_size=position.lot_size,
                            tick_size=tick_size,
                            exchange=exchange,
                            basis_pct=rollover_basis_pct,
                            flat_inr_per_lot=rollover_flat_inr_per_lot,
                            overrides=cost_overrides,
                        )
                        position.rollover_count += 1
                        position.rollover_charges = round(position.rollover_charges + roll_chg, 2)
                        position.rollover_slippage = round(
                            position.rollover_slippage + roll_slip, 2
                        )
                        position.rolled_expiries.add(exp_dt)
                if closed_trade is not None:
                    if closed_trade.is_open_mtm:
                        open_position_mtm = closed_trade
                    else:
                        closed_trades.append(closed_trade)
                        total_slippage += closed_trade.slippage_rupees
                        equity += closed_trade.net_pnl
                        peak_equity = max(peak_equity, equity)
                        dd_now = (
                            ((peak_equity - equity) / peak_equity * 100.0)
                            if peak_equity > 0
                            else 0.0
                        )
                        max_dd_pct = max(max_dd_pct, dd_now)
                        equity_curve.append(
                            {
                                "time": bar_close_t.isoformat(),
                                "equity": round(equity, 2),
                                "drawdown_pct": round(dd_now, 4),
                            }
                        )
                        _record_cb_close(closed_trade.net_pnl, i, bar_close_t)
                    position = None

            # 2. Check pending stop entry placed on prior closed bar (P0-2 TTL/SL + P0-3 gap guard)
            if position is None and pending is not None and i >= pending.valid_from_idx:
                planned_risk = abs(pending.trigger_price - pending.initial_sl)
                gap_open_chase = (
                    pending.direction == "LONG"
                    and (
                        b_open >= pending.lot1_target
                        or (
                            planned_risk > 0
                            and (b_open - pending.trigger_price) > max_entry_gap_r * planned_risk
                        )
                    )
                ) or (
                    pending.direction == "SHORT"
                    and (
                        b_open <= pending.lot1_target
                        or (
                            planned_risk > 0
                            and (pending.trigger_price - b_open) > max_entry_gap_r * planned_risk
                        )
                    )
                )
                pattern_inv_hit = pending.pattern_invalidation_level is not None and (
                    (pending.direction == "LONG" and b_low < pending.pattern_invalidation_level)
                    or (
                        pending.direction == "SHORT"
                        and b_high > pending.pattern_invalidation_level
                    )
                )
                sl_inv_hit = (
                    (pending.direction == "LONG" and b_low <= pending.initial_sl)
                    or (pending.direction == "SHORT" and b_high >= pending.initial_sl)
                    or pattern_inv_hit
                )
                skip_this_1515_bar = (
                    strategy_key == "master_mtf_custom"
                    and cfg.skip_last_15m_entries
                    and is_last_15m_ist(bar_open_t)
                )
                skip_this_midday_bar = (
                    cfg.skip_midday_chop and is_midday_chop_ist(bar_open_t)
                )
                skip_this_afternoon_bar = (
                    strategy_key == "master_mtf_custom"
                    and cfg.morning_only_entries
                    and exec_tf not in ("1D", "1W", "1M")
                    and not is_morning_session_ist(bar_open_t)
                )
                if i >= pending.expires_at_idx:
                    pending_expired_count += 1
                    pending = None
                elif skip_this_1515_bar:
                    # AUDIT13-01: Still invalidate on SL/pattern breach; skip fill on 15:15 IST bar
                    if sl_inv_hit:
                        pending_invalidated_sl_count += 1
                        pending = None
                    else:
                        blocked_counts["last_15m_skipped"] += 1
                elif skip_this_midday_bar:
                    # V2.2a.2: Still invalidate on SL/pattern breach; defer midday chop fills
                    if sl_inv_hit:
                        pending_invalidated_sl_count += 1
                        pending = None
                    else:
                        blocked_counts["midday_chop_skipped"] += 1
                elif skip_this_afternoon_bar:
                    # V2.2b: Still invalidate on SL/pattern breach; defer 11:15-15:15 IST fills
                    if sl_inv_hit:
                        pending_invalidated_sl_count += 1
                        pending = None
                    else:
                        blocked_counts["afternoon_skipped"] += 1
                elif gap_open_chase:
                    gap_chase_rejected_count += 1
                    pending = None
                elif sl_inv_hit:
                    pending_invalidated_sl_count += 1
                    pending = None
                else:
                    filled_px, reject_reason = self._check_stop_entry_fill(
                        pending=pending,
                        bar_open=b_open,
                        bar_high=b_high,
                        bar_low=b_low,
                        segment=segment,
                        exchange=exchange,
                        trade_date=trade_dt,
                        tick_size=tick_size,
                        overrides=cost_overrides,
                        max_entry_gap_r=max_entry_gap_r,
                    )
                    if reject_reason == "GAP_CHASE_REJECTED":
                        gap_chase_rejected_count += 1
                        pending = None
                    elif filled_px is not None:
                        eff_target = pending.lot1_target
                        if filled_px != pending.trigger_price:
                            fill_risk = abs(filled_px - pending.initial_sl)
                            if fill_risk > 0:
                                if pending.direction == "LONG":
                                    min_t = round_to_tick(
                                        filled_px + cfg.lot1_rr * fill_risk, tick_size
                                    )
                                    eff_target = max(eff_target, min_t)
                                else:
                                    min_t = round_to_tick(
                                        filled_px - cfg.lot1_rr * fill_risk, tick_size
                                    )
                                    eff_target = min(eff_target, min_t)

                        cur_r = compute_one_r(
                            total_capital=equity,
                            tier=tier,
                            risk_capital_mode=risk_capital_mode,
                        )
                        eff_mult = cb_size_mult if simulate_circuit_breaker else 1.0
                        if (
                            segment == "FNO"
                            and historical_lot_mode == "historical"
                            and lot_size_resolver is not None
                        ):
                            raw_res_lot, raw_res_src = lot_size_resolver(trade_dt, filled_px)
                            entry_lot_size = max(1, int(raw_res_lot))
                            entry_lot_source = str(raw_res_src)
                        else:
                            entry_lot_size = lot_size
                            entry_lot_source = (
                                "STATIC_OVERRIDE" if segment == "FNO" else "CASH_EQUITY"
                            )
                        sized = calculate_position_size(
                            segment=segment,
                            total_capital=equity,
                            one_r_rupees=cur_r,
                            size_multiplier=eff_mult,
                            entry_price=filled_px,
                            stop_loss=pending.initial_sl,
                            lot_size=entry_lot_size,
                            symbol=symbol,
                            fno_margin_pct=margin_rate.fno_margin_pct,
                            cash_upfront_margin_pct=margin_rate.cash_upfront_pct,
                            margin_source=margin_rate.source,
                        )
                        eff_segment = segment
                        eff_lot_size = entry_lot_size
                        eff_lot_source = entry_lot_source
                        if (
                            not sized.approved
                            and sized.rejection_reason
                            in ("OVERSIZED_FOR_ACCOUNT_CAPITAL", "INSUFFICIENT_MARGIN_FOR_1_LOT")
                        ):
                            blocked_by_capital_sizing += 1
                            if segment == "FNO" and cash_fallback_on_oversized:
                                sized = calculate_position_size(
                                    segment="CASH",
                                    total_capital=equity,
                                    one_r_rupees=cur_r,
                                    size_multiplier=eff_mult,
                                    entry_price=filled_px,
                                    stop_loss=pending.initial_sl,
                                    lot_size=1,
                                    symbol=symbol,
                                    cash_upfront_margin_pct=margin_rate.cash_upfront_pct,
                                    margin_source=margin_rate.source,
                                )
                                if sized.approved and sized.total_qty > 0:
                                    cash_fallback_used_count += 1
                                    eff_segment = "CASH"
                                    eff_lot_size = 1
                                    eff_lot_source = "CASH_EQUITY"
                        if sized.approved and sized.total_qty > 0:
                            trade_seq += 1
                            position = _OpenPosition(
                                trade_id=trade_seq,
                                symbol=symbol,
                                segment=eff_segment,
                                direction=pending.direction,
                                signal_time_utc=pending.signal_time_utc,
                                entry_time_utc=bar_open_t.to_pydatetime(),
                                entry_price=filled_px,
                                initial_sl=pending.initial_sl,
                                current_sl=pending.initial_sl,
                                lot1_target=eff_target,
                                total_qty=sized.total_qty,
                                lot1_qty=sized.lot1_qty,
                                lot2_qty=sized.lot2_qty,
                                lot1_exited=False,
                                lot1_exit_price=None,
                                lot1_exit_idx=None,
                                breakeven_trailed=False,
                                planned_r_rupees=sized.planned_r_rupees,
                                entry_bar_idx=i,
                                r2_trigger_tag=pending.r2_trigger_tag,
                                r5_confluence_grade=pending.r5_confluence_grade,
                                candle_pattern=pending.candle_pattern,
                                rsi_div_tag=pending.rsi_div_tag,
                                rsi_div_daily=pending.rsi_div_daily,
                                rsi_div_hourly=pending.rsi_div_hourly,
                                rsi_div_weekly=pending.rsi_div_weekly,
                                divergence_priority=pending.divergence_priority,
                                divergence_suggestion=pending.divergence_suggestion,
                                divergence_note=pending.divergence_note,
                                lot_size=eff_lot_size,
                                lot_source=eff_lot_source,
                            )
                            # Conservative intra-bar check on entry bar (BT-001)
                            entry_daily_slice = (
                                _get_daily_closed_as_of(i)
                                if has_daily_for_trail
                                and (
                                    (position.direction == "LONG" and b_high >= eff_target)
                                    or (position.direction == "SHORT" and b_low <= eff_target)
                                )
                                else None
                            )
                            closed_same = self._step_open_position(
                                pos=position,
                                bar_idx=i,
                                bar_open=b_open,
                                bar_high=b_high,
                                bar_low=b_low,
                                bar_close=b_close,
                                bar_close_t=bar_close_t,
                                exec_closed=exec_closed,
                                exec_atr5=exec_atr_i,
                                daily_atr5_floor=d_floor_i,
                                exec_tf=exec_tf,
                                exchange=exchange,
                                tick_size=tick_size,
                                overrides=cost_overrides,
                                force_close=(i == sim_end_idx),
                                allow_gap_open_check=False,
                                single_lot_exit_mode=single_lot_exit_mode,
                                min_base_bars=runner_min_base_bars,
                                pivot_lookback=runner_pivot_lookback,
                                immediate_breakeven_on_lot1=immediate_breakeven_on_lot1,
                                runner_trail_mode=cfg.runner_trail_mode,
                                daily_closed_as_of=entry_daily_slice,
                            )
                            if closed_same is not None:
                                if closed_same.is_open_mtm:
                                    open_position_mtm = closed_same
                                else:
                                    closed_trades.append(closed_same)
                                    total_slippage += closed_same.slippage_rupees
                                    equity += closed_same.net_pnl
                                    peak_equity = max(peak_equity, equity)
                                    dd_now = (
                                        ((peak_equity - equity) / peak_equity * 100.0)
                                        if peak_equity > 0
                                        else 0.0
                                    )
                                    max_dd_pct = max(max_dd_pct, dd_now)
                                    equity_curve.append(
                                        {
                                            "time": bar_close_t.isoformat(),
                                            "equity": round(equity, 2),
                                            "drawdown_pct": round(dd_now, 4),
                                        }
                                    )
                                    _record_cb_close(closed_same.net_pnl, i, bar_close_t)
                                position = None
                        pending = None

            # 3. Evaluate strategy at bar close i for potential bar i+1 entry
            if (
                position is None
                and pending is None
                and i >= sim_start_idx
                and i < sim_end_idx
            ):
                if simulate_circuit_breaker and cb_state == "QUIT":
                    blocked_counts["quit_lock"] += 1
                    continue
                sig = None
                if precomputed_signals is not None and i in precomputed_signals:
                    sig = precomputed_signals[i]
                elif precomputed_signals is None and pre_eval is not None:
                    t_i = int(t_idx_arr[i]) if t_idx_arr is not None else -1
                    m_i = int(m_idx_arr[i]) if m_idx_arr is not None else -1
                    sig, block_key = self._eval_fast_bar(
                        symbol=symbol,
                        segment=segment,
                        strategy_key=strategy_key,
                        style=style,
                        directions=directions,
                        bar_idx=i,
                        bar_close_t=bar_close_t,
                        t_idx=t_i,
                        m_idx=m_i,
                        tick_size=tick_size,
                        cache=pre_eval,
                        cfg=cfg,
                    )
                    if block_key is not None and block_key in blocked_counts:
                        blocked_counts[block_key] += 1

                if (
                    sig is not None
                    and sig.is_confirmed_entry
                    and sig.entry_price is not None
                    and sig.stop_loss is not None
                    and sig.lot1_target is not None
                ):
                    signals_fired += 1
                    is_confirm_stop = (
                        sig.confirm_status == "HIGH_BREAK_STOP"
                        and strategy_key in ("master_mtf_custom", *GFS_STRATEGY_KEYS)
                    )
                    ttl_bars = 3 if is_confirm_stop else max(1, eff_max_pending_bars)
                    pat_inv_lvl = (
                        (
                            sig.pattern_low
                            if sig.direction == "LONG"
                            else sig.pattern_high
                        )
                        if sig.confirm_status == "HIGH_BREAK_STOP"
                        else None
                    )
                    pending = _PendingOrder(
                        direction=sig.direction,
                        trigger_price=sig.entry_price,
                        initial_sl=sig.stop_loss,
                        lot1_target=sig.lot1_target,
                        signal_time_utc=bar_close_t.to_pydatetime(),
                        valid_from_idx=i + 1,
                        expires_at_idx=i + 1 + ttl_bars,
                        r2_trigger_tag=sig.r2_trigger_tag,
                        r5_confluence_grade=sig.r5_confluence_grade,
                        candle_pattern=sig.price_action_tag,
                        rsi_div_tag=sig.rsi_div_tag,
                        rsi_div_daily=sig.rsi_div_daily,
                        rsi_div_hourly=sig.rsi_div_hourly,
                        rsi_div_weekly=sig.rsi_div_weekly,
                        divergence_priority=sig.divergence_priority,
                        divergence_suggestion=sig.divergence_suggestion,
                        divergence_note=sig.divergence_note,
                        pattern_invalidation_level=pat_inv_lvl,
                    )

        audit_inputs = [
            TradeRecordForAudit(
                direction=t.direction,
                gross_pnl=t.gross_pnl,
                total_charges=t.total_charges,
                net_pnl=t.net_pnl,
                realized_r=t.realized_r,
            )
            for t in closed_trades
        ]
        perf_split = compute_split_performance(audit_inputs)
        all_audit = perf_split["all"]

        if run_mc:
            r_multiples = [t.realized_r for t in closed_trades]
            mc_res = run_monte_carlo(
                r_multiples,
                initial_capital=initial_capital,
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
            flat_band = [round(initial_capital, 2)]
            mc_res = MonteCarloResult(
                n_runs=0,
                mode=mc_mode,
                sizing_mode="fixed_R",
                random_seed=random_seed,
                initial_capital=initial_capital,
                horizon_trades=0,
                terminal_p5=initial_capital,
                terminal_p25=initial_capital,
                terminal_p50=initial_capital,
                terminal_p75=initial_capital,
                terminal_p95=initial_capital,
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

        warnings: list[str] = []
        if include_survivorship_warning:
            warnings.append(
                "Survivorship & Corporate Actions Disclosure (BT-001): Historical runs on "
                "current watchlists or unadjusted prices may omit delisted tickers or splits."
            )
        if eod_fallback_used:
            warnings.append(
                f"POSITIONAL_EOD_FALLBACK (1W/1D/1D) applied for {symbol}: "
                "intraday candles unavailable in Parquet; degraded to Weekly Trend / Daily Exec."
            )
        if open_position_mtm is not None:
            warnings.append(
                f"Open position MTM at series end ({open_position_mtm.direction} "
                f"#{open_position_mtm.trade_id}, ₹{open_position_mtm.net_pnl:,.2f}) "
                "excluded from closed Win Rate, Expectancy, Profit Factor & Monte Carlo."
            )
        if (
            clamped_start_date is not None
            and first_available_date is not None
            and (
                (start_date is not None and clamped_start_date > start_date)
                or clamped_start_date > first_available_date
            )
        ):
            ref_req = start_date.isoformat() if start_date else first_available_date.isoformat()
            warnings.append(
                f"Backtest clamped to {clamped_start_date.isoformat()} based on {symbol} "
                f"listing/first bar ({first_available_date.isoformat()}) + "
                f"{start_idx} warmup bars (requested {ref_req})."
            )
        if cash_fallback_used_count > 0:
            warnings.append(
                f"Cash-Equivalent Sizing active for {cash_fallback_used_count} signal(s): "
                f"1-lot F&O risk ({lot_size} qty) exceeded current 1R (Rs {one_r:,.0f}) "
                f"on capital Rs {initial_capital:,.0f}."
            )

        summary_note = self._build_diagnostic_note(
            symbol=symbol,
            total_trades=len(closed_trades),
            signals_fired=signals_fired,
            blocked_by_capital_sizing=blocked_by_capital_sizing,
            cash_fallback_used_count=cash_fallback_used_count,
            blocked_counts=blocked_counts,
            one_r=one_r,
            lot_size=lot_size,
            bars_count=len(exec_closed),
            warmup_bars=start_idx,
        )
        if len(closed_trades) == 0 and summary_note:
            warnings.append(summary_note)

        sizing_mode = (
            "CASH_EQUIVALENT_FALLBACK"
            if cash_fallback_used_count > 0
            else ("STRICT_FNO_LOT" if segment == "FNO" else "CASH_EQUITY")
        )
        first_avail_iso = first_available_date.isoformat() if first_available_date else None
        exact_hist_lot_trades = sum(
            1 for t in closed_trades if t.lot_source == "EXACT_OPTIONS_CA_LOT"
        )
        sebi_fallback_lot_trades = sum(
            1 for t in closed_trades if t.lot_source == "SEBI_REGIME_FALLBACK"
        )
        diagnostic = {
            "bars_evaluated": max(0, (sim_end_idx - sim_start_idx + 1)),
            "warmup_bars": start_idx,
            "first_available_date": first_avail_iso,
            "clamped_start_date": clamped_start_date.isoformat() if clamped_start_date else None,
            "requested_start_date": start_date.isoformat() if start_date else None,
            "signals_fired": signals_fired,
            "trades_executed": len(closed_trades),
            "blocked_by_capital_sizing": blocked_by_capital_sizing,
            "cash_fallback_used_count": cash_fallback_used_count,
            "pending_expired_count": pending_expired_count,
            "pending_invalidated_sl_count": pending_invalidated_sl_count,
            "gap_chase_rejected_count": gap_chase_rejected_count,
            "circuit_breaker_events": cb_events,
            "sizing_mode": sizing_mode,
            "lot_mode": historical_lot_mode,
            "exact_hist_lot_trades": exact_hist_lot_trades,
            "sebi_fallback_lot_trades": sebi_fallback_lot_trades,
            "eod_fallback_used": eod_fallback_used,
            "regime_gate_blocked": blocked_counts["regime_gate_blocked"],
            "opposing_divergence_blocked": blocked_counts["opposing_divergence_blocked"],
            "sl_too_tight": blocked_counts["sl_too_tight"],
            "midday_chop_skipped": blocked_counts["midday_chop_skipped"],
            "afternoon_skipped": blocked_counts["afternoon_skipped"],
            "blocked_counts": blocked_counts,
            "summary_note": summary_note,
        }

        start_date_str = (
            str(pd.Timestamp(exec_closed["bar_open_time"].iloc[sim_start_idx]).date())
            if not exec_closed.empty and sim_start_idx <= sim_end_idx
            else ""
        )
        end_date_str = (
            str(pd.Timestamp(exec_closed["bar_close_time"].iloc[sim_end_idx]).date())
            if not exec_closed.empty and sim_start_idx <= sim_end_idx
            else ""
        )
        cost_schedule_applied = (
            f"{cost_sched_version}_STRESS_TEST"
            if start_date_str and start_date_str < cost_sched_version
            else cost_sched_version
        )
        data_mode_label = (
            "POSITIONAL_EOD_FALLBACK" if eod_fallback_used else "MTF"
        )

        overview = {
            "symbol": symbol,
            "segment": segment,
            "style_profile": style.value,
            "exec_tf": exec_tf,
            "initial_capital": round(initial_capital, 2),
            "final_equity": round(equity, 2),
            "net_profit": round(equity - initial_capital, 2),
            "net_profit_pct": round((equity - initial_capital) / initial_capital * 100.0, 2)
            if initial_capital > 0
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
            "data_mode": data_mode_label,
            "sizing_mode": sizing_mode,
            "open_position_mtm": asdict(open_position_mtm) if open_position_mtm else None,
            "diagnostic": diagnostic,
        }

        properties = {
            "strategy_key": strategy_key,
            "strategy_version": ENGINE_VERSION,
            "engine_version": ENGINE_VERSION,
            "cost_schedule_version": cost_sched_version,
            "cost_schedule_applied": cost_schedule_applied,
            "single_lot_exit_mode": single_lot_exit_mode,
            "simulate_circuit_breaker": simulate_circuit_breaker,
            "max_pending_bars": eff_max_pending_bars,
            "max_entry_gap_r": max_entry_gap_r,
            "exec_tf": exec_tf,
            "simulate_fno_rollover": simulate_fno_rollover,
            "rollover_basis_pct": rollover_basis_pct,
            "rollover_flat_inr_per_lot": rollover_flat_inr_per_lot,
            "skip_rollover_within_days": skip_rollover_within_days,
            "immediate_breakeven_on_lot1": immediate_breakeven_on_lot1,
            "sl_mode": cfg.sl_mode,
            "min_sl_pct": cfg.min_sl_pct,
            "regime_gate_enabled": cfg.regime_gate_enabled,
            "regime_gate_mode": resolve_regime_gate_mode(cfg),
            "skip_midday_chop": cfg.skip_midday_chop,
            "block_opposing_divergence": cfg.block_opposing_divergence,
            "runner_min_base_bars": runner_min_base_bars,
            "runner_pivot_lookback": runner_pivot_lookback,
            "data_hash": data_hash,
            "random_seed": random_seed,
            "mc_runs": mc_runs,
            "mc_mode": mc_mode,
            "start_date": start_date_str,
            "end_date": end_date_str,
            "tick_size": tick_size,
            "lot_size": lot_size,
            "lot_mode": historical_lot_mode,
            "sizing_mode": sizing_mode,
            "directions": list(directions),
            "cost_overrides": asdict(cost_overrides) if cost_overrides else None,
            "diagnostic": diagnostic,
        }

        return BacktestReport(
            overview=overview,
            performance_summary=perf_split,
            list_of_trades=closed_trades,
            properties=properties,
            monte_carlo=mc_res,
            warnings=warnings,
            data_hash=data_hash,
            engine_version=ENGINE_VERSION,
            cost_schedule_version=cost_sched_version,
            random_seed=random_seed,
            open_position_mtm=open_position_mtm,
        )

    def _check_stop_entry_fill(
        self,
        *,
        pending: _PendingOrder,
        bar_open: float,
        bar_high: float,
        bar_low: float,
        segment: str,
        exchange: str,
        trade_date: Any,
        tick_size: float,
        overrides: CostOverrides | None,
        max_entry_gap_r: float = 0.5,
    ) -> tuple[float | None, str | None]:
        planned_risk = abs(pending.trigger_price - pending.initial_sl)
        slip = self._cost_engine.compute_slippage_per_unit(
            price=pending.trigger_price,
            tick_size=tick_size,
            segment=segment,
            trade_date=trade_date,
            exchange=exchange,
            overrides=overrides,
        )
        if pending.direction == "LONG":
            # P0-3: Reject gap beyond lot1_target or excessive chase gap (> max_entry_gap_r * R)
            if bar_open >= pending.lot1_target or (
                planned_risk > 0
                and (bar_open - pending.trigger_price) > max_entry_gap_r * planned_risk
            ):
                return None, "GAP_CHASE_REJECTED"
            if bar_high < pending.trigger_price:
                return None, None
            raw = max(bar_open, pending.trigger_price)
            return round(raw + slip, 6), None

        if bar_open <= pending.lot1_target or (
            planned_risk > 0
            and (pending.trigger_price - bar_open) > max_entry_gap_r * planned_risk
        ):
            return None, "GAP_CHASE_REJECTED"
        if bar_low > pending.trigger_price:
            return None, None
        raw = min(bar_open, pending.trigger_price)
        return round(raw - slip, 6), None

    def _step_open_position(
        self,
        *,
        pos: _OpenPosition,
        bar_idx: int,
        bar_open: float,
        bar_high: float,
        bar_low: float,
        bar_close: float,
        bar_close_t: pd.Timestamp,
        exec_closed: pd.DataFrame,
        exec_atr5: float | None,
        daily_atr5_floor: float | None,
        exec_tf: str,
        exchange: str,
        tick_size: float,
        overrides: CostOverrides | None,
        force_close: bool,
        allow_gap_open_check: bool = True,
        single_lot_exit_mode: Literal["TRAIL_AFTER_T1", "EXIT_AT_T1"] = "TRAIL_AFTER_T1",
        min_base_bars: int = 5,
        pivot_lookback: int = 5,
        immediate_breakeven_on_lot1: bool = True,
        runner_trail_mode: RunnerTrailMode = "atr_pivot",
        daily_closed_as_of: pd.DataFrame | None = None,
    ) -> SimulatedBacktestTrade | None:
        trade_dt = bar_close_t.date()
        slip = self._cost_engine.compute_slippage_per_unit(
            price=pos.current_sl,
            tick_size=tick_size,
            segment=pos.segment,
            trade_date=trade_dt,
            exchange=exchange,
            overrides=overrides,
        )

        # Conservative BT-001 Rule 1: Gap-through SL at bar Open ALWAYS checked first
        if allow_gap_open_check:
            if pos.direction == "LONG" and bar_open <= pos.current_sl:
                exit_px = round(bar_open - slip, 6)
                return self._finalize_trade(
                    pos=pos,
                    lot2_exit_px=exit_px,
                    exit_time_t=bar_close_t,
                    exit_reason="GAP_THROUGH_SL",
                    exchange=exchange,
                    tick_size=tick_size,
                    overrides=overrides,
                )
            if pos.direction == "SHORT" and bar_open >= pos.current_sl:
                exit_px = round(bar_open + slip, 6)
                return self._finalize_trade(
                    pos=pos,
                    lot2_exit_px=exit_px,
                    exit_time_t=bar_close_t,
                    exit_reason="GAP_THROUGH_SL",
                    exchange=exchange,
                    tick_size=tick_size,
                    overrides=overrides,
                )

        # Conservative BT-001 Rule 2: Intra-bar Stop-Loss BEFORE Target
        sl_hit = (
            (pos.direction == "LONG" and bar_low <= pos.current_sl)
            or (pos.direction == "SHORT" and bar_high >= pos.current_sl)
        )
        if sl_hit:
            exit_px = (
                round(pos.current_sl - slip, 6)
                if pos.direction == "LONG"
                else round(pos.current_sl + slip, 6)
            )
            return self._finalize_trade(
                pos=pos,
                lot2_exit_px=exit_px,
                exit_time_t=bar_close_t,
                exit_reason="BREAKEVEN_TRAIL_SL" if pos.breakeven_trailed else "STOP_LOSS",
                exchange=exchange,
                tick_size=tick_size,
                overrides=overrides,
            )

        # Lot 1 partial target OR Single-lot fallback virtual T1 milestone / exit (P0-1, P1-2)
        if not pos.lot1_exited:
            t1_hit = (
                (pos.direction == "LONG" and bar_high >= pos.lot1_target)
                or (pos.direction == "SHORT" and bar_low <= pos.lot1_target)
            )
            if t1_hit:
                slip_l1 = self._cost_engine.compute_slippage_per_unit(
                    price=pos.lot1_target,
                    tick_size=tick_size,
                    segment=pos.segment,
                    trade_date=trade_dt,
                    exchange=exchange,
                    overrides=overrides,
                )
                if pos.lot1_qty > 0:
                    pos.lot1_exited = True
                    pos.lot1_exit_price = (
                        round(pos.lot1_target - slip_l1, 6)
                        if pos.direction == "LONG"
                        else round(pos.lot1_target + slip_l1, 6)
                    )
                    pos.lot1_exit_idx = bar_idx
                    pos.lot1_exit_time_utc = bar_close_t.isoformat()
                elif pos.lot2_qty > 0:
                    if single_lot_exit_mode == "EXIT_AT_T1":
                        exit_px = (
                            round(pos.lot1_target - slip_l1, 6)
                            if pos.direction == "LONG"
                            else round(pos.lot1_target + slip_l1, 6)
                        )
                        return self._finalize_trade(
                            pos=pos,
                            lot2_exit_px=exit_px,
                            exit_time_t=bar_close_t,
                            exit_reason="SINGLE_LOT_T1_EXIT",
                            exchange=exchange,
                            tick_size=tick_size,
                            overrides=overrides,
                        )
                    # TRAIL_AFTER_T1: virtual T1 milestone arms breakeven + ATR(5) runner trail
                    pos.lot1_exited = True
                    pos.lot1_exit_price = None
                    pos.lot1_exit_idx = bar_idx
                    pos.lot1_exit_time_utc = bar_close_t.isoformat()

        # After Lot 1 exits/milestone, evaluate shared runner trail helper (P1-2, RISK-006)
        if pos.lot1_exited and pos.lot1_exit_idx is not None:
            bars_since_l1 = exec_closed.iloc[pos.lot1_exit_idx : bar_idx + 1]
            trail_res = compute_runner_trail_stop(
                direction=pos.direction,
                entry_price=pos.entry_price,
                current_sl=pos.current_sl,
                lot1_exited=True,
                bars_since_lot1=bars_since_l1,
                exec_tf=exec_tf,
                exec_atr5=exec_atr5,
                daily_atr5_floor=daily_atr5_floor,
                breakeven_already_armed=pos.breakeven_trailed,
                tick_size=tick_size,
                min_base_bars=min_base_bars,
                pivot_lookback=pivot_lookback,
                immediate_breakeven_on_lot1=immediate_breakeven_on_lot1,
                runner_trail_mode=runner_trail_mode,
                daily_closed=daily_closed_as_of,
            )
            if trail_res.breakeven_armed:
                pos.breakeven_trailed = True
            if trail_res.should_ratchet:
                pos.current_sl = trail_res.new_sl

        if force_close:
            exit_px = (
                round(bar_close - slip, 6)
                if pos.direction == "LONG"
                else round(bar_close + slip, 6)
            )
            return self._finalize_trade(
                pos=pos,
                lot2_exit_px=exit_px,
                exit_time_t=bar_close_t,
                exit_reason="END_OF_SERIES_MTM",
                exchange=exchange,
                tick_size=tick_size,
                overrides=overrides,
                is_open_mtm=True,
            )

        return None

    def _finalize_trade(
        self,
        *,
        pos: _OpenPosition,
        lot2_exit_px: float,
        exit_time_t: pd.Timestamp,
        exit_reason: str,
        exchange: str,
        tick_size: float,
        overrides: CostOverrides | None,
        is_open_mtm: bool = False,
    ) -> SimulatedBacktestTrade:
        sign = 1.0 if pos.direction == "LONG" else -1.0
        entry_dt = pos.entry_time_utc.date()
        l2_dt = exit_time_t.date()
        if pos.lot1_exited and pos.lot1_exit_price is not None and pos.lot1_qty > 0:
            gross_l1 = (pos.lot1_exit_price - pos.entry_price) * pos.lot1_qty * sign
            gross_l2 = (lot2_exit_px - pos.entry_price) * pos.lot2_qty * sign
            gross_pnl = gross_l1 + gross_l2
            l1_px: float | None = pos.lot1_exit_price
            l1_iso = pos.lot1_exit_time_utc
            l1_dt = (
                pd.Timestamp(l1_iso).tz_convert("UTC").date() if l1_iso else l2_dt
            )
            separate_exits = l1_iso is None or l1_iso != exit_time_t.isoformat()
            if separate_exits:
                exit_legs = [
                    (pos.lot1_exit_price, pos.lot1_qty, l1_dt),
                    (lot2_exit_px, pos.lot2_qty, l2_dt),
                ]
            else:
                weighted_exit = (
                    pos.lot1_exit_price * pos.lot1_qty + lot2_exit_px * pos.lot2_qty
                ) / pos.total_qty
                exit_legs = [(weighted_exit, pos.total_qty, l2_dt)]
        else:
            gross_pnl = (lot2_exit_px - pos.entry_price) * pos.total_qty * sign
            exit_legs = [(lot2_exit_px, pos.total_qty, l2_dt)]
            l1_px = None

        costs = self._cost_engine.compute_split_round_trip(
            direction=pos.direction,
            entry_price=pos.entry_price,
            entry_date=entry_dt,
            total_qty=pos.total_qty,
            exit_legs=exit_legs,
            segment=pos.segment,
            tick_size=tick_size,
            exchange=exchange,
            overrides=overrides,
        )
        # P2: Fold rollover slippage into gross_pnl (matching entry/exit slippage)
        # so gross_pnl - total_charges == net_pnl holds cleanly to rounding.
        total_charges = round(costs.total_charges + pos.rollover_charges, 2)
        total_slippage = round(costs.slippage_rupees + pos.rollover_slippage, 2)
        gross_rounded = round(gross_pnl - pos.rollover_slippage, 2)
        net_pnl = round(gross_rounded - total_charges, 2)
        realized_r = (net_pnl / pos.planned_r_rupees) if pos.planned_r_rupees > 0 else 0.0
        actual_risk_rupees = round(abs(pos.entry_price - pos.initial_sl) * pos.total_qty, 2)
        trade_r = round(net_pnl / actual_risk_rupees, 4) if actual_risk_rupees > 0 else 0.0

        return SimulatedBacktestTrade(
            trade_id=pos.trade_id,
            symbol=pos.symbol,
            segment=pos.segment,
            direction=pos.direction,
            signal_time_utc=pos.signal_time_utc.isoformat(),
            entry_time_utc=pos.entry_time_utc.isoformat(),
            exit_time_utc=exit_time_t.isoformat(),
            entry_price=round(pos.entry_price, 4),
            initial_sl=round(pos.initial_sl, 4),
            lot1_target=round(pos.lot1_target, 4),
            total_qty=pos.total_qty,
            lot1_qty=pos.lot1_qty,
            lot2_qty=pos.lot2_qty,
            lot1_exit_price=round(l1_px, 4) if l1_px is not None else None,
            lot2_exit_price=round(lot2_exit_px, 4),
            exit_reason=exit_reason,
            breakeven_trailed=pos.breakeven_trailed,
            gross_pnl=gross_rounded,
            total_charges=total_charges,
            slippage_rupees=total_slippage,
            net_pnl=net_pnl,
            planned_r_rupees=round(pos.planned_r_rupees, 2),
            realized_r=round(realized_r, 4),
            lot1_exit_time_utc=pos.lot1_exit_time_utc,
            r2_trigger_tag=pos.r2_trigger_tag,
            r5_confluence_grade=pos.r5_confluence_grade,
            is_open_mtm=is_open_mtm,
            rollover_count=pos.rollover_count,
            rollover_charges=round(pos.rollover_charges, 2),
            rollover_slippage=round(pos.rollover_slippage, 2),
            actual_risk_rupees=actual_risk_rupees,
            trade_r=trade_r,
            lot_size=pos.lot_size,
            lot_source=pos.lot_source,
            candle_pattern=pos.candle_pattern,
            rsi_div_tag=pos.rsi_div_tag,
            rsi_div_daily=pos.rsi_div_daily,
            rsi_div_hourly=pos.rsi_div_hourly,
            rsi_div_weekly=pos.rsi_div_weekly,
            divergence_priority=pos.divergence_priority,
            divergence_suggestion=pos.divergence_suggestion,
            divergence_note=pos.divergence_note,
        )

    @staticmethod
    def _build_diagnostic_note(
        *,
        symbol: str,
        total_trades: int,
        signals_fired: int,
        blocked_by_capital_sizing: int,
        cash_fallback_used_count: int,
        blocked_counts: dict[str, int],
        one_r: float,
        lot_size: int,
        bars_count: int,
        warmup_bars: int,
    ) -> str:
        if bars_count <= warmup_bars:
            return (
                f"0 trades on {symbol}: only {bars_count} closed bars available "
                f"(needs > {warmup_bars} warmup bars)."
            )
        if total_trades == 0:
            if signals_fired > 0 and blocked_by_capital_sizing > 0:
                return (
                    f"0 trades on {symbol}: {signals_fired} signal(s) fired but blocked by F&O "
                    f"1-lot risk > 1R (Rs {one_r:,.0f}, lot_size={lot_size}). "
                    "Enable Cash-Equivalent Sizing or raise capital."
                )
            top_block = max(blocked_counts.items(), key=lambda kv: kv[1])[0]
            pa_wait = blocked_counts["price_action_wait"]
            return (
                f"0 trades on {symbol} across {bars_count} bars: primary filter block = "
                f"{top_block} ({blocked_counts[top_block]} bars; price_action_wait={pa_wait})."
            )
        if cash_fallback_used_count > 0:
            return (
                f"Executed {total_trades} trade(s) on {symbol} ({cash_fallback_used_count} via "
                "Cash-Equivalent fallback because 1 F&O lot="
                f"{lot_size} exceeded 1R=Rs {one_r:,.0f})."
            )
        return f"Executed {total_trades} trade(s) on {symbol} across {bars_count} closed bars."

    def _build_fast_signal_cache(
        self,
        *,
        strategy_key: str,
        style: StyleProfile,
        trend_closed: pd.DataFrame,
        mom_closed: pd.DataFrame,
        exec_closed: pd.DataFrame,
        atr_series: pd.Series,
        atr_14_series: pd.Series,
        daily_closed: pd.DataFrame | None = None,
        daily_close_ns: NDArray[np.int64] | None = None,
        weekly_closed: pd.DataFrame | None = None,
        weekly_close_ns: NDArray[np.int64] | None = None,
        monthly_closed: pd.DataFrame | None = None,
        monthly_close_ns: NDArray[np.int64] | None = None,
        exec_close_ns: NDArray[np.int64] | None = None,
        atr_period: int = 5,
        cfg: SahilParams | None = None,
        nifty_daily_df: pd.DataFrame | None = None,
        nifty_regime_arrays: RegimeArrays | None = None,
    ) -> dict[str, Any]:
        params = cfg or SahilParams()
        e_len = len(exec_closed)
        exec_ns = exec_close_ns if exec_close_ns is not None else np.empty(0, dtype="int64")

        def _causal_align_bool_ema(
            htf_df: pd.DataFrame | None,
            htf_ns: NDArray[np.int64] | None,
        ) -> tuple[NDArray[np.bool_], NDArray[np.bool_], bool]:
            if (
                htf_df is None
                or htf_ns is None
                or htf_df.empty
                or len(htf_ns) == 0
                or len(htf_df) < 50
            ):
                return np.zeros(e_len, dtype=bool), np.zeros(e_len, dtype=bool), False
            c = htf_df["close"].to_numpy(dtype=float)
            e20 = ema(htf_df["close"], 20).to_numpy(dtype=float)
            e50 = ema(htf_df["close"], 50).to_numpy(dtype=float)
            bull = (c > e20) & (e20 > e50)
            bear = (c < e20) & (e20 < e50)
            idx = np.searchsorted(htf_ns, exec_ns, side="right") - 1
            valid = idx >= 0
            out_b = np.zeros(e_len, dtype=bool)
            out_s = np.zeros(e_len, dtype=bool)
            out_b[valid] = bull[idx[valid]]
            out_s[valid] = bear[idx[valid]]
            return out_b, out_s, True

        # Causal daily ATR(5) carry-forward floor onto exec bars (P1-1)
        d_atr_floor = np.full(e_len, np.nan)
        if (
            daily_closed is not None
            and daily_close_ns is not None
            and not daily_closed.empty
            and len(daily_closed) >= atr_period + 1
            and len(daily_close_ns) > 0
            and len(exec_ns) == e_len
        ):
            d_atr_vals = atr(daily_closed, period=atr_period).to_numpy(dtype=float)
            d_idx = np.searchsorted(daily_close_ns, exec_ns, side="right") - 1
            d_valid = d_idx >= 0
            d_atr_floor[d_valid] = d_atr_vals[d_idx[d_valid]]

        need_ema3 = strategy_key == "ema_score_leader"
        if need_ema3:
            m_bull, m_bear, m_avail = _causal_align_bool_ema(monthly_closed, monthly_close_ns)
            w_bull, w_bear, w_avail = _causal_align_bool_ema(weekly_closed, weekly_close_ns)
            d_bull, d_bear, d_avail = _causal_align_bool_ema(daily_closed, daily_close_ns)
        else:
            empty_b = np.zeros(e_len, dtype=bool)
            m_bull = m_bear = w_bull = w_bear = d_bull = d_bear = empty_b
            m_avail = w_avail = d_avail = False
        # Precompute Trend arrays once (skip unused EMAs)
        t_len = len(trend_closed)
        if t_len >= 28 and strategy_key in ("sahil_5param", "master_mtf_custom"):
            t_adx_df = adx_dmi(trend_closed, 14)
            t_adx = t_adx_df["adx"].to_numpy(dtype=float)
            t_pdi = t_adx_df["plus_di"].to_numpy(dtype=float)
            t_mdi = t_adx_df["minus_di"].to_numpy(dtype=float)
        else:
            t_adx = np.full(t_len, np.nan)
            t_pdi = np.full(t_len, np.nan)
            t_mdi = np.full(t_len, np.nan)
        t_e20 = np.empty(0, dtype=float)
        t_e50 = np.empty(0, dtype=float)
        t_close = np.empty(0, dtype=float)

        # Precompute Momentum arrays once (only active oscillators)
        m_len = len(mom_closed)
        osc_cfg = params.momentum_oscillator.upper()
        need_mom_block = strategy_key in ("sahil_5param", "master_mtf_custom")
        need_stoch = need_mom_block and (
            style == StyleProfile.SCALPING or osc_cfg in ("STOCH5", "STOCH_RSI")
        )
        need_srsi = need_mom_block and (
            style == StyleProfile.SCALPING or osc_cfg == "STOCH_RSI"
        )
        if m_len >= 10 and need_mom_block:
            m_rsi5 = rsi(mom_closed["close"], params.rsi_period).to_numpy(dtype=float)
            m_stoch5 = (
                stochastic_k(mom_closed, 5).to_numpy(dtype=float)
                if need_stoch
                else np.full(m_len, np.nan)
            )
            m_srsi = (
                stoch_rsi(mom_closed["close"], params.rsi_period, 5).to_numpy(dtype=float)
                if need_srsi
                else np.full(m_len, np.nan)
            )
        else:
            m_rsi5 = np.full(m_len, np.nan)
            m_stoch5 = np.full(m_len, np.nan)
            m_srsi = np.full(m_len, np.nan)
        m_cci20 = np.empty(0, dtype=float)

        # Precompute Exec arrays once (skip dead indicators per strategy_key)
        e_len = len(exec_closed)
        if strategy_key == "mod_bb_pullback" and e_len >= 20:
            e_bb = modified_bollinger(exec_closed["close"], 20, 1.0)
            e_bb_up = e_bb["upper"].to_numpy(dtype=float)
            e_bb_mid = e_bb["mid"].to_numpy(dtype=float)
            e_bb_low = e_bb["lower"].to_numpy(dtype=float)
        else:
            e_bb_up = e_bb_mid = e_bb_low = np.full(e_len, np.nan)
        need_exec_adx = strategy_key in (
            "adx_3atr_swing",
            "mod_bb_pullback",
            "range_retest",
            "ema_score_leader",
        )
        e_adx_df = adx_dmi(exec_closed, 14) if need_exec_adx and e_len >= 28 else None
        e_adx = (
            e_adx_df["adx"].to_numpy(dtype=float)
            if e_adx_df is not None
            else np.full(e_len, np.nan)
        )
        e_pdi = (
            e_adx_df["plus_di"].to_numpy(dtype=float)
            if e_adx_df is not None
            else np.full(e_len, np.nan)
        )
        e_mdi = (
            e_adx_df["minus_di"].to_numpy(dtype=float)
            if e_adx_df is not None
            else np.full(e_len, np.nan)
        )
        e_e20 = np.empty(0, dtype=float)
        e_e50 = np.empty(0, dtype=float)

        e_high_arr = exec_closed["high"].to_numpy(dtype=float)
        e_low_arr = exec_closed["low"].to_numpy(dtype=float)
        e_full_hi = (
            np.maximum.accumulate(e_high_arr)
            if strategy_key == "mod_bb_pullback" and e_len > 0
            else np.empty(0, dtype=float)
        )
        e_full_lo = (
            np.minimum.accumulate(e_low_arr)
            if strategy_key == "mod_bb_pullback" and e_len > 0
            else np.empty(0, dtype=float)
        )
        is_gfs_cache = strategy_key in GFS_STRATEGY_KEYS
        is_swing_scanner_cache = strategy_key in (
            "adx_3atr_swing",
            "mod_bb_pullback",
            "range_retest",
            "ema_score_leader",
        )
        is_daily_exec = (
            is_gfs_cache
            or is_swing_scanner_cache
            or style in (StyleProfile.POSITIONAL, StyleProfile.TREND_INVEST)
        )
        # V2.3: Universal causal RSI(14) divergence precomputed for ALL 8 strategies (advisory only
        # unless params.block_opposing_divergence is True).
        e_div_tags = (
            divergence_tags_by_bar(exec_closed, rsi_period=14)
            if e_len > 0 and not is_daily_exec
            else []
        )
        gfs_arrays: GfsArrays | None = (
            precompute_gfs_arrays(
                exec_daily_closed=exec_closed,
                exec_close_ns=exec_ns,
                weekly_closed=weekly_closed,
                weekly_close_ns=weekly_close_ns,
                monthly_closed=monthly_closed,
                monthly_close_ns=monthly_close_ns,
            )
            if is_gfs_cache and e_len > 0
            else None
        )
        d_div_raw: list[str] = []
        d_close_idx_arr: NDArray[np.int64] = np.full(e_len, -1, dtype=np.int64)
        if (
            daily_closed is not None
            and daily_close_ns is not None
            and not daily_closed.empty
            and len(daily_close_ns) > 0
            and len(exec_ns) == e_len
        ):
            d_close_idx_arr = np.asarray(
                np.searchsorted(daily_close_ns, exec_ns, side="right") - 1,
                dtype=np.int64,
            )
            d_div_raw = [str(t) for t in divergence_tags_by_bar(daily_closed, rsi_period=14)]
        elif is_daily_exec and e_len > 0:
            d_close_idx_arr = np.arange(e_len, dtype=np.int64)
            d_div_raw = [str(t) for t in divergence_tags_by_bar(exec_closed, rsi_period=14)]
        w_div_raw: list[str] = []
        w_close_idx_arr: NDArray[np.int64] = np.full(e_len, -1, dtype=np.int64)
        if (
            is_daily_exec
            and weekly_closed is not None
            and weekly_close_ns is not None
            and not weekly_closed.empty
            and len(weekly_close_ns) > 0
            and len(exec_ns) == e_len
        ):
            w_close_idx_arr = np.asarray(
                np.searchsorted(weekly_close_ns, exec_ns, side="right") - 1,
                dtype=np.int64,
            )
            w_div_raw = [str(t) for t in divergence_tags_by_bar(weekly_closed, rsi_period=14)]
        eff_regime_mode = resolve_regime_gate_mode(params)
        eff_nifty_arrays: RegimeArrays | None
        if nifty_regime_arrays is not None:
            eff_nifty_arrays = nifty_regime_arrays
        elif eff_regime_mode != "off":
            eff_nifty_arrays = precompute_regime_arrays(nifty_daily_df)
        else:
            eff_nifty_arrays = None
        regime_long_ok, regime_short_ok = evaluate_regime_arrays_vectorized(
            exec_ns, eff_nifty_arrays, mode=eff_regime_mode
        )
        e_open_times = (
            exec_closed["bar_open_time"].tolist()
            if e_len > 0 and "bar_open_time" in exec_closed.columns
            else []
        )

        return {
            "exec_closed": exec_closed,
            "t_len": t_len,
            "t_adx": t_adx,
            "t_pdi": t_pdi,
            "t_mdi": t_mdi,
            "t_e20": t_e20,
            "t_e50": t_e50,
            "t_close": t_close,
            "m_len": m_len,
            "m_rsi5": m_rsi5,
            "m_stoch5": m_stoch5,
            "m_srsi": m_srsi,
            "m_cci20": m_cci20,
            "e_atr": atr_series.to_numpy(dtype=float),
            "e_atr14": atr_14_series.to_numpy(dtype=float),
            "d_atr_floor": d_atr_floor,
            "ema3_available": m_avail and w_avail and d_avail,
            "m_bull": m_bull,
            "m_bear": m_bear,
            "w_bull": w_bull,
            "w_bear": w_bear,
            "d_bull": d_bull,
            "d_bear": d_bear,
            "e_bb_up": e_bb_up,
            "e_bb_mid": e_bb_mid,
            "e_bb_low": e_bb_low,
            "e_adx": e_adx,
            "e_pdi": e_pdi,
            "e_mdi": e_mdi,
            "e_e20": e_e20,
            "e_e50": e_e50,
            "e_open": exec_closed["open"].to_numpy(dtype=float),
            "e_high": e_high_arr,
            "e_low": e_low_arr,
            "e_close": exec_closed["close"].to_numpy(dtype=float),
            "e_full_hi": e_full_hi,
            "e_full_lo": e_full_lo,
            "e_div_tags": e_div_tags,
            "d_div_raw": d_div_raw,
            "d_close_idx": d_close_idx_arr,
            "w_div_raw": w_div_raw,
            "w_close_idx": w_close_idx_arr,
            "is_daily_exec": is_daily_exec,
            "daily_closed_ref": (
                daily_closed
                if daily_closed is not None
                and daily_close_ns is not None
                and len(daily_close_ns) > 0
                else None
            ),
            "exec_close_ns": exec_ns,
            "nifty_regime_arrays": eff_nifty_arrays,
            "regime_long_ok": regime_long_ok,
            "regime_short_ok": regime_short_ok,
            "gfs_arrays": gfs_arrays,
            "e_open_times": e_open_times,
        }

    @staticmethod
    def _eval_fast_bar(
        *,
        symbol: str,
        segment: str,
        strategy_key: str,
        style: StyleProfile,
        directions: tuple[str, ...],
        bar_idx: int,
        bar_close_t: pd.Timestamp,
        t_idx: int,
        m_idx: int,
        tick_size: float,
        cache: dict[str, Any],
        cfg: SahilParams | None = None,
    ) -> tuple[StrategySignalResult | None, str | None]:
        params = cfg or SahilParams()
        exec_closed: pd.DataFrame = cache["exec_closed"]
        e_atr14 = float(cache["e_atr14"][bar_idx])
        c_px = float(cache["e_close"][bar_idx])
        h_px = float(cache["e_high"][bar_idx])
        l_px = float(cache["e_low"][bar_idx])

        def _make_sig(
            direction: str,
            entry: float,
            sl: float,
            tgt: float,
            tag: str,
            r2_tag: str = "NONE",
            r5_grade: str = "C",
            confirm_status: str = "NONE",
            confirm_level: float | None = None,
            rsi_div_tag: str = "NONE",
            rsi_div_daily: str = "NONE",
            rsi_div_hourly: str = "NONE",
            rsi_div_weekly: str = "NONE",
            divergence_priority: int = 0,
            divergence_suggestion: str = "NEUTRAL",
            divergence_note: str = "",
            pattern_high: float | None = None,
            pattern_low: float | None = None,
        ) -> StrategySignalResult:
            if (
                rsi_div_daily == "NONE"
                and rsi_div_hourly == "NONE"
                and rsi_div_weekly == "NONE"
                and divergence_note == ""
            ):
                _d_idx_a = cache.get("d_close_idx")
                _d_i = (
                    int(_d_idx_a[bar_idx])
                    if _d_idx_a is not None and bar_idx < len(_d_idx_a)
                    else -1
                )
                _d_raw = cache.get("d_div_raw") or []
                _d_tag = str(_d_raw[_d_i]) if 0 <= _d_i < len(_d_raw) else "NONE"
                if bool(cache.get("is_daily_exec")):
                    _w_idx_a = cache.get("w_close_idx")
                    _w_i = (
                        int(_w_idx_a[bar_idx])
                        if _w_idx_a is not None and bar_idx < len(_w_idx_a)
                        else -1
                    )
                    _w_raw = cache.get("w_div_raw") or []
                    _w_tag = str(_w_raw[_w_i]) if 0 <= _w_i < len(_w_raw) else "NONE"
                    _u = classify_universal_divergence(
                        direction=direction,
                        htf_div=_w_tag,
                        ltf_div=_d_tag,
                        htf_label="1W",
                        ltf_label="1D",
                    )
                    rsi_div_weekly = _w_tag
                    rsi_div_daily = _d_tag
                    rsi_div_hourly = "NONE"
                else:
                    _e_raw = cache.get("e_div_tags") or []
                    _h_tag = str(_e_raw[bar_idx]) if bar_idx < len(_e_raw) else "NONE"
                    _u = classify_universal_divergence(
                        direction=direction,
                        htf_div=_d_tag,
                        ltf_div=_h_tag,
                        htf_label="1D",
                        ltf_label="1H",
                    )
                    rsi_div_daily = _d_tag
                    rsi_div_hourly = _h_tag
                    rsi_div_weekly = "NONE"
                rsi_div_tag = _u.primary_tag
                divergence_priority = _u.divergence_priority
                divergence_suggestion = _u.divergence_suggestion
                divergence_note = _u.divergence_note
            return StrategySignalResult(
                symbol=symbol,
                segment=segment,
                strategy_key=strategy_key,
                style_profile=style,
                direction=direction,
                bar_state="CONFIRMED",
                is_confirmed_entry=True,
                status="SIGNAL_FIRED",
                rejection_reason=None,
                tf_score=0,
                adx_14=None,
                plus_di=None,
                minus_di=None,
                rsi_5=None,
                atr_value=e_atr14 if np.isfinite(e_atr14) else None,
                obv_status="PASS",
                price_action_tag=tag,
                fib_zone="NA",
                entry_price=entry,
                stop_loss=sl,
                lot1_target=tgt,
                bar_close_time_utc=bar_close_t,
                r2_trigger_tag=r2_tag,
                r5_confluence_grade=r5_grade,
                confirm_status=confirm_status,
                confirm_level=confirm_level,
                rsi_div_tag=rsi_div_tag,
                rsi_div_daily=rsi_div_daily,
                rsi_div_hourly=rsi_div_hourly,
                rsi_div_weekly=rsi_div_weekly,
                divergence_priority=divergence_priority,
                divergence_suggestion=divergence_suggestion,
                divergence_note=divergence_note,
                pattern_high=pattern_high,
                pattern_low=pattern_low,
            )

        # Non-sahil Swing/Positional scanner strategies (V2.9.3: regime + div parity)
        if strategy_key in VALID_SCANNER_KEYS:
            eff_sec_dirs = directions
            if resolve_regime_gate_mode(params) != "off":
                r_long_s = cache["regime_long_ok"]
                r_short_s = cache["regime_short_ok"]
                eff_sec_dirs = tuple(
                    d
                    for d in directions
                    if bool(r_long_s[bar_idx] if d == "LONG" else r_short_s[bar_idx])
                )
                if not eff_sec_dirs:
                    return None, "regime_gate_blocked"
            _sd_idx_a = cache.get("d_close_idx")
            _sd_i = (
                int(_sd_idx_a[bar_idx])
                if _sd_idx_a is not None and bar_idx < len(_sd_idx_a)
                else -1
            )
            _sd_raw = cache.get("d_div_raw") or []
            _sec_daily_div = str(_sd_raw[_sd_i]) if 0 <= _sd_i < len(_sd_raw) else "NONE"
            _se_raw = cache.get("e_div_tags") or []
            _sec_hourly_div = (
                "NONE"
                if bool(cache.get("is_daily_exec"))
                else (str(_se_raw[bar_idx]) if bar_idx < len(_se_raw) else "NONE")
            )

            def _sec_div_allowed(dir_val: str) -> bool:
                if not params.block_opposing_divergence:
                    return True
                is_opp, _ = compute_divergence_alignment(
                    direction=dir_val,
                    daily_div=_sec_daily_div,
                    hourly_div=_sec_hourly_div,
                )
                return not is_opp

            if strategy_key == "adx_3atr_swing":
                if bar_idx < 28 or not np.isfinite(e_atr14) or e_atr14 <= 0:
                    return None, "trend_adx_lt_20"
                adx_curr = float(cache["e_adx"][bar_idx])
                adx_prev = float(cache["e_adx"][bar_idx - 1])
                pdi = float(cache["e_pdi"][bar_idx])
                mdi = float(cache["e_mdi"][bar_idx])
                if not (
                    np.isfinite(adx_curr)
                    and np.isfinite(adx_prev)
                    and adx_prev <= 25.0 < adx_curr <= 75.0
                ):
                    return None, "trend_adx_lt_20"
                exec_win = exec_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
                sec_block: str | None = None
                for d in eff_sec_dirs:
                    if (d == "LONG" and pdi > mdi) or (d == "SHORT" and mdi > pdi):
                        obv_ok, _ = check_obv_divergence(exec_win, direction=d)
                        if not obv_ok:
                            sec_block = sec_block or "obv_divergence"
                            continue
                        if not _sec_div_allowed(d):
                            sec_block = sec_block or "opposing_divergence_blocked"
                            continue
                        entry = round_to_tick(c_px, tick_size)
                        sl_raw = c_px - 3.0 * e_atr14 if d == "LONG" else c_px + 3.0 * e_atr14
                        tgt_raw = c_px + 4.5 * e_atr14 if d == "LONG" else c_px - 4.5 * e_atr14
                        sl = round_to_tick(sl_raw, tick_size)
                        tgt = round_to_tick(tgt_raw, tick_size)
                        return _make_sig(d, entry, sl, tgt, "ADX_CROSS_25"), None
                return None, sec_block or "trend_di_or_exhaustion"

            if strategy_key == "mod_bb_pullback":
                if bar_idx < 30:
                    return None, "trend_adx_lt_20"
                adx_curr_bb = float(cache["e_adx"][bar_idx])
                if not np.isfinite(adx_curr_bb) or adx_curr_bb < 20.0:
                    return None, "trend_adx_lt_20"
                mid = float(cache["e_bb_mid"][bar_idx])
                up = float(cache["e_bb_up"][bar_idx])
                lo = float(cache["e_bb_low"][bar_idx])
                sd = max(0.0, up - mid)
                if sd <= 0 or not np.isfinite(mid):
                    return None, "trend_adx_lt_20"
                full_hi = float(cache["e_full_hi"][bar_idx])
                full_lo = float(cache["e_full_lo"][bar_idx])
                look_hi = float(np.max(cache["e_high"][max(0, bar_idx - 119) : bar_idx + 1]))
                look_lo = float(np.min(cache["e_low"][max(0, bar_idx - 119) : bar_idx + 1]))
                rec_hi = float(np.max(cache["e_high"][max(0, bar_idx - 24) : bar_idx + 1]))
                rec_lo = float(np.min(cache["e_low"][max(0, bar_idx - 24) : bar_idx + 1]))
                exec_win = exec_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
                sec_block = None
                for d in eff_sec_dirs:
                    is_full_ath = (
                        (rec_hi >= full_hi * 0.995) if d == "LONG" else (rec_lo <= full_lo * 1.005)
                    )
                    near_ext = (
                        (rec_hi >= look_hi * 0.995) if d == "LONG" else (rec_lo <= look_lo * 1.005)
                    )
                    pyramid_ready = bool(
                        adx_curr_bb >= 20.0
                        and is_full_ath
                        and (c_px >= up if d == "LONG" else c_px <= lo)
                    )
                    touch = (
                        (l_px <= mid + 0.25 * sd and c_px >= lo)
                        if d == "LONG"
                        else (h_px >= mid - 0.25 * sd and c_px <= up)
                    )
                    if (near_ext and touch) or pyramid_ready:
                        obv_ok, _ = check_obv_divergence(exec_win, direction=d)
                        if not obv_ok:
                            sec_block = sec_block or "obv_divergence"
                            continue
                        if not _sec_div_allowed(d):
                            sec_block = sec_block or "opposing_divergence_blocked"
                            continue
                        if pyramid_ready:
                            entry = round_to_tick(c_px, tick_size)
                            sl = round_to_tick(mid, tick_size)
                            if d == "LONG":
                                risk = max(tick_size, entry - sl)
                                tgt = round_to_tick(entry + 1.5 * risk, tick_size)
                                tag = "PYRAMID_FULL_ATH"
                            else:
                                risk = max(tick_size, sl - entry)
                                tgt = round_to_tick(entry - 1.5 * risk, tick_size)
                                tag = "PYRAMID_FULL_ATL"
                        else:
                            entry = round_to_tick(mid, tick_size)
                            sl = round_to_tick(lo if d == "LONG" else up, tick_size)
                            tgt = round_to_tick(up if d == "LONG" else lo, tick_size)
                            tag = "MOD_BB_MID_TOUCH"
                        return _make_sig(d, entry, sl, tgt, tag), None
                return None, sec_block or "momentum_no_pullback"

            if strategy_key == "range_retest":
                if bar_idx < 30 or not np.isfinite(e_atr14) or e_atr14 <= 0:
                    return None, "trend_adx_lt_20"
                base_hi = float(np.max(cache["e_high"][bar_idx - 25 : bar_idx - 5]))
                base_lo = float(np.min(cache["e_low"][bar_idx - 25 : bar_idx - 5]))
                base_pct = ((base_hi - base_lo) / base_lo * 100.0) if base_lo > 0 else 999.0
                if base_pct > 12.0:
                    return None, "trend_adx_lt_20"
                exec_win = exec_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
                sec_block = None
                for d in eff_sec_dirs:
                    broke = (c_px > base_hi) if d == "LONG" else (c_px < base_lo)
                    if broke:
                        obv_ok, _ = check_obv_divergence(exec_win, direction=d)
                        if not obv_ok:
                            sec_block = sec_block or "obv_divergence"
                            continue
                        if not _sec_div_allowed(d):
                            sec_block = sec_block or "opposing_divergence_blocked"
                            continue
                        pa = evaluate_price_action(exec_win, direction=d)
                        if pa.triggered:
                            entry_raw = h_px + e_atr14 if d == "LONG" else l_px - e_atr14
                            sl_raw = l_px - e_atr14 if d == "LONG" else h_px + e_atr14
                            entry = round_to_tick(entry_raw, tick_size)
                            sl = round_to_tick(sl_raw, tick_size)
                            risk = abs(entry - sl)
                            tgt_raw = entry + 1.5 * risk if d == "LONG" else entry - 1.5 * risk
                            tgt = round_to_tick(tgt_raw, tick_size)
                            return _make_sig(d, entry, sl, tgt, pa.tag), None
                        sec_block = sec_block or "price_action_wait"
                return None, sec_block or "trend_adx_lt_20"

            if strategy_key == "ema_score_leader":
                if bar_idx < 50 or not np.isfinite(e_atr14) or e_atr14 <= 0:
                    return None, "trend_adx_lt_20"
                adx_v = float(cache["e_adx"][bar_idx])
                if not np.isfinite(adx_v) or adx_v <= 25.0:
                    return None, "trend_adx_lt_20"
                # BUG-07: Never silently fall back to exec-TF EMA when M/W/D frames are absent.
                ema3_avail = bool(cache.get("ema3_available", False))
                if not ema3_avail:
                    return None, "missing_htf_data"
                exec_win = exec_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
                sec_block = None
                for d in eff_sec_dirs:
                    # True causal 3-TF EMA scoring (Monthly=1 required for Cash; 3/3 for F&O)
                    if d == "LONG":
                        m_ok = bool(cache["m_bull"][bar_idx])
                        score = (
                            int(m_ok)
                            + int(bool(cache["w_bull"][bar_idx]))
                            + int(bool(cache["d_bull"][bar_idx]))
                        )
                    else:
                        m_ok = bool(cache["m_bear"][bar_idx])
                        score = (
                            int(m_ok)
                            + int(bool(cache["w_bear"][bar_idx]))
                            + int(bool(cache["d_bear"][bar_idx]))
                        )
                    aligned = score == 3 if segment == "FNO" else (m_ok and score >= 1)
                    if aligned:
                        obv_ok, _ = check_obv_divergence(exec_win, direction=d)
                        if not obv_ok:
                            sec_block = sec_block or "obv_divergence"
                            continue
                        if not _sec_div_allowed(d):
                            sec_block = sec_block or "opposing_divergence_blocked"
                            continue
                        entry = round_to_tick(c_px, tick_size)
                        sl_raw = c_px - 2.0 * e_atr14 if d == "LONG" else c_px + 2.0 * e_atr14
                        tgt_raw = c_px + 3.0 * e_atr14 if d == "LONG" else c_px - 3.0 * e_atr14
                        sl = round_to_tick(sl_raw, tick_size)
                        tgt = round_to_tick(tgt_raw, tick_size)
                        return _make_sig(d, entry, sl, tgt, "EMA_LEADER"), None
                return None, sec_block or "trend_di_or_exhaustion"

        # V2.2b: GFS Standard (RSI 40) & GFS Advance (RSI 60) on 1M -> 1W -> 1D
        if strategy_key in GFS_STRATEGY_KEYS:
            gfs_arrays: GfsArrays | None = cache.get("gfs_arrays")
            if gfs_arrays is None:
                return None, "missing_htf_data"
            eff_directions = directions
            if resolve_regime_gate_mode(params) != "off":
                r_long = cache["regime_long_ok"]
                r_short = cache["regime_short_ok"]
                eff_directions = tuple(
                    d
                    for d in directions
                    if bool(r_long[bar_idx] if d == "LONG" else r_short[bar_idx])
                )
                if not eff_directions:
                    return None, "regime_gate_blocked"
            atr5_v = float(cache["e_atr"][bar_idx])
            d_close_idx_arr = cache.get("d_close_idx")
            d_idx_i = (
                int(d_close_idx_arr[bar_idx])
                if d_close_idx_arr is not None and bar_idx < len(d_close_idx_arr)
                else -1
            )
            d_div_raw = cache.get("d_div_raw") or []
            daily_div_i = str(d_div_raw[d_idx_i]) if 0 <= d_idx_i < len(d_div_raw) else "NONE"
            w_idx_arr = cache.get("w_close_idx")
            w_idx_i = (
                int(w_idx_arr[bar_idx])
                if w_idx_arr is not None and bar_idx < len(w_idx_arr)
                else -1
            )
            w_div_raw = cache.get("w_div_raw") or []
            weekly_div_i = str(w_div_raw[w_idx_i]) if 0 <= w_idx_i < len(w_div_raw) else "NONE"
            gfs_block: str | None = None
            for d in eff_directions:
                res = evaluate_gfs_bar(
                    strategy_key=strategy_key,
                    direction=d,
                    bar_idx=bar_idx,
                    exec_daily_closed=exec_closed,
                    arrays=gfs_arrays,
                    atr5_val=atr5_v,
                    tick_size=tick_size,
                    params=params,
                    open_arr=cache["e_open"],
                    high_arr=cache["e_high"],
                    low_arr=cache["e_low"],
                    close_arr=cache["e_close"],
                )
                if not res.matched:
                    gfs_block = gfs_block or res.block_key
                    continue
                is_opp_div, _ = compute_divergence_alignment(
                    direction=d,
                    daily_div=daily_div_i,
                    hourly_div="NONE",
                )
                if params.block_opposing_divergence and is_opp_div:
                    gfs_block = gfs_block or "opposing_divergence_blocked"
                    continue
                if res.entry_price is None or res.stop_loss is None or res.lot1_target is None:
                    gfs_block = gfs_block or "momentum_no_pullback"
                    continue
                udiv_gfs = classify_universal_divergence(
                    direction=d,
                    htf_div=weekly_div_i,
                    ltf_div=daily_div_i,
                    htf_label="1W",
                    ltf_label="1D",
                )
                return (
                    _make_sig(
                        d,
                        res.entry_price,
                        res.stop_loss,
                        res.lot1_target,
                        res.price_action_tag,
                        r2_tag=res.r2_trigger_tag,
                        r5_grade="A" if res.pattern_tier in (1, 2) else "B",
                        confirm_status=res.confirm_status,
                        confirm_level=res.confirm_level,
                        rsi_div_tag=udiv_gfs.primary_tag,
                        rsi_div_daily=daily_div_i,
                        rsi_div_hourly="NONE",
                        rsi_div_weekly=weekly_div_i,
                        divergence_priority=udiv_gfs.divergence_priority,
                        divergence_suggestion=udiv_gfs.divergence_suggestion,
                        divergence_note=udiv_gfs.divergence_note,
                        pattern_high=res.pattern_high,
                        pattern_low=res.pattern_low,
                    ),
                    None,
                )
            return None, gfs_block

        # Default: Strict Sahil 5-Param MTF (V2.1 exact) OR MASTER MTF (Custom) (V2.2a)
        is_custom = strategy_key == "master_mtf_custom"
        if style == StyleProfile.TREND_INVEST and segment == "FNO":
            return None, "scope_guard"
        if style == StyleProfile.DAY_TRADING:
            return None, "scope_guard"
        eff_directions = directions
        if resolve_regime_gate_mode(params) != "off":
            r_long = cache["regime_long_ok"]
            r_short = cache["regime_short_ok"]
            eff_directions = tuple(
                d
                for d in directions
                if bool(r_long[bar_idx] if d == "LONG" else r_short[bar_idx])
            )
            if not eff_directions:
                return None, "regime_gate_blocked"
        if t_idx < 27 or m_idx < 9:
            return None, "trend_adx_lt_20"

        adx_v = float(cache["t_adx"][t_idx])
        pdi_v = float(cache["t_pdi"][t_idx])
        mdi_v = float(cache["t_mdi"][t_idx])
        if not (np.isfinite(adx_v) and np.isfinite(pdi_v) and np.isfinite(mdi_v)) or adx_v < 20.0:
            return None, "trend_adx_lt_20"
        if adx_v <= params.adx_min or adx_v > params.adx_max:
            return None, "trend_di_or_exhaustion"

        rsi_v = float(cache["m_rsi5"][m_idx])
        # P0: Entry trigger, initial SL & Lot-1 target use strictly exec TF ATR(5);
        # Daily ATR(5) floor is isolated exclusively to Lot-2 runner trailing in runner_trail.py.
        atr_v = float(cache["e_atr"][bar_idx])
        if not np.isfinite(rsi_v) or not np.isfinite(atr_v) or atr_v <= 0:
            return None, "momentum_no_pullback"

        stoch_v = float(cache["m_stoch5"][m_idx])
        srsi_v = float(cache["m_srsi"][m_idx])
        osc = params.momentum_oscillator.upper()
        lb = max(1, int(params.reclaim_lookback))
        rsi_win = cache["m_rsi5"][max(0, m_idx - lb) : m_idx + 1]
        rsi_win_finite = rsi_win[np.isfinite(rsi_win)]
        short_rec_hi = 100.0 - params.reclaim_min_rsi
        short_rec_lo = 100.0 - params.reclaim_max_rsi

        first_block: str | None = None
        for d in eff_directions:
            # Strict R1: ADX > adx_min & <= adx_max, +DI > di_dom_min & -DI < di_opp_max (no EMA)
            if d == "LONG":
                trend_ok = pdi_v > params.di_dom_min and mdi_v < params.di_opp_max
                if not trend_ok:
                    first_block = first_block or "trend_di_or_exhaustion"
                    continue
                if rsi_v > params.rsi_overbought:
                    first_block = first_block or "momentum_no_pullback"
                    continue
                if style == StyleProfile.SCALPING or osc == "STOCH_RSI":
                    direct_mom = srsi_v < 20.0 or stoch_v < 20.0
                elif osc == "STOCH5":
                    direct_mom = stoch_v < 20.0
                else:
                    direct_mom = rsi_v <= params.rsi_oversold
                reclaim_rsi_ok = (
                    params.reclaim_enabled
                    and len(rsi_win_finite) > 0
                    and float(np.min(rsi_win_finite)) <= params.reclaim_min_rsi
                    and rsi_v <= params.reclaim_max_rsi
                )
            else:
                trend_ok = mdi_v > params.di_dom_min and pdi_v < params.di_opp_max
                if not trend_ok:
                    first_block = first_block or "trend_di_or_exhaustion"
                    continue
                if rsi_v < params.rsi_oversold:
                    first_block = first_block or "momentum_no_pullback"
                    continue
                if style == StyleProfile.SCALPING or osc == "STOCH_RSI":
                    direct_mom = srsi_v > 80.0 or stoch_v > 80.0
                elif osc == "STOCH5":
                    direct_mom = stoch_v > 80.0
                else:
                    direct_mom = rsi_v >= params.rsi_overbought
                reclaim_rsi_ok = (
                    params.reclaim_enabled
                    and len(rsi_win_finite) > 0
                    and float(np.max(rsi_win_finite)) >= short_rec_hi
                    and rsi_v >= short_rec_lo
                )

            # V2.2c: Short-circuit ~85% of bars before expensive iloc + price-action scan
            if not direct_mom and not reclaim_rsi_ok:
                first_block = first_block or "momentum_no_pullback"
                continue

            div_tags = cache.get("e_div_tags") or []
            hourly_div_i = str(div_tags[bar_idx]) if bar_idx < len(div_tags) else "NONE"
            d_close_idx_arr = cache.get("d_close_idx")
            d_idx_i = (
                int(d_close_idx_arr[bar_idx])
                if d_close_idx_arr is not None and bar_idx < len(d_close_idx_arr)
                else -1
            )
            d_div_raw = cache.get("d_div_raw") or []
            daily_div_i = (
                str(d_div_raw[d_idx_i])
                if 0 <= d_idx_i < len(d_div_raw)
                else "NONE"
            )
            daily_closed_ref = cache.get("daily_closed_ref")

            exec_win = exec_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
            pa = evaluate_price_action(
                exec_win,
                direction=d,
                atr5_val=atr_v if is_custom else None,
                candle_confirm_mode=params.candle_confirm_mode,
                tick_size=tick_size,
                ranked_v22=is_custom,
            )
            if is_custom:
                is_rev = pa.tag in ALL_REVERSAL_PATTERNS
            else:
                is_rev = pa.tag in (
                    "HAMMER",
                    "PIERCING",
                    "BULLISH_ENGULFING",
                    "DOJI_GAP_UP",
                    "SHOOTING_STAR",
                    "DARK_CLOUD",
                    "BEARISH_ENGULFING",
                    "DOJI_GAP_DOWN",
                )
            fib_ok = pa.fib_zone in ("STRONG_FIB_38", "MOD_FIB_62")
            r5_grade = "A+" if is_rev and fib_ok else ("A" if is_rev else ("B" if fib_ok else "C"))

            if direct_mom:
                r2_tag = "R2_DIRECT_OVERSOLD" if d == "LONG" else "R2_DIRECT_OVERBOUGHT"
            elif reclaim_rsi_ok and is_rev:
                r2_tag = "R2_OVERSOLD_RECLAIM" if d == "LONG" else "R2_OVERBOUGHT_RECLAIM"
            else:
                first_block = first_block or "momentum_no_pullback"
                continue

            obv_ok, _ = check_obv_divergence(exec_win, direction=d)
            if not obv_ok:
                first_block = first_block or "obv_divergence"
                continue
            is_opp_div, _ = (
                compute_divergence_alignment(
                    direction=d,
                    daily_div=daily_div_i,
                    hourly_div=hourly_div_i,
                )
                if is_custom or params.block_opposing_divergence
                else (False, 0)
            )
            if params.block_opposing_divergence and is_opp_div:
                first_block = first_block or "opposing_divergence_blocked"
                continue
            is_daily_exec = bool(cache.get("is_daily_exec"))
            if is_daily_exec:
                w_idx_arr = cache.get("w_close_idx")
                w_idx_i = (
                    int(w_idx_arr[bar_idx])
                    if w_idx_arr is not None and bar_idx < len(w_idx_arr)
                    else -1
                )
                w_div_raw = cache.get("w_div_raw") or []
                weekly_div_i = (
                    str(w_div_raw[w_idx_i]) if 0 <= w_idx_i < len(w_div_raw) else "NONE"
                )
                udiv_core = classify_universal_divergence(
                    direction=d,
                    htf_div=weekly_div_i,
                    ltf_div=daily_div_i,
                    htf_label="1W",
                    ltf_label="1D",
                )
                sig_div_weekly = weekly_div_i
                sig_div_daily = daily_div_i
                sig_div_hourly = "NONE"
            else:
                udiv_core = classify_universal_divergence(
                    direction=d,
                    htf_div=daily_div_i,
                    ltf_div=hourly_div_i,
                    htf_label="1D",
                    ltf_label="1H",
                )
                sig_div_weekly = "NONE"
                sig_div_daily = daily_div_i
                sig_div_hourly = hourly_div_i
            if (
                is_custom
                and pa.confirm_status == "WAIT_CLOSE_CONFIRM"
                and tier_passes_filter(pa.pattern_tier, params.candle_tier_filter)
            ):
                first_block = first_block or "price_action_wait"
                continue
            if (
                is_custom
                and params.candle_tier_filter != "OFF"
                and not tier_passes_filter(pa.pattern_tier, params.candle_tier_filter)
            ):
                first_block = first_block or "price_action_wait"
                continue
            if params.require_r5_candle and not pa.triggered:
                first_block = first_block or "price_action_wait"
                continue

            if is_custom:
                daily_slice: pd.DataFrame | None = (
                    daily_closed_ref.iloc[: d_idx_i + 1]
                    if daily_closed_ref is not None and d_idx_i >= 0
                    else None
                )
                c_entry, c_sl, c_tgt, c_err = compute_custom_trade_levels(
                    exec_closed=exec_win,
                    atr_val=atr_v,
                    direction=d,
                    tick_size=tick_size,
                    lot1_rr=params.lot1_rr,
                    sl_mode=params.sl_mode,
                    swing_lookback=params.swing_lookback,
                    sl_buffer_atr=params.sl_buffer_atr,
                    min_sl_pct=params.min_sl_pct,
                    max_sl_pct=params.max_sl_pct,
                    confirm_status=pa.confirm_status,
                    confirm_level=pa.confirm_level,
                    daily_closed=daily_slice,
                )
                if c_err is not None or c_entry is None or c_sl is None or c_tgt is None:
                    first_block = first_block or (
                        "sl_too_wide"
                        if c_err == "SL_TOO_WIDE_EXCEEDS_MAX_PCT"
                        else (
                            "sl_too_tight"
                            if c_err == "SL_TOO_TIGHT_BELOW_MIN_PCT"
                            else "momentum_no_pullback"
                        )
                    )
                    continue
                return (
                    _make_sig(
                        d,
                        c_entry,
                        c_sl,
                        c_tgt,
                        pa.tag,
                        r2_tag=r2_tag,
                        r5_grade=r5_grade,
                        confirm_status=pa.confirm_status,
                        confirm_level=pa.confirm_level,
                        rsi_div_tag=udiv_core.primary_tag,
                        rsi_div_weekly=sig_div_weekly,
                        rsi_div_daily=sig_div_daily,
                        rsi_div_hourly=sig_div_hourly,
                        divergence_priority=udiv_core.divergence_priority,
                        divergence_suggestion=udiv_core.divergence_suggestion,
                        divergence_note=udiv_core.divergence_note,
                        pattern_high=pa.pattern_high,
                        pattern_low=pa.pattern_low,
                    ),
                    None,
                )

            # P1-1: Honor params.lot1_rr (1.5R default) without mixing Modified BB into sahil_5param
            if d == "LONG":
                entry = round_to_tick(h_px + atr_v, tick_size)
                sl = round_to_tick(l_px - atr_v, tick_size)
                if (entry - sl) < atr_v:
                    sl = round_to_tick(entry - atr_v, tick_size)
                r_pts = entry - sl
                raw_tgt = entry + params.lot1_rr * r_pts
            else:
                entry = round_to_tick(l_px - atr_v, tick_size)
                sl = round_to_tick(h_px + atr_v, tick_size)
                if (sl - entry) < atr_v:
                    sl = round_to_tick(entry + atr_v, tick_size)
                r_pts = sl - entry
                raw_tgt = entry - params.lot1_rr * r_pts
            return (
                _make_sig(
                    d,
                    entry,
                    sl,
                    round_to_tick(raw_tgt, tick_size),
                    pa.tag,
                    r2_tag=r2_tag,
                    r5_grade=r5_grade,
                    rsi_div_tag=udiv_core.primary_tag,
                    rsi_div_weekly=sig_div_weekly,
                    rsi_div_daily=sig_div_daily,
                    rsi_div_hourly=sig_div_hourly,
                    divergence_priority=udiv_core.divergence_priority,
                    divergence_suggestion=udiv_core.divergence_suggestion,
                    divergence_note=udiv_core.divergence_note,
                ),
                None,
            )

        return None, first_block
