from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import numpy as np
import pandas as pd

from app.adapters.delta import DeltaAdapter
from app.analysis.features import compute_features
from app.analysis.regime import MarketRegime, classify_regime_at_row
from app.core.config import Settings
from app.main import create_app


def _make_ohlcv(closes: list[float], spread: float = 2.0, volume: float = 100.0) -> pd.DataFrame:
    base = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    rows = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c
        h = max(o, c) + spread
        lo = min(o, c) - spread
        rows.append(
            {
                "timestamp_utc": pd.Timestamp(base + timedelta(hours=i)),
                "open": float(o),
                "high": float(h),
                "low": float(lo),
                "close": float(c),
                "volume": float(volume),
            }
        )
    return pd.DataFrame(rows)


def test_known_indicator_values() -> None:
    # Linear uptrend 100 -> 159 (60 bars)
    closes = [100.0 + i for i in range(60)]
    df = _make_ohlcv(closes, spread=1.0, volume=100.0)
    feat = compute_features(df)

    last = feat.iloc[-1]
    assert np.isclose(last["sma_20"], np.mean(closes[-20:]), atol=1e-6)
    assert last["ema_20"] > last["ema_50"]
    assert pd.isna(last["ema_200"])  # < 200 bars -> NEVER padded
    assert last["rsi_14"] > 99.0  # pure uptrend
    assert last["macd"] > 0.0
    assert last["adx_14"] > 50.0
    assert last["atr_14"] > 0.0
    assert last["bb_upper"] > last["bb_middle"] > last["bb_lower"]
    assert np.isclose(last["bb_middle"], last["sma_20"], atol=1e-6)
    assert pd.notna(last["vwap_utc"])
    assert np.isclose(last["rvol_20"], 1.0, atol=1e-6)


def test_strict_no_look_ahead_bias() -> None:
    """Mutating future bars strictly after index t must NEVER alter features/structure/regime <= t."""
    rng = np.random.default_rng(42)
    base_closes = list(50000.0 + np.cumsum(rng.normal(0.0, 50.0, size=140)))
    df_orig = _make_ohlcv(base_closes, spread=30.0, volume=500.0)

    # Wildly mutate all bars AFTER index 90
    cutoff = 90
    mutated_closes = base_closes[: cutoff + 1] + [
        base_closes[cutoff] + (10000.0 if i % 2 == 0 else -10000.0)
        for i in range(cutoff + 1, len(base_closes))
    ]
    df_mut = _make_ohlcv(mutated_closes, spread=30.0, volume=500.0)
    # Also perturb future volumes heavily
    df_mut.loc[cutoff + 1 :, "volume"] = 999999.0

    f_orig = compute_features(df_orig).iloc[: cutoff + 1]
    f_mut = compute_features(df_mut).iloc[: cutoff + 1]

    check_cols = [
        "ema_20", "ema_50", "ema_200", "sma_20", "rsi_14",
        "macd", "macd_signal", "macd_hist", "adx_14", "atr_14",
        "bb_upper", "bb_middle", "bb_lower", "bb_width_pct",
        "vol_percentile", "vwap_utc", "rvol_20",
        "swing_high_confirmed", "swing_low_confirmed",
        "structure_label", "bos", "choch", "rejection",
    ]
    for col in check_cols:
        s1 = f_orig[col]
        s2 = f_mut[col]
        if s1.dtype.kind in ("f", "i"):
            np.testing.assert_allclose(
                s1.to_numpy(dtype=float),
                s2.to_numpy(dtype=float),
                rtol=0,
                atol=1e-12,
                equal_nan=True,
                err_msg=f"Look-ahead leak detected in column '{col}'!",
            )
        else:
            assert s1.fillna("").tolist() == s2.fillna("").tolist(), (
                f"Look-ahead leak detected in structure column '{col}'!"
            )

    r_orig = classify_regime_at_row(f_orig.iloc[cutoff], bar_count=cutoff + 1)
    r_mut = classify_regime_at_row(f_mut.iloc[cutoff], bar_count=cutoff + 1)
    assert r_orig == r_mut


