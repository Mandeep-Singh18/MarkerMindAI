from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

router = APIRouter(prefix="/api/v1/data", tags=["data-quality"])


@router.get("/quality")
async def data_quality(request: Request) -> dict:
    service = request.app.state.data_quality_service
    return service.get_full_quality_report()


@router.get("/gaps")
async def data_gaps(
    request: Request,
    symbol: str = Query(default="XAUTUSD"),
    timeframe: str = Query(default="15m"),
    exchange: str = Query(default="delta_india"),
) -> dict:
    service = request.app.state.data_quality_service
    try:
        return service.get_gaps(symbol=symbol, timeframe=timeframe, exchange=exchange)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/exports")
async def data_exports(request: Request) -> dict:
    service = request.app.state.data_quality_service
    return service.list_exports()
