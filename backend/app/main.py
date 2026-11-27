"""QuantPulse FastAPI application factory (ARCH-001).

Phase 7 expands this entrypoint with loopback Host/Origin/CSRF security
middleware, /ws/live, full telemetry, and static frontend/dist/ serving.
"""

from __future__ import annotations

from fastapi import FastAPI

from backend.app.core.config import settings
from backend.app.routers import backtest


def create_app() -> FastAPI:
    """Create the QuantPulse FastAPI application instance."""
    app = FastAPI(
        title=settings.name,
        version=settings.version,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.include_router(backtest.router)

    @app.get("/api/v1/system/health")
    async def health_check() -> dict[str, str]:
        return {
            "status": "ok",
            "execution_mode": settings.execution_mode.value,
            "version": settings.version,
        }

    return app


app = create_app()
