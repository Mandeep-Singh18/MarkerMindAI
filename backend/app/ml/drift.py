from __future__ import annotations

from typing import Any

import numpy as np
from scipy.stats import ks_2samp

from app.ml.models import multiclass_brier_score


def population_stability_index(
    reference: np.ndarray,
    recent: np.ndarray,
    *,
    bins: int = 10,
    epsilon: float = 1e-6,
) -> float:
    reference = np.asarray(reference, dtype=float)
    recent = np.asarray(recent, dtype=float)
    reference = reference[np.isfinite(reference)]
    recent = recent[np.isfinite(recent)]
    if len(reference) < 2 or len(recent) < 2:
        return 0.0
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)))
    if len(edges) < 3:
        return 0.0
    edges[0], edges[-1] = -np.inf, np.inf
    expected = np.histogram(reference, bins=edges)[0].astype(float)
    actual = np.histogram(recent, bins=edges)[0].astype(float)
    expected = np.maximum(expected / expected.sum(), epsilon)
    actual = np.maximum(actual / actual.sum(), epsilon)
    return float(np.sum((actual - expected) * np.log(actual / expected)))


def detect_feature_drift(
    training: dict[str, list[float] | np.ndarray],
    recent: dict[str, list[float] | np.ndarray],
    *,
    psi_threshold: float = 0.2,
    ks_pvalue_threshold: float = 0.01,
) -> dict[str, Any]:
    metrics: dict[str, dict[str, float | bool]] = {}
    for name in sorted(set(training) & set(recent)):
        base = np.asarray(training[name], dtype=float)
        live = np.asarray(recent[name], dtype=float)
        base, live = base[np.isfinite(base)], live[np.isfinite(live)]
        if len(base) < 2 or len(live) < 2:
            continue
        psi = population_stability_index(base, live)
        ks = ks_2samp(base, live)
        metrics[name] = {
            "psi": psi,
            "ks_statistic": float(ks.statistic),
            "ks_pvalue": float(ks.pvalue),
            "drifted": psi >= psi_threshold or ks.pvalue < ks_pvalue_threshold,
        }
    return {
        "status": "DRIFT_WARNING" if any(item["drifted"] for item in metrics.values()) else "OK",
        "features": metrics,
        "thresholds": {"psi": psi_threshold, "ks_pvalue": ks_pvalue_threshold},
    }


def detect_brier_drift(
    outcomes: list[int],
    probabilities: list[list[float]],
    classes: list[int],
    baseline_brier: float,
    *,
    minimum_samples: int = 30,
    tolerance: float = 0.1,
) -> dict[str, Any]:
    if len(outcomes) < minimum_samples:
        return {
            "status": "INSUFFICIENT_SAMPLE",
            "sample_count": len(outcomes),
            "minimum_samples": minimum_samples,
            "brier_score": None,
            "baseline_brier_score": baseline_brier,
        }
    score = multiclass_brier_score(np.asarray(outcomes), np.asarray(probabilities), np.asarray(classes))
    drifted = score > baseline_brier + tolerance
    return {
        "status": "DRIFT_WARNING" if drifted else "OK",
        "sample_count": len(outcomes),
        "brier_score": score,
        "baseline_brier_score": baseline_brier,
        "tolerance": tolerance,
    }
