from __future__ import annotations

from decimal import Decimal

from app.strategies.advanced.common import AdvancedResearchStrategy, row_decimal, row_float, to_tick
from app.strategies.base import SignalAction, StrategyContext


class LiquiditySweepStrategy(AdvancedResearchStrategy):
    strategy_id = "liquidity_sweep"
    name = "Confirmed Swing Liquidity Sweep"
    version = "0.1.0"
    rules_summary = (
        "Requires a completed-bar sweep through a previously confirmed swing, close back inside, "
        "directional rejection candle, and elevated RVOL."
    )

    def __init__(self, rvol_threshold: float = 1.5) -> None:
        if rvol_threshold <= 0:
            raise ValueError("rvol_threshold must be positive.")
        self.rvol_threshold = rvol_threshold
        self.entry_cutoff_utc = None

    @staticmethod
    def _previous_swing(ctx: StrategyContext, column: str) -> Decimal | None:
        prior = ctx.features_df.iloc[:-1]
        if prior.empty or column not in prior:
            return None
        values = prior[column].dropna()
        if values.empty:
            return None
        return Decimal(str(values.iloc[-1]))

    def evaluate(self, ctx: StrategyContext) -> tuple[bool, SignalAction, list[str], list[str]]:
        row = ctx.latest
        rvol = row_float(row, "rvol_20")
        close = row_decimal(row, "close")
        low = row_decimal(row, "low")
        high = row_decimal(row, "high")
        open_price = row_decimal(row, "open")
        swing_low = self._previous_swing(ctx, "swing_low_confirmed")
        swing_high = self._previous_swing(ctx, "swing_high_confirmed")
        rejection = row.get("rejection")
        if None in (rvol, close, low, high, open_price) or rvol < self.rvol_threshold:
            return False, SignalAction.NO_TRADE, [], [
                f"RVOL below {self.rvol_threshold:.2f} or required causal structure is unavailable."
            ]

        if (
            swing_low is not None
            and low < swing_low
            and close > swing_low
            and close > open_price
            and rejection == "BULLISH_REJECTION"
        ):
            return True, SignalAction.LONG, [
                f"Low swept prior confirmed swing low {swing_low} and closed back above it.",
                f"RVOL {rvol:.2f} met the {self.rvol_threshold:.2f} spike threshold with bullish rejection.",
            ], []
        if (
            swing_high is not None
            and high > swing_high
            and close < swing_high
            and close < open_price
            and rejection == "BEARISH_REJECTION"
        ):
            return True, SignalAction.SHORT, [
                f"High swept prior confirmed swing high {swing_high} and closed back below it.",
                f"RVOL {rvol:.2f} met the {self.rvol_threshold:.2f} spike threshold with bearish rejection.",
            ], []
        return False, SignalAction.NO_TRADE, [], ["No confirmed prior-swing sweep and close-back-inside setup."]

    def stop_price(self, ctx: StrategyContext, action: SignalAction) -> Decimal | None:
        atr = self._atr(ctx)
        low = row_decimal(ctx.latest, "low")
        high = row_decimal(ctx.latest, "high")
        if atr is None:
            return None
        if action == SignalAction.LONG and low is not None:
            return to_tick(low - atr * Decimal("0.25"), ctx.symbol)
        if action == SignalAction.SHORT and high is not None:
            return to_tick(high + atr * Decimal("0.25"), ctx.symbol)
        return None

    def target_price(
        self, ctx: StrategyContext, action: SignalAction, entry: Decimal, stop: Decimal
    ) -> Decimal | None:
        direction = Decimal("1") if action == SignalAction.LONG else Decimal("-1")
        return to_tick(entry + direction * abs(entry - stop) * Decimal("2"), ctx.symbol)
