"""Synthetic, fully reproducible multi-layer pollen measurement generator."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .config import PipelineConfig

# Continuous morphology columns (Gaussian disturbances) and the count column
# (Poisson disturbance) as required by the study protocol.
CONTINUOUS_COLS = ["grain_size", "ornament_density", "exine_thickness"]
COUNT_COL = "colpi_count"
MEASUREMENT_COLS = CONTINUOUS_COLS + [COUNT_COL]

# Class-specific latent means in the four-dimensional morphology space.
CLASS_LATENT_MEANS = np.array(
    [
        [1.55, 1.25, -1.05, 1.20],
        [-1.20, 1.45, 1.10, -0.95],
        [1.05, -1.45, 1.30, 0.85],
        [-1.45, -1.05, -1.30, -1.15],
    ]
)

# Scales mapping standardised latent variables onto physical measurement units.
GRAIN_SIZE_MEAN, GRAIN_SIZE_SCALE = 45.0, 9.0
ORNAMENT_MEAN, ORNAMENT_SCALE = 32.0, 7.0
EXINE_MEAN, EXINE_SCALE = 3.4, 0.85
COLPI_RATE = 3.2


def _class_latent_covariance(correlation_strength: float) -> np.ndarray:
    """Block-correlated latent covariance with configurable correlation.

    Morphology dimensions are paired as (grain_size, exine_thickness) and
    (colpi_count, ornament_density). Within each pair the correlation equals
    the configurable strength, while the two blocks stay weakly coupled so
    that strong within-block correlation does not collapse every class onto
    a single common axis.
    """

    rho = correlation_strength
    cross_block = 0.15
    return np.array(
        [
            [1.0, cross_block, rho, cross_block],
            [cross_block, 1.0, cross_block, rho],
            [rho, cross_block, 1.0, cross_block],
            [cross_block, rho, cross_block, 1.0],
        ]
    )


def generate_samples(config: PipelineConfig) -> pd.DataFrame:
    """Generate one reproducible measurement table.

    The same (config.seed, config) pair always reproduces every measurement,
    label, depth record, anomaly flag and injected missing/outlier position.
    """

    rng = np.random.default_rng(config.seed)
    n = config.n_samples
    n_classes = len(config.class_names)

    # ---- Class labels with the configured (possibly imbalanced) proportions.
    counts = np.floor(np.asarray(config.class_ratios) * n).astype(int)
    counts[: n - counts.sum()] += 1
    labels = np.concatenate(
        [
            np.full(counts[class_idx], class_idx, dtype=int)
            for class_idx in range(n_classes)
        ]
    )
    rng.shuffle(labels)

    # ---- Layer membership and aligned stratigraphic depth.
    layer_idx = np.array([idx % config.n_layers for idx in range(n)], dtype=int)
    rng.shuffle(layer_idx)
    depth = 12.5 + layer_idx * 2.5 + rng.uniform(0.0, 0.9, size=n)

    # ---- Correlated latent morphology.
    covariance = _class_latent_covariance(config.correlation_strength)
    layer_offsets = rng.normal(loc=0.0, scale=0.35, size=(config.n_layers, 4))
    latent = np.empty((n, 4), dtype=float)
    for class_idx in range(n_classes):
        member = labels == class_idx
        latent[member] = rng.multivariate_normal(
            mean=CLASS_LATENT_MEANS[class_idx],
            cov=covariance,
            size=int(member.sum()),
        )
    latent += layer_offsets[layer_idx]

    # ---- Morphological anomaly flag and morphology shift.
    anomaly = np.zeros(n, dtype=bool)
    n_anomaly = int(round(config.anomaly_fraction * n))
    if n_anomaly:
        anomaly_idx = rng.choice(n, size=n_anomaly, replace=False)
        anomaly[anomaly_idx] = True
        shift_dims = rng.integers(0, 4, size=n_anomaly)
        latent[anomaly_idx, shift_dims] += rng.normal(
            loc=2.6, scale=0.4, size=n_anomaly
        )

    noise = config.noise_scale
    grain_size = (
        GRAIN_SIZE_MEAN
        + GRAIN_SIZE_SCALE * latent[:, 0]
        + rng.normal(0.0, 1.4 * noise, n)
    )
    ornament = (
        ORNAMENT_MEAN
        + ORNAMENT_SCALE * latent[:, 3]
        + rng.normal(0.0, 1.2 * noise, n)
    )
    exine = (
        EXINE_MEAN
        + EXINE_SCALE * latent[:, 2]
        + rng.normal(0.0, 0.16 * noise, n)
    )
    colpi_lambda = np.exp(np.log(COLPI_RATE) + 0.28 * latent[:, 1])
    colpi = rng.poisson(colpi_lambda).astype(float)

    frame = pd.DataFrame(
        {
            "sample_id": [f"S{idx:05d}" for idx in range(n)],
            "layer": layer_idx,
            "layer_name": [f"L{idx + 1:02d}" for idx in layer_idx],
            "depth_m": np.round(depth, 4),
            "class_label": [config.class_names[idx] for idx in labels],
            "morphology_anomaly": anomaly.astype(int),
            "grain_size": np.round(grain_size, 4),
            "colpi_count": colpi,
            "ornament_density": np.round(ornament, 4),
            "exine_thickness": np.round(exine, 4),
        }
    )

    # ---- Missing readings (later imputed per layer).
    n_missing = int(round(config.missing_fraction * n * len(MEASUREMENT_COLS)))
    if n_missing:
        flat_idx = rng.choice(
            n * len(MEASUREMENT_COLS), size=n_missing, replace=False
        )
        rows = flat_idx // len(MEASUREMENT_COLS)
        cols = [MEASUREMENT_COLS[idx] for idx in flat_idx % len(MEASUREMENT_COLS)]
        for column in MEASUREMENT_COLS:
            column_rows = rows[np.asarray(cols) == column]
            if column_rows.size:
                frame.loc[column_rows, column] = np.nan

    # ---- Extreme outlier readings (detected and rejected during preprocessing).
    n_outlier = int(round(config.outlier_fraction * n * len(MEASUREMENT_COLS)))
    if n_outlier:
        flat_idx = rng.choice(
            n * len(MEASUREMENT_COLS), size=n_outlier, replace=False
        )
        rows = flat_idx // len(MEASUREMENT_COLS)
        cols = [MEASUREMENT_COLS[idx] for idx in flat_idx % len(MEASUREMENT_COLS)]
        for column in MEASUREMENT_COLS:
            column_rows = rows[np.asarray(cols) == column]
            if not column_rows.size:
                continue
            std = frame[column].std(skipna=True)
            for row in column_rows:
                sign = rng.choice([-1.0, 1.0])
                frame.loc[row, column] = (
                    frame.loc[row, column] + sign * rng.uniform(5.0, 7.0) * std
                )

    return frame.sort_values("sample_id").reset_index(drop=True)
