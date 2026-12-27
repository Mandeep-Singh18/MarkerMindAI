from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

# Per-contract funding intervals (hours)
FUNDING_INTERVAL_HOURS: dict[str, int] = {
    "BTCUSD": 8,
    "XAUTUSD": 4,
}


def _clean_float(val: Any, digits: int = 6) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return round(f, digits)


def _compute_ema(series: pd.Series, span: int) -> pd.Series:
    """Strictly causal EMA returning NaN until `span` bars are available (no warmup padding)."""
    ema = series.ewm(span=span, adjust=False, min_periods=span).mean()
    return ema


def _compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's RSI(14), strictly causal."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    # Handle pure-gain / pure-loss edge cases cleanly
    rsi = rsi.where(avg_loss != 0.0, 100.0)
    rsi = rsi.where(~((avg_gain == 0.0) & (avg_loss == 0.0)), 50.0)
    return rsi.where(avg_gain.notna() & avg_loss.notna(), np.nan)


def _compute_atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's ATR(14), strictly causal."""
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    tr.iloc[0] = high.iloc[0] - low.iloc[0] if len(tr) > 0 else np.nan
    return tr.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()


def _compute_adx(
    high: pd.Series, low: pd.Series, close: pd.Series, period: int = 14
) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Wilder's ADX(14), +DI, -DI — strictly causal."""
    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = pd.Series(
        np.where((up_move > down_move) & (up_move > 0), up_move, 0.0),
        index=high.index,
    )
    minus_dm = pd.Series(
        np.where((down_move > up_move) & (down_move > 0), down_move, 0.0),
        index=high.index,
    )

    atr = _compute_atr(high, low, close, period=period)
    plus_di = 100.0 * (
        plus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
        / atr.replace(0.0, np.nan)
    )
    minus_di = 100.0 * (
        minus_dm.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
        / atr.replace(0.0, np.nan)
    )
    dx = 100.0 * ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan))
    adx = dx.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    return adx, plus_di, minus_di


def _compute_vwap_utc(df: pd.DataFrame) -> pd.Series:
    """Daily UTC-anchored VWAP, strictly causal cumulative sum per UTC date."""
    typical_price = (df["high"] + df["low"] + df["close"]) / 3.0
    tpv = typical_price * df["volume"]
    dates = df["timestamp_utc"].dt.date
    cum_tpv = tpv.groupby(dates).cumsum()
    cum_vol = df["volume"].groupby(dates).cumsum().replace(0.0, np.nan)
    return cum_tpv / cum_vol


