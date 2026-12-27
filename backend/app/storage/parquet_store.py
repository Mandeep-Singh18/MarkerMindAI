from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from app.schemas.market import Candle


class ParquetStore:
    """Stores raw and processed market data separately in Parquet/JSON format with DuckDB querying."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir
        self.raw_dir = root_dir / "raw"
        self.processed_dir = root_dir / "processed"
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        self.processed_dir.mkdir(parents=True, exist_ok=True)

    def save_raw_json(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        raw_rows: list[dict[str, Any]],
        source_env: str = "live_public",
        endpoint: str = "/v2/history/candles",
    ) -> str | None:
        """Persist raw API payload rows as JSON with provenance metadata."""
        if not raw_rows:
            return None
        target_dir = self.raw_dir / exchange / symbol.upper() / timeframe
        target_dir.mkdir(parents=True, exist_ok=True)
        fetched_at = datetime.now(timezone.utc)
        stamp = fetched_at.strftime("%Y%m%dT%H%M%SZ")
        out_path = target_dir / f"candles_raw_{stamp}.json"
        envelope = {
            "provenance": {
                "exchange": exchange,
                "symbol": symbol.upper(),
                "timeframe": timeframe,
                "source_env": source_env,
                "endpoint": endpoint,
                "fetched_at_utc": fetched_at.isoformat(),
                "row_count": len(raw_rows),
            },
            "rows": raw_rows,
        }
        out_path.write_text(json.dumps(envelope, default=str), encoding="utf-8")
        return str(out_path)

    def save_raw_candles(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        raw_rows: list[dict[str, Any]],
    ) -> str | None:
        if not raw_rows:
            return None
        target_dir = self.raw_dir / exchange / symbol.upper() / timeframe
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out_path = target_dir / f"candles_raw_{stamp}.parquet"
        df = pd.DataFrame(raw_rows)
        df["ingested_at_utc"] = datetime.now(timezone.utc).isoformat()
        df["exchange"] = exchange
        df["symbol"] = symbol.upper()
        df["timeframe"] = timeframe
        df.to_parquet(out_path, index=False)
        return str(out_path)

    def save_processed_candles(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        candles: list[Candle],
    ) -> str | None:
        """Merge validated candles into the canonical processed Parquet dataset without duplicates."""
        if not candles:
            return None
        target_dir = self.processed_dir / exchange / symbol.upper()
        target_dir.mkdir(parents=True, exist_ok=True)
        out_path = target_dir / f"{timeframe}.parquet"

        new_df = pd.DataFrame(
            [
                {
                    "exchange": c.exchange,
                    "symbol": c.symbol,
                    "timeframe": c.timeframe,
                    "timestamp_utc": pd.Timestamp(c.timestamp_utc).tz_convert("UTC"),
                    "open": c.open,
                    "high": c.high,
                    "low": c.low,
                    "close": c.close,
                    "volume": c.volume,
                    "source": c.source,
                }
                for c in candles
            ]
        )

        if out_path.exists():
            existing_df = pd.read_parquet(out_path)
            existing_df["timestamp_utc"] = pd.to_datetime(existing_df["timestamp_utc"], utc=True)
            combined = pd.concat([existing_df, new_df], ignore_index=True)
            combined = (
                combined.sort_values("timestamp_utc")
                .drop_duplicates(subset=["exchange", "symbol", "timeframe", "timestamp_utc"], keep="last")
                .reset_index(drop=True)
            )
        else:
            combined = (
                new_df.sort_values("timestamp_utc")
                .drop_duplicates(subset=["exchange", "symbol", "timeframe", "timestamp_utc"], keep="last")
                .reset_index(drop=True)
            )

        combined.to_parquet(out_path, index=False)
        return str(out_path)

    def query_candles_duckdb(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        path = self.processed_dir / exchange / symbol.upper() / f"{timeframe}.parquet"
        if not path.exists():
            return []
        con = duckdb.connect(database=":memory:")
        try:
            query = """
                SELECT exchange, symbol, timeframe, timestamp_utc, open, high, low, close, volume, source
                FROM read_parquet(?)
                ORDER BY timestamp_utc DESC
                LIMIT ?
            """
            rows = con.execute(query, [str(path), limit]).fetchdf()
            rows = rows.sort_values("timestamp_utc").reset_index(drop=True)
            return rows.to_dict(orient="records")
        finally:
            con.close()
