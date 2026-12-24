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
from datetime import UTC, date, datetime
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
from backend.app.indicators.technical import (
    adx_dmi,
    atr,
    cci,
    check_obv_divergence,
    ema,
    modified_bollinger,
    round_to_tick,
    rsi,
    stoch_rsi,
    stochastic_k,
)
from backend.app.risk.matrix import resolve_risk_tier
from backend.app.risk.nse_margin import resolve_symbol_margin_rate
from backend.app.risk.sizer import calculate_position_size, evaluate_breakeven_trailed_stop
from backend.app.strategy.price_action import evaluate_price_action
from backend.app.strategy.sahil_5param import (
    STRATEGY_REGISTRY,
    STYLE_MATRIX,
    BaseStrategy,
    SahilParams,
    StrategySignalResult,
    StyleProfile,
)
from backend.app.strategy.swing_scanners import VALID_SCANNER_KEYS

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
    lot1_exit_time_utc: str | None = None
    r2_trigger_tag: str = "NONE"
    r5_confluence_grade: str = "C"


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
    r2_trigger_tag: str = "NONE"
    r5_confluence_grade: str = "C"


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
    ) -> BacktestReport:
        """Execute full historical replay over closed execution bars."""
        cfg = sahil_params or SahilParams(atr_period=STYLE_MATRIX[style].atr_period)
        if strategy_key not in self._strategies and strategy_key not in VALID_SCANNER_KEYS:
            raise ValueError(f"Unknown strategy_key: {strategy_key!r}")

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
        if not exec_closed.empty and (start_date is not None or end_date is not None):
            bar_dates = pd.to_datetime(exec_closed["bar_open_time"], utc=True).dt.date
            mask = pd.Series(True, index=exec_closed.index)
            if start_date is not None:
                mask &= bar_dates >= start_date
            if end_date is not None:
                mask &= bar_dates <= end_date
            exec_closed = exec_closed[mask].reset_index(drop=True)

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

        # Precompute vector arrays once (15-30x speedup vs slicing DataFrames per bar)
        pre_eval = (
            self._build_fast_signal_cache(
                strategy_key=strategy_key,
                style=style,
                trend_closed=trend_closed,
                mom_closed=mom_closed,
                exec_closed=exec_closed,
                atr_series=atr_series,
                atr_14_series=atr_14_series,
                cfg=cfg,
            )
            if precomputed_signals is None and not exec_closed.empty
            else None
        )

        tier = resolve_risk_tier(empirical_accuracy_pct=21.0, logged_losses_count=0)
        one_r = initial_capital / tier.oas
        margin_rate = resolve_symbol_margin_rate(symbol=symbol, segment=segment)
        equity = initial_capital
        peak_equity = initial_capital
        max_dd_pct = 0.0
        equity_curve: list[dict[str, Any]] = []

        pending: _PendingOrder | None = None
        position: _OpenPosition | None = None
        closed_trades: list[SimulatedBacktestTrade] = []
        trade_seq = 0
        total_slippage = 0.0
        signals_fired = 0
        blocked_by_capital_sizing = 0
        cash_fallback_used_count = 0
        blocked_counts: dict[str, int] = {
            "trend_adx_lt_20": 0,
            "trend_di_or_exhaustion": 0,
            "momentum_no_pullback": 0,
            "obv_divergence": 0,
            "price_action_wait": 0,
            "scope_guard": 0,
        }

        cost_sched_version = str(
            self._cost_engine.resolve_schedule(
                trade_date=pd.Timestamp(exec_closed["bar_open_time"].iloc[0]).date()
                if not exec_closed.empty
                else datetime.now(UTC).date(),
                exchange=exchange,
            )["effective_from"]
        )

        start_idx = min(warmup_bars, max(0, len(exec_closed) - 1))
        clamped_start_date = (
            pd.Timestamp(exec_closed["bar_open_time"].iloc[start_idx]).date()
            if not exec_closed.empty
            else None
        )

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
                        float(atr_14_series.iloc[i])
                        if np.isfinite(atr_14_series.iloc[i])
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
                        symbol=symbol,
                        fno_margin_pct=margin_rate.fno_margin_pct,
                        cash_upfront_margin_pct=margin_rate.cash_upfront_pct,
                        margin_source=margin_rate.source,
                    )
                    eff_segment = segment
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
                                size_multiplier=1.0,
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
                            r2_trigger_tag=pending.r2_trigger_tag,
                            r5_confluence_grade=pending.r5_confluence_grade,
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
                elif precomputed_signals is None and pre_eval is not None:
                    bar_close_ns = int(exec_close_ns[i])
                    t_end = int(np.searchsorted(trend_close_ns, bar_close_ns, side="right"))
                    m_end = int(np.searchsorted(mom_close_ns, bar_close_ns, side="right"))
                    sig, block_key = self._eval_fast_bar(
                        symbol=symbol,
                        segment=segment,
                        strategy_key=strategy_key,
                        style=style,
                        directions=directions,
                        bar_idx=i,
                        bar_close_t=bar_close_t,
                        t_idx=t_end - 1,
                        m_idx=m_end - 1,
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
                    pending = _PendingOrder(
                        direction=sig.direction,
                        trigger_price=sig.entry_price,
                        initial_sl=sig.stop_loss,
                        lot1_target=sig.lot1_target,
                        signal_time_utc=bar_close_t.to_pydatetime(),
                        valid_from_idx=i + 1,
                        r2_trigger_tag=sig.r2_trigger_tag,
                        r5_confluence_grade=sig.r5_confluence_grade,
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
        if eod_fallback_used:
            warnings.append(
                f"1D EOD Fallback applied for {symbol}: "
                "intraday candles unavailable in Parquet; replaying Daily bars."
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
        diagnostic = {
            "bars_evaluated": max(0, len(exec_closed) - start_idx),
            "warmup_bars": start_idx,
            "first_available_date": first_avail_iso,
            "clamped_start_date": clamped_start_date.isoformat() if clamped_start_date else None,
            "requested_start_date": start_date.isoformat() if start_date else None,
            "signals_fired": signals_fired,
            "trades_executed": len(closed_trades),
            "blocked_by_capital_sizing": blocked_by_capital_sizing,
            "cash_fallback_used_count": cash_fallback_used_count,
            "sizing_mode": sizing_mode,
            "eod_fallback_used": eod_fallback_used,
            "blocked_counts": blocked_counts,
            "summary_note": summary_note,
        }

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
            "data_mode": "EOD_FALLBACK" if eod_fallback_used else "MTF",
            "sizing_mode": sizing_mode,
            "diagnostic": diagnostic,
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
                pos.lot1_exit_time_utc = bar_close_t.isoformat()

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
            lot1_exit_time_utc=pos.lot1_exit_time_utc,
            r2_trigger_tag=pos.r2_trigger_tag,
            r5_confluence_grade=pos.r5_confluence_grade,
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
        cfg: SahilParams | None = None,
    ) -> dict[str, Any]:
        params = cfg or SahilParams()
        # Precompute Trend arrays once
        t_len = len(trend_closed)
        if t_len >= 28:
            t_adx_df = adx_dmi(trend_closed, 14)
            t_adx = t_adx_df["adx"].to_numpy(dtype=float)
            t_pdi = t_adx_df["plus_di"].to_numpy(dtype=float)
            t_mdi = t_adx_df["minus_di"].to_numpy(dtype=float)
        else:
            t_adx = np.full(t_len, np.nan)
            t_pdi = np.full(t_len, np.nan)
            t_mdi = np.full(t_len, np.nan)
        t_e20 = (
            ema(trend_closed["close"], 20).to_numpy(dtype=float)
            if t_len >= 20
            else np.full(t_len, np.nan)
        )
        t_e50 = (
            ema(trend_closed["close"], 50).to_numpy(dtype=float)
            if t_len >= 50
            else np.full(t_len, np.nan)
        )
        t_close = (
            trend_closed["close"].to_numpy(dtype=float) if t_len > 0 else np.empty(0, dtype=float)
        )

        # Precompute Momentum arrays once
        m_len = len(mom_closed)
        if m_len >= 10:
            m_rsi5 = rsi(mom_closed["close"], params.rsi_period).to_numpy(dtype=float)
            m_stoch5 = stochastic_k(mom_closed, 5).to_numpy(dtype=float)
            m_srsi = stoch_rsi(mom_closed["close"], params.rsi_period, 5).to_numpy(dtype=float)
            m_cci20 = (
                cci(mom_closed, 20).to_numpy(dtype=float) if m_len >= 20 else np.full(m_len, np.nan)
            )
        else:
            m_rsi5 = np.full(m_len, np.nan)
            m_stoch5 = np.full(m_len, np.nan)
            m_srsi = np.full(m_len, np.nan)
            m_cci20 = np.full(m_len, np.nan)

        # Precompute Exec arrays once
        e_len = len(exec_closed)
        e_bb = modified_bollinger(exec_closed["close"], 20, 1.0) if e_len >= 20 else None
        e_bb_up = (
            e_bb["upper"].to_numpy(dtype=float) if e_bb is not None else np.full(e_len, np.nan)
        )
        e_bb_mid = (
            e_bb["mid"].to_numpy(dtype=float) if e_bb is not None else np.full(e_len, np.nan)
        )
        e_bb_low = (
            e_bb["lower"].to_numpy(dtype=float) if e_bb is not None else np.full(e_len, np.nan)
        )
        e_adx_df = adx_dmi(exec_closed, 14) if e_len >= 28 else None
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
        e_e20 = (
            ema(exec_closed["close"], 20).to_numpy(dtype=float)
            if e_len >= 20
            else np.full(e_len, np.nan)
        )
        e_e50 = (
            ema(exec_closed["close"], 50).to_numpy(dtype=float)
            if e_len >= 50
            else np.full(e_len, np.nan)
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
            "e_bb_up": e_bb_up,
            "e_bb_mid": e_bb_mid,
            "e_bb_low": e_bb_low,
            "e_adx": e_adx,
            "e_pdi": e_pdi,
            "e_mdi": e_mdi,
            "e_e20": e_e20,
            "e_e50": e_e50,
            "e_open": exec_closed["open"].to_numpy(dtype=float),
            "e_high": exec_closed["high"].to_numpy(dtype=float),
            "e_low": exec_closed["low"].to_numpy(dtype=float),
            "e_close": exec_closed["close"].to_numpy(dtype=float),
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
        ) -> StrategySignalResult:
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
            )

        # Non-sahil Swing/Positional scanner strategies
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
            for d in directions:
                if (d == "LONG" and pdi > mdi) or (d == "SHORT" and mdi > pdi):
                    obv_ok, _ = check_obv_divergence(exec_win, direction=d)
                    if obv_ok:
                        entry = round_to_tick(c_px, tick_size)
                        sl_raw = c_px - 3.0 * e_atr14 if d == "LONG" else c_px + 3.0 * e_atr14
                        tgt_raw = c_px + 4.5 * e_atr14 if d == "LONG" else c_px - 4.5 * e_atr14
                        sl = round_to_tick(sl_raw, tick_size)
                        tgt = round_to_tick(tgt_raw, tick_size)
                        return _make_sig(d, entry, sl, tgt, "ADX_CROSS_25"), None
                    return None, "obv_divergence"
            return None, "trend_di_or_exhaustion"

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
            look_hi = float(np.max(cache["e_high"][max(0, bar_idx - 119) : bar_idx + 1]))
            look_lo = float(np.min(cache["e_low"][max(0, bar_idx - 119) : bar_idx + 1]))
            rec_hi = float(np.max(cache["e_high"][max(0, bar_idx - 24) : bar_idx + 1]))
            rec_lo = float(np.min(cache["e_low"][max(0, bar_idx - 24) : bar_idx + 1]))
            exec_win = exec_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
            for d in directions:
                near_ext = (
                    (rec_hi >= look_hi * 0.995) if d == "LONG" else (rec_lo <= look_lo * 1.005)
                )
                touch = (
                    (l_px <= mid + 0.25 * sd and c_px >= lo)
                    if d == "LONG"
                    else (h_px >= mid - 0.25 * sd and c_px <= up)
                )
                if near_ext and touch:
                    obv_ok, _ = check_obv_divergence(exec_win, direction=d)
                    if obv_ok:
                        entry = round_to_tick(mid, tick_size)
                        sl = round_to_tick(lo if d == "LONG" else up, tick_size)
                        tgt = round_to_tick(up if d == "LONG" else lo, tick_size)
                        return _make_sig(d, entry, sl, tgt, "MOD_BB_MID_TOUCH"), None
                    return None, "obv_divergence"
            return None, "momentum_no_pullback"

        if strategy_key == "range_retest":
            if bar_idx < 30 or not np.isfinite(e_atr14) or e_atr14 <= 0:
                return None, "trend_adx_lt_20"
            base_hi = float(np.max(cache["e_high"][bar_idx - 25 : bar_idx - 5]))
            base_lo = float(np.min(cache["e_low"][bar_idx - 25 : bar_idx - 5]))
            base_pct = ((base_hi - base_lo) / base_lo * 100.0) if base_lo > 0 else 999.0
            if base_pct > 12.0:
                return None, "trend_adx_lt_20"
            exec_win = exec_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
            for d in directions:
                broke = (c_px > base_hi) if d == "LONG" else (c_px < base_lo)
                if broke:
                    obv_ok, _ = check_obv_divergence(exec_win, direction=d)
                    if not obv_ok:
                        return None, "obv_divergence"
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
                    return None, "price_action_wait"
            return None, "trend_adx_lt_20"

        if strategy_key == "ema_score_leader":
            if bar_idx < 50 or not np.isfinite(e_atr14) or e_atr14 <= 0:
                return None, "trend_adx_lt_20"
            adx_v = float(cache["e_adx"][bar_idx])
            e20_v = float(cache["e_e20"][bar_idx])
            e50_v = float(cache["e_e50"][bar_idx])
            if not np.isfinite(adx_v) or adx_v <= 25.0:
                return None, "trend_adx_lt_20"
            exec_win = exec_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
            for d in directions:
                aligned = (c_px > e20_v > e50_v) if d == "LONG" else (c_px < e20_v < e50_v)
                if aligned:
                    obv_ok, _ = check_obv_divergence(exec_win, direction=d)
                    if obv_ok:
                        entry = round_to_tick(c_px, tick_size)
                        sl_raw = c_px - 2.0 * e_atr14 if d == "LONG" else c_px + 2.0 * e_atr14
                        tgt_raw = c_px + 3.0 * e_atr14 if d == "LONG" else c_px - 3.0 * e_atr14
                        sl = round_to_tick(sl_raw, tick_size)
                        tgt = round_to_tick(tgt_raw, tick_size)
                        return _make_sig(d, entry, sl, tgt, "EMA_LEADER"), None
                    return None, "obv_divergence"
            return None, "trend_di_or_exhaustion"

        # Default: Strict Sahil 5-Param MTF fast causal lookup
        if style == StyleProfile.TREND_INVEST and segment == "FNO":
            return None, "scope_guard"
        if style == StyleProfile.DAY_TRADING:
            return None, "scope_guard"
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
        stoch_v = float(cache["m_stoch5"][m_idx])
        srsi_v = float(cache["m_srsi"][m_idx])
        atr_v = float(cache["e_atr"][bar_idx])
        if not np.isfinite(rsi_v) or not np.isfinite(atr_v) or atr_v <= 0:
            return None, "momentum_no_pullback"

        osc = params.momentum_oscillator.upper()
        lb = max(1, int(params.reclaim_lookback))
        rsi_win = cache["m_rsi5"][max(0, m_idx - lb) : m_idx + 1]
        rsi_win_finite = rsi_win[np.isfinite(rsi_win)]
        short_rec_hi = 100.0 - params.reclaim_min_rsi
        short_rec_lo = 100.0 - params.reclaim_max_rsi

        first_block: str | None = None
        for d in directions:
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

            exec_win = exec_closed.iloc[max(0, bar_idx - 60) : bar_idx + 1]
            pa = evaluate_price_action(exec_win, direction=d)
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
            elif (
                params.reclaim_enabled
                and is_rev
                and len(rsi_win_finite) > 0
                and (
                    (
                        float(np.min(rsi_win_finite)) <= params.reclaim_min_rsi
                        and rsi_v <= params.reclaim_max_rsi
                    )
                    if d == "LONG"
                    else (
                        float(np.max(rsi_win_finite)) >= short_rec_hi
                        and rsi_v >= short_rec_lo
                    )
                )
            ):
                r2_tag = "R2_OVERSOLD_RECLAIM" if d == "LONG" else "R2_OVERBOUGHT_RECLAIM"
            else:
                first_block = first_block or "momentum_no_pullback"
                continue

            obv_ok, _ = check_obv_divergence(exec_win, direction=d)
            if not obv_ok:
                first_block = first_block or "obv_divergence"
                continue
            if params.require_r5_candle and not pa.triggered:
                first_block = first_block or "price_action_wait"
                continue

            bb_up = float(cache["e_bb_up"][bar_idx])
            bb_low = float(cache["e_bb_low"][bar_idx])
            if d == "LONG":
                entry = round_to_tick(h_px + atr_v, tick_size)
                sl = round_to_tick(l_px - atr_v, tick_size)
                if (entry - sl) < atr_v:
                    sl = round_to_tick(entry - atr_v, tick_size)
                r_pts = entry - sl
                raw_tgt = (
                    max(bb_up, entry + r_pts)
                    if np.isfinite(bb_up) and bb_up > entry
                    else (entry + params.lot1_rr * r_pts)
                )
            else:
                entry = round_to_tick(l_px - atr_v, tick_size)
                sl = round_to_tick(h_px + atr_v, tick_size)
                if (sl - entry) < atr_v:
                    sl = round_to_tick(entry + atr_v, tick_size)
                r_pts = sl - entry
                raw_tgt = (
                    min(bb_low, entry - r_pts)
                    if np.isfinite(bb_low) and bb_low < entry
                    else (entry - params.lot1_rr * r_pts)
                )
            return (
                _make_sig(
                    d,
                    entry,
                    sl,
                    round_to_tick(raw_tgt, tick_size),
                    pa.tag,
                    r2_tag=r2_tag,
                    r5_grade=r5_grade,
                ),
                None,
            )

        return None, first_block
