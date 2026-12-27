from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.adapters.binance import BinanceAPIError
from app.adapters.delta import DeltaAPIError
from app.schemas.market import Timeframe

router = APIRouter(prefix="/api/v1/benchmark", tags=["benchmark"])


@router.get("/overview")
async def benchmark_overview(
    request: Request,
    timeframe: str = Query(default="1h", description="Timeframe for close-price correlation"),
) -> dict:
    try:
        tf = Timeframe(timeframe)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported timeframe '{timeframe}'. Supported: {[t.value for t in Timeframe]}",
        ) from exc

    service = request.app.state.benchmark_service
    try:
        return await service.get_overview(correlation_timeframe=tf.value)
    except (DeltaAPIError, BinanceAPIError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/spread")
async def benchmark_spread(
    request: Request,
    pair: str = Query(default="BTC", description="BTC, XAUT, or PAXG"),
    timeframe: str = Query(default="1h", description="1m, 15m, 1h, 4h, or 1d"),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    service = request.app.state.benchmark_service
    try:
        res = await service.get_spread_series(pair=pair, timeframe=timeframe, limit=limit)
        return res.model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/health")
async def benchmark_health(request: Request) -> dict:
    service = request.app.state.benchmark_service
    return await service.get_health()
