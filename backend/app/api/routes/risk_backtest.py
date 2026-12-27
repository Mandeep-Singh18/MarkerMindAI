from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/v1", tags=["risk-and-backtest"])


class RiskEvaluateRequest(BaseModel):
    symbol: str = Field(default="BTCUSD")
    side: str = Field(default="LONG")
    entry_price: Decimal
    stop_loss: Decimal
    target_price: Decimal | None = None
    leverage: int = Field(default=25, ge=1, le=200)
    sizing_mode: str = Field(default="risk_sized")
    equity_inr: Decimal | None = None
    fixed_margin_pct: Decimal = Field(default=Decimal("5.0"))


class BacktestRunRequest(BaseModel):
    symbol: str = Field(default="BTCUSD")
    timeframe: str = Field(default="1h")
    strategy_id: str = Field(default="router")
    leverage: int = Field(default=25, ge=1, le=200)
    sizing_mode: str = Field(default="risk_sized")
    starting_equity_inr: Decimal | None = None
    fixed_margin_pct: Decimal = Field(default=Decimal("5.0"))


@router.post("/risk/evaluate")
async def evaluate_risk(body: RiskEvaluateRequest, request: Request) -> dict:
    service = request.app.state.risk_backtest_service
    try:
        return service.evaluate_risk(
            symbol=body.symbol,
            side=body.side,
            entry_price=body.entry_price,
            stop_loss=body.stop_loss,
            target_price=body.target_price,
            leverage=body.leverage,
            sizing_mode=body.sizing_mode,
            equity_inr=body.equity_inr,
            fixed_margin_pct=body.fixed_margin_pct,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/risk/rejections")
async def list_risk_rejections(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    service = request.app.state.risk_backtest_service
    return service.list_risk_rejections(limit=limit)


@router.post("/backtest/run")
async def run_backtest(body: BacktestRunRequest, request: Request) -> dict:
    service = request.app.state.risk_backtest_service
    try:
        return service.run_backtest(
            symbol=body.symbol,
            timeframe=body.timeframe,
            strategy_id=body.strategy_id,
            leverage=body.leverage,
            sizing_mode=body.sizing_mode,
            starting_equity_inr=body.starting_equity_inr,
            fixed_margin_pct=body.fixed_margin_pct,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/backtest/runs")
async def list_backtest_runs(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    service = request.app.state.risk_backtest_service
    return service.list_backtest_runs(limit=limit)
