"""Deterministic outer and inner fold construction at sampling-point level.

Fold membership comes exclusively from a seeded permutation, never from
feature values, so every candidate combination inside one outer fold sees the
exact same train/test sample sets. Each fold additionally carries a SHA-256
fingerprint of its sorted index sets for cross-checking in the report.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np


def _derive_seed(seed: int, *parts: int) -> int:
    payload = json.dumps(
        {"seed": int(seed), "parts": [int(part) for part in parts]},
        sort_keys=True,
    ).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "little")


def make_folds(n_samples: int, n_folds: int, seed: int) -> np.ndarray:
    """Return a length-n_samples array of fold ids (0..n_folds-1).

    A seeded permutation distributes points as evenly as possible; contiguous
    chunks of the permuted indices form the held-out fold.
    """
    if n_folds < 2:
        raise ValueError("n_folds must be >= 2")
    if n_folds > n_samples:
        raise ValueError("n_folds cannot exceed n_samples")
    rng = np.random.default_rng(_derive_seed(seed, n_folds, n_samples))
    permutation = rng.permutation(n_samples)
    fold_ids = np.empty(n_samples, dtype=int)
    folds = np.array_split(permutation, n_folds)
    for fold_id, indices in enumerate(folds):
        fold_ids[indices] = fold_id
    return fold_ids


def fold_train_test(fold_ids: np.ndarray, held_out_fold: int) -> tuple[
    np.ndarray, np.ndarray
]:
    """Return sorted train and held-out indices for one outer/inner fold."""
    test = np.sort(np.where(fold_ids == held_out_fold)[0])
    train = np.sort(np.where(fold_ids != held_out_fold)[0])
    return train, test


def split_fingerprint(
    seed: int,
    fold_level: str,
    outer_fold: int,
    inner_fold: int | None,
    train_indices: np.ndarray,
    test_indices: np.ndarray,
) -> str:
    """Hash the sorted train/test index sets into a checkable fingerprint."""
    payload = {
        "seed": int(seed),
        "level": fold_level,
        "outer_fold": int(outer_fold),
        "inner_fold": None if inner_fold is None else int(inner_fold),
        "train": [int(index) for index in train_indices],
        "test": [int(index) for index in test_indices],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def outer_point_assignments(
    point_ids: list[str], fold_ids: np.ndarray
) -> list[dict]:
    """Record, per sampling point, its held-out fold and training folds."""
    assignments = []
    fold_id_array = np.asarray(fold_ids)
    n_folds = int(fold_id_array.max() + 1)
    for index, point_id in enumerate(point_ids):
        held_out = int(fold_id_array[index])
        training_folds = [fold for fold in range(n_folds) if fold != held_out]
        assignments.append(
            {
                "point_id": point_id,
                "point_index": index,
                "held_out_fold": held_out,
                "training_folds": training_folds,
            }
        )
    return assignments


def inner_fold_ids(
    outer_train_indices: np.ndarray,
    n_inner_folds: int,
    seed: int,
    outer_fold: int,
) -> np.ndarray:
    """Build inner fold ids expressed over the *outer training* index array.

    The returned array aligns positionally with ``outer_train_indices``; the
    held-out outer samples never enter this construction.
    """
    local_ids = make_folds(
        n_samples=len(outer_train_indices),
        n_folds=n_inner_folds,
        seed=_derive_seed(seed, 9001, outer_fold),
    )
    return local_ids
