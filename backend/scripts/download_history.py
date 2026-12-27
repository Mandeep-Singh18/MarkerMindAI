"""CLI script to discover Delta Exchange India contracts and download historical candles."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.adapters.delta import DeltaAdapter
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.collector import HistoricalCollector
from app.storage.database import create_db_engine, create_session_factory, init_db
from app.storage.parquet_store import ParquetStore


async def run_download(
    symbols: list[str],
    timeframes: list[str],
    lookback_candles: int,
    incremental: bool,
) -> dict:
    settings = get_settings()
    configure_logging(settings.log_level)

    engine = create_db_engine(settings.database_url)
    init_db(engine)
    session_factory = create_session_factory(engine)
    parquet_store = ParquetStore(settings.parquet_root)
    adapter = DeltaAdapter(settings)
    collector = HistoricalCollector(settings, adapter, session_factory, parquet_store)

    summary: dict = {"products": [], "tickers": [], "candles": []}
    try:
        products = await collector.sync_products(symbols)
        summary["products"] = [
            {
                "symbol": p.symbol,
                "product_id": p.exchange_product_id,
                "contract_value": p.contract_value,
                "tick_size": p.tick_size,
                "max_leverage": p.max_leverage,
                "initial_margin_pct": p.initial_margin_pct,
                "maintenance_margin_pct": p.maintenance_margin_pct,
                "taker_fee_rate": p.taker_fee_rate,
                "maker_fee_rate": p.maker_fee_rate,
            }
            for p in products
        ]

        for sym in symbols:
            ticker = await collector.capture_ticker(sym)
            summary["tickers"].append(
                {
                    "symbol": ticker.symbol,
                    "last_price": ticker.last_price,
                    "mark_price": ticker.mark_price,
                    "spot_price": ticker.spot_price,
                    "funding_rate": ticker.funding_rate,
                    "open_interest": ticker.open_interest,
                    "spread_bps": ticker.spread_bps,
                }
            )
            for tf in timeframes:
                result = await collector.sync_candles(
                    symbol=sym,
                    timeframe=tf,
                    lookback_candles=lookback_candles,
                    incremental=incremental,
                )
                summary["candles"].append(
                    {
                        "symbol": result.symbol,
                        "timeframe": result.timeframe,
                        "fetched": result.fetched_count,
                        "inserted": result.inserted_count,
                        "updated": result.updated_count,
                        "valid": result.validation.valid_count,
                        "rejected": result.validation.rejected_count,
                        "duplicates": result.validation.duplicate_count,
                        "missing": result.validation.missing_candle_count,
                        "is_valid": result.validation.is_valid,
                        "is_stale": result.validation.is_stale,
                        "raw_parquet": result.raw_parquet_path,
                        "processed_parquet": result.processed_parquet_path,
                    }
                )
    finally:
        await adapter.aclose()
        engine.dispose()

    return summary


def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="MarketMind AI — Delta historical data downloader")
    parser.add_argument(
        "--symbols",
        default=",".join(settings.tracked_symbol_list),
        help="Comma-separated symbols (default: BTCUSD,XAUTUSD)",
    )
    parser.add_argument(
        "--timeframes",
        default="15m,1h,4h,1d",
        help="Comma-separated timeframes (default: 15m,1h,4h,1d)",
    )
    parser.add_argument(
        "--lookback",
        type=int,
        default=200,
        help="Number of historical candles to download on initial sync",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Force non-incremental lookback download",
    )
    args = parser.parse_args()

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    timeframes = [t.strip() for t in args.timeframes.split(",") if t.strip()]

    summary = asyncio.run(
        run_download(
            symbols=symbols,
            timeframes=timeframes,
            lookback_candles=args.lookback,
            incremental=not args.full,
        )
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
