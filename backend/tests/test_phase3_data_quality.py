from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd

from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.main import create_app
from app.services.data_quality_service import DataQualityService, analyze_candle_gaps
from scripts.record_tape import compute_backoff_seconds, normalize_ws_message


async def test_multi_chunk_1m_pagination(test_settings: Settings) -> None:
    calls: list[tuple[int, int]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/history/candles":
            start = int(request.url.params["start"])
            end = int(request.url.params["end"])
            calls.append((start, end))
            # Return 2 candles per chunk: chunk start and chunk end - 60
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "result": [
                        {"time": start, "open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 10.0},
                        {"time": end - 60, "open": 101.0, "high": 103.0, "low": 100.0, "close": 102.0, "volume": 12.0},
                    ],
                },
            )
        return httpx.Response(404)

    client = httpx.AsyncClient(base_url=test_settings.delta_rest_url, transport=httpx.MockTransport(handler))
    adapter = DeltaAdapter(test_settings, client=client)

    end = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    start = end - timedelta(minutes=2500)  # Exceeds 2,000-candle chunk cap
    candles = await adapter.get_historical_candles("BTCUSD", "1m", start, end)

    assert len(calls) >= 2
    assert len(candles) == len(calls) * 2
    timestamps = [c.timestamp_utc for c in candles]
    assert timestamps == sorted(timestamps)


def test_gap_detection_simulated_weekend_and_non_aligned() -> None:
    # Friday 22:00 UTC -> Monday 00:00 UTC (simulated weekend break) + 1 duplicate + 1 non-aligned bar
    fri_22 = datetime(2026, 12, 18, 22, 0, tzinfo=timezone.utc)
    fri_23 = datetime(2026, 12, 18, 23, 0, tzinfo=timezone.utc)
    mon_00 = datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc)
    non_aligned = datetime(2026, 12, 21, 0, 17, tzinfo=timezone.utc)

    gaps, dupes, bad_align = analyze_candle_gaps([fri_22, fri_23, fri_23, mon_00, non_aligned], "1h")
    assert dupes == 1
    assert bad_align == 1
    assert len(gaps) == 1  # mon_00 -> mon_00:17 is < 1h step; only the 48h weekend gap counts
    weekend_gap = gaps[0]
    assert weekend_gap["crosses_weekend"] is True
    assert weekend_gap["missing_bars"] == 48  # Sat 00:00..Sun 23:00 (48 hourly bars)
    assert weekend_gap["start_ist"].endswith("+05:30")


def test_duckdb_export_and_sha256_manifest(test_settings: Settings) -> None:
    p_root = Path(test_settings.parquet_data_dir)
    src_dir = p_root / "processed" / "delta_india" / "BTCUSD"
    src_dir.mkdir(parents=True, exist_ok=True)
    base = datetime(2026, 12, 26, 10, 0, tzinfo=timezone.utc)
    df = pd.DataFrame(
        [
            {
                "exchange": "delta_india",
                "symbol": "BTCUSD",
                "timeframe": "1h",
                "timestamp_utc": pd.Timestamp(base + timedelta(hours=i)),
                "open": 50000.0 + i,
                "high": 50010.0 + i,
                "low": 49990.0 + i,
                "close": 50005.0 + i,
                "volume": 100.0,
                "source": "delta_rest_history_candles",
            }
            for i in range(4)
        ]
    )
    df.to_parquet(src_dir / "1h.parquet", index=False)

    service = DataQualityService(test_settings)
    manifest = service.export_dataset("delta_india", "BTCUSD", "1h", version="vtest")
    assert manifest["row_count"] == 4
    exported = Path(manifest["exported_parquet"])
    assert exported.exists()
    actual_sha = hashlib.sha256(exported.read_bytes()).hexdigest()
    assert manifest["sha256"] == actual_sha

    listed = service.list_exports()
    assert listed["count"] == 1
    assert listed["exports"][0]["export_id"] == "delta_india_BTCUSD_1h_vtest"


async def test_data_quality_api_endpoints(test_settings: Settings, mock_adapter: DeltaAdapter) -> None:
    app = create_app(settings=test_settings, adapter=mock_adapter)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_sync = await client.post("/api/v1/sync?timeframe=1h&lookback_candles=50&incremental=false")
        assert r_sync.status_code == 200

        r_q = await client.get("/api/v1/data/quality")
        assert r_q.status_code == 200
        q_body = r_q.json()
        assert q_body["series_count"] == 2
        assert q_body["paper_trading_only"] is True
        assert q_body["real_order_placement_enabled"] is False

        r_g = await client.get("/api/v1/data/gaps?symbol=XAUTUSD&timeframe=1h")
        assert r_g.status_code == 200
        assert r_g.json()["found"] is True

        r_e = await client.get("/api/v1/data/exports")
        assert r_e.status_code == 200
        assert "exports" in r_e.json()


def test_tape_recorder_normalization_and_backoff() -> None:
    sub_ack = json.dumps({"type": "subscriptions", "channels": []})
    assert normalize_ws_message(sub_ack) is None

    trade = json.dumps(
        {
            "type": "all_trades",
            "symbol": "BTCUSD",
            "price": "49350.0",
            "size": 10,
            "timestamp": 1798290830825287,
        }
    )
    norm = normalize_ws_message(trade)
    assert norm is not None
    assert norm["exchange"] == "delta_india"
    assert norm["channel"] == "all_trades"
    assert norm["symbol"] == "BTCUSD"
    assert norm["exchange_timestamp_utc"].endswith("+00:00")

    assert compute_backoff_seconds(1) == 1.0
    assert compute_backoff_seconds(2) == 2.0
    assert compute_backoff_seconds(3) == 4.0
    assert compute_backoff_seconds(10, cap=30.0) == 30.0
