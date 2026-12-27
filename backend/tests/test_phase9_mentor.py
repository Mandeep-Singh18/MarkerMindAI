from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pandas as pd

from app.adapters.delta import DeltaAdapter
from app.core.config import Settings
from app.main import create_app
from app.mentor.evidence_builder import DecisionEvidence
from app.mentor.explainer import build_12_point_explanation, verify_explanation_numbers


def _sample_evidence() -> DecisionEvidence:
    return DecisionEvidence(
        symbol="BTCUSD",
        timeframe="1h",
        higher_timeframe="4h",
        regime="STRONG_UPTREND",
        regime_confidence=0.80,
        ema_alignment="BULLISH_ALIGNED_20_50_200",
        htf_regime="STRONG_UPTREND",
        htf_ema_alignment="BULLISH_ALIGNED_20_50_200",
        action="LONG",
        strategy_id="trend_pullback",
        strategy_version="1.0.0",
        signal_confidence=0.76,
        close_price="49500.0",
        rsi_14="58.4",
        adx_14="29.1",
        atr_pct="0.65",
        vol_percentile="42.0",
        vwap_utc="49410.0",
        entry_price="49500.0",
        entry_zone=["49450.0", "49550.0"],
        stop_loss="49100.0",
        targets=["50300.0", "50700.0"],
        reward_risk_ratio="2.00",
        evidence=["HTF supports uptrend."],
        opposing_evidence=[],
        invalidation_reason="Close below 49100.0 invalidates setup.",
        rejected_strategies=[{"strategy_id": "range_mean_reversion", "reason": "Wrong regime."}],
        leverage=25,
        equity_inr="9000.00",
        risk_approved=False,
        risk_loss_inr="38.50",
        stop_loss_distance_pct="0.81",
        liquidation_distance_pct="3.65",
        est_fees_gst_inr="4.20",
        est_funding_inr="0.50",
        est_slippage_inr="1.60",
        risk_rejection_reasons=["MIN_LOT_EXCEEDS_RISK_BUDGET"],
        feed_status="LIVE",
        paper_engine_state="PAUSED",
    )


def test_12_point_explanation_and_numeric_verification() -> None:
    ev = _sample_evidence()
    points = build_12_point_explanation(ev)
    assert len(points) == 12
    ids = [p["id"] for p in points]
    assert ids == list(range(1, 13))

    full_text = "\n".join(p["answer"] for p in points)
    ok, unknown = verify_explanation_numbers(full_text, ev)
    assert ok is True, f"Unexpected unknown numbers in deterministic template: {unknown}"

    # Tampered / hallucinated explanation MUST be rejected
    tampered = full_text + " Target actually raised to 99999.99 with 87.6% win rate."
    ok_bad, unknown_bad = verify_explanation_numbers(tampered, ev)
    assert ok_bad is False
    assert "99999.99" in unknown_bad
    assert "87.6" in unknown_bad


async def test_mentor_modes_and_api_endpoints(
    test_settings: Settings, mock_adapter: DeltaAdapter
) -> None:
    p_root = Path(test_settings.parquet_data_dir)
    for sym in ("BTCUSD", "XAUTUSD"):
        d = p_root / "processed" / "delta_india" / sym
        d.mkdir(parents=True, exist_ok=True)
        for tf, freq in (("15m", "15min"), ("1h", "1h"), ("4h", "4h")):
            pd.DataFrame(
                [
                    {
                        "timestamp_utc": ts,
                        "open": 49000.0 + i * 5.0,
                        "high": 49020.0 + i * 5.0,
                        "low": 48980.0 + i * 5.0,
                        "close": 49005.0 + i * 5.0,
                        "volume": 150.0,
                    }
                    for i, ts in enumerate(
                        pd.date_range(
                            end=datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0),
                            periods=60,
                            freq=freq,
                            tz="UTC",
                        )
                    )
                ]
            ).to_parquet(d / f"{tf}.parquet", index=False)

    app = create_app(settings=test_settings, adapter=mock_adapter)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Learn Mode returns full 12-point report + raw verified evidence JSON
        r_learn = await client.get("/api/v1/mentor/report?symbol=BTCUSD&timeframe=1h&mode=learn")
        assert r_learn.status_code == 200
        lb = r_learn.json()
        assert lb["revealed"] is True
        assert len(lb["explanation_points"]) == 12
        assert lb["evidence_json"] is not None
        assert lb["paper_trading_only"] is True

        # 2. Think First Mode MASKS system decision until submitted
        r_tf = await client.get("/api/v1/mentor/report?symbol=BTCUSD&timeframe=1h&mode=think_first")
        assert r_tf.status_code == 200
        tb = r_tf.json()
        assert tb["revealed"] is False
        assert tb["system_action"] == "MASKED"
        assert tb["evidence_json"] is None

        # Submit a guess -> reveals decision and scores alignment
        r_sub = await client.post(
            "/api/v1/mentor/think-first/submit",
            json={
                "session_id": tb["session_id"],
                "user_guess": "LONG",
                "user_reasoning": "Testing think-first submission",
            },
        )
        assert r_sub.status_code == 200
        sb = r_sub.json()
        assert sb["revealed"] is True
        assert len(sb["explanation_points"]) == 12
        assert isinstance(sb["aligned"], bool)

        # 3. Independent Trader Mode runs Phase 7 Risk Gate on user idea
        r_idea = await client.post(
            "/api/v1/mentor/ideas",
            json={
                "symbol": "BTCUSD",
                "side": "LONG",
                "entry_price": "50000",
                "stop_loss": "49500",
                "target_price": "51500",
                "leverage": 200,
                "reasoning": "High leverage test",
            },
        )
        assert r_idea.status_code == 200
        ib = r_idea.json()
        assert ib["risk_approved"] is False
        assert len(ib["mistake_tags"]) >= 1

        # 4. Progress endpoint tracks think-first & recurring mistakes
        r_prog = await client.get("/api/v1/mentor/progress")
        assert r_prog.status_code == 200
        pb = r_prog.json()
        assert pb["think_first_total"] == 1
        assert pb["independent_ideas_total"] == 1
        assert len(pb["recurring_mistakes"]) >= 1