def test_insufficient_data_and_regime_classifications() -> None:
    # Insufficient data
    short_df = _make_ohlcv([100.0 + i for i in range(25)])
    short_feat = compute_features(short_df)
    res_short = classify_regime_at_row(short_feat.iloc[-1], bar_count=len(short_feat))
    assert res_short["regime"] == MarketRegime.INSUFFICIENT_DATA.value

    # Strong uptrend
    up_df = _make_ohlcv([100.0 + i * 2.0 for i in range(120)], spread=1.0)
    up_feat = compute_features(up_df)
    res_up = classify_regime_at_row(up_feat.iloc[-1], bar_count=len(up_feat))
    assert res_up["regime"] == MarketRegime.STRONG_UPTREND.value

    # Strong downtrend
    dn_df = _make_ohlcv([500.0 - i * 2.0 for i in range(120)], spread=1.0)
    dn_feat = compute_features(dn_df)
    res_dn = classify_regime_at_row(dn_feat.iloc[-1], bar_count=len(dn_feat))
    assert res_dn["regime"] == MarketRegime.STRONG_DOWNTREND.value

    # Sideways
    sw_closes = [100.0 + (2.0 if i % 4 < 2 else -2.0) for i in range(120)]
    sw_df = _make_ohlcv(sw_closes, spread=1.0)
    sw_feat = compute_features(sw_df)
    res_sw = classify_regime_at_row(sw_feat.iloc[-1], bar_count=len(sw_feat))
    assert res_sw["regime"] in (
        MarketRegime.SIDEWAYS.value,
        MarketRegime.VOLATILITY_COMPRESSION.value,
    )

    # Volatility compression (deterministic low BB%ile squeeze + weak ADX)
    comp_row = pd.Series(
        {
            "close": 100.0,
            "ema_20": 100.0,
            "ema_50": 100.1,
            "ema_200": 100.2,
            "adx_14": 14.0,
            "plus_di_14": 12.0,
            "minus_di_14": 13.0,
            "rsi_14": 50.0,
            "vol_percentile": 8.0,
            "atr_pct": 0.15,
            "bb_width_pct": 0.35,
            "return_to_atr_ratio": 0.4,
        }
    )
    res_comp = classify_regime_at_row(comp_row, bar_count=200)
    assert res_comp["regime"] == MarketRegime.VOLATILITY_COMPRESSION.value

    # Volatility expansion (high BB%ile + strong bar move)
    exp_row = comp_row.copy()
    exp_row["vol_percentile"] = 94.0
    exp_row["return_to_atr_ratio"] = 2.1
    exp_row["adx_14"] = 28.0
    res_exp = classify_regime_at_row(exp_row, bar_count=200)
    assert res_exp["regime"] == MarketRegime.VOLATILITY_EXPANSION.value

    # Stale feed -> UNSTABLE
    res_stale = classify_regime_at_row(up_feat.iloc[-1], bar_count=len(up_feat), feed_stale=True)
    assert res_stale["regime"] == MarketRegime.UNSTABLE.value


async def test_analysis_api_endpoints(test_settings: Settings, mock_adapter: DeltaAdapter) -> None:
    p_root = Path(test_settings.parquet_data_dir)
    for sym in ("BTCUSD", "XAUTUSD"):
        d = p_root / "processed" / "delta_india" / sym
        d.mkdir(parents=True, exist_ok=True)
        df = _make_ohlcv([49000.0 + i * 10.0 for i in range(80)], spread=5.0)
        df["timestamp_utc"] = pd.date_range(
            end=datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0),
            periods=80,
            freq="1h",
            tz="UTC",
        )
        df.to_parquet(d / "1h.parquet", index=False)

    app = create_app(settings=test_settings, adapter=mock_adapter)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_f = await client.get("/api/v1/analysis/features?symbol=BTCUSD&timeframe=1h&limit=10")
        assert r_f.status_code == 200
        fb = r_f.json()
        assert fb["no_look_ahead_guarantee"] is True
        assert fb["returned_count"] == 10
        assert fb["rows"][-1]["insufficient_history"] is True  # 80 < 200 for EMA200

        r_r = await client.get("/api/v1/analysis/regime?symbol=BTCUSD&timeframe=1h")
        assert r_r.status_code == 200
        assert r_r.json()["regime"] in {m.value for m in MarketRegime}

        r_ov = await client.get("/api/v1/analysis/overview")
        assert r_ov.status_code == 200
        ov = r_ov.json()
        assert ov["paper_trading_only"] is True
        assert "BTCUSD" in ov["instruments"]
        assert "XAUTUSD" in ov["instruments"]
