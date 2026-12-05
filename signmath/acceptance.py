"""任务验收：用手工真值框与解析方位公式核对全链路，并核对遮挡与局部重算。"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .occlusion import compute_occlusion
from .verify import analytical_pixel_angles_scalar, analytical_rotate_angles_scalar


def _box_iou(a: np.ndarray, b: np.ndarray) -> float:
    ax, ay, aw, ah = (int(v) for v in a)
    bx, by, bw, bh = (int(v) for v in b)
    ix0, iy0 = max(ax, bx), max(ay, by)
    ix1, iy1 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def _row_for_frame(spatial: dict[str, Any], frame_index: int) -> int:
    indices = spatial["frame_indices"]
    matches = np.where(indices == frame_index)[0]
    return int(matches[0])


def run_acceptance(ctx: Any) -> dict[str, Any]:
    cfg = ctx.cfg
    sample = ctx.sample
    boxes = ctx.boxes
    objects = ctx.objects
    spatial = ctx.spatial
    occlusion = ctx.occlusion
    recompute = ctx.recompute
    verification = ctx.verification
    determinism = getattr(ctx, "determinism", None)
    wav_info = getattr(ctx, "wav_info", None)

    checks: list[dict[str, Any]] = []

    # 1) 同种子两次运行逐字节一致
    if determinism is not None:
        checks.append({
            "id": "determinism_byte_identical",
            "title": "固定种子两次运行帧/真值/轨迹逐字节一致",
            "passed": bool(determinism["byte_identical"]),
            "evidence": {
                "compared_files": determinism.get("compared_files"),
                "hash_matches": determinism.get("hash_matches"),
                "in_memory_bytes_equal": determinism.get("in_memory_bytes_equal"),
            },
        })

    # 2) 提取区域 vs 手工动作区域真值（真值不参与提取）
    gt_stack = sample.gt_box_stack()
    compared = 0
    center_errors: list[float] = []
    ious: list[float] = []
    for seg_index, segment in enumerate(sample.segments):
        f0, f1 = int(segment["start_frame"]), int(segment["end_frame"])
        for frame_index in range(f0, f1):
            gt_box = gt_stack[seg_index, frame_index]
            ex_box = boxes[seg_index, frame_index]
            if int(ex_box[0]) < 0:
                continue
            gt_center = (gt_box[0] + gt_box[2] / 2.0, gt_box[1] + gt_box[3] / 2.0)
            ex_center = (ex_box[0] + ex_box[2] / 2.0, ex_box[1] + ex_box[3] / 2.0)
            center_errors.append(math.hypot(gt_center[0] - ex_center[0], gt_center[1] - ex_center[1]))
            ious.append(_box_iou(gt_box, ex_box))
            compared += 1
    max_center_error = max(center_errors) if center_errors else float("inf")
    mean_iou = float(np.mean(ious)) if ious else 0.0
    iou_ge_09_ratio = float(np.mean([iou >= 0.9 for iou in ious])) if ious else 0.0
    extraction_passed = (
        compared > 0
        and max_center_error <= cfg.gt_center_tol_px
        and mean_iou >= cfg.gt_iou_pass
        and iou_ge_09_ratio >= 0.99
    )
    checks.append({
        "id": "extraction_matches_manual_gt",
        "title": "像素差提取外接框与手工真值框一致",
        "passed": bool(extraction_passed),
        "evidence": {
            "compared_frames": compared,
            "max_center_error_px": round(max_center_error, 4),
            "mean_iou": round(mean_iou, 6),
            "frames_iou_ge_0.9_ratio": round(iou_ge_09_ratio, 6),
            "criteria": {
                "max_center_error_px": cfg.gt_center_tol_px,
                "mean_iou_min": cfg.gt_iou_pass,
                "iou_ge_09_ratio_min": 0.99,
            },
            "gt_used_by_extraction": False,
        },
    })

    # 3) 解析方位公式核对声源方位（用 GT 框中心作为独立输入）
    azimuth_cases = []
    azimuth_max_diff = 0.0
    for seg_index, segment in enumerate(sample.segments):
        f0, f1 = int(segment["start_frame"]), int(segment["end_frame"])
        mid_frame = (f0 + f1 - 1) // 2
        gt_box = gt_stack[seg_index, mid_frame]
        gt_center_x = float(gt_box[0] + gt_box[2] / 2.0)
        gt_center_y = float(gt_box[1] + gt_box[3] / 2.0)
        expected_az, expected_el = analytical_pixel_angles_scalar(gt_center_x, gt_center_y, cfg)
        row = _row_for_frame(spatial, mid_frame)
        actual_az = float(spatial["world_az"][row, seg_index])
        actual_el = float(spatial["world_el"][row, seg_index])
        diff = max(abs(actual_az - expected_az), abs(actual_el - expected_el))
        azimuth_max_diff = max(azimuth_max_diff, diff)
        azimuth_cases.append({
            "segment_id": segment["segment_id"],
            "label": segment["label"],
            "frame": mid_frame,
            "gt_center_px": [round(gt_center_x, 2), round(gt_center_y, 2)],
            "analytical_world_az_deg": round(expected_az, 6),
            "analytical_world_el_deg": round(expected_el, 6),
            "pipeline_world_az_deg": round(actual_az, 6),
            "pipeline_world_el_deg": round(actual_el, 6),
            "max_diff_deg": round(diff, 8),
        })
    rotation_ok = verification["azimuth"]["max_rotation_angle_diff_deg"] <= cfg.angle_tol_deg
    azimuth_passed = azimuth_max_diff <= 1.0 and rotation_ok
    checks.append({
        "id": "analytical_azimuth_formula",
        "title": "解析方位公式与头部旋转后方位/仰角核对",
        "passed": bool(azimuth_passed),
        "evidence": {
            "gt_center_cases": azimuth_cases,
            "gt_vs_pipeline_max_diff_deg": round(azimuth_max_diff, 8),
            "rotation_max_diff_deg": verification["azimuth"]["max_rotation_angle_diff_deg"],
            "pixel_formula_max_diff_deg": verification["azimuth"]["max_world_angle_diff_deg"],
            "tolerance_deg": cfg.angle_tol_deg,
        },
    })

    # 4) 旋转约定的解析单元情形
    convention_cases = [
        {"name": "identity", "az": 30.0, "el": -12.0, "yaw": 0.0, "pitch": 0.0,
         "expect_az": 30.0, "expect_el": -12.0},
        {"name": "yaw_left_90_source_front_moves_right", "az": 0.0, "el": 0.0,
         "yaw": 90.0, "pitch": 0.0, "expect_az": 90.0, "expect_el": 0.0},
        {"name": "yaw_right_90", "az": 0.0, "el": 0.0, "yaw": -90.0, "pitch": 0.0,
         "expect_az": -90.0, "expect_el": 0.0},
        {"name": "pitch_up_90_source_front_moves_down", "az": 0.0, "el": 0.0,
         "yaw": 0.0, "pitch": 90.0, "expect_az": 0.0, "expect_el": -90.0},
    ]
    convention_results = []
    convention_passed = True
    for case in convention_cases:
        az_h, el_h = analytical_rotate_angles_scalar(
            case["az"], case["el"], case["yaw"], case["pitch"]
        )
        az_diff = abs((az_h - case["expect_az"] + 180.0) % 360.0 - 180.0)
        el_diff = abs(el_h - case["expect_el"])
        ok = az_diff < 1e-8 and el_diff < 1e-8
        convention_passed &= ok
        convention_results.append({
            "name": case["name"],
            "actual": [round(az_h, 8), round(el_h, 8)],
            "expected": [case["expect_az"], case["expect_el"]],
            "passed": bool(ok),
        })
    checks.append({
        "id": "rotation_convention_unit_cases",
        "title": "头部旋转方向约定解析单元核对",
        "passed": bool(convention_passed),
        "evidence": {"cases": convention_results},
    })

    # 5) 遮挡标记：提取框 vs 手工 GT 框重算结果一致，且关联声源对象
    gt_occlusion = compute_occlusion(sample, gt_stack, objects, cfg)
    extracted_marks = occlusion["marks"]
    gt_marks = gt_occlusion["marks"]
    extracted_by_object = {}
    gt_by_object = {}
    for mark in extracted_marks:
        extracted_by_object.setdefault(mark["object_id"], []).append(mark)
    for mark in gt_marks:
        gt_by_object.setdefault(mark["object_id"], []).append(mark)

    occlusion_consistency = []
    occlusion_passed = True
    object_ids = sorted(set(extracted_by_object) | set(gt_by_object))
    for object_id in object_ids:
        ex_marks = extracted_by_object.get(object_id, [])
        gt_marks_list = gt_by_object.get(object_id, [])
        same_count = len(ex_marks) == len(gt_marks_list)
        range_diffs = []
        action_match = True
        for ex_mark, gt_mark in zip(ex_marks, gt_marks_list):
            range_diffs.append(abs(ex_mark["start_frame"] - gt_mark["start_frame"]))
            range_diffs.append(abs(ex_mark["end_frame"] - gt_mark["end_frame"]))
            action_match &= ex_mark["recommended_action"] == gt_mark["recommended_action"]
        max_range_diff = max(range_diffs) if range_diffs else 999
        associated = all(
            mark["sound_source_id"] == object_id and mark["object_id"] in {o["object_id"] for o in objects}
            for mark in ex_marks
        )
        ok = same_count and max_range_diff <= 2 and action_match and associated
        occlusion_passed &= ok
        occlusion_consistency.append({
            "object_id": object_id,
            "extracted_marks": len(ex_marks),
            "gt_marks": len(gt_marks_list),
            "max_frame_range_diff": max_range_diff,
            "action_match": bool(action_match),
            "sound_source_associated": bool(associated),
            "extracted_actions": [m["recommended_action"] for m in ex_marks],
            "gt_actions": [m["recommended_action"] for m in gt_marks_list],
            "passed": bool(ok),
        })
    checks.append({
        "id": "occlusion_marks_consistent_with_gt",
        "title": "遮挡标记与手工真值重算一致并关联声源",
        "passed": bool(occlusion_passed),
        "evidence": {"per_object": occlusion_consistency,
                     "extracted_mark_count": len(extracted_marks),
                     "gt_mark_count": len(gt_marks)},
    })

    # 6) 局部重算与全量重算一致
    recompute_evidence = {
        "timing": {
            "consistent": recompute["timing_shift"]["consistent"],
            "max_abs_gain_diff": recompute["timing_shift"]["max_abs_gain_diff"],
            "affected_frames": recompute["timing_shift"]["affected_frame_count"],
            "tolerance": recompute["timing_shift"]["tolerance"],
        },
        "head": {
            "consistent": recompute["head_orientation"]["consistent"],
            "max_abs_gain_diff": recompute["head_orientation"]["max_abs_gain_diff"],
            "affected_frames": recompute["head_orientation"]["affected_frame_count"],
            "tolerance": recompute["head_orientation"]["tolerance"],
        },
    }
    checks.append({
        "id": "local_recompute_matches_full",
        "title": "修改口播时刻/头部朝向后局部重算与全量逐帧一致",
        "passed": bool(recompute["all_consistent"]),
        "evidence": recompute_evidence,
    })

    # 7) 能量守恒与方位越界清单
    energy = verification["energy"]
    angle_ver = verification["azimuth"]
    conservation_passed = (
        energy["violation_count"] == 0
        and energy["pan_sum_squares_max_abs_error"] <= cfg.energy_tol_rel
        and energy["gain_energy_max_rel_error"] <= cfg.energy_tol_rel
        and len(angle_ver["violations"]) == 0
    )
    checks.append({
        "id": "energy_conservation_and_bounds",
        "title": "四声道增益平方和能量守恒且无方位/能量越界时刻",
        "passed": bool(conservation_passed),
        "evidence": {
            "energy_checks": energy["energy_checks"],
            "pan_sum_squares_max_abs_error": energy["pan_sum_squares_max_abs_error"],
            "gain_energy_max_rel_error": energy["gain_energy_max_rel_error"],
            "out_of_bounds_times": energy["out_of_bounds_times"],
            "angle_violation_count": len(angle_ver["violations"]),
        },
    })

    # 8) 整数 PCM 音频有效
    audio_passed = False
    audio_evidence: dict[str, Any] = {}
    if wav_info is not None and ctx.audio_info is not None:
        expected_frames = int(round(cfg.duration_s * cfg.audio_sr))
        audio_passed = (
            wav_info["channels"] == cfg.n_channels
            and wav_info["sample_width_bytes"] == 2
            and wav_info["sample_rate_hz"] == cfg.audio_sr
            and wav_info["frame_count"] == expected_frames
            and wav_info["max_abs_int16"] > 0
        )
        audio_evidence = {
            "wav_info": wav_info,
            "expected_frame_count": expected_frames,
            "render": ctx.audio_info,
        }
    checks.append({
        "id": "multichannel_integer_pcm_valid",
        "title": "四声道 16-bit 整数 PCM 渲染并可读回",
        "passed": bool(audio_passed),
        "evidence": audio_evidence,
    })

    passed = all(check["passed"] for check in checks)
    return {
        "format": "signmath-acceptance/v1",
        "passed": passed,
        "check_count": len(checks),
        "passed_count": sum(1 for check in checks if check["passed"]),
        "checks": checks,
    }
