from __future__ import annotations

from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.scalping.execution_model import ExecutionConfig

router = APIRouter(prefix="/api/v1/scalping", tags=["scalping-research-quarantine"])


class ScalpingRunRequest(BaseModel):
    symbol: Literal["BTCUSD", "XAUTUSD"] = "BTCUSD"
    starting_equity_inr: Decimal = Field(default=Decimal("9000"), gt=0, le=Decimal("10000000"))
    spread_bps: Decimal = Field(default=Decimal("2"), ge=0, le=Decimal("100"))
    latency_ms: int = Field(default=250, ge=100, le=500)
    slippage_bps: Decimal = Field(default=Decimal("2"), ge=0, le=Decimal("100"))
    order_expiry_bars: int = Field(default=2, ge=1, le=10)
    volume_participation_rate: Decimal = Field(default=Decimal("0.01"), gt=0, le=1)
    max_fill_fraction_per_bar: Decimal = Field(default=Decimal("0.50"), gt=0, le=1)

    def execution_config(self) -> ExecutionConfig:
        return ExecutionConfig(
            spread_bps=self.spread_bps,
            latency_ms=self.latency_ms,
            slippage_bps=self.slippage_bps,
            order_expiry_bars=self.order_expiry_bars,
            volume_participation_rate=self.volume_participation_rate,
            max_fill_fraction_per_bar=self.max_fill_fraction_per_bar,
        )


@router.post("/run")
async def run_scalping_experiment(body: ScalpingRunRequest, request: Request) -> dict:
    try:
        return await run_in_threadpool(
            request.app.state.scalping_service.run,
            symbol=body.symbol,
            starting_equity_inr=body.starting_equity_inr,
            execution_config=body.execution_config(),
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/runs")
async def list_scalping_runs(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    return request.app.state.scalping_service.list_runs(limit=limit)


@router.get("/compare")
async def compare_scalping_runs(
    request: Request,
    symbol: Literal["BTCUSD", "XAUTUSD"] = Query(default="BTCUSD"),
    sizing_mode: Literal["risk_sized", "fixed_margin_test"] = Query(default="fixed_margin_test"),
    strategy_id: Literal["scalp_momentum_burst", "scalp_micro_reversion"] = Query(
        default="scalp_momentum_burst"
    ),
) -> dict:
    try:
        return request.app.state.scalping_service.compare(
            symbol=symbol,
            sizing_mode=sizing_mode,
            strategy_id=strategy_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