def _compute_causal_structure(
    df: pd.DataFrame,
    left_bars: int = 3,
    right_bars: int = 3,
) -> pd.DataFrame:
    """Strictly causal market structure: pivots are confirmed ONLY `right_bars` later.

    At bar `t`, we only inspect candidate pivot `p = t - right_bars`, which uses bars
    `[p - left_bars, ..., p + right_bars == t]`. Zero future bars are ever accessed.
    """
    n = len(df)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    opens = df["open"].to_numpy(dtype=float)

    swing_high_confirmed: list[float | None] = [None] * n
    swing_low_confirmed: list[float | None] = [None] * n
    structure_label: list[str | None] = [None] * n
    bos_flag: list[str | None] = [None] * n
    choch_flag: list[str | None] = [None] * n
    rejection_flag: list[str | None] = [None] * n

    last_sh: float | None = None
    prev_sh: float | None = None
    last_sl: float | None = None
    prev_sl: float | None = None
    trend_dir = 0  # +1 bull, -1 bear, 0 neutral

    for t in range(n):
        # 1. Single-bar rejection candle detection (uses only bar t)
        rng = highs[t] - lows[t]
        if rng > 0:
            body = abs(closes[t] - opens[t])
            upper_wick = highs[t] - max(opens[t], closes[t])
            lower_wick = min(opens[t], closes[t]) - lows[t]
            if lower_wick >= max(body * 2.0, rng * 0.55) and upper_wick <= rng * 0.25:
                rejection_flag[t] = "BULLISH_REJECTION"
            elif upper_wick >= max(body * 2.0, rng * 0.55) and lower_wick <= rng * 0.25:
                rejection_flag[t] = "BEARISH_REJECTION"

        # 2. Causal pivot confirmation at p = t - right_bars
        p = t - right_bars
        if p >= left_bars:
            window_h = highs[p - left_bars : t + 1]
            window_l = lows[p - left_bars : t + 1]
            if highs[p] == np.max(window_h) and np.sum(window_h == highs[p]) == 1:
                prev_sh = last_sh
                last_sh = float(highs[p])
                swing_high_confirmed[t] = last_sh
                if prev_sh is not None:
                    structure_label[t] = "HH" if last_sh > prev_sh else "LH"
            if lows[p] == np.min(window_l) and np.sum(window_l == lows[p]) == 1:
                prev_sl = last_sl
                last_sl = float(lows[p])
                swing_low_confirmed[t] = last_sl
                if prev_sl is not None:
                    lbl = "HL" if last_sl > prev_sl else "LL"
                    structure_label[t] = (
                        f"{structure_label[t]}/{lbl}" if structure_label[t] else lbl
                    )

        # 3. Causal BOS / CHoCH strictly against previously confirmed swings
        if last_sh is not None and closes[t] > last_sh:
            if t > 0 and closes[t - 1] <= last_sh:
                if trend_dir == -1:
                    choch_flag[t] = "BULLISH_CHOCH"
                else:
                    bos_flag[t] = "BULLISH_BOS"
                trend_dir = 1
        elif last_sl is not None and closes[t] < last_sl:
            if t > 0 and closes[t - 1] >= last_sl:
                if trend_dir == 1:
                    choch_flag[t] = "BEARISH_CHOCH"
                else:
                    bos_flag[t] = "BEARISH_BOS"
                trend_dir = -1

    return pd.DataFrame(
        {
            "swing_high_confirmed": swing_high_confirmed,
            "swing_low_confirmed": swing_low_confirmed,
            "structure_label": structure_label,
            "bos": bos_flag,
            "choch": choch_flag,
            "rejection": rejection_flag,
        },
        index=df.index,
    )


def compute_features(
    df: pd.DataFrame,
    pivot_left: int = 3,
    pivot_right: int = 3,
    vol_pct_window: int = 60,
) -> pd.DataFrame:
    """Compute strictly causal technical, volatility, volume, and market-structure features.

    Input DataFrame must contain columns: timestamp_utc, open, high, low, close, volume.
    No forward-filling, no padding, zero look-ahead bias.
    """
    if df.empty:
        return df.copy()

    out = df.copy().sort_values("timestamp_utc").reset_index(drop=True)
    out["timestamp_utc"] = pd.to_datetime(out["timestamp_utc"], utc=True)

    close = out["close"].astype(float)
    high = out["high"].astype(float)
    low = out["low"].astype(float)
    vol = out["volume"].astype(float)

    # Trend & Momentum
    out["ema_20"] = _compute_ema(close, 20)
    out["ema_50"] = _compute_ema(close, 50)
    out["ema_200"] = _compute_ema(close, 200)
    out["sma_20"] = close.rolling(window=20, min_periods=20).mean()
    out["rsi_14"] = _compute_rsi(close, 14)

    ema_12 = _compute_ema(close, 12)
    ema_26 = _compute_ema(close, 26)
    out["macd"] = ema_12 - ema_26
    out["macd_signal"] = out["macd"].ewm(span=9, adjust=False, min_periods=9).mean()
    out["macd_hist"] = out["macd"] - out["macd_signal"]

    adx, plus_di, minus_di = _compute_adx(high, low, close, period=14)
    out["adx_14"] = adx
    out["plus_di_14"] = plus_di
    out["minus_di_14"] = minus_di
    out["roc_10"] = close.pct_change(periods=10) * 100.0

    # Volatility & Bollinger Bands
    out["atr_14"] = _compute_atr(high, low, close, period=14)
    out["atr_pct"] = (out["atr_14"] / close.replace(0.0, np.nan)) * 100.0

    bb_mid = close.rolling(window=20, min_periods=20).mean()
    bb_std = close.rolling(window=20, min_periods=20).std(ddof=0)
    out["bb_middle"] = bb_mid
    out["bb_upper"] = bb_mid + (2.0 * bb_std)
    out["bb_lower"] = bb_mid - (2.0 * bb_std)
    out["bb_width_pct"] = ((out["bb_upper"] - out["bb_lower"]) / bb_mid.replace(0.0, np.nan)) * 100.0

    # Strictly causal rolling volatility percentile (percent of prior bars <= current bb_width_pct)
    out["vol_percentile"] = (
        out["bb_width_pct"]
        .rolling(window=vol_pct_window, min_periods=20)
        .apply(lambda w: float(np.sum(w <= w[-1]) / len(w) * 100.0), raw=True)
    )

    # Realized volatility spike ratio: current bar return abs vs trailing ATR%
    bar_return_pct = close.pct_change().abs() * 100.0
    out["return_to_atr_ratio"] = bar_return_pct / out["atr_pct"].replace(0.0, np.nan)

    # Volume & Reference
    out["vwap_utc"] = _compute_vwap_utc(out)
    avg_vol_20 = vol.rolling(window=20, min_periods=20).mean()
    out["rvol_20"] = vol / avg_vol_20.replace(0.0, np.nan)

    # Strictly causal price action / market structure
    struct_df = _compute_causal_structure(out, left_bars=pivot_left, right_bars=pivot_right)
    for col in struct_df.columns:
        out[col] = struct_df[col]

    return out


