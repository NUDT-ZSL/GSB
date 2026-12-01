"""Direct full-sample selection without an outer holdout.

This reproduces the original field workflow: one StandardScaler and one
variance selector are fit on *all* points, every candidate (subset, k) is
scored in-sample on those same points, and the best-looking internal score is
declared the winner. No sample is ever held out before selection.
"""

from __future__ import annotations

import hashlib

import numpy as np
from sklearn.metrics import silhouette_score

from .nested import combo_key
from .scoring import fit_kmeans
from .transform import fit_fold_transform


def _rng_state(seed: int, *parts: int) -> int:
    raw = "|".join([str(seed), *[str(part) for part in parts]])
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little") & 0xFFFFFFFF


def run_direct_selection(
    X: np.ndarray, feature_names: list[str], config: dict
) -> dict:
    seed = config["seed"]
    candidate_sets = config["candidate_feature_sets"]
    candidate_ks = config["candidate_ks"]
    max_selected = int(config["max_selected_features"])
    penalty_score = float(config["penalty_score"])
    n_points = int(X.shape[0])

    name_to_index = {name: index for index, name in enumerate(feature_names)}
    results = []

    for subset_index, feature_set in enumerate(candidate_sets):
        columns = [name_to_index[name] for name in feature_set]
        X_subset = X[:, columns]
        transform = fit_fold_transform(X_subset, feature_set, max_selected)
        X_scaled = transform.transform_train(X_subset)

        for k in candidate_ks:
            key = combo_key(feature_set, k)
            record = {
                "combo_key": key,
                "feature_set": list(feature_set),
                "k": k,
                "selected_features": list(transform.selector.selected_names),
                "variance_ranking": list(transform.selector.ranked_names),
                "scaler_means": [
                    round(float(value), 10)
                    for value in transform.scaler.mean_.tolist()
                ],
                "scaler_scales": [
                    round(float(value), 10)
                    for value in transform.scaler.scale_.tolist()
                ],
            }
            if k > n_points:
                record.update(
                    {
                        "internal_score": float(penalty_score),
                        "penalized": True,
                        "reasons": ["k_too_large_train"],
                        "cluster_sizes": [],
                    }
                )
                results.append(record)
                continue

            random_state = _rng_state(seed, 7001, subset_index, k)
            fit = fit_kmeans(X_scaled, k, random_state)
            unique, counts = np.unique(fit.labels, return_counts=True)
            reasons = []
            if unique.size < k:
                reasons.append("empty_cluster")
            if np.any(counts == 1):
                reasons.append("singleton_cluster")
            if unique.size <= 1:
                reasons.append("all_one_cluster")

            if reasons:
                record.update(
                    {
                        "internal_score": float(penalty_score),
                        "penalized": True,
                        "reasons": reasons,
                        "cluster_sizes": [
                            int(value) for value in counts.tolist()
                        ],
                    }
                )
            else:
                score = float(
                    silhouette_score(X_scaled, fit.labels, metric="euclidean")
                )
                record.update(
                    {
                        "internal_score": score,
                        "penalized": False,
                        "reasons": [],
                        "cluster_sizes": [
                            int(value) for value in counts.tolist()
                        ],
                    }
                )
            results.append(record)

    winner = max(
        results,
        key=lambda item: (
            item["internal_score"],
            len(item["feature_set"]),
            -item["k"],
        ),
    )
    ranked = sorted(
        results,
        key=lambda item: (
            -item["internal_score"],
            -len(item["feature_set"]),
            item["k"],
        ),
    )
    return {
        "records": ranked,
        "winner": {
            "combo_key": winner["combo_key"],
            "feature_set": winner["feature_set"],
            "k": winner["k"],
            "internal_score": winner["internal_score"],
            "selected_features": winner["selected_features"],
            "penalized": winner["penalized"],
            "reasons": winner["reasons"],
        },
    }
