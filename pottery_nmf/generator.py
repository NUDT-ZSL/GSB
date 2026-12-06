"""Deterministic synthetic pottery and stratigraphic co-occurrence generator."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np

from .constants import MORPHOLOGY_FEATURES, PHYSICAL_RANGES
from .io_utils import ensure_dir, write_csv, write_json


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int = 20261207
    n_artifacts: int = 96
    n_types: int = 4
    layers: tuple[str, ...] = ("L1", "L2", "L3", "L4")
    missing_rate: float = 0.08
    outlier_rate: float = 0.025
    ambiguity_rate: float = 0.08
    manual_error_rate: float = 0.05
    layer_uncertain_rate: float = 0.10

    def validate(self) -> None:
        if self.n_artifacts < 4:
            raise ValueError("n_artifacts must be at least 4")
        if self.n_types < 2:
            raise ValueError("n_types must be at least 2")
        if self.n_types > len(_TYPE_PROFILES):
            raise ValueError(f"n_types must not exceed {len(_TYPE_PROFILES)}")
        if not self.layers:
            raise ValueError("at least one layer is required")
        if len(set(self.layers)) != len(self.layers):
            raise ValueError("layer names must be unique")
        for name, value in (
            ("missing_rate", self.missing_rate),
            ("outlier_rate", self.outlier_rate),
            ("ambiguity_rate", self.ambiguity_rate),
            ("manual_error_rate", self.manual_error_rate),
            ("layer_uncertain_rate", self.layer_uncertain_rate),
        ):
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be in [0, 1]")


_TYPE_PROFILES: tuple[dict[str, float], ...] = (
    {
        "name": "form_A",
        "length": 178.0,
        "width": 124.0,
        "height": 238.0,
        "caliber": 132.0,
        "base_diameter": 72.0,
    },
    {
        "name": "form_B",
        "length": 148.0,
        "width": 168.0,
        "height": 118.0,
        "caliber": 158.0,
        "base_diameter": 88.0,
    },
    {
        "name": "form_C",
        "length": 224.0,
        "width": 101.0,
        "height": 308.0,
        "caliber": 84.0,
        "base_diameter": 54.0,
    },
    {
        "name": "form_D",
        "length": 108.0,
        "width": 93.0,
        "height": 91.0,
        "caliber": 103.0,
        "base_diameter": 38.0,
    },
    {
        "name": "form_E",
        "length": 196.0,
        "width": 142.0,
        "height": 188.0,
        "caliber": 176.0,
        "base_diameter": 96.0,
    },
)

_JITTER = {
    "length": 0.055,
    "width": 0.060,
    "height": 0.065,
    "caliber": 0.055,
    "base_diameter": 0.070,
}


def _rng(seed: int, stream: int) -> np.random.Generator:
    return np.random.default_rng(np.random.SeedSequence([int(seed), int(stream)]))


def _affinity_matrix(n_types: int, n_layers: int) -> np.ndarray:
    base = np.full((n_types, n_layers), 0.12, dtype=float)
    for type_index in range(n_types):
        first = type_index % n_layers
        second = (type_index + 1) % n_layers
        base[type_index, first] += 0.46
        base[type_index, second] += 0.22
    base /= base.sum(axis=1, keepdims=True)
    return base


def _manual_error_target(type_index: int, rng: np.random.Generator, n_types: int) -> int:
    if n_types <= 1:
        return type_index
    candidates = [index for index in range(n_types) if index != type_index]
    # Prefer the adjacent type to imitate genuine boundary disputes.
    if type_index == 0 or rng.random() < 0.5:
        return int((type_index + 1) % n_types)
    return int(rng.choice(np.asarray(candidates, dtype=int)))


def _mixed_profile(
    primary: dict[str, float],
    secondary: dict[str, float],
    primary_weight: float,
) -> dict[str, float]:
    return {
        feature: primary_weight * primary[feature] + (1.0 - primary_weight) * secondary[feature]
        for feature in MORPHOLOGY_FEATURES
    }


def generate_dataset(
    output_dir: str | Path,
    config: GeneratorConfig | None = None,
) -> dict[str, Any]:
    """Generate and persist a fully reproducible synthetic dataset.

    The file order, row order, numeric formatting and RNG streams are stable for
    the same configuration and seed.
    """

    cfg = replace(config) if config is not None else GeneratorConfig()
    cfg.validate()
    out = ensure_dir(output_dir)
    n = cfg.n_artifacts
    p = len(MORPHOLOGY_FEATURES)
    n_layers = len(cfg.layers)

    rng_type = _rng(cfg.seed, 11)
    rng_layer = _rng(cfg.seed, 12)
    rng_noise = _rng(cfg.seed, 13)
    rng_manual = _rng(cfg.seed, 14)
    rng_ambiguous = _rng(cfg.seed, 15)
    rng_layer_error = _rng(cfg.seed, 16)
    rng_cooc = _rng(cfg.seed, 17)
    rng_injection = _rng(cfg.seed, 18)

    profiles = list(_TYPE_PROFILES[: cfg.n_types])
    type_indices = rng_type.integers(0, cfg.n_types, size=n)
    affinity = _affinity_matrix(cfg.n_types, n_layers)
    true_layers = np.asarray(
        [rng_layer.choice(n_layers, p=affinity[int(type_index)]) for type_index in type_indices],
        dtype=int,
    )

    ambiguous_mask = rng_ambiguous.random(n) < cfg.ambiguity_rate
    ambiguous_secondary = np.full(n, -1, dtype=int)
    ambiguous_weights = np.zeros(n, dtype=float)
    manual_types = np.empty(n, dtype=object)
    manual_sources = np.empty(n, dtype=object)
    for index in range(n):
        primary_index = int(type_indices[index])
        manual_index = primary_index
        source = "direct"
        if ambiguous_mask[index]:
            secondary = int((primary_index + 1 + rng_ambiguous.integers(0, cfg.n_types - 1)) % cfg.n_types)
            ambiguous_secondary[index] = secondary
            ambiguous_weights[index] = float(rng_ambiguous.uniform(0.55, 0.72))
            manual_index = secondary
            source = "ambiguous_boundary_assigned_to_minor_form"
        elif rng_manual.random() < cfg.manual_error_rate:
            manual_index = _manual_error_target(primary_index, rng_manual, cfg.n_types)
            source = "manual_classification_error"
        manual_types[index] = profiles[manual_index]["name"]
        manual_sources[index] = source

    true_groups = np.asarray([profiles[int(index)]["name"] for index in type_indices], dtype=object)

    recorded_layers = true_layers.copy()
    layer_uncertain = rng_layer_error.random(n) < cfg.layer_uncertain_rate
    for index in np.flatnonzero(layer_uncertain):
        if n_layers > 1:
            recorded_layers[index] = (true_layers[index] + 1) % n_layers

    # Generate morphology around either a pure type profile or a deliberately
    # blended profile. Blended cases produce lower coefficient confidence.
    values = np.empty((n, p), dtype=float)
    for artifact in range(n):
        primary_index = int(type_indices[artifact])
        primary_profile = profiles[primary_index]
        if ambiguous_mask[artifact]:
            secondary_index = int(ambiguous_secondary[artifact])
            profile = _mixed_profile(
                primary_profile,
                profiles[secondary_index],
                float(ambiguous_weights[artifact]),
            )
        else:
            profile = primary_profile
        for feature_index, feature in enumerate(MORPHOLOGY_FEATURES):
            noise = float(rng_noise.normal(0.0, _JITTER[feature]))
            values[artifact, feature_index] = max(
                1.0,
                profile[feature] * (1.0 + noise),
            )

    total_cells = n * p
    n_missing = int(round(total_cells * cfg.missing_rate))
    n_outliers = int(round(total_cells * cfg.outlier_rate))
    flat_indices = np.arange(total_cells, dtype=int)
    missing_flat = np.sort(
        rng_injection.choice(flat_indices, size=n_missing, replace=False)
    ).astype(int)
    remaining = np.setdiff1d(flat_indices, missing_flat, assume_unique=True)
    outlier_flat = np.sort(
        rng_injection.choice(remaining, size=min(n_outliers, remaining.size), replace=False)
    ).astype(int)

    missing_mask = np.zeros(total_cells, dtype=bool)
    missing_mask[missing_flat] = True
    outlier_mask = np.zeros(total_cells, dtype=bool)
    outlier_mask[outlier_flat] = True

    injected_outliers: list[dict[str, Any]] = []
    physical_exceeded: list[bool] = []
    for flat_index in outlier_flat:
        artifact = int(flat_index // p)
        feature_index = int(flat_index % p)
        feature = MORPHOLOGY_FEATURES[feature_index]
        physical_min, physical_max = PHYSICAL_RANGES[feature]
        choice = rng_injection.random()
        if choice < 0.45:
            factor = float(rng_injection.uniform(2.2, 3.6))
            raw = values[artifact, feature_index] * factor
        elif choice < 0.72:
            factor = float(rng_injection.uniform(0.16, 0.34))
            raw = max(1.0, values[artifact, feature_index] * factor)
        else:
            raw = float(rng_injection.uniform(physical_max * 1.15, physical_max * 1.65))
        values[artifact, feature_index] = raw
        exceeds = raw < physical_min or raw > physical_max
        physical_exceeded.append(bool(exceeds))
        injected_outliers.append(
            {
                "artifact_id": f"V{artifact + 1:03d}",
                "feature": feature,
                "value": round(float(raw), 6),
                "exceeds_physical_range": bool(exceeds),
            }
        )

    # Co-occurrence counts are driven by the latent type and recorded layer.
    cooc = np.zeros((n, n_layers), dtype=int)
    for artifact in range(n):
        same_type = true_groups == true_groups[artifact]
        for layer_index in range(n_layers):
            cooc[artifact, layer_index] = int(
                np.sum(same_type & (recorded_layers == layer_index))
            )
    cooc += rng_cooc.poisson(0.35, size=cooc.shape)

    morphology_rows: list[dict[str, Any]] = []
    for artifact in range(n):
        row: dict[str, Any] = {
            "artifact_id": f"V{artifact + 1:03d}",
            "layer": cfg.layers[int(recorded_layers[artifact])],
            "manual_type": str(manual_types[artifact]),
        }
        for feature_index, feature in enumerate(MORPHOLOGY_FEATURES):
            flat_index = artifact * p + feature_index
            row[feature] = "" if missing_mask[flat_index] else round(float(values[artifact, feature_index]), 4)
        morphology_rows.append(row)

    cooc_rows: list[dict[str, Any]] = []
    for artifact in range(n):
        cooc_rows.append(
            {
                "artifact_id": f"V{artifact + 1:03d}",
                **{
                    f"cooc_{layer_name}": int(cooc[artifact, layer_index])
                    for layer_index, layer_name in enumerate(cfg.layers)
                },
            }
        )

    label_rows: list[dict[str, Any]] = []
    for artifact in range(n):
        label_rows.append(
            {
                "artifact_id": f"V{artifact + 1:03d}",
                "true_group": str(true_groups[artifact]),
                "manual_type": str(manual_types[artifact]),
                "true_layer": cfg.layers[int(true_layers[artifact])],
                "recorded_layer": cfg.layers[int(recorded_layers[artifact])],
                "manual_type_source": str(manual_sources[artifact]),
                "profile_ambiguous": bool(ambiguous_mask[artifact]),
                "layer_uncertain": bool(layer_uncertain[artifact]),
            }
        )

    write_csv(
        out / "measurements.csv",
        ["artifact_id", "layer", "manual_type", *MORPHOLOGY_FEATURES],
        morphology_rows,
    )
    write_csv(
        out / "cooccurrence.csv",
        ["artifact_id", *[f"cooc_{layer_name}" for layer_name in cfg.layers]],
        cooc_rows,
    )
    write_csv(
        out / "labels.csv",
        [
            "artifact_id",
            "true_group",
            "manual_type",
            "true_layer",
            "recorded_layer",
            "manual_type_source",
            "profile_ambiguous",
            "layer_uncertain",
        ],
        label_rows,
    )

    metadata = {
        "generator": "pottery_nmf.generator",
        "seed": int(cfg.seed),
        "config": {
            "n_artifacts": cfg.n_artifacts,
            "n_types": cfg.n_types,
            "layers": list(cfg.layers),
            "missing_rate": cfg.missing_rate,
            "outlier_rate": cfg.outlier_rate,
            "ambiguity_rate": cfg.ambiguity_rate,
            "manual_error_rate": cfg.manual_error_rate,
            "layer_uncertain_rate": cfg.layer_uncertain_rate,
        },
        "true_type_profiles": {
            profile["name"]: {
                feature: profile[feature] for feature in MORPHOLOGY_FEATURES
            }
            for profile in profiles
        },
        "missing_cell_count": int(n_missing),
        "injected_outliers": injected_outliers,
        "physical_ranges": {
            feature: {"minimum": PHYSICAL_RANGES[feature][0], "maximum": PHYSICAL_RANGES[feature][1]}
            for feature in MORPHOLOGY_FEATURES
        },
    }
    write_json(out / "generation_metadata.json", metadata)
    write_json(
        out / "dataset_manifest.json",
        {
            "files": [
                "measurements.csv",
                "cooccurrence.csv",
                "labels.csv",
                "generation_metadata.json",
            ],
            "seed": int(cfg.seed),
            "artifact_count": n,
            "layer_count": n_layers,
            "feature_count": p,
        },
    )
    return {
        "output_dir": str(out),
        "seed": int(cfg.seed),
        "n_artifacts": n,
        "n_layers": n_layers,
        "missing_cells": int(n_missing),
        "outlier_cells": int(len(outlier_flat)),
        "physical_range_outliers": int(sum(physical_exceeded)),
    }
