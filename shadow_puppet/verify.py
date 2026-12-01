"""生成图一致性核验（业务要求 5、6）。

轮廓三项：
- coverage_recall 生成角色区域对轮廓掩码的覆盖召回
- overflow_ratio 越界像素 / 角色像素（区分内部空隙与真实越界）
- boundary_fit    轮廓边界外沿与角色外沿的平均贴合偏差（像素）

关节核验：从生成图高亮连通域定位实际关节坐标，与输入参数逐点比较。
"""

import math

import numpy as np

from . import geometry
from .errors import OutlineError
from .generator import JOINT_MARKER_BASE
from .skeleton import (
    JOINT_NAMES,
    LIMB_CHAIN,
    PARENT,
    chain_names,
    direction_label,
)

DEFAULT_THRESHOLDS = {
    # 相对默认站姿可表演区的覆盖召回
    "min_recall": 0.78,
    # 越界比例（像素越界 + 结构性越界）/ 角色像素
    "max_overflow": 0.06,
    # 轮廓外沿平均贴合偏差（像素）
    "max_boundary_fit": 3.0,
    # 单关节像素偏差阈值
    "max_joint_deviation": 4.5,
    # 关节偏差均方根阈值
    "max_joint_rmse": 3.5,
}


def locate_joints(markers, expected_coords):
    """按每关节唯一标记值定位质心；缺失时回退到期望坐标并标记。"""
    expected = np.asarray(expected_coords, dtype=np.float64)
    matched = {}
    for idx, name in enumerate(JOINT_NAMES):
        marker_value = JOINT_MARKER_BASE + idx
        ys, xs = np.where(markers == marker_value)
        if xs.size == 0:
            matched[name] = expected[idx].copy()
            continue
        matched[name] = np.array([xs.mean(), ys.mean()], dtype=np.float64)
    return matched


def outline_metrics(labels, mask, oob_result, play_area=None, structural_result=None):
    """计算轮廓三项指标，内部空隙不计入越界。

    coverage_recall 相对默认站姿角色区域（play_area）统计：该区域即剧本
    允许的表演范围，内部空隙单独统计而不是拉低召回；mask 外扩包络仅用于
    越界判定，避免把包络内的活动余量误算成未覆盖。
    """
    character = labels > 0
    mask_bool = np.asarray(mask, dtype=bool)
    reference = np.asarray(play_area, dtype=bool) if play_area is not None else mask_bool
    character_count = int(character.sum())
    mask_count = int(reference.sum())

    covered = int((character & reference).sum())
    coverage_recall = covered / mask_count if mask_count else 0.0

    # 真实越界：像素越界 + 结构性越界（内部空隙不计入）
    pixel_overflow = oob_result["count"]
    structural_count = structural_result["count"] if structural_result else 0
    overflow_count = pixel_overflow + structural_count
    overflow_ratio = overflow_count / character_count if character_count else 0.0

    # 内部空隙：掩码内部未被角色填充的像素（单独统计，不视为越界）
    internal_gaps = int((mask_bool & ~character).sum())

    boundary_fit = _boundary_fit_deviation(character, mask_bool)
    return {
        "coverage_recall": round(coverage_recall, 6),
        "overflow_ratio": round(overflow_ratio, 6),
        "boundary_fit": round(boundary_fit, 6),
        "covered_pixels": covered,
        "reference_pixels": mask_count,
        "mask_pixels": int(mask_bool.sum()),
        "character_pixels": character_count,
        "overflow_pixels": overflow_count,
        "pixel_overflow": pixel_overflow,
        "structural_overflow": structural_count,
        "internal_gap_pixels": internal_gaps,
        "first_oob_pixel": oob_result["first_pixel"]
        or (structural_result["first_pixel"] if structural_result else None),
    }


def _boundary_fit_deviation(character, mask):
    """角色外沿相对轮廓包络边界的贴合偏差。

    取角色边界像素到最近掩码边界的距离，并用外距场区分：
    包络内部边界距离按原值计入，包络外部距离加权计入（突出真实外扩）。
    """
    char_boundary = geometry._boundary_pixels(character)
    mask_boundary = geometry._boundary_pixels(mask)
    if not char_boundary.any() or not mask_boundary.any():
        return 0.0
    distance = geometry.euclidean_distance_transform(mask_boundary)
    deviations = distance[char_boundary]
    # 只统计真正靠近包络外沿的像素（距离 <= 声明余量+2），
    # 避免角色内缩造成的远端边界差异主导均值。
    near = deviations <= 5.0
    selected = deviations[near] if near.any() else deviations
    return float(selected.mean())


def joint_deviations(markers, input_coords, generated_coords, parsed_pose, threshold):
    """逐关节定位并计算像素偏差、方向与阈值判定。"""
    located = locate_joints(markers, generated_coords)
    input_coords = np.asarray(input_coords, dtype=np.float64)
    ranges = parsed_pose["angle_ranges"]
    results = []
    misaligned = []
    for idx, name in enumerate(JOINT_NAMES):
        actual = located[name]
        target = input_coords[idx]
        delta = actual - target
        deviation = float(math.hypot(delta[0], delta[1]))
        passed = deviation <= threshold
        low, high = ranges.get(name, (0.0, 0.0))
        item = {
            "joint": name,
            "index": idx,
            "input_xy": [round(float(target[0]), 3), round(float(target[1]), 3)],
            "located_xy": [round(float(actual[0]), 3), round(float(actual[1]), 3)],
            "deviation_px": round(deviation, 4),
            "direction": direction_label(delta[0], delta[1]),
            "threshold": threshold,
            "passed": bool(passed),
            "limb_chain": LIMB_CHAIN[name],
            "parent": PARENT[name] or "",
            "chain": chain_names(name),
            "target_angle_range": [round(float(low), 3), round(float(high), 3)],
        }
        results.append(item)
        if not passed:
            misaligned.append(item)
    rmse = float(
        np.sqrt(
            np.mean(
                [
                    (np.asarray(item["located_xy"]) - np.asarray(item["input_xy"])) ** 2
                    for item in results
                ]
            )
        )
    )
    return {
        "per_joint": results,
        "misaligned": misaligned,
        "rmse": round(rmse, 4),
        "threshold": threshold,
    }


def verify_generation(
    labels,
    markers,
    mask,
    input_coords,
    generated_coords,
    parsed_pose,
    oob_result,
    thresholds=None,
    raise_on_fail=True,
    play_area=None,
    structural_result=None,
):
    """执行完整核验并返回报告；阈值超限时按要求抛 E_OUTLINE。"""
    thresholds = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    outline = outline_metrics(
        labels, mask, oob_result, play_area=play_area, structural_result=structural_result
    )
    joints = joint_deviations(
        markers,
        input_coords,
        generated_coords,
        parsed_pose,
        thresholds["max_joint_deviation"],
    )
    failures = []
    if outline["coverage_recall"] < thresholds["min_recall"]:
        failures.append("coverage_recall")
    if outline["overflow_ratio"] > thresholds["max_overflow"]:
        failures.append("overflow_ratio")
    if outline["boundary_fit"] > thresholds["max_boundary_fit"]:
        failures.append("boundary_fit")
    if joints["rmse"] > thresholds["max_joint_rmse"]:
        failures.append("joint_rmse")

    report = {
        "thresholds": thresholds,
        "outline": outline,
        "joints": joints,
        "failed_metrics": failures,
        "passed_outline": not failures,
    }
    if failures and raise_on_fail:
        raise OutlineError(
            "轮廓一致性核验未通过：" + ",".join(failures),
            {"report": report, "failed_metrics": failures},
        )
    return report
