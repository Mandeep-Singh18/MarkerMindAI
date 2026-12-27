from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/v1/mentor", tags=["mentor"])


class ThinkFirstSubmitRequest(BaseModel):
    session_id: str
    user_guess: str = Field(description="LONG, SHORT, or NO_TRADE")
    user_reasoning: str = ""


class TradeIdeaRequest(BaseModel):
    symbol: str = "BTCUSD"
    side: str = "LONG"
    entry_price: Decimal
    stop_loss: Decimal
    target_price: Decimal | None = None
    leverage: int = Field(default=25, ge=1, le=200)
    reasoning: str = ""


@router.get("/report")
async def get_mentor_report(
    request: Request,
    symbol: str = Query(default="BTCUSD"),
    timeframe: str = Query(default="1h"),
    mode: str = Query(default="learn", description="learn, think_first, or independent_trader"),
) -> dict:
    service = request.app.state.mentor_service
    try:
        return await service.generate_report(symbol=symbol, timeframe=timeframe, mode=mode)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/think-first/submit")
async def submit_think_first(body: ThinkFirstSubmitRequest, request: Request) -> dict:
    service = request.app.state.mentor_service
    try:
        return service.submit_think_first(
            session_id=body.session_id,
            user_guess=body.user_guess,
            user_reasoning=body.user_reasoning,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/ideas")
async def submit_trade_idea(body: TradeIdeaRequest, request: Request) -> dict:
    service = request.app.state.mentor_service
    try:
        return service.submit_trade_idea(
            symbol=body.symbol,
            side=body.side,
            entry_price=body.entry_price,
            stop_loss=body.stop_loss,
            target_price=body.target_price,
            leverage=body.leverage,
            reasoning=body.reasoning,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/progress")
async def get_mentor_progress(request: Request) -> dict:
    service = request.app.state.mentor_service
    return service.get_progress()
