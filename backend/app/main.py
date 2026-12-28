"""QuantPulse FastAPI application factory & lifespan (ARCH-001, SEC-002 to SEC-007).

Serves:
- /api/v1/* REST endpoints (system, screener/charts, risk, backtest, paper)
- /ws/live WebSocket stream
- Static pre-built Vite + React SPA from frontend/dist/ when present
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.app.core.config import REPO_ROOT, settings
from backend.app.core.lockfile import SingleInstanceLock
from backend.app.core.logging_setup import configure_logging
from backend.app.core.security import (
    LoopbackSecurityMiddleware,
    build_loopback_allowlists,
)
from backend.app.core.worker_pool import shutdown_shared_pool
from backend.app.models.database import ensure_database_schema
from backend.app.routers import backtest, catalog, paper, risk, screener, system, ws
from backend.app.services.runtime_state import AppRuntimeState


def create_app(
    *,
    enable_lockfile: bool = False,
    lock_path: Path | None = None,
    configure_file_logging: bool = False,
    frontend_dist_dir: Path | None = None,
    auto_connect_broker: bool = False,
    reconcile_paper_on_startup: bool = True,
) -> FastAPI:
    """Create the QuantPulse FastAPI application instance."""
    runtime = AppRuntimeState()
    lock = SingleInstanceLock(lock_path=lock_path) if enable_lockfile else None

    @asynccontextmanager
    async def _lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        if configure_file_logging:
            configure_logging()
        if lock is not None:
            lock.acquire()
        await ensure_database_schema()
        await runtime.refresh_instruments_count()
        runtime.refresh_credential_status()
        if reconcile_paper_on_startup:
            await runtime.reconcile_paper_book(exchange="NSE", trigger="startup")

        bg_tasks: list[asyncio.Task[None]] = []
        if auto_connect_broker:
            await runtime.connect_groww(force_refresh=False, sync_instruments=False)
            if runtime.quote_poller is not None:
                bg_tasks.append(asyncio.create_task(runtime.quote_poller.run_forever()))
            bg_tasks.append(asyncio.create_task(runtime.run_live_pump()))

        try:
            yield
        finally:
            for task in bg_tasks:
                task.cancel()
            for task in bg_tasks:
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if runtime.feed_worker is not None and runtime.feed_worker.is_running:
                runtime.feed_worker.stop()
            shutdown_shared_pool()
            if lock is not None:
                lock.release()

    app = FastAPI(
        title=settings.name,
        version=settings.version,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=_lifespan,
    )
    app.state.runtime = runtime

    # Enforce Host allowlist, Origin rejection, and per-boot session token (SEC-002)
    allowed_hosts, allowed_origins = build_loopback_allowlists(settings.bind_port)
    app.add_middleware(
        LoopbackSecurityMiddleware,
        session_token=runtime.session_token,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )

    app.include_router(system.router)
    app.include_router(catalog.router)
    app.include_router(screener.router)
    app.include_router(risk.router)
    app.include_router(backtest.router)
    app.include_router(paper.router)
    app.include_router(ws.router)

    dist_dir = frontend_dist_dir or (REPO_ROOT / "frontend" / "dist")
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="frontend")

    return app


app = create_app(
    enable_lockfile=True,
    configure_file_logging=True,
    auto_connect_broker=True,
)
