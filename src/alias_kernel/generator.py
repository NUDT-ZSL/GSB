from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np

from .models import Dataset, DatasetConfig, GroupSpec, SparseCSR


def _sparsity(samples: int, features: int, nnz: int) -> float:
    cells = samples * features
    if cells == 0:
        return 1.0
    return 1.0 - nnz / cells


def _aliases(group_id: str, count: int) -> tuple[str, ...]:
    return tuple(f"{group_id}-alias-{index:02d}" for index in range(count))


def _make_spec(
    group_id: str,
    samples: int,
    features: int,
    aliases: int,
    nnz: int,
    distribution: str = "uniform",
    distribution_params: Mapping[str, Any] | None = None,
) -> GroupSpec:
    return GroupSpec(
        group_id=group_id,
        samples=samples,
        features=features,
        alias_names=_aliases(group_id, aliases),
        nnz=nnz,
        sparsity=_sparsity(samples, features, nnz),
        distribution=distribution,
        distribution_params=dict(distribution_params or {}),
    )


DEFAULT_DATASET_CONFIG = DatasetConfig(
    seed=20261207,
    value_scale=0.4,
    groups=(
        _make_spec(
            "g00_medium_dense",
            320,
            192,
            12,
            19661,
            "uniform",
        ),
        _make_spec(
            "g01_sparse_block",
            256,
            256,
            16,
            1024,
            "row_clustered",
            {"row_fraction": 0.35},
        ),
        _make_spec(
            "g02_tiny_merge_a",
            12,
            128,
            8,
            300,
            "uniform",
        ),
        _make_spec(
            "g03_tiny_merge_b",
            20,
            96,
            6,
            600,
            "column_hotspot",
            {"column_fraction": 0.35},
        ),
        _make_spec(
            "g04_empty_boundary",
            0,
            64,
            4,
            0,
            "empty",
        ),
        _make_spec(
            "g05_extreme_sparse",
            48,
            512,
            20,
            3,
            "uniform",
        ),
        _make_spec(
            "g06_wide_sparse",
            96,
            768,
            10,
            4608,
            "blockwise",
            {"row_fraction": 0.5, "column_fraction": 0.5},
        ),
        _make_spec(
            "g07_large_dense",
            640,
            384,
            24,
            73728,
            "uniform",
        ),
    ),
)


def _distribution_metadata(
    spec: GroupSpec, rng: np.random.Generator
) -> dict[str, Any]:
    params = dict(spec.distribution_params)
    if spec.distribution == "uniform":
        return {"strategy": "uniform", "params": {}}
    if spec.distribution == "row_clustered":
        fraction = float(params.get("row_fraction", 0.35))
        return {"strategy": "row_clustered", "params": {"row_fraction": fraction}}
    if spec.distribution == "column_hotspot":
        fraction = float(params.get("column_fraction", 0.30))
        return {
            "strategy": "column_hotspot",
            "params": {"column_fraction": fraction},
        }
    if spec.distribution == "blockwise":
        return {
            "strategy": "blockwise",
            "params": {
                "row_fraction": float(params.get("row_fraction", 0.5)),
                "column_fraction": float(params.get("column_fraction", 0.5)),
            },
        }
    if spec.distribution == "empty":
        return {"strategy": "empty", "params": {}}
    raise ValueError(
        f"{spec.group_id}: unsupported distribution {spec.distribution!r}; "
        "expected uniform, row_clustered, column_hotspot, blockwise, or empty"
    )


def _candidate_cells(spec: GroupSpec) -> np.ndarray:
    rows, cols = spec.samples, spec.features
    if rows == 0 or cols == 0:
        return np.empty(0, dtype=np.int64)
    if spec.distribution == "uniform":
        return np.arange(rows * cols, dtype=np.int64)
    if spec.distribution == "row_clustered":
        fraction = float(spec.distribution_params.get("row_fraction", 0.35))
        active_rows = max(1, int(np.ceil(rows * fraction)))
        return np.arange(active_rows * cols, dtype=np.int64)
    if spec.distribution == "column_hotspot":
        fraction = float(spec.distribution_params.get("column_fraction", 0.30))
        active_cols = max(1, int(np.ceil(cols * fraction)))
        candidate_rows = np.arange(rows, dtype=np.int64)[:, None]
        candidate_cols = np.arange(active_cols, dtype=np.int64)[None, :]
        return (candidate_rows * cols + candidate_cols).reshape(-1)
    if spec.distribution == "blockwise":
        row_fraction = float(spec.distribution_params.get("row_fraction", 0.5))
        col_fraction = float(spec.distribution_params.get("column_fraction", 0.5))
        active_rows = max(1, int(np.ceil(rows * row_fraction)))
        active_cols = max(1, int(np.ceil(cols * col_fraction)))
        candidate_rows = np.arange(active_rows, dtype=np.int64)[:, None]
        candidate_cols = np.arange(active_cols, dtype=np.int64)[None, :]
        return (candidate_rows * cols + candidate_cols).reshape(-1)
    if spec.distribution == "empty":
        return np.empty(0, dtype=np.int64)
    raise ValueError(
        f"{spec.group_id}: unsupported distribution {spec.distribution!r}"
    )


