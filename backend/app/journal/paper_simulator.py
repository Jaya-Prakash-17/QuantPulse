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

import asyncio
import json
import logging
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.app.backtest.cost_engine import IndianCostEngine
from backend.app.backtest.engine import (
    nse_monthly_expiry_date,
    nse_rollover_target_date,
)
from backend.app.brokers.base import TickEvent
from backend.app.core.config import settings
from backend.app.core.exceptions import RiskCircuitBreakerError
from backend.app.core.time_utils import next_nse_weekday
from backend.app.indicators.technical import atr
from backend.app.journal.alerts import AlertEventType, AlertService
from backend.app.models.database import write_session
from backend.app.models.tables import PaperTrade, RiskState
from backend.app.risk.circuit_breaker import CircuitState, RiskEngineService, _classify_streak
from backend.app.risk.matrix import RiskCapitalMode, compute_one_r, resolve_risk_tier
from backend.app.risk.nse_margin import resolve_symbol_margin_rate
from backend.app.risk.sizer import calculate_position_size
from backend.app.storage.parquet_store import parquet_path, read_candles
from backend.app.strategy.runner_trail import compute_runner_trail_stop
from backend.app.strategy.sahil_5param import STYLE_MATRIX, StyleProfile

logger = logging.getLogger(__name__)

_IST = ZoneInfo("Asia/Kolkata")
_INTRADAY_STYLES = frozenset({"day_trading", "scalping"})
_SIMULATOR_CACHE_MAX_SIZE = 512
_SIMULATOR_CACHE_LOCK = threading.Lock()
# Keyed by (data_dir, exchange, segment, symbol) -> (as_of_date_utc_iso, daily_atr5_floor)
_DAILY_ATR5_CACHE: OrderedDict[tuple[str, str, str, str], tuple[str, float | None]] = (
    OrderedDict()
)
# Keyed by (data_dir, trade_id, exchange, segment, exec_tf, symbol) -> (st_mtime_ns, st_size)
_EXEC_PARQUET_SIG_CACHE: OrderedDict[
    tuple[str, int | None, str, str, str, str], tuple[int, int]
] = OrderedDict()


def _lru_cache_get(cache: OrderedDict[Any, Any], key: Any) -> Any:
    with _SIMULATOR_CACHE_LOCK:
        val = cache.get(key)
        if val is not None:
            cache.move_to_end(key)
        return val


def _lru_cache_set(cache: OrderedDict[Any, Any], key: Any, value: Any) -> None:
    with _SIMULATOR_CACHE_LOCK:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > _SIMULATOR_CACHE_MAX_SIZE:
            cache.popitem(last=False)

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
    runner_trail_mode: str = "atr_pivot"
    sl_mode: str = "atr"
    rsi_div_daily: str = "NONE"
    rsi_div_hourly: str = "NONE"
    divergence_priority: int = 0
    expires_at_utc: datetime | None = None
    ttl_minutes: int | None = None


