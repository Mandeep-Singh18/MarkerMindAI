from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/v1", tags=["health"])


@router.get("/health")
async def health(request: Request) -> dict:
    settings = request.app.state.settings
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.app_version,
        "environment": settings.app_env,
        "paper_trading_only": settings.paper_trading_only,
        "real_order_placement_enabled": settings.real_order_placement_enabled,
        "delta_environment": settings.delta_environment,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/data-health")
async def data_health(request: Request) -> dict:
    service = request.app.state.market_service
    return await service.get_data_health()
