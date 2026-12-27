from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.adapters.delta import DeltaAPIError
from app.schemas.market import Timeframe

router = APIRouter(prefix="/api/v1", tags=["market"])


@router.get("/products")
async def list_products(request: Request) -> dict:
    service = request.app.state.market_service
    products = service.list_products()
    return {
        "count": len(products),
        "products": products,
    }


@router.get("/tickers/{symbol}")
async def get_ticker(
    symbol: str,
    request: Request,
    refresh: bool = Query(default=True, description="Fetch live ticker from Delta Exchange India"),
) -> dict:
    sym = symbol.upper()
    settings = request.app.state.settings
    if sym not in settings.tracked_symbol_list:
        raise HTTPException(status_code=404, detail=f"Symbol '{sym}' is not in tracked instruments.")

    collector = request.app.state.collector
    service = request.app.state.market_service

    if refresh:
        try:
            ticker = await collector.capture_ticker(sym)
            return ticker.model_dump(mode="json")
        except DeltaAPIError as exc:
            cached = service.get_latest_ticker_from_db(sym)
            if cached is not None:
                payload = cached.model_dump(mode="json")
                payload["warning"] = f"Returned cached ticker because live fetch failed: {exc}"
                return payload
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    cached = service.get_latest_ticker_from_db(sym)
    if cached is None:
        raise HTTPException(status_code=404, detail=f"No cached ticker available for '{sym}'.")
    return cached.model_dump(mode="json")


@router.get("/candles/{symbol}")
async def get_candles(
    symbol: str,
    request: Request,
    timeframe: str = Query(default="1h", description="One of: 1m, 15m, 1h, 4h, 1d"),
    limit: int = Query(default=200, ge=1, le=2000),
) -> dict:
    sym = symbol.upper()
    try:
        tf = Timeframe(timeframe)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported timeframe '{timeframe}'. Supported: {[t.value for t in Timeframe]}",
        ) from exc

    service = request.app.state.market_service
    candles = service.get_candles(sym, tf.value, limit=limit)
    return {
        "symbol": sym,
        "timeframe": tf.value,
        "count": len(candles),
        "candles": [c.model_dump(mode="json") for c in candles],
    }


@router.get("/overview")
async def get_overview(
    request: Request,
    timeframe: str = Query(default="1h"),
    candle_limit: int = Query(default=120, ge=1, le=1000),
) -> dict:
    """Combined Phase 1 endpoint returning products, latest tickers, candles, and data health."""
    settings = request.app.state.settings
    service = request.app.state.market_service
    collector = request.app.state.collector

    try:
        tf = Timeframe(timeframe)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported timeframe '{timeframe}'.",
        ) from exc

    products = {p["symbol"]: p for p in service.list_products()}
    instruments = []
    for sym in settings.tracked_symbol_list:
        ticker_data = None
        ticker_error = None
        try:
            ticker = await collector.capture_ticker(sym)
            ticker_data = ticker.model_dump(mode="json")
        except Exception as exc:
            ticker_error = str(exc)
            cached = service.get_latest_ticker_from_db(sym)
            if cached is not None:
                ticker_data = cached.model_dump(mode="json")

        candles = service.get_candles(sym, tf.value, limit=candle_limit)
        instruments.append(
            {
                "symbol": sym,
                "product": products.get(sym),
                "ticker": ticker_data,
                "ticker_error": ticker_error,
                "candles": [c.model_dump(mode="json") for c in candles],
            }
        )

    health = await service.get_data_health()
    return {
        "paper_trading_only": settings.paper_trading_only,
        "real_order_placement_enabled": settings.real_order_placement_enabled,
        "default_paper_leverage": settings.default_paper_leverage,
        "leverage_research_scenarios": settings.leverage_scenario_list,
        "virtual_account_balance_inr": settings.virtual_account_balance_inr,
        "timeframe": tf.value,
        "instruments": instruments,
        "data_health": health,
    }


@router.post("/sync")
async def trigger_sync(
    request: Request,
    timeframe: str = Query(default="1h"),
    lookback_candles: int = Query(default=200, ge=10, le=2000),
    incremental: bool = Query(default=True),
) -> dict:
    """Trigger product discovery and historical candle download + validation."""
    settings = request.app.state.settings
    collector = request.app.state.collector

    try:
        tf = Timeframe(timeframe)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported timeframe '{timeframe}'.",
        ) from exc

    try:
        products = await collector.sync_products(settings.tracked_symbol_list)
        results = []
        for sym in settings.tracked_symbol_list:
            res = await collector.sync_candles(
                symbol=sym,
                timeframe=tf.value,
                lookback_candles=lookback_candles,
                incremental=incremental,
            )
            results.append(res.model_dump(mode="json"))
        return {
            "products_synced": len(products),
            "results": results,
        }
    except DeltaAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
