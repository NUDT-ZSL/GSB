"""Standardisation, PCA dimension selection, loadings and variance curves."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from .config import PipelineConfig


def _write_svg_curve(path, cumulative: np.ndarray, chosen_k: int, threshold: float) -> None:
    """Render a deterministic line chart as plain SVG without font caches."""

    width, height = 640, 400
    margin_left, margin_right, margin_top, margin_bottom = 64, 24, 28, 52
    plot_w = width - margin_left - margin_right
    plot_h = height - margin_top - margin_bottom
    x_max = max(len(cumulative), 1)

    def x_pos(index: int) -> float:
        return margin_left + plot_w * index / max(x_max - 1, 1)

    def y_pos(value: float) -> float:
        return margin_top + plot_h * (1.0 - value)

    points = " ".join(
        f"{x_pos(index):.2f},{y_pos(value):.2f}"
        for index, value in enumerate(cumulative)
    )
    threshold_y = y_pos(threshold)
    chosen_x = x_pos(chosen_k - 1)

    grid = []
    for tick in range(6):
        value = tick / 5.0
        y = y_pos(value)
        grid.append(
            f'<line x1="{margin_left}" y1="{y:.2f}" x2="{width - margin_right}" '
            f'y2="{y:.2f}" stroke="#e3e8ef" stroke-width="1"/>'
        )
        grid.append(
            f'<text x="{margin_left - 8}" y="{y + 4:.2f}" text-anchor="end" '
            f'font-size="12" fill="#475569">{value:.1f}</text>'
        )
    x_ticks = []
    for index in range(x_max):
        x = x_pos(index)
        x_ticks.append(
            f'<text x="{x:.2f}" y="{height - margin_bottom + 20}" '
            f'text-anchor="middle" font-size="12" fill="#475569">{index + 1}</text>'
        )

    svg = f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"
     viewBox="0 0 {width} {height}">
  <rect width="{width}" height="{height}" fill="#ffffff"/>
  {''.join(grid)}
  <line x1="{margin_left}" y1="{threshold_y:.2f}"
        x2="{width - margin_right}" y2="{threshold_y:.2f}"
        stroke="#dc2626" stroke-width="1.5" stroke-dasharray="6 5"/>
  <line x1="{chosen_x:.2f}" y1="{margin_top}"
        x2="{chosen_x:.2f}" y2="{height - margin_bottom}"
        stroke="#2563eb" stroke-width="1.5" stroke-dasharray="3 4"/>
  <polyline points="{points}" fill="none" stroke="#0f766e" stroke-width="2.2"/>
  {''.join(
        f'<circle cx="{x_pos(index):.2f}" cy="{y_pos(value):.2f}" r="3.5" '
        f'fill="#0f766e"/>'
        for index, value in enumerate(cumulative)
    )}
  <text x="{width - margin_right}" y="{threshold_y - 6:.2f}" text-anchor="end"
        font-size="12" fill="#dc2626">cumvar threshold={threshold:.2f}</text>
  <text x="{chosen_x + 6:.2f}" y="{margin_top + 14}" font-size="12"
        fill="#2563eb">selected k={chosen_k}</text>
  {''.join(x_ticks)}
  <text x="{width / 2:.2f}" y="{height - 8}" text-anchor="middle"
        font-size="13" fill="#0f172a">number of principal components</text>
  <text x="18" y="{height / 2:.2f}" text-anchor="middle" font-size="13"
        fill="#0f172a" transform="rotate(-90 18 {height / 2:.2f})">
    cumulative explained variance
  </text>
</svg>
"""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(svg)


def _write_png_curve(path, cumulative: np.ndarray, chosen_k: int, threshold: float) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    matplotlib.rcParams["font.family"] = "DejaVu Sans"
    fig, axis = plt.subplots(figsize=(7.2, 4.4), dpi=120)
    ranks = np.arange(1, len(cumulative) + 1)
    axis.plot(ranks, cumulative, marker="o", color="#0f766e", linewidth=2)
    axis.axhline(
        threshold, color="#dc2626", linestyle="--", linewidth=1.3,
        label=f"cumvar threshold={threshold:.2f}",
    )
    axis.axvline(
        chosen_k, color="#2563eb", linestyle="--", linewidth=1.3,
        label=f"selected k={chosen_k}",
    )
    axis.set_xlabel("number of principal components")
    axis.set_ylabel("cumulative explained variance")
    axis.set_ylim(0.0, 1.02)
    axis.set_xticks(ranks)
    axis.grid(True, alpha=0.25)
    axis.legend(loc="lower right", fontsize=9)
    fig.tight_layout()
    fig.savefig(path, format="png")
    plt.close(fig)


