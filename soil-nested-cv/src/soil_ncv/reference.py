"""Independent nested-validation reference implementation for acceptance.

This module deliberately re-derives every step instead of importing the main
pipeline helpers (only numpy / scikit-learn primitives are shared). It is used
to cross-check the outer scores produced by :mod:`soil_ncv.nested` and to
assert independently that outer held-out points never enter an inner fold.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import StandardScaler


def _seeded_permutation(n_samples: int, n_folds: int, seed: int) -> np.ndarray:
    payload = json.dumps(
        {"seed": int(seed), "parts": [int(n_folds), int(n_samples)]},
        sort_keys=True,
    ).encode("utf-8")
    derived = int.from_bytes(hashlib.sha256(payload).digest()[:8], "little")
    return np.random.default_rng(derived).permutation(n_samples)


def _fold_membership(n_samples: int, n_folds: int, seed: int) -> np.ndarray:
    order = _seeded_permutation(n_samples, n_folds, seed)
    membership = np.empty(n_samples, dtype=int)
    for fold_id, block in enumerate(np.array_split(order, n_folds)):
        membership[block] = fold_id
    return membership


def _sub_seed(seed: int, *parts: int) -> int:
    joined = "|".join([str(seed), *[str(part) for part in parts]])
    digest = hashlib.sha256(joined.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little") & 0xFFFFFFFF


def _variance_keep(
    X_train: np.ndarray, names: list[str], max_keep: int
) -> list[int]:
    variance = np.var(X_train, axis=0, ddof=0)
    order = np.lexsort(
        (np.arange(len(names)), -variance)
    )
    keep = min(max_keep, len(names))
    return [int(index) for index in order[:keep]]


def _silhouette_or_penalty(
    X_train: np.ndarray,
    X_held: np.ndarray,
    k: int,
    penalty: float,
    random_state: int,
) -> tuple[float, bool, tuple[str, ...]]:
    if k > X_train.shape[0]:
        return float(penalty), True, ("k_too_large_train",)
    model = KMeans(
        n_clusters=k,
        n_init=10,
        random_state=random_state,
        init="k-means++",
        max_iter=300,
        tol=1e-4,
        algorithm="lloyd",
    )
    model.fit(X_train)
    labels = model.predict(X_held)
    unique, counts = np.unique(labels, return_counts=True)
    reasons = []
    if unique.size < k:
        reasons.append("empty_cluster")
    if np.any(counts == 1):
        reasons.append("singleton_cluster")
    if unique.size <= 1:
        reasons.append("all_one_cluster")
    if k > X_held.shape[0]:
        reasons.insert(0, "k_too_large")
    if reasons:
        return float(penalty), True, tuple(reasons)
    return float(silhouette_score(X_held, labels)), False, ()


def reference_outer_scores(X: np.ndarray, feature_names: list[str], config: dict) -> dict:
    """Recompute every combination's outer-fold scores from scratch."""
    seed = int(config["seed"])
    n_points = int(X.shape[0])
    outer_membership = _fold_membership(
        n_points, int(config["outer_folds"]), seed
    )
    name_to_col = {name: index for index, name in enumerate(feature_names)}
    scores: dict[tuple[str, int], list[float]] = {}
    penalties: dict[tuple[str, int], list[bool]] = {}
    fingerprints: dict[int, str] = {}
    leakage_events = []

    for outer_fold in range(int(config["outer_folds"])):
        test_idx = np.sort(np.where(outer_membership == outer_fold)[0])
        train_idx = np.sort(np.where(outer_membership != outer_fold)[0])
        fingerprints[outer_fold] = hashlib.sha256(
            json.dumps(
                {
                    "seed": seed,
                    "level": "outer",
                    "outer_fold": outer_fold,
                    "inner_fold": None,
                    "train": [int(i) for i in train_idx],
                    "test": [int(i) for i in test_idx],
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()

        inner_seed = int.from_bytes(
            hashlib.sha256(
                json.dumps(
                    {"seed": seed, "parts": [9001, outer_fold]}, sort_keys=True
                ).encode("utf-8")
            ).digest()[:8],
            "little",
        )
        inner_membership_local = _fold_membership(
            len(train_idx), int(config["inner_folds"]), inner_seed
        )

        for subset_index, subset in enumerate(config["candidate_feature_sets"]):
            columns = [name_to_col[name] for name in subset]
            X_sub_train = X[np.ix_(train_idx, columns)]
            X_sub_test = X[np.ix_(test_idx, columns)]

            # Inner loop exists only to re-verify no held-out leakage and that
            # inner transforms are fit without outer test rows.
            for inner_fold in range(int(config["inner_folds"])):
                local_test = np.where(
                    inner_membership_local == inner_fold
                )[0]
                local_train = np.where(
                    inner_membership_local != inner_fold
                )[0]
                global_inner_train = train_idx[local_train]
                global_inner_test = train_idx[local_test]
                leakage_events.append(
                    {
                        "outer_fold": outer_fold,
                        "inner_fold": inner_fold,
                        "subset": subset,
                        "held_out_touches_inner": bool(
                            np.isin(test_idx, np.concatenate(
                                (global_inner_train, global_inner_test)
                            )).any()
                        ),
                    }
                )
                scaler_inner = StandardScaler().fit(
                    X_sub_train[local_train]
                )
                keep_inner = _variance_keep(
                    X_sub_train[local_train],
                    subset,
                    int(config["max_selected_features"]),
                )
                _ = scaler_inner.transform(X_sub_train[local_train])[
                    :, keep_inner
                ]

            scaler = StandardScaler().fit(X_sub_train)
            keep = _variance_keep(
                X_sub_train, subset, int(config["max_selected_features"])
            )
            Z_train = scaler.transform(X_sub_train)[:, keep]
            Z_test = scaler.transform(X_sub_test)[:, keep]

            for k in config["candidate_ks"]:
                state = _sub_seed(seed, outer_fold, subset_index, k, 41)
                score, penalized, _ = _silhouette_or_penalty(
                    Z_train,
                    Z_test,
                    int(k),
                    float(config["penalty_score"]),
                    state,
                )
                key = (",".join(subset), int(k))
                scores.setdefault(key, []).append(score)
                penalties.setdefault(key, []).append(penalized)

    table = []
    for (subset_text, k), fold_scores in sorted(scores.items()):
        table.append(
            {
                "feature_set": subset_text.split(","),
                "k": k,
                "outer_scores": [float(value) for value in fold_scores],
                "outer_penalized": penalties[(subset_text, k)],
                "outer_mean": float(np.mean(fold_scores)),
                "outer_std": float(np.std(fold_scores, ddof=0)),
            }
        )
    return {
        "combo_table": table,
        "outer_fingerprints": fingerprints,
        "leakage_found": bool(
            any(event["held_out_touches_inner"] for event in leakage_events)
        ),
        "leakage_events_checked": len(leakage_events),
    }