def _generate_feature_matrix(
    spec: GroupSpec, rng: np.random.Generator, value_scale: float
) -> SparseCSR:
    if spec.samples < 0 or spec.features < 0:
        raise ValueError(f"{spec.group_id}: matrix dimensions must be nonnegative")
    cells = spec.samples * spec.features
    if spec.nnz < 0 or spec.nnz > cells:
        raise ValueError(
            f"{spec.group_id}: nnz={spec.nnz} is outside [0, {cells}]"
        )
    if spec.distribution == "empty" and spec.nnz != 0:
        raise ValueError(f"{spec.group_id}: empty distribution requires nnz=0")

    candidates = _candidate_cells(spec)
    if spec.nnz > candidates.size:
        raise ValueError(
            f"{spec.group_id}: nnz={spec.nnz} exceeds {candidates.size} cells "
            f"available under {spec.distribution!r}"
        )
    if spec.nnz == 0:
        return SparseCSR.empty(spec.samples, spec.features)

    positions = np.sort(rng.choice(candidates, size=spec.nnz, replace=False))
    frequencies = np.sort(
        rng.uniform(0.5 * value_scale, 1.5 * value_scale, size=spec.nnz)
    )
    row_indices = positions // spec.features
    col_indices = positions % spec.features
    counts = np.bincount(row_indices, minlength=spec.samples)
    indptr = np.empty(spec.samples + 1, dtype=np.int64)
    indptr[0] = 0
    np.cumsum(counts, out=indptr[1:])
    return SparseCSR(
        (spec.samples, spec.features),
        frequencies.astype(np.float64),
        col_indices.astype(np.int64),
        indptr,
    )


def _generate_weights(
    spec: GroupSpec, rng: np.random.Generator, value_scale: float
) -> np.ndarray:
    return rng.normal(
        loc=0.0,
        scale=value_scale,
        size=(spec.features, spec.aliases),
    ).astype(np.float64)


