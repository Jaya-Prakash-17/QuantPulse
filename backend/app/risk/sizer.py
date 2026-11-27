"""Position sizer, 2-lot split calculator, and Breakeven-Trailed Stop helper.

Implements RISK-003, RISK-005, RISK-006, DEC-02, and DEC-04.
Single Responsibility: Pure mathematical sizing and stop-ratcheting functions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import pandas as pd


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
    max_futures_lots: int = 2,
    max_notional_pct: float = 20.0,
    open_positions_count: int = 0,
    max_concurrent_positions: int = 5,
    circuit_state: str = "INDIFFERENT",
) -> PositionSizeResult:
    """Compute Cash or Futures quantity + 2-lot split respecting caps (RISK-003/005)."""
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
        )

    effective_r = one_r_rupees * size_multiplier

    if segment == "CASH":
        raw_qty = math.floor(effective_r / per_unit_risk)
        max_notional_rupees = total_capital * (max_notional_pct / 100.0)
        notional_capped_qty = math.floor(max_notional_rupees / entry_price)
        qty = min(raw_qty, notional_capped_qty)
        if qty <= 0:
            return PositionSizeResult(
                approved=False,
                rejection_reason="OVERSIZED_FOR_CAPITAL_OR_NOTIONAL",
                total_qty=0,
                lot1_qty=0,
                lot2_qty=0,
                lots_count=0,
                split_mode="REJECTED",
                warning="1R or notional cap yields 0 shares for this stop distance.",
                planned_r_rupees=one_r_rupees,
                effective_r_rupees=effective_r,
                notional_value=0.0,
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
            notional_value=round(qty * entry_price, 2),
        )

    if segment == "FNO":
        if lot_size <= 0:
            raise ValueError("Futures lot_size must be positive")
        per_lot_risk = per_unit_risk * lot_size
        lots = min(max_futures_lots, math.floor(effective_r / per_lot_risk))
        if lots <= 0:
            return PositionSizeResult(
                approved=False,
                rejection_reason="OVERSIZED_FOR_ACCOUNT_CAPITAL",
                total_qty=0,
                lot1_qty=0,
                lot2_qty=0,
                lots_count=0,
                split_mode="REJECTED",
                warning="Account 1R cannot fund 1 Futures lot at this stop distance (DEC-04).",
                planned_r_rupees=one_r_rupees,
                effective_r_rupees=effective_r,
                notional_value=0.0,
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
            warning = (
                "Single-lot fallback (DEC-04): risk budget supports 1 F&O lot; "
                "Lot 1 partial stabilizer skipped."
            )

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
            notional_value=round(total_qty * entry_price, 2),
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
) -> BreakevenTrailResult:
    """Ratchet Lot 2 SL to entry once Lot 1 exits and a 5-20 bar base forms (RISK-006)."""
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
        base_holds_entry = float(window["low"].min()) >= entry_price or (
            float(window["close"].iloc[-1]) > entry_price
        )
        if base_holds_entry and not already_at_or_above:
            return BreakevenTrailResult(
                should_ratchet=True,
                new_sl=max(current_sl, entry_price),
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
        base_holds_entry = float(window["high"].max()) <= entry_price or (
            float(window["close"].iloc[-1]) < entry_price
        )
        if base_holds_entry and not already_at_or_below:
            return BreakevenTrailResult(
                should_ratchet=True,
                new_sl=min(current_sl, entry_price),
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