def run_pca(
    selected_matrix: np.ndarray,
    train_index: np.ndarray,
    selected_cols: list[str],
    config: PipelineConfig,
    output_dir,
) -> dict:
    """Fit scaler and PCA on training data and transform every sample."""

    scaler = StandardScaler()
    train_scaled = scaler.fit_transform(selected_matrix[train_index])
    full_scaled = scaler.transform(selected_matrix)

    pca_full = PCA(svd_solver="full", random_state=config.seed)
    pca_full.fit(train_scaled)
    cumulative = np.cumsum(pca_full.explained_variance_ratio_)
    max_components = len(selected_cols)

    # First dimension that meets the cumulative-variance requirement.
    variance_k = int(np.searchsorted(cumulative, config.cumvar_threshold) + 1)
    variance_k = min(variance_k, max_components)

    selection_rows = []
    for candidate_k in range(1, max_components + 1):
        # Sparsity is evaluated on standardised component loadings
        # (unit-variance PCs), which directly measure whether each PC is driven
        # by only a few cross features rather than by its eigenvalue magnitude.
        loadings = pca_full.components_[:candidate_k].T
        near_zero = np.abs(loadings) < config.loading_epsilon
        sparsity = float(near_zero.mean())
        meets_cumvar = bool(cumulative[candidate_k - 1] >= config.cumvar_threshold)
        meets_sparse = bool(sparsity >= config.loading_sparsity_target)
        selection_rows.append(
            {
                "candidate_k": candidate_k,
                "cumulative_explained_variance": round(float(cumulative[candidate_k - 1]), 6),
                "loading_sparsity": round(sparsity, 6),
                "meets_cumvar": meets_cumvar,
                "meets_sparsity": meets_sparse,
            }
        )

    # Low-rank joint rule: the cumulative-variance requirement defines the
    # upper bound on rank; among the admissible (cumvar-satisfying) dimensions
    # choose the sparsest loadings, breaking ties toward the smaller k. This
    # prevents a sparsity-only rule from inflating the rank back to full rank.
    audit_frame = pd.DataFrame(selection_rows)
    admissible = audit_frame[audit_frame["meets_cumvar"]].copy()
    sparse_enough = admissible[admissible["meets_sparsity"]]
    if not sparse_enough.empty:
        chosen_row = sparse_enough.sort_values(
            ["candidate_k"], kind="mergesort"
        ).iloc[0]
        chosen_k = int(chosen_row["candidate_k"])
        chosen_reason = (
            f"smallest k at/above the cumvar threshold "
            f"({config.cumvar_threshold:.2f}) whose loading sparsity reaches "
            f"{config.loading_sparsity_target:.2f}; rank is bounded above by "
            f"the first cumvar-satisfying k={variance_k} to stay low-rank"
        )
    else:
        admissible_sorted = admissible.sort_values(
            ["loading_sparsity", "candidate_k"],
            ascending=[False, True],
            kind="mergesort",
        )
        chosen_row = admissible_sorted.iloc[0]
        chosen_k = int(chosen_row["candidate_k"])
        chosen_reason = (
            f"no cumvar-satisfying k reached sparsity target "
            f"{config.loading_sparsity_target:.2f}; selected the sparsest "
            f"low-rank candidate k={chosen_k} within the cumvar bound "
            f"(first cumvar k={variance_k}, threshold="
            f"{config.cumvar_threshold:.2f})"
        )

    pca = PCA(n_components=chosen_k, svd_solver="full", random_state=config.seed)
    scores_train = pca.fit_transform(train_scaled)
    scores_full = pca.transform(full_scaled)

    # Reported loadings retain the eigenvector scaling (correlation-style
    # loadings) for interpretable magnitude and direction per cross feature.
    loadings = pca.components_.T * np.sqrt(pca.explained_variance_)
    component_names = [f"PC{index + 1}" for index in range(chosen_k)]
    loadings_wide = pd.DataFrame(loadings, index=selected_cols, columns=component_names)
    loadings_wide.index.name = "cross_feature"
    loadings_wide_reset = loadings_wide.reset_index()

    loading_records = []
    for feature_index, feature_name in enumerate(selected_cols):
        dominant_pc = int(np.argmax(np.abs(loadings[feature_index])))
        dominant_value = float(loadings[feature_index, dominant_pc])
        direction = "positive" if dominant_value >= 0 else "negative"
        record = {
            "cross_feature": feature_name,
            "dominant_component": component_names[dominant_pc],
            "dominant_loading": round(dominant_value, 6),
            "dominant_direction": direction,
        }
        for pc_index, pc_name in enumerate(component_names):
            record[f"{pc_name}_loading"] = round(float(loadings[feature_index, pc_index]), 6)
        loading_records.append(record)
    loading_long = pd.DataFrame(loading_records)

    explained = pd.DataFrame(
        {
            "component": component_names,
            "explained_variance_ratio": np.round(pca.explained_variance_ratio_, 6),
            "cumulative_explained_variance": np.round(
                np.cumsum(pca.explained_variance_ratio_), 6
            ),
        }
    )

    svg_path = output_dir / "08_cumulative_variance_curve.svg"
    png_path = output_dir / "08_cumulative_variance_curve.png"
    _write_svg_curve(svg_path, cumulative, chosen_k, config.cumvar_threshold)
    _write_png_curve(png_path, cumulative, chosen_k, config.cumvar_threshold)

    return {
        "scaler": scaler,
        "pca": pca,
        "scores_train": scores_train,
        "scores_full": scores_full,
        "component_names": component_names,
        "chosen_k": chosen_k,
        "chosen_reason": chosen_reason,
        "loadings_wide": loadings_wide_reset,
        "loading_long": loading_long,
        "explained": explained,
        "selection_table": pd.DataFrame(selection_rows),
        "full_cumulative": cumulative,
    }
