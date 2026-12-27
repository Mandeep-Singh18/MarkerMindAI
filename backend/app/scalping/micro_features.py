from __future__ import annotations

import pandas as pd


REQUIRED_CANDLE_COLUMNS = {"timestamp_utc", "open", "high", "low", "close", "volume"}


def build_micro_features(
    candles: pd.DataFrame,
    *,
    spread_bps: float = 2.0,
    tape_features: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Build features using only completed bars and optional time-aligned recorded tape."""
    missing = REQUIRED_CANDLE_COLUMNS.difference(candles.columns)
    if missing:
        raise ValueError(f"candles are missing required columns: {sorted(missing)}")
    if spread_bps < 0:
        raise ValueError("spread_bps cannot be negative.")

    frame = candles.copy().reset_index(drop=True)
    frame["timestamp_utc"] = pd.to_datetime(frame["timestamp_utc"], utc=True)
    if not frame["timestamp_utc"].is_monotonic_increasing:
        raise ValueError("candles must be sorted chronologically.")
    if frame["timestamp_utc"].duplicated().any():
        raise ValueError("candles must not contain duplicate timestamps.")

    high = pd.to_numeric(frame["high"], errors="raise")
    low = pd.to_numeric(frame["low"], errors="raise")
    close = pd.to_numeric(frame["close"], errors="raise")
    open_price = pd.to_numeric(frame["open"], errors="raise")
    volume = pd.to_numeric(frame["volume"], errors="raise")
    previous_close = close.shift(1)

    true_range = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr = true_range.rolling(14, min_periods=14).mean()

    frame["ema_fast"] = close.ewm(span=5, adjust=False, min_periods=5).mean()
    frame["ema_slow"] = close.ewm(span=13, adjust=False, min_periods=13).mean()
    frame["micro_atr"] = atr
    volume_baseline = volume.shift(1).rolling(20, min_periods=5).median()
    frame["rvol_spike"] = volume / volume_baseline.where(volume_baseline > 0)
    frame["spread_to_atr"] = (close.abs() * spread_bps / 10_000) / atr.where(atr > 0)
    frame["short_roc"] = close.pct_change(3, fill_method=None)
    frame["prior_high_10"] = high.shift(1).rolling(10, min_periods=10).max()
    frame["prior_low_10"] = low.shift(1).rolling(10, min_periods=10).min()
    frame["lower_wick"] = pd.concat([open_price, close], axis=1).min(axis=1) - low
    frame["upper_wick"] = high - pd.concat([open_price, close], axis=1).max(axis=1)
    frame["body"] = (close - open_price).abs()
    frame["atr_pct"] = atr / close.where(close > 0)

    if tape_features is not None:
        tape = tape_features.copy()
        if "timestamp_utc" not in tape.columns:
            raise ValueError("tape_features must contain timestamp_utc.")
        tape["timestamp_utc"] = pd.to_datetime(tape["timestamp_utc"], utc=True)
        if not tape["timestamp_utc"].is_monotonic_increasing:
            raise ValueError("tape_features must be sorted chronologically.")
        tape_columns = [column for column in ("bid_ask_imbalance", "volume_delta") if column in tape]
        if tape["timestamp_utc"].duplicated().any():
            raise ValueError("tape_features must have at most one row per timestamp.")
        if tape_columns:
            frame = frame.merge(
                tape[["timestamp_utc", *tape_columns]],
                on="timestamp_utc",
                how="left",
                validate="one_to_one",
                sort=False,
            )

    return frame
