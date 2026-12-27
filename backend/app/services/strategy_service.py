from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.analysis.features import compute_features
from app.analysis.regime import classify_regime_at_row
from app.core.config import Settings
from app.ml.service import MLResearchService
from app.schemas.market import Timeframe
from app.storage.models import SignalJournalRecord
from app.strategies.base import SignalCandidate, StrategyContext
from app.strategies.router import StrategyRouter

HTF_MAP: dict[str, str] = {
    "15m": "4h",
    "1h": "4h",
    "4h": "1d",
}


class StrategyService:
    """Runs the Automatic Strategy Router on latest closed Delta India candles & journals outputs."""

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        router: StrategyRouter | None = None,
        ml_advisor: MLResearchService | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._router = router or StrategyRouter()
        self._ml_advisor = ml_advisor
        self._processed_dir = settings.parquet_root / "processed" / "delta_india"

    def list_strategies(self) -> dict[str, Any]:
        items = self._router.list_strategies()
        return {
            "count": len(items),
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "strategies": items,
        }

    def _load_df(self, symbol: str, timeframe: str) -> pd.DataFrame:
        pq: Path = self._processed_dir / symbol.upper() / f"{timeframe}.parquet"
        if not pq.exists():
            return pd.DataFrame()
        df = pd.read_parquet(pq)
        if df.empty:
            return df
        df["timestamp_utc"] = pd.to_datetime(df["timestamp_utc"], utc=True)
        return df.sort_values("timestamp_utc").reset_index(drop=True)

    def _persist(self, cand: SignalCandidate) -> None:
        with self._session_factory() as session:
            session.add(
                SignalJournalRecord(
                    symbol=cand.symbol,
                    timeframe=cand.timeframe,
                    higher_timeframe=cand.higher_timeframe,
                    action=cand.action.value,
                    strategy_id=cand.strategy_id,
                    strategy_version=cand.strategy_version,
                    regime=cand.regime,
                    entry_price=str(cand.entry_price) if cand.entry_price is not None else None,
                    entry_zone=[str(x) for x in cand.entry_zone],
                    stop_loss=str(cand.stop_loss) if cand.stop_loss is not None else None,
                    targets=[str(x) for x in cand.targets],
                    reward_risk_ratio=(
                        str(cand.reward_risk_ratio) if cand.reward_risk_ratio is not None else None
                    ),
                    confidence=cand.confidence,
                    evidence=cand.evidence,
                    opposing_evidence=cand.opposing_evidence,
                    invalidation_reason=cand.invalidation_reason,
                    explanation=cand.explanation,
                    rejected_strategies=cand.rejected_strategies,
                    candle_timestamp_utc=cand.candle_timestamp_utc,
                    generated_at_utc=cand.generated_at_utc,
                )
            )
            session.commit()

    def scan(
        self,
        symbols: list[str] | None = None,
        timeframes: list[str] | None = None,
    ) -> dict[str, Any]:
        target_symbols = [s.upper() for s in (symbols or self._settings.tracked_symbol_list)]
        target_tfs = timeframes or ["15m", "1h"]
        now = datetime.now(timezone.utc)
        signals: list[dict[str, Any]] = []

        for sym in target_symbols:
            for tf_str in target_tfs:
                tf = Timeframe(tf_str)
                htf = HTF_MAP.get(tf.value)
                raw_df = self._load_df(sym, tf.value)

                if raw_df.empty:
                    ctx = StrategyContext(
                        symbol=sym,
                        timeframe=tf.value,
                        higher_timeframe=htf,
                        features_df=pd.DataFrame(),
                        regime="INSUFFICIENT_DATA",
                        regime_confidence=0.0,
                        feed_invalid=True,
                    )
                    cand = self._router.route(ctx)
                    if self._ml_advisor is not None:
                        advisory = self._ml_advisor.predict_advisory(sym, tf.value, feat_df)
                        if advisory is not None:
                            cand = cand.model_copy(update=advisory)
                    self._persist(cand)
                    signals.append(cand.model_dump(mode="json"))
                    continue

                # Evaluate strictly on latest closed candle (drop currently forming bar if still open)
                feat_df = compute_features(raw_df)
                latest_ts = feat_df.iloc[-1]["timestamp_utc"].to_pydatetime().astimezone(timezone.utc)
                if len(feat_df) >= 2 and (now - latest_ts).total_seconds() < tf.seconds:
                    feat_df = feat_df.iloc[:-1].copy()
                    latest_ts = feat_df.iloc[-1]["timestamp_utc"].to_pydatetime().astimezone(timezone.utc)

                lag_s = max(0.0, (now - latest_ts).total_seconds())
                feed_stale = lag_s > (tf.seconds * 4)

                reg = classify_regime_at_row(
                    feat_df.iloc[-1], bar_count=len(feat_df), feed_stale=feed_stale
                )

                htf_regime = None
                htf_ema_align = None
                if htf:
                    htf_df = self._load_df(sym, htf)
                    if not htf_df.empty:
                        htf_feat = compute_features(htf_df)
                        htf_reg = classify_regime_at_row(htf_feat.iloc[-1], bar_count=len(htf_feat))
                        htf_regime = htf_reg["regime"]
                        htf_ema_align = htf_reg["ema_alignment"]

                ctx = StrategyContext(
                    symbol=sym,
                    timeframe=tf.value,
                    higher_timeframe=htf,
                    features_df=feat_df,
                    regime=reg["regime"],
                    regime_confidence=reg["confidence"],
                    htf_regime=htf_regime,
                    htf_ema_alignment=htf_ema_align,
                    feed_stale=feed_stale,
                )
                cand = self._router.route(ctx)
                self._persist(cand)
                signals.append(cand.model_dump(mode="json"))

        return {
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "scanned_at_utc": now.isoformat(),
            "count": len(signals),
            "signals": signals,
        }

    def get_latest(self, limit: int = 20) -> dict[str, Any]:
        with self._session_factory() as session:
            rows = session.scalars(
                select(SignalJournalRecord)
                .order_by(SignalJournalRecord.generated_at_utc.desc())
                .limit(limit)
            ).all()
        items = [
            {
                "id": r.id,
                "symbol": r.symbol,
                "timeframe": r.timeframe,
                "higher_timeframe": r.higher_timeframe,
                "action": r.action,
                "strategy_id": r.strategy_id,
                "strategy_version": r.strategy_version,
                "regime": r.regime,
                "entry_price": r.entry_price,
                "entry_zone": r.entry_zone or [],
                "stop_loss": r.stop_loss,
                "targets": r.targets or [],
                "reward_risk_ratio": r.reward_risk_ratio,
                "confidence": r.confidence,
                "evidence": r.evidence or [],
                "opposing_evidence": r.opposing_evidence or [],
                "invalidation_reason": r.invalidation_reason,
                "explanation": r.explanation,
                "rejected_strategies": r.rejected_strategies or [],
                "candle_timestamp_utc": r.candle_timestamp_utc.isoformat() if r.candle_timestamp_utc else None,
                "generated_at_utc": r.generated_at_utc.isoformat() if r.generated_at_utc else None,
            }
            for r in rows
        ]
        return {"count": len(items), "signals": items}
