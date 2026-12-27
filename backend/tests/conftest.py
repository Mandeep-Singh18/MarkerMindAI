from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.main import create_app


def sample_delta_products() -> list[dict[str, Any]]:
    return [
        {
            "id": 27,
            "symbol": "BTCUSD",
            "contract_type": "perpetual_futures",
            "state": "live",
            "description": "Bitcoin Perpetual futures",
            "contract_value": "0.001",
            "tick_size": "0.5",
            "initial_margin": "0.5",
            "maintenance_margin": "0.25",
            "default_leverage": "200.0",
            "max_leverage_notional": "100000",
            "taker_commission_rate": "0.0005",
            "maker_commission_rate": "0.0002",
            "funding_method": "mark_price",
            "position_size_limit": 125000,
            "impact_size": 10000,
            "underlying_asset": {"symbol": "BTC"},
            "quoting_asset": {"symbol": "USD"},
            "settling_asset": {"symbol": "USD"},
        },
        {
            "id": 131253,
            "symbol": "XAUTUSD",
            "contract_type": "perpetual_futures",
            "state": "live",
            "description": "Tether Gold Token perpetual future",
            "contract_value": "0.001",
            "tick_size": "0.01",
            "initial_margin": "1",
            "maintenance_margin": "0.5",
            "default_leverage": "100.0",
            "max_leverage_notional": "50000",
            "taker_commission_rate": "0.0001",
            "maker_commission_rate": "0.0001",
            "funding_method": "mark_price",
            "position_size_limit": 52000,
            "impact_size": 2500,
            "underlying_asset": {"symbol": "XAUT"},
            "quoting_asset": {"symbol": "USD"},
            "settling_asset": {"symbol": "USD"},
        },
    ]


def sample_delta_ticker(symbol: str) -> dict[str, Any]:
    now_us = int(datetime.now(timezone.utc).timestamp() * 1_000_000)
    if symbol == "BTCUSD":
        return {
            "product_id": 27,
            "symbol": "BTCUSD",
            "close": 49373.5,
            "mark_price": "49373.02",
            "spot_price": "49400.70",
            "open": 49687.0,
            "high": 50247.0,
            "low": 48656.0,
            "volume": 22096.45,
            "turnover_usd": 1090530879.68,
            "oi": "1008.1050",
            "oi_value_usd": "49801092.67",
            "funding_rate": "-0.000204",
            "quotes": {
                "best_bid": "49373.5",
                "best_ask": "49374.0",
                "bid_size": "1438",
                "ask_size": "3250",
            },
            "timestamp": now_us,
        }
    return {
        "product_id": 131253,
        "symbol": "XAUTUSD",
        "close": 3628.21,
        "mark_price": "3628.22",
        "spot_price": "3624.89",
        "open": 3625.01,
        "high": 3629.28,
        "low": 3624.54,
        "volume": 4376.44,
        "turnover_usd": 15874635.45,
        "oi": "10747.0530",
        "oi_value_usd": "38956906.44",
        "funding_rate": "0.005",
        "quotes": {
            "best_bid": "3628.21",
            "best_ask": "3628.23",
            "bid_size": "3313",
            "ask_size": "9221",
        },
        "timestamp": now_us,
    }


def sample_delta_candles(symbol: str) -> list[dict[str, Any]]:
    base_ts = int(datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0).timestamp())
    base_price = 49300.0 if symbol == "BTCUSD" else 3628.0
    # Returned newest-first like real Delta API
    return [
        {
            "time": base_ts - (i * 3600),
            "open": base_price + i,
            "high": base_price + i + 10.0,
            "low": base_price + i - 5.0,
            "close": base_price + i + 3.0,
            "volume": 1000.0 + i * 50.0,
        }
        for i in range(5)
    ]


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="test",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        parquet_data_dir=str(tmp_path / "parquet"),
        delta_rate_limit_rps=100.0,
    )


@pytest.fixture()
def mock_delta_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v2/products":
            return httpx.Response(200, json={"success": True, "result": sample_delta_products()})
        if path.startswith("/v2/tickers/"):
            sym = path.split("/")[-1].upper()
            return httpx.Response(200, json={"success": True, "result": sample_delta_ticker(sym)})
        if path == "/v2/history/candles":
            sym = request.url.params.get("symbol", "BTCUSD").upper()
            return httpx.Response(200, json={"success": True, "result": sample_delta_candles(sym)})
        return httpx.Response(404, json={"success": False, "error": "not_found"})

    return httpx.MockTransport(handler)


@pytest.fixture()
def mock_adapter(test_settings: Settings, mock_delta_transport: httpx.MockTransport) -> DeltaAdapter:
    client = httpx.AsyncClient(base_url=test_settings.delta_rest_url, transport=mock_delta_transport)
    return DeltaAdapter(test_settings, client=client)


@pytest.fixture()
def test_app(test_settings: Settings, mock_adapter: DeltaAdapter):
    return create_app(settings=test_settings, adapter=mock_adapter)
