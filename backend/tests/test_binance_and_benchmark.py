from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from app.adapters.binance import BinanceAdapter, ms_to_utc
from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.main import create_app
from app.schemas.benchmark import CRYPTO_GOLD_USDT_WARNING
from app.services.benchmark_service import (
    compute_basis_decimal,
    compute_funding_comparison_decimal,
)
from app.storage.models import CandleRecord


def _sample_binance_transport(
    include_paxg: bool = True,
    skew_seconds: int = 0,
) -> httpx.MockTransport:
    now_ms = int((datetime.now(timezone.utc) - timedelta(seconds=skew_seconds)).timestamp() * 1000)
    base_hour_ms = int(
        datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0).timestamp() * 1000
    )

    symbols = [
        {
            "symbol": "BTCUSDT",
            "status": "TRADING",
            "contractType": "PERPETUAL",
            "baseAsset": "BTC",
            "quoteAsset": "USDT",
            "marginAsset": "USDT",
            "pricePrecision": 2,
            "quantityPrecision": 3,
            "maintMarginPercent": "0.5",
            "requiredMarginPercent": "1.0",
            "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.10"}],
        },
        {
            "symbol": "XAUTUSDT",
            "status": "TRADING",
            "contractType": "PERPETUAL",
            "baseAsset": "XAUT",
            "quoteAsset": "USDT",
            "marginAsset": "USDT",
            "pricePrecision": 2,
            "quantityPrecision": 3,
            "maintMarginPercent": "1.0",
            "requiredMarginPercent": "2.0",
            "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.01"}],
        },
    ]
    if include_paxg:
        symbols.append(
            {
                "symbol": "PAXGUSDT",
                "status": "TRADING",
                "contractType": "PERPETUAL",
                "baseAsset": "PAXG",
                "quoteAsset": "USDT",
                "marginAsset": "USDT",
                "pricePrecision": 4,
                "quantityPrecision": 3,
                "maintMarginPercent": "1.0",
                "requiredMarginPercent": "2.0",
                "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.01"}],
            }
        )

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        sym = request.url.params.get("symbol", "BTCUSDT").upper()

        if path == "/fapi/v1/time":
            return httpx.Response(200, json={"serverTime": now_ms})
        if path == "/fapi/v1/exchangeInfo":
            return httpx.Response(200, json={"symbols": symbols})
        if path == "/fapi/v1/premiumIndex":
            mark = "49320.00" if sym == "BTCUSDT" else ("3624.30" if sym == "XAUTUSDT" else "3613.70")
            idx = "49330.00" if sym == "BTCUSDT" else ("3624.90" if sym == "XAUTUSDT" else "3615.40")
            fr = "0.00010000" if sym == "BTCUSDT" else "0.00005000"
            return httpx.Response(
                200,
                json={
                    "symbol": sym,
                    "markPrice": mark,
                    "indexPrice": idx,
                    "lastFundingRate": fr,
                    "nextFundingTime": now_ms + 3600_000,
                    "time": now_ms,
                },
            )
        if path == "/fapi/v1/ticker/bookTicker":
            bid, ask = (
                ("49319.90", "49320.10")
                if sym == "BTCUSDT"
                else (("3624.29", "3624.31") if sym == "XAUTUSDT" else ("3613.69", "3613.71"))
            )
            return httpx.Response(
                200,
                json={
                    "symbol": sym,
                    "bidPrice": bid,
                    "bidQty": "5.0",
                    "askPrice": ask,
                    "askQty": "4.0",
                    "time": now_ms,
                },
            )
        if path == "/fapi/v1/openInterest":
            oi = "116000.0" if sym == "BTCUSDT" else "11800.0"
            return httpx.Response(200, json={"symbol": sym, "openInterest": oi, "time": now_ms})
        if path == "/fapi/v1/klines":
            base = Decimal("49300.0") if sym == "BTCUSDT" else Decimal("3624.0")
            rows = [
                [
                    base_hour_ms - (i * 3600_000),
                    str(base + i),
                    str(base + i + 8),
                    str(base + i - 4),
                    str(base + i + 2),
                    "250.5",
                    base_hour_ms - (i * 3600_000) + 3599_999,
                    "1000000",
                    500,
                ]
                for i in range(4, -1, -1)
            ]
            return httpx.Response(200, json=rows)
        return httpx.Response(404, json={"msg": "not found"})

    return httpx.MockTransport(handler)


def test_ms_to_utc_conversion() -> None:
    dt = ms_to_utc(1798286400000)
    assert dt.tzinfo == timezone.utc
    assert dt.timestamp() == 1798286400.0


