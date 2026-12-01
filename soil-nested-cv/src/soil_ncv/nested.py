"""Nested outer-holdout / inner-selection validation pipeline.

For every outer fold:

* inner folds are built only from the outer *training* points;
* for each candidate (feature subset, k) combination, every inner training
  fold gets its own freshly fitted StandardScaler and variance selector, and
  no scaler or feature ranking is reused from an outer or prior fit;
* the inner validation fold scores determine that outer fold's winner;
* afterwards every combination is scored once on the outer held-out points,
  which have never touched inner statistics, selection or k comparisons.

The module also emits an explicit leakage audit proving held-out indices are
absent from every inner fit.
"""

from __future__ import annotations

import hashlib

import numpy as np

from .scoring import score_combination
from .splits import (
    fold_train_test,
    inner_fold_ids,
    make_folds,
    split_fingerprint,
)
from .transform import fit_fold_transform


def combo_key(feature_set: list[str], k: int) -> str:
    return f"k={k}|features={','.join(feature_set)}"


def _rng_state(seed: int, *parts: int) -> int:
    raw = "|".join([str(seed), *[str(part) for part in parts]])
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "little") & 0xFFFFFFFF


def _mean(values: list[float]) -> float:
    return float(np.mean(values)) if values else float("nan")


def _std(values: list[float]) -> float:
    return float(np.std(values, ddof=0)) if values else float("nan")


