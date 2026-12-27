from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Any

import pandas as pd
from pydantic import BaseModel, Field


class SignalAction(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    WATCH = "WATCH"
    NO_TRADE = "NO_TRADE"


def to_dec(val: Any, places: str = "0.01") -> Decimal | None:
    if val is None or val == "":
        return None
    try:
        d = Decimal(str(val))
        if not d.is_finite():
            return None
        return d.quantize(Decimal(places), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return None


def calc_rr(entry: Decimal | None, stop: Decimal | None, target: Decimal | None) -> Decimal | None:
    if entry is None or stop is None or target is None:
        return None
    risk = abs(entry - stop)
    if risk <= Decimal("0"):
        return None
    reward = abs(target - entry)
    return (reward / risk).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class SignalCandidate(BaseModel):
    """Normalized strategy output using exact Decimal prices and deterministic rule scores."""

    action: SignalAction = SignalAction.NO_TRADE
    symbol: str
    timeframe: str
    higher_timeframe: str | None = None
    strategy_id: str
    strategy_version: str
    regime: str
    experimental: bool = False

    entry_price: Decimal | None = None
    entry_zone: list[Decimal] = Field(default_factory=list)  # [low, high]
    stop_loss: Decimal | None = None
    targets: list[Decimal] = Field(default_factory=list)
    reward_risk_ratio: Decimal | None = None

    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    ml_prob_calibrated: float | None = Field(default=None, ge=0.0, le=1.0)
    model_version: str | None = None
    drift_status: str | None = None
    evidence: list[str] = Field(default_factory=list)
    opposing_evidence: list[str] = Field(default_factory=list)
    invalidation_reason: str | None = None
    explanation: str = ""
    rejected_strategies: list[dict[str, str]] = Field(default_factory=list)
    candle_timestamp_utc: datetime | None = None
    generated_at_utc: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass
class StrategyContext:
    """Strictly causal evaluation context at bar `t` (completed bars `<= t` only)."""

    symbol: str
    timeframe: str
    higher_timeframe: str | None
    features_df: pd.DataFrame  # causal Phase 5 DataFrame ending at bar t
    regime: str
    regime_confidence: float
    htf_regime: str | None = None
    htf_ema_alignment: str | None = None
    feed_stale: bool = False
    feed_invalid: bool = False
    # Hooks for future Phase 7/10 inputs (remain None until built — never invented)
    historical_expectancy: float | None = None
    estimated_cost_bps: float | None = None
    calibrated_probability: float | None = None
    open_exposure: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def latest(self) -> pd.Series:
        return self.features_df.iloc[-1]

    @property
    def price_places(self) -> str:
        return "0.5" if self.symbol.upper() == "BTCUSD" else "0.01"


class Strategy(ABC):
    """Common interface for all versioned rule-based strategies."""

    strategy_id: str
    name: str
    version: str
    allowed_regimes: list[str]
    experimental: bool = False
    rules_summary: str = ""
    entry_cutoff_utc: datetime | None = None

    def metadata(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "name": self.name,
            "version": self.version,
            "allowed_regimes": self.allowed_regimes,
            "experimental": self.experimental,
            "rules_summary": self.rules_summary,
        }

    def no_trade(self, ctx: StrategyContext, reason: str, opposing: list[str] | None = None) -> SignalCandidate:
        ts = None
        if not ctx.features_df.empty and "timestamp_utc" in ctx.features_df.columns:
            raw_ts = ctx.latest["timestamp_utc"]
            ts = raw_ts.to_pydatetime().astimezone(timezone.utc) if hasattr(raw_ts, "to_pydatetime") else None
        return SignalCandidate(
            action=SignalAction.NO_TRADE,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            higher_timeframe=ctx.higher_timeframe,
            strategy_id=self.strategy_id,
            strategy_version=self.version,
            regime=ctx.regime,
            experimental=self.experimental,
            confidence=0.0,
            evidence=[],
            opposing_evidence=opposing or [reason],
            invalidation_reason=reason,
            explanation=reason,
            candle_timestamp_utc=ts,
        )

    @abstractmethod
    def evaluate(self, ctx: StrategyContext) -> tuple[bool, SignalAction, list[str], list[str]]: ...

    @abstractmethod
    def calculate_entry(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, list[Decimal]]: ...

    @abstractmethod
    def calculate_invalidation(self, ctx: StrategyContext, action: SignalAction) -> tuple[Decimal | None, str]: ...

    @abstractmethod
    def calculate_targets(self, ctx: StrategyContext, action: SignalAction, entry: Decimal, stop: Decimal) -> list[Decimal]: ...

    @abstractmethod
    def calculate_confidence(self, ctx: StrategyContext, evidence: list[str], opposing: list[str]) -> float: ...

    @abstractmethod
    def get_explanation(self, candidate: SignalCandidate) -> str: ...

    def generate_signal(self, ctx: StrategyContext) -> SignalCandidate:
        if ctx.feed_invalid or ctx.feed_stale:
            return self.no_trade(ctx, "Feed is invalid or stale; trading halted.")
        if self.entry_cutoff_utc is not None and not ctx.features_df.empty:
            timestamp = pd.to_datetime(ctx.latest["timestamp_utc"], utc=True).to_pydatetime()
            cutoff = self.entry_cutoff_utc
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=timezone.utc)
            if timestamp >= cutoff.astimezone(timezone.utc):
                return self.no_trade(ctx, "Outside the research entry window; reserving bars for exits.")
        if ctx.timeframe == "1m":
            return self.no_trade(ctx, "1m timeframe is quarantined as experimental and disabled by default.")
        if ctx.regime not in self.allowed_regimes:
            return self.no_trade(
                ctx,
                f"Regime '{ctx.regime}' not in allowed regimes {self.allowed_regimes}.",
            )
        if ctx.features_df.empty or len(ctx.features_df) < 30:
            return self.no_trade(ctx, "Insufficient historical bars for strategy evaluation.")

        ok, action, evidence, opposing = self.evaluate(ctx)
        if not ok or action == SignalAction.NO_TRADE:
            reason = opposing[0] if opposing else "Entry conditions not met."
            return self.no_trade(ctx, reason, opposing=opposing)

        entry, entry_zone = self.calculate_entry(ctx, action)
        stop, inv_reason = self.calculate_invalidation(ctx, action)
        if entry is None or stop is None:
            return self.no_trade(ctx, "Unable to calculate valid Decimal entry or stop-loss.", opposing)

        # Sanity: LONG requires stop < entry; SHORT requires stop > entry
        if action == SignalAction.LONG and stop >= entry:
            return self.no_trade(ctx, "Invalid LONG setup: stop-loss must be below entry.", opposing)
        if action == SignalAction.SHORT and stop <= entry:
            return self.no_trade(ctx, "Invalid SHORT setup: stop-loss must be above entry.", opposing)

        targets = self.calculate_targets(ctx, action, entry, stop)
        rr = calc_rr(entry, stop, targets[0] if targets else None)
        conf = self.calculate_confidence(ctx, evidence, opposing)
        raw_ts = ctx.latest["timestamp_utc"]
        ts = raw_ts.to_pydatetime().astimezone(timezone.utc) if hasattr(raw_ts, "to_pydatetime") else None

        candidate = SignalCandidate(
            action=action,
            symbol=ctx.symbol,
            timeframe=ctx.timeframe,
            higher_timeframe=ctx.higher_timeframe,
            strategy_id=self.strategy_id,
            strategy_version=self.version,
            regime=ctx.regime,
            experimental=self.experimental,
            entry_price=entry,
            entry_zone=entry_zone,
            stop_loss=stop,
            targets=targets,
            reward_risk_ratio=rr,
            confidence=conf,
            evidence=evidence,
            opposing_evidence=opposing,
            invalidation_reason=inv_reason,
            candle_timestamp_utc=ts,
        )
        candidate.explanation = self.get_explanation(candidate)
        return candidate
