"""业务要求 4：固定种子逐步生成、金字塔与越界定位。"""

import numpy as np

from shadow_puppet import generator, samples
from shadow_puppet.parser import parse_pose_text


def _gen(sample, text="抬左臂持刀亮相", seed=7):
    parsed = parse_pose_text(text)
    return generator.generate(
        sample["mask"], sample["coords"], parsed, seed,
        declared_margin=sample["declared_margin"],
    )


def test_pyramid_coarse_to_fine(sample):
    result = _gen(sample)
    sizes = [level.shape[0] for level in result["pyramid"]]
    assert sizes == list(generator.PYRAMID_SIZES)


def test_step_noise_unique_and_deterministic():
    streams = [generator.step_rng(7, step).normal(size=4) for step in range(5)]
    again = [generator.step_rng(7, step).normal(size=4) for step in range(5)]
    for first, second in zip(streams, again):
        assert np.allclose(first, second)
    # 不同步号噪声不同
    assert not np.allclose(streams[0], streams[1])


def test_same_seed_pixel_identical(sample):
    first = _gen(sample, seed=11)
    second = _gen(sample, seed=11)
    assert np.array_equal(first["rgb"], second["rgb"])
    assert np.array_equal(first["labels"], second["labels"])
    assert first["oob"]["entries"] == second["oob"]["entries"]


def test_different_seed_differs(sample):
    first = _gen(sample, seed=1)
    second = _gen(sample, seed=2)
    assert not np.array_equal(first["labels"], second["labels"])


def test_oob_entries_carry_segment(sample):
    result = _gen(sample)
    for entry in result["oob"]["entries"]:
        assert "pixel" in entry and "segment" in entry


def test_structural_overflow_extreme(sample):
    parsed = parse_pose_text("右腿高抬过头")
    parsed["angle_ranges"]["r_hip"] = (165.0, 169.0)
    result = generator.generate(
        sample["mask"], sample["coords"], parsed, 7,
        declared_margin=sample["declared_margin"],
    )
    structural = result["structural_oob"]
    assert structural["count"] >= 1
    joints = {entry["joint"] for entry in structural["entries"]}
    assert "r_hip" in joints
