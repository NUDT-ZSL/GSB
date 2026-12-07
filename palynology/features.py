"""Morphology-constrained pairwise cross features and information screening."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.feature_selection import mutual_info_classif

from .config import PipelineConfig

# Only these morphology-motivated pairings are allowed; no unrestricted
# polynomial expansion is performed. Each pair becomes one joint ordinal code.
CROSS_PAIRS = [
    ("grain_size_bin", "exine_thickness_bin"),
    ("colpi_count_bin", "ornament_density_bin"),
    ("grain_size_bin", "colpi_count_bin"),
    ("ornament_density_bin", "exine_thickness_bin"),
]


def pair_name(left: str, right: str) -> str:
    return f"{left.replace('_bin', '')}__x__{right.replace('_bin', '')}"


def build_cross_table(
    encoded: pd.DataFrame, n_bins: int
) -> tuple[pd.DataFrame, list[str]]:
    """Encode each constrained pair as a joint equal-frequency bin code.

    The joint code ``left_bin * n_bins + right_bin`` preserves the ordering of
    both morphology channels and yields one low-rank ordinal feature per pair,
    so downstream PCA can genuinely recover a low-dimensional morphology space.
    """

    table = encoded[["sample_id"]].copy()
    names = []
    for left, right in CROSS_PAIRS:
        name = pair_name(left, right)
        names.append(name)
        table[name] = (
            encoded[left].to_numpy(dtype=int) * n_bins
            + encoded[right].to_numpy(dtype=int)
        ).astype(int)
    return table, names


def select_cross_features(
    cross_table: pd.DataFrame,
    train_index: np.ndarray,
    y_train: np.ndarray,
    config: PipelineConfig,
) -> dict:
    """Screen the constrained cross features by variance then mutual information.

    All statistics are fitted only on the stratified training split.
    """

    sample_ids = cross_table["sample_id"].to_numpy()
    candidate_cols = [col for col in cross_table.columns if col != "sample_id"]
    matrix = cross_table[candidate_cols].to_numpy(dtype=np.float64)
    train_matrix = matrix[np.asarray(train_index)]

    variances = train_matrix.var(axis=0)
    mi_scores = mutual_info_classif(
        train_matrix,
        y_train,
        discrete_features=True,
        random_state=np.random.RandomState(config.seed),
    )

    audit = pd.DataFrame(
        {
            "cross_feature": candidate_cols,
            "variance": np.round(variances, 6),
            "mutual_information": np.round(mi_scores, 6),
        }
    )

    variance_keep = audit["variance"] >= config.variance_threshold
    audit["stage"] = np.where(variance_keep, "candidate", "dropped_variance")

    survivors = audit[audit["stage"] == "candidate"].copy()
    survivors = survivors.sort_values(
        ["mutual_information", "cross_feature"],
        ascending=[False, True],
        kind="mergesort",
    ).reset_index(drop=True)

    top_k = max(config.mi_keep_top_k, config.min_cross_keep)
    top_k = min(top_k, len(survivors))
    rank_positions = np.arange(len(survivors))
    keep_mask = (
        (rank_positions < top_k)
        & (
            (survivors["mutual_information"] >= config.mi_threshold)
            | (rank_positions < config.min_cross_keep)
        )
    )
    selected_names = survivors.loc[keep_mask, "cross_feature"].tolist()
    mi_dropped = survivors.loc[~keep_mask, "cross_feature"].tolist()
    audit.loc[audit["cross_feature"].isin(mi_dropped), "stage"] = (
        "dropped_mutual_information"
    )
    audit["stage"] = audit["stage"].replace({"candidate": "selected"})

    def _reason(row) -> str:
        if row["stage"] == "selected":
            return (
                "kept: passes the variance threshold and ranks among the "
                "mutual-information-informative morphology pairs"
            )
        if row["stage"] == "dropped_variance":
            return (
                f"dropped: variance {row['variance']:.6f} < "
                f"{config.variance_threshold} (near-constant joint bin code)"
            )
        return (
            f"dropped: mutual information {row['mutual_information']:.6f} below "
            f"threshold {config.mi_threshold} or outside top-{top_k} ranking"
        )

    audit["reason"] = audit.apply(_reason, axis=1)
    audit = audit.sort_values(
        ["stage", "mutual_information", "cross_feature"],
        ascending=[True, False, True],
        kind="mergesort",
    ).reset_index(drop=True)

    selected_matrix = cross_table[selected_names].to_numpy(dtype=np.float64)
    return {
        "cross_matrix": matrix,
        "candidate_cols": candidate_cols,
        "selected_cols": selected_names,
        "selected_matrix": selected_matrix,
        "audit": audit,
        "pair_names": [pair_name(*pair) for pair in CROSS_PAIRS],
        "sample_ids": sample_ids,
    }
