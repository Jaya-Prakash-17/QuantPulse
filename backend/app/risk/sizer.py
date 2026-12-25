"""Position sizer, 2-lot split calculator, and Breakeven-Trailed Stop helper.

Implements RISK-003, RISK-005, RISK-006, DEC-02, and DEC-04.
Single Responsibility: Pure mathematical sizing and stop-ratcheting functions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd

from backend.app.risk.nse_margin import (
    CASH_DELIVERY_CNC_PCT,
    CASH_SEBI_UPFRONT_FLOOR_PCT,
    INDEX_ELM_PCT,
    INDEX_SPAN_FLOOR_PCT,
    STOCK_OFFLINE_BASELINE_FNO_PCT,
    is_index_underlying,
)


@dataclass(frozen=True, slots=True)
class PositionSizeResult:
    """Output of Cash or Futures position sizing (RISK-003, RISK-005)."""

    approved: bool
    rejection_reason: str | None
    total_qty: int
    lot1_qty: int
    lot2_qty: int
    lots_count: int
    split_mode: str  # TWO_LOT_SPLIT | SINGLE_LOT_FALLBACK | REJECTED
    warning: str | None
    planned_r_rupees: float
    effective_r_rupees: float
    notional_value: float
    margin_required: float = 0.0
    margin_pct: float = 100.0
    cash_upfront_pct: float = 20.0
    one_lot_margin: float = 0.0
    one_lot_risk: float = 0.0
    sl_risk_rupees: float = 0.0
    margin_affordable: bool = True
    margin_source: str = "NSE_SEBI_DEFAULT"


@dataclass(frozen=True, slots=True)
class BreakevenTrailResult:
    """Output of Lot 2 Breakeven-Trailed Stop evaluation (RISK-006).

    Note: Never labeled 'zero risk' or 'risk-free' because overnight gaps,
    slippage, and statutory charges still carry residual risk.
    """

    should_ratchet: bool
    new_sl: float
    stop_label: str  # "Breakeven-Trailed Stop" when ratcheted else "Initial Stop"
    residual_risk_disclosure: str


def calculate_position_size(
    *,
    segment: str,
    total_capital: float,
    one_r_rupees: float,
    size_multiplier: float,
    entry_price: float,
    stop_loss: float,
    lot_size: int = 1,
    max_futures_lots: int | None = None,
    max_notional_pct: float = 20.0,
    open_positions_count: int = 0,
    max_concurrent_positions: int = 5,
    circuit_state: str = "INDIFFERENT",
    symbol: str | None = None,
    fno_margin_pct: float | None = None,
    cash_upfront_margin_pct: float = CASH_SEBI_UPFRONT_FLOOR_PCT,
    margin_source: str = "NSE_SEBI_DEFAULT",
) -> PositionSizeResult:
    """Compute Cash or Futures quantity + NSE Clearing margin & 2-lot split."""
    resolved_cash_upfront_pct = round(
        max(CASH_SEBI_UPFRONT_FLOOR_PCT, float(cash_upfront_margin_pct)), 2
    )
    resolved_fno_margin_pct = round(
        float(fno_margin_pct)
        if fno_margin_pct is not None
        else (
            round(INDEX_SPAN_FLOOR_PCT + INDEX_ELM_PCT, 2)
            if is_index_underlying(symbol)
            else STOCK_OFFLINE_BASELINE_FNO_PCT
        ),
        2,
    )
    active_margin_pct = (
        resolved_fno_margin_pct if segment == "FNO" else CASH_DELIVERY_CNC_PCT
    )

    if circuit_state == "QUIT" or size_multiplier <= 0.0:
        return PositionSizeResult(
            approved=False,
            rejection_reason="CIRCUIT_BREAKER_QUIT_LOCK",
            total_qty=0,
            lot1_qty=0,
            lot2_qty=0,
            lots_count=0,
            split_mode="REJECTED",
            warning="QUIT state hard-lock active (0.0R). CAPA unlock required.",
            planned_r_rupees=one_r_rupees,
            effective_r_rupees=0.0,
            notional_value=0.0,
            margin_required=0.0,
            margin_pct=active_margin_pct,
            cash_upfront_pct=resolved_cash_upfront_pct,
            margin_source=margin_source,
        )

    if open_positions_count >= max_concurrent_positions:
        return PositionSizeResult(
            approved=False,
            rejection_reason="MAX_CONCURRENT_POSITIONS_REACHED",
            total_qty=0,
            lot1_qty=0,
            lot2_qty=0,
            lots_count=0,
            split_mode="REJECTED",
            warning=(
                f"Open positions ({open_positions_count}) reached cap "
                f"({max_concurrent_positions})."
            ),
            planned_r_rupees=one_r_rupees,
            effective_r_rupees=0.0,
            notional_value=0.0,
            margin_required=0.0,
            margin_pct=active_margin_pct,
            cash_upfront_pct=resolved_cash_upfront_pct,
            margin_source=margin_source,
        )

    per_unit_risk = abs(entry_price - stop_loss)
    if entry_price <= 0 or per_unit_risk <= 0 or total_capital <= 0 or one_r_rupees <= 0:
        return PositionSizeResult(
            approved=False,
            rejection_reason="INVALID_PRICE_OR_CAPITAL",
            total_qty=0,
            lot1_qty=0,
            lot2_qty=0,
            lots_count=0,
            split_mode="REJECTED",
            warning=None,
            planned_r_rupees=0.0,
            effective_r_rupees=0.0,
            notional_value=0.0,
            margin_required=0.0,
            margin_pct=active_margin_pct,
            cash_upfront_pct=resolved_cash_upfront_pct,
            margin_source=margin_source,
        )

    effective_r = one_r_rupees * size_multiplier

    if segment == "CASH":
        raw_qty = math.floor(effective_r / per_unit_risk)
        max_notional_rupees = total_capital * (max_notional_pct / 100.0)
        notional_capped_qty = math.floor(max_notional_rupees / entry_price)
        cash_full_qty = math.floor(total_capital / entry_price)
        qty = min(raw_qty, notional_capped_qty, cash_full_qty)
        one_share_margin = round(entry_price, 2)
        one_share_risk = round(per_unit_risk, 2)
        if qty <= 0:
            return PositionSizeResult(
                approved=False,
                rejection_reason="OVERSIZED_FOR_CAPITAL_OR_NOTIONAL",
                total_qty=0,
                lot1_qty=0,
                lot2_qty=0,
                lots_count=0,
                split_mode="REJECTED",
                warning=(
                    "1R risk budget or Cash notional cap yields 0 shares at this stop distance."
                ),
                planned_r_rupees=one_r_rupees,
                effective_r_rupees=effective_r,
                notional_value=0.0,
                margin_required=0.0,
                margin_pct=CASH_DELIVERY_CNC_PCT,
                cash_upfront_pct=resolved_cash_upfront_pct,
                one_lot_margin=one_share_margin,
                one_lot_risk=one_share_risk,
                sl_risk_rupees=0.0,
                margin_affordable=one_share_margin <= total_capital,
                margin_source=margin_source,
            )

        if qty >= 2:
            lot1 = qty // 2
            lot2 = qty - lot1
            split_mode = "TWO_LOT_SPLIT"
            warning = None
        else:
            lot1 = 0
            lot2 = 1
            split_mode = "SINGLE_LOT_FALLBACK"
            warning = "Odd/1-share fallback: skips Lot 1 partial split and trails directly."

        notional = round(qty * entry_price, 2)
        return PositionSizeResult(
            approved=True,
            rejection_reason=None,
            total_qty=qty,
            lot1_qty=lot1,
            lot2_qty=lot2,
            lots_count=qty,
            split_mode=split_mode,
            warning=warning,
            planned_r_rupees=effective_r,
            effective_r_rupees=effective_r,
            notional_value=notional,
            margin_required=notional,
            margin_pct=CASH_DELIVERY_CNC_PCT,
            cash_upfront_pct=resolved_cash_upfront_pct,
            one_lot_margin=one_share_margin,
            one_lot_risk=one_share_risk,
            sl_risk_rupees=round(qty * per_unit_risk, 2),
            margin_affordable=True,
            margin_source=margin_source,
        )

    if segment == "FNO":
        if lot_size <= 0:
            raise ValueError("Futures lot_size must be positive")
        per_lot_notional = entry_price * lot_size
        per_lot_margin = round(per_lot_notional * (resolved_fno_margin_pct / 100.0), 2)
        per_lot_risk = round(per_unit_risk * lot_size, 2)
        max_lots_by_margin = (
            math.floor(total_capital / per_lot_margin) if per_lot_margin > 0 else 0
        )
        max_lots_by_risk = math.floor(effective_r / per_lot_risk)

        if max_lots_by_margin <= 0:
            return PositionSizeResult(
                approved=False,
                rejection_reason="INSUFFICIENT_MARGIN_FOR_1_LOT",
                total_qty=0,
                lot1_qty=0,
                lot2_qty=0,
                lots_count=0,
                split_mode="REJECTED",
                warning=(
                    f"NSE F&O Margin for 1 lot (~₹{per_lot_margin:,.0f} @ "
                    f"{resolved_fno_margin_pct:.2f}% {margin_source}) exceeds "
                    f"Account Capital (₹{total_capital:,.0f}). Trade CASH shares instead."
                ),
                planned_r_rupees=one_r_rupees,
                effective_r_rupees=effective_r,
                notional_value=0.0,
                margin_required=per_lot_margin,
                margin_pct=resolved_fno_margin_pct,
                cash_upfront_pct=resolved_cash_upfront_pct,
                one_lot_margin=per_lot_margin,
                one_lot_risk=per_lot_risk,
                sl_risk_rupees=per_lot_risk,
                margin_affordable=False,
                margin_source=margin_source,
            )

        if max_lots_by_risk <= 0:
            return PositionSizeResult(
                approved=False,
                rejection_reason="OVERSIZED_FOR_ACCOUNT_CAPITAL",
                total_qty=0,
                lot1_qty=0,
                lot2_qty=0,
                lots_count=0,
                split_mode="REJECTED",
                warning=(
                    f"NSE Margin is affordable (~₹{per_lot_margin:,.0f} @ "
                    f"{resolved_fno_margin_pct:.2f}% <= ₹{total_capital:,.0f}), "
                    f"but 1-lot SL risk (₹{per_lot_risk:,.0f}) exceeds your 1R risk cap "
                    f"(₹{effective_r:,.0f}). Switch to Dedicated Risk mode or trade CASH "
                    "for exact 1R shares."
                ),
                planned_r_rupees=one_r_rupees,
                effective_r_rupees=effective_r,
                notional_value=0.0,
                margin_required=per_lot_margin,
                margin_pct=resolved_fno_margin_pct,
                cash_upfront_pct=resolved_cash_upfront_pct,
                one_lot_margin=per_lot_margin,
                one_lot_risk=per_lot_risk,
                sl_risk_rupees=per_lot_risk,
                margin_affordable=True,
                margin_source=margin_source,
            )

        if max_futures_lots is not None:
            lots = min(max_futures_lots, max_lots_by_risk, max_lots_by_margin)
            margin_capped = max_lots_by_margin < min(max_futures_lots, max_lots_by_risk)
        else:
            max_notional_rupees = total_capital * (max_notional_pct / 100.0)
            max_lots_by_notional = (
                max(1, math.floor(max_notional_rupees / per_lot_notional))
                if per_lot_notional > 0
                else 1
            )
            lots = min(max_lots_by_risk, max_lots_by_margin, max_lots_by_notional)
            margin_capped = (
                max_lots_by_margin < max_lots_by_risk
                and max_lots_by_margin <= max_lots_by_notional
            )
        total_qty = lots * lot_size
        if lots >= 2:
            lot1_lots = lots // 2
            lot1 = lot1_lots * lot_size
            lot2 = total_qty - lot1
            split_mode = "TWO_LOT_SPLIT"
            warning = None
        else:
            lot1 = 0
            lot2 = total_qty
            split_mode = "SINGLE_LOT_FALLBACK"
            if margin_capped:
                warning = (
                    f"Capped at 1 lot by NSE Margin (~₹{per_lot_margin:,.0f} @ "
                    f"{resolved_fno_margin_pct:.2f}%): 2 lots would exceed capital."
                )
            else:
                warning = (
                    "Single-lot fallback (DEC-04): risk budget supports 1 F&O lot; "
                    "Lot 1 partial stabilizer skipped."
                )

        notional = round(total_qty * entry_price, 2)
        total_margin = round(notional * (resolved_fno_margin_pct / 100.0), 2)
        return PositionSizeResult(
            approved=True,
            rejection_reason=None,
            total_qty=total_qty,
            lot1_qty=lot1,
            lot2_qty=lot2,
            lots_count=lots,
            split_mode=split_mode,
            warning=warning,
            planned_r_rupees=effective_r,
            effective_r_rupees=effective_r,
            notional_value=notional,
            margin_required=total_margin,
            margin_pct=resolved_fno_margin_pct,
            cash_upfront_pct=resolved_cash_upfront_pct,
            one_lot_margin=per_lot_margin,
            one_lot_risk=per_lot_risk,
            sl_risk_rupees=round(total_qty * per_unit_risk, 2),
            margin_affordable=True,
            margin_source=margin_source,
        )

    raise ValueError(f"Unsupported segment for V1 sizing: {segment!r}")


def evaluate_breakeven_trailed_stop(
    *,
    direction: str,
    entry_price: float,
    current_sl: float,
    lot1_exited: bool,
    recent_closed_bars: pd.DataFrame,
    min_base_bars: int = 5,
    max_base_bars: int = 20,
    atr5_value: float | None = None,
) -> BreakevenTrailResult:
    """Ratchet Lot 2 SL to entry once Lot 1 exits and a 5-20 bar base forms (RISK-006).

    When ``atr5_value`` is supplied, also trails Lot 2 beyond the pivotal base
    swing extreme using ``Pivotal_Low - 1.0 * ATR(5)`` (mirrored for Shorts).
    """
    disclosure = (
        "Residual loss risk remains from overnight gaps, slippage, and statutory charges."
    )
    if not lot1_exited or len(recent_closed_bars) < min_base_bars:
        return BreakevenTrailResult(
            should_ratchet=False,
            new_sl=current_sl,
            stop_label="Initial Stop",
            residual_risk_disclosure=disclosure,
        )

    window = recent_closed_bars.tail(max_base_bars)
    if direction == "LONG":
        already_at_or_above = current_sl >= entry_price
        pivotal_low = float(window["low"].min())
        base_holds_entry = pivotal_low >= entry_price or (
            float(window["close"].iloc[-1]) > entry_price
        )
        atr_trail = (
            pivotal_low - float(atr5_value)
            if atr5_value is not None and atr5_value > 0
            else entry_price
        )
        candidate = max(current_sl, entry_price, atr_trail)
        if base_holds_entry and candidate > current_sl:
            return BreakevenTrailResult(
                should_ratchet=True,
                new_sl=candidate,
                stop_label="Breakeven-Trailed Stop",
                residual_risk_disclosure=disclosure,
            )
        return BreakevenTrailResult(
            should_ratchet=False,
            new_sl=current_sl,
            stop_label=(
                "Breakeven-Trailed Stop" if already_at_or_above else "Initial Stop"
            ),
            residual_risk_disclosure=disclosure,
        )

    if direction == "SHORT":
        already_at_or_below = current_sl <= entry_price
        pivotal_high = float(window["high"].max())
        base_holds_entry = pivotal_high <= entry_price or (
            float(window["close"].iloc[-1]) < entry_price
        )
        atr_trail = (
            pivotal_high + float(atr5_value)
            if atr5_value is not None and atr5_value > 0
            else entry_price
        )
        candidate = min(current_sl, entry_price, atr_trail)
        if base_holds_entry and candidate < current_sl:
            return BreakevenTrailResult(
                should_ratchet=True,
                new_sl=candidate,
                stop_label="Breakeven-Trailed Stop",
                residual_risk_disclosure=disclosure,
            )
        return BreakevenTrailResult(
            should_ratchet=False,
            new_sl=current_sl,
            stop_label=(
                "Breakeven-Trailed Stop" if already_at_or_below else "Initial Stop"
            ),
            residual_risk_disclosure=disclosure,
        )

    raise ValueError(f"Unsupported direction: {direction!r}")
