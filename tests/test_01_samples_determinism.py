"""业务要求 1：确定性样本构造与逐字节一致性。"""

import numpy as np

from shadow_puppet import samples
from shadow_puppet.skeleton import JOINT_NAMES


def test_same_seed_byte_identical():
    first = samples.build_sample(seed=20260705)
    second = samples.build_sample(seed=20260705)
    assert np.array_equal(first["mask"], second["mask"])
    assert np.array_equal(first["coords"], second["coords"])
    assert first["mask"].dtype == bool
    assert first["coords"].shape == (len(JOINT_NAMES), 2)


def test_different_seed_differs():
    first = samples.build_sample(seed=1)
    second = samples.build_sample(seed=2)
    assert not np.array_equal(first["mask"], second["mask"])


def test_mask_is_closed_and_contains_joints(sample):
    mask = sample["mask"]
    assert mask.any()
    for idx in range(len(JOINT_NAMES)):
        x, y = sample["coords"][idx]
        assert mask[int(round(y)), int(round(x))]


def test_write_and_reload_roundtrip(temp_workdir):
    sample = samples.build_sample(seed=20260705)
    samples_dir = temp_workdir + "/samples"
    written = samples.write_sample(sample, samples_dir)
    loaded = samples.load_sample(samples_dir, role_id="hero")
    assert np.array_equal(loaded["mask"], sample["mask"])
    assert np.allclose(loaded["coords"], sample["coords"])
    assert loaded["pose_texts"] == sample["pose_texts"]
    # 重复写盘逐字节一致
    import hashlib

    def digest(path):
        return hashlib.sha256(open(path, "rb").read()).hexdigest()

    samples.write_sample(sample, samples_dir)
    hashes_first = {path: digest(path) for path in written}
    samples.write_sample(sample, samples_dir)
    for path, value in hashes_first.items():
        assert digest(path) == value
