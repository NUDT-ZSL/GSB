"""业务要求 3：条件张量编码与 E_COND 校验。"""

import numpy as np
import pytest

from shadow_puppet import encoder, samples
from shadow_puppet.errors import E_COND, ConditionError
from shadow_puppet.parser import parse_pose_text
from shadow_puppet.skeleton import JOINT_NAMES


def test_tensor_channels_and_shape(sample):
    parsed = parse_pose_text("抬左臂持刀亮相")
    tensor, summary = encoder.encode(sample["mask"], sample["coords"], parsed["angle_ranges"])
    assert tensor.shape == (10, sample["mask"].shape[0], sample["mask"].shape[1])
    assert tensor.dtype == np.float32
    assert summary["channels"] == encoder.CHANNEL_NAMES
    assert set(summary["joints"]) == set(JOINT_NAMES)


def test_empty_mask_raises_econd(sample):
    empty = np.zeros_like(sample["mask"])
    with pytest.raises(ConditionError) as exc:
        encoder.encode(empty, sample["coords"])
    assert exc.value.code == E_COND
    assert exc.value.details["problem"] == "empty_mask"
    assert exc.value.details["first_pixel"] == [0, 0]


def test_joint_outside_mask_raises_econd(sample):
    coords = sample["coords"].copy()
    # 把左腕挪到画布角落的掩码外
    coords[JOINT_NAMES.index("l_wrist")] = [2.0, 2.0]
    with pytest.raises(ConditionError) as exc:
        encoder.encode(sample["mask"], coords)
    assert exc.value.code == E_COND
    assert exc.value.details["first_joint"] == "l_wrist"
    assert exc.value.details["first_pixel"] == [2, 2]


def test_broken_tree_reports_first_joint(monkeypatch, sample):
    from shadow_puppet import skeleton

    monkeypatch.setitem(skeleton.PARENT, "l_elbow", "ghost_joint")
    with pytest.raises(ConditionError) as exc:
        encoder.encode(sample["mask"], sample["coords"])
    assert exc.value.code == E_COND
    assert exc.value.details["problem"] == "broken_tree"
    assert exc.value.details["first_joint"] == "l_elbow"


def test_summary_contains_target_ranges(sample):
    parsed = parse_pose_text("右腿后撤侧身")
    _, summary = encoder.encode(sample["mask"], sample["coords"], parsed["angle_ranges"])
    hip = summary["joints"]["r_hip"]
    assert hip["target_low"] != 0 or hip["target_high"] != 0
