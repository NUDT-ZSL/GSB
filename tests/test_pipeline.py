from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from chip_inspector.config import apply_cli_sets, load_config
from chip_inspector.generator import generate_dataset
from chip_inspector.io_utils import read_png_gray, sha256_file
from chip_inspector.pipeline import process_dataset


@pytest.fixture(scope="session")
def dataset(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("dataset")
    generate_dataset(root, seed=20261130, sample_count=3)
    return root


def _image_hashes(checklist: dict) -> dict[str, dict[str, str]]:
    return {
        sample["sample_id"]: sample["image_hashes"]
        for sample in checklist["samples"]
    }


def test_generator_is_fixed_seed_deterministic(tmp_path: Path) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    generate_dataset(first, seed=12345, sample_count=2)
    generate_dataset(second, seed=12345, sample_count=2)
    for relative in (
        "layout.json",
        "manifest.json",
        "samples/sample_0001/raw.png",
        "samples/sample_0001/reference.png",
        "samples/sample_0001/gain_truth.npy",
        "samples/sample_0001/truth.json",
        "samples/sample_0001/truth_arrays.npz",
    ):
        assert sha256_file(first / relative) == sha256_file(second / relative)


def test_full_pipeline_passes_and_persists(
    dataset: Path, tmp_path: Path
) -> None:
    output = tmp_path / "outputs"
    result = process_dataset(dataset, output, load_config(None), force=True)
    assert result["exit_code"] == 0
    assert result["checklist"]["status"] == "pass"
    assert result["checklist"]["review_ready_count"] == 3
    for sample in result["checklist"]["samples"]:
        sample_dir = output / "samples" / sample["sample_id"]
        for name in (
            "display.png",
            "corrected.png",
            "params.json",
            "verification.json",
            "contour_outliers.json",
            "run.json",
        ):
            assert (sample_dir / name).exists()
        verification = json.loads(
            (sample_dir / "verification.json").read_text(encoding="utf-8")
        )
        assert verification["review_ready"] is True
        assert verification["vignetting"]["background_nonuniformity_reduction"] >= 0.30
        assert verification["denoise"]["flat_residual_noise_after"] <= 0.012
        assert verification["geometry"]["marker_residual_rms_px"] <= 1.0
        assert verification["contours"]["outlier_structure_count"] == 0
        assert verification["deconvolution"]["estimation_execution_separated"] is True

    rerun = process_dataset(dataset, output, load_config(None), force=False)
    assert rerun["incremental"]["processed"] == []
    assert len(rerun["incremental"]["reused"]) == 3
    assert rerun["incremental"]["reused_samples_byte_identical"] is True


def test_same_image_force_rerun_is_byte_identical(
    dataset: Path, tmp_path: Path
) -> None:
    output = tmp_path / "outputs"
    first = process_dataset(dataset, output, load_config(None), force=True)
    first_hashes = _image_hashes(first["checklist"])
    second = process_dataset(dataset, output, load_config(None), force=True)
    second_hashes = _image_hashes(second["checklist"])
    assert first_hashes == second_hashes
    for sample_id in first_hashes:
        assert first_hashes[sample_id]["display.png"] == second_hashes[sample_id][
            "display.png"
        ]
        assert first_hashes[sample_id]["corrected.png"] == second_hashes[sample_id][
            "corrected.png"
        ]


def test_incremental_override_only_refreshes_target(
    dataset: Path, tmp_path: Path
) -> None:
    output = tmp_path / "outputs"
    config = load_config(None)
    process_dataset(dataset, output, config, force=True)
    before = {
        sample_id: {
            name: sha256_file(output / "samples" / sample_id / name)
            for name in ("display.png", "corrected.png", "verification.json")
        }
        for sample_id in ("sample_0002", "sample_0003")
    }
    changed = apply_cli_sets(
        config, ["sample_0001.deconvolution.iterations_extra=2.0"]
    )
    result = process_dataset(dataset, output, changed, force=False)
    assert result["incremental"]["processed"] == ["sample_0001"]
    assert set(result["incremental"]["reused"]) == {"sample_0002", "sample_0003"}
    assert result["incremental"]["reused_samples_byte_identical"] is True
    for sample_id, expected in before.items():
        for name, digest in expected.items():
            assert (
                sha256_file(output / "samples" / sample_id / name) == digest
            )


def test_out_of_range_parameters_abort_without_display(
    dataset: Path, tmp_path: Path
) -> None:
    output = tmp_path / "failure"
    config = apply_cli_sets(
        load_config(None),
        ["sample_0001.deconvolution.sigma_override=9.0"],
    )
    result = process_dataset(
        dataset,
        output,
        config,
        selected_samples=["sample_0001"],
        force=True,
    )
    assert result["exit_code"] == 3
    sample = result["checklist"]["samples"][0]
    assert sample["status"] == "error"
    assert sample["display_written"] is False
    sample_dir = output / "samples" / "sample_0001"
    assert not (sample_dir / "display.png").exists()
    error = json.loads((sample_dir / "error.json").read_text(encoding="utf-8"))
    assert error["error"]["code"] == "E_DECONV_PARAMS_OUT_OF_RANGE"
    assert error["display_written"] is False


def test_truth_assets_are_complete(dataset: Path) -> None:
    manifest = json.loads((dataset / "manifest.json").read_text(encoding="utf-8"))
    sample = manifest["samples"][0]
    truth = json.loads(
        (dataset / sample["truth"]).read_text(encoding="utf-8")
    )
    arrays = np.load(dataset / sample["truth_arrays"])
    try:
        assert set(truth["markers"]["raw"]) == {"TL", "TR", "BL", "BR"}
        assert len(truth["contours"]) == 7
        assert arrays["gain_truth"].shape == (512, 512)
        assert arrays["flat_mask"].dtype == np.uint8
        assert arrays["ball_labels"].max() == 4
        assert arrays["wire_labels"].max() == 3
    finally:
        arrays.close()
    reference = read_png_gray(dataset / sample["reference"])
    assert reference.shape == (512, 512)

