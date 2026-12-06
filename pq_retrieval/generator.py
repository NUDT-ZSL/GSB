"""Deterministic appearance-feature sample generator with embedded truth."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config
from .io_utils import save_npz, write_json


@dataclass(slots=True)
class SampleData:
    library_features: np.ndarray
    query_features: np.ndarray
    library_ids: list[str]
    query_ids: list[str]
    library_item_numbers: np.ndarray
    query_item_numbers: np.ndarray
    group_indices: np.ndarray
    local_anchor_indices: np.ndarray
    group_labels: list[str]
    local_anchor_labels: list[str]
    truth_primary_indices: np.ndarray
    truth_neighbor_indices: list[list[int]]
    generator_params: dict[str, Any]

    @property
    def dimension(self) -> int:
        return int(self.library_features.shape[1])

    @property
    def library_size(self) -> int:
        return int(self.library_features.shape[0])

    @property
    def query_count(self) -> int:
        return int(self.query_features.shape[0])

    def manifest(self) -> dict[str, Any]:
        return {
            "generator": "deterministic_hierarchical_appearance_generator",
            "schema_version": 1,
            "distance_metric": "squared_l2",
            "library_ids": self.library_ids,
            "query_ids": self.query_ids,
            "library_item_numbers": self.library_item_numbers.tolist(),
            "query_item_numbers": self.query_item_numbers.tolist(),
            "group_labels": self.group_labels,
            "local_anchor_labels": self.local_anchor_labels,
            "group_indices": self.group_indices.tolist(),
            "local_anchor_indices": self.local_anchor_indices.tolist(),
            "truth_primary_item_indices": self.truth_primary_indices.tolist(),
            "truth_primary_item_ids": [
                self.library_ids[int(index)] for index in self.truth_primary_indices
            ],
            "truth_neighbor_indices": self.truth_neighbor_indices,
            "truth_neighbor_ids": [
                [self.library_ids[int(index)] for index in neighbors]
                for neighbors in self.truth_neighbor_indices
            ],
            "generator_params": self.generator_params,
        }

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        manifest_path = path.with_suffix(".manifest.json")
        write_json(manifest_path, self.manifest())
        flat_truth = np.asarray(
            [index for neighbors in self.truth_neighbor_indices for index in neighbors],
            dtype=np.int64,
        )
        truth_offsets = np.asarray(
            [0] + [len(neighbors) for neighbors in self.truth_neighbor_indices], dtype=np.int64
        )
        truth_offsets = np.cumsum(truth_offsets, dtype=np.int64)
        save_npz(
            path,
            library_features=self.library_features.astype(np.float64, copy=False),
            query_features=self.query_features.astype(np.float64, copy=False),
            library_ids=np.asarray(self.library_ids),
            query_ids=np.asarray(self.query_ids),
            library_item_numbers=self.library_item_numbers.astype(np.int64),
            query_item_numbers=self.query_item_numbers.astype(np.int64),
            group_indices=self.group_indices.astype(np.int64),
            local_anchor_indices=self.local_anchor_indices.astype(np.int64),
            truth_primary_indices=self.truth_primary_indices.astype(np.int64),
            truth_neighbor_flat=flat_truth,
            truth_neighbor_offsets=truth_offsets,
            manifest_json=np.asarray(json.dumps(self.manifest(), ensure_ascii=False, sort_keys=True)),
        )
        return path


def make_item_ids(count: int, prefix: str) -> list[str]:
    width = max(6, len(str(max(count, 1))))
    return [f"{prefix}_{index + 1:0{width}d}" for index in range(count)]


def generate_sample(config: Config) -> SampleData:
    """Generate grouped vectors and queries derived from known source items.

    The hierarchy is group center -> local appearance anchor -> catalog item.
    Each query is a low-noise variant of a spread-out catalog source, and all
    items sharing its local anchor form the embedded same-source truth set.
    """
    config.validate()
    n_library = int(config.library_size)
    n_query = int(config.query_count)
    dimension = int(config.dimension)
    n_groups = int(config.group_count)
    anchors_per_group = int(config.local_anchors_per_group)
    n_anchors = n_groups * anchors_per_group

    rng = np.random.default_rng(int(config.sample_seed))

    group_indices = np.arange(n_library, dtype=np.int64) % n_groups
    within_group_anchor = (np.arange(n_library, dtype=np.int64) // n_groups) % anchors_per_group
    local_anchor_indices = group_indices * anchors_per_group + within_group_anchor

    group_centers = rng.normal(
        loc=0.0, scale=float(config.group_center_scale), size=(n_groups, dimension)
    )
    anchor_offsets = rng.normal(
        loc=0.0, scale=float(config.anchor_spread), size=(n_anchors, dimension)
    )
    item_noise = rng.normal(loc=0.0, scale=float(config.noise_scale), size=(n_library, dimension))
    library_features = (
        group_centers[group_indices]
        + anchor_offsets[local_anchor_indices]
        + item_noise
    )

    if n_query <= n_library:
        source_indices = np.linspace(0, n_library - 1, n_query, dtype=np.int64)
    else:
        source_indices = np.arange(n_query, dtype=np.int64) % n_library

    query_noise_scale = float(config.noise_scale) * float(config.query_noise_factor)
    query_noise = rng.normal(loc=0.0, scale=query_noise_scale, size=(n_query, dimension))
    query_features = library_features[source_indices] + query_noise

    library_item_numbers = np.arange(1, n_library + 1, dtype=np.int64)
    query_item_numbers = np.arange(1, n_query + 1, dtype=np.int64)
    library_ids = make_item_ids(n_library, "LIB")
    query_ids = make_item_ids(n_query, "QRY")
    group_labels = [f"GROUP_{group + 1:02d}" for group in range(n_groups)]
    local_anchor_labels = [f"ANCHOR_{anchor + 1:03d}" for anchor in range(n_anchors)]

    truth_neighbor_indices: list[list[int]] = []
    for source_index in source_indices:
        anchor = int(local_anchor_indices[int(source_index)])
        neighbors = np.flatnonzero(local_anchor_indices == anchor).astype(np.int64)
        truth_neighbor_indices.append([int(index) for index in neighbors])

    params = {
        "seed": int(config.sample_seed),
        "dimension": dimension,
        "library_size": n_library,
        "query_count": n_query,
        "group_count": n_groups,
        "local_anchors_per_group": anchors_per_group,
        "group_center_scale": float(config.group_center_scale),
        "anchor_spread": float(config.anchor_spread),
        "noise_scale": float(config.noise_scale),
        "query_noise_factor": float(config.query_noise_factor),
        "query_noise_scale": query_noise_scale,
        "construction": "group_center_plus_anchor_plus_item_noise_then_query_variant",
    }

    return SampleData(
        library_features=library_features.astype(np.float64, copy=False),
        query_features=query_features.astype(np.float64, copy=False),
        library_ids=library_ids,
        query_ids=query_ids,
        library_item_numbers=library_item_numbers,
        query_item_numbers=query_item_numbers,
        group_indices=group_indices,
        local_anchor_indices=local_anchor_indices,
        group_labels=group_labels,
        local_anchor_labels=local_anchor_labels,
        truth_primary_indices=source_indices,
        truth_neighbor_indices=truth_neighbor_indices,
        generator_params=params,
    )


def load_sample(path: str | Path) -> SampleData:
    """Load a sample written by :func:`generate_sample`."""
    path = Path(path)
    with np.load(path, allow_pickle=False) as archive:
        manifest = json.loads(str(archive["manifest_json"]))
        offsets = archive["truth_neighbor_offsets"].astype(np.int64)
        flat = archive["truth_neighbor_flat"].astype(np.int64)
        truth_neighbor_indices = [
            [int(index) for index in flat[offsets[index] : offsets[index + 1]]]
            for index in range(len(offsets) - 1)
        ]
        return SampleData(
            library_features=archive["library_features"],
            query_features=archive["query_features"],
            library_ids=[str(value) for value in archive["library_ids"]],
            query_ids=[str(value) for value in archive["query_ids"]],
            library_item_numbers=archive["library_item_numbers"],
            query_item_numbers=archive["query_item_numbers"],
            group_indices=archive["group_indices"],
            local_anchor_indices=archive["local_anchor_indices"],
            group_labels=manifest["group_labels"],
            local_anchor_labels=manifest["local_anchor_labels"],
            truth_primary_indices=archive["truth_primary_indices"],
            truth_neighbor_indices=truth_neighbor_indices,
            generator_params=manifest["generator_params"],
        )
