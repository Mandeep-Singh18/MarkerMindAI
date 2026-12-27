"""CLI dataset exporter: DuckDB versioned Parquet snapshot + SHA-256 manifest JSON."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import get_settings
from app.services.data_quality_service import DataQualityService


def main() -> None:
    parser = argparse.ArgumentParser(description="MarketMind AI — Versioned Dataset Exporter")
    parser.add_argument("--exchange", default="delta_india", help="delta_india or binance_usdm")
    parser.add_argument("--symbol", default="BTCUSD", help="Symbol to export")
    parser.add_argument("--timeframe", default="1h", help="Timeframe to export")
    parser.add_argument("--version", default=None, help="Optional explicit version label")
    args = parser.parse_args()

    settings = get_settings()
    service = DataQualityService(settings)
    manifest = service.export_dataset(
        exchange=args.exchange,
        symbol=args.symbol,
        timeframe=args.timeframe,
        version=args.version,
    )
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
