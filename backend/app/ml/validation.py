from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, Sequence

import numpy as np


@dataclass(frozen=True)
class PurgedWalkForwardFold:
    train_indices: np.ndarray
    validation_indices: np.ndarray
    test_indices: np.ndarray
    validation_start: int
    test_start: int
    embargo_gap: int


def purged_walk_forward_splits(
    n_samples: int,
    *,
    n_splits: int = 3,
    max_horizon_bars: int,
    label_end_indices: Sequence[int] | None = None,
) -> Iterator[PurgedWalkForwardFold]:
    """Yield expanding chronological train/validation/test folds with purging and embargo."""
    if n_samples <= 0 or n_splits < 1 or max_horizon_bars < 1:
        raise ValueError("n_samples, n_splits, and max_horizon_bars must be positive.")
    if label_end_indices is not None and len(label_end_indices) != n_samples:
        raise ValueError("label_end_indices must match n_samples.")
    segment = n_samples // (n_splits + 2)
    if segment <= max_horizon_bars:
        raise ValueError("Insufficient samples for requested folds and embargo horizon.")

    ends = np.asarray(label_end_indices, dtype=int) if label_end_indices is not None else (
        np.arange(n_samples, dtype=int) + max_horizon_bars
    )
    for fold_idx in range(n_splits):
        test_start = n_samples - (n_splits - fold_idx) * segment
        test_stop = n_samples if fold_idx == n_splits - 1 else test_start + segment - max_horizon_bars
        validation_start = test_start - segment - max_horizon_bars
        validation_stop = test_start - max_horizon_bars
        train_stop = validation_start - max_horizon_bars
        if train_stop <= 0 or validation_start < 0:
            continue

        train = np.arange(0, train_stop)
        train = train[ends[train] < validation_start]
        validation = np.arange(validation_start, validation_stop)
        validation = validation[ends[validation] < test_start]
        test = np.arange(test_start, test_stop)
        if len(train) and len(validation) and len(test):
            yield PurgedWalkForwardFold(
                train_indices=train,
                validation_indices=validation,
                test_indices=test,
                validation_start=validation_start,
                test_start=test_start,
                embargo_gap=max_horizon_bars,
            )
