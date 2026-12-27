"""CLI script to sync Binance USD-M public klines (isolated Parquet) and print live benchmark JSON."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.adapters.binance import BinanceAdapter
from app.adapters.delta import DeltaAdapter
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.benchmark_service import FeedBenchmarkService
from app.storage.database import create_db_engine, create_session_factory, init_db


async def run() -> dict:
    settings = get_settings()
    configure_logging("WARNING")
    engine = create_db_engine(settings.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)
    delta_adapter = DeltaAdapter(settings)
    binance_adapter = BinanceAdapter(settings)
    service = FeedBenchmarkService(settings, delta_adapter, binance_adapter, session_factory)

    try:
        sync_summary = await service.sync_binance_history(
            timeframes=["15m", "1h", "4h", "1d"],
            lookback_candles=200,
        )
        overview = await service.get_overview(correlation_timeframe="1h")
        health = await service.get_health()
        return {
            "sync_summary": sync_summary,
            "benchmark_overview": overview,
            "benchmark_health": health,
        }
    finally:
        await delta_adapter.aclose()
        await binance_adapter.aclose()
        engine.dispose()


if __name__ == "__main__":
    data = asyncio.run(run())
    print(json.dumps(data, indent=2, default=str))
