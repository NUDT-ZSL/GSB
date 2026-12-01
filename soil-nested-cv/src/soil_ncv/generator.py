"""Deterministic soil profile sampling generator.

All randomness is derived from a single integer seed through independent
``numpy.random.Generator`` streams, so repeated calls with the same seed
reproduce identical records byte for byte after serialization.

The generator knows the latent group of every sampling point and emits one row
per soil horizon. Two serializations are supported:

* ``standard``: percentages in %, organic matter in g/kg and pH as pH;
* ``permille``: ratio-like measurements expressed in permille (per thousand),
  organic matter in mg/kg and pH unchanged.

The loader in :mod:`soil_ncv.loader` normalizes both scales back to the same
internal numeric model.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .config import CANONICAL_FEATURES

HORIZON_NAMES = ("表土层", "心土层", "母质层")
DEPTH_STEP_CM = 20

# Internal units: sand/clay/moisture in %, organic_matter in g/kg, pH in pH.
BASE_CENTROIDS = np.array(
    [
        [72.0, 12.0, 14.0, 6.0, 18.0],
        [35.0, 38.0, 30.0, 5.4, 28.0],
        [52.0, 24.0, 55.0, 6.8, 35.0],
        [22.0, 55.0, 22.0, 7.6, 45.0],
    ]
)
BASE_GROUP_NAMES = ("砂质组", "壤质组", "高有机质组", "黏重组")

# Sampling ranges used when more than the four base groups are requested.
EXTRA_RANGES = np.array(
    [
        (25.0, 70.0),
        (12.0, 50.0),
        (12.0, 60.0),
        (5.2, 7.6),
        (18.0, 42.0),
    ]
)

POINT_NOISE_SIGMA = np.array([6.0, 5.0, 5.0, 0.35, 4.0])
HORIZON_NOISE_SIGMA = np.array([2.5, 2.2, 2.5, 0.12, 1.8])

# Systematic horizon offsets (topsoil -> subsoil -> parent material), cycled
# when a profile contains more than three horizons.
HORIZON_OFFSETS = {
    "sand": (4.0, 0.0, -3.5),
    "clay": (-3.0, 0.5, 3.0),
    "organic_matter": (6.0, 1.0, -2.5),
    "ph": (0.25, 0.0, -0.2),
    "moisture": (2.0, 0.0, -1.5),
}

CLIP_BOUNDS = {
    "sand": (1.0, 95.0),
    "clay": (1.0, 80.0),
    "organic_matter": (0.5, 120.0),
    "ph": (3.8, 9.2),
    "moisture": (1.0, 90.0),
}
ROUND_DECIMALS = {
    "sand": 2,
    "clay": 2,
    "organic_matter": 2,
    "ph": 2,
    "moisture": 2,
}

# Features whose permille representation differs from the standard one.
PERMILLE_RATIO_FEATURES = ("sand", "clay", "moisture")


def _child_rng(master: np.random.Generator, name: str) -> np.random.Generator:
    tag = int.from_bytes(name.encode("utf-8"), "little") & 0xFFFFFFFF
    return np.random.default_rng((master.integers(0, 2**32), tag))


def _build_centroids(n_groups: int, rng: np.random.Generator) -> np.ndarray:
    centroids = [np.asarray(row, dtype=float) for row in BASE_CENTROIDS]
    while len(centroids) < n_groups:
        extra = rng.uniform(EXTRA_RANGES[:, 0], EXTRA_RANGES[:, 1])
        centroids.append(extra)
    return np.vstack(centroids[:n_groups])


def generate_dataset(
    seed: int, n_points: int, n_groups: int, n_horizons: int = 3
) -> dict:
    """Generate horizon-level soil records with a known latent group structure.

    Returns a metadata dictionary plus one entry per sampling point containing
    balanced group labels and rounded horizon measurements in internal units.
    """
    if n_groups < 2:
        raise ValueError("n_groups must be >= 2")
    if n_points < n_groups:
        raise ValueError("n_points must be >= n_groups")
    if n_horizons < 1:
        raise ValueError("n_horizons must be >= 1")

    master = np.random.default_rng(seed)
    group_rng = _child_rng(master, "group-assignment")
    centroid_rng = _child_rng(master, "centroids")
    point_rng = _child_rng(master, "point-noise")
    horizon_rng = _child_rng(master, "horizon-noise")

    centroids = _build_centroids(n_groups, centroid_rng)

    # Balanced, permutation-based group assignment.
    labels = np.tile(np.arange(n_groups), n_points // n_groups + 1)[:n_points]
    group_rng.shuffle(labels)

    points = []
    for point_index in range(n_points):
        group = int(labels[point_index])
        point_id = f"P{point_index + 1:04d}"
        latent = centroids[group] + point_rng.normal(0.0, POINT_NOISE_SIGMA)
        horizons = []
        for horizon_index in range(n_horizons):
            depth = (
                f"{horizon_index * DEPTH_STEP_CM}-"
                f"{(horizon_index + 1) * DEPTH_STEP_CM}cm"
            )
            horizon_name = HORIZON_NAMES[horizon_index % len(HORIZON_NAMES)]
            offsets = np.array(
                [
                    HORIZON_OFFSETS[feature][horizon_index % 3]
                    for feature in CANONICAL_FEATURES
                ]
            )
            values = latent + offsets + horizon_rng.normal(
                0.0, HORIZON_NOISE_SIGMA
            )
            horizon = {
                "horizon_index": horizon_index + 1,
                "depth": depth,
                "horizon_name": horizon_name,
                "horizon_description": f"{depth} {horizon_name}",
            }
            for feature_index, feature in enumerate(CANONICAL_FEATURES):
                low, high = CLIP_BOUNDS[feature]
                value = float(np.clip(values[feature_index], low, high))
                horizon[feature] = float(
                    np.round(value, ROUND_DECIMALS[feature])
                )
            horizons.append(horizon)

        group_name = (
            BASE_GROUP_NAMES[group]
            if group < len(BASE_GROUP_NAMES)
            else f"扩展组{group + 1}"
        )
        points.append(
            {
                "point_id": point_id,
                "latent_group": group,
                "latent_group_name": group_name,
                "horizons": horizons,
            }
        )

    return {
        "metadata": {
            "seed": int(seed),
            "n_points": int(n_points),
            "n_groups": int(n_groups),
            "n_horizons": int(n_horizons),
            "features": list(CANONICAL_FEATURES),
            "group_centroids": [
                [round(float(value), 6) for value in row]
                for row in centroids.tolist()
            ],
        },
        "points": points,
    }


def _standard_record(point: dict, horizon: dict) -> dict:
    record = {
        "point_id": point["point_id"],
        "latent_group": point["latent_group"],
        "latent_group_name": point["latent_group_name"],
        "horizon_index": horizon["horizon_index"],
        "depth": horizon["depth"],
        "horizon_name": horizon["horizon_name"],
        "horizon_description": horizon["horizon_description"],
        "sand_pct": horizon["sand"],
        "clay_pct": horizon["clay"],
        "organic_matter_gkg": horizon["organic_matter"],
        "ph": horizon["ph"],
        "moisture_pct": horizon["moisture"],
    }
    return record


def _permille_record(point: dict, horizon: dict) -> dict:
    record = _standard_record(point, horizon)
    # Percent -> permille (x10); g/kg -> mg/kg (x1000); pH stays unitless.
    record["sand_permille"] = round(horizon["sand"] * 10.0, 2)
    record["clay_permille"] = round(horizon["clay"] * 10.0, 2)
    record["moisture_permille"] = round(horizon["moisture"] * 10.0, 2)
    record["organic_matter_mgkg"] = round(horizon["organic_matter"] * 1000.0, 2)
    for key in ("sand_pct", "clay_pct", "moisture_pct", "organic_matter_gkg"):
        del record[key]
    return record


def serialize_records(dataset: dict, scale: str) -> list[dict]:
    """Flatten a generated dataset into scale-specific horizon record rows."""
    if scale not in ("standard", "permille"):
        raise ValueError("scale must be 'standard' or 'permille'")
    converter = _standard_record if scale == "standard" else _permille_record
    records = []
    for point in dataset["points"]:
        for horizon in point["horizons"]:
            records.append(converter(point, horizon))
    return records


def write_dataset(dataset: dict, path: str | Path, scale: str) -> None:
    """Write deterministic JSON data with metadata and horizon records."""
    payload = {
        "metadata": {**dataset["metadata"], "scale": scale},
        "records": serialize_records(dataset, scale),
    }
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
