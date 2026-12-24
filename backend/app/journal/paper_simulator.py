"""Tick-driven Paper Fill Simulator & SQLite Auto-Journal (PAPER-001 to PAPER-004).

Enforces:
- PAPER-001: BUY_STOP, SELL_STOP, BUY_LIMIT, SELL_LIMIT fills on live LTP ticks
             with configurable virtual slippage & April 2026 statutory charges.
- PAPER-002: Explicit SIMULATED_FILLS_BADGE ("PAPER TRADING — SIMULATED FILLS").
- PAPER-003: Full SQLite paper_trades lifecycle logging + 5-param snapshot JSON.
- PAPER-004: Auto-sets behavior_penalty = -1 when closed loss > 1.05 * planned_r
             (excluding documented GAP_EVENT stops).
- RISK-004: Blocks staging whenever circuit_state == QUIT (RiskCircuitBreakerError).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.backtest.cost_engine import IndianCostEngine
from backend.app.brokers.base import TickEvent
from backend.app.core.config import settings
from backend.app.core.exceptions import RiskCircuitBreakerError
from backend.app.indicators.technical import atr
from backend.app.journal.alerts import AlertEventType, AlertService
from backend.app.models.database import write_session
from backend.app.models.tables import PaperTrade
from backend.app.risk.circuit_breaker import CircuitState, RiskEngineService
from backend.app.risk.matrix import RiskCapitalMode, compute_one_r, resolve_risk_tier
from backend.app.risk.nse_margin import resolve_symbol_margin_rate
from backend.app.risk.sizer import calculate_position_size, evaluate_breakeven_trailed_stop
from backend.app.storage.parquet_store import read_candles
from backend.app.strategy.sahil_5param import STYLE_MATRIX, StyleProfile

logger = logging.getLogger(__name__)

SIMULATED_FILLS_BADGE = "PAPER TRADING — SIMULATED FILLS"

_VALID_ORDER_TYPES = frozenset({"BUY_STOP", "SELL_STOP", "BUY_LIMIT", "SELL_LIMIT"})


@dataclass(frozen=True, slots=True)
class PaperOrderStageRequest:
    """Parameters for staging a new V1 paper order."""

    symbol: str
    segment: str
    strategy_key: str
    style_profile: str
    direction: str  # LONG | SHORT
    order_type: str  # BUY_STOP | SELL_STOP | BUY_LIMIT | SELL_LIMIT
    trigger_price: float
    initial_sl: float
    lot1_target: float | None = None
    lot_size: int = 1
    tick_size: float = 0.05
    signal_id: int | None = None
    five_param_snapshot: dict[str, Any] | None = None
    capa_notes: str | None = None
    risk_capital_mode: str = "CONSERVATIVE"


@dataclass(frozen=True, slots=True)
class PaperTradeUpdate:
    """Summary returned when a paper trade stages, fills, or closes."""

    trade_id: int
    symbol: str
    status: str
    fill_badge: str
    entry_price: float | None
    net_pnl: float | None
    realized_r: float | None
    behavior_penalty: int
    warning: str | None = None


class PaperTradingSimulator:
    """Tick-driven paper execution engine backed by SQLite paper_trades."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        risk_engine: RiskEngineService | None = None,
        cost_engine: IndianCostEngine | None = None,
        alert_service: AlertService | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._risk_engine = risk_engine or RiskEngineService(session_factory=session_factory)
        self._cost_engine = cost_engine or IndianCostEngine()
        self._alerts = alert_service or AlertService()

    async def stage_order(
        self,
        req: PaperOrderStageRequest,
        *,
        total_capital: float = 1_000_000.0,
        open_positions_count: int = 0,
    ) -> PaperTradeUpdate:
        """Validate circuit-breaker & sizing, then persist PENDING paper order."""
        if req.order_type not in _VALID_ORDER_TYPES:
            raise ValueError(f"Unsupported paper order_type: {req.order_type!r}")
        if req.direction not in ("LONG", "SHORT"):
            raise ValueError(f"Unsupported direction: {req.direction!r}")

        risk_snap = await self._risk_engine.get_or_create_state(
            strategy_key=req.strategy_key,
            style_profile=req.style_profile,
            total_capital=total_capital,
        )
        if risk_snap.circuit_state == CircuitState.QUIT:
            raise RiskCircuitBreakerError(
                "Stage Paper Trade blocked: QUIT circuit breaker active. CAPA unlock required."
            )

        tier = resolve_risk_tier(
            empirical_accuracy_pct=risk_snap.system_accuracy_pct,
            logged_losses_count=risk_snap.logged_losses_count,
            min_losses_to_unlock=settings.risk.min_losses_to_unlock,
        )
        dynamic_one_r = compute_one_r(
            total_capital=total_capital,
            tier=tier,
            risk_capital_mode=RiskCapitalMode(req.risk_capital_mode),
        )
        margin_rate = resolve_symbol_margin_rate(
            symbol=req.symbol,
            segment=req.segment,
        )
        sized = calculate_position_size(
            segment=req.segment,
            total_capital=total_capital,
            one_r_rupees=dynamic_one_r,
            size_multiplier=risk_snap.size_multiplier,
            entry_price=req.trigger_price,
            stop_loss=req.initial_sl,
            lot_size=req.lot_size,
            max_futures_lots=settings.risk.max_futures_lots,
            max_notional_pct=settings.risk.max_notional_pct,
            open_positions_count=open_positions_count,
            max_concurrent_positions=settings.risk.max_concurrent_positions,
            circuit_state=risk_snap.circuit_state.value,
            symbol=req.symbol,
            fno_margin_pct=margin_rate.fno_margin_pct,
            cash_upfront_margin_pct=margin_rate.cash_upfront_pct,
            margin_source=margin_rate.source,
        )
        if not sized.approved:
            detail = (
                f"{sized.rejection_reason} — {sized.warning}"
                if sized.warning
                else str(sized.rejection_reason)
            )
            raise ValueError(f"Order rejected by risk sizer: {detail}")

        snapshot_payload = dict(req.five_param_snapshot or {})
        snapshot_payload["lot1_target"] = req.lot1_target
        snapshot_payload["lot_size"] = req.lot_size
        snapshot_payload["tick_size"] = req.tick_size
        snapshot_payload["fill_badge"] = SIMULATED_FILLS_BADGE
        snapshot_payload["margin_required"] = sized.margin_required
        snapshot_payload["margin_pct"] = sized.margin_pct
        snapshot_payload["margin_source"] = sized.margin_source
        snapshot_payload["risk_capital_mode"] = req.risk_capital_mode

        async with write_session(self._session_factory) as session:
            trade = PaperTrade(
                signal_id=req.signal_id,
                symbol=req.symbol,
                segment=req.segment,
                strategy_key=req.strategy_key,
                style_profile=req.style_profile,
                direction=req.direction,
                order_type=req.order_type,
                entry_price=req.trigger_price,
                initial_sl=req.initial_sl,
                current_sl=req.initial_sl,
                planned_r_rupees=round(sized.planned_r_rupees, 2),
                total_qty=sized.total_qty,
                lot1_qty=sized.lot1_qty,
                lot2_qty=sized.lot2_qty,
                lot1_status="PENDING" if sized.lot1_qty > 0 else "SKIPPED",
                lot2_status="PENDING",
                behavior_penalty=0,
                five_param_snapshot_json=json.dumps(snapshot_payload),
                capa_notes=req.capa_notes,
                status="PENDING",
            )
            session.add(trade)
            await session.flush()
            trade_id = trade.id

        return PaperTradeUpdate(
            trade_id=trade_id,
            symbol=req.symbol,
            status="PENDING",
            fill_badge=SIMULATED_FILLS_BADGE,
            entry_price=req.trigger_price,
            net_pnl=None,
            realized_r=None,
            behavior_penalty=0,
            warning=sized.warning,
        )

    async def process_tick(
        self,
        tick: TickEvent,
        *,
        tick_size: float = 0.05,
        empirical_accuracy_pct: float = 21.0,
    ) -> list[PaperTradeUpdate]:
        """Evaluate PENDING triggers and OPEN SL/Target exits on incoming LTP tick."""
        tick_dt = datetime.fromtimestamp(tick.ts_in_millis / 1000.0, tz=UTC)
        updates: list[PaperTradeUpdate] = []
        closed_events: list[tuple[str, str, float, str]] = []
        lot1_alerts: list[str] = []

        async with write_session(self._session_factory) as session:
            stmt = select(PaperTrade).where(
                PaperTrade.symbol == tick.trading_symbol,
                PaperTrade.status.in_(("PENDING", "OPEN")),
            )
            trades = list((await session.execute(stmt)).scalars().all())

            for trade in trades:
                snap = _safe_load_json(trade.five_param_snapshot_json)
                eff_tick = float(snap.get("tick_size") or tick_size)
                slip = self._cost_engine.compute_slippage_per_unit(
                    price=tick.ltp,
                    tick_size=eff_tick,
                    segment=trade.segment,
                    trade_date=tick_dt.date(),
                    exchange=tick.exchange,
                )

                if trade.status == "PENDING" and trade.entry_price is not None:
                    # P0-2: Cancel pending order if expired (TTL) or SL breached prior to trigger
                    expires_iso = snap.get("expires_at_utc")
                    if expires_iso:
                        try:
                            exp_dt = datetime.fromisoformat(str(expires_iso))
                            if exp_dt.tzinfo is None:
                                exp_dt = exp_dt.replace(tzinfo=UTC)
                            if tick_dt >= exp_dt:
                                trade.status = "CANCELLED"
                                trade.lot1_status = "CANCELLED"
                                trade.lot2_status = "CANCELLED"
                                note = str(trade.capa_notes or "").strip()
                                trade.capa_notes = (
                                    f"{note} | SETUP_EXPIRED_TTL" if note else "SETUP_EXPIRED_TTL"
                                )
                                updates.append(
                                    PaperTradeUpdate(
                                        trade_id=trade.id,
                                        symbol=trade.symbol,
                                        status="CANCELLED",
                                        fill_badge=SIMULATED_FILLS_BADGE,
                                        entry_price=trade.entry_price,
                                        net_pnl=None,
                                        realized_r=None,
                                        behavior_penalty=0,
                                        warning="Pending order expired (TTL).",
                                    )
                                )
                                continue
                        except ValueError:
                            pass
                    if trade.initial_sl is not None and _is_sl_hit(
                        trade.direction, tick.ltp, float(trade.initial_sl)
                    ):
                        trade.status = "CANCELLED"
                        trade.lot1_status = "CANCELLED"
                        trade.lot2_status = "CANCELLED"
                        note = str(trade.capa_notes or "").strip()
                        trade.capa_notes = (
                            f"{note} | SETUP_INVALIDATED_SL" if note else "SETUP_INVALIDATED_SL"
                        )
                        updates.append(
                            PaperTradeUpdate(
                                trade_id=trade.id,
                                symbol=trade.symbol,
                                status="CANCELLED",
                                fill_badge=SIMULATED_FILLS_BADGE,
                                entry_price=trade.entry_price,
                                net_pnl=None,
                                realized_r=None,
                                behavior_penalty=0,
                                warning="Pending order invalidated: price breached initial SL.",
                            )
                        )
                        continue
                    fill_px = self._check_trigger_fill(
                        order_type=trade.order_type,
                        trigger_price=trade.entry_price,
                        ltp=tick.ltp,
                        slippage=slip,
                    )
                    if fill_px is not None:
                        trade.status = "OPEN"
                        trade.entry_time_utc = tick_dt
                        trade.entry_price = round(fill_px, 4)
                        if trade.lot1_qty and trade.lot1_qty > 0:
                            trade.lot1_status = "OPEN"
                        trade.lot2_status = "OPEN"
                        updates.append(
                            PaperTradeUpdate(
                                trade_id=trade.id,
                                symbol=trade.symbol,
                                status="OPEN",
                                fill_badge=SIMULATED_FILLS_BADGE,
                                entry_price=trade.entry_price,
                                net_pnl=None,
                                realized_r=None,
                                behavior_penalty=0,
                            )
                        )
                    continue

                if trade.status == "OPEN" and trade.entry_price is not None:
                    lot1_target = snap.get("lot1_target")
                    # Conservative check: Stop-Loss checked BEFORE Lot 1 Target
                    if trade.current_sl is not None and _is_sl_hit(
                        trade.direction, tick.ltp, trade.current_sl
                    ):
                        exit_px = (
                            tick.ltp - slip if trade.direction == "LONG" else tick.ltp + slip
                        )
                        self._close_trade_in_session(
                            trade=trade,
                            exit_price=exit_px,
                            exit_time_utc=tick_dt,
                            exchange=tick.exchange,
                            tick_size=eff_tick,
                            is_gap_event=False,
                        )
                        closed_events.append(
                            (
                                trade.strategy_key,
                                trade.style_profile,
                                float(trade.net_pnl or 0.0),
                                trade.symbol,
                            )
                        )
                        updates.append(
                            PaperTradeUpdate(
                                trade_id=trade.id,
                                symbol=trade.symbol,
                                status="CLOSED",
                                fill_badge=SIMULATED_FILLS_BADGE,
                                entry_price=trade.entry_price,
                                net_pnl=trade.net_pnl,
                                realized_r=trade.realized_r,
                                behavior_penalty=trade.behavior_penalty,
                            )
                        )
                        continue

                    if (
                        lot1_target is not None
                        and trade.lot1_qty
                        and trade.lot1_qty > 0
                        and trade.lot1_status == "OPEN"
                        and _is_target_hit(trade.direction, tick.ltp, float(lot1_target))
                    ):
                        # P1-2: Apply adverse slippage on Lot 1 exit fill
                        l1_fill = (
                            round(float(lot1_target) - slip, 4)
                            if trade.direction == "LONG"
                            else round(float(lot1_target) + slip, 4)
                        )
                        trade.lot1_status = "CLOSED"
                        trade.lot1_exit_price = l1_fill
                        trade.lot1_exit_time_utc = tick_dt
                        self._maybe_ratchet_lot2_sl(trade=trade, exchange=tick.exchange)
                        lot1_alerts.append(trade.symbol)
                        updates.append(
                            PaperTradeUpdate(
                                trade_id=trade.id,
                                symbol=trade.symbol,
                                status="OPEN",
                                fill_badge=SIMULATED_FILLS_BADGE,
                                entry_price=trade.entry_price,
                                net_pnl=None,
                                realized_r=None,
                                behavior_penalty=0,
                            )
                        )
                    elif (
                        lot1_target is not None
                        and (trade.lot1_qty or 0) == 0
                        and (trade.lot2_qty or 0) > 0
                        and trade.lot1_status not in ("MILESTONE_HIT", "CLOSED")
                        and _is_target_hit(trade.direction, tick.ltp, float(lot1_target))
                    ):
                        # P0-1: Virtual T1 milestone arms breakeven + ATR(5) runner trail
                        trade.lot1_status = "MILESTONE_HIT"
                        trade.lot1_exit_price = None
                        trade.lot1_exit_time_utc = tick_dt
                        self._maybe_ratchet_lot2_sl(trade=trade, exchange=tick.exchange)
                        lot1_alerts.append(trade.symbol)
                        updates.append(
                            PaperTradeUpdate(
                                trade_id=trade.id,
                                symbol=trade.symbol,
                                status="OPEN",
                                fill_badge=SIMULATED_FILLS_BADGE,
                                entry_price=trade.entry_price,
                                net_pnl=None,
                                realized_r=None,
                                behavior_penalty=0,
                            )
                        )
                    elif trade.lot1_status in ("CLOSED", "MILESTONE_HIT"):
                        self._maybe_ratchet_lot2_sl(trade=trade, exchange=tick.exchange)

        for sym in lot1_alerts:
            await self._alerts.notify(
                event_type=AlertEventType.LOT1_TARGET_HIT,
                title=f"Lot 1 Target Hit: {sym}",
                message=f"Simulated Lot 1 target booked for {sym}.",
            )

        for strat_key, style, net_pnl, sym in closed_events:
            prev = await self._risk_engine.get_or_create_state(
                strategy_key=strat_key, style_profile=style
            )
            nxt = await self._risk_engine.record_closed_trade(
                strategy_key=strat_key,
                style_profile=style,
                net_pnl=net_pnl,
                empirical_accuracy_pct=empirical_accuracy_pct,
            )
            if nxt.circuit_state != prev.circuit_state:
                await self._alerts.notify(
                    event_type=AlertEventType.CIRCUIT_BREAKER_TRANSITION,
                    title=(
                        f"Circuit Breaker: {prev.circuit_state.value} "
                        f"-> {nxt.circuit_state.value}"
                    ),
                    message=f"Strategy {strat_key}/{style} transitioned after {sym} close.",
                )

        return updates

    async def close_trade_manually(
        self,
        *,
        trade_id: int,
        exit_price: float,
        exit_time_utc: datetime | None = None,
        is_gap_event: bool = False,
        capa_notes: str | None = None,
        exchange: str = "NSE",
        empirical_accuracy_pct: float = 21.0,
    ) -> PaperTradeUpdate:
        """Close an OPEN paper trade manually or from a tagged GAP_EVENT."""
        dt = exit_time_utc or datetime.now(UTC)
        async with write_session(self._session_factory) as session:
            trade = (
                await session.execute(select(PaperTrade).where(PaperTrade.id == trade_id))
            ).scalar_one_or_none()
            if trade is None:
                raise ValueError(f"PaperTrade {trade_id} not found.")
            if trade.entry_price is None:
                raise ValueError(f"PaperTrade {trade_id} has not filled yet.")
            if capa_notes is not None:
                trade.capa_notes = capa_notes

            snap = _safe_load_json(trade.five_param_snapshot_json)
            eff_tick = float(snap.get("tick_size") or 0.05)
            self._close_trade_in_session(
                trade=trade,
                exit_price=exit_price,
                exit_time_utc=dt,
                exchange=exchange,
                tick_size=eff_tick,
                is_gap_event=is_gap_event,
            )
            strat_key = trade.strategy_key
            style = trade.style_profile
            net_pnl = float(trade.net_pnl or 0.0)
            result = PaperTradeUpdate(
                trade_id=trade.id,
                symbol=trade.symbol,
                status=trade.status,
                fill_badge=SIMULATED_FILLS_BADGE,
                entry_price=trade.entry_price,
                net_pnl=trade.net_pnl,
                realized_r=trade.realized_r,
                behavior_penalty=trade.behavior_penalty,
            )

        await self._risk_engine.record_closed_trade(
            strategy_key=strat_key,
            style_profile=style,
            net_pnl=net_pnl,
            empirical_accuracy_pct=empirical_accuracy_pct,
        )
        return result

    @staticmethod
    def _maybe_ratchet_lot2_sl(*, trade: PaperTrade, exchange: str) -> bool:
        """Ratchet & continuously trail Lot 2 SL via Breakeven + ATR(5) (P0-1, RISK-006)."""
        if (
            trade.lot1_status not in ("CLOSED", "MILESTONE_HIT")
            or (trade.lot2_qty or 0) <= 0
            or trade.entry_price is None
            or trade.current_sl is None
        ):
            return False

        try:
            exec_tf = STYLE_MATRIX[StyleProfile(trade.style_profile)].exec_tf
        except ValueError:
            exec_tf = "1H"

        df = read_candles(exchange, trade.segment, exec_tf, trade.symbol)
        if df.empty:
            return False
        closed = (
            df[df["is_closed"].astype(bool)]
            if "is_closed" in df.columns
            else df
        )
        if closed.empty:
            return False

        atr5_val: float | None = None
        if len(closed) >= 5:
            atr_s = atr(closed, period=5)
            last_atr = float(atr_s.iloc[-1]) if not atr_s.empty else float("nan")
            if last_atr > 0 and last_atr == last_atr:
                atr5_val = last_atr

        if trade.lot1_exit_time_utc is not None and "bar_close_time" in closed.columns:
            lot1_ts = pd.Timestamp(trade.lot1_exit_time_utc)
            if lot1_ts.tzinfo is None:
                lot1_ts = lot1_ts.tz_localize("UTC")
            else:
                lot1_ts = lot1_ts.tz_convert("UTC")
            bar_closes = pd.to_datetime(closed["bar_close_time"], utc=True)
            closed = closed[bar_closes >= lot1_ts]

        trail = evaluate_breakeven_trailed_stop(
            direction=trade.direction,
            entry_price=trade.entry_price,
            current_sl=trade.current_sl,
            lot1_exited=True,
            recent_closed_bars=closed,
            atr5_value=atr5_val,
        )
        if trail.should_ratchet:
            trade.current_sl = round(trail.new_sl, 4)
            return True
        return False

    @staticmethod
    def _check_trigger_fill(
        *, order_type: str, trigger_price: float, ltp: float, slippage: float
    ) -> float | None:
        if order_type == "BUY_STOP" and ltp >= trigger_price:
            return max(trigger_price, ltp) + slippage
        if order_type == "SELL_STOP" and ltp <= trigger_price:
            return min(trigger_price, ltp) - slippage
        if order_type == "BUY_LIMIT" and ltp <= trigger_price:
            return min(trigger_price, ltp)
        if order_type == "SELL_LIMIT" and ltp >= trigger_price:
            return max(trigger_price, ltp)
        return None

    def _close_trade_in_session(
        self,
        *,
        trade: PaperTrade,
        exit_price: float,
        exit_time_utc: datetime,
        exchange: str,
        tick_size: float,
        is_gap_event: bool,
    ) -> None:
        assert trade.entry_price is not None
        qty = int(trade.total_qty or 0)
        l1_qty = int(trade.lot1_qty or 0)
        l2_qty = int(trade.lot2_qty or qty)
        sign = 1.0 if trade.direction == "LONG" else -1.0

        trade.lot2_status = "CLOSED"
        trade.lot2_exit_price = round(exit_price, 4)
        trade.lot2_exit_time_utc = exit_time_utc
        trade.status = "CLOSED"

        entry_dt = (
            trade.entry_time_utc.date()
            if trade.entry_time_utc is not None
            else exit_time_utc.date()
        )
        if trade.lot1_status == "CLOSED" and trade.lot1_exit_price is not None and l1_qty > 0:
            gross = (
                (trade.lot1_exit_price - trade.entry_price) * l1_qty * sign
                + (exit_price - trade.entry_price) * l2_qty * sign
            )
            l1_dt = (
                trade.lot1_exit_time_utc.date()
                if trade.lot1_exit_time_utc is not None
                else exit_time_utc.date()
            )
            separate_exits = (
                trade.lot1_exit_time_utc is None
                or trade.lot1_exit_time_utc != exit_time_utc
            )
            if separate_exits:
                exit_legs = [
                    (float(trade.lot1_exit_price), l1_qty, l1_dt),
                    (exit_price, l2_qty, exit_time_utc.date()),
                ]
            else:
                weighted = (trade.lot1_exit_price * l1_qty + exit_price * l2_qty) / qty
                exit_legs = [(weighted, qty, exit_time_utc.date())]
        else:
            gross = (exit_price - trade.entry_price) * qty * sign
            exit_legs = [(exit_price, qty, exit_time_utc.date())]

        costs = self._cost_engine.compute_split_round_trip(
            direction=trade.direction,
            entry_price=trade.entry_price,
            entry_date=entry_dt,
            total_qty=qty,
            exit_legs=exit_legs,
            segment=trade.segment,
            tick_size=tick_size,
            exchange=exchange,
        )
        net_pnl = gross - costs.total_charges
        planned_r = float(trade.planned_r_rupees or 0.0)
        realized_r = (net_pnl / planned_r) if planned_r > 0 else 0.0

        trade.gross_pnl = round(gross, 2)
        trade.total_charges = costs.total_charges
        trade.net_pnl = round(net_pnl, 2)
        trade.realized_r = round(realized_r, 4)

        # PAPER-004: Behavioral penalty = -1 if loss exceeds 1.05 * planned_R (non-gap)
        has_gap_tag = is_gap_event or ("GAP_EVENT" in str(trade.capa_notes or "").upper())
        oversized_loss = (
            net_pnl < 0.0
            and planned_r > 0.0
            and abs(net_pnl) > planned_r * 1.05
            and not has_gap_tag
        )
        trade.behavior_penalty = -1 if oversized_loss else 0


def _is_sl_hit(direction: str, ltp: float, sl: float) -> bool:
    return (ltp <= sl) if direction == "LONG" else (ltp >= sl)


def _is_target_hit(direction: str, ltp: float, target: float) -> bool:
    return (ltp >= target) if direction == "LONG" else (ltp <= target)


def _safe_load_json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
        return loaded if isinstance(loaded, dict) else {}
    except json.JSONDecodeError:
        return {}
