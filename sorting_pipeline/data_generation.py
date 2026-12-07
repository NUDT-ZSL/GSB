from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from .config import class_order, feature_columns
from .io_utils import read_json, write_csv, write_json


SCENARIO_CYCLE = ["normal", "dirty", "mixed", "scale_anomaly"]
FEATURE_NAMES = [
    "size_percentile",
    "corrosion_area_ratio",
    "roughness_mean",
    "roughness_quantile_diff",
    "color_red",
    "color_green",
    "color_blue",
]

CLASS_PROTOTYPES = {
    "brick": np.array([68.0, 0.18, 3.5, 1.15, 0.66, 0.30, 0.24], dtype=float),
    "concrete": np.array([48.0, 0.08, 1.8, 0.42, 0.55, 0.56, 0.55], dtype=float),
    "steel": np.array([34.0, 0.56, 2.9, 0.82, 0.35, 0.41, 0.47], dtype=float),
    "timber": np.array([84.0, 0.11, 2.2, 0.68, 0.51, 0.40, 0.26], dtype=float),
}

# Noise is expressed in the same units as the seven raw feature columns.
CLASS_NOISE = np.array([11.0, 0.16, 0.65, 0.34, 0.09, 0.09, 0.09], dtype=float)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _batch_id(index: int) -> str:
    return f"B{index:03d}"


def _scenario_for_batch(index: int) -> str:
    return SCENARIO_CYCLE[(index - 1) % len(SCENARIO_CYCLE)]


def _make_valid_sample(
    rng: np.random.Generator,
    batch_id: str,
    sample_index: int,
    labels: list[str],
    scenario: str,
    scale_factor: float,
    boundary_fraction: float,
) -> dict[str, Any]:
    true_index = int(rng.choice(len(labels), p=np.array([0.27, 0.29, 0.23, 0.21])))
    true_label = labels[true_index]
    boundary_flag = bool(rng.random() < boundary_fraction)

    values = CLASS_PROTOTYPES[true_label] + rng.normal(0.0, 1.0, 7) * CLASS_NOISE

    if boundary_flag:
        other_index = int(rng.choice([i for i in range(len(labels)) if i != true_index]))
        other_label = labels[other_index]
        mix = float(rng.uniform(0.38, 0.58))
        values = (1.0 - mix) * values + mix * CLASS_PROTOTYPES[other_label]
        values += rng.normal(0.0, 1.0, 7) * (CLASS_NOISE * 0.35)

    if scenario == "dirty":
        values[1] += float(rng.uniform(0.12, 0.55))
        values[2] += float(rng.uniform(0.8, 2.4))
        values[3] += float(rng.uniform(0.2, 1.1))
        brown = float(rng.uniform(0.05, 0.18))
        values[4] += brown
        values[5] += brown * 0.35
        values[6] -= brown * 0.45
    elif scenario == "mixed":
        other_index = int(rng.choice([i for i in range(len(labels)) if i != true_index]))
        contamination = float(rng.uniform(0.25, 0.65))
        values = (1.0 - contamination) * values + contamination * CLASS_PROTOTYPES[labels[other_index]]
    elif scenario == "scale_anomaly":
        values = values * scale_factor

    # Small batch-specific offsets make same-batch standardization observable.
    if scenario != "scale_anomaly":
        values = values + rng.normal(0.0, 1.0, 7) * np.array([2.0, 0.025, 0.18, 0.08, 0.02, 0.02, 0.02])

    case_type = "boundary" if boundary_flag else scenario
    row: dict[str, Any] = {
        "component_id": f"C-{batch_id}-{sample_index:02d}",
        "source_batch": batch_id,
        "material_label": true_label,
        "scenario": scenario,
        "case_type": case_type,
        "boundary_flag": boundary_flag,
    }
    for column_index, column_name in enumerate(FEATURE_NAMES):
        row[column_name] = float(values[column_index])
    return row