@dataclass(frozen=True, slots=True)
class PaperManualTradeRequest:
    """Parameters for manually logging an OPEN or CLOSED trade in the journal."""

    status_mode: Literal["OPEN", "CLOSED"]
    symbol: str
    segment: str
    direction: str  # LONG | SHORT
    entry_price: float
    initial_sl: float
    strategy_key: str = "sahil_5param"
    style_profile: str = "positional"
    lot1_target: float | None = None
    total_qty: int | None = None
    lots: int | None = None
    lot_size: int = 1
    tick_size: float = 0.05
    entry_time_utc: datetime | None = None
    exit_price: float | None = None
    exit_time_utc: datetime | None = None
    is_gap_event: bool = False
    update_risk_state: bool = True
    runner_trail_mode: str = "atr_pivot"
    sl_mode: str = "atr"
    capa_notes: str | None = None
    exchange: str = "NSE"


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
        self._daily_atr_cache: dict[tuple[str, str, str], tuple[str, float | None]] = {}
        self._exec_parquet_sig_cache: dict[
            tuple[int | None, str, str, str, str], tuple[int, int]
        ] = {}

    async def stage_order(
        self,
        req: PaperOrderStageRequest,
        *,
        total_capital: float = 1_000_000.0,
        open_positions_count: int | None = None,
    ) -> PaperTradeUpdate:
        """Validate circuit-breaker, live DB concurrency cap & sizing, then persist order."""
        if req.order_type not in _VALID_ORDER_TYPES:
            raise ValueError(f"Unsupported paper order_type: {req.order_type!r}")
        if req.direction not in ("LONG", "SHORT"):
            raise ValueError(f"Unsupported direction: {req.direction!r}")

        # P0-1: Enforce direction vs order_type / initial_sl / lot1_target invariants
        if req.direction == "LONG":
            if req.order_type not in ("BUY_STOP", "BUY_LIMIT"):
                raise ValueError(
                    f"Invalid order_type {req.order_type!r} for LONG; expected BUY_STOP/BUY_LIMIT."
                )
            if not (req.initial_sl < req.trigger_price):
                raise ValueError(
                    "Invalid LONG order: initial_sl must be strictly below trigger_price."
                )
            if req.lot1_target is not None and not (req.lot1_target > req.trigger_price):
                raise ValueError(
                    "Invalid LONG order: lot1_target must be strictly above trigger_price."
                )
        else:
            if req.order_type not in ("SELL_STOP", "SELL_LIMIT"):
                raise ValueError(
                    f"Invalid order_type {req.order_type!r} for SHORT; "
                    "expected SELL_STOP/SELL_LIMIT."
                )
            if not (req.initial_sl > req.trigger_price):
                raise ValueError(
                    "Invalid SHORT order: initial_sl must be strictly above trigger_price."
                )
            if req.lot1_target is not None and not (req.lot1_target < req.trigger_price):
                raise ValueError(
                    "Invalid SHORT order: lot1_target must be strictly below trigger_price."
                )

        risk_snap = await self._risk_engine.get_or_create_state(
            strategy_key=req.strategy_key,
            style_profile=req.style_profile,
            total_capital=total_capital,
        )
        if risk_snap.circuit_state == CircuitState.QUIT:
            raise RiskCircuitBreakerError(
                "Stage Paper Trade blocked: QUIT circuit breaker active. CAPA unlock required."
            )

        # P0-2: Enforce max_concurrent_positions from active SQLite PENDING/OPEN/PARTIAL rows
        if open_positions_count is None:
            async with write_session(self._session_factory) as count_session:
                cnt_stmt = select(func.count(PaperTrade.id)).where(
                    PaperTrade.status.in_(("PENDING", "OPEN", "PARTIAL"))
                )
                eff_open_count = int((await count_session.execute(cnt_stmt)).scalar_one() or 0)
        else:
            eff_open_count = open_positions_count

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
            open_positions_count=eff_open_count,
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

        # P1-1: Resolve expires_at_utc (explicit > now + ttl_minutes > 15:30 IST intraday / GTC)
        exp_dt = _resolve_order_expiry_utc(
            expires_at_utc=req.expires_at_utc,
            ttl_minutes=req.ttl_minutes,
            style_profile=req.style_profile,
        )

        snapshot_payload = dict(req.five_param_snapshot or {})
        snapshot_payload["lot1_target"] = req.lot1_target
        snapshot_payload["lot_size"] = req.lot_size
        snapshot_payload["tick_size"] = req.tick_size
        snapshot_payload["fill_badge"] = SIMULATED_FILLS_BADGE
        snapshot_payload["margin_required"] = sized.margin_required
        snapshot_payload["margin_pct"] = sized.margin_pct
        snapshot_payload["margin_source"] = sized.margin_source
        snapshot_payload["risk_capital_mode"] = req.risk_capital_mode
        snapshot_payload["runner_trail_mode"] = req.runner_trail_mode
        snapshot_payload["sl_mode"] = req.sl_mode
        snapshot_payload["rsi_div_daily"] = req.rsi_div_daily
        snapshot_payload["rsi_div_hourly"] = req.rsi_div_hourly
        snapshot_payload["divergence_priority"] = req.divergence_priority
        snapshot_payload["staged_at_utc"] = datetime.now(UTC).isoformat()
        snapshot_payload["expires_at_utc"] = exp_dt.isoformat() if exp_dt is not None else None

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

    async def log_manual_trade(
        self,
        req: PaperManualTradeRequest,
        *,
        empirical_accuracy_pct: float = 21.0,
    ) -> PaperTradeUpdate:
        """Persist a manually entered OPEN or CLOSED trade with full accounting parity."""
        mode = req.status_mode.upper()
        if mode not in ("OPEN", "CLOSED"):
            raise ValueError(f"Unsupported status_mode: {req.status_mode!r}; use OPEN or CLOSED.")
        sym = req.symbol.strip().upper()
        if not sym:
            raise ValueError("symbol is required.")
        seg = req.segment.strip().upper()
        if seg not in ("CASH", "FNO"):
            raise ValueError(f"Unsupported segment: {req.segment!r}; use CASH or FNO.")
        direction = req.direction.strip().upper()
        if direction not in ("LONG", "SHORT"):
            raise ValueError(f"Unsupported direction: {req.direction!r}; use LONG or SHORT.")
        if not (req.entry_price > 0.0) or not (req.initial_sl > 0.0):
            raise ValueError("entry_price and initial_sl must be strictly positive.")

        if direction == "LONG":
            if not (req.initial_sl < req.entry_price):
                raise ValueError(
                    "Invalid LONG manual trade: initial_sl must be strictly below entry_price."
                )
            if req.lot1_target is not None and not (req.lot1_target > req.entry_price):
                raise ValueError(
                    "Invalid LONG manual trade: lot1_target must be strictly above entry_price."
                )
        else:
            if not (req.initial_sl > req.entry_price):
                raise ValueError(
                    "Invalid SHORT manual trade: initial_sl must be strictly above entry_price."
                )
            if req.lot1_target is not None and not (req.lot1_target < req.entry_price):
                raise ValueError(
                    "Invalid SHORT manual trade: lot1_target must be strictly below entry_price."
                )

        eff_lot_size = max(1, int(req.lot_size)) if seg == "FNO" else 1
        if req.lots is not None:
            if int(req.lots) < 1:
                raise ValueError("lots must be >= 1.")
            total_qty = int(req.lots) * eff_lot_size
        elif req.total_qty is not None:
            total_qty = int(req.total_qty)
            if total_qty < 1:
                raise ValueError("total_qty must be >= 1.")
            if seg == "FNO" and eff_lot_size > 1 and (total_qty % eff_lot_size != 0):
                raise ValueError(
                    f"FNO quantity {total_qty} must be a multiple of lot_size {eff_lot_size}."
                )
        else:
            raise ValueError("Provide either total_qty or lots (>= 1).")

        if seg == "FNO":
            lots_count = max(1, total_qty // eff_lot_size)
            if lots_count >= 2:
                lot1_qty = (lots_count // 2) * eff_lot_size
                lot2_qty = total_qty - lot1_qty
            else:
                lot1_qty = 0
                lot2_qty = total_qty
        else:
            lot1_qty = total_qty // 2
            lot2_qty = total_qty - lot1_qty

        entry_dt = req.entry_time_utc or datetime.now(UTC)
        entry_dt = (
            entry_dt.replace(tzinfo=UTC)
            if entry_dt.tzinfo is None
            else entry_dt.astimezone(UTC)
        )

        exit_dt: datetime | None = None
        if mode == "CLOSED":
            if req.exit_price is None or not (req.exit_price > 0.0):
                raise ValueError("CLOSED manual trade requires exit_price > 0.")
            exit_dt = req.exit_time_utc or entry_dt
            exit_dt = (
                exit_dt.replace(tzinfo=UTC)
                if exit_dt.tzinfo is None
                else exit_dt.astimezone(UTC)
            )
            if exit_dt < entry_dt:
                raise ValueError("exit_time_utc must be on or after entry_time_utc.")

        planned_r = round(abs(float(req.entry_price) - float(req.initial_sl)) * total_qty, 2)
        order_type = "BUY_STOP" if direction == "LONG" else "SELL_STOP"
        exec_tf: str
        try:
            exec_tf = STYLE_MATRIX[StyleProfile(req.style_profile)].exec_tf
        except ValueError:
            exec_tf = "1D"

        now_iso = datetime.now(UTC).isoformat()
        snapshot_payload: dict[str, Any] = {
            "lot1_target": req.lot1_target,
            "lot_size": eff_lot_size,
            "tick_size": float(req.tick_size),
            "fill_badge": SIMULATED_FILLS_BADGE,
            "manual_entry": True,
            "runner_trail_mode": req.runner_trail_mode,
            "sl_mode": req.sl_mode,
            "exec_tf": exec_tf,
            "staged_at_utc": now_iso,
            "last_simulated_bar_utc": entry_dt.isoformat() if mode == "OPEN" else None,
        }

        async with write_session(self._session_factory) as session:
            trade = PaperTrade(
                signal_id=None,
                symbol=sym,
                segment=seg,
                strategy_key=req.strategy_key,
                style_profile=req.style_profile,
                direction=direction,
                order_type=order_type,
                entry_time_utc=entry_dt,
                entry_price=round(float(req.entry_price), 4),
                initial_sl=round(float(req.initial_sl), 4),
                current_sl=round(float(req.initial_sl), 4),
                planned_r_rupees=planned_r,
                total_qty=total_qty,
                lot1_qty=lot1_qty,
                lot2_qty=lot2_qty,
                lot1_status="OPEN" if (mode == "OPEN" and lot1_qty > 0) else (
                    "SKIPPED" if lot1_qty == 0 else "OPEN"
                ),
                lot2_status="OPEN",
                behavior_penalty=0,
                five_param_snapshot_json=json.dumps(snapshot_payload),
                capa_notes=req.capa_notes,
                status="OPEN",
            )
            session.add(trade)
            await session.flush()

            if mode == "CLOSED":
                assert req.exit_price is not None and exit_dt is not None
                self._close_trade_in_session(
                    trade=trade,
                    exit_price=float(req.exit_price),
                    exit_time_utc=exit_dt,
                    exchange=req.exchange,
                    tick_size=float(req.tick_size),
                    is_gap_event=req.is_gap_event,
                )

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
            net_pnl_val = float(trade.net_pnl or 0.0)

        if mode == "CLOSED" and req.update_risk_state:
            await self._risk_engine.get_or_create_state(
                strategy_key=req.strategy_key,
                style_profile=req.style_profile,
            )
            await self._risk_engine.record_closed_trade(
                strategy_key=req.strategy_key,
                style_profile=req.style_profile,
                net_pnl=net_pnl_val,
                empirical_accuracy_pct=empirical_accuracy_pct,
            )

        return result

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
                PaperTrade.status.in_(("PENDING", "OPEN", "PARTIAL")),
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
                    expired_upd = _maybe_expire_pending_trade(trade, tick_dt)
                    if expired_upd is not None:
                        updates.append(expired_upd)
                        continue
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
                    fill_px, fill_reject = self._evaluate_trigger_fill(
                        order_type=trade.order_type,
                        trigger_price=trade.entry_price,
                        ltp=tick.ltp,
                        slippage=slip,
                        initial_sl=(
                            float(trade.initial_sl) if trade.initial_sl is not None else None
                        ),
                    )
                    if fill_reject == "GAP_CHASE_REJECTED":
                        trade.status = "CANCELLED"
                        trade.lot1_status = "CANCELLED"
                        trade.lot2_status = "CANCELLED"
                        note = str(trade.capa_notes or "").strip()
                        trade.capa_notes = (
                            f"{note} | GAP_CHASE_REJECTED" if note else "GAP_CHASE_REJECTED"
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
                                warning="Pending order cancelled: adverse gap exceeded 0.5R.",
                            )
                        )
                        continue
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

                if trade.status in ("OPEN", "PARTIAL") and trade.entry_price is not None:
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
                        self._maybe_ratchet_lot2_sl(
                            trade=trade,
                            exchange=tick.exchange,
                            daily_atr_cache=self._daily_atr_cache,
                            exec_sig_cache=self._exec_parquet_sig_cache,
                        )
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
                        self._maybe_ratchet_lot2_sl(
                            trade=trade,
                            exchange=tick.exchange,
                            daily_atr_cache=self._daily_atr_cache,
                            exec_sig_cache=self._exec_parquet_sig_cache,
                        )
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
                        self._maybe_ratchet_lot2_sl(
                            trade=trade,
                            exchange=tick.exchange,
                            daily_atr_cache=self._daily_atr_cache,
                            exec_sig_cache=self._exec_parquet_sig_cache,
                        )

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

    async def expire_stale_pending_orders(
        self, now_utc: datetime | None = None
    ) -> list[PaperTradeUpdate]:
        """Sweep and cancel overdue PENDING orders even when the live feed is silent."""
        ref_utc = now_utc or datetime.now(UTC)
        ref_utc = (
            ref_utc.replace(tzinfo=UTC)
            if ref_utc.tzinfo is None
            else ref_utc.astimezone(UTC)
        )
        updates: list[PaperTradeUpdate] = []
        async with write_session(self._session_factory) as session:
            stmt = select(PaperTrade).where(PaperTrade.status == "PENDING")
            pending_rows = list((await session.execute(stmt)).scalars().all())
            for trade in pending_rows:
                expired_upd = _maybe_expire_pending_trade(trade, ref_utc)
                if expired_upd is not None:
                    updates.append(expired_upd)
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
            if trade.status not in ("OPEN", "PARTIAL"):
                raise ValueError(
                    f"PaperTrade {trade_id} cannot be closed from status={trade.status!r}."
                )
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

    async def delete_trades(
        self,
        trade_ids: list[int],
        *,
        recalculate_risk_state: bool = False,
    ) -> list[int]:
        """Delete PaperTrade rows by id; optionally recompute RiskState from remaining closes."""
        unique_ids = sorted({int(tid) for tid in trade_ids if int(tid) > 0})
        if not unique_ids:
            return []

        deleted_ids: list[int] = []
        affected_keys: set[tuple[str, str]] = set()
        async with write_session(self._session_factory) as session:
            stmt = select(PaperTrade).where(PaperTrade.id.in_(unique_ids))
            rows = list((await session.execute(stmt)).scalars().all())
            for row in rows:
                deleted_ids.append(row.id)
                if row.status == "CLOSED":
                    affected_keys.add((row.strategy_key, row.style_profile))
                await session.delete(row)
            await session.flush()

            if recalculate_risk_state and affected_keys:
                for strat_key, style_prof in affected_keys:
                    await self._recalculate_risk_state_in_session(
                        session=session,
                        strategy_key=strat_key,
                        style_profile=style_prof,
                    )

        return deleted_ids

    async def _recalculate_risk_state_in_session(
        self,
        *,
        session: AsyncSession,
        strategy_key: str,
        style_profile: str,
    ) -> None:
        rs_stmt = select(RiskState).where(
            RiskState.strategy_key == strategy_key,
            RiskState.style_profile == style_profile,
        )
        rs_row = (await session.execute(rs_stmt)).scalar_one_or_none()
        if rs_row is None:
            return

        closed_stmt = (
            select(PaperTrade)
            .where(
                PaperTrade.strategy_key == strategy_key,
                PaperTrade.style_profile == style_profile,
                PaperTrade.status == "CLOSED",
            )
            .order_by(
                func.coalesce(
                    PaperTrade.lot2_exit_time_utc,
                    PaperTrade.lot1_exit_time_utc,
                )
                .asc()
                .nullslast(),
                PaperTrade.id.asc(),
            )
        )
        remaining = list((await session.execute(closed_stmt)).scalars().all())
        running_losses = 0
        loss_streak = 0
        react_wins = 0
        state = CircuitState.INDIFFERENT
        for t in remaining:
            pnl = float(t.net_pnl or 0.0)
            if pnl < 0.0:
                running_losses += 1
            tier = resolve_risk_tier(
                empirical_accuracy_pct=rs_row.system_accuracy_pct,
                logged_losses_count=running_losses,
                min_losses_to_unlock=settings.risk.min_losses_to_unlock,
            )
            if pnl < 0.0:
                loss_streak += 1
                react_wins = 0
                state = _classify_streak(loss_streak, tier)
            elif pnl > 0.0:
                if state in (CircuitState.INDIFFERENT, CircuitState.ALERT):
                    loss_streak = 0
                    react_wins = 0
                    state = CircuitState.INDIFFERENT
                elif state == CircuitState.REACT:
                    react_wins += 1
                    if react_wins >= 2:
                        loss_streak = max(0, tier.alert_at)
                        react_wins = 0
                        state = CircuitState.ALERT
        final_tier = resolve_risk_tier(
            empirical_accuracy_pct=rs_row.system_accuracy_pct,
            logged_losses_count=running_losses,
            min_losses_to_unlock=settings.risk.min_losses_to_unlock,
        )
        rs_row.logged_losses_count = running_losses
        rs_row.current_loss_streak = loss_streak
        rs_row.react_consecutive_wins = react_wins
        rs_row.circuit_state = state.value
        rs_row.current_oas = final_tier.oas
        rs_row.current_obs_pct = final_tier.table_obs_pct
        rs_row.size_multiplier = (
            0.0
            if state == CircuitState.QUIT
            else (0.5 if state == CircuitState.REACT else 1.0)
        )
        rs_row.updated_at_utc = datetime.now(UTC)

    async def simulate_from_parquet_candles(
        self,
        *,
        exchange: str = "NSE",
        as_of_utc: datetime | None = None,
        empirical_accuracy_pct: float = 21.0,
        simulate_fno_rollover: bool = True,
        rollover_basis_pct: float = 0.0055,
        skip_rollover_within_days: int = 3,
        immediate_breakeven_on_lot1: bool = True,
    ) -> dict[str, Any]:
        """Idempotently replay closed Parquet candles across PENDING/OPEN paper trades."""
        ref_utc = (
            datetime.now(UTC)
            if as_of_utc is None
            else (
                as_of_utc.replace(tzinfo=UTC)
                if as_of_utc.tzinfo is None
                else as_of_utc.astimezone(UTC)
            )
        )
        trades_checked = 0
        triggered_count = 0
        lot1_hit_count = 0
        closed_count = 0
        expired_count = 0
        updates: list[dict[str, Any]] = []
        closed_events: list[tuple[str, str, float, str]] = []
        lot1_alerts: list[str] = []
        replay_daily_atr_cache: dict[tuple[str, str, str], tuple[str, float | None]] = {}

        async with write_session(self._session_factory) as session:
            stmt = (
                select(PaperTrade)
                .where(PaperTrade.status.in_(("PENDING", "OPEN", "PARTIAL")))
                .order_by(PaperTrade.id.asc())
            )
            trades = list((await session.execute(stmt)).scalars().all())

            for trade in trades:
                snap = _safe_load_json(trade.five_param_snapshot_json)
                eff_tick = float(snap.get("tick_size") or 0.05)
                try:
                    exec_tf = str(
                        snap.get("exec_tf")
                        or STYLE_MATRIX[StyleProfile(trade.style_profile)].exec_tf
                    )
                except ValueError:
                    exec_tf = "1D"

                df = await asyncio.to_thread(
                    read_candles, exchange, trade.segment, exec_tf, trade.symbol
                )
                if df.empty and exec_tf != "1D":
                    exec_tf = "1D"
                    df = await asyncio.to_thread(
                        read_candles, exchange, trade.segment, "1D", trade.symbol
                    )
                if df.empty:
                    continue

                trade_daily_df: pd.DataFrame | None = None
                if exec_tf != "1D":
                    trade_daily_df = await asyncio.to_thread(
                        read_candles, exchange, trade.segment, "1D", trade.symbol
                    )

                work = df.copy()
                work["bar_open_time"] = pd.to_datetime(work["bar_open_time"], utc=True)
                work["bar_close_time"] = pd.to_datetime(work["bar_close_time"], utc=True)
                if "is_closed" in work.columns:
                    work = work[work["is_closed"].astype(bool)]
                work = work[work["bar_close_time"] <= pd.Timestamp(ref_utc)]
                work = work.sort_values("bar_open_time").reset_index(drop=True)
                if work.empty:
                    continue

                trades_checked += 1
                cutoff_dt = _parse_sim_cutoff_utc(trade, snap)
                new_bars = (
                    work[work["bar_close_time"] > pd.Timestamp(cutoff_dt)]
                    if cutoff_dt is not None
                    else work
                )

                for idx in range(len(new_bars)):
                    if trade.status not in ("PENDING", "OPEN", "PARTIAL"):
                        break
                    row = new_bars.iloc[idx]
                    bar_open_dt = pd.Timestamp(row["bar_open_time"]).to_pydatetime()
                    bar_close_dt = pd.Timestamp(row["bar_close_time"]).to_pydatetime()
                    bar_o = float(row["open"])
                    bar_h = float(row["high"])
                    bar_lo = float(row["low"])
                    bar_c = float(row["close"])
                    slip = self._cost_engine.compute_slippage_per_unit(
                        price=bar_c,
                        tick_size=eff_tick,
                        segment=trade.segment,
                        trade_date=bar_close_dt.date(),
                        exchange=exchange,
                    )

                    if trade.status == "PENDING" and trade.entry_price is not None:
                        expired_upd = _maybe_expire_pending_trade(trade, bar_close_dt)
                        if expired_upd is not None:
                            expired_count += 1
                            snap["last_simulated_bar_utc"] = bar_close_dt.isoformat()
                            updates.append(
                                {
                                    "trade_id": trade.id,
                                    "symbol": trade.symbol,
                                    "event": "EXPIRED",
                                    "status": trade.status,
                                }
                            )
                            break

                        trig = float(trade.entry_price)
                        init_sl = (
                            float(trade.initial_sl) if trade.initial_sl is not None else None
                        )
                        # AUDIT6-02: Opening-bell SL breach invalidates before trigger check.
                        open_breached_sl = init_sl is not None and (
                            (trade.direction == "LONG" and bar_o <= init_sl)
                            or (trade.direction == "SHORT" and bar_o >= init_sl)
                        )
                        if open_breached_sl:
                            trade.status = "CANCELLED"
                            trade.lot1_status = "CANCELLED"
                            trade.lot2_status = "CANCELLED"
                            note = str(trade.capa_notes or "").strip()
                            trade.capa_notes = (
                                f"{note} | SETUP_INVALIDATED_SL"
                                if note
                                else "SETUP_INVALIDATED_SL"
                            )
                            expired_count += 1
                            snap["last_simulated_bar_utc"] = bar_close_dt.isoformat()
                            updates.append(
                                {
                                    "trade_id": trade.id,
                                    "symbol": trade.symbol,
                                    "event": "INVALIDATED_SL",
                                    "status": trade.status,
                                }
                            )
                            break

                        # Conservative SL-first invalidation if SL touched before stop trigger
                        triggered = _bar_hits_trigger(
                            trade.order_type, trig, bar_o, bar_h, bar_lo
                        )
                        sl_breached = init_sl is not None and _bar_hits_sl(
                            trade.direction, bar_o, bar_h, bar_lo, init_sl
                        )
                        if sl_breached and not triggered:
                            trade.status = "CANCELLED"
                            trade.lot1_status = "CANCELLED"
                            trade.lot2_status = "CANCELLED"
                            note = str(trade.capa_notes or "").strip()
                            trade.capa_notes = (
                                f"{note} | SETUP_INVALIDATED_SL"
                                if note
                                else "SETUP_INVALIDATED_SL"
                            )
                            expired_count += 1
                            snap["last_simulated_bar_utc"] = bar_close_dt.isoformat()
                            updates.append(
                                {
                                    "trade_id": trade.id,
                                    "symbol": trade.symbol,
                                    "event": "INVALIDATED_SL",
                                    "status": trade.status,
                                }
                            )
                            break

                        if triggered:
                            fill_px, reject = _evaluate_bar_trigger_fill(
                                order_type=trade.order_type,
                                trigger_price=trig,
                                bar_open=bar_o,
                                slippage=slip,
                                initial_sl=init_sl,
                            )
                            if reject == "GAP_CHASE_REJECTED":
                                trade.status = "CANCELLED"
                                trade.lot1_status = "CANCELLED"
                                trade.lot2_status = "CANCELLED"
                                note = str(trade.capa_notes or "").strip()
                                trade.capa_notes = (
                                    f"{note} | GAP_CHASE_REJECTED"
                                    if note
                                    else "GAP_CHASE_REJECTED"
                                )
                                expired_count += 1
                                snap["last_simulated_bar_utc"] = bar_close_dt.isoformat()
                                updates.append(
                                    {
                                        "trade_id": trade.id,
                                        "symbol": trade.symbol,
                                        "event": "GAP_CHASE_REJECTED",
                                        "status": trade.status,
                                    }
                                )
                                break
                            assert fill_px is not None
                            trade.status = "OPEN"
                            trade.entry_time_utc = bar_open_dt
                            trade.entry_price = round(fill_px, 4)
                            if trade.lot1_qty and trade.lot1_qty > 0:
                                trade.lot1_status = "OPEN"
                            trade.lot2_status = "OPEN"
                            triggered_count += 1
                            updates.append(
                                {
                                    "trade_id": trade.id,
                                    "symbol": trade.symbol,
                                    "event": "TRIGGERED",
                                    "status": "OPEN",
                                    "entry_price": trade.entry_price,
                                    "bar_close_utc": bar_close_dt.isoformat(),
                                }
                            )
                            # Same-bar conservative SL check on entry bar
                            if (
                                trade.current_sl is not None
                                and _bar_hits_sl(
                                    trade.direction,
                                    bar_o,
                                    bar_h,
                                    bar_lo,
                                    float(trade.current_sl),
                                )
                            ):
                                cur_sl = float(trade.current_sl)
                                stop_px = (
                                    round(cur_sl - slip, 4)
                                    if trade.direction == "LONG"
                                    else round(cur_sl + slip, 4)
                                )
                                trade.five_param_snapshot_json = json.dumps(snap)
                                self._close_trade_in_session(
                                    trade=trade,
                                    exit_price=stop_px,
                                    exit_time_utc=bar_close_dt,
                                    exchange=exchange,
                                    tick_size=eff_tick,
                                    is_gap_event=False,
                                )
                                closed_count += 1
                                closed_events.append(
                                    (
                                        trade.strategy_key,
                                        trade.style_profile,
                                        float(trade.net_pnl or 0.0),
                                        trade.symbol,
                                    )
                                )
                                snap["last_simulated_bar_utc"] = bar_close_dt.isoformat()
                                updates.append(
                                    {
                                        "trade_id": trade.id,
                                        "symbol": trade.symbol,
                                        "event": "CLOSED_SL",
                                        "status": "CLOSED",
                                        "net_pnl": trade.net_pnl,
                                    }
                                )
                                break
                            snap["last_simulated_bar_utc"] = bar_close_dt.isoformat()
                            continue

                        snap["last_simulated_bar_utc"] = bar_close_dt.isoformat()
                        continue

                    # OPEN / PARTIAL bar management
                    if (
                        simulate_fno_rollover
                        and trade.segment == "FNO"
                        and trade.entry_time_utc is not None
                    ):
                        bar_ist_d = bar_close_dt.astimezone(_IST).date()
                        exp_d = nse_monthly_expiry_date(bar_ist_d.year, bar_ist_d.month)
                        roll_d = nse_rollover_target_date(exp_d)
                        rolled_months = list(snap.get("rolled_months") or [])
                        ym = f"{bar_ist_d.year:04d}-{bar_ist_d.month:02d}"
                        entry_ist_d = (
                            trade.entry_time_utc.replace(tzinfo=UTC)
                            if trade.entry_time_utc.tzinfo is None
                            else trade.entry_time_utc.astimezone(UTC)
                        ).astimezone(_IST).date()
                        days_to_exp = (exp_d - entry_ist_d).days
                        near_expiry_open = (
                            skip_rollover_within_days > 0
                            and 0 <= days_to_exp <= skip_rollover_within_days
                        )
                        if (
                            bar_ist_d >= roll_d
                            and not near_expiry_open
                            and entry_ist_d <= roll_d
                            and ym not in rolled_months
                        ):
                            rem_qty = (
                                int(trade.lot2_qty or 0)
                                if trade.lot1_status in ("CLOSED", "MILESTONE_HIT")
                                else int(trade.total_qty or 0)
                            )
                            if rem_qty > 0:
                                lot_sz = int(snap.get("lot_size") or 1)
                                r_chg, r_slip = self._cost_engine.compute_rollover_cost(
                                    direction=trade.direction,
                                    price=bar_c,
                                    quantity=rem_qty,
                                    trade_date=bar_ist_d,
                                    lot_size=lot_sz,
                                    tick_size=eff_tick,
                                    exchange=exchange,
                                    basis_pct=rollover_basis_pct,
                                )
                                snap["rollover_count"] = int(snap.get("rollover_count") or 0) + 1
                                snap["rollover_charges"] = round(
                                    float(snap.get("rollover_charges") or 0.0) + r_chg, 2
                                )
                                snap["rollover_slippage"] = round(
                                    float(snap.get("rollover_slippage") or 0.0) + r_slip, 2
                                )
                                rolled_months.append(ym)
                                snap["rolled_months"] = rolled_months

                    # Conservative SL-first check
                    if trade.current_sl is not None and _bar_hits_sl(
                        trade.direction, bar_o, bar_h, bar_lo, float(trade.current_sl)
                    ):
                        sl_val = float(trade.current_sl)
                        is_gap_through = (
                            (bar_o < sl_val) if trade.direction == "LONG" else (bar_o > sl_val)
                        )
                        stop_px = _sl_fill_price(
                            trade.direction, sl_val, bar_o, slip
                        )
                        trade.five_param_snapshot_json = json.dumps(snap)
                        self._close_trade_in_session(
                            trade=trade,
                            exit_price=stop_px,
                            exit_time_utc=bar_close_dt,
                            exchange=exchange,
                            tick_size=eff_tick,
                            is_gap_event=is_gap_through,
                        )
                        closed_count += 1
                        closed_events.append(
                            (
                                trade.strategy_key,
                                trade.style_profile,
                                float(trade.net_pnl or 0.0),
                                trade.symbol,
                            )
                        )
                        snap["last_simulated_bar_utc"] = bar_close_dt.isoformat()
                        updates.append(
                            {
                                "trade_id": trade.id,
                                "symbol": trade.symbol,
                                "event": "CLOSED_SL",
                                "status": "CLOSED",
                                "net_pnl": trade.net_pnl,
                                "bar_close_utc": bar_close_dt.isoformat(),
                            }
                        )
                        break

                    # Lot 1 Target check
                    lot1_target = snap.get("lot1_target")
                    if (
                        lot1_target is not None
                        and trade.lot1_status not in ("CLOSED", "MILESTONE_HIT")
                        and _bar_hits_target(trade.direction, bar_h, bar_lo, float(lot1_target))
                    ):
                        if (trade.lot1_qty or 0) > 0:
                            l1_fill = (
                                round(float(lot1_target) - slip, 4)
                                if trade.direction == "LONG"
                                else round(float(lot1_target) + slip, 4)
                            )
                            trade.lot1_status = "CLOSED"
                            trade.lot1_exit_price = l1_fill
                            trade.lot1_exit_time_utc = bar_close_dt
                        else:
                            trade.lot1_status = "MILESTONE_HIT"
                            trade.lot1_exit_price = None
                            trade.lot1_exit_time_utc = bar_close_dt
                        lot1_hit_count += 1
                        lot1_alerts.append(trade.symbol)
                        updates.append(
                            {
                                "trade_id": trade.id,
                                "symbol": trade.symbol,
                                "event": "LOT1_HIT",
                                "status": trade.status,
                                "bar_close_utc": bar_close_dt.isoformat(),
                            }
                        )

                    if trade.lot1_status in ("CLOSED", "MILESTONE_HIT"):
                        self._maybe_ratchet_lot2_sl(
                            trade=trade,
                            exchange=exchange,
                            daily_atr_cache=replay_daily_atr_cache,
                            exec_sig_cache=None,
                            as_of_utc=bar_close_dt,
                            exec_df=work,
                            exec_tf_override=exec_tf,
                            daily_df=trade_daily_df,
                            immediate_breakeven_on_lot1=immediate_breakeven_on_lot1,
                        )
                    snap["last_simulated_bar_utc"] = bar_close_dt.isoformat()

                # Compute live unrealized MTM for still-OPEN trades from newest candle
                if trade.status in ("OPEN", "PARTIAL") and trade.entry_price is not None:
                    last_row = work.iloc[-1]
                    last_c = float(last_row["close"])
                    last_close_dt = pd.Timestamp(last_row["bar_close_time"]).to_pydatetime()
                    sign = 1.0 if trade.direction == "LONG" else -1.0
                    l1_qty = int(trade.lot1_qty or 0)
                    l2_qty = int(trade.lot2_qty or int(trade.total_qty or 0))
                    qty = int(trade.total_qty or 0)
                    if (
                        trade.lot1_status == "CLOSED"
                        and trade.lot1_exit_price is not None
                        and l1_qty > 0
                    ):
                        raw_mtm = (
                            (float(trade.lot1_exit_price) - float(trade.entry_price))
                            * l1_qty
                            * sign
                            + (last_c - float(trade.entry_price)) * l2_qty * sign
                        )
                    else:
                        raw_mtm = (last_c - float(trade.entry_price)) * qty * sign
                    r_chg_val = float(snap.get("rollover_charges") or 0.0)
                    r_slip_val = float(snap.get("rollover_slippage") or 0.0)
                    snap["mtm_price"] = round(last_c, 2)
                    snap["mtm_bar_close_utc"] = last_close_dt.isoformat()
                    snap["mtm_unrealized_pnl"] = round(raw_mtm - r_chg_val - r_slip_val, 2)

                trade.five_param_snapshot_json = json.dumps(snap)

        for sym in lot1_alerts:
            await self._alerts.notify(
                event_type=AlertEventType.LOT1_TARGET_HIT,
                title=f"Lot 1 Target Hit (EOD Sim): {sym}",
                message=f"Simulated Lot 1 exit for {sym}; Lot 2 trail evaluated.",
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

        return {
            "trades_checked": trades_checked,
            "triggered_count": triggered_count,
            "lot1_hit_count": lot1_hit_count,
            "closed_count": closed_count,
            "expired_count": expired_count,
            "updates": updates,
        }

    @staticmethod
    def _maybe_ratchet_lot2_sl(
        *,
        trade: PaperTrade,
        exchange: str,
        daily_atr_cache: dict[tuple[str, str, str], tuple[str, float | None]] | None = None,
        exec_sig_cache: dict[tuple[int | None, str, str, str, str], tuple[int, int]] | None = None,
        as_of_utc: datetime | None = None,
        exec_df: pd.DataFrame | None = None,
        exec_tf_override: str | None = None,
        daily_df: pd.DataFrame | None = None,
        immediate_breakeven_on_lot1: bool = True,
    ) -> bool:
        """Ratchet & continuously trail Lot 2 SL via shared runner_trail.py (P1-2, RISK-006)."""
        if (
            trade.lot1_status not in ("CLOSED", "MILESTONE_HIT")
            or (trade.lot2_qty or 0) <= 0
            or trade.entry_price is None
            or trade.current_sl is None
        ):
            return False

        snap = _safe_load_json(trade.five_param_snapshot_json)
        eff_tick = float(snap.get("tick_size") or 0.05)
        if exec_tf_override is not None:
            exec_tf = exec_tf_override
        else:
            try:
                exec_tf = str(
                    snap.get("exec_tf") or STYLE_MATRIX[StyleProfile(trade.style_profile)].exec_tf
                )
            except ValueError:
                exec_tf = "1H"

        # AUDIT6-01 / AUDIT7-01: Reuse preloaded exec_df and bypass sig caches during replay.
        exec_sig_key_inst = (trade.id, exchange, trade.segment, exec_tf, trade.symbol)
        exec_sig_key_glob = (
            str(settings.storage.data_dir),
            trade.id,
            exchange,
            trade.segment,
            exec_tf,
            trade.symbol,
        )
        file_sig: tuple[int, int] | None = None
        if exec_df is not None:
            df = exec_df
        else:
            if as_of_utc is None:
                exec_path = parquet_path(exchange, trade.segment, exec_tf, trade.symbol)
                try:
                    st = exec_path.stat()
                    file_sig = (int(st.st_mtime_ns), int(st.st_size))
                except OSError:
                    return False
                prev_sig = (
                    exec_sig_cache.get(exec_sig_key_inst)
                    if exec_sig_cache is not None
                    else _lru_cache_get(_EXEC_PARQUET_SIG_CACHE, exec_sig_key_glob)
                )
                if prev_sig is not None and prev_sig == file_sig:
                    return False

            df = read_candles(exchange, trade.segment, exec_tf, trade.symbol)
            if as_of_utc is None and file_sig is not None:
                if exec_sig_cache is not None:
                    exec_sig_cache[exec_sig_key_inst] = file_sig
                else:
                    _lru_cache_set(_EXEC_PARQUET_SIG_CACHE, exec_sig_key_glob, file_sig)
        if df.empty:
            return False
        closed = (
            df[df["is_closed"].astype(bool)]
            if "is_closed" in df.columns
            else df
        )
        as_of_ts: pd.Timestamp | None = None
        if as_of_utc is not None:
            as_of_ts = pd.Timestamp(as_of_utc)
            if as_of_ts.tzinfo is None:
                as_of_ts = as_of_ts.tz_localize("UTC")
            else:
                as_of_ts = as_of_ts.tz_convert("UTC")
            if "bar_close_time" in closed.columns:
                c_closes = pd.to_datetime(closed["bar_close_time"], utc=True)
                closed = closed[c_closes <= as_of_ts]
        if closed.empty:
            return False

        exec_atr5: float | None = None
        if len(closed) >= 5:
            atr_s = atr(closed, period=5)
            last_atr = float(atr_s.iloc[-1]) if not atr_s.empty else float("nan")
            if last_atr > 0 and last_atr == last_atr:
                exec_atr5 = last_atr

        daily_atr5_floor: float | None = None
        daily_closed_as_of: pd.DataFrame | None = None
        runner_mode = str(snap.get("runner_trail_mode") or "atr_pivot")
        if runner_mode not in ("atr_pivot", "daily_swing_low"):
            runner_mode = "atr_pivot"
        if exec_tf != "1D" or runner_mode == "daily_swing_low":
            eff_as_of_ts = (
                as_of_ts
                if as_of_ts is not None
                else (
                    pd.to_datetime(closed["bar_close_time"], utc=True).max()
                    if "bar_close_time" in closed.columns
                    else None
                )
            )
            as_of_day = (
                eff_as_of_ts.date().isoformat()
                if eff_as_of_ts is not None
                else datetime.now(UTC).date().isoformat()
            )
            inst_key = (exchange, trade.segment, trade.symbol)
            glob_key = (str(settings.storage.data_dir), exchange, trade.segment, trade.symbol)
            if daily_atr_cache is not None:
                cached = daily_atr_cache.get(inst_key)
            elif as_of_utc is None:
                cached = _lru_cache_get(_DAILY_ATR5_CACHE, glob_key)
            else:
                cached = None
            need_daily_df = runner_mode == "daily_swing_low"
            if cached is not None and cached[0] == as_of_day and not need_daily_df:
                daily_atr5_floor = cached[1]
            else:
                loaded_daily_df = (
                    daily_df
                    if daily_df is not None
                    else (
                        closed
                        if exec_tf == "1D"
                        else read_candles(exchange, trade.segment, "1D", trade.symbol)
                    )
                )
                if not loaded_daily_df.empty:
                    d_closed = (
                        loaded_daily_df[loaded_daily_df["is_closed"].astype(bool)]
                        if "is_closed" in loaded_daily_df.columns
                        else loaded_daily_df
                    )
                    if eff_as_of_ts is not None and "bar_close_time" in d_closed.columns:
                        d_closes = pd.to_datetime(d_closed["bar_close_time"], utc=True)
                        d_closed = d_closed[d_closes <= eff_as_of_ts]
                    if not d_closed.empty:
                        daily_closed_as_of = d_closed
                    if len(d_closed) >= 5:
                        d_atr_s = atr(d_closed, period=5)
                        d_last = (
                            float(d_atr_s.iloc[-1]) if not d_atr_s.empty else float("nan")
                        )
                        if d_last > 0 and d_last == d_last:
                            daily_atr5_floor = d_last
                if daily_atr_cache is not None:
                    daily_atr_cache[inst_key] = (as_of_day, daily_atr5_floor)
                elif as_of_utc is None:
                    _lru_cache_set(_DAILY_ATR5_CACHE, glob_key, (as_of_day, daily_atr5_floor))

        if trade.lot1_exit_time_utc is not None and "bar_close_time" in closed.columns:
            lot1_ts = pd.Timestamp(trade.lot1_exit_time_utc)
            if lot1_ts.tzinfo is None:
                lot1_ts = lot1_ts.tz_localize("UTC")
            else:
                lot1_ts = lot1_ts.tz_convert("UTC")
            bar_closes = pd.to_datetime(closed["bar_close_time"], utc=True)
            closed = closed[bar_closes >= lot1_ts]

        be_armed = (
            float(trade.current_sl) >= float(trade.entry_price)
            if trade.direction == "LONG"
            else float(trade.current_sl) <= float(trade.entry_price)
        )
        trail = compute_runner_trail_stop(
            direction=trade.direction,
            entry_price=float(trade.entry_price),
            current_sl=float(trade.current_sl),
            lot1_exited=True,
            bars_since_lot1=closed,
            exec_tf=exec_tf,
            exec_atr5=exec_atr5,
            daily_atr5_floor=daily_atr5_floor,
            breakeven_already_armed=be_armed,
            tick_size=eff_tick,
            immediate_breakeven_on_lot1=immediate_breakeven_on_lot1,
            runner_trail_mode=runner_mode,  # type: ignore[arg-type]
            daily_closed=daily_closed_as_of,
        )
        if trail.should_ratchet:
            trade.current_sl = round(trail.new_sl, 4)
            return True
        return False

    @staticmethod
    def _evaluate_trigger_fill(
        *,
        order_type: str,
        trigger_price: float,
        ltp: float,
        slippage: float,
        initial_sl: float | None = None,
        max_gap_r: float = 0.5,
    ) -> tuple[float | None, str | None]:
        # AUDIT2-06: Distinguish GAP_CHASE_REJECTED from non-triggered ticks.
        risk = abs(trigger_price - initial_sl) if initial_sl is not None else 0.0
        if order_type == "BUY_STOP" and ltp >= trigger_price:
            if risk > 0.0 and (ltp - trigger_price) > max_gap_r * risk:
                return None, "GAP_CHASE_REJECTED"
            return max(trigger_price, ltp) + slippage, None
        if order_type == "SELL_STOP" and ltp <= trigger_price:
            if risk > 0.0 and (trigger_price - ltp) > max_gap_r * risk:
                return None, "GAP_CHASE_REJECTED"
            return min(trigger_price, ltp) - slippage, None
        if order_type == "BUY_LIMIT" and ltp <= trigger_price:
            return min(trigger_price, ltp), None
        if order_type == "SELL_LIMIT" and ltp >= trigger_price:
            return max(trigger_price, ltp), None
        return None, None

    @staticmethod
    def _check_trigger_fill(
        *,
        order_type: str,
        trigger_price: float,
        ltp: float,
        slippage: float,
        initial_sl: float | None = None,
        max_gap_r: float = 0.5,
    ) -> float | None:
        fill_px, _ = PaperTradingSimulator._evaluate_trigger_fill(
            order_type=order_type,
            trigger_price=trigger_price,
            ltp=ltp,
            slippage=slippage,
            initial_sl=initial_sl,
            max_gap_r=max_gap_r,
        )
        return fill_px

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
        snap = _safe_load_json(trade.five_param_snapshot_json)
        roll_charges = float(snap.get("rollover_charges") or 0.0)
        roll_slip = float(snap.get("rollover_slippage") or 0.0)
        gross_rounded = round(gross - roll_slip, 2)
        total_charges = round(costs.total_charges + roll_charges, 2)
        net_pnl = round(gross_rounded - total_charges, 2)
        planned_r = float(trade.planned_r_rupees or 0.0)
        realized_r = (net_pnl / planned_r) if planned_r > 0 else 0.0

        trade.gross_pnl = gross_rounded
        trade.total_charges = total_charges
        trade.net_pnl = net_pnl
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


def _bar_hits_sl(
    direction: str, bar_open: float, bar_high: float, bar_low: float, sl: float
) -> bool:
    return (
        (bar_low <= sl or bar_open <= sl)
        if direction == "LONG"
        else (bar_high >= sl or bar_open >= sl)
    )


def _bar_hits_target(direction: str, bar_high: float, bar_low: float, target: float) -> bool:
    return (bar_high >= target) if direction == "LONG" else (bar_low <= target)


def _bar_hits_trigger(
    order_type: str, trigger: float, bar_open: float, bar_high: float, bar_low: float
) -> bool:
    if order_type == "BUY_STOP":
        return bar_high >= trigger or bar_open >= trigger
    if order_type == "SELL_STOP":
        return bar_low <= trigger or bar_open <= trigger
    if order_type == "BUY_LIMIT":
        return bar_low <= trigger
    if order_type == "SELL_LIMIT":
        return bar_high >= trigger
    return False


def _evaluate_bar_trigger_fill(
    *,
    order_type: str,
    trigger_price: float,
    bar_open: float,
    slippage: float,
    initial_sl: float | None,
    max_gap_r: float = 0.5,
) -> tuple[float | None, str | None]:
    risk = abs(trigger_price - initial_sl) if initial_sl is not None else 0.0
    if order_type == "BUY_STOP":
        if risk > 0.0 and (bar_open - trigger_price) > max_gap_r * risk:
            return None, "GAP_CHASE_REJECTED"
        return max(trigger_price, bar_open) + slippage, None
    if order_type == "SELL_STOP":
        if risk > 0.0 and (trigger_price - bar_open) > max_gap_r * risk:
            return None, "GAP_CHASE_REJECTED"
        return min(trigger_price, bar_open) - slippage, None
    return trigger_price, None


def _sl_fill_price(direction: str, sl: float, bar_open: float, slippage: float) -> float:
    if direction == "LONG":
        return round(min(sl, bar_open) - slippage, 4)
    return round(max(sl, bar_open) + slippage, 4)


def _parse_sim_cutoff_utc(trade: PaperTrade, snap: dict[str, Any]) -> datetime | None:
    for raw in (
        snap.get("last_simulated_bar_utc"),
        snap.get("staged_at_utc"),
    ):
        if raw:
            try:
                dt = datetime.fromisoformat(str(raw))
                return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
            except ValueError:
                continue
    if trade.entry_time_utc is not None:
        return (
            trade.entry_time_utc.replace(tzinfo=UTC)
            if trade.entry_time_utc.tzinfo is None
            else trade.entry_time_utc.astimezone(UTC)
        )
    return None


def _maybe_expire_pending_trade(
    trade: PaperTrade, ref_utc: datetime
) -> PaperTradeUpdate | None:
    """Cancel a PENDING trade if snapshot expires_at_utc <= ref_utc; else return None."""
    snap = _safe_load_json(trade.five_param_snapshot_json)
    expires_iso = snap.get("expires_at_utc")
    if not expires_iso:
        return None
    try:
        exp_dt = datetime.fromisoformat(str(expires_iso))
    except ValueError:
        return None
    if exp_dt.tzinfo is None:
        exp_dt = exp_dt.replace(tzinfo=UTC)
    if ref_utc < exp_dt:
        return None
    trade.status = "CANCELLED"
    trade.lot1_status = "CANCELLED"
    trade.lot2_status = "CANCELLED"
    note = str(trade.capa_notes or "").strip()
    trade.capa_notes = f"{note} | TTL_EXPIRED" if note else "TTL_EXPIRED"
    return PaperTradeUpdate(
        trade_id=trade.id,
        symbol=trade.symbol,
        status="CANCELLED",
        fill_badge=SIMULATED_FILLS_BADGE,
        entry_price=trade.entry_price,
        net_pnl=None,
        realized_r=None,
        behavior_penalty=0,
        warning="TTL_EXPIRED",
    )


def _resolve_order_expiry_utc(
    *,
    expires_at_utc: datetime | None,
    ttl_minutes: int | None,
    style_profile: str,
    now_utc: datetime | None = None,
) -> datetime | None:
    """Resolve pending order TTL: explicit timestamp > ttl_minutes > 15:30 IST intraday / GTC."""
    if expires_at_utc is not None:
        return (
            expires_at_utc.replace(tzinfo=UTC)
            if expires_at_utc.tzinfo is None
            else expires_at_utc.astimezone(UTC)
        )
    ref_utc = now_utc or datetime.now(UTC)
    if ttl_minutes is not None:
        if ttl_minutes <= 0:
            raise ValueError("ttl_minutes must be positive.")
        return ref_utc + timedelta(minutes=int(ttl_minutes))
    if style_profile.lower() in _INTRADAY_STYLES:
        now_ist = ref_utc.astimezone(_IST)
        close_ist = now_ist.replace(hour=15, minute=30, second=0, microsecond=0)
        if now_ist >= close_ist or now_ist.weekday() >= 5:
            nxt_d = next_nse_weekday(now_ist.date())
            close_ist = datetime(nxt_d.year, nxt_d.month, nxt_d.day, 15, 30, tzinfo=_IST)
        return close_ist.astimezone(UTC)
    return None


def _safe_load_json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
        return loaded if isinstance(loaded, dict) else {}
    except json.JSONDecodeError:
        return {}
