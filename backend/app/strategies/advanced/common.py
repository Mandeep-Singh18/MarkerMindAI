from __future__ import annotations

from abc import abstractmethod
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import pandas as pd

from app.strategies.base import SignalAction, SignalCandidate, Strategy, StrategyContext, to_dec

ALLOWED_REGIMES = [
    "STRONG_UPTREND",
    "STRONG_DOWNTREND",
    "SIDEWAYS",
    "VOLATILITY_EXPANSION",
    "VOLATILITY_COMPRESSION",
]


def row_decimal(row: pd.Series, key: str) -> Decimal | None:
    value = row.get(key)
    if value is None or pd.isna(value):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() else None


def row_float(row: pd.Series, key: str) -> float | None:
    value = row.get(key)
    if value is None or pd.isna(value):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if pd.notna(result) else None


def price_tick(symbol: str) -> Decimal:
    return Decimal("0.5") if symbol.upper() == "BTCUSD" else Decimal("0.01")


def to_tick(value: Decimal, symbol: str) -> Decimal:
    tick = price_tick(symbol)
    units = (value / tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return units * tick


class AdvancedResearchStrategy(Strategy):
    experimental = True
    allowed_regimes = ALLOWED_REGIMES
    entry_cutoff_utc: datetime | None = None

    def calculate_entry(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, list[Decimal]]:
        close = row_decimal(ctx.latest, "close")
        if close is None or close <= 0:
            return None, []
        entry = to_tick(close, ctx.symbol)
        return entry, [entry, entry]

    @abstractmethod
    def stop_price(self, ctx: StrategyContext, action: SignalAction) -> Decimal | None: ...

    @abstractmethod
    def target_price(
        self, ctx: StrategyContext, action: SignalAction, entry: Decimal, stop: Decimal
    ) -> Decimal | None: ...

    def calculate_invalidation(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, str]:
        stop = self.stop_price(ctx, action)
        return stop, f"{self.strategy_id} setup invalidated beyond its causal structure stop."

    def calculate_targets(
        self, ctx: StrategyContext, action: SignalAction, entry: Decimal, stop: Decimal
    ) -> list[Decimal]:
        target = self.target_price(ctx, action, entry, stop)
        return [target] if target is not None else []

    def calculate_confidence(self, ctx: StrategyContext, evidence: list[str], opposing: list[str]) -> float:
        return round(max(0.1, min(0.9, 0.55 + 0.04 * len(evidence) - 0.05 * len(opposing))), 2)

    def get_explanation(self, candidate: SignalCandidate) -> str:
        return (
            f"Experimental {candidate.strategy_id} v{candidate.strategy_version} research candidate: "
            f"{candidate.action.value}, entry {candidate.entry_price}, stop {candidate.stop_loss}, "
            f"target {candidate.targets[0] if candidate.targets else 'N/A'}."
        )

    @staticmethod
    def _atr(ctx: StrategyContext) -> Decimal | None:
        atr = row_decimal(ctx.latest, "atr_14")
        return atr if atr is not None and atr > 0 else None
