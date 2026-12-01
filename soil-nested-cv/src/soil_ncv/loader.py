"""Load serialized soil records and normalize them to one internal model.

Standard-scale and permille-scale files describe the same logical content.
This module converts both into the canonical internal units (percent, g/kg,
pH) and aggregates horizon rows into one feature vector per sampling point by
averaging the point's horizon measurements.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .config import CANONICAL_FEATURES

STANDARD_FIELDS = {
    "sand": "sand_pct",
    "clay": "clay_pct",
    "organic_matter": "organic_matter_gkg",
    "ph": "ph",
    "moisture": "moisture_pct",
}
PERMILLE_FIELDS = {
    "sand": ("sand_permille", 0.1),
    "clay": ("clay_permille", 0.1),
    "organic_matter": ("organic_matter_mgkg", 0.001),
    "ph": ("ph", 1.0),
    "moisture": ("moisture_permille", 0.1),
}


class DataError(ValueError):
    """Raised when serialized records cannot be normalized."""


def _canonical_values(record: dict, scale: str) -> dict[str, float]:
    if scale == "standard":
        missing = [
            field for field in STANDARD_FIELDS.values() if field not in record
        ]
        if missing:
            raise DataError(f"missing standard-scale fields: {missing}")
        return {
            feature: float(record[field])
            for feature, field in STANDARD_FIELDS.items()
        }

    values = {}
    missing = []
    for feature, (field, factor) in PERMILLE_FIELDS.items():
        if field not in record:
            missing.append(field)
        else:
            values[feature] = float(record[field]) * factor
    if missing:
        raise DataError(f"missing permille-scale fields: {missing}")
    return values


def load_dataset(path: str | Path) -> dict:
    """Load a JSON dataset and aggregate it to sampling-point level.

    Returns:
        Dictionary with ``X`` (n_points x n_features in internal units),
        ``feature_names``, ``point_ids``, ``latent_groups`` and the normalized
        horizon-level records.
    """
    with Path(path).open("r", encoding="utf-8") as handle:
        payload = json.load(handle)

    scale = payload.get("metadata", {}).get("scale", "standard")
    if scale not in ("standard", "permille"):
        raise DataError(f"unsupported scale: {scale}")

    points: dict[str, dict] = {}
    order: list[str] = []
    normalized_horizons: list[dict] = []
    for record in payload["records"]:
        point_id = record["point_id"]
        values = _canonical_values(record, scale)
        normalized = {
            "point_id": point_id,
            "latent_group": record["latent_group"],
            "horizon_index": record["horizon_index"],
            "depth": record["depth"],
            "horizon_description": record["horizon_description"],
            **values,
        }
        normalized_horizons.append(normalized)
        if point_id not in points:
            points[point_id] = {
                "latent_group": record["latent_group"],
                "rows": [],
            }
            order.append(point_id)
        points[point_id]["rows"].append(values)

    point_ids = sorted(order, key=lambda value: int(value[1:]))
    rows = []
    latent_groups = []
    for point_id in point_ids:
        point = points[point_id]
        point_rows = point["rows"]
        means = [
            float(np.mean([row[feature] for row in point_rows]))
            for feature in CANONICAL_FEATURES
        ]
        rows.append(means)
        latent_groups.append(int(point["latent_group"]))

    X = np.asarray(rows, dtype=float)
    return {
        "X": X,
        "feature_names": list(CANONICAL_FEATURES),
        "point_ids": point_ids,
        "latent_groups": np.asarray(latent_groups, dtype=int),
        "horizons": normalized_horizons,
        "scale": scale,
    }
