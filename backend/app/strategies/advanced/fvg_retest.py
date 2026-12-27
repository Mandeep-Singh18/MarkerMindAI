from __future__ import annotations

from decimal import Decimal

from app.strategies.advanced.common import AdvancedResearchStrategy, row_decimal, to_tick
from app.strategies.base import SignalAction, StrategyContext


class FvgRetestStrategy(AdvancedResearchStrategy):
    strategy_id = "fvg_retest"
    name = "Fair Value Gap Retest"
    version = "0.1.0"
    rules_summary = (
        "Detects a completed three-bar imbalance, then requires a later retest, directional close "
        "confirmation, and aligned higher-timeframe trend."
    )

    def __init__(self, lookback_bars: int = 10) -> None:
        if lookback_bars < 1:
            raise ValueError("lookback_bars must be positive.")
        self.lookback_bars = lookback_bars
        self.entry_cutoff_utc = None

    def _retested_gap(self, ctx: StrategyContext) -> tuple[SignalAction, Decimal, Decimal] | None:
        frame = ctx.features_df
        n = len(frame)
        if n < 4:
            return None
        current_low = row_decimal(ctx.latest, "low")
        current_high = row_decimal(ctx.latest, "high")
        current_close = row_decimal(ctx.latest, "close")
        current_open = row_decimal(ctx.latest, "open")
        if None in (current_low, current_high, current_close, current_open):
            return None

        earliest = max(2, n - 1 - self.lookback_bars)
        for gap_end in range(n - 2, earliest - 1, -1):
            first = frame.iloc[gap_end - 2]
            gap_bar = frame.iloc[gap_end]
            first_high = row_decimal(first, "high")
            first_low = row_decimal(first, "low")
            gap_low = row_decimal(gap_bar, "low")
            gap_high = row_decimal(gap_bar, "high")
            if None in (first_high, first_low, gap_low, gap_high):
                continue
            if gap_low > first_high:
                lower, upper = first_high, gap_low
                midpoint = (lower + upper) / Decimal("2")
                if current_low >= lower and current_low <= upper and current_close > midpoint and current_close > current_open:
                    return SignalAction.LONG, lower, upper
            if gap_high < first_low:
                lower, upper = gap_high, first_low
                midpoint = (lower + upper) / Decimal("2")
                if current_high >= lower and current_high <= upper and current_close < midpoint and current_close < current_open:
                    return SignalAction.SHORT, lower, upper
        return None

    def evaluate(self, ctx: StrategyContext) -> tuple[bool, SignalAction, list[str], list[str]]:
        gap = self._retested_gap(ctx)
        if gap is None:
            return False, SignalAction.NO_TRADE, [], ["No later-bar retest and confirmation of a causal 3-bar gap."]
        side, lower, upper = gap
        aligned = (
            ctx.htf_regime == "STRONG_UPTREND"
            or (ctx.htf_ema_alignment is not None and ctx.htf_ema_alignment.startswith("BULLISH"))
        ) if side == SignalAction.LONG else (
            ctx.htf_regime == "STRONG_DOWNTREND"
            or (ctx.htf_ema_alignment is not None and ctx.htf_ema_alignment.startswith("BEARISH"))
        )
        if not aligned:
            return False, SignalAction.NO_TRADE, [], ["Higher-timeframe trend does not align with the retested gap."]
        return True, side, [
            f"Completed 3-bar fair value gap [{to_tick(lower, ctx.symbol)}, {to_tick(upper, ctx.symbol)}] was retested later.",
            f"Higher-timeframe alignment confirmed: {ctx.htf_regime or ctx.htf_ema_alignment}.",
        ], []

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
