from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import httpx
import numpy as np
import pandas as pd

from app.analysis.features import compute_features
from app.ml.champion_challenger import evaluate_promotion
from app.ml.drift import detect_brier_drift, detect_feature_drift
from app.ml.labeling import label_triple_barrier
from app.ml.models import fit_calibrated_model, multiclass_brier_score
from app.ml.validation import purged_walk_forward_splits
from app.services.risk_backtest_service import default_fallback_spec


def _candles(bar_count: int = 8) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "timestamp_utc": pd.Timestamp("2026-01-01", tz="UTC") + pd.Timedelta(hours=i),
                "open": 100.0,
                "high": 100.5,
                "low": 99.5,
                "close": 100.0,
                "volume": 10.0,
            }
            for i in range(bar_count)
        ]
    )


def _features(count: int) -> pd.DataFrame:
    return pd.DataFrame(
        {"atr_14": np.ones(count), "ema_20": np.full(count, 101.0), "ema_50": np.full(count, 100.0)}
    )


def test_triple_barrier_tp_sl_timeout_and_same_bar_sl_first() -> None:
    candles = _candles()
    side = pd.Series(["LONG"] * len(candles))
    tp_bars = candles.copy()
    tp_bars.loc[1, ["high", "low"]] = [102.5, 99.5]
    tp = label_triple_barrier(tp_bars, _features(len(candles)), symbol="BTCUSD", timeframe="1h", horizon_bars=3, side=side)
    assert tp.loc[0, "label"] == 1
    assert tp.loc[0, "barrier_hit"] == "tp"
    assert tp.loc[0, "exit_bar"] == 1

    sl_bars = candles.copy()
    sl_bars.loc[1, ["high", "low"]] = [100.5, 98.5]
    sl = label_triple_barrier(sl_bars, _features(len(candles)), symbol="BTCUSD", timeframe="1h", horizon_bars=3, side=side)
    assert sl.loc[0, "label"] == -1
    assert sl.loc[0, "barrier_hit"] == "sl"

    timeout = label_triple_barrier(
        candles, _features(len(candles)), symbol="BTCUSD", timeframe="1h", horizon_bars=3, side=side
    )
    assert timeout.loc[0, "label"] == 0
    assert timeout.loc[0, "barrier_hit"] == "timeout"
    assert timeout.loc[0, "exit_bar"] == 3

    same_bar = candles.copy()
    same_bar.loc[1, ["high", "low"]] = [103.0, 98.0]
    conservative = label_triple_barrier(
        same_bar, _features(len(candles)), symbol="BTCUSD", timeframe="1h", horizon_bars=3, side=side
    )
    assert conservative.loc[0, "barrier_hit"] == "sl"


def test_triple_barrier_net_r_includes_phase7_fees_gst_fx_and_slippage() -> None:
    candles = _candles()
    candles.loc[1, ["high", "low"]] = [102.5, 99.0]
    side = pd.Series(["LONG"] * len(candles))
    spec = default_fallback_spec("BTCUSD")
    free_spec = replace(spec, taker_fee_rate=spec.taker_fee_rate * 0, contract_value=spec.contract_value * 1000)
    features = _features(len(candles))
    gross = label_triple_barrier(
        candles, features, symbol="BTCUSD", timeframe="1h", horizon_bars=3, side=side,
        spec=free_spec, gst_rate=0, usd_to_inr=85, slippage_bps=0, funding_rate_per_interval=0,
    )
    charged = label_triple_barrier(
        candles, features, symbol="BTCUSD", timeframe="1h", horizon_bars=3, side=side,
        spec=spec, gst_rate=0.18, usd_to_inr=85, slippage_bps=2, funding_rate_per_interval=0,
    )
    assert charged.loc[0, "net_r_multiple"] < gross.loc[0, "net_r_multiple"]


def test_purged_walk_forward_folds_enforce_embargo_and_nonoverlapping_label_horizons() -> None:
    horizon = 12
    ends = np.arange(600) + horizon
    folds = list(
        purged_walk_forward_splits(
            600, n_splits=3, max_horizon_bars=horizon, label_end_indices=ends
        )
    )
    assert len(folds) == 3
    for fold in folds:
        assert fold.embargo_gap == horizon
        assert fold.validation_start - int(fold.train_indices[-1]) - 1 >= horizon
        assert fold.test_start - int(fold.validation_indices[-1]) - 1 >= horizon
        assert ends[fold.train_indices].max() < fold.validation_indices.min()
        assert ends[fold.validation_indices].max() < fold.test_indices.min()
    for left, right in zip(folds, folds[1:]):
        assert right.test_indices.min() - left.test_indices.max() - 1 >= horizon


def test_features_are_causal_and_scaler_is_fitted_only_on_train_fold() -> None:
    count = 260
    closes = 100 + np.sin(np.arange(count) / 5) + np.arange(count) * 0.02
    candles = pd.DataFrame(
        {
            "timestamp_utc": pd.date_range("2025-01-01", periods=count, freq="h", tz="UTC"),
            "open": closes,
            "high": closes + 1,
            "low": closes - 1,
            "close": closes,
            "volume": np.arange(count) + 10,
        }
    )
    changed_future = candles.copy()
    changed_future.loc[220:, ["open", "high", "low", "close", "volume"]] *= 7
    original_features = compute_features(candles)
    changed_features = compute_features(changed_future)
    pd.testing.assert_frame_equal(
        original_features.loc[:219, ["ema_20", "rsi_14", "atr_14", "vwap_utc"]],
        changed_features.loc[:219, ["ema_20", "rsi_14", "atr_14", "vwap_utc"]],
    )

    rng = np.random.default_rng(42)
    train = pd.DataFrame(rng.normal(size=(90, 3)), columns=["a", "b", "c"])
    validation = pd.DataFrame(rng.normal(100, 1, size=(45, 3)), columns=train.columns)
    labels = pd.Series(np.tile([-1, 0, 1], 30))
    val_labels = pd.Series(np.tile([-1, 0, 1], 15))
    calibrated = fit_calibrated_model("logistic_regression", train, labels, validation, val_labels)
    fitted = calibrated.calibrated_classifiers_[0].estimator
    scaler = fitted.estimator.named_steps["scaler"]
    np.testing.assert_allclose(scaler.mean_, train.mean().to_numpy(), atol=1e-10)


