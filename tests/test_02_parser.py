"""业务要求 2：姿态文本解析、角度区间与 E_POSE 冲突。"""

import pytest

from shadow_puppet.errors import E_POSE, PoseTextError
from shadow_puppet.parser import midpoint_targets, parse_pose_text


def test_extract_side_limb_action():
    parsed = parse_pose_text("抬左臂持刀亮相")
    ranges = parsed["angle_ranges"]
    # 左肩关节被约束到正角度抬升区间
    low, high = ranges["l_shoulder"]
    assert low > 0 and high >= low
    # 未涉及关节保持默认零增量
    assert ranges["r_hip"] == (0.0, 0.0)
    assert ranges["l_knee"] == (0.0, 0.0)


def test_right_side_mirrors_negative():
    parsed = parse_pose_text("右臂前摆")
    low, high = parsed["angle_ranges"]["r_shoulder"]
    assert high < 0


def test_compound_clause_routes_proximal_only():
    parsed = parse_pose_text("右臂前摆并屈右肘")
    # “摆右臂”只驱动肩，“屈右肘”驱动肘，二者不应报冲突
    assert parsed["angle_ranges"]["r_shoulder"] != (0.0, 0.0)
    assert parsed["angle_ranges"]["r_elbow"] != (0.0, 0.0)


def test_leg_retreat():
    parsed = parse_pose_text("右腿后撤侧身")
    assert parsed["angle_ranges"]["r_hip"] != (0.0, 0.0)
    targets = midpoint_targets(parsed)
    assert targets["r_hip"] < 0


def test_untouched_limbs_keep_default():
    parsed = parse_pose_text("抬左臂")
    for joint in ("r_shoulder", "r_elbow", "r_wrist", "l_hip", "r_hip"):
        assert parsed["angle_ranges"][joint] == (0.0, 0.0)


def test_conflicting_direction_raises_epose():
    with pytest.raises(PoseTextError) as exc:
        parse_pose_text("抬左臂并左臂后撤向下")
    assert exc.value.code == E_POSE
    assert exc.value.details["conflict_joint"] == "l_shoulder"
    assert exc.value.details["conflict_limb"] == "left_arm"


def test_same_direction_is_intersection_not_conflict():
    parsed = parse_pose_text("抬左臂并摆左臂")
    assert parsed["angle_ranges"]["l_shoulder"] != (0.0, 0.0)
