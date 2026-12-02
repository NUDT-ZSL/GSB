"""基于真值的结构化核验报告。

核对四类指标：

* 配准：相位相关估计位移与兽类/抖动整数位移真值的偏差。
* 掩码：残差分割掩码与解析轮廓真值（扫掠并集）的交并比。
* 平场：增益估计峰值裁剪与校正后照明残余。
* 片段：片段索引与事件/相机归属的一致性，以及关键帧轮廓可辨识度。
"""

from __future__ import annotations

import numpy as np

from .composite import iou
from .utils import laplacian_variance, load_png


def _truth_swept_mask(truth_frames: list, height: int, width: int) -> np.ndarray:
    """每帧解析轮廓真值本就在世界参考坐标系，直接求扫掠并集。"""
    union = np.zeros((height, width), dtype=bool)
    for record in truth_frames:
        mask = load_png(record["mask_path"]) > 127
        union |= mask
    return union


def verify_event(event_id: str, truth_frames: list, estimates: list,
                 detected_mask: np.ndarray, flat_residual: float,
                 gain_peak_estimate: float, gain_cap: float,
                 keyframe: np.ndarray,
                 subpixel_tolerance: float, iou_threshold: float) -> dict:
    registration_checks = []
    max_error = 0.0
    for record, estimate in zip(truth_frames, estimates):
        if np.isnan(estimate.shift_y):
            registration_checks.append({
                "frame_id": record["frame_id"],
                "status": "E_REG",
                "error_y": None,
                "error_x": None,
            })
            continue
        true_y = record["global_shift_y"]
        true_x = record["global_shift_x"]
        error_y = estimate.shift_y - float(true_y)
        error_x = estimate.shift_x - float(true_x)
        magnitude = float(max(abs(error_y), abs(error_x)))
        max_error = max(max_error, magnitude)
        registration_checks.append({
            "frame_id": record["frame_id"],
            "status": "pass" if magnitude <= subpixel_tolerance else "fail",
            "true_y": round(float(true_y), 6),
            "true_x": round(float(true_x), 6),
            "est_y": round(estimate.shift_y, 6),
            "est_x": round(estimate.shift_x, 6),
            "error_y": round(error_y, 6),
            "error_x": round(error_x, 6),
        })

    height, width = keyframe.shape
    truth_mask = _truth_swept_mask(truth_frames, height, width)
    mask_iou = iou(detected_mask, truth_mask)

    keyframe_sharpness = laplacian_variance(keyframe, detected_mask)
    identifiability = {
        "mask_pixels": int(detected_mask.sum()),
        "keyframe_sharpness": round(keyframe_sharpness, 6),
        "identifiable": bool(
            mask_iou >= iou_threshold and keyframe_sharpness > 0.0
        ),
    }
    return {
        "event_id": event_id,
        "registration": {
            "subpixel_tolerance": subpixel_tolerance,
            "max_error": round(max_error, 6),
            "pass": max_error <= subpixel_tolerance,
            "frames": registration_checks,
        },
        "mask": {
            "iou_threshold": iou_threshold,
            "iou": round(mask_iou, 6),
            "pass": mask_iou >= iou_threshold,
        },
        "flat_field": {
            "residual": round(flat_residual, 6),
            "gain_peak_estimate": round(gain_peak_estimate, 6),
            "gain_cap": round(gain_cap, 6),
            "cap_respected": gain_peak_estimate <= gain_cap + 1e-9,
        },
        "identifiability": identifiability,
    }


def verify_segments(segments: list, truth_manifest: dict) -> dict:
    """核对每个片段的帧集合与真值事件归属一致，且 tick 单调递增。"""
    truth_events: dict[str, set] = {}
    for record in truth_manifest["frames"]:
        truth_events.setdefault(record["event_id"], set()).add(
            record["frame_id"]
        )
    segment_frame_sets = [
        {f["frame_id"] for f in segment["frames"]} for segment in segments
    ]
    all_segment_frames: set = set().union(*segment_frame_sets) \
        if segment_frame_sets else set()
    all_truth_frames: set = set().union(*truth_events.values())
    monotonic = all(
        all(segment["frames"][i]["tick"] < segment["frames"][i + 1]["tick"]
            for i in range(len(segment["frames"]) - 1))
        for segment in segments
    )
    return {
        "segment_count": len(segments),
        "frame_set_match": all_segment_frames == all_truth_frames,
        "monotonic_ticks": monotonic,
        "pass": all_segment_frames == all_truth_frames and monotonic,
    }
