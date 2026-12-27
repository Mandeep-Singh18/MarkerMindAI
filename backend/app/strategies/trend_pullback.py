from __future__ import annotations

from decimal import Decimal

import pandas as pd

from app.strategies.base import SignalAction, SignalCandidate, Strategy, StrategyContext, to_dec


def _f(row: pd.Series, key: str) -> float | None:
    val = row.get(key)
    if val is None or pd.isna(val):
        return None
    return float(val)


class TrendPullbackStrategy(Strategy):
    """Strategy A: Trend Pullback (v1.0.0) — trades pullbacks aligned with HTF trend."""

    strategy_id = "trend_pullback"
    name = "Trend Pullback"
    version = "1.0.0"
    allowed_regimes = ["STRONG_UPTREND", "STRONG_DOWNTREND"]
    experimental = False
    rules_summary = (
        "Requires HTF (4h/1d) directional alignment, EMA 20/50 alignment, pullback into "
        "EMA20/VWAP value zone, confirmation candle close, structural stop-loss, and ATR/R targets."
    )

    def evaluate(self, ctx: StrategyContext) -> tuple[bool, SignalAction, list[str], list[str]]:
        row = ctx.latest
        close = _f(row, "close")
        open_px = _f(row, "open")
        low = _f(row, "low")
        high = _f(row, "high")
        ema_20 = _f(row, "ema_20")
        ema_50 = _f(row, "ema_50")
        ema_200 = _f(row, "ema_200")
        atr = _f(row, "atr_14")
        rsi = _f(row, "rsi_14")
        vwap = _f(row, "vwap_utc")

        if None in (close, open_px, low, high, ema_20, ema_50, atr) or atr <= 0:
            return False, SignalAction.NO_TRADE, [], ["Missing required indicator values."]

        evidence: list[str] = []
        opposing: list[str] = []

        if ctx.regime == "STRONG_UPTREND":
            # Require HTF alignment (cannot buy against HTF downtrend or missing HTF)
            if ctx.htf_regime is None or ctx.htf_regime == "INSUFFICIENT_DATA":
                return False, SignalAction.NO_TRADE, [], ["Higher-timeframe trend unavailable."]
            if ctx.htf_regime == "STRONG_DOWNTREND" or (
                ctx.htf_ema_alignment and ctx.htf_ema_alignment.startswith("BEARISH")
            ):
                return False, SignalAction.NO_TRADE, [], [
                    f"HTF ({ctx.higher_timeframe}) opposes LONG ({ctx.htf_regime} / {ctx.htf_ema_alignment})."
                ]

            if not (ema_20 > ema_50):
                return False, SignalAction.NO_TRADE, [], ["EMA20 is not above EMA50."]

            in_zone = (low <= ema_20 + atr * 0.35) or (vwap is not None and low <= vwap + atr * 0.35)
            bullish_confirm = close > open_px and close >= ema_20 * 0.999
            if not in_zone:
                return False, SignalAction.NO_TRADE, [], ["Price has not pulled back into EMA20/VWAP value zone."]
            if not bullish_confirm:
                return False, SignalAction.WATCH, [f"Pullback near EMA20 ({ema_20:.2f}) in uptrend."], [
                    "Waiting for bullish confirmation candle close."
                ]

            evidence.append(f"HTF ({ctx.higher_timeframe}) supports uptrend ({ctx.htf_regime}).")
            evidence.append(f"EMA20 ({ema_20:.2f}) > EMA50 ({ema_50:.2f}), pullback touched value zone.")
            evidence.append(f"Bullish close confirmation ({close:.2f} > open {open_px:.2f}).")
            if ema_200 is not None and close > ema_200:
                evidence.append(f"Price above EMA200 ({ema_200:.2f}).")
            else:
                opposing.append("Price below EMA200 or EMA200 unavailable.")
            if rsi is not None and rsi >= 70.0:
                opposing.append(f"RSI(14) = {rsi:.1f} approaching overbought.")
            return True, SignalAction.LONG, evidence, opposing

        # STRONG_DOWNTREND -> SHORT
        if ctx.htf_regime is None or ctx.htf_regime == "INSUFFICIENT_DATA":
            return False, SignalAction.NO_TRADE, [], ["Higher-timeframe trend unavailable."]
        if ctx.htf_regime == "STRONG_UPTREND" or (
            ctx.htf_ema_alignment and ctx.htf_ema_alignment.startswith("BULLISH")
        ):
            return False, SignalAction.NO_TRADE, [], [
                f"HTF ({ctx.higher_timeframe}) opposes SHORT ({ctx.htf_regime} / {ctx.htf_ema_alignment})."
            ]

        if not (ema_20 < ema_50):
            return False, SignalAction.NO_TRADE, [], ["EMA20 is not below EMA50."]

        in_zone = (high >= ema_20 - atr * 0.35) or (vwap is not None and high >= vwap - atr * 0.35)
        bearish_confirm = close < open_px and close <= ema_20 * 1.001
        if not in_zone:
            return False, SignalAction.NO_TRADE, [], ["Price has not pulled back into EMA20/VWAP resistance zone."]
        if not bearish_confirm:
            return False, SignalAction.WATCH, [f"Pullback near EMA20 ({ema_20:.2f}) in downtrend."], [
                "Waiting for bearish confirmation candle close."
            ]

        evidence.append(f"HTF ({ctx.higher_timeframe}) supports downtrend ({ctx.htf_regime}).")
        evidence.append(f"EMA20 ({ema_20:.2f}) < EMA50 ({ema_50:.2f}), pullback touched resistance zone.")
        evidence.append(f"Bearish close confirmation ({close:.2f} < open {open_px:.2f}).")
        if ema_200 is not None and close < ema_200:
            evidence.append(f"Price below EMA200 ({ema_200:.2f}).")
        else:
            opposing.append("Price above EMA200 or EMA200 unavailable.")
        if rsi is not None and rsi <= 30.0:
            opposing.append(f"RSI(14) = {rsi:.1f} approaching oversold.")
        return True, SignalAction.SHORT, evidence, opposing

    def calculate_entry(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, list[Decimal]]:
        places = ctx.price_places
        close = _f(ctx.latest, "close")
        atr = _f(ctx.latest, "atr_14") or 0.0
        entry = to_dec(close, places)
        if entry is None:
            return None, []
        pad = Decimal(str(round(atr * 0.15, 4)))
        low = to_dec(entry - pad, places)
        high = to_dec(entry + pad, places)
        return entry, [low, high] if low and high else [entry, entry]

    def calculate_invalidation(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, str]:
        places = ctx.price_places
        atr = _f(ctx.latest, "atr_14") or 0.0
        tail = ctx.features_df.tail(10)
        if action == SignalAction.LONG:
            swing = float(tail["low"].min())
            stop = to_dec(swing - atr * 0.25, places)
            return stop, f"Close below recent swing low ({swing:.2f}) - 0.25*ATR invalidates LONG pullback."
        swing = float(tail["high"].max())
        stop = to_dec(swing + atr * 0.25, places)
        return stop, f"Close above recent swing high ({swing:.2f}) + 0.25*ATR invalidates SHORT pullback."

    def calculate_targets(
        self, ctx: StrategyContext, action: SignalAction, entry: Decimal, stop: Decimal
    ) -> list[Decimal]:
        places = ctx.price_places
        risk = abs(entry - stop)
        if action == SignalAction.LONG:
            return [to_dec(entry + risk * Decimal("2.0"), places), to_dec(entry + risk * Decimal("3.0"), places)]  # type: ignore[list-item]
        return [to_dec(entry - risk * Decimal("2.0"), places), to_dec(entry - risk * Decimal("3.0"), places)]  # type: ignore[list-item]

    def calculate_confidence(self, ctx: StrategyContext, evidence: list[str], opposing: list[str]) -> float:
        score = 0.55 + (0.15 * min(1.0, ctx.regime_confidence))
        if ctx.htf_regime in ("STRONG_UPTREND", "STRONG_DOWNTREND"):
            score += 0.12
        score -= 0.06 * len(opposing)
        return round(max(0.10, min(0.92, score)), 2)

    def get_explanation(self, candidate: SignalCandidate) -> str:
        return (
            f"{candidate.strategy_id} v{candidate.strategy_version} suggests {candidate.action.value} "
            f"on {candidate.symbol} ({candidate.timeframe}) in {candidate.regime} aligned with HTF "
            f"{candidate.higher_timeframe}. Entry {candidate.entry_price}, SL {candidate.stop_loss}, "
            f"T1 {candidate.targets[0] if candidate.targets else 'N/A'} (R:R {candidate.reward_risk_ratio})."
        )
