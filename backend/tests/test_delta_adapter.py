from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.adapters.delta import DeltaAdapter
from app.schemas.market import DataHealthState


async def test_delta_adapter_products_and_leverage_limits(mock_adapter: DeltaAdapter) -> None:
    products = await mock_adapter.get_products(symbols=["BTCUSD", "XAUTUSD"])
    assert len(products) == 2
    by_sym = {p.symbol: p for p in products}

    btc = by_sym["BTCUSD"]
    assert btc.exchange_product_id == 27
    assert btc.max_leverage == 200.0
    assert btc.supported_leverage_scenarios([25, 50, 75, 100, 125, 150, 175, 200]) == [
        25, 50, 75, 100, 125, 150, 175, 200
    ]

    xaut = by_sym["XAUTUSD"]
    assert xaut.exchange_product_id == 131253
    assert xaut.max_leverage == 100.0
    assert xaut.supported_leverage_scenarios([25, 50, 75, 100, 125, 150, 175, 200]) == [
        25, 50, 75, 100
    ]


async def test_delta_adapter_ticker_spread_and_basis(mock_adapter: DeltaAdapter) -> None:
    ticker = await mock_adapter.get_ticker("BTCUSD")
    assert ticker.symbol == "BTCUSD"
    assert ticker.exchange == "delta_india"
    assert ticker.spread == 0.5
    assert ticker.spread_bps is not None and ticker.spread_bps > 0
    assert ticker.basis is not None
    assert ticker.exchange_timestamp_utc.tzinfo == timezone.utc


async def test_delta_adapter_candles_sorted_ascending(mock_adapter: DeltaAdapter) -> None:
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=6)
    candles = await mock_adapter.get_historical_candles("BTCUSD", "1h", start, end)
    assert len(candles) == 5
    timestamps = [c.timestamp_utc for c in candles]
    assert timestamps == sorted(timestamps)


async def test_delta_adapter_health_check(mock_adapter: DeltaAdapter) -> None:
    health = await mock_adapter.health_check()
    assert health.status == DataHealthState.HEALTHY
    assert health.latency_ms is not None
