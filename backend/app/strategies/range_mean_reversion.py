from __future__ import annotations

from decimal import Decimal

import pandas as pd

from app.strategies.base import SignalAction, SignalCandidate, Strategy, StrategyContext, to_dec


def _f(row: pd.Series, key: str) -> float | None:
    val = row.get(key)
    if val is None or pd.isna(val):
        return None
    return float(val)


class RangeMeanReversionStrategy(Strategy):
    """Strategy B: Range Mean Reversion (v1.0.0) — fades extremes inside SIDEWAYS ranges."""

    strategy_id = "range_mean_reversion"
    name = "Range Mean Reversion"
    version = "1.0.0"
    allowed_regimes = ["SIDEWAYS"]
    experimental = False
    rules_summary = (
        "Requires SIDEWAYS regime, established 20-bar range boundaries, deviation from midpoint, "
        "rejection candle confirmation, and trend-breakout filter (blocks expanding momentum)."
    )

    def evaluate(self, ctx: StrategyContext) -> tuple[bool, SignalAction, list[str], list[str]]:
        if len(ctx.features_df) < 25:
            return False, SignalAction.NO_TRADE, [], ["Need >= 25 bars for range boundaries."]

        row = ctx.latest
        close = _f(row, "close")
        low = _f(row, "low")
        high = _f(row, "high")
        rsi = _f(row, "rsi_14")
        adx = _f(row, "adx_14")
        rvol = _f(row, "rvol_20")
        rejection = row.get("rejection")

        if None in (close, low, high, rsi, adx):
            return False, SignalAction.NO_TRADE, [], ["Missing range/momentum indicators."]

        # Trend-breakout filter: block mean reversion when trend strength or breakout volume surges
        if adx >= 26.0:
            return False, SignalAction.NO_TRADE, [], [
                f"Trend-breakout filter active: ADX(14) = {adx:.1f} (>= 26.0)."
            ]
        if rvol is not None and rvol >= 2.2:
            return False, SignalAction.NO_TRADE, [], [
                f"Trend-breakout filter active: RVOL = {rvol:.2f} (>= 2.20)."
            ]

        # Causal range strictly from prior 20 completed bars (exclude current bar for boundary test)
        hist = ctx.features_df.iloc[-21:-1]
        range_high = float(hist["high"].max())
        range_low = float(hist["low"].min())
        range_span = range_high - range_low
        if range_span <= 0:
            return False, SignalAction.NO_TRADE, [], ["Degenerate zero-width range."]

        midpoint = (range_high + range_low) / 2.0
        pos_in_range = (close - range_low) / range_span  # 0.0 = low, 1.0 = high

        evidence: list[str] = []
        opposing: list[str] = []

        # Near lower boundary -> LONG reversion toward midpoint
        if pos_in_range <= 0.25 and close >= range_low:
            if rejection == "BULLISH_REJECTION" or rsi <= 38.0:
                evidence.append(f"Price near lower range boundary ({pos_in_range*100:.1f}% of range).")
                evidence.append(f"Range [{range_low:.2f}, {range_high:.2f}], midpoint {midpoint:.2f}.")
                if rejection == "BULLISH_REJECTION":
                    evidence.append("Bullish rejection candle confirmed at support.")
                if rsi <= 38.0:
                    evidence.append(f"RSI(14) = {rsi:.1f} stretched downward.")
                if adx >= 20.0:
                    opposing.append(f"ADX(14) = {adx:.1f} shows mild directional drift.")
                return True, SignalAction.LONG, evidence, opposing
            return False, SignalAction.NO_TRADE, [], [
                f"Near range low ({pos_in_range*100:.1f}%) but no bullish rejection or RSI stretch (RSI={rsi:.1f})."
            ]

        # Near upper boundary -> SHORT reversion toward midpoint
        if pos_in_range >= 0.75 and close <= range_high:
            if rejection == "BEARISH_REJECTION" or rsi >= 62.0:
                evidence.append(f"Price near upper range boundary ({pos_in_range*100:.1f}% of range).")
                evidence.append(f"Range [{range_low:.2f}, {range_high:.2f}], midpoint {midpoint:.2f}.")
                if rejection == "BEARISH_REJECTION":
                    evidence.append("Bearish rejection candle confirmed at resistance.")
                if rsi >= 62.0:
                    evidence.append(f"RSI(14) = {rsi:.1f} stretched upward.")
                if adx >= 20.0:
                    opposing.append(f"ADX(14) = {adx:.1f} shows mild directional drift.")
                return True, SignalAction.SHORT, evidence, opposing
            return False, SignalAction.NO_TRADE, [], [
                f"Near range high ({pos_in_range*100:.1f}%) but no bearish rejection or RSI stretch (RSI={rsi:.1f})."
            ]

        return False, SignalAction.NO_TRADE, [], [
            f"Price near middle of range ({pos_in_range*100:.1f}%); no mean-reversion edge."
        ]

    def calculate_entry(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, list[Decimal]]:
        places = ctx.price_places
        close = _f(ctx.latest, "close")
        atr = _f(ctx.latest, "atr_14") or 0.0
        entry = to_dec(close, places)
        if entry is None:
            return None, []
        pad = Decimal(str(round(atr * 0.1, 4)))
        return entry, [to_dec(entry - pad, places), to_dec(entry + pad, places)]  # type: ignore[list-item]

    def calculate_invalidation(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, str]:
        places = ctx.price_places
        atr = _f(ctx.latest, "atr_14") or 0.0
        hist = ctx.features_df.iloc[-21:-1]
        range_high = float(hist["high"].max())
        range_low = float(hist["low"].min())
        if action == SignalAction.LONG:
            stop = to_dec(range_low - atr * 0.35, places)
            return stop, f"Breakdown below range low ({range_low:.2f}) - 0.35*ATR invalidates mean reversion."
        stop = to_dec(range_high + atr * 0.35, places)
        return stop, f"Breakout above range high ({range_high:.2f}) + 0.35*ATR invalidates mean reversion."

    def calculate_targets(
        self, ctx: StrategyContext, action: SignalAction, entry: Decimal, stop: Decimal
    ) -> list[Decimal]:
        places = ctx.price_places
        hist = ctx.features_df.iloc[-21:-1]
        range_high = float(hist["high"].max())
        range_low = float(hist["low"].min())
        mid = to_dec((range_high + range_low) / 2.0, places)
        if action == SignalAction.LONG:
            return [mid, to_dec(range_high, places)]  # type: ignore[list-item]
        return [mid, to_dec(range_low, places)]  # type: ignore[list-item]

    def calculate_confidence(self, ctx: StrategyContext, evidence: list[str], opposing: list[str]) -> float:
        score = 0.52 + (0.15 * min(1.0, ctx.regime_confidence)) - (0.06 * len(opposing))
        return round(max(0.10, min(0.88, score)), 2)

    def get_explanation(self, candidate: SignalCandidate) -> str:
        return (
            f"{candidate.strategy_id} v{candidate.strategy_version} suggests {candidate.action.value} "
            f"mean reversion on {candidate.symbol} ({candidate.timeframe}) inside {candidate.regime} range. "
            f"Entry {candidate.entry_price}, SL {candidate.stop_loss}, "
            f"Midpoint T1 {candidate.targets[0] if candidate.targets else 'N/A'} (R:R {candidate.reward_risk_ratio})."
        )