def _invalid_rows(rng: np.random.Generator, labels: list[str], count: int) -> list[dict[str, Any]]:
    templates = [
        ("BAD-001", "B001", "corrosion_area_ratio", None),
        ("BAD-002", "B004", "roughness_mean", None),
        ("BAD-003", "B007", "color_red", float("nan")),
        ("BAD-004", "B010", "roughness_quantile_diff", float("inf")),
        ("BAD-005", "B013", "corrosion_area_ratio", 2500.0),
        ("BAD-006", "B018", "size_percentile", 1_000_000.0),
        ("BAD-007", None, "color_blue", None),
        ("BAD-008", "B023", "color_green", float("-inf")),
        ("BAD-009", "B009", "size_percentile", -1_000_000.0),
        ("BAD-010", "B015", "roughness_mean", float("nan")),
    ]
    rows: list[dict[str, Any]] = []
    for component_id, batch, bad_column, bad_value in templates[:count]:
        true_label = labels[int(rng.integers(0, len(labels)))]
        row: dict[str, Any] = {
            "component_id": component_id,
            "source_batch": batch,
            "material_label": true_label,
            "scenario": "invalid",
            "case_type": "invalid",
            "boundary_flag": False,
        }
        for name in FEATURE_NAMES:
            row[name] = round(float(rng.uniform(20.0, 90.0) if name == "size_percentile" else rng.uniform(0.1, 1.1)), 6)
        row[bad_column] = bad_value
        rows.append(row)
    return rows


def generate_dataset(config: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    seed = int(config["seed"])
    data_config = config["data"]
    labels = class_order(config)
    rng = np.random.Generator(np.random.PCG64(seed))
    columns = feature_columns(config)

    n_batches = int(data_config["n_batches"])
    samples_per_batch = int(data_config["samples_per_batch"])
    boundary_fraction = float(data_config.get("boundary_fraction", 0.16))

    valid_rows: list[dict[str, Any]] = []
    batch_metadata: list[dict[str, Any]] = []
    for batch_index in range(1, n_batches + 1):
        batch_id = _batch_id(batch_index)
        scenario = _scenario_for_batch(batch_index)
        if scenario == "scale_anomaly":
            factors = [0.01, 10.0, 50.0, 100.0]
            scale_factor = factors[(batch_index // len(SCENARIO_CYCLE)) % len(factors)]
        else:
            scale_factor = 1.0
        batch_metadata.append(
            {
                "batch_id": batch_id,
                "scenario": scenario,
                "scale_factor": scale_factor,
                "samples_per_batch": samples_per_batch,
            }
        )
        for sample_index in range(1, samples_per_batch + 1):
            row = _make_valid_sample(
                rng=rng,
                batch_id=batch_id,
                sample_index=sample_index,
                labels=labels,
                scenario=scenario,
                scale_factor=scale_factor,
                boundary_fraction=boundary_fraction,
            )
            valid_rows.append(row)

    invalid_rows = _invalid_rows(rng, labels, int(data_config.get("n_invalid_samples", 8)))
    all_rows = valid_rows + invalid_rows
    fieldnames = [
        "component_id",
        "size_percentile",
        "corrosion_area_ratio",
        "roughness_mean",
        "roughness_quantile_diff",
        "color_red",
        "color_green",
        "color_blue",
        "material_label",
        "source_batch",
        "scenario",
        "case_type",
        "boundary_flag",
    ]
    raw_path = output_dir / "raw_components.csv"
    write_csv(raw_path, all_rows, fieldnames=fieldnames)
    write_csv(output_dir / "batch_scenarios.csv", batch_metadata)

    manifest = {
        "seed": seed,
        "n_batches": n_batches,
        "samples_per_batch": samples_per_batch,
        "n_valid_components": len(valid_rows),
        "n_invalid_components": len(invalid_rows),
        "n_total_components": len(all_rows),
        "feature_columns": columns,
        "class_order": labels,
        "scenario_counts": {
            scenario: sum(1 for row in valid_rows if row["scenario"] == scenario)
            for scenario in SCENARIO_CYCLE
        },
        "boundary_count": sum(1 for row in valid_rows if row["boundary_flag"]),
        "raw_components_sha256": sha256_file(raw_path),
        "generator": "numpy.PCG64",
    }
    write_json(output_dir / "synthetic_manifest.json", manifest)
    return manifest


def regenerate_manifest(output_dir: Path) -> dict[str, Any]:
    path = output_dir / "synthetic_manifest.json"
    if not path.exists():
        raise FileNotFoundError(f"Missing synthetic manifest: {path}")
    return read_json(path)
