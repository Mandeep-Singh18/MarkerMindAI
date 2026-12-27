from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.paper.order_models import EngineState

router = APIRouter(prefix="/api/v1/paper", tags=["paper-trading"])


class PaperControlRequest(BaseModel):
    action: str = Field(description="One of: start, pause, step, close_position")
    position_id: str | None = None


@router.get("/status")
async def paper_status(request: Request) -> dict:
    engine = request.app.state.paper_engine
    return await engine.get_status()


@router.get("/positions")
async def paper_positions(request: Request) -> dict:
    engine = request.app.state.paper_engine
    return await engine.get_positions()


@router.get("/orders")
async def paper_orders(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> dict:
    engine = request.app.state.paper_engine
    return engine.get_orders(limit=limit)


@router.get("/trades")
async def paper_trades(request: Request, limit: int = Query(default=50, ge=1, le=200)) -> dict:
    engine = request.app.state.paper_engine
    return engine.get_trades(limit=limit)


@router.post("/control")
async def paper_control(body: PaperControlRequest, request: Request) -> dict:
    engine = request.app.state.paper_engine
    act = body.action.lower()
    if act == "start":
        engine.state = EngineState.RUNNING
        return {"paper_trading_only": True, "engine_state": engine.state.value}
    if act == "pause":
        engine.state = EngineState.PAUSED
        return {"paper_trading_only": True, "engine_state": engine.state.value}
    if act == "step":
        return await engine.step()
    if act == "close_position":
        if not body.position_id:
            raise HTTPException(status_code=400, detail="position_id is required for close_position.")
        try:
            return await engine.close_position(body.position_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    raise HTTPException(status_code=400, detail=f"Unsupported paper control action '{body.action}'.")
