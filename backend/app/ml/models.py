from __future__ import annotations

import inspect
from typing import Any

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


FEATURE_COLUMNS = [
    "ema_20", "ema_50", "ema_200", "sma_20", "rsi_14", "macd", "macd_signal",
    "macd_hist", "adx_14", "plus_di_14", "minus_di_14", "roc_10", "atr_14",
    "atr_pct", "bb_upper", "bb_middle", "bb_lower", "bb_width_pct",
    "vol_percentile", "return_to_atr_ratio", "vwap_utc", "rvol_20",
    "swing_high_confirmed", "swing_low_confirmed",
]


def build_estimator(model_name: str, *, random_state: int = 42) -> Any:
    """Build one of the intentionally small Phase 10 estimators."""
    name = model_name.lower().replace(" ", "_")
    if name in ("logistic_regression", "logistic"):
        classifier = LogisticRegression(max_iter=1000, class_weight="balanced", random_state=random_state)
        return Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                ("scaler", StandardScaler()),
                ("classifier", classifier),
            ]
        )
    if name in ("random_forest", "randomforest"):
        return Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                (
                    "classifier",
                    RandomForestClassifier(
                        n_estimators=200,
                        max_depth=8,
                        min_samples_leaf=5,
                        class_weight="balanced_subsample",
                        random_state=random_state,
                        n_jobs=1,
                    ),
                ),
            ]
        )
    if name == "lightgbm":
        from lightgbm import LGBMClassifier

        return Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median")),
                (
                    "classifier",
                    LGBMClassifier(
                        n_estimators=150,
                        max_depth=5,
                        num_leaves=15,
                        learning_rate=0.05,
                        class_weight="balanced",
                        random_state=random_state,
                        n_jobs=1,
                        verbosity=-1,
                    ),
                ),
            ]
        )
    raise ValueError(f"Unsupported model: {model_name}")


def fit_calibrated_model(
    model_name: str,
    x_train: pd.DataFrame,
    y_train: pd.Series,
    x_validation: pd.DataFrame,
    y_validation: pd.Series,
    *,
    calibration_method: str = "sigmoid",
    random_state: int = 42,
) -> Any:
    """Fit preprocessing/model on train only and calibrate on validation only."""
    if calibration_method not in ("sigmoid", "isotonic"):
        raise ValueError("calibration_method must be sigmoid or isotonic.")
    if x_train.empty or x_validation.empty:
        raise ValueError("Training and validation data must not be empty.")
    base = build_estimator(model_name, random_state=random_state)
    base.fit(x_train, y_train)
    try:
        from sklearn.frozen import FrozenEstimator

        calibrated = CalibratedClassifierCV(
            estimator=FrozenEstimator(base),
            method=calibration_method,
        )
    except ImportError:
        kwargs: dict[str, Any] = {"method": calibration_method, "cv": "prefit"}
        parameter = (
            "estimator"
            if "estimator" in inspect.signature(CalibratedClassifierCV).parameters
            else "base_estimator"
        )
        kwargs[parameter] = base
        calibrated = CalibratedClassifierCV(**kwargs)
    calibrated.fit(x_validation, y_validation)
    return calibrated


def multiclass_brier_score(y_true: pd.Series | np.ndarray, probabilities: np.ndarray, classes: np.ndarray) -> float:
    """Multiclass Brier score; lower is better."""
    truth = np.asarray(y_true)
    probs = np.asarray(probabilities, dtype=float)
    if probs.shape != (len(truth), len(classes)):
        raise ValueError("Probability matrix shape does not match labels and classes.")
    encoded = np.column_stack([truth == cls for cls in classes]).astype(float)
    return float(np.mean(np.sum((probs - encoded) ** 2, axis=1)))


def feature_importance(model: Any, feature_names: list[str]) -> dict[str, float]:
    """Return normalized impurity/absolute-coefficient importance for the fitted artifact."""
    estimator = model.calibrated_classifiers_[0].estimator if hasattr(model, "calibrated_classifiers_") else model
    estimator = getattr(estimator, "estimator", estimator)
    classifier = estimator.named_steps.get("classifier") if hasattr(estimator, "named_steps") else estimator
    if hasattr(classifier, "feature_importances_"):
        values = np.asarray(classifier.feature_importances_, dtype=float)
    elif hasattr(classifier, "coef_"):
        values = np.mean(np.abs(np.asarray(classifier.coef_, dtype=float)), axis=0)
    else:
        return {}
    total = float(values.sum())
    if total > 0:
        values = values / total
    return dict(sorted(zip(feature_names, values.tolist()), key=lambda pair: pair[1], reverse=True))
