"""WebSocket /ws/live endpoint for non-blocking live tick & telemetry streaming."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.app.brokers.base import TickEvent
from backend.app.services.candle_aggregator import ClosedBarBoundary
from backend.app.services.runtime_state import AppRuntimeState

router = APIRouter(tags=["websocket"])


def _build_tick_batch_payload(
    runtime: AppRuntimeState,
    ticks: list[TickEvent],
    closed_boundaries: list[ClosedBarBoundary],
) -> dict[str, Any]:
    return {
        "type": "tick_batch",
        "server_time_utc": datetime.now(UTC).isoformat(),
        "is_feed_stale": runtime.aggregator.is_feed_stale(),
        "broker_mode": runtime.broker_mode,
        "broker_connected": runtime.broker_connected,
        "ticks_count": len(ticks),
        "ticks": [
            {
                "symbol": t.trading_symbol,
                "exchange": t.exchange,
                "segment": t.segment,
                "ts_in_millis": t.ts_in_millis,
                "ltp": t.ltp,
            }
            for t in ticks
        ],
        "closed_boundaries_count": len(closed_boundaries),
    }


@router.websocket("/ws/live")
async def websocket_live(websocket: WebSocket) -> None:
    """Stream drained ticks & feed-health snapshots (secured by LoopbackSecurityMiddleware)."""
    await websocket.accept()
    runtime: AppRuntimeState = websocket.app.state.runtime
    sub_queue: asyncio.Queue[tuple[list[TickEvent], list[ClosedBarBoundary]]] | None = None

    if runtime.pump_running:
        sub_queue = asyncio.Queue(maxsize=25)
        runtime.ws_subscribers.add(sub_queue)
        # Immediate initial heartbeat so clients do not block on first connect
        await websocket.send_json(_build_tick_batch_payload(runtime, [], []))

    try:
        while True:
            if sub_queue is not None and runtime.pump_running:
                ticks, closed_boundaries = await sub_queue.get()
                await websocket.send_json(
                    _build_tick_batch_payload(runtime, ticks, closed_boundaries)
                )
            else:
                ticks, closed_boundaries = await runtime.process_tick_batch(max_items=200)
                await websocket.send_json(
                    _build_tick_batch_payload(runtime, ticks, closed_boundaries)
                )
                await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        return
    finally:
        if sub_queue is not None:
            runtime.ws_subscribers.discard(sub_queue)
