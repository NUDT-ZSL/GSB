from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from sklearn.model_selection import StratifiedGroupKFold


def grouped_stratified_holdout(
    frame: pd.DataFrame,
    group_column: str,
    action_column: str,
    quality_column: str,
    test_size: float,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    if not 0.05 <= test_size <= 0.5:
        raise ValueError("test_size 必须在 [0.05, 0.5] 范围内")
    n_groups = int(frame[group_column].nunique())
    if n_groups < 2:
        raise ValueError("至少需要 2 名运动员才能做分组留出")

    approximate_splits = max(2, int(round(1.0 / test_size)))
    candidate_splits = sorted(
        {
            max(2, approximate_splits - 1),
            approximate_splits,
            approximate_splits + 1,
        }
    )
    target_test_n = test_size * len(frame)
    strata = (
        frame[action_column].astype(str)
        + "|"
        + frame[quality_column].astype(str)
    )
    actions = frame[action_column].astype(str).to_numpy()
    qualities = frame[quality_column].astype(str).to_numpy()
    best: tuple[float, np.ndarray, np.ndarray, dict[str, Any]] | None = None

    for n_splits in candidate_splits:
        if n_splits > n_groups:
            continue
        splitter = StratifiedGroupKFold(
            n_splits=n_splits,
            shuffle=True,
            random_state=seed,
        )
        try:
            splits = list(
                splitter.split(
                    np.zeros(len(frame)),
                    strata.to_numpy(),
                    groups=frame[group_column].to_numpy(),
                )
            )
        except ValueError:
            continue
        for fold_index, (train_idx, test_idx) in enumerate(splits):
            if len(test_idx) == 0 or len(train_idx) == 0:
                continue
            coverage_penalty = 0.0
            for labels in (actions, qualities):
                train_classes = set(labels[train_idx].tolist())
                test_classes = set(labels[test_idx].tolist())
                coverage_penalty += 0.25 * len(set(labels.tolist()) - test_classes)
                coverage_penalty += 0.15 * len(set(labels.tolist()) - train_classes)
            size_penalty = abs(len(test_idx) - target_test_n) / max(target_test_n, 1.0)
            score = coverage_penalty + size_penalty
            details = {
                "method": "StratifiedGroupKFold",
                "requested_test_size": test_size,
                "actual_test_size": len(test_idx) / len(frame),
                "n_splits": n_splits,
                "chosen_fold": fold_index,
                "n_train": int(len(train_idx)),
                "n_test": int(len(test_idx)),
                "n_train_groups": int(frame.iloc[train_idx][group_column].nunique()),
                "n_test_groups": int(frame.iloc[test_idx][group_column].nunique()),
                "group_overlap": len(
                    set(frame.iloc[train_idx][group_column])
                    & set(frame.iloc[test_idx][group_column])
                ),
                "strata": "action_label|quality_label",
                "selection_score": float(score),
            }
            if best is None or score < best[0]:
                best = (score, train_idx, test_idx, details)

    if best is None:
        raise ValueError("无法构造分组分层留出；请检查运动员分组和标签覆盖")

    _, train_idx, test_idx, details = best
    train_groups = set(frame.iloc[train_idx][group_column])
    test_groups = set(frame.iloc[test_idx][group_column])
    if train_groups & test_groups:
        raise RuntimeError("分组切分发生运动员泄漏")
    return np.asarray(train_idx), np.asarray(test_idx), details


def grouped_kfold_indices(
    frame: pd.DataFrame,
    group_column: str,
    stratum_series: pd.Series,
    n_splits: int,
    seed: int,
) -> list[tuple[np.ndarray, np.ndarray]]:
    n_groups = int(frame[group_column].nunique())
    n_splits = max(2, min(n_splits, n_groups))
    smallest_stratum = int(stratum_series.value_counts().min())
    if smallest_stratum >= 2:
        n_splits = min(n_splits, smallest_stratum)
    splitter = StratifiedGroupKFold(
        n_splits=n_splits,
        shuffle=True,
        random_state=seed,
    )
    return list(
        splitter.split(
            np.zeros(len(frame)),
            stratum_series.astype(str).to_numpy(),
            groups=frame[group_column].to_numpy(),
        )
    )
