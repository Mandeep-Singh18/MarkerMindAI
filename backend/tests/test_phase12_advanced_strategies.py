from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pandas as pd

from app.strategies.advanced import (
    FvgRetestStrategy,
    LiquiditySweepStrategy,
    VwapReversionStrategy,
)
from app.strategies.base import SignalAction, StrategyContext
from app.strategies.router import StrategyRouter


def _feature_context(
    rows: list[dict],
    *,
    symbol: str = "BTCUSD",
    htf_regime: str | None = None,
    htf_ema_alignment: str | None = None,
) -> StrategyContext:
    frame = pd.DataFrame(rows)
    return StrategyContext(
        symbol=symbol,
        timeframe="15m",
        higher_timeframe="4h",
        features_df=frame,
        regime="SIDEWAYS",
        regime_confidence=0.7,
        htf_regime=htf_regime,
        htf_ema_alignment=htf_ema_alignment,
    )


def _flat_rows(count: int = 31) -> list[dict]:
    start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    return [
        {
            "timestamp_utc": pd.Timestamp(start + timedelta(minutes=15 * index)),
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.0,
            "volume": 1000.0,
            "atr_14": 1.0,
            "ema_20": 100.0,
            "ema_50": 99.0,
            "rvol_20": 1.0,
            "swing_low_confirmed": None,
            "swing_high_confirmed": None,
            "rejection": None,
        }
        for index in range(count)
    ]


def test_vwap_reversion_requires_causal_band_rejection_and_trend_filter() -> None:
    rows = _flat_rows()
    rows[-1].update(
        {
            "open": 89.0,
            "high": 92.0,
            "low": 88.0,
            "close": 90.0,
            "ema_20": 105.0,
            "ema_50": 100.0,
            "rejection": "BULLISH_REJECTION",
        }
    )
    strategy = VwapReversionStrategy()
    candidate = strategy.generate_signal(_feature_context(rows))
    assert strategy.experimental is True
    assert candidate.action == SignalAction.LONG
    assert candidate.targets[0] > candidate.entry_price > candidate.stop_loss
    assert all(value % Decimal("0.5") == 0 for value in (candidate.entry_price, candidate.stop_loss, *candidate.targets))


def test_liquidity_sweep_uses_only_previously_confirmed_swing() -> None:
    rows = _flat_rows()
    rows[-2]["swing_low_confirmed"] = 99.0
    rows[-1].update(
        {
            "open": 99.0,
            "high": 101.0,
            "low": 98.0,
            "close": 100.0,
            "rvol_20": 2.0,
            "rejection": "BULLISH_REJECTION",
        }
    )
    candidate = LiquiditySweepStrategy().generate_signal(_feature_context(rows))
    assert candidate.action == SignalAction.LONG
    assert candidate.stop_loss < candidate.entry_price < candidate.targets[0]

    rows[-2]["swing_low_confirmed"] = None
    rows[-1]["swing_low_confirmed"] = 99.0
    no_prior_swing = LiquiditySweepStrategy().generate_signal(_feature_context(rows))
    assert no_prior_swing.action == SignalAction.NO_TRADE


def test_fvg_retest_requires_a_later_retest_and_htf_alignment() -> None:
    rows = _flat_rows()
    rows[26]["high"] = 100.0
    rows[28].update({"low": 102.0, "high": 103.0})
    rows[-1].update({"open": 102.0, "high": 104.0, "low": 101.0, "close": 103.0})
    context = _feature_context(rows, htf_regime="STRONG_UPTREND")
    candidate = FvgRetestStrategy().generate_signal(context)
    assert candidate.action == SignalAction.LONG
    assert candidate.entry_price < candidate.targets[0]

    unaligned = _feature_context(rows, htf_regime="STRONG_DOWNTREND")
    assert FvgRetestStrategy().generate_signal(unaligned).action == SignalAction.NO_TRADE


def test_experimental_candidates_are_skipped_unless_explicitly_enabled() -> None:
    rows = _flat_rows()
    rows[-1].update(
        {
            "open": 89.0,
            "high": 92.0,
            "low": 88.0,
            "close": 90.0,
            "ema_20": 105.0,
            "ema_50": 100.0,
            "rejection": "BULLISH_REJECTION",
        }
    )
    context = _feature_context(rows)
    default_result = StrategyRouter(strategies=[VwapReversionStrategy()]).route(context)
    assert any(item["reason"] == "Experimental strategy skipped." for item in default_result.rejected_strategies)

    research_result = StrategyRouter(
        strategies=[VwapReversionStrategy()],
        include_experimental=True,
    ).route(context)
    assert research_result.action == SignalAction.LONG
