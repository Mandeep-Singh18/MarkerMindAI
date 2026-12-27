from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd

from app.core.config import Settings
from app.schemas.market import Timeframe

IST = timezone(timedelta(hours=5, minutes=30))


def _to_ist_iso(dt_utc: datetime) -> str:
    return dt_utc.astimezone(IST).isoformat()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def analyze_candle_gaps(
    timestamps_utc: list[datetime],
    timeframe: str,
) -> tuple[list[dict[str, Any]], int, int]:
    """Compute exact missing timestamp ranges, duplicate count, and non-aligned count.

    Never fills or interpolates missing bars.
    Returns (gap_ranges, duplicate_count, non_aligned_count).
    """
    tf = Timeframe(timeframe)
    step_s = tf.seconds
    step = timedelta(seconds=step_s)

    if not timestamps_utc:
        return [], 0, 0

    normalized = [
        (ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts.astimezone(timezone.utc))
        for ts in timestamps_utc
    ]

    non_aligned = sum(1 for ts in normalized if int(ts.timestamp()) % step_s != 0)
    seen: set[datetime] = set()
    unique_sorted: list[datetime] = []
    duplicates = 0
    for ts in normalized:
        if ts in seen:
            duplicates += 1
        else:
            seen.add(ts)
            unique_sorted.append(ts)
    unique_sorted.sort()

    gaps: list[dict[str, Any]] = []
    for prev, curr in zip(unique_sorted, unique_sorted[1:]):
        delta = curr - prev
        if delta > step:
            missing_bars = int(delta.total_seconds() // step_s) - 1
            if missing_bars <= 0:
                continue
            gap_start = prev + step
            gap_end = curr - step
            crosses_weekend = any(
                (gap_start + timedelta(days=d)).weekday() in (5, 6)
                for d in range(max(1, int(delta.total_seconds() // 86400) + 1))
            )
            gaps.append(
                {
                    "start_utc": gap_start.isoformat(),
                    "end_utc": gap_end.isoformat(),
                    "start_ist": _to_ist_iso(gap_start),
                    "end_ist": _to_ist_iso(gap_end),
                    "missing_bars": missing_bars,
                    "duration_minutes": round((missing_bars * step_s) / 60.0, 2),
                    "utc_weekday_start": gap_start.strftime("%A"),
                    "crosses_weekend": crosses_weekend,
                }
            )
    return gaps, duplicates, non_aligned


def _inspect_parquet_series(
    parquet_path: Path,
    exchange: str,
    symbol: str,
    timeframe: str,
    now_utc: datetime,
) -> dict[str, Any]:
    tf = Timeframe(timeframe)
    con = duckdb.connect(database=":memory:")
    try:
        ohlc_failures = con.execute(
            """
            SELECT COUNT(*) FROM read_parquet(?)
            WHERE open <= 0 OR high <= 0 OR low <= 0 OR close <= 0
               OR volume < 0
               OR high < low
               OR high < GREATEST(open, close)
               OR low > LEAST(open, close)
            """,
            [str(parquet_path)],
        ).fetchone()[0]
        df = con.execute(
            "SELECT timestamp_utc FROM read_parquet(?) ORDER BY timestamp_utc ASC",
            [str(parquet_path)],
        ).fetchdf()
    finally:
        con.close()

    total_bars = len(df)
    if total_bars == 0:
        return {
            "exchange": exchange,
            "symbol": symbol,
            "instrument_id": f"{exchange}:{symbol}",
            "timeframe": timeframe,
            "parquet_path": str(parquet_path),
            "earliest_utc": None,
            "latest_utc": None,
            "earliest_ist": None,
            "latest_ist": None,
            "total_bars": 0,
            "duplicate_count": 0,
            "ohlc_failure_count": 0,
            "non_aligned_count": 0,
            "missing_gap_count": 0,
            "total_missing_bars": 0,
            "weekend_gap_count": 0,
            "lag_seconds": None,
            "staleness_status": "empty",
            "gaps_sample": [],
        }

    ts_series = pd.to_datetime(df["timestamp_utc"], utc=True)
    timestamps = [t.to_pydatetime().astimezone(timezone.utc) for t in ts_series]
    gaps, dupes, non_aligned = analyze_candle_gaps(timestamps, timeframe)
    earliest = min(timestamps)
    latest = max(timestamps)
    lag_seconds = round(max(0.0, (now_utc - latest).total_seconds()), 2)
    staleness_status = "fresh" if lag_seconds <= tf.seconds * 3 else "stale"

    return {
        "exchange": exchange,
        "symbol": symbol,
        "instrument_id": f"{exchange}:{symbol}",
        "timeframe": timeframe,
        "parquet_path": str(parquet_path),
        "earliest_utc": earliest.isoformat(),
        "latest_utc": latest.isoformat(),
        "earliest_ist": _to_ist_iso(earliest),
        "latest_ist": _to_ist_iso(latest),
        "total_bars": total_bars,
        "duplicate_count": dupes,
        "ohlc_failure_count": int(ohlc_failures),
        "non_aligned_count": non_aligned,
        "missing_gap_count": len(gaps),
        "total_missing_bars": sum(g["missing_bars"] for g in gaps),
        "weekend_gap_count": sum(1 for g in gaps if g["crosses_weekend"]),
        "lag_seconds": lag_seconds,
        "staleness_status": staleness_status,
        "gaps_sample": gaps[:10],
    }


class DataQualityService:
    """Generates read-only data quality reports, gap breakdowns, and SHA-256 dataset exports."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._root = settings.parquet_root
        self._processed_dir = self._root / "processed"
        self._exports_dir = self._root / "exports"

    def _discover_processed_files(self) -> list[tuple[str, str, str, Path]]:
        items: list[tuple[str, str, str, Path]] = []
        if not self._processed_dir.exists():
            return items
        for exch_dir in sorted(self._processed_dir.iterdir()):
            if not exch_dir.is_dir():
                continue
            exchange = "binance_usdm" if exch_dir.name == "binance" else exch_dir.name
            for sym_dir in sorted(exch_dir.iterdir()):
                if not sym_dir.is_dir():
                    continue
                symbol = sym_dir.name.upper()
                for pq in sorted(sym_dir.glob("*.parquet")):
                    tf = pq.stem
                    if tf not in {t.value for t in Timeframe}:
                        continue
                    items.append((exchange, symbol, tf, pq))
        return items

    def get_full_quality_report(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        series = [
            _inspect_parquet_series(pq, exchange, symbol, tf, now)
            for exchange, symbol, tf, pq in self._discover_processed_files()
        ]
        return {
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "checked_at_utc": now.isoformat(),
            "series_count": len(series),
            "series": series,
        }

    def get_gaps(
        self,
        symbol: str,
        timeframe: str,
        exchange: str = "delta_india",
    ) -> dict[str, Any]:
        tf = Timeframe(timeframe)
        sym = symbol.upper()
        folder = "binance" if exchange == "binance_usdm" else exchange
        pq = self._processed_dir / folder / sym / f"{tf.value}.parquet"
        if not pq.exists():
            return {
                "exchange": exchange,
                "symbol": sym,
                "timeframe": tf.value,
                "found": False,
                "gaps": [],
                "message": f"No processed Parquet found at {pq}",
            }

        con = duckdb.connect(database=":memory:")
        try:
            df = con.execute(
                "SELECT timestamp_utc FROM read_parquet(?) ORDER BY timestamp_utc ASC",
                [str(pq)],
            ).fetchdf()
        finally:
            con.close()

        ts_series = pd.to_datetime(df["timestamp_utc"], utc=True)
        timestamps = [t.to_pydatetime().astimezone(timezone.utc) for t in ts_series]
        gaps, dupes, non_aligned = analyze_candle_gaps(timestamps, tf.value)
        return {
            "exchange": exchange,
            "symbol": sym,
            "timeframe": tf.value,
            "found": True,
            "total_bars": len(timestamps),
            "earliest_utc": min(timestamps).isoformat() if timestamps else None,
            "latest_utc": max(timestamps).isoformat() if timestamps else None,
            "earliest_ist": _to_ist_iso(min(timestamps)) if timestamps else None,
            "latest_ist": _to_ist_iso(max(timestamps)) if timestamps else None,
            "duplicate_count": dupes,
            "non_aligned_count": non_aligned,
            "gap_count": len(gaps),
            "total_missing_bars": sum(g["missing_bars"] for g in gaps),
            "weekend_gap_count": sum(1 for g in gaps if g["crosses_weekend"]),
            "gaps": gaps,
        }

    def export_dataset(
        self,
        exchange: str,
        symbol: str,
        timeframe: str,
        version: str | None = None,
    ) -> dict[str, Any]:
        """Export a repeatable versioned Parquet snapshot via DuckDB with a SHA-256 manifest."""
        tf = Timeframe(timeframe)
        sym = symbol.upper()
        folder = "binance" if exchange == "binance_usdm" else exchange
        src_pq = self._processed_dir / folder / sym / f"{tf.value}.parquet"
        if not src_pq.exists():
            raise FileNotFoundError(f"Source Parquet not found: {src_pq}")

        now = datetime.now(timezone.utc)
        ver = version or now.strftime("%Y%m%dT%H%M%SZ")
        self._exports_dir.mkdir(parents=True, exist_ok=True)
        base_name = f"{exchange}_{sym}_{tf.value}_{ver}"
        out_pq = self._exports_dir / f"{base_name}.parquet"
        manifest_path = self._exports_dir / f"{base_name}.manifest.json"

        con = duckdb.connect(database=":memory:")
        try:
            con.execute(
                f"COPY (SELECT * FROM read_parquet(?) ORDER BY timestamp_utc ASC) "
                f"TO '{out_pq.as_posix()}' (FORMAT PARQUET)",
                [str(src_pq)],
            )
            stats = con.execute(
                "SELECT COUNT(*), MIN(timestamp_utc), MAX(timestamp_utc) FROM read_parquet(?)",
                [str(out_pq)],
            ).fetchone()
        finally:
            con.close()

        row_count = int(stats[0])
        min_ts = pd.Timestamp(stats[1]).tz_convert("UTC").isoformat() if stats[1] is not None else None
        max_ts = pd.Timestamp(stats[2]).tz_convert("UTC").isoformat() if stats[2] is not None else None
        checksum = _sha256_file(out_pq)

        manifest = {
            "manifest_version": "1.0",
            "export_id": base_name,
            "exchange": exchange,
            "symbol": sym,
            "timeframe": tf.value,
            "source_parquet": str(src_pq),
            "exported_parquet": str(out_pq),
            "row_count": row_count,
            "earliest_utc": min_ts,
            "latest_utc": max_ts,
            "sha256": checksum,
            "exported_at_utc": now.isoformat(),
        }
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        return manifest

    def list_exports(self) -> dict[str, Any]:
        manifests: list[dict[str, Any]] = []
        if self._exports_dir.exists():
            for mf in sorted(self._exports_dir.glob("*.manifest.json"), reverse=True):
                try:
                    manifests.append(json.loads(mf.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
        return {
            "count": len(manifests),
            "exports": manifests,
        }
