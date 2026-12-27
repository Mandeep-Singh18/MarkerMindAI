from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field


class DecisionEvidence(BaseModel):
    """Immutable, verified JSON snapshot backing every Trading Mentor explanation.

    No LLM may alter, invent, or override any numeric field in this object.
    """

    symbol: str
    timeframe: str
    higher_timeframe: str | None = None
    regime: str
    regime_confidence: float = 0.0
    ema_alignment: str = "UNKNOWN"
    htf_regime: str | None = None
    htf_ema_alignment: str | None = None

    action: str  # LONG | SHORT | WATCH | NO_TRADE
    strategy_id: str
    strategy_version: str
    signal_confidence: float = 0.0
    ml_prob_calibrated: float | None = None
    model_version: str | None = None
    drift_status: str | None = None

    # Key entry-timeframe indicators (exact verified values or None)
    close_price: str | None = None
    rsi_14: str | None = None
    adx_14: str | None = None
    atr_pct: str | None = None
    vol_percentile: str | None = None
    vwap_utc: str | None = None

    # Signal geometry (Decimal strings)
    entry_price: str | None = None
    entry_zone: list[str] = Field(default_factory=list)
    stop_loss: str | None = None
    targets: list[str] = Field(default_factory=list)
    reward_risk_ratio: str | None = None

    # Evidence arrays
    evidence: list[str] = Field(default_factory=list)
    opposing_evidence: list[str] = Field(default_factory=list)
    invalidation_reason: str | None = None
    rejected_strategies: list[dict[str, str]] = Field(default_factory=list)

    # Risk Gate summary (Phase 7)
    leverage: int = 25
    equity_inr: str = "9000.00"
    risk_approved: bool | None = None
    risk_loss_inr: str | None = None
    stop_loss_distance_pct: str | None = None
    liquidation_distance_pct: str | None = None
    est_fees_gst_inr: str | None = None
    est_funding_inr: str | None = None
    est_slippage_inr: str | None = None
    risk_rejection_reasons: list[str] = Field(default_factory=list)

    # Feed / Paper status (Phase 4 & 8)
    feed_status: str = "UNKNOWN"
    paper_engine_state: str = "PAUSED"
    generated_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def build_decision_evidence(
    symbol: str,
    timeframe: str,
    regime_data: dict[str, Any],
    htf_regime_data: dict[str, Any] | None,
    signal_data: dict[str, Any],
    risk_data: dict[str, Any] | None,
    feed_status: str = "UNKNOWN",
    paper_engine_state: str = "PAUSED",
    leverage: int = 25,
    equity_inr: Decimal = Decimal("9000.00"),
) -> DecisionEvidence:
    f = regime_data.get("latest_features") or {}
    return DecisionEvidence(
        symbol=symbol.upper(),
        timeframe=timeframe,
        higher_timeframe=signal_data.get("higher_timeframe"),
        regime=str(regime_data.get("regime", "INSUFFICIENT_DATA")),
        regime_confidence=float(regime_data.get("confidence", 0.0)),
        ema_alignment=str(regime_data.get("ema_alignment", "UNKNOWN")),
        htf_regime=htf_regime_data.get("regime") if htf_regime_data else None,
        htf_ema_alignment=htf_regime_data.get("ema_alignment") if htf_regime_data else None,
        action=str(signal_data.get("action", "NO_TRADE")),
        strategy_id=str(signal_data.get("strategy_id", "router")),
        strategy_version=str(signal_data.get("strategy_version", "1.0.0")),
        signal_confidence=float(signal_data.get("confidence", 0.0)),
        ml_prob_calibrated=signal_data.get("ml_prob_calibrated"),
        model_version=signal_data.get("model_version"),
        drift_status=signal_data.get("drift_status"),
        close_price=str(f["close"]) if f.get("close") is not None else None,
        rsi_14=str(f["rsi_14"]) if f.get("rsi_14") is not None else None,
        adx_14=str(f["adx_14"]) if f.get("adx_14") is not None else None,
        atr_pct=str(f["atr_pct"]) if f.get("atr_pct") is not None else None,
        vol_percentile=str(f["vol_percentile"]) if f.get("vol_percentile") is not None else None,
        vwap_utc=str(f["vwap_utc"]) if f.get("vwap_utc") is not None else None,
        entry_price=signal_data.get("entry_price"),
        entry_zone=list(signal_data.get("entry_zone") or []),
        stop_loss=signal_data.get("stop_loss"),
        targets=list(signal_data.get("targets") or []),
        reward_risk_ratio=signal_data.get("reward_risk_ratio"),
        evidence=list(signal_data.get("evidence") or regime_data.get("evidence") or []),
        opposing_evidence=list(signal_data.get("opposing_evidence") or regime_data.get("opposing_evidence") or []),
        invalidation_reason=signal_data.get("invalidation_reason"),
        rejected_strategies=list(signal_data.get("rejected_strategies") or []),
        leverage=leverage,
        equity_inr=str(equity_inr),
        risk_approved=risk_data.get("approved") if risk_data else None,
        risk_loss_inr=risk_data.get("est_risk_loss_inr") if risk_data else None,
        stop_loss_distance_pct=risk_data.get("stop_loss_distance_pct") if risk_data else None,
        liquidation_distance_pct=risk_data.get("liquidation_distance_pct") if risk_data else None,
        est_fees_gst_inr=risk_data.get("est_fees_gst_inr") if risk_data else None,
        est_funding_inr=risk_data.get("est_funding_inr") if risk_data else None,
        est_slippage_inr=risk_data.get("est_slippage_inr") if risk_data else None,
        risk_rejection_reasons=list(risk_data.get("rejection_reasons") or []) if risk_data else [],
        feed_status=feed_status,
        paper_engine_state=paper_engine_state,
    )
