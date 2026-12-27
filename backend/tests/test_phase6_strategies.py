from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx
import pandas as pd

from app.adapters.delta import DeltaAdapter
from app.analysis.features import compute_features
from app.core.config import Settings
from app.main import create_app
from app.strategies.base import SignalAction, SignalCandidate, Strategy, StrategyContext
from app.strategies.range_mean_reversion import RangeMeanReversionStrategy
from app.strategies.router import StrategyRouter
from app.strategies.trend_pullback import TrendPullbackStrategy
from app.strategies.volatility_breakout import VolatilityBreakoutStrategy


def _build_df(rows: list[tuple[float, float, float, float, float]]) -> pd.DataFrame:
    base = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    return pd.DataFrame(
        [
            {
                "timestamp_utc": pd.Timestamp(base + timedelta(hours=i)),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": v,
            }
            for i, (o, h, lo, c, v) in enumerate(rows)
        ]
    )


def _make_trend_pullback_ctx(regime: str, htf_regime: str | None) -> StrategyContext:
    rows = []
    px = 50000.0 if regime == "STRONG_UPTREND" else 52000.0
    for i in range(60):
        step = 20.0 if regime == "STRONG_UPTREND" else -20.0
        o = px
        c = px + step
        h = max(o, c) + 15.0
        lo = min(o, c) - 15.0
        rows.append((o, h, lo, c, 100.0))
        px = c
    df = compute_features(_build_df(rows))
    # Force final bar to touch EMA20 value zone and close confirmingly
    ema20 = float(df.iloc[-1]["ema_20"])
    if regime == "STRONG_UPTREND":
        df.loc[df.index[-1], ["open", "low", "close", "high"]] = [ema20 - 5.0, ema20 - 20.0, ema20 + 25.0, ema20 + 30.0]
    else:
        df.loc[df.index[-1], ["open", "high", "close", "low"]] = [ema20 + 5.0, ema20 + 20.0, ema20 - 25.0, ema20 - 30.0]

    return StrategyContext(
        symbol="BTCUSD",
        timeframe="1h",
        higher_timeframe="4h",
        features_df=df,
        regime=regime,
        regime_confidence=0.80,
        htf_regime=htf_regime,
        htf_ema_alignment="BULLISH_ALIGNED_20_50_200" if htf_regime == "STRONG_UPTREND" else (
            "BEARISH_ALIGNED_20_50_200" if htf_regime == "STRONG_DOWNTREND" else None
        ),
    )


def test_strategy_a_trend_pullback_long_short_and_htf_rejection() -> None:
    strat = TrendPullbackStrategy()

    # Valid LONG
    sig_long = strat.generate_signal(_make_trend_pullback_ctx("STRONG_UPTREND", "STRONG_UPTREND"))
    assert sig_long.action == SignalAction.LONG
    assert isinstance(sig_long.entry_price, Decimal)
    assert sig_long.stop_loss < sig_long.entry_price
    assert sig_long.reward_risk_ratio == Decimal("2.00")

    # Valid SHORT
    sig_short = strat.generate_signal(_make_trend_pullback_ctx("STRONG_DOWNTREND", "STRONG_DOWNTREND"))
    assert sig_short.action == SignalAction.SHORT
    assert sig_short.stop_loss > sig_short.entry_price

    # Opposing / missing HTF rejected -> NO_TRADE
    sig_no_htf = strat.generate_signal(_make_trend_pullback_ctx("STRONG_UPTREND", None))
    assert sig_no_htf.action == SignalAction.NO_TRADE
    sig_opp_htf = strat.generate_signal(_make_trend_pullback_ctx("STRONG_UPTREND", "STRONG_DOWNTREND"))
    assert sig_opp_htf.action == SignalAction.NO_TRADE