def test_sigmoid_calibration_and_multiclass_brier_score() -> None:
    assert multiclass_brier_score(
        np.asarray([-1, 0, 1]), np.eye(3), np.asarray([-1, 0, 1])
    ) == 0.0
    train = pd.DataFrame({"x": np.linspace(-2, 2, 90)})
    y = pd.Series(np.where(train["x"] < -0.5, -1, np.where(train["x"] > 0.5, 1, 0)))
    validation = pd.DataFrame({"x": np.linspace(-1.9, 1.9, 45)})
    val_y = pd.Series(np.where(validation["x"] < -0.5, -1, np.where(validation["x"] > 0.5, 1, 0)))
    model = fit_calibrated_model("logistic_regression", train, y, validation, val_y)
    probabilities = model.predict_proba(validation)
    assert np.allclose(probabilities.sum(axis=1), 1.0)
    assert 0.0 <= multiclass_brier_score(val_y, probabilities, model.classes_) <= 2.0


def test_champion_challenger_gate_blocks_small_or_worse_candidate_and_promotes_valid() -> None:
    champion = {
        "brier_score": 0.4,
        "max_drawdown_pct": 12.0,
    }
    under_sampled = evaluate_promotion(
        {"trade_count": 99, "expectancy_r": 1.0, "profit_factor": 2.0}, champion
    )
    assert under_sampled["verdict"] == "HOLD_INSUFFICIENT_SAMPLE"

    worse = {
        "out_of_sample_validated": True,
        "trade_count": 120,
        "brier_score": 0.5,
        "expectancy_r": 0.2,
        "profit_factor": 1.2,
        "max_drawdown_pct": 15.0,
    }
    rejected = evaluate_promotion(worse, champion)
    assert rejected["verdict"] == "REJECT"
    assert {item["check"] for item in rejected["reasons"] if not item["passed"]} == {
        "brier_not_worse",
        "drawdown_not_worse",
    }

    valid = {**worse, "brier_score": 0.35, "max_drawdown_pct": 12.5}
    promoted = evaluate_promotion(valid, champion)
    assert promoted["verdict"] == "PROMOTE"


def test_feature_drift_detector_catches_synthetic_distribution_shift() -> None:
    rng = np.random.default_rng(1)
    result = detect_feature_drift(
        {"rsi_14": rng.normal(50, 5, 500)},
        {"rsi_14": rng.normal(75, 4, 500)},
    )
    assert result["status"] == "DRIFT_WARNING"
    assert result["features"]["rsi_14"]["drifted"] is True


def test_rolling_brier_detector_flags_calibration_degradation() -> None:
    outcomes = [1] * 40
    probabilities = [[0.8, 0.1, 0.1] for _ in outcomes]
    result = detect_brier_drift(outcomes, probabilities, [-1, 0, 1], baseline_brier=0.1)
    assert result["status"] == "DRIFT_WARNING"
    assert result["sample_count"] == 40


async def test_ml_api_endpoints_are_read_only_or_controlled(test_app) -> None:
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        models = await client.get("/api/v1/ml/models")
        assert models.status_code == 200 and models.json()["models"] == []

        predictions = await client.get("/api/v1/ml/predictions")
        assert predictions.status_code == 200 and predictions.json()["count"] == 0

        registry = test_app.state.ml_service.registry
        model_id = registry.register(
            model_name="test_model",
            symbol="BTCUSD",
            timeframe="1h",
            model={"weights": [0.1]},
            metadata={"feature_list": [], "metrics": {}},
        )
        timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
        registry.record_prediction(
            model_id=model_id,
            model_version="test-version",
            symbol="BTCUSD",
            timeframe="1h",
            timestamp_utc=timestamp,
            probabilities={"-1": 0.2, "0": 0.3, "1": 0.5},
            predicted_label=1,
            feature_hash="0" * 64,
        )
        unresolved = (await client.get("/api/v1/ml/predictions")).json()["predictions"][0]
        assert unresolved["outcome_label"] is None
        registry.resolve_prediction(model_id, "BTCUSD", "1h", timestamp, 1)
        resolved = (await client.get("/api/v1/ml/predictions")).json()["predictions"][0]
        assert resolved["outcome_label"] == 1

        drift = await client.get("/api/v1/ml/drift")
        assert drift.status_code == 200 and drift.json()["status"] == "OK"

        missing_train_data = await client.post(
            "/api/v1/ml/train", json={"symbol": "BTCUSD", "timeframe": "1h"}
        )
        assert missing_train_data.status_code == 404

        quarantined_m1 = await client.post(
            "/api/v1/ml/train", json={"symbol": "BTCUSD", "timeframe": "1m"}
        )
        assert quarantined_m1.status_code == 400

        unknown_model = await client.post("/api/v1/ml/promote/not-registered")
        assert unknown_model.status_code == 404
