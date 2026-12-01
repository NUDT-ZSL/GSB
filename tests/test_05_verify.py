"""业务要求 5、6：轮廓一致性、关节偏差、E_OUTLINE 与极端样本定位。"""

import pytest

from shadow_puppet import generator, verify
from shadow_puppet.errors import E_OUTLINE, OutlineError
from shadow_puppet.parser import parse_pose_text


def _generate(sample, text, override=None, seed=7):
    parsed = parse_pose_text(text)
    if override:
        parsed["angle_ranges"][override[0]] = (override[1], override[1] + 4.0)
    result = generator.generate(
        sample["mask"], sample["coords"], parsed, seed,
        declared_margin=sample["declared_margin"],
    )
    return parsed, result


def _verify(sample, parsed, result, raise_on_fail=False):
    return verify.verify_generation(
        result["labels"], result["markers"], sample["mask"],
        result["input_coords"], result["generated_coords"], parsed,
        result["oob"], raise_on_fail=raise_on_fail,
        play_area=sample["play_area"],
        structural_result=result["structural_oob"],
    )


def test_rest_pose_passes(sample):
    parsed, result = _generate(sample, "静立")
    report = _verify(sample, parsed, result)
    assert report["failed_metrics"] == []
    assert report["joints"]["misaligned"] == []
    assert report["outline"]["internal_gap_pixels"] >= 0


def test_internal_gaps_not_counted_as_overflow(sample):
    parsed, result = _generate(sample, "静立")
    report = _verify(sample, parsed, result)
    outline = report["outline"]
    assert outline["overflow_pixels"] == 0
    assert outline["first_oob_pixel"] is None


def test_extreme_arm_outline_failure_with_location(sample):
    case = sample["extreme_poses"][0]
    parsed, result = _generate(sample, case["text"], (case["joint"], case["delta"]))
    report = _verify(sample, parsed, result)
    assert report["failed_metrics"]
    assert report["outline"]["first_oob_pixel"] is not None
    with pytest.raises(OutlineError) as exc:
        _verify(sample, parsed, result, raise_on_fail=True)
    assert exc.value.code == E_OUTLINE


def test_extreme_leg_misaligned_chain(sample):
    case = sample["extreme_poses"][1]
    parsed, result = _generate(sample, case["text"], (case["joint"], case["delta"]))
    report = _verify(sample, parsed, result)
    names = {item["joint"] for item in report["joints"]["misaligned"]}
    assert {"r_hip", "r_knee", "r_ankle"} & names
    entry = next(item for item in report["joints"]["per_joint"] if item["joint"] == "r_hip")
    assert entry["limb_chain"] == "right_leg"
    assert entry["target_angle_range"][1] >= case["delta"]
    assert "direction" in entry and "deviation_px" in entry


def test_per_joint_report_fields(sample):
    parsed, result = _generate(sample, "右腿后撤侧身")
    report = _verify(sample, parsed, result)
    assert len(report["joints"]["per_joint"]) == 14
    for item in report["joints"]["per_joint"]:
        assert item["chain"][0] == "root"
        assert isinstance(item["passed"], bool)