def test_strategy_b_range_mean_reversion_and_breakout_filter() -> None:
    strat = RangeMeanReversionStrategy()
    rows = [(100.0, 105.0, 95.0, 100.0, 100.0) for _ in range(40)]
    df = compute_features(_build_df(rows))
    df.loc[df.index[-1], ["open", "high", "low", "close", "rsi_14", "adx_14", "rvol_20", "rejection"]] = [
        96.0, 96.5, 94.0, 96.2, 30.0, 15.0, 1.0, "BULLISH_REJECTION"
    ]
    ctx = StrategyContext(
        symbol="XAUTUSD", timeframe="1h", higher_timeframe="4h", features_df=df, regime="SIDEWAYS", regime_confidence=0.75
    )
    sig = strat.generate_signal(ctx)
    assert sig.action == SignalAction.LONG
    assert sig.stop_loss < sig.entry_price

    # Breakout filter blocks entry when ADX >= 26
    df_brk = df.copy()
    df_brk.loc[df_brk.index[-1], "adx_14"] = 30.0
    ctx_brk = StrategyContext(
        symbol="XAUTUSD", timeframe="1h", higher_timeframe="4h", features_df=df_brk, regime="SIDEWAYS", regime_confidence=0.75
    )
    assert strat.generate_signal(ctx_brk).action == SignalAction.NO_TRADE


def test_strategy_c_volatility_breakout_and_weak_volume_rejection() -> None:
    strat = VolatilityBreakoutStrategy()
    rows = [(100.0, 101.0, 99.0, 100.0, 100.0) for _ in range(40)]
    df = compute_features(_build_df(rows))
    df.loc[df.index[-1], ["open", "high", "low", "close", "rvol_20", "macd_hist", "roc_10"]] = [
        100.5, 103.5, 100.4, 103.2, 2.0, 0.5, 3.2
    ]
    ctx = StrategyContext(
        symbol="BTCUSD",
        timeframe="1h",
        higher_timeframe="4h",
        features_df=df,
        regime="VOLATILITY_COMPRESSION",
        regime_confidence=0.82,
    )
    sig = strat.generate_signal(ctx)
    assert sig.action == SignalAction.LONG
    assert sig.stop_loss < sig.entry_price

    # Weak volume rejected
    df_weak = df.copy()
    df_weak.loc[df_weak.index[-1], "rvol_20"] = 0.8
    ctx_weak = StrategyContext(
        symbol="BTCUSD",
        timeframe="1h",
        higher_timeframe="4h",
        features_df=df_weak,
        regime="VOLATILITY_COMPRESSION",
        regime_confidence=0.82,
    )
    assert strat.generate_signal(ctx_weak).action == SignalAction.NO_TRADE


class _DummySignalStrategy(Strategy):
    def __init__(self, sid: str, action: SignalAction):
        self.strategy_id = sid
        self.name = sid
        self.version = "1.0.0"
        self.allowed_regimes = ["SIDEWAYS"]
        self._action = action

    def evaluate(self, ctx: StrategyContext):
        return True, self._action, ["dummy"], []

    def calculate_entry(self, ctx: StrategyContext, action: SignalAction):
        return Decimal("100.00"), [Decimal("99.50"), Decimal("100.50")]

    def calculate_invalidation(self, ctx: StrategyContext, action: SignalAction):
        return (Decimal("95.00") if action == SignalAction.LONG else Decimal("105.00")), "dummy"

    def calculate_targets(self, ctx: StrategyContext, action: SignalAction, entry: Decimal, stop: Decimal):
        return [Decimal("110.00") if action == SignalAction.LONG else Decimal("90.00")]

    def calculate_confidence(self, ctx: StrategyContext, evidence, opposing):
        return 0.70

    def get_explanation(self, candidate: SignalCandidate):
        return "dummy"


