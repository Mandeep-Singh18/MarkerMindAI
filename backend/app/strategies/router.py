from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.strategies.base import SignalAction, SignalCandidate, Strategy, StrategyContext
from app.strategies.range_mean_reversion import RangeMeanReversionStrategy
from app.strategies.trend_pullback import TrendPullbackStrategy
from app.strategies.volatility_breakout import VolatilityBreakoutStrategy


def default_strategies() -> list[Strategy]:
    return [
        TrendPullbackStrategy(),
        RangeMeanReversionStrategy(),
        VolatilityBreakoutStrategy(),
    ]


class StrategyRouter:
    """Deterministic automatic strategy router.

    Safety rules:
    - Invalid/stale feeds or UNSTABLE/INSUFFICIENT_DATA regimes -> NO_TRADE.
    - Conflicting LONG vs SHORT signals on the same instrument -> NO_TRADE (CONFLICTING_SIGNALS).
    - Never selects a strategy solely by highest confidence; logs rejected alternatives.
    """

    def __init__(
        self,
        strategies: list[Strategy] | None = None,
        *,
        include_experimental: bool = False,
    ) -> None:
        self.strategies: list[Strategy] = strategies or default_strategies()
        self.include_experimental = include_experimental

    def list_strategies(self) -> list[dict[str, Any]]:
        return [s.metadata() for s in self.strategies]

    def route(self, ctx: StrategyContext) -> SignalCandidate:
        ts = None
        if not ctx.features_df.empty and "timestamp_utc" in ctx.features_df.columns:
            raw_ts = ctx.latest["timestamp_utc"]
            ts = raw_ts.to_pydatetime().astimezone(timezone.utc) if hasattr(raw_ts, "to_pydatetime") else None

        def _no_trade(reason: str, rejected: list[dict[str, str]]) -> SignalCandidate:
            return SignalCandidate(
                action=SignalAction.NO_TRADE,
                symbol=ctx.symbol,
                timeframe=ctx.timeframe,
                higher_timeframe=ctx.higher_timeframe,
                strategy_id="router",
                strategy_version="1.0.0",
                regime=ctx.regime,
                confidence=0.0,
                evidence=[],
                opposing_evidence=[reason],
                invalidation_reason=reason,
                explanation=reason,
                rejected_strategies=rejected,
                candle_timestamp_utc=ts,
            )

        rejected: list[dict[str, str]] = []

        if ctx.feed_invalid or ctx.feed_stale:
            return _no_trade("HALT: Data feed is invalid or stale.", rejected)

        if ctx.timeframe == "1m":
            return _no_trade("1m timeframe is quarantined as experimental and disabled in default scans.", rejected)

        if ctx.regime in ("UNSTABLE", "INSUFFICIENT_DATA"):
            return _no_trade(f"Regime '{ctx.regime}' forbids new entries.", rejected)

        eligible: list[Strategy] = []
        for s in self.strategies:
            if s.experimental and not self.include_experimental:
                rejected.append({"strategy_id": s.strategy_id, "reason": "Experimental strategy skipped."})
                continue
            if ctx.regime not in s.allowed_regimes:
                rejected.append(
                    {
                        "strategy_id": s.strategy_id,
                        "reason": f"Regime '{ctx.regime}' not in allowed {s.allowed_regimes}.",
                    }
                )
                continue
            eligible.append(s)

        if not eligible:
            return _no_trade(f"No strategy eligible for regime '{ctx.regime}'.", rejected)

        # Evaluate all eligible strategies
        actionable: list[SignalCandidate] = []
        watches: list[SignalCandidate] = []
        for s in eligible:
            cand = s.generate_signal(ctx)
            if cand.action in (SignalAction.LONG, SignalAction.SHORT):
                actionable.append(cand)
            elif cand.action == SignalAction.WATCH:
                watches.append(cand)
            else:
                rejected.append(
                    {
                        "strategy_id": s.strategy_id,
                        "reason": cand.invalidation_reason or "Did not trigger.",
                    }
                )

        if not actionable:
            if watches:
                pick = watches[0]
                pick.rejected_strategies = rejected
                return pick
            return _no_trade(
                f"No actionable setup triggered in '{ctx.regime}'.",
                rejected,
            )

        # Conflict guard: block simultaneous LONG and SHORT on the same instrument
        directions = {c.action for c in actionable}
        if SignalAction.LONG in directions and SignalAction.SHORT in directions:
            for c in actionable:
                rejected.append({"strategy_id": c.strategy_id, "reason": f"CONFLICTING_SIGNALS ({c.action.value})"})
            return _no_trade("CONFLICTING_SIGNALS: opposing LONG and SHORT signals blocked.", rejected)

        # Deterministic selection (future Phase 7/10 hooks: expectancy, cost filter, calibration)
        selected = sorted(
            actionable,
            key=lambda c: (c.confidence, float(c.reward_risk_ratio or 0)),
            reverse=True,
        )[0]
        for other in actionable[1:]:
            rejected.append(
                {
                    "strategy_id": other.strategy_id,
                    "reason": f"Outranked by {selected.strategy_id} (conf {selected.confidence:.2f}).",
                }
            )
        selected.rejected_strategies = rejected
        return selected
