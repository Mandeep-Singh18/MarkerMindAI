from __future__ import annotations

import uuid
from collections import Counter
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.mentor.evidence_builder import DecisionEvidence, build_decision_evidence
from app.mentor.explainer import build_12_point_explanation
from app.paper.paper_engine import PaperTradingEngine
from app.services.analysis_service import AnalysisService
from app.services.live_monitor import DeltaLiveMonitor
from app.services.risk_backtest_service import RiskBacktestService
from app.services.strategy_service import HTF_MAP, StrategyService
from app.storage.models import (
    MentorMistakeRecord,
    MentorPredictionRecord,
    MentorSessionRecord,
    UserTradeIdeaRecord,
)


class MentorService:
    """Trading Mentor Mode orchestrator (Learn, Think First, Independent Trader).

    Strictly isolated from `live_paper` and `historical_backtest` P&L.
    Never invokes an LLM to invent numbers or confidence scores.
    """

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        analysis_service: AnalysisService,
        strategy_service: StrategyService,
        risk_service: RiskBacktestService,
        live_monitor: DeltaLiveMonitor,
        paper_engine: PaperTradingEngine,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._analysis = analysis_service
        self._strategy = strategy_service
        self._risk = risk_service
        self._live = live_monitor
        self._paper = paper_engine

    async def generate_report(
        self,
        symbol: str = "BTCUSD",
        timeframe: str = "1h",
        mode: str = "learn",
    ) -> dict[str, Any]:
        sym = symbol.upper()
        norm_mode = (
            "think_first"
            if mode.lower() in ("think_first", "think-first", "think")
            else ("independent_trader" if mode.lower() in ("independent_trader", "independent") else "learn_mode")
        )

        reg = await self._analysis.get_regime(sym, timeframe)
        htf = HTF_MAP.get(timeframe)
        htf_reg = await self._analysis.get_regime(sym, htf) if htf else None
        scan = self._strategy.scan(symbols=[sym], timeframes=[timeframe])
        sig = scan["signals"][0]

        risk_data: dict[str, Any] | None = None
        if sig["action"] in ("LONG", "SHORT") and sig.get("entry_price") and sig.get("stop_loss"):
            risk_data = self._risk.evaluate_risk(
                symbol=sym,
                side=sig["action"],
                entry_price=Decimal(sig["entry_price"]),
                stop_loss=Decimal(sig["stop_loss"]),
                target_price=Decimal(sig["targets"][0]) if sig.get("targets") else None,
                leverage=self._settings.default_paper_leverage,
                source_context="mentor_report",
            )

        snap = await self._live.get_snapshot()
        evidence: DecisionEvidence = build_decision_evidence(
            symbol=sym,
            timeframe=timeframe,
            regime_data=reg,
            htf_regime_data=htf_reg,
            signal_data=sig,
            risk_data=risk_data,
            feed_status=snap.status.value,
            paper_engine_state=self._paper.state.value,
            leverage=self._settings.default_paper_leverage,
            equity_inr=Decimal(str(self._settings.virtual_account_balance_inr)),
        )
        points = build_12_point_explanation(evidence)
        session_id = f"MS-{uuid.uuid4().hex[:10].upper()}"
        revealed = norm_mode != "think_first"

        with self._session_factory() as db:
            db.add(
                MentorSessionRecord(
                    session_id=session_id,
                    mode=norm_mode,
                    symbol=sym,
                    timeframe=timeframe,
                    system_action=evidence.action,
                    evidence_json=evidence.model_dump(mode="json"),
                    explanation_points=points,
                    revealed=revealed,
                )
            )
            db.commit()

        if not revealed:
            # Think First Mode: mask the system decision until the user submits a guess!
            return {
                "paper_trading_only": self._settings.paper_trading_only,
                "real_order_placement_enabled": self._settings.real_order_placement_enabled,
                "session_id": session_id,
                "mode": norm_mode,
                "symbol": sym,
                "timeframe": timeframe,
                "revealed": False,
                "system_action": "MASKED",
                "prompt": "Predict LONG, SHORT, or NO_TRADE using the objective market evidence below, then submit to reveal the system's decision.",
                "market_context": {
                    "regime": evidence.regime,
                    "ema_alignment": evidence.ema_alignment,
                    "htf_regime": evidence.htf_regime,
                    "close_price": evidence.close_price,
                    "rsi_14": evidence.rsi_14,
                    "adx_14": evidence.adx_14,
                    "atr_pct": evidence.atr_pct,
                    "vol_percentile": evidence.vol_percentile,
                    "vwap_utc": evidence.vwap_utc,
                },
                "explanation_points": [],
                "evidence_json": None,
            }

        return {
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "session_id": session_id,
            "mode": norm_mode,
            "symbol": sym,
            "timeframe": timeframe,
            "revealed": True,
            "system_action": evidence.action,
            "explanation_points": points,
            "evidence_json": evidence.model_dump(mode="json"),
        }

    def submit_think_first(
        self,
        session_id: str,
        user_guess: str,
        user_reasoning: str = "",
    ) -> dict[str, Any]:
        guess = user_guess.upper().replace(" ", "_")
        if guess not in ("LONG", "SHORT", "NO_TRADE"):
            raise ValueError("user_guess must be LONG, SHORT, or NO_TRADE.")

        with self._session_factory() as db:
            rec = db.scalar(
                select(MentorSessionRecord).where(MentorSessionRecord.session_id == session_id)
            )
            if rec is None:
                raise ValueError(f"Mentor session '{session_id}' not found.")

            sys_action = rec.system_action
            aligned = guess == sys_action
            ev = rec.evidence_json or {}
            mistakes: list[str] = []

            if not aligned:
                if ev.get("regime") in ("UNSTABLE", "INSUFFICIENT_DATA") and guess in ("LONG", "SHORT"):
                    tag = "TRADING_IN_UNSTABLE_REGIME"
                    mistakes.append(tag)
                    db.add(
                        MentorMistakeRecord(
                            mode="think_first",
                            symbol=rec.symbol,
                            tag=tag,
                            description=f"Guessed {guess} while regime was {ev.get('regime')}.",
                        )
                    )
                if ev.get("htf_regime") == "STRONG_DOWNTREND" and guess == "LONG":
                    tag = "IGNORING_HTF_TREND"
                    mistakes.append(tag)
                    db.add(
                        MentorMistakeRecord(
                            mode="think_first",
                            symbol=rec.symbol,
                            tag=tag,
                            description="Guessed LONG against a STRONG_DOWNTREND higher timeframe.",
                        )
                    )
                if ev.get("htf_regime") == "STRONG_UPTREND" and guess == "SHORT":
                    tag = "IGNORING_HTF_TREND"
                    mistakes.append(tag)
                    db.add(
                        MentorMistakeRecord(
                            mode="think_first",
                            symbol=rec.symbol,
                            tag=tag,
                            description="Guessed SHORT against a STRONG_UPTREND higher timeframe.",
                        )
                    )
                if sys_action == "NO_TRADE" and guess in ("LONG", "SHORT"):
                    tag = "FORCED_TRADE_WITHOUT_SETUP"
                    mistakes.append(tag)
                    db.add(
                        MentorMistakeRecord(
                            mode="think_first",
                            symbol=rec.symbol,
                            tag=tag,
                            description=f"Guessed {guess} when the router correctly chose NO_TRADE.",
                        )
                    )

            feedback = (
                f"Aligned! Both you and MarketMind AI selected {sys_action}."
                if aligned
                else f"Mismatch: you guessed {guess}, while MarketMind AI chose {sys_action}. Review points 5, 6, and 12."
            )
            rec.revealed = True
            db.add(
                MentorPredictionRecord(
                    session_id=session_id,
                    symbol=rec.symbol,
                    timeframe=rec.timeframe,
                    user_guess=guess,
                    user_reasoning=user_reasoning,
                    system_action=sys_action,
                    aligned=aligned,
                    feedback=feedback,
                )
            )
            db.commit()

            return {
                "session_id": session_id,
                "revealed": True,
                "user_guess": guess,
                "system_action": sys_action,
                "aligned": aligned,
                "feedback": feedback,
                "mistake_tags": mistakes,
                "explanation_points": rec.explanation_points,
                "evidence_json": rec.evidence_json,
            }

    def submit_trade_idea(
        self,
        symbol: str,
        side: str,
        entry_price: Decimal,
        stop_loss: Decimal,
        target_price: Decimal | None = None,
        leverage: int = 25,
        reasoning: str = "",
    ) -> dict[str, Any]:
        sym = symbol.upper()
        side_u = side.upper()
        risk_decision = self._risk.evaluate_risk(
            symbol=sym,
            side=side_u,
            entry_price=entry_price,
            stop_loss=stop_loss,
            target_price=target_price,
            leverage=leverage,
            source_context="independent_trader",
        )

        mistake_tags: list[str] = []
        with self._session_factory() as db:
            for r in risk_decision.get("rejection_reasons", []):
                code = r.split(":", 1)[0]
                if code in (
                    "PRE_LIQUIDATION_STOP_GATE",
                    "MIN_LOT_EXCEEDS_RISK_BUDGET",
                    "UNSUPPORTED_EXCHANGE_LEVERAGE",
                    "MIN_RR_NOT_MET",
                    "INVALID_STOP",
                ):
                    mistake_tags.append(code)
                    db.add(
                        MentorMistakeRecord(
                            mode="independent_trader",
                            symbol=sym,
                            tag=code,
                            description=r,
                        )
                    )

            idea_id = f"IDEA-{uuid.uuid4().hex[:10].upper()}"
            db.add(
                UserTradeIdeaRecord(
                    idea_id=idea_id,
                    symbol=sym,
                    side=side_u,
                    entry_price=str(entry_price),
                    stop_loss=str(stop_loss),
                    target_price=str(target_price) if target_price is not None else None,
                    leverage=leverage,
                    reasoning=reasoning,
                    risk_approved=bool(risk_decision["approved"]),
                    risk_decision_json=risk_decision,
                    mistake_tags=mistake_tags,
                )
            )
            db.commit()

        return {
            "idea_id": idea_id,
            "symbol": sym,
            "side": side_u,
            "risk_approved": risk_decision["approved"],
            "mistake_tags": mistake_tags,
            "risk_decision": risk_decision,
            "feedback": (
                "Your idea passes the independent Phase 7 Risk Gate (paper-only feedback)."
                if risk_decision["approved"]
                else f"Your idea was blocked by the Risk Gate: {'; '.join(risk_decision.get('rejection_reasons', []))}"
            ),
        }

    def get_progress(self) -> dict[str, Any]:
        with self._session_factory() as db:
            preds = db.scalars(
                select(MentorPredictionRecord).order_by(MentorPredictionRecord.submitted_at_utc.asc())
            ).all()
            ideas = db.scalars(select(UserTradeIdeaRecord)).all()
            mistakes = db.scalars(select(MentorMistakeRecord)).all()

        total_preds = len(preds)
        aligned_count = sum(1 for p in preds if p.aligned)
        accuracy_pct = round((aligned_count / total_preds) * 100.0, 2) if total_preds > 0 else 0.0
        streak = 0
        for p in reversed(preds):
            if p.aligned:
                streak += 1
            else:
                break

        tag_counts = Counter(m.tag for m in mistakes)
        return {
            "paper_trading_only": self._settings.paper_trading_only,
            "real_order_placement_enabled": self._settings.real_order_placement_enabled,
            "think_first_total": total_preds,
            "think_first_aligned": aligned_count,
            "accuracy_vs_system_pct": accuracy_pct,
            "current_alignment_streak": streak,
            "independent_ideas_total": len(ideas),
            "independent_ideas_approved": sum(1 for i in ideas if i.risk_approved),
            "recurring_mistakes": [
                {"tag": tag, "count": count} for tag, count in tag_counts.most_common(10)
            ],
        }