def test_router_conflict_and_safety_halts() -> None:
    df = compute_features(_build_df([(100.0, 102.0, 98.0, 100.0, 100.0) for _ in range(40)]))

    # Conflict resolution: LONG vs SHORT -> NO_TRADE
    router_conflict = StrategyRouter(
        strategies=[
            _DummySignalStrategy("dummy_long", SignalAction.LONG),
            _DummySignalStrategy("dummy_short", SignalAction.SHORT),
        ]
    )
    ctx = StrategyContext(
        symbol="BTCUSD", timeframe="1h", higher_timeframe="4h", features_df=df, regime="SIDEWAYS", regime_confidence=0.7
    )
    out = router_conflict.route(ctx)
    assert out.action == SignalAction.NO_TRADE
    assert "CONFLICTING_SIGNALS" in (out.invalidation_reason or "")

    # UNSTABLE, INSUFFICIENT_DATA, and 1m quarantine -> NO_TRADE
    default_router = StrategyRouter()
    for bad_regime in ("UNSTABLE", "INSUFFICIENT_DATA"):
        bad_ctx = StrategyContext(
            symbol="BTCUSD", timeframe="1h", higher_timeframe="4h", features_df=df, regime=bad_regime, regime_confidence=0.5
        )
        assert default_router.route(bad_ctx).action == SignalAction.NO_TRADE

    m1_ctx = StrategyContext(
        symbol="BTCUSD", timeframe="1m", higher_timeframe="15m", features_df=df, regime="SIDEWAYS", regime_confidence=0.7
    )
    assert default_router.route(m1_ctx).action == SignalAction.NO_TRADE


def test_strategy_signal_no_look_ahead() -> None:
    rows = [(50000.0 + i * 10.0, 50030.0 + i * 10.0, 49970.0 + i * 10.0, 50010.0 + i * 10.0, 200.0) for i in range(60)]
    cutoff = 45
    mut_rows = rows[: cutoff + 1] + [(40000.0, 41000.0, 39000.0, 40500.0, 99999.0) for _ in range(cutoff + 1, 60)]

    f_orig = compute_features(_build_df(rows)).iloc[: cutoff + 1]
    f_mut = compute_features(_build_df(mut_rows)).iloc[: cutoff + 1]

    strat = TrendPullbackStrategy()
    c1 = StrategyContext(
        symbol="BTCUSD", timeframe="1h", higher_timeframe="4h", features_df=f_orig,
        regime="STRONG_UPTREND", regime_confidence=0.8, htf_regime="STRONG_UPTREND", htf_ema_alignment="BULLISH_ALIGNED_20_50_200"
    )
    c2 = StrategyContext(
        symbol="BTCUSD", timeframe="1h", higher_timeframe="4h", features_df=f_mut,
        regime="STRONG_UPTREND", regime_confidence=0.8, htf_regime="STRONG_UPTREND", htf_ema_alignment="BULLISH_ALIGNED_20_50_200"
    )
    s1 = strat.generate_signal(c1)
    s2 = strat.generate_signal(c2)
    assert s1.action == s2.action
    assert s1.entry_price == s2.entry_price
    assert s1.stop_loss == s2.stop_loss
    assert s1.targets == s2.targets


async def test_strategy_and_signal_api_endpoints(test_settings: Settings, mock_adapter: DeltaAdapter) -> None:
    p_root = Path(test_settings.parquet_data_dir)
    for sym in ("BTCUSD", "XAUTUSD"):
        d = p_root / "processed" / "delta_india" / sym
        d.mkdir(parents=True, exist_ok=True)
        for tf, freq in (("15m", "15min"), ("1h", "1h"), ("4h", "4h")):
            df = _build_df([(49000.0 + i * 5.0, 49020.0 + i * 5.0, 48980.0 + i * 5.0, 49005.0 + i * 5.0, 150.0) for i in range(60)])
            df["timestamp_utc"] = pd.date_range(
                end=datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0),
                periods=60,
                freq=freq,
                tz="UTC",
            )
            df.to_parquet(d / f"{tf}.parquet", index=False)

    app = create_app(settings=test_settings, adapter=mock_adapter)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_st = await client.get("/api/v1/strategies")
        assert r_st.status_code == 200
        assert r_st.json()["count"] == 3

        r_sc = await client.get("/api/v1/signals/scan?symbols=BTCUSD,XAUTUSD&timeframes=15m,1h")
        assert r_sc.status_code == 200
        sc = r_sc.json()
        assert sc["count"] == 4
        assert sc["paper_trading_only"] is True

        r_lt = await client.get("/api/v1/signals/latest?limit=10")
        assert r_lt.status_code == 200
        assert r_lt.json()["count"] == 4
