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

import hashlib
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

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
from backend.app.indicators.technical import atr, round_to_tick
from backend.app.risk.matrix import resolve_risk_tier
from backend.app.risk.sizer import calculate_position_size, evaluate_breakeven_trailed_stop
from backend.app.strategy.sahil_5param import (
    STRATEGY_REGISTRY,
    BaseStrategy,
    StrategySignalResult,
    StyleProfile,
)

ENGINE_VERSION = "2.0.0"
_EVAL_WINDOW_BARS = 300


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


@dataclass(slots=True)
class _PendingOrder:
    direction: str
    trigger_price: float
    initial_sl: float
    lot1_target: float
    signal_time_utc: datetime
    valid_from_idx: int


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
    ) -> BacktestReport:
        """Execute full historical replay over closed execution bars."""
        if strategy_key not in self._strategies:
            raise ValueError(f"Unknown strategy_key: {strategy_key!r}")
        strategy = self._strategies[strategy_key]

        exec_closed = (
            exec_df[exec_df["is_closed"].astype(bool)].copy()
            if "is_closed" in exec_df.columns
            else exec_df.copy()
        )
        exec_closed = exec_closed.sort_values("bar_open_time").reset_index(drop=True)
        data_hash = compute_candles_sha256(exec_closed)
        trend_closed, trend_close_ns = _prepare_closed_htf(trend_df)
        mom_closed, mom_close_ns = _prepare_closed_htf(momentum_df)
        exec_close_ns = (
            pd.to_datetime(exec_closed["bar_close_time"], utc=True)
            .dt.as_unit("ns")
            .astype("int64")
            .to_numpy()
            if not exec_closed.empty
            else np.empty(0, dtype="int64")
        )

        atr_series = (
            atr(exec_closed, period=14)
            if len(exec_closed) >= 14
            else pd.Series(np.nan, index=exec_closed.index)
        )

        tier = resolve_risk_tier(empirical_accuracy_pct=21.0, logged_losses_count=0)
        one_r = initial_capital / tier.oas
        equity = initial_capital
        peak_equity = initial_capital
        max_dd_pct = 0.0
        equity_curve: list[dict[str, Any]] = []

        pending: _PendingOrder | None = None
        position: _OpenPosition | None = None
        closed_trades: list[SimulatedBacktestTrade] = []
        trade_seq = 0
        total_slippage = 0.0

        cost_sched_version = str(
            self._cost_engine.resolve_schedule(
                trade_date=pd.Timestamp(exec_closed["bar_open_time"].iloc[0]).date()
                if not exec_closed.empty
                else datetime.now(UTC).date(),
                exchange=exchange,
            )["effective_from"]
        )

        start_idx = min(warmup_bars, max(0, len(exec_closed) - 1))

        for i in range(len(exec_closed)):
            bar = exec_closed.iloc[i]
            bar_open_t = pd.Timestamp(bar["bar_open_time"]).tz_convert("UTC")
            bar_close_t = pd.Timestamp(bar["bar_close_time"]).tz_convert("UTC")
            b_open = float(bar["open"])
            b_high = float(bar["high"])
            b_low = float(bar["low"])
            b_close = float(bar["close"])
            trade_dt = bar_close_t.date()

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
                    atr_val=(
                        float(atr_series.iloc[i])
                        if np.isfinite(atr_series.iloc[i])
                        else None
                    ),
                    exchange=exchange,
                    tick_size=tick_size,
                    overrides=cost_overrides,
                    force_close=(i == len(exec_closed) - 1),
                )
                if closed_trade is not None:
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
                    position = None

            # 2. Check pending stop entry placed on prior closed bar
            if position is None and pending is not None and i >= pending.valid_from_idx:
                filled_px = self._check_stop_entry_fill(
                    pending=pending,
                    bar_open=b_open,
                    bar_high=b_high,
                    bar_low=b_low,
                    segment=segment,
                    exchange=exchange,
                    trade_date=trade_dt,
                    tick_size=tick_size,
                    overrides=cost_overrides,
                )
                if filled_px is not None:
                    cur_r = equity / tier.oas
                    sized = calculate_position_size(
                        segment=segment,
                        total_capital=equity,
                        one_r_rupees=cur_r,
                        size_multiplier=1.0,
                        entry_price=filled_px,
                        stop_loss=pending.initial_sl,
                        lot_size=lot_size,
                    )
                    if sized.approved and sized.total_qty > 0:
                        trade_seq += 1
                        position = _OpenPosition(
                            trade_id=trade_seq,
                            symbol=symbol,
                            segment=segment,
                            direction=pending.direction,
                            signal_time_utc=pending.signal_time_utc,
                            entry_time_utc=bar_open_t.to_pydatetime(),
                            entry_price=filled_px,
                            initial_sl=pending.initial_sl,
                            current_sl=pending.initial_sl,
                            lot1_target=pending.lot1_target,
                            total_qty=sized.total_qty,
                            lot1_qty=sized.lot1_qty,
                            lot2_qty=sized.lot2_qty,
                            lot1_exited=False,
                            lot1_exit_price=None,
                            lot1_exit_idx=None,
                            breakeven_trailed=False,
                            planned_r_rupees=sized.planned_r_rupees,
                            entry_bar_idx=i,
                        )
                        # Conservative intra-bar check on entry bar (BT-001)
                        closed_same = self._step_open_position(
                            pos=position,
                            bar_idx=i,
                            bar_open=b_open,
                            bar_high=b_high,
                            bar_low=b_low,
                            bar_close=b_close,
                            bar_close_t=bar_close_t,
                            exec_closed=exec_closed,
                            atr_val=(
                                float(atr_series.iloc[i])
                                if np.isfinite(atr_series.iloc[i])
                                else None
                            ),
                            exchange=exchange,
                            tick_size=tick_size,
                            overrides=cost_overrides,
                            force_close=(i == len(exec_closed) - 1),
                            allow_gap_open_check=False,
                        )
                        if closed_same is not None:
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
                            position = None
                    pending = None

            # 3. Evaluate strategy at bar close i for potential bar i+1 entry
            if position is None and pending is None and i >= start_idx and i < len(exec_closed) - 1:
                sig = None
                if precomputed_signals is not None and i in precomputed_signals:
                    sig = precomputed_signals[i]
                elif precomputed_signals is None:
                    bar_close_ns = int(exec_close_ns[i])
                    exec_slice = exec_closed.iloc[max(0, i + 1 - _EVAL_WINDOW_BARS) : i + 1]
                    t_end = int(np.searchsorted(trend_close_ns, bar_close_ns, side="right"))
                    m_end = int(np.searchsorted(mom_close_ns, bar_close_ns, side="right"))
                    trend_slice = trend_closed.iloc[max(0, t_end - _EVAL_WINDOW_BARS) : t_end]
                    mom_slice = mom_closed.iloc[max(0, m_end - _EVAL_WINDOW_BARS) : m_end]
                    for direction in directions:
                        candidate = strategy.evaluate(
                            symbol=symbol,
                            segment=segment,
                            style=style,
                            direction=direction,
                            trend_df=trend_slice,
                            momentum_df=mom_slice,
                            exec_df=exec_slice,
                            tick_size=tick_size,
                        )
                        if candidate.is_confirmed_entry:
                            sig = candidate
                            break

                if (
                    sig is not None
                    and sig.is_confirmed_entry
                    and sig.entry_price is not None
                    and sig.stop_loss is not None
                    and sig.lot1_target is not None
                ):
                    pending = _PendingOrder(
                        direction=sig.direction,
                        trigger_price=sig.entry_price,
                        initial_sl=sig.stop_loss,
                        lot1_target=sig.lot1_target,
                        signal_time_utc=bar_close_t.to_pydatetime(),
                        valid_from_idx=i + 1,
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

        r_multiples = [t.realized_r for t in closed_trades]
        mc_res = run_monte_carlo(
            r_multiples,
            initial_capital=initial_capital,
            one_r_rupees=one_r,
            oas=tier.oas,
            alert_at=tier.alert_at,
            react_at=tier.react_at,
            quit_at=tier.quit_at,
            n_runs=mc_runs,
            random_seed=random_seed,
            mode=mc_mode,
        )

        warnings: list[str] = []
        if include_survivorship_warning:
            warnings.append(
                "Survivorship & Corporate Actions Disclosure (BT-001): Historical runs on "
                "current watchlists or unadjusted prices may omit delisted tickers or splits."
            )

        start_date_str = (
            str(pd.Timestamp(exec_closed["bar_open_time"].iloc[0]).date())
            if not exec_closed.empty
            else ""
        )
        end_date_str = (
            str(pd.Timestamp(exec_closed["bar_close_time"].iloc[-1]).date())
            if not exec_closed.empty
            else ""
        )

        overview = {
            "symbol": symbol,
            "segment": segment,
            "style_profile": style.value,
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
        }

        properties = {
            "strategy_key": strategy_key,
            "strategy_version": ENGINE_VERSION,
            "engine_version": ENGINE_VERSION,
            "cost_schedule_version": cost_sched_version,
            "data_hash": data_hash,
            "random_seed": random_seed,
            "mc_runs": mc_runs,
            "mc_mode": mc_mode,
            "start_date": start_date_str,
            "end_date": end_date_str,
            "tick_size": tick_size,
            "lot_size": lot_size,
            "directions": list(directions),
            "cost_overrides": asdict(cost_overrides) if cost_overrides else None,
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
    ) -> float | None:
        slip = self._cost_engine.compute_slippage_per_unit(
            price=pending.trigger_price,
            tick_size=tick_size,
            segment=segment,
            trade_date=trade_date,
            exchange=exchange,
            overrides=overrides,
        )
        if pending.direction == "LONG":
            if bar_high < pending.trigger_price:
                return None
            raw = max(bar_open, pending.trigger_price)
            return round(raw + slip, 6)

        if bar_low > pending.trigger_price:
            return None
        raw = min(bar_open, pending.trigger_price)
        return round(raw - slip, 6)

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
        atr_val: float | None,
        exchange: str,
        tick_size: float,
        overrides: CostOverrides | None,
        force_close: bool,
        allow_gap_open_check: bool = True,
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

        # Lot 1 partial target hit (only if Lot 1 > 0 and not yet exited)
        if pos.lot1_qty > 0 and not pos.lot1_exited:
            t1_hit = (
                (pos.direction == "LONG" and bar_high >= pos.lot1_target)
                or (pos.direction == "SHORT" and bar_low <= pos.lot1_target)
            )
            if t1_hit:
                pos.lot1_exited = True
                pos.lot1_exit_price = pos.lot1_target
                pos.lot1_exit_idx = bar_idx

        # After Lot 1 exits, evaluate 5-20 bar base -> Breakeven-Trailed Stop & Pivotal ATR trail
        if pos.lot1_exited and pos.lot1_exit_idx is not None:
            bars_since_l1 = exec_closed.iloc[pos.lot1_exit_idx : bar_idx + 1]
            be_res = evaluate_breakeven_trailed_stop(
                direction=pos.direction,
                entry_price=pos.entry_price,
                current_sl=pos.current_sl,
                lot1_exited=True,
                recent_closed_bars=bars_since_l1,
            )
            if be_res.should_ratchet:
                pos.current_sl = be_res.new_sl
                pos.breakeven_trailed = True

            # Runner trail via Pivotal Low/High +/- 1 ATR (BT-003, monotonic tighten only)
            if pos.breakeven_trailed and atr_val is not None and atr_val > 0:
                if pos.direction == "LONG":
                    pivotal = round_to_tick(
                        float(bars_since_l1["low"].tail(5).min()) - atr_val, tick_size
                    )
                    pos.current_sl = max(pos.current_sl, pivotal)
                else:
                    pivotal = round_to_tick(
                        float(bars_since_l1["high"].tail(5).max()) + atr_val, tick_size
                    )
                    pos.current_sl = min(pos.current_sl, pivotal)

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
                exit_reason="END_OF_SERIES",
                exchange=exchange,
                tick_size=tick_size,
                overrides=overrides,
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
    ) -> SimulatedBacktestTrade:
        sign = 1.0 if pos.direction == "LONG" else -1.0
        if pos.lot1_exited and pos.lot1_exit_price is not None and pos.lot1_qty > 0:
            gross_l1 = (pos.lot1_exit_price - pos.entry_price) * pos.lot1_qty * sign
            gross_l2 = (lot2_exit_px - pos.entry_price) * pos.lot2_qty * sign
            gross_pnl = gross_l1 + gross_l2
            weighted_exit = (
                pos.lot1_exit_price * pos.lot1_qty + lot2_exit_px * pos.lot2_qty
            ) / pos.total_qty
            l1_px: float | None = pos.lot1_exit_price
        else:
            gross_pnl = (lot2_exit_px - pos.entry_price) * pos.total_qty * sign
            weighted_exit = lot2_exit_px
            l1_px = None

        costs = self._cost_engine.compute_round_trip(
            direction=pos.direction,
            entry_price=pos.entry_price,
            exit_price=weighted_exit,
            quantity=pos.total_qty,
            segment=pos.segment,
            trade_date=exit_time_t.date(),
            tick_size=tick_size,
            exchange=exchange,
            overrides=overrides,
        )
        net_pnl = gross_pnl - costs.total_charges
        realized_r = (net_pnl / pos.planned_r_rupees) if pos.planned_r_rupees > 0 else 0.0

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
            gross_pnl=round(gross_pnl, 2),
            total_charges=costs.total_charges,
            slippage_rupees=costs.slippage_rupees,
            net_pnl=round(net_pnl, 2),
            planned_r_rupees=round(pos.planned_r_rupees, 2),
            realized_r=round(realized_r, 4),
        )
