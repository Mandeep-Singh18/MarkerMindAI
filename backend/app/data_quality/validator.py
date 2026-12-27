from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from app.schemas.market import Candle, CandleValidationReport, Timeframe


def validate_candles(
    candles: list[Candle],
    exchange: str,
    symbol: str,
    timeframe: str,
    stale_after_seconds: int | None = None,
    now_utc: datetime | None = None,
) -> tuple[list[Candle], CandleValidationReport]:
    """Validate OHLCV integrity, deduplicate, detect missing candles, and check staleness.

    Never invents or silently fills missing candles.
    """
    tf = Timeframe(timeframe)
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    errors: list[str] = []
    seen_timestamps: set[datetime] = set()
    valid: list[Candle] = []
    rejected = 0
    duplicates = 0

    for idx, candle in enumerate(candles):
        ts = candle.timestamp_utc
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)

        if ts in seen_timestamps:
            duplicates += 1
            continue

        values = (candle.open, candle.high, candle.low, candle.close, candle.volume)
        if any(not math.isfinite(v) for v in values):
            rejected += 1
            errors.append(f"Row {idx} ({ts.isoformat()}): non-finite numeric value")
            continue

        if candle.open <= 0 or candle.high <= 0 or candle.low <= 0 or candle.close <= 0:
            rejected += 1
            errors.append(f"Row {idx} ({ts.isoformat()}): non-positive OHLC price")
            continue

        if candle.volume < 0:
            rejected += 1
            errors.append(f"Row {idx} ({ts.isoformat()}): negative volume ({candle.volume})")
            continue

        if candle.high < candle.low:
            rejected += 1
            errors.append(f"Row {idx} ({ts.isoformat()}): high ({candle.high}) < low ({candle.low})")
            continue

        if candle.high < max(candle.open, candle.close):
            rejected += 1
            errors.append(f"Row {idx} ({ts.isoformat()}): high below open/close")
            continue

        if candle.low > min(candle.open, candle.close):
            rejected += 1
            errors.append(f"Row {idx} ({ts.isoformat()}): low above open/close")
            continue

        if ts > now + timedelta(seconds=tf.seconds * 2):
            rejected += 1
            errors.append(f"Row {idx} ({ts.isoformat()}): future timestamp beyond tolerance")
            continue

        seen_timestamps.add(ts)
        valid.append(candle.model_copy(update={"timestamp_utc": ts}))

    valid.sort(key=lambda c: c.timestamp_utc)

    missing_timestamps: list[datetime] = []
    missing_count = 0
    step = timedelta(seconds=tf.seconds)
    for prev, curr in zip(valid, valid[1:]):
        delta = curr.timestamp_utc - prev.timestamp_utc
        if delta > step:
            gap_steps = int(delta.total_seconds() // tf.seconds) - 1
            if gap_steps > 0:
                missing_count += gap_steps
                if len(missing_timestamps) < 10:
                    expected = prev.timestamp_utc + step
                    while expected < curr.timestamp_utc and len(missing_timestamps) < 10:
                        missing_timestamps.append(expected)
                        expected += step

    first_ts = valid[0].timestamp_utc if valid else None
    last_ts = valid[-1].timestamp_utc if valid else None

    staleness_seconds: float | None = None
    is_stale = False
    if last_ts is not None:
        staleness_seconds = round(max(0.0, (now - last_ts).total_seconds()), 2)
        threshold = stale_after_seconds if stale_after_seconds is not None else tf.seconds * 3
        is_stale = staleness_seconds > threshold
    else:
        is_stale = True

    report = CandleValidationReport(
        exchange=exchange,
        symbol=symbol.upper(),
        timeframe=tf.value,
        total_input=len(candles),
        valid_count=len(valid),
        rejected_count=rejected,
        duplicate_count=duplicates,
        missing_candle_count=missing_count,
        missing_timestamps_sample=missing_timestamps,
        errors=errors[:25],
        first_timestamp_utc=first_ts,
        last_timestamp_utc=last_ts,
        is_valid=len(valid) > 0 and rejected == 0,
        is_stale=is_stale,
        staleness_seconds=staleness_seconds,
        checked_at_utc=now,
    )
    return valid, report
