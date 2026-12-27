from __future__ import annotations

from fastapi import APIRouter, Request

router = APIRouter(prefix="/api/v1", tags=["research-and-system-audit"])


@router.get("/research/advanced-strategies")
async def advanced_strategy_research(request: Request) -> dict:
    return request.app.state.research_report_service.advanced_strategies()


@router.get("/system/audit")
async def system_audit_report(request: Request) -> dict:
    return request.app.state.research_report_service.system_audit()
