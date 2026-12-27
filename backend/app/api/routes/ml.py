from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.schemas.market import Timeframe

router = APIRouter(prefix="/api/v1/ml", tags=["ml-research"])


class TrainRequest(BaseModel):
    symbol: str = "BTCUSD"
    timeframe: str = "1h"
    horizon_bars: int = Field(default=24, ge=1, le=1000)
    n_splits: int = Field(default=3, ge=1, le=10)


@router.post("/train")
async def train_models(body: TrainRequest, request: Request) -> dict:
    symbol = body.symbol.upper()
    if symbol not in request.app.state.settings.tracked_symbol_list:
        raise HTTPException(status_code=400, detail="Symbol is not configured for this research workspace.")
    try:
        timeframe = Timeframe(body.timeframe).value
        if timeframe == Timeframe.M1.value:
            raise HTTPException(status_code=400, detail="1m ML research is deferred to Phase 11.")
        return await run_in_threadpool(
            request.app.state.ml_service.train,
            symbol=symbol,
            timeframe=timeframe,
            horizon_bars=body.horizon_bars,
            n_splits=body.n_splits,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except ImportError as exc:
        raise HTTPException(status_code=503, detail=f"ML dependency unavailable: {exc}") from exc


@router.get("/models")
async def list_models(
    request: Request,
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
) -> dict:
    return {
        "models": request.app.state.ml_service.registry.list_models(symbol, timeframe),
        "paper_trading_only": request.app.state.settings.paper_trading_only,
    }


@router.get("/predictions")
async def list_predictions(
    request: Request,
    symbol: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    predictions = request.app.state.ml_service.registry.list_predictions(symbol=symbol, limit=limit)
    return {"count": len(predictions), "predictions": predictions}


@router.get("/drift")
async def get_drift(
    request: Request,
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
) -> dict:
    try:
        return request.app.state.ml_service.drift(symbol, timeframe)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/promote/{model_id}")
async def promote_model(model_id: str, request: Request) -> dict:
    try:
        return request.app.state.ml_service.promote(model_id)
    except ValueError as exc:
        if str(exc).startswith("Unknown model id"):
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=400, detail=str(exc)) from exc
