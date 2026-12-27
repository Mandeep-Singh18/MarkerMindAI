from __future__ import annotations

import math
from enum import Enum
from typing import Any

import pandas as pd


class MarketRegime(str, Enum):
    STRONG_UPTREND = "STRONG_UPTREND"
    STRONG_DOWNTREND = "STRONG_DOWNTREND"
    SIDEWAYS = "SIDEWAYS"
    VOLATILITY_EXPANSION = "VOLATILITY_EXPANSION"
    VOLATILITY_COMPRESSION = "VOLATILITY_COMPRESSION"
    UNSTABLE = "UNSTABLE"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"


def _f(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def classify_regime_at_row(
    row: pd.Series,
    bar_count: int,
    feed_stale: bool = False,
    feed_invalid: bool = False,
    min_warmup_bars: int = 50,
) -> dict[str, Any]:
    """Deterministically classify market regime from a causal feature row.

    Zero LLM involvement — confidence is a deterministic rule score in [0.0, 1.0].
    """
    evidence: list[str] = []
    opposing: list[str] = []

    if feed_invalid or feed_stale:
        reason = "Feed data is invalid." if feed_invalid else "Feed data is stale."
        return {
            "regime": MarketRegime.UNSTABLE.value,
            "confidence": 0.95,
            "evidence": [reason],
            "opposing_evidence": [],
            "ema_alignment": "UNKNOWN",
        }

    close = _f(row.get("close"))
    ema_20 = _f(row.get("ema_20"))
    ema_50 = _f(row.get("ema_50"))
    ema_200 = _f(row.get("ema_200"))
    adx = _f(row.get("adx_14"))
    plus_di = _f(row.get("plus_di_14"))
    minus_di = _f(row.get("minus_di_14"))
    rsi = _f(row.get("rsi_14"))
    vol_pct = _f(row.get("vol_percentile"))
    atr_pct = _f(row.get("atr_pct"))
    bb_width = _f(row.get("bb_width_pct"))
    ret_atr = _f(row.get("return_to_atr_ratio"))

    if bar_count < min_warmup_bars or None in (close, ema_20, ema_50, adx, rsi):
        return {
            "regime": MarketRegime.INSUFFICIENT_DATA.value,
            "confidence": 0.0,
            "evidence": [
                f"Only {bar_count} bars available (need >= {min_warmup_bars} for regime classification)."
            ],
            "opposing_evidence": [],
            "ema_alignment": "INSUFFICIENT",
        }

    # Determine EMA alignment string (explicitly note missing EMA200 rather than padding)
    if ema_200 is not None:
        if close > ema_20 > ema_50 > ema_200:
            ema_alignment = "BULLISH_ALIGNED_20_50_200"
        elif close < ema_20 < ema_50 < ema_200:
            ema_alignment = "BEARISH_ALIGNED_20_50_200"
        else:
            ema_alignment = "MIXED_20_50_200"
    else:
        if close > ema_20 > ema_50:
            ema_alignment = "BULLISH_ALIGNED_20_50_NO_200"
        elif close < ema_20 < ema_50:
            ema_alignment = "BEARISH_ALIGNED_20_50_NO_200"
        else:
            ema_alignment = "MIXED_20_50_NO_200"

    # 1. Abnormal volatility spike -> UNSTABLE
    if ret_atr is not None and ret_atr >= 3.5:
        evidence.append(f"Extreme single-bar move: return/ATR ratio = {ret_atr:.2f} (>= 3.50)")
        if atr_pct is not None:
            evidence.append(f"ATR% = {atr_pct:.3f}%")
        return {
            "regime": MarketRegime.UNSTABLE.value,
            "confidence": round(min(0.95, 0.65 + (ret_atr - 3.5) * 0.1), 2),
            "evidence": evidence,
            "opposing_evidence": opposing,
            "ema_alignment": ema_alignment,
        }

    # 2. Volatility compression (tight BB squeeze)
    if vol_pct is not None and vol_pct <= 20.0 and adx < 22.0:
        evidence.append(f"BB width percentile = {vol_pct:.1f}% (<= 20.0% squeeze)")
        evidence.append(f"ADX(14) = {adx:.1f} (< 22.0, weak directional trend)")
        if bb_width is not None:
            evidence.append(f"BB width = {bb_width:.3f}%")
        if adx >= 18.0:
            opposing.append(f"ADX(14) = {adx:.1f} approaching breakout watch zone")
        conf = min(0.90, 0.60 + (20.0 - vol_pct) / 60.0)
        return {
            "regime": MarketRegime.VOLATILITY_COMPRESSION.value,
            "confidence": round(conf, 2),
            "evidence": evidence,
            "opposing_evidence": opposing,
            "ema_alignment": ema_alignment,
        }

    # 3. Volatility expansion
    if vol_pct is not None and vol_pct >= 85.0 and (ret_atr is not None and ret_atr >= 1.5):
        evidence.append(f"BB width percentile = {vol_pct:.1f}% (>= 85.0% expansion)")
        evidence.append(f"return/ATR ratio = {ret_atr:.2f} (>= 1.50)")
        if atr_pct is not None:
            evidence.append(f"ATR% = {atr_pct:.3f}%")
        if adx >= 25.0:
            opposing.append(f"Strong directional trend present (ADX={adx:.1f})")
        conf = min(0.90, 0.60 + (vol_pct - 85.0) / 50.0)
        return {
            "regime": MarketRegime.VOLATILITY_EXPANSION.value,
            "confidence": round(conf, 2),
            "evidence": evidence,
            "opposing_evidence": opposing,
            "ema_alignment": ema_alignment,
        }

    # 4. Strong Uptrend
    bull_aligned = ema_alignment.startswith("BULLISH_ALIGNED")
    if bull_aligned and adx >= 25.0 and (plus_di is not None and minus_di is not None and plus_di > minus_di):
        evidence.append(f"EMA alignment: {ema_alignment}")
        evidence.append(f"ADX(14) = {adx:.1f} (>= 25.0), +DI={plus_di:.1f} > -DI={minus_di:.1f}")
        evidence.append(f"RSI(14) = {rsi:.1f}")
        score = 0.62 + min(0.20, (adx - 25.0) / 100.0)
        if ema_200 is not None:
            score += 0.08
        else:
            opposing.append("EMA 200 unavailable (insufficient history < 200 bars)")
        if rsi >= 72.0:
            opposing.append(f"RSI(14) = {rsi:.1f} is overbought (>= 72.0)")
            score -= 0.05
        return {
            "regime": MarketRegime.STRONG_UPTREND.value,
            "confidence": round(max(0.50, min(0.95, score)), 2),
            "evidence": evidence,
            "opposing_evidence": opposing,
            "ema_alignment": ema_alignment,
        }

    # 5. Strong Downtrend
    bear_aligned = ema_alignment.startswith("BEARISH_ALIGNED")
    if bear_aligned and adx >= 25.0 and (plus_di is not None and minus_di is not None and minus_di > plus_di):
        evidence.append(f"EMA alignment: {ema_alignment}")
        evidence.append(f"ADX(14) = {adx:.1f} (>= 25.0), -DI={minus_di:.1f} > +DI={plus_di:.1f}")
        evidence.append(f"RSI(14) = {rsi:.1f}")
        score = 0.62 + min(0.20, (adx - 25.0) / 100.0)
        if ema_200 is not None:
            score += 0.08
        else:
            opposing.append("EMA 200 unavailable (insufficient history < 200 bars)")
        if rsi <= 28.0:
            opposing.append(f"RSI(14) = {rsi:.1f} is oversold (<= 28.0)")
            score -= 0.05
        return {
            "regime": MarketRegime.STRONG_DOWNTREND.value,
            "confidence": round(max(0.50, min(0.95, score)), 2),
            "evidence": evidence,
            "opposing_evidence": opposing,
            "ema_alignment": ema_alignment,
        }

    # 6. Default: Sideways / Ranging
    evidence.append(f"ADX(14) = {adx:.1f} (< 25.0 or mixed EMA alignment)")
    evidence.append(f"EMA alignment: {ema_alignment}")
    evidence.append(f"RSI(14) = {rsi:.1f}")
    if vol_pct is not None:
        evidence.append(f"BB width percentile = {vol_pct:.1f}%")
    if adx >= 22.0:
        opposing.append(f"ADX(14) = {adx:.1f} shows building directional pressure")
    conf = 0.55 + (0.15 if adx < 18.0 else 0.0) + (0.05 if "MIXED" in ema_alignment else 0.0)
    return {
        "regime": MarketRegime.SIDEWAYS.value,
        "confidence": round(min(0.85, conf), 2),
        "evidence": evidence,
        "opposing_evidence": opposing,
        "ema_alignment": ema_alignment,
    }
