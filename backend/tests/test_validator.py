from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.data_quality.validator import validate_candles
from app.schemas.market import Candle


def _candle(ts: datetime, o: float, h: float, lo: float, c: float, v: float = 100.0) -> Candle:
    return Candle(
        exchange="delta_india",
        symbol="BTCUSD",
        timeframe="1h",
        timestamp_utc=ts,
        open=o,
        high=h,
        low=lo,
        close=c,
        volume=v,
    )


def test_validator_clean_series() -> None:
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    candles = [
        _candle(now - timedelta(hours=2), 100, 110, 95, 105),
        _candle(now - timedelta(hours=1), 105, 112, 102, 108),
        _candle(now, 108, 115, 107, 114),
    ]
    valid, report = validate_candles(candles, "delta_india", "BTCUSD", "1h", now_utc=now)
    assert len(valid) == 3
    assert report.is_valid is True
    assert report.rejected_count == 0
    assert report.duplicate_count == 0
    assert report.missing_candle_count == 0
    assert report.is_stale is False


def test_validator_detects_duplicates_gaps_and_bad_ohlc() -> None:
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    candles = [
        _candle(now - timedelta(hours=4), 100, 110, 95, 105),
        _candle(now - timedelta(hours=4), 100, 110, 95, 105),  # duplicate
        _candle(now - timedelta(hours=3), 100, 90, 95, 105),   # invalid high < low
        _candle(now - timedelta(hours=1), 105, 112, 102, 108, v=-5.0),  # negative volume
        _candle(now, 108, 115, 107, 114),
    ]
    valid, report = validate_candles(candles, "delta_india", "BTCUSD", "1h", now_utc=now)
    assert len(valid) == 2
    assert report.duplicate_count == 1
    assert report.rejected_count == 2
    assert report.missing_candle_count == 3  # hours -3, -2, -1 missing between -4 and 0
    assert report.is_valid is False


def test_validator_detects_staleness() -> None:
    now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
    stale_candle = _candle(now - timedelta(hours=10), 100, 105, 99, 103)
    valid, report = validate_candles([stale_candle], "delta_india", "BTCUSD", "1h", now_utc=now)
    assert len(valid) == 1
    assert report.is_stale is True
    assert report.staleness_seconds == 36000.0
