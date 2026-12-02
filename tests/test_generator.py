from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from buoy_diag.generator import generate_batch


def _manifest_hashes(dataset_dir: Path):
    with (dataset_dir / "dataset.json").open("r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    return manifest, [(frame["frame_sha256"], frame["glare_mask_sha256"]) for frame in manifest["frames"]]


def test_fixed_seed_generator_is_byte_reproducible(tmp_path):
    first = tmp_path / "a"
    second = tmp_path / "b"
    common = dict(seed=77, scenario="stable", frames=6, fps=2.0, buoy_id="TEST-BUOY", batch_id="TEST-S77")
    manifest_a = generate_batch(first, **common)
    manifest_b = generate_batch(second, **common)
    hashes_a = [(item["frame_sha256"], item["glare_mask_sha256"]) for item in manifest_a["frames"]]
    hashes_b = [(item["frame_sha256"], item["glare_mask_sha256"]) for item in manifest_b["frames"]]
    assert hashes_a == hashes_b
    assert len(hashes_a) == 6
    assert (first / "dataset.json").read_bytes() == (second / "dataset.json").read_bytes()
    for index in range(6):
        image_path = first / f"frames/frame_{index:04d}.png"
        mask_path = first / f"glare_masks/frame_{index:04d}.png"
        assert image_path.exists() and mask_path.exists()
        with Image.open(image_path) as image:
            assert image.mode == "L"
            assert image.size == (640, 480)
        with Image.open(mask_path) as mask:
            assert mask.mode == "L"


def test_generator_manifest_contains_truth_calibration_and_features(tmp_path):
    manifest = generate_batch(
        tmp_path / "batch",
        seed=19,
        scenario="yaw_wrap",
        frames=7,
        batch_id="WRAP-19",
    )
    assert set(manifest["calibration"]) >= {"fx", "fy", "cx", "cy", "k1", "k2"}
    assert manifest["truth"]["pose_units"] == "degrees"
    for frame in manifest["frames"]:
        assert len(frame["features_undistorted"]) == 5
        assert len(frame["features_distorted"]) == 5
        assert len(frame["control_points"]) == 14
        assert sum(1 for point in frame["control_points"] if str(point["id"]).startswith("G")) == 9
        assert frame["glare_coverage"]["frame_fraction"] >= 0
        assert frame["pose"]["yaw_deg"] >= -180.0
        assert "yaw_unwrapped_deg" in frame["pose"]
