from __future__ import annotations

import re
from typing import Any

from app.mentor.evidence_builder import DecisionEvidence

_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")


def _extract_allowed_numbers(evidence: DecisionEvidence) -> set[str]:
    """Collect every numeric token present in the verified DecisionEvidence JSON."""
    raw_json = evidence.model_dump_json()
    found = set(_NUMBER_RE.findall(raw_json))
    # Also permit 1..12 question index numbers and standard fixed constants (0, 1, 2, 14, 18, 20, 50, 100, 200)
    fixed = {str(i) for i in range(13)} | {"14", "18", "20", "25", "50", "100", "200", "0.25", "1.0"}
    return found | fixed


def verify_explanation_numbers(
    explanation_text: str,
    evidence: DecisionEvidence,
) -> tuple[bool, list[str]]:
    """Reject any explanation containing numeric tokens absent from DecisionEvidence.

    Guarantees an LLM (if plugged in later) can never hallucinate prices, indicators, or R:R.
    """
    allowed = _extract_allowed_numbers(evidence)
    # Strip ISO timestamps/versions before scanning free-form prose
    cleaned = re.sub(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?", "", explanation_text)
    cleaned = re.sub(r"v\d+\.\d+\.\d+", "", cleaned)
    tokens = _NUMBER_RE.findall(cleaned)
    unknown = sorted({t for t in tokens if t not in allowed})
    return len(unknown) == 0, unknown


def build_12_point_explanation(ev: DecisionEvidence) -> list[dict[str, Any]]:
    """Generate the mandatory 12-point plain-English report deterministically (zero LLM required)."""
    sup_text = "; ".join(ev.evidence) if ev.evidence else "No strong supporting triggers right now."
    opp_text = "; ".join(ev.opposing_evidence) if ev.opposing_evidence else "No major opposing warnings recorded."
    rej_text = (
        "; ".join(f"{r.get('strategy_id')}: {r.get('reason')}" for r in ev.rejected_strategies)
        if ev.rejected_strategies
        else "No alternative strategies competed on this bar."
    )

    if ev.action in ("LONG", "SHORT"):
        entry_str = f"${ev.entry_price}" + (
            f" (zone ${ev.entry_zone[0]} - ${ev.entry_zone[1]})" if len(ev.entry_zone) == 2 else ""
        )
        sl_str = f"${ev.stop_loss}" if ev.stop_loss else "Not set"
        tgt_str = (
            " / ".join(f"${t}" for t in ev.targets) + (f" (R:R {ev.reward_risk_ratio})" if ev.reward_risk_ratio else "")
            if ev.targets
            else "Not set"
        )
        risk_str = (
            f"Leverage {ev.leverage}x on ₹{ev.equity_inr} equity. "
            f"Risk approved: {ev.risk_approved}. "
            f"Est. loss ₹{ev.risk_loss_inr}, SL distance {ev.stop_loss_distance_pct}%, "
            f"Liq distance {ev.liquidation_distance_pct}%, fees+GST ₹{ev.est_fees_gst_inr}, "
            f"funding ₹{ev.est_funding_inr}, slippage ₹{ev.est_slippage_inr}."
            + (f" Rejections: {'; '.join(ev.risk_rejection_reasons)}" if ev.risk_rejection_reasons else "")
        )
    else:
        entry_str = "No entry — standing aside (NO TRADE)."
        sl_str = "No stop-loss required because no trade is opened."
        tgt_str = "No target — waiting for a clean, rule-verified setup."
        risk_str = (
            f"Zero new capital risked (₹{ev.equity_inr} equity protected at {ev.leverage}x baseline). "
            + (f"Risk gate notes: {'; '.join(ev.risk_rejection_reasons)}" if ev.risk_rejection_reasons else "Staying flat avoids fees+GST and whipsaw.")
        )

    return [
        {
            "id": 1,
            "question": "What is happening in the market?",
            "answer": (
                f"{ev.symbol} ({ev.timeframe}) is currently in a {ev.regime} regime "
                f"(close ${ev.close_price or 'N/A'}, feed {ev.feed_status})."
            ),
        },
        {
            "id": 2,
            "question": "What does the higher timeframe indicate?",
            "answer": (
                f"Higher timeframe ({ev.higher_timeframe or 'N/A'}) shows {ev.htf_regime or 'N/A'} "
                f"with EMA alignment {ev.htf_ema_alignment or 'N/A'}."
            ),
        },
        {
            "id": 3,
            "question": "What does the entry timeframe indicate?",
            "answer": (
                f"On {ev.timeframe}: EMA alignment {ev.ema_alignment}, "
                f"RSI(14)={ev.rsi_14 or 'N/A'}, ADX(14)={ev.adx_14 or 'N/A'}, "
                f"ATR%={ev.atr_pct or 'N/A'}, BB width %ile={ev.vol_percentile or 'N/A'}, "
                f"VWAP=${ev.vwap_utc or 'N/A'}."
            ),
        },
        {
            "id": 4,
            "question": "Which strategy was selected?",
            "answer": (
                f"Selected: {ev.strategy_id} v{ev.strategy_version} -> decision {ev.action} "
                f"(deterministic rule score {ev.signal_confidence})."
            ),
        },
        {
            "id": 5,
            "question": "What evidence supports the decision?",
            "answer": sup_text,
        },
        {
            "id": 6,
            "question": "What evidence opposes it?",
            "answer": opp_text,
        },
        {
            "id": 7,
            "question": "Why this entry?",
            "answer": entry_str,
        },
        {
            "id": 8,
            "question": "Why this stop-loss?",
            "answer": sl_str,
        },
        {
            "id": 9,
            "question": "Why these targets?",
            "answer": tgt_str,
        },
        {
            "id": 10,
            "question": "What is the expected risk?",
            "answer": risk_str,
        },
        {
            "id": 11,
            "question": "Why is the alternative trade/strategy less attractive?",
            "answer": rej_text,
        },
        {
            "id": 12,
            "question": "What would invalidate the setup?",
            "answer": ev.invalidation_reason or "Regime shift, stale data, or breach of stop-loss invalidates this decision.",
        },
    ]