def run_nested_validation(X: np.ndarray, feature_names: list[str], config: dict) -> dict:
    """Execute the full nested validation and return fold/table/audit data."""
    seed = config["seed"]
    n_points = int(X.shape[0])
    candidate_sets = config["candidate_feature_sets"]
    candidate_ks = config["candidate_ks"]
    outer_fold_count = int(config["outer_folds"])
    inner_fold_count = int(config["inner_folds"])
    max_selected = int(config["max_selected_features"])
    penalty_score = float(config["penalty_score"])

    name_to_index = {name: index for index, name in enumerate(feature_names)}
    outer_fold_ids = make_folds(n_points, outer_fold_count, seed)

    outer_records: list[dict] = []
    inner_records: list[dict] = []
    audit_events: list[dict] = []
    table: dict[str, dict] = {}

    for outer_fold in range(outer_fold_count):
        outer_train, outer_test = fold_train_test(outer_fold_ids, outer_fold)
        fingerprint = split_fingerprint(
            seed, "outer", outer_fold, None, outer_train, outer_test
        )
        outer_records.append(
            {
                "outer_fold": outer_fold,
                "train_indices": [int(index) for index in outer_train],
                "test_indices": [int(index) for index in outer_test],
                "train_size": int(len(outer_train)),
                "test_size": int(len(outer_test)),
                "split_fingerprint": fingerprint,
            }
        )

        local_ids = inner_fold_ids(
            outer_train, inner_fold_count, seed, outer_fold
        )

        # Inner selection: outer test data is never referenced here.
        inner_summary: dict[str, dict] = {}
        for subset_index, feature_set in enumerate(candidate_sets):
            columns = [name_to_index[name] for name in feature_set]
            X_outer_train = X[np.ix_(outer_train, columns)]

            for k in candidate_ks:
                key = combo_key(feature_set, k)
                fold_scores: list[float] = []
                fold_penalized: list[bool] = []
                fold_reasons: list[str] = []

                for inner_fold in range(inner_fold_count):
                    local_train_pos, local_test_pos = fold_train_test(
                        local_ids, inner_fold
                    )
                    inner_train_global = outer_train[local_train_pos]
                    inner_test_global = outer_train[local_test_pos]

                    inner_fingerprint = split_fingerprint(
                        seed,
                        "inner",
                        outer_fold,
                        inner_fold,
                        inner_train_global,
                        inner_test_global,
                    )

                    # Fresh fit per inner fold: no scaler/ranking reuse.
                    transform = fit_fold_transform(
                        X_outer_train[local_train_pos],
                        feature_set,
                        max_selected,
                    )
                    X_inner_train = transform.transform_train(
                        X_outer_train[local_train_pos]
                    )
                    X_inner_validation = transform.transform_validation(
                        X_outer_train[local_test_pos]
                    )
                    random_state = _rng_state(
                        seed, outer_fold, inner_fold, subset_index, k, 17
                    )
                    result = score_combination(
                        X_inner_train,
                        X_inner_validation,
                        k,
                        penalty_score,
                        random_state,
                    )
                    fold_scores.append(result.score)
                    fold_penalized.append(result.penalized)
                    if result.penalized:
                        fold_reasons.extend(result.reasons)

                    inner_records.append(
                        {
                            "outer_fold": outer_fold,
                            "inner_fold": inner_fold,
                            "feature_set": list(feature_set),
                            "k": k,
                            "combo_key": key,
                            "inner_train_indices": [
                                int(index) for index in inner_train_global
                            ],
                            "inner_validation_indices": [
                                int(index) for index in inner_test_global
                            ],
                            "split_fingerprint": inner_fingerprint,
                            "selected_features": list(
                                transform.selector.selected_names
                            ),
                            "variance_ranking": list(
                                transform.selector.ranked_names
                            ),
                            "scaler_means": [
                                round(float(value), 10)
                                for value in transform.scaler.mean_.tolist()
                            ],
                            "scaler_scales": [
                                round(float(value), 10)
                                for value in transform.scaler.scale_.tolist()
                            ],
                            "score": result.score,
                            "penalized": result.penalized,
                            "reasons": list(result.reasons),
                            "validation_cluster_sizes": list(
                                result.validation_cluster_sizes
                            ),
                        }
                    )

                    audit_events.append(
                        {
                            "outer_fold": outer_fold,
                            "inner_fold": inner_fold,
                            "combo_key": key,
                            "held_out_in_inner_train": bool(
                                np.isin(outer_test, inner_train_global).any()
                            ),
                            "held_out_in_inner_validation": bool(
                                np.isin(outer_test, inner_test_global).any()
                            ),
                        }
                    )

                valid_scores = [
                    score
                    for score, penalized in zip(fold_scores, fold_penalized)
                    if not penalized
                ]
                if valid_scores:
                    inner_mean = _mean(valid_scores)
                    inner_std = _std(valid_scores)
                    inner_penalized = False
                else:
                    inner_mean = float(penalty_score)
                    inner_std = 0.0
                    inner_penalized = True
                inner_summary[key] = {
                    "feature_set": list(feature_set),
                    "k": k,
                    "inner_mean": inner_mean,
                    "inner_std": inner_std,
                    "inner_penalized": inner_penalized,
                    "penalty_reasons": sorted(set(fold_reasons)),
                    "fold_scores": fold_scores,
                    "fold_penalized": fold_penalized,
                }

        # Deterministic winner: highest inner mean, then more features, then k.
        winner_key = max(
            inner_summary,
            key=lambda item: (
                inner_summary[item]["inner_mean"],
                len(inner_summary[item]["feature_set"]),
                -inner_summary[item]["k"],
            ),
        )
        winner = inner_summary[winner_key]

        # Outer held-out scoring for every combination.
        for subset_index, feature_set in enumerate(candidate_sets):
            columns = [name_to_index[name] for name in feature_set]
            X_outer_train = X[np.ix_(outer_train, columns)]
            X_outer_test = X[np.ix_(outer_test, columns)]

            for k in candidate_ks:
                key = combo_key(feature_set, k)
                transform = fit_fold_transform(
                    X_outer_train, feature_set, max_selected
                )
                X_train_scaled = transform.transform_train(X_outer_train)
                X_test_scaled = transform.transform_validation(X_outer_test)
                random_state = _rng_state(seed, outer_fold, subset_index, k, 41)
                result = score_combination(
                    X_train_scaled,
                    X_test_scaled,
                    k,
                    penalty_score,
                    random_state,
                )

                entry = table.setdefault(
                    key,
                    {
                        "combo_key": key,
                        "feature_set": list(feature_set),
                        "k": k,
                        "outer_scores": [None] * outer_fold_count,
                        "outer_penalized": [False] * outer_fold_count,
                        "outer_reasons": [[] for _ in range(outer_fold_count)],
                        "outer_fingerprints": [""] * outer_fold_count,
                        "outer_selected_features": [
                            [] for _ in range(outer_fold_count)
                        ],
                        "outer_cluster_sizes": [
                            [] for _ in range(outer_fold_count)
                        ],
                        "won_outer_folds": [],
                    },
                )
                entry["outer_scores"][outer_fold] = result.score
                entry["outer_penalized"][outer_fold] = result.penalized
                entry["outer_reasons"][outer_fold] = list(result.reasons)
                entry["outer_fingerprints"][outer_fold] = fingerprint
                entry["outer_selected_features"][outer_fold] = list(
                    transform.selector.selected_names
                )
                entry["outer_cluster_sizes"][outer_fold] = list(
                    result.validation_cluster_sizes
                )
                if key == winner_key:
                    entry["won_outer_folds"].append(outer_fold)

        outer_records[-1]["inner_winner"] = {
            "combo_key": winner_key,
            "feature_set": winner["feature_set"],
            "k": winner["k"],
            "inner_mean": winner["inner_mean"],
            "inner_std": winner["inner_std"],
            "inner_penalized": winner["inner_penalized"],
            "penalty_reasons": winner["penalty_reasons"],
        }

    leakage_audit = {
        "any_held_out_in_inner_train": any(
            event["held_out_in_inner_train"] for event in audit_events
        ),
        "any_held_out_in_inner_validation": any(
            event["held_out_in_inner_validation"] for event in audit_events
        ),
        "events_checked": len(audit_events),
        "events": audit_events,
    }

    # Aggregate per-combination outer statistics.
    for entry in table.values():
        scores = [float(score) for score in entry["outer_scores"]]
        entry["outer_mean"] = _mean(scores)
        entry["outer_std"] = _std(scores)
        entry["outer_min"] = float(np.min(scores))
        entry["outer_max"] = float(np.max(scores))
        entry["fold_wins"] = len(entry["won_outer_folds"])

    return {
        "outer_fold_ids": [int(value) for value in outer_fold_ids.tolist()],
        "outer_folds": outer_records,
        "inner_records": inner_records,
        "combo_table": list(table.values()),
        "leakage_audit": leakage_audit,
    }
