"""WebSocket /ws/live endpoint for non-blocking live tick & telemetry streaming."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.app.services.runtime_state import AppRuntimeState

router = APIRouter(tags=["websocket"])


@router.websocket("/ws/live")
async def websocket_live(websocket: WebSocket) -> None:
    """Stream drained ticks & feed-health snapshots (secured by LoopbackSecurityMiddleware)."""
    await websocket.accept()
    runtime: AppRuntimeState = websocket.app.state.runtime
    try:
        while True:
            worker = runtime.feed_worker
            ticks = worker.drain_ticks(max_items=200) if worker else []
            closed_boundaries = []
            for tick in ticks:
                closed_boundaries.extend(runtime.aggregator.process_tick(tick))

            payload: dict[str, Any] = {
                "type": "tick_batch",
                "server_time_utc": datetime.now(UTC).isoformat(),
                "is_feed_stale": runtime.aggregator.is_feed_stale(),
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
            await websocket.send_json(payload)
            await asyncio.sleep(0.5)
    except WebSocketDisconnect:
        return
