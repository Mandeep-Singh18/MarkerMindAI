from __future__ import annotations

import httpx


async def test_health_and_sync_and_overview_flow(test_app) -> None:
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Health endpoint
        r = await client.get("/api/v1/health")
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == "ok"
        assert body["paper_trading_only"] is True
        assert body["real_order_placement_enabled"] is False

        # 2. Sync products & historical candles
        r_sync = await client.post("/api/v1/sync?timeframe=1h&lookback_candles=50&incremental=false")
        assert r_sync.status_code == 200
        sync_body = r_sync.json()
        assert sync_body["products_synced"] == 2
        assert len(sync_body["results"]) == 2
        for res in sync_body["results"]:
            assert res["inserted_count"] == 5
            assert res["validation"]["is_valid"] is True
            assert res["raw_parquet_path"] is not None
            assert res["processed_parquet_path"] is not None

        # 3. Incremental re-sync must not duplicate candles
        r_sync2 = await client.post("/api/v1/sync?timeframe=1h&lookback_candles=50&incremental=true")
        assert r_sync2.status_code == 200
        for res in r_sync2.json()["results"]:
            assert res["inserted_count"] == 0

        # 4. Products endpoint surfaces real leverage limits
        r_prod = await client.get("/api/v1/products")
        assert r_prod.status_code == 200
        prods = {p["symbol"]: p for p in r_prod.json()["products"]}
        assert prods["BTCUSD"]["supported_leverage_scenarios"] == [25, 50, 75, 100, 125, 150, 175, 200]
        assert prods["XAUTUSD"]["supported_leverage_scenarios"] == [25, 50, 75, 100]

        # 5. Candles endpoint
        r_candles = await client.get("/api/v1/candles/BTCUSD?timeframe=1h&limit=10")
        assert r_candles.status_code == 200
        assert r_candles.json()["count"] == 5

        # 6. Overview endpoint
        r_ov = await client.get("/api/v1/overview?timeframe=1h&candle_limit=10")
        assert r_ov.status_code == 200
        ov = r_ov.json()
        assert ov["paper_trading_only"] is True
        assert len(ov["instruments"]) == 2
        assert ov["data_health"]["status"] == "healthy"
        assert ov["data_health"]["products_cached"] == 2
        assert len(ov["data_health"]["datasets"]) == 2

        # 7. DuckDB query reads processed Parquet
        rows = test_app.state.parquet_store.query_candles_duckdb("delta_india", "BTCUSD", "1h", limit=10)
        assert len(rows) == 5
