from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

router = APIRouter(prefix="/api/v1", tags=["strategies"])


@router.get("/strategies")
async def list_strategies(request: Request) -> dict:
    service = request.app.state.strategy_service
    return service.list_strategies()


@router.get("/signals/scan")
async def scan_signals(
    request: Request,
    symbols: str = Query(default="BTCUSD,XAUTUSD"),
    timeframes: str = Query(default="15m,1h"),
) -> dict:
    service = request.app.state.strategy_service
    sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    tf_list = [t.strip() for t in timeframes.split(",") if t.strip()]
    try:
        return service.scan(symbols=sym_list, timeframes=tf_list)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/signals/latest")
async def latest_signals(
    request: Request,
    limit: int = Query(default=20, ge=1, le=200),
) -> dict:
    service = request.app.state.strategy_service
    return service.get_latest(limit=limit)