def dataset_fingerprint(config: DatasetConfig, dataset: Dataset) -> str:
    digest = hashlib.sha256()
    encoded = json.dumps(
        config.to_dict(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    digest.update(len(encoded).to_bytes(8, "little"))
    digest.update(encoded)
    for spec in config.groups:
        features = dataset.features.get(spec.group_id)
        weights = dataset.weights.get(spec.group_id)
        digest.update(spec.group_id.encode("utf-8"))
        if features is not None:
            for name in ("data", "indices", "indptr"):
                array = np.asarray(getattr(features, name), dtype=None)
                digest.update(name.encode("ascii"))
                digest.update(array.astype("<f8" if name == "data" else "<i8").tobytes())
        else:
            digest.update(b"<missing-features>")
        if weights is not None:
            digest.update(b"weights")
            digest.update(np.asarray(weights, dtype="<f8").tobytes())
        else:
            digest.update(b"<missing-weights>")
    return digest.hexdigest()


def generate_dataset(config: DatasetConfig = DEFAULT_DATASET_CONFIG) -> Dataset:
    """Generate input matrices deterministically from the declared seed."""
    features: dict[str, SparseCSR | None] = {}
    weights: dict[str, np.ndarray | None] = {}
    metadata: dict[str, Any] = {"groups": {}}
    for index, spec in enumerate(config.groups):
        if spec.cells:
            actual_sparsity = _sparsity(spec.samples, spec.features, spec.nnz)
            if not np.isclose(spec.sparsity, actual_sparsity, rtol=0.0, atol=1e-12):
                raise ValueError(
                    f"{spec.group_id}: declared sparsity {spec.sparsity} does not "
                    f"match nnz/size ({actual_sparsity})"
                )
        feature_rng = np.random.default_rng(
            np.random.SeedSequence([int(config.seed), index, 0x5846])
        )
        weight_rng = np.random.default_rng(
            np.random.SeedSequence([int(config.seed), index, 0x5746])
        )
        distribution = _distribution_metadata(spec, feature_rng)
        features[spec.group_id] = _generate_feature_matrix(
            spec, feature_rng, config.value_scale
        )
        weights[spec.group_id] = _generate_weights(
            spec, weight_rng, config.value_scale
        )
        metadata["groups"][spec.group_id] = {
            "distribution": distribution,
            "feature_sequence": [int(config.seed), index, 0x5846],
            "weight_sequence": [int(config.seed), index, 0x5746],
            "nnz": features[spec.group_id].nnz if features[spec.group_id] else 0,
        }

    dataset = Dataset(
        config=config,
        features=features,
        weights=weights,
        generation_metadata=metadata,
    )
    dataset.fingerprint = dataset_fingerprint(config, dataset)
    return dataset


def _array_prefix(index: int) -> str:
    return f"g{index:03d}"


def save_dataset_bundle(
    dataset: Dataset, output_dir: str | os.PathLike[str]
) -> dict[str, str]:
    """Persist arrays and a manifest. Reruns with the same seed are byte-stable."""
    path = Path(output_dir)
    path.mkdir(parents=True, exist_ok=True)
    arrays: dict[str, np.ndarray] = {
        "meta_fingerprint": np.asarray(dataset.fingerprint),
        "meta_config_json": np.asarray(
            json.dumps(
                dataset.config.to_dict(),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        ),
    }
    manifest_groups: list[dict[str, Any]] = []
    for index, spec in enumerate(dataset.specs):
        prefix = _array_prefix(index)
        features = dataset.features.get(spec.group_id)
        weights = dataset.weights.get(spec.group_id)
        if features is not None:
            arrays[f"{prefix}_x_data"] = features.data
            arrays[f"{prefix}_x_indices"] = features.indices
            arrays[f"{prefix}_x_indptr"] = features.indptr
            arrays[f"{prefix}_x_shape"] = np.asarray(features.shape, dtype=np.int64)
        if weights is not None:
            arrays[f"{prefix}_w"] = weights
        manifest_groups.append(
            {
                "index": index,
                "prefix": prefix,
                "group_id": spec.group_id,
                "spec": spec.to_dict(),
                "has_features": features is not None,
                "has_weights": weights is not None,
            }
        )

    arrays_path = path / "dataset.npz"
    tmp_path = path / ".dataset.npz.tmp"
    with tmp_path.open("wb") as handle:
        np.savez_compressed(handle, **arrays)
    tmp_path.replace(arrays_path)
    manifest = {
        "schema_version": 1,
        "fingerprint": dataset.fingerprint,
        "config": dataset.config.to_dict(),
        "groups": manifest_groups,
        "generation_metadata": dataset.generation_metadata,
    }
    manifest_path = path / "input_manifest.json"
    tmp_manifest = path / ".input_manifest.json.tmp"
    tmp_manifest.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    tmp_manifest.replace(manifest_path)
    return {
        "dataset_path": str(arrays_path),
        "manifest_path": str(manifest_path),
        "fingerprint": dataset.fingerprint,
    }


def load_dataset_bundle(
    manifest_path: str | os.PathLike[str],
    arrays_path: str | os.PathLike[str] | None = None,
) -> Dataset:
    """Load a saved bundle and preserve missing groups for later validation."""
    manifest_file = Path(manifest_path)
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    dataset_file = (
        Path(arrays_path)
        if arrays_path is not None
        else manifest_file.parent / "dataset.npz"
    )
    config = DatasetConfig.from_dict(manifest["config"])
    features: dict[str, SparseCSR | None] = {}
    weights: dict[str, np.ndarray | None] = {}
    with np.load(dataset_file, allow_pickle=False) as archive:
        for group in manifest["groups"]:
            spec = GroupSpec.from_dict(group["spec"])
            prefix = group["prefix"]
            x_shape_key = f"{prefix}_x_shape"
            required = [
                f"{prefix}_x_data",
                f"{prefix}_x_indices",
                f"{prefix}_x_indptr",
                x_shape_key,
                f"{prefix}_w",
            ]
            if all(key in archive for key in required):
                shape = tuple(int(value) for value in archive[x_shape_key])
                features[spec.group_id] = SparseCSR(
                    (shape[0], shape[1]),
                    archive[f"{prefix}_x_data"],
                    archive[f"{prefix}_x_indices"],
                    archive[f"{prefix}_x_indptr"],
                )
                weights[spec.group_id] = np.asarray(
                    archive[f"{prefix}_w"], dtype=np.float64
                )
            else:
                features[spec.group_id] = None
                weights[spec.group_id] = None
    dataset = Dataset(
        config=config,
        features=features,
        weights=weights,
        fingerprint=str(manifest.get("fingerprint", "")),
        generation_metadata=dict(manifest.get("generation_metadata", {})),
    )
    return dataset


def assert_reproducible(
    config: DatasetConfig = DEFAULT_DATASET_CONFIG,
) -> None:
    """Raise if two independent generations do not produce identical payloads."""
    first = generate_dataset(config)
    second = generate_dataset(config)
    if first.fingerprint != second.fingerprint:
        raise AssertionError("dataset fingerprints differ across identical runs")
    for spec in config.groups:
        first_features = first.features[spec.group_id]
        second_features = second.features[spec.group_id]
        if first_features is None or second_features is None:
            if first_features is not second_features:
                raise AssertionError(
                    f"{spec.group_id}: feature availability differs"
                )
        else:
            for name in ("data", "indices", "indptr"):
                if not np.array_equal(
                    getattr(first_features, name), getattr(second_features, name)
                ):
                    raise AssertionError(
                        f"{spec.group_id}: feature {name} differs"
                    )
            if first_features.shape != second_features.shape:
                raise AssertionError(f"{spec.group_id}: feature shape differs")
        if not np.array_equal(
            first.weights[spec.group_id], second.weights[spec.group_id]
        ):
            raise AssertionError(f"{spec.group_id}: weights differ")


def iter_valid_specs(dataset: Dataset) -> Iterable[GroupSpec]:
    for spec in dataset.specs:
        if spec.group_id in dataset.features:
            yield spec
