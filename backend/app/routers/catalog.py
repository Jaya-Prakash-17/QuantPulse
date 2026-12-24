"""Strategies & Indicators Catalog API router (Pillar 1: GET /api/catalog/*)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.app.indicators.registry import get_indicator_catalog
from backend.app.strategy.registry import get_strategy_catalog

router = APIRouter(tags=["catalog"])


@router.get("/api/catalog/strategies")
@router.get("/api/v1/catalog/strategies")
async def list_catalog_strategies() -> dict[str, Any]:
    """Return dynamic Strategy catalog from actual Python strategy modules."""
    items = get_strategy_catalog()
    return {"count": len(items), "strategies": items}


@router.get("/api/catalog/indicators")
@router.get("/api/v1/catalog/indicators")
async def list_catalog_indicators() -> dict[str, Any]:
    """Return dynamic Indicator catalog introspected from Python technical modules."""
    items = get_indicator_catalog()
    return {"count": len(items), "indicators": items}
