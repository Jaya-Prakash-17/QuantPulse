"""13-Tier Risk Circuit Breaker & Position Sizing router (RISK-001 to RISK-006)."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.app.core.config import settings
from backend.app.models.database import AsyncSessionLocal
from backend.app.models.tables import RiskAuditLog
from backend.app.risk.circuit_breaker import RiskEngineService
from backend.app.risk.matrix import (
    RISK_MATRIX_13_TIERS,
    RiskCapitalMode,
    compute_one_r,
    resolve_risk_tier,
)
from backend.app.risk.nse_margin import resolve_symbol_margin_rate
from backend.app.risk.sizer import calculate_position_size
from backend.data.fno_lots import resolve_contract_lot_size

router = APIRouter(prefix="/api/v1/risk", tags=["risk"])


class SizePreviewRequest(BaseModel):
    strategy_key: str = Field(default="sahil_5param", pattern=r"^[a-z0-9_]{1,50}$")
    style_profile: str = Field(default="swing_core", pattern=r"^[a-z0-9_]{1,30}$")
    segment: Literal["CASH", "FNO"] = "CASH"
    symbol: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._&-]{1,50}$")
    entry_price: float = Field(gt=0.0)
    stop_loss: float = Field(gt=0.0)
    lot_size: int | None = Field(default=None, ge=1)
    total_capital: float = Field(default=1_000_000.0, gt=0.0)
    open_positions_count: int = Field(default=0, ge=0)
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE
    direction: Literal["LONG", "SHORT"] | None = None


class CapaUnlockRequest(BaseModel):
    strategy_key: str = Field(default="sahil_5param", pattern=r"^[a-z0-9_]{1,50}$")
    style_profile: str = Field(default="swing_core", pattern=r"^[a-z0-9_]{1,30}$")
    capa_note: str = Field(min_length=5, max_length=2000)
    operator_confirmed: bool = True
    empirical_accuracy_pct: float = Field(default=21.0, ge=0.0, le=100.0)


@router.get("/state")
async def get_risk_state(
    strategy_key: str = "sahil_5param",
    style_profile: str = "swing_core",
    total_capital: float = 1_000_000.0,
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE,
) -> dict[str, Any]:
    svc = RiskEngineService()
    snap = await svc.get_or_create_state(
        strategy_key=strategy_key,
        style_profile=style_profile,
        total_capital=total_capital,
    )
    tier = resolve_risk_tier(
        empirical_accuracy_pct=snap.system_accuracy_pct,
        logged_losses_count=snap.logged_losses_count,
        min_losses_to_unlock=settings.risk.min_losses_to_unlock,
    )
    effective_r = compute_one_r(
        total_capital=total_capital,
        tier=tier,
        risk_capital_mode=risk_capital_mode,
    )
    state_dict = asdict(snap)
    state_dict["total_capital"] = total_capital
    state_dict["risk_mode"] = risk_capital_mode.value
    state_dict["current_r_value"] = effective_r
    async with AsyncSessionLocal() as session:
        stmt = (
            select(RiskAuditLog)
            .where(
                RiskAuditLog.strategy_key == strategy_key,
                RiskAuditLog.style_profile == style_profile,
            )
            .order_by(RiskAuditLog.id.desc())
            .limit(50)
        )
        logs = list((await session.execute(stmt)).scalars().all())

    return {
        "state": state_dict,
        "matrix_13_tiers": [asdict(row) for row in RISK_MATRIX_13_TIERS],
        "audit_log": [
            {
                "id": log.id,
                "event_time_utc": log.event_time_utc.isoformat(),
                "prev_state": log.prev_state,
                "new_state": log.new_state,
                "trigger_reason": log.trigger_reason,
                "capa_note": log.capa_note,
                "operator_confirmed": log.operator_confirmed,
            }
            for log in logs
        ],
    }


@router.post("/size-preview")
async def preview_position_size(payload: SizePreviewRequest) -> dict[str, Any]:
    # AUDIT2-04: Reject inverted direction vs stop_loss before sizing.
    if (payload.direction == "LONG" and payload.stop_loss >= payload.entry_price) or (
        payload.direction == "SHORT" and payload.stop_loss <= payload.entry_price
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                f"Invalid stop_loss ({payload.stop_loss}) for "
                f"{payload.direction} entry ({payload.entry_price})."
            ),
        )
    svc = RiskEngineService()
    snap = await svc.get_or_create_state(
        strategy_key=payload.strategy_key,
        style_profile=payload.style_profile,
        total_capital=payload.total_capital,
    )
    tier = resolve_risk_tier(
        empirical_accuracy_pct=snap.system_accuracy_pct,
        logged_losses_count=snap.logged_losses_count,
        min_losses_to_unlock=settings.risk.min_losses_to_unlock,
    )
    dynamic_one_r = compute_one_r(
        total_capital=payload.total_capital,
        tier=tier,
        risk_capital_mode=payload.risk_capital_mode,
    )
    (resolved_lot, lot_src, lot_meta), margin_rate = await asyncio.gather(
        asyncio.to_thread(
            resolve_contract_lot_size,
            symbol=payload.symbol,
            segment=payload.segment,
            explicit_lot_size=payload.lot_size,
        ),
        asyncio.to_thread(
            resolve_symbol_margin_rate,
            symbol=payload.symbol,
            segment=payload.segment,
        ),
    )
    sized = calculate_position_size(
        segment=payload.segment,
        total_capital=payload.total_capital,
        one_r_rupees=dynamic_one_r,
        size_multiplier=snap.size_multiplier,
        entry_price=payload.entry_price,
        stop_loss=payload.stop_loss,
        lot_size=resolved_lot,
        max_futures_lots=settings.risk.max_futures_lots,
        max_notional_pct=settings.risk.max_notional_pct,
        open_positions_count=payload.open_positions_count,
        max_concurrent_positions=settings.risk.max_concurrent_positions,
        circuit_state=snap.circuit_state.value,
        symbol=payload.symbol,
        fno_margin_pct=margin_rate.fno_margin_pct,
        cash_upfront_margin_pct=margin_rate.cash_upfront_pct,
        margin_source=margin_rate.source,
    )
    out = asdict(sized)
    out["lot_size"] = resolved_lot
    out["lot_size_source"] = lot_src
    out["next_lot_size"] = lot_meta["next_lot_size"] if lot_meta else None
    out["risk_capital_mode"] = payload.risk_capital_mode.value
    out["fno_span_pct"] = margin_rate.fno_span_pct
    out["fno_elm_pct"] = margin_rate.fno_elm_pct
    out["margin_trade_date"] = margin_rate.trade_date
    out["circuit_state"] = snap.circuit_state.value
    out["size_multiplier"] = snap.size_multiplier
    out["tier_accuracy_pct"] = tier.accuracy_pct
    out["tier_oas"] = tier.oas
    out["tier_quit_at"] = tier.quit_at
    out["max_lots_cap"] = settings.risk.max_futures_lots
    return out


@router.post("/unlock-capa")
async def unlock_capa_circuit_breaker(payload: CapaUnlockRequest) -> dict[str, Any]:
    """Unlock QUIT circuit breaker with mandatory CAPA review note (RISK-004)."""
    svc = RiskEngineService()
    try:
        snap = await svc.unlock_capa(
            strategy_key=payload.strategy_key,
            style_profile=payload.style_profile,
            capa_note=payload.capa_note,
            operator_confirmed=payload.operator_confirmed,
            empirical_accuracy_pct=payload.empirical_accuracy_pct,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "unlocked", "state": asdict(snap)}
