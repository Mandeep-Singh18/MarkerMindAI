from __future__ import annotations

from decimal import Decimal

import pandas as pd

from app.strategies.advanced.common import (
    AdvancedResearchStrategy,
    row_decimal,
    row_float,
    to_tick,
)
from app.strategies.base import SignalAction, StrategyContext


class VwapReversionStrategy(AdvancedResearchStrategy):
    strategy_id = "vwap_reversion"
    name = "UTC VWAP Band Reversion"
    version = "0.1.0"
    rules_summary = (
        "UTC-session volume-weighted deviation band, same-bar rejection confirmation, "
        "and EMA20/EMA50 directional filter; all calculations use bars through the signal close."
    )

    def __init__(self, band_sigma: Decimal = Decimal("1.5")) -> None:
        if band_sigma <= 0:
            raise ValueError("band_sigma must be positive.")
        self.band_sigma = band_sigma
        self.entry_cutoff_utc = None

    def _session_band(self, ctx: StrategyContext) -> tuple[Decimal, Decimal] | None:
        if ctx.features_df.empty:
            return None
        timestamps = pd.to_datetime(ctx.features_df["timestamp_utc"], utc=True)
        session_date = timestamps.iloc[-1].date()
        session = ctx.features_df.loc[timestamps.dt.date == session_date]
        weighted_sum = Decimal("0")
        total_volume = Decimal("0")
        values: list[tuple[Decimal, Decimal]] = []
        for _, row in session.iterrows():
            volume = row_decimal(row, "volume")
            high = row_decimal(row, "high")
            low = row_decimal(row, "low")
            close = row_decimal(row, "close")
            if volume is None or high is None or low is None or close is None or volume < 0:
                return None
            typical = (high + low + close) / Decimal("3")
            values.append((typical, volume))
            weighted_sum += typical * volume
            total_volume += volume
        if total_volume <= 0:
            return None
        vwap = weighted_sum / total_volume
        variance = sum((volume * (price - vwap) ** 2 for price, volume in values), Decimal("0")) / total_volume
        return vwap, variance.sqrt() * self.band_sigma

    def evaluate(self, ctx: StrategyContext) -> tuple[bool, SignalAction, list[str], list[str]]:
        band = self._session_band(ctx)
        close = row_decimal(ctx.latest, "close")
        open_price = row_decimal(ctx.latest, "open")
        ema_20 = row_float(ctx.latest, "ema_20")
        ema_50 = row_float(ctx.latest, "ema_50")
        rejection = ctx.latest.get("rejection")
        if band is None or close is None or open_price is None or ema_20 is None or ema_50 is None:
            return False, SignalAction.NO_TRADE, [], ["Missing causal UTC VWAP band, trend, or candle data."]

        vwap, deviation = band
        if deviation <= 0:
            return False, SignalAction.NO_TRADE, [], ["UTC VWAP band has zero dispersion."]
        lower = vwap - deviation
        upper = vwap + deviation

        if close <= lower and ema_20 > ema_50 and rejection == "BULLISH_REJECTION" and close > open_price:
            return True, SignalAction.LONG, [
                f"Close {close} is below the causal UTC VWAP lower band {to_tick(lower, ctx.symbol)}.",
                "Bullish rejection candle and EMA20 > EMA50 trend filter confirmed.",
            ], []
        if close >= upper and ema_20 < ema_50 and rejection == "BEARISH_REJECTION" and close < open_price:
            return True, SignalAction.SHORT, [
                f"Close {close} is above the causal UTC VWAP upper band {to_tick(upper, ctx.symbol)}.",
                "Bearish rejection candle and EMA20 < EMA50 trend filter confirmed.",
            ], []
        return False, SignalAction.NO_TRADE, [], ["No VWAP-band rejection aligned with the trend filter."]

    def stop_price(self, ctx: StrategyContext, action: SignalAction) -> Decimal | None:
        atr = self._atr(ctx)
        if atr is None:
            return None
        recent = ctx.features_df.tail(5)
        if action == SignalAction.LONG:
            low = row_decimal(recent.min(numeric_only=True), "low")
            return to_tick(low - atr * Decimal("0.25"), ctx.symbol) if low is not None else None
        high = row_decimal(recent.max(numeric_only=True), "high")
        return to_tick(high + atr * Decimal("0.25"), ctx.symbol) if high is not None else None

    def target_price(
        self, ctx: StrategyContext, action: SignalAction, entry: Decimal, stop: Decimal
    ) -> Decimal | None:
        band = self._session_band(ctx)
        if band is None:
            return None
        return to_tick(band[0], ctx.symbol)
