from __future__ import annotations

from collections.abc import Sequence

from app.ml.validation import PurgedWalkForwardFold, purged_walk_forward_splits


SCALPING_ML_NAMESPACE = "scalping_experimental_1m"
CORE_ML_REGISTRY = "model_registry"


def purged_scalping_folds(
    n_samples: int,
    *,
    horizon_bars: int,
    label_end_indices: Sequence[int] | None = None,
    n_splits: int = 3,
) -> list[PurgedWalkForwardFold]:
    """Use Phase 10's purged chronological CV without granting access to its registry."""
    return list(
        purged_walk_forward_splits(
            n_samples,
            n_splits=n_splits,
            max_horizon_bars=horizon_bars,
            label_end_indices=label_end_indices,
        )
    )


def promote_scalping_model_to_core() -> None:
    raise PermissionError(
        f"1m scalping models are quarantined in {SCALPING_ML_NAMESPACE}; "
        f"promotion into {CORE_ML_REGISTRY} is permanently blocked."
    )
