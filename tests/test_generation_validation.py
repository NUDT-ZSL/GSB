from __future__ import annotations

import tempfile
from dataclasses import replace
from pathlib import Path

import numpy as np

from alias_kernel.generator import (
    DEFAULT_DATASET_CONFIG,
    assert_reproducible,
    generate_dataset,
    load_dataset_bundle,
    save_dataset_bundle,
)
from alias_kernel.models import DatasetConfig
from alias_kernel.validation import validate_dataset


def test_deterministic_generation_and_bundle_round_trip():
    assert_reproducible()
    first = generate_dataset()
    second = generate_dataset(DEFAULT_DATASET_CONFIG)
    assert first.fingerprint == second.fingerprint
    for spec in first.specs:
        assert first.features[spec.group_id].nnz == spec.nnz

    with tempfile.TemporaryDirectory() as tmp:
        save_dataset_bundle(first, tmp)
        loaded = load_dataset_bundle(Path(tmp) / "input_manifest.json")
        assert loaded.fingerprint == first.fingerprint
        assert loaded.config.to_dict() == first.config.to_dict()
        for spec in first.specs:
            assert loaded.features[spec.group_id].nnz == spec.nnz
            np.testing.assert_array_equal(
                loaded.features[spec.group_id].to_dense(),
                first.features[spec.group_id].to_dense(),
            )
            np.testing.assert_array_equal(
                loaded.weights[spec.group_id], first.weights[spec.group_id]
            )
        first_bundle = (Path(tmp) / "dataset.npz").read_bytes()
        first_manifest = (Path(tmp) / "input_manifest.json").read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        save_dataset_bundle(second, tmp)
        second_bundle = (Path(tmp) / "dataset.npz").read_bytes()
        second_manifest = (Path(tmp) / "input_manifest.json").read_bytes()
    assert first_bundle == second_bundle
    assert first_manifest == second_manifest


def test_boundary_samples_are_declared_and_present():
    dataset = generate_dataset()
    validation = validate_dataset(dataset)
    assert validation.errors == []
    stats = {item["group_id"]: item for item in validation.group_stats}
    assert stats["g04_empty_boundary"]["observed_nnz"] == 0
    assert stats["g05_extreme_sparse"]["observed_nnz"] == 3
    row_counts = [
        item["samples"] for item in validation.group_stats if item["samples"] > 0
    ]
    assert max(row_counts) / min(row_counts) > 20


def test_invalid_group_does_not_block_other_groups():
    dataset = generate_dataset()
    bad_id = "g01_sparse_block"
    spec = dataset.spec_map()[bad_id]
    dataset.weights[bad_id] = np.zeros(
        (spec.features + 1, spec.aliases), dtype=np.float64
    )
    validation = validate_dataset(dataset, sparsity_atol=1e-8)
    assert bad_id in validation.invalid_groups
    assert bad_id not in validation.valid_groups
    assert len(validation.valid_groups) == len(dataset.specs) - 1
    weight_error = [
        error
        for error in validation.errors
        if error["code"] == "weight_feature_mismatch"
    ]
    assert weight_error[0]["field_path"] == f"weights[{bad_id}].shape[0]"


def test_duplicate_group_id_and_sparsity_mismatch_are_reported():
    original = DEFAULT_DATASET_CONFIG
    duplicated = original.groups[2]
    config = DatasetConfig(
        seed=original.seed,
        groups=original.groups + (duplicated,),
        value_scale=original.value_scale,
    )
    dataset = generate_dataset(config)
    validation = validate_dataset(dataset)
    codes = {error["code"] for error in validation.errors}
    assert "duplicate_group_id" in codes
    duplicate_paths = {
        error["field_path"]
        for error in validation.errors
        if error["code"] == "duplicate_group_id"
    }
    assert duplicate_paths == {"groups[2].group_id", "groups[8].group_id"}
    assert duplicated.group_id not in validation.valid_groups

    bad_spec = replace(duplicated, sparsity=0.1)
    bad_config = DatasetConfig(
        seed=original.seed,
        groups=(bad_spec,),
        value_scale=original.value_scale,
    )
    with np.testing.assert_raises(ValueError):
        generate_dataset(bad_config)
