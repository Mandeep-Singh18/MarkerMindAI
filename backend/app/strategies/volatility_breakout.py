from __future__ import annotations

from decimal import Decimal

import pandas as pd

from app.strategies.base import SignalAction, SignalCandidate, Strategy, StrategyContext, to_dec


def _f(row: pd.Series, key: str) -> float | None:
    val = row.get(key)
    if val is None or pd.isna(val):
        return None
    return float(val)


class VolatilityBreakoutStrategy(Strategy):
    """Strategy C: Volatility Breakout (v1.0.0) — trades confirmed breakouts from compression."""

    strategy_id = "volatility_breakout"
    name = "Volatility Breakout"
    version = "1.0.0"
    allowed_regimes = ["VOLATILITY_COMPRESSION"]
    experimental = False
    rules_summary = (
        "Requires VOLATILITY_COMPRESSION regime, 20-bar consolidation boundary breakout on closed candle, "
        "RVOL >= 1.3 volume confirmation, and MACD/ROC momentum confirmation."
    )

    def evaluate(self, ctx: StrategyContext) -> tuple[bool, SignalAction, list[str], list[str]]:
        if len(ctx.features_df) < 25:
            return False, SignalAction.NO_TRADE, [], ["Need >= 25 bars for consolidation box."]

        row = ctx.latest
        close = _f(row, "close")
        rvol = _f(row, "rvol_20")
        macd_hist = _f(row, "macd_hist")
        roc = _f(row, "roc_10")

        if close is None:
            return False, SignalAction.NO_TRADE, [], ["Missing close price."]

        # Strictly causal consolidation box from prior 20 closed bars
        box = ctx.features_df.iloc[-21:-1]
        box_high = float(box["high"].max())
        box_low = float(box["low"].min())

        break_up = close > box_high
        break_down = close < box_low
        if not (break_up or break_down):
            return False, SignalAction.NO_TRADE, [], [
                f"Compression intact: close ({close:.2f}) inside box [{box_low:.2f}, {box_high:.2f}]."
            ]

        if rvol is None or rvol < 1.3:
            return False, SignalAction.NO_TRADE, [], [
                f"Weak breakout volume: RVOL = {rvol if rvol is not None else 'N/A'} (< 1.30 required)."
            ]

        evidence: list[str] = []
        opposing: list[str] = []

        if break_up:
            mom_ok = (macd_hist is not None and macd_hist > 0) or (roc is not None and roc > 0)
            if not mom_ok:
                return False, SignalAction.NO_TRADE, [], ["Upside breakout lacks MACD/ROC momentum confirmation."]
            evidence.append(f"Closed above 20-bar compression high ({box_high:.2f}).")
            evidence.append(f"Volume confirmation: RVOL = {rvol:.2f} (>= 1.30).")
            if macd_hist is not None:
                evidence.append(f"MACD histogram = {macd_hist:.4f}.")
            if roc is not None:
                evidence.append(f"ROC(10) = {roc:.2f}%.")
            return True, SignalAction.LONG, evidence, opposing

        mom_ok = (macd_hist is not None and macd_hist < 0) or (roc is not None and roc < 0)
        if not mom_ok:
            return False, SignalAction.NO_TRADE, [], ["Downside breakout lacks MACD/ROC momentum confirmation."]
        evidence.append(f"Closed below 20-bar compression low ({box_low:.2f}).")
        evidence.append(f"Volume confirmation: RVOL = {rvol:.2f} (>= 1.30).")
        if macd_hist is not None:
            evidence.append(f"MACD histogram = {macd_hist:.4f}.")
        if roc is not None:
            evidence.append(f"ROC(10) = {roc:.2f}%.")
        return True, SignalAction.SHORT, evidence, opposing

    def calculate_entry(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, list[Decimal]]:
        places = ctx.price_places
        close = _f(ctx.latest, "close")
        atr = _f(ctx.latest, "atr_14") or 0.0
        entry = to_dec(close, places)
        if entry is None:
            return None, []
        pad = Decimal(str(round(atr * 0.2, 4)))
        return entry, [to_dec(entry - pad, places), to_dec(entry + pad, places)]  # type: ignore[list-item]

    def calculate_invalidation(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, str]:
        places = ctx.price_places
        box = ctx.features_df.iloc[-21:-1]
        box_mid = float((box["high"].max() + box["low"].min()) / 2.0)
        if action == SignalAction.LONG:
            stop = to_dec(box_mid, places)
            return stop, f"Fallback inside consolidation box midpoint ({box_mid:.2f}) invalidates upside breakout."
        stop = to_dec(box_mid, places)
        return stop, f"Reclaim above consolidation box midpoint ({box_mid:.2f}) invalidates downside breakout."

    def calculate_targets(
        self, ctx: StrategyContext, action: SignalAction, entry: Decimal, stop: Decimal
    ) -> list[Decimal]:
        places = ctx.price_places
        risk = abs(entry - stop)
        if action == SignalAction.LONG:
            return [to_dec(entry + risk * Decimal("2.0"), places), to_dec(entry + risk * Decimal("3.5"), places)]  # type: ignore[list-item]
        return [to_dec(entry - risk * Decimal("2.0"), places), to_dec(entry - risk * Decimal("3.5"), places)]  # type: ignore[list-item]

    def calculate_confidence(self, ctx: StrategyContext, evidence: list[str], opposing: list[str]) -> float:
        score = 0.56 + (0.18 * min(1.0, ctx.regime_confidence)) - (0.05 * len(opposing))
        return round(max(0.10, min(0.90, score)), 2)

    def get_explanation(self, candidate: SignalCandidate) -> str:
        return (
            f"{candidate.strategy_id} v{candidate.strategy_version} suggests {candidate.action.value} "
            f"volatility breakout on {candidate.symbol} ({candidate.timeframe}) from {candidate.regime}. "
            f"Entry {candidate.entry_price}, SL {candidate.stop_loss}, "
            f"T1 {candidate.targets[0] if candidate.targets else 'N/A'} (R:R {candidate.reward_risk_ratio})."
        )
