from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
from fastapi.testclient import TestClient

from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.main import create_app
from app.schemas.live import LiveStatus
from app.services.live_monitor import (
    DeltaLiveMonitor,
    compute_freshness,
    compute_reconnect_backoff,
    parse_delta_timestamp_utc,
)


def test_parse_delta_timestamp_microseconds() -> None:
    dt = parse_delta_timestamp_utc(1798290830825287)
    assert dt.tzinfo == timezone.utc
    assert abs(dt.timestamp() - 1798290830.825287) < 0.001


def test_reconnect_backoff_bounded_jitter() -> None:
    assert compute_reconnect_backoff(1, base=1.0, cap=30.0, jitter=0.0) == 1.0
    assert compute_reconnect_backoff(2, base=1.0, cap=30.0, jitter=0.0) == 2.0
    assert compute_reconnect_backoff(6, base=1.0, cap=30.0, jitter=0.0) == 30.0
    val = compute_reconnect_backoff(3, base=1.0, cap=30.0, jitter=0.25)
    assert 3.0 <= val <= 5.0


def test_compute_freshness_states() -> None:
    now = datetime(2026, 12, 26, 14, 0, 0, tzinfo=timezone.utc)
    age, status = compute_freshness(None, 15.0, now)
    assert age is None and status == LiveStatus.DISCONNECTED

    age_live, status_live = compute_freshness(now - timedelta(seconds=3), 15.0, now)
    assert age_live == 3.0 and status_live == LiveStatus.LIVE

    age_stale, status_stale = compute_freshness(now - timedelta(seconds=25), 15.0, now)
    assert age_stale == 25.0 and status_stale == LiveStatus.STALE


async def test_ws_payload_normalization_and_rest_fallback(
    test_settings: Settings, mock_adapter: DeltaAdapter
) -> None:
    monitor = DeltaLiveMonitor(test_settings, mock_adapter, stale_after_seconds=10.0)

    # Initial state is DISCONNECTED
    snap0 = await monitor.get_snapshot()
    assert snap0.status == LiveStatus.DISCONNECTED

    # Prime via REST fallback
    await monitor.poll_rest_once()
    snap1 = await monitor.get_snapshot()
    assert snap1.status == LiveStatus.LIVE
    btc = snap1.instruments["BTCUSD"]
    assert btc.source == "rest_fallback"
    assert btc.mark_price is not None
    assert btc.spread_bps is not None
    assert btc.mark_index_basis is not None
    assert btc.funding_rate_8h_fraction is not None

    # Apply live WS subscriptions ack & trade frame
    await monitor.apply_ws_payload(
        {
            "type": "subscriptions",
            "channels": [
                {"name": "trades", "symbols": ["BTCUSD", "XAUTUSD"]},
                {"name": "l2_orderbook", "error": "subscription forbidden on this invalid channel"},
            ],
        }
    )
    now_us = int(datetime.now(timezone.utc).timestamp() * 1_000_000)
    updated = await monitor.apply_ws_payload(
        {
            "type": "trades",
            "symbol": "BTCUSD",
            "price": "49450.5",
            "size": "12",
            "buyer_role": "taker",
            "timestamp": now_us,
            "sequence_no": 42,
        }
    )
    assert updated == "BTCUSD"

    snap2 = await monitor.get_snapshot()
    assert snap2.ws_health.accepted_channels == ["trades"]
    assert len(snap2.ws_health.rejected_channels) == 1
    assert snap2.instruments["BTCUSD"].last_price == Decimal("49450.5")
    assert snap2.instruments["BTCUSD"].sequence_id == 42


async def test_live_snapshot_and_ws_stream_endpoints(
    test_settings: Settings, mock_adapter: DeltaAdapter
) -> None:
    app = create_app(settings=test_settings, adapter=mock_adapter)
    await app.state.live_monitor.poll_rest_once()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/v1/live/snapshot")
        assert r.status_code == 200
        body = r.json()
        assert body["paper_trading_only"] is True
        assert body["real_order_placement_enabled"] is False
        assert "BTCUSD" in body["instruments"]
        assert "XAUTUSD" in body["instruments"]
        assert body["instruments"]["BTCUSD"]["status"] == "LIVE"
        assert body["instruments"]["BTCUSD"]["source"] == "rest_fallback"

    with TestClient(app) as tc:
        with tc.websocket_connect("/api/v1/live/stream") as ws:
            msg = ws.receive_json()
            assert msg["paper_trading_only"] is True
            assert "BTCUSD" in msg["instruments"]
            assert "XAUTUSD" in msg["instruments"]
