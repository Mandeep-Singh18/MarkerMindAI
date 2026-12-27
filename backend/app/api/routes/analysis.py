from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

router = APIRouter(prefix="/api/v1/analysis", tags=["analysis"])


@router.get("/features")
async def get_features(
    request: Request,
    symbol: str = Query(default="BTCUSD"),
    timeframe: str = Query(default="1h"),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    service = request.app.state.analysis_service
    try:
        return service.get_features(symbol=symbol, timeframe=timeframe, limit=limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/regime")
async def get_regime(
    request: Request,
    symbol: str = Query(default="BTCUSD"),
    timeframe: str = Query(default="1h"),
) -> dict:
    service = request.app.state.analysis_service
    try:
        return await service.get_regime(symbol=symbol, timeframe=timeframe)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/overview")
async def get_overview(request: Request) -> dict:
    service = request.app.state.analysis_service
    return await service.get_overview(timeframes=["15m", "1h", "4h", "1d"])
