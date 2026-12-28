"""Paper Trading Sandbox, SQLite Journal, Excel Export & CSV Import router."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.app.core.exceptions import RiskCircuitBreakerError
from backend.app.journal.excel_exporter import (
    MAX_CSV_IMPORT_BYTES,
    export_journal_workbook,
    import_groww_pnl_csv,
)
from backend.app.journal.paper_simulator import (
    SIMULATED_FILLS_BADGE,
    PaperManualTradeRequest,
    PaperOrderStageRequest,
    PaperTradingSimulator,
)
from backend.app.models.database import AsyncSessionLocal
from backend.app.models.tables import PaperTrade, RiskAuditLog, RiskState
from backend.app.risk.matrix import RiskCapitalMode
from backend.data.fno_lots import resolve_contract_lot_size

router = APIRouter(prefix="/api/v1/paper", tags=["paper"])


class StagePaperOrderBody(BaseModel):
    symbol: str = Field(pattern=r"^[A-Za-z0-9._&-]{1,50}$")
    segment: Literal["CASH", "FNO"] = "CASH"
    strategy_key: str = Field(default="sahil_5param", pattern=r"^[a-z0-9_]{1,50}$")
    style_profile: str = Field(default="swing_core", pattern=r"^[a-z0-9_]{1,30}$")
    direction: Literal["LONG", "SHORT"]
    order_type: Literal["BUY_STOP", "SELL_STOP", "BUY_LIMIT", "SELL_LIMIT"]
    trigger_price: float = Field(gt=0.0)
    initial_sl: float = Field(gt=0.0)
    lot1_target: float | None = Field(default=None, gt=0.0)
    lot_size: int | None = Field(default=None, ge=1)
    tick_size: float = Field(default=0.05, gt=0.0)
    total_capital: float = Field(default=1_000_000.0, gt=0.0)
    risk_capital_mode: RiskCapitalMode = RiskCapitalMode.CONSERVATIVE
    runner_trail_mode: Literal["atr_pivot", "daily_swing_low"] = "atr_pivot"
    sl_mode: Literal["atr", "swing_low", "daily_swing_low"] = "atr"
    rsi_div_daily: str = Field(default="NONE", max_length=24)
    rsi_div_hourly: str = Field(default="NONE", max_length=24)
    divergence_priority: int = Field(default=0, ge=0, le=2)
    capa_notes: str | None = Field(default=None, max_length=2000)
    expires_at_utc: datetime | None = None
    ttl_minutes: int | None = Field(default=None, ge=1)


class ClosePaperTradeBody(BaseModel):
    exit_price: float = Field(gt=0.0)
    is_gap_event: bool = False
    capa_notes: str | None = Field(default=None, max_length=2000)


class BulkDeletePaperTradesBody(BaseModel):
    trade_ids: list[int] = Field(min_length=1, max_length=500)
    recalculate_risk_state: bool = False


class SimulateEodBody(BaseModel):
    exchange: Literal["NSE", "BSE"] = "NSE"
    simulate_fno_rollover: bool = True
    rollover_basis_pct: float = Field(default=0.0055, ge=0.0, le=0.05)


class ManualPaperTradeBody(BaseModel):
    status_mode: Literal["OPEN", "CLOSED"]
    symbol: str = Field(pattern=r"^[A-Za-z0-9._&-]{1,50}$")
    segment: Literal["CASH", "FNO"] = "CASH"
    strategy_key: str = Field(default="sahil_5param", pattern=r"^[a-z0-9_]{1,50}$")
    style_profile: str = Field(default="positional", pattern=r"^[a-z0-9_]{1,30}$")
    direction: Literal["LONG", "SHORT"]
    entry_price: float = Field(gt=0.0)
    initial_sl: float = Field(gt=0.0)
    lot1_target: float | None = Field(default=None, gt=0.0)
    total_qty: int | None = Field(default=None, ge=1)
    lots: int | None = Field(default=None, ge=1)
    lot_size: int | None = Field(default=None, ge=1)
    tick_size: float = Field(default=0.05, gt=0.0)
    entry_time_utc: datetime | None = None
    exit_price: float | None = Field(default=None, gt=0.0)
    exit_time_utc: datetime | None = None
    is_gap_event: bool = False
    update_risk_state: bool = True
    runner_trail_mode: Literal["atr_pivot", "daily_swing_low"] = "atr_pivot"
    sl_mode: Literal["atr", "swing_low", "daily_swing_low"] = "atr"
    capa_notes: str | None = Field(default=None, max_length=2000)
    exchange: Literal["NSE", "BSE"] = "NSE"


@router.get("/trades")
async def list_paper_trades(request: Request, limit: int = 200) -> dict[str, Any]:
    safe_limit = max(1, min(limit, 1000))
    runtime = request.app.state.runtime
    async with AsyncSessionLocal() as session:
        stmt = select(PaperTrade).order_by(PaperTrade.id.desc()).limit(safe_limit)
        rows = list((await session.execute(stmt)).scalars().all())
    return {
        "fill_badge": SIMULATED_FILLS_BADGE,
        "last_reconcile": runtime.last_paper_reconcile,
        "trades": [
            _serialize_paper_trade(t)
            for t in rows
        ],
    }


def _serialize_paper_trade(t: PaperTrade) -> dict[str, Any]:
    snap: dict[str, Any] = {}
    if t.five_param_snapshot_json:
        try:
            loaded = json.loads(t.five_param_snapshot_json)
            if isinstance(loaded, dict):
                snap = loaded
        except json.JSONDecodeError:
            snap = {}
    return {
        "id": t.id,
        "symbol": t.symbol,
        "segment": t.segment,
        "strategy_key": t.strategy_key,
        "style_profile": t.style_profile,
        "direction": t.direction,
        "order_type": t.order_type,
        "entry_time_utc": t.entry_time_utc.isoformat() if t.entry_time_utc else None,
        "entry_price": t.entry_price,
        "initial_sl": t.initial_sl,
        "current_sl": t.current_sl,
        "planned_r_rupees": t.planned_r_rupees,
        "lot_size": snap.get("lot_size", 1),
        "total_qty": t.total_qty,
        "lot1_qty": t.lot1_qty,
        "lot2_qty": t.lot2_qty,
        "lot1_status": t.lot1_status,
        "lot1_exit_price": t.lot1_exit_price,
        "lot1_exit_time_utc": (
            t.lot1_exit_time_utc.isoformat() if t.lot1_exit_time_utc else None
        ),
        "lot2_exit_price": t.lot2_exit_price,
        "lot2_exit_time_utc": (
            t.lot2_exit_time_utc.isoformat() if t.lot2_exit_time_utc else None
        ),
        "gross_pnl": t.gross_pnl,
        "total_charges": t.total_charges,
        "net_pnl": t.net_pnl,
        "realized_r": t.realized_r,
        "behavior_penalty": t.behavior_penalty,
        "capa_notes": t.capa_notes,
        "status": t.status,
        "mtm_price": snap.get("mtm_price"),
        "mtm_bar_close_utc": snap.get("mtm_bar_close_utc"),
        "mtm_unrealized_pnl": snap.get("mtm_unrealized_pnl"),
        "last_simulated_bar_utc": snap.get("last_simulated_bar_utc"),
        "staged_at_utc": snap.get("staged_at_utc"),
        "runner_trail_mode": snap.get("runner_trail_mode", "atr_pivot"),
        "sl_mode": snap.get("sl_mode", "atr"),
        "rsi_div_daily": snap.get("rsi_div_daily", "NONE"),
        "rsi_div_hourly": snap.get("rsi_div_hourly", "NONE"),
        "divergence_priority": int(snap.get("divergence_priority") or 0),
    }


@router.post("/stage")
async def stage_paper_trade(payload: StagePaperOrderBody) -> dict[str, Any]:
    """Stage a V1 paper order (blocked on QUIT lock, badged SIMULATED FILLS)."""
    resolved_lot, lot_src, _ = resolve_contract_lot_size(
        symbol=payload.symbol,
        segment=payload.segment,
        explicit_lot_size=payload.lot_size,
    )
    sim = PaperTradingSimulator()
    try:
        res = await sim.stage_order(
            PaperOrderStageRequest(
                symbol=payload.symbol,
                segment=payload.segment,
                strategy_key=payload.strategy_key,
                style_profile=payload.style_profile,
                direction=payload.direction,
                order_type=payload.order_type,
                trigger_price=payload.trigger_price,
                initial_sl=payload.initial_sl,
                lot1_target=payload.lot1_target,
                lot_size=resolved_lot,
                tick_size=payload.tick_size,
                capa_notes=payload.capa_notes,
                risk_capital_mode=payload.risk_capital_mode.value,
                runner_trail_mode=payload.runner_trail_mode,
                sl_mode=payload.sl_mode,
                rsi_div_daily=payload.rsi_div_daily,
                rsi_div_hourly=payload.rsi_div_hourly,
                divergence_priority=payload.divergence_priority,
                expires_at_utc=payload.expires_at_utc,
                ttl_minutes=payload.ttl_minutes,
            ),
            total_capital=payload.total_capital,
        )
    except RiskCircuitBreakerError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        status_code = 409 if "MAX_CONCURRENT_POSITIONS" in str(exc) else 422
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc
    out = asdict(res)
    out["lot_size"] = resolved_lot
    out["lot_size_source"] = lot_src
    return out


@router.post("/trades/manual")
async def add_manual_paper_trade(payload: ManualPaperTradeBody) -> dict[str, Any]:
    """Log an already-filled OPEN position or completed CLOSED historical trade."""
    resolved_lot, lot_src, _ = resolve_contract_lot_size(
        symbol=payload.symbol,
        segment=payload.segment,
        explicit_lot_size=payload.lot_size,
    )
    sim = PaperTradingSimulator()
    try:
        res = await sim.log_manual_trade(
            PaperManualTradeRequest(
                status_mode=payload.status_mode,
                symbol=payload.symbol,
                segment=payload.segment,
                strategy_key=payload.strategy_key,
                style_profile=payload.style_profile,
                direction=payload.direction,
                entry_price=payload.entry_price,
                initial_sl=payload.initial_sl,
                lot1_target=payload.lot1_target,
                total_qty=payload.total_qty,
                lots=payload.lots,
                lot_size=resolved_lot,
                tick_size=payload.tick_size,
                entry_time_utc=payload.entry_time_utc,
                exit_price=payload.exit_price,
                exit_time_utc=payload.exit_time_utc,
                is_gap_event=payload.is_gap_event,
                update_risk_state=payload.update_risk_state,
                runner_trail_mode=payload.runner_trail_mode,
                sl_mode=payload.sl_mode,
                capa_notes=payload.capa_notes,
                exchange=payload.exchange,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    out = asdict(res)
    out["lot_size"] = resolved_lot
    out["lot_size_source"] = lot_src
    return out


@router.post("/trades/{trade_id}/close")
async def close_paper_trade(
    trade_id: int, payload: ClosePaperTradeBody
) -> dict[str, Any]:
    sim = PaperTradingSimulator()
    try:
        res = await sim.close_trade_manually(
            trade_id=trade_id,
            exit_price=payload.exit_price,
            is_gap_event=payload.is_gap_event,
            capa_notes=payload.capa_notes,
        )
    except ValueError as exc:
        msg = str(exc)
        status_code = 404 if "not found" in msg.lower() else 409
        raise HTTPException(status_code=status_code, detail=msg) from exc
    return asdict(res)


@router.delete("/trades/{trade_id}")
async def delete_paper_trade(
    trade_id: int, recalculate_risk_state: bool = False
) -> dict[str, Any]:
    """Delete one paper trade row cleanly (404 if missing)."""
    sim = PaperTradingSimulator()
    deleted = await sim.delete_trades(
        [trade_id], recalculate_risk_state=recalculate_risk_state
    )
    if not deleted:
        raise HTTPException(status_code=404, detail=f"PaperTrade {trade_id} not found.")
    return {"status": "deleted", "deleted_ids": deleted}


@router.post("/trades/bulk-delete")
async def bulk_delete_paper_trades(payload: BulkDeletePaperTradesBody) -> dict[str, Any]:
    """Delete multiple paper trades in one atomic SQLite transaction."""
    sim = PaperTradingSimulator()
    deleted = await sim.delete_trades(
        payload.trade_ids,
        recalculate_risk_state=payload.recalculate_risk_state,
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="No matching PaperTrade rows found.")
    return {"status": "deleted", "deleted_ids": deleted}


@router.post("/simulate-eod")
async def simulate_paper_trades_eod(
    request: Request,
    payload: SimulateEodBody | None = None,
) -> dict[str, Any]:
    """Replay new closed Parquet candles across PENDING/OPEN paper trades."""
    opts = payload or SimulateEodBody()
    runtime = request.app.state.runtime
    rec = await runtime.reconcile_paper_book(
        exchange=opts.exchange,
        trigger="manual",
        simulate_fno_rollover=opts.simulate_fno_rollover,
        rollover_basis_pct=opts.rollover_basis_pct,
    )
    return {**rec["simulation"], "last_reconcile": rec["summary"]}


@router.get("/export")
async def export_paper_journal_xlsx() -> FileResponse:
    """Export formula-injection-safe 4-sheet Excel workbook (PAPER-005, SEC-006)."""
    async with AsyncSessionLocal() as session:
        trades = list((await session.execute(select(PaperTrade))).scalars().all())
        risk_states = list((await session.execute(select(RiskState))).scalars().all())
        logs = list((await session.execute(select(RiskAuditLog))).scalars().all())

    out_path = export_journal_workbook(
        trades=trades, risk_states=risk_states, risk_audit_logs=logs
    )
    return FileResponse(
        path=str(out_path),
        filename=out_path.name,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.post("/import-csv")
async def import_groww_csv(file: UploadFile = File(...)) -> dict[str, Any]:  # noqa: B008
    """Import Groww Console P&L CSV with <= 25 MB & formula sanitization (SEC-006)."""
    raw = await file.read(MAX_CSV_IMPORT_BYTES + 1)
    try:
        rows = import_groww_pnl_csv(
            raw_bytes=raw,
            filename=file.filename or "upload.csv",
            content_type=file.content_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"imported_count": len(rows), "rows": [asdict(r) for r in rows]}