def test_decimal_basis_and_funding_math() -> None:
    diff, pct, bps = compute_basis_decimal(Decimal("50050.00"), Decimal("50000.00"))
    assert diff == Decimal("50.000000")
    assert pct == Decimal("0.1000")
    assert bps == Decimal("10.00")

    # Delta returns percent units ("0.02" == 0.02% == 0.0002 fraction)
    # Binance returns decimal fraction ("0.0001" == 0.01% == 0.0001 fraction)
    d8, d_ann, f_diff_8h, f_diff_ann = compute_funding_comparison_decimal(
        Decimal("0.02"), Decimal("0.0001")
    )
    assert d8 == Decimal("0.00020000")
    assert d_ann == Decimal("21.9000")  # 0.0002 * 1095 * 100
    assert f_diff_8h == Decimal("0.00010000")
    assert f_diff_ann == Decimal("10.9500")


async def test_binance_unavailable_symbol_marked_cleanly(test_settings: Settings) -> None:
    client = httpx.AsyncClient(
        base_url=test_settings.binance_usdm_rest_url,
        transport=_sample_binance_transport(include_paxg=False),
    )
    adapter = BinanceAdapter(test_settings, client=client)
    specs, unavailable = await adapter.discover_symbols(["BTCUSDT", "XAUTUSDT", "PAXGUSDT"])
    assert {s.symbol for s in specs} == {"BTCUSDT", "XAUTUSDT"}
    assert unavailable == ["PAXGUSDT"]


async def test_benchmark_endpoints_separation_and_gold_warning(
    test_settings: Settings, mock_adapter: DeltaAdapter
) -> None:
    bin_client = httpx.AsyncClient(
        base_url=test_settings.binance_usdm_rest_url,
        transport=_sample_binance_transport(include_paxg=True, skew_seconds=12),
    )
    bin_adapter = BinanceAdapter(test_settings, client=bin_client)
    app = create_app(settings=test_settings, adapter=mock_adapter, binance_adapter=bin_adapter)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # First sync Delta so ohlcv_candles holds ONLY Delta records
        r_sync = await client.post("/api/v1/sync?timeframe=1h&lookback_candles=50&incremental=false")
        assert r_sync.status_code == 200

        with app.state.session_factory() as session:
            delta_count_before = session.scalar(select(func.count(CandleRecord.id)))

        # Sync Binance isolated history
        sync_res = await app.state.benchmark_service.sync_binance_history(
            timeframes=["1h"], lookback_candles=10
        )
        assert set(sync_res["listed_symbols"]) == {"BTCUSDT", "XAUTUSDT", "PAXGUSDT"}

        # Guarantee Delta SQLite table is completely untouched by Binance sync
        with app.state.session_factory() as session:
            delta_count_after = session.scalar(select(func.count(CandleRecord.id)))
            exchanges_in_db = set(session.scalars(select(CandleRecord.exchange).distinct()).all())
        assert delta_count_after == delta_count_before
        assert exchanges_in_db == {"delta_india"}

        # Guarantee isolated Binance Parquet directories exist
        p_root = Path(test_settings.parquet_data_dir)
        assert (p_root / "raw" / "binance" / "BTCUSDT" / "1h").exists()
        assert (p_root / "processed" / "binance" / "BTCUSDT" / "1h.parquet").exists()
        assert (p_root / "processed" / "binance" / "XAUTUSDT" / "1h.parquet").exists()

        # Verify benchmark overview endpoint
        r_ov = await client.get("/api/v1/benchmark/overview?timeframe=1h")
        assert r_ov.status_code == 200
        body = r_ov.json()
        assert body["paper_trading_only"] is True
        assert body["real_order_placement_enabled"] is False
        assert body["gold_basis_warning"] == CRYPTO_GOLD_USDT_WARNING
        by_sec = {c["secondary_instrument_id"]: c for c in body["comparisons"]}

        btc = by_sec["binance_usdm:BTCUSDT"]
        assert btc["available"] is True
        assert btc["basis_bps"] is not None
        assert btc["skew_exceeds_threshold"] is True
        assert "TIMESTAMP_SKEW_GT_5S" in btc["flags"]
        assert btc["overlapping_candle_count"] == 5

        xaut = by_sec["binance_usdm:XAUTUSDT"]
        assert CRYPTO_GOLD_USDT_WARNING in xaut["warning_tags"]
        assert CRYPTO_GOLD_USDT_WARNING in xaut["flags"]

        paxg = by_sec["binance_usdm:PAXGUSDT"]
        assert CRYPTO_GOLD_USDT_WARNING in paxg["warning_tags"]

        # Verify spread endpoint
        r_sp = await client.get("/api/v1/benchmark/spread?pair=XAUT&timeframe=1h&limit=10")
        assert r_sp.status_code == 200
        sp_body = r_sp.json()
        assert sp_body["overlap_count"] == 5
        assert CRYPTO_GOLD_USDT_WARNING in sp_body["warning_tags"]
        assert len(sp_body["points"]) == 5

        # Verify health endpoint
        r_hl = await client.get("/api/v1/benchmark/health")
        assert r_hl.status_code == 200
        hl_body = r_hl.json()
        assert hl_body["status"] == "healthy"
        assert hl_body["exchanges"]["delta_india"]["status"] == "healthy"
        assert hl_body["exchanges"]["binance_usdm"]["status"] == "healthy"
