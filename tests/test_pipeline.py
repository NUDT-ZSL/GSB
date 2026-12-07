from __future__ import annotations

import copy

import numpy as np
import pytest

from landscape_texture.conditions import build_conditions
from landscape_texture.errors import BusinessError
from landscape_texture.generator import generate_analytic_sample, generate_occluder_sample, generate_regular_sample
from landscape_texture.latent import generate_latents
from landscape_texture.pipeline import modify_vegetation_entry, run_full, run_incremental_comparison
from landscape_texture.schema import validate_sample
from landscape_texture.storage import read_run, verify_run


def _four_view_analytic_sample() -> dict:
    sample = generate_analytic_sample()
    overhead = sample["cameras"][0]
    for camera_id, name in [("front", "正视"), ("left_oblique", "左斜"), ("right_oblique", "右斜")]:
        camera = copy.deepcopy(overhead)
        camera["id"] = camera_id
        camera["name"] = name
        sample["cameras"].append(camera)
    return sample


def test_analytic_condition_and_reprojection(tmp_path):
    sample = generate_analytic_sample()
    result = run_full(sample, tmp_path / "run", verify_after=True)
    record = result["condition_set"]["records"][0]

    assert record["aspect_deg"] == pytest.approx(90.0, abs=1e-9)
    assert record["aspect_component"][0] == pytest.approx(1.0, abs=1e-9)
    assert abs(record["aspect_component"][1]) < 1e-12
    assert record["sun_azimuth_deg"] == pytest.approx(90.0, abs=1e-9)
    assert record["sun_component"][0] == pytest.approx(1.0, abs=1e-9)
    assert record["vegetation_density"] == 1.0

    expected = np.full((4, 4, 3), [42, 110, 64], dtype=np.uint8)
    assert np.array_equal(result["atlas_rgb"], expected)
    assert np.array_equal(result["views"]["overhead"]["rgb_texture"], expected)
    assert result["manifest"]["file_count"] > 20
    assert result["verification"]["integrity_ok"] is True

    bundle = read_run(tmp_path / "run")
    assert np.array_equal(bundle["atlas_rgb"], expected)
    assert bundle["consistency_report"]["views"][0]["view_id"] == "overhead"


def test_condition_encoding_is_bitwise_deterministic():
    first = build_conditions(generate_analytic_sample())
    second = build_conditions(generate_analytic_sample())
    assert np.array_equal(first["vectors"], second["vectors"])
    assert first["records"] == second["records"]


def test_latent_generation_is_bitwise_deterministic():
    condition_set = build_conditions(generate_analytic_sample())
    first, first_steps, _ = generate_latents(condition_set, seed=123, steps=5)
    second, second_steps, _ = generate_latents(condition_set, seed=123, steps=5)
    assert np.array_equal(first, second)
    assert first_steps == second_steps
    assert first.shape == (1, 8)


def test_incremental_update_matches_full_for_local_change(tmp_path):
    base_sample = _four_view_analytic_sample()
    base_dir = tmp_path / "base"
    run_full(base_sample, base_dir, verify_after=True)

    modified_sample = modify_vegetation_entry(base_sample, "V_ANALYTIC_SINGLE", density=0.72)
    modified_path = tmp_path / "modified.json"
    from landscape_texture.schema import write_json

    write_json(modified_path, modified_sample)
    incremental_dir = tmp_path / "incremental"
    full_dir = tmp_path / "full"
    outcome = run_incremental_comparison(base_dir, modified_path, incremental_dir, full_dir)
    comparison = outcome["comparison"]

    assert comparison["regenerated_block_count"] == 1
    assert comparison["affected_block_ids"] == ["B00000"]
    assert comparison["total_inconsistent_pixels"] == 0
    assert comparison["exact_match"] is True
    assert verify_run(incremental_dir, check_pixels=False)["integrity_ok"] is True


@pytest.mark.parametrize(
    ("mutator", "code"),
    [
        (lambda sample: sample["terrain"].__setitem__("aspect", None), "LT-E1001"),
        (
            lambda sample: (
                sample["vegetation"][0].pop("bounds", None),
                sample["vegetation"][0].pop("shape", None),
                sample["vegetation"][0].__setitem__("x", 999.0),
                sample["vegetation"][0].__setitem__("y", 2.0),
            ),
            "LT-E1002",
        ),
        (lambda sample: sample["cameras"][0].__setitem__("intrinsic_matrix", [[1, 2], [3, 4]]), "LT-E1003"),
    ],
)
def test_business_error_codes(mutator, code):
    sample = generate_analytic_sample()
    mutator(sample)
    with pytest.raises(BusinessError) as exc_info:
        validate_sample(sample)
    assert exc_info.value.code == code
    assert exc_info.value.message


def test_generated_samples_support_two_required_scales():
    regular = generate_regular_sample(seed=20261208)
    occluder = generate_occluder_sample(seed=20261208)
    assert regular["block_grid"] == [60, 60]
    assert regular["block_grid"][0] * regular["block_grid"][1] >= 1000
    assert len(regular["cameras"]) == 4
    assert len(regular["vegetation"]) > 100
    assert np.asarray(regular["terrain"]["elevation"]).shape == (240, 240)
    assert np.asarray(regular["terrain"]["aspect"]).shape == (240, 240)

    assert occluder["block_grid"] == [24, 24]
    assert len(occluder["cameras"]) == 4
    assert len(occluder["occluders"]) >= 1
    assert any(item["id"] == "OCC_PAVILION_BODY" for item in occluder["occluders"])

    again = generate_regular_sample(seed=20261208)
    assert regular == again