def feature_row_to_dict(row: pd.Series, symbol: str) -> dict[str, Any]:
    ts = row["timestamp_utc"]
    ts_iso = ts.astimezone(timezone.utc).isoformat() if isinstance(ts, datetime) else str(ts)
    ema_200 = _clean_float(row.get("ema_200"), 4)
    return {
        "timestamp_utc": ts_iso,
        "open": _clean_float(row.get("open"), 4),
        "high": _clean_float(row.get("high"), 4),
        "low": _clean_float(row.get("low"), 4),
        "close": _clean_float(row.get("close"), 4),
        "volume": _clean_float(row.get("volume"), 4),
        "ema_20": _clean_float(row.get("ema_20"), 4),
        "ema_50": _clean_float(row.get("ema_50"), 4),
        "ema_200": ema_200,
        "sma_20": _clean_float(row.get("sma_20"), 4),
        "rsi_14": _clean_float(row.get("rsi_14"), 2),
        "macd": _clean_float(row.get("macd"), 4),
        "macd_signal": _clean_float(row.get("macd_signal"), 4),
        "macd_hist": _clean_float(row.get("macd_hist"), 4),
        "adx_14": _clean_float(row.get("adx_14"), 2),
        "plus_di_14": _clean_float(row.get("plus_di_14"), 2),
        "minus_di_14": _clean_float(row.get("minus_di_14"), 2),
        "roc_10": _clean_float(row.get("roc_10"), 3),
        "atr_14": _clean_float(row.get("atr_14"), 4),
        "atr_pct": _clean_float(row.get("atr_pct"), 4),
        "bb_upper": _clean_float(row.get("bb_upper"), 4),
        "bb_middle": _clean_float(row.get("bb_middle"), 4),
        "bb_lower": _clean_float(row.get("bb_lower"), 4),
        "bb_width_pct": _clean_float(row.get("bb_width_pct"), 4),
        "vol_percentile": _clean_float(row.get("vol_percentile"), 2),
        "return_to_atr_ratio": _clean_float(row.get("return_to_atr_ratio"), 2),
        "vwap_utc": _clean_float(row.get("vwap_utc"), 4),
        "rvol_20": _clean_float(row.get("rvol_20"), 2),
        "swing_high_confirmed": _clean_float(row.get("swing_high_confirmed"), 4),
        "swing_low_confirmed": _clean_float(row.get("swing_low_confirmed"), 4),
        "structure_label": row.get("structure_label") if pd.notna(row.get("structure_label")) else None,
        "bos": row.get("bos") if pd.notna(row.get("bos")) else None,
        "choch": row.get("choch") if pd.notna(row.get("choch")) else None,
        "rejection": row.get("rejection") if pd.notna(row.get("rejection")) else None,
        "insufficient_history": ema_200 is None,
        "funding_interval_hours": FUNDING_INTERVAL_HOURS.get(symbol.upper()),
    }
