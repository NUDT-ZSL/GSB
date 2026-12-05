from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from calligraphy_pipeline.acceptance import run_acceptance
from calligraphy_pipeline.config import load_config
from calligraphy_pipeline.errors import MaskValidationError
from calligraphy_pipeline.pipeline import run_analysis
from calligraphy_pipeline.sample import load_sample, validate_binary_mask
from calligraphy_pipeline.synthetic import generate_sample
from calligraphy_pipeline.texture import estimate_texture


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def config():
    return load_config(ROOT / "config" / "sample_config.json")


@pytest.fixture(scope="module")
def sample(config):
    sample_dir = generate_sample(config)
    return load_sample(sample_dir)


def test_generation_is_deterministic(config):
    first = generate_sample(config)
    manifest_first = json.loads((first / "sample_manifest.json").read_text(encoding="utf-8"))
    second = generate_sample(config)
    manifest_second = json.loads((second / "sample_manifest.json").read_text(encoding="utf-8"))
    assert manifest_first["layer_fingerprints"] == manifest_second["layer_fingerprints"]


def test_sample_arrays_and_order_truth(sample):
    assert sample.scan.shape == (512, 512)
    assert sample.paper.shape == sample.fiber.shape == sample.ink.shape == sample.scan.shape
    assert sample.stroke_masks.shape == (6, 512, 512)
    assert set(np.unique(sample.stroke_masks).tolist()) == {0, 1}
    assert set(np.unique(sample.bleed_mask).tolist()) == {0, 1}
    assert sample.ground_truth["order_truth"]["expected_reversed_stroke_ids"] == [3]


def test_mask_label_error_reports_layer_and_coordinate():
    invalid = np.array([[0, 2], [1, 1]], dtype=np.uint8)
    with pytest.raises(MaskValidationError) as exc_info:
        validate_binary_mask(invalid, "stroke_masks")
    error = exc_info.value
    assert error.code == "E_MASK"
    assert error.details["layer"] == "stroke_masks"
    assert error.details["coordinate"] == {"row": 0, "col": 1}
    assert error.details["value"] == 2


def test_loader_rejects_shape_mismatch(tmp_path: Path):
    bundle = tmp_path / "bad_bundle.npz"
    np.savez_compressed(
        bundle,
        paper_layer=np.zeros((512, 512), dtype=np.uint8),
        fiber_layer=np.zeros((511, 512), dtype=np.uint8),
        ink_layer=np.zeros((512, 512), dtype=np.uint8),
        scan=np.zeros((512, 512), dtype=np.uint8),
        stroke_masks=np.zeros((1, 512, 512), dtype=np.uint8),
        bleed_boundary_mask=np.zeros((512, 512), dtype=np.uint8),
        stroke_order=np.array([1], dtype=np.int64),
    )
    with pytest.raises(MaskValidationError) as exc_info:
        load_sample(bundle)
    assert exc_info.value.code == "E_MASK"
    assert exc_info.value.details["layer"] == "fiber_layer"


def test_texture_estimation_recovers_truth(config, sample):
    estimate = estimate_texture(sample.scan, config.raw["analysis"])
    assert estimate["status"] == "OK"
    assert abs(estimate["period_px"] - 17.5) <= config.raw["acceptance"]["period_error_px_max"]
    direction_error = abs((estimate["direction_deg"] - 28.0 + 90.0) % 180.0 - 90.0)
    assert direction_error <= config.raw["acceptance"]["direction_error_deg_max"]
    assert estimate["spectrum"]["radial_profile"]
    assert estimate["spectrum"]["angular_profile"]
    assert estimate["spectrum"]["top_bins"]


def test_low_texture_returns_code_without_period(config):
    flat = np.full((256, 256), 218, dtype=np.uint8)
    estimate = estimate_texture(flat, config.raw["analysis"])
    assert estimate["status"] == "E_LOWTEXTURE"
    assert estimate["code"] == "E_LOWTEXTURE"
    assert estimate["period_px"] is None
    assert estimate["direction_deg"] is None
    assert "退化" in estimate["reason"] or "低于" in estimate["reason"]


def test_end_to_end_pipeline_acceptance_and_incremental(config, sample, tmp_path: Path):
    output_dir = tmp_path / "results"
    result = run_analysis(config, sample, output_dir, write=True)
    acceptance = run_acceptance(config, config.sample_dir, output_dir)

    assert acceptance["status"] == "PASS"
    assert result["monotone"]["status"] == "OK"
    assert result["order"]["reversed_stroke_ids"] == [3]
    assert result["incremental"]["consistent"] is True
    assert result["incremental"]["comparison"]["consistent"] is True
    assert result["replay"]["ledger_matches"] is True

    ledger_path = output_dir / "ledger" / "ledger.json"
    assert ledger_path.exists()
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert len(ledger["rows"]) == 6
    assert sum(row["global_contribution_share"] for row in ledger["rows"]) == pytest.approx(1.0, abs=1e-6)
    assert (output_dir / "report.html").exists()
    assert (output_dir / "outputs" / "stroke_review" / "stroke_03_review.png").exists()

    second_output = tmp_path / "results_replay"
    second_result = run_analysis(config, sample, second_output, write=True)
    second_ledger = json.loads((second_output / "ledger" / "ledger.json").read_text(encoding="utf-8"))
    assert second_ledger["canonical_sha256"] == ledger["canonical_sha256"]
    assert second_result["incremental"]["consistent"] is True
