"""教师修改某一段口播时刻或头部朝向时的局部重算与全量重算比对。"""

from __future__ import annotations

import copy
from typing import Any

import numpy as np

from .config import Config
from .extraction import build_source_objects
from .samples import SampleBundle
from .spatial import compute_spatial


def clone_sample(sample: SampleBundle) -> SampleBundle:
    return copy.deepcopy(sample)


def shift_segment_timing(sample: SampleBundle, segment_id: str, delta_s: float) -> SampleBundle:
    """把某词段全部口播事件的发声时刻整体平移 ``delta_s``（不修改原样本）。"""
    modified = clone_sample(sample)
    for event in modified.events:
        if event["segment_id"] == segment_id:
            event["onset_s"] = round(float(event["onset_s"]) + delta_s, 6)
    return modified


def shift_head_orientation(sample: SampleBundle, frame_lo: int, frame_hi: int,
                           yaw_delta_deg: float) -> SampleBundle:
    """在帧区间 ``[frame_lo, frame_hi]`` 上给头部偏航角叠加固定偏移。"""
    modified = clone_sample(sample)
    modified.head[frame_lo:frame_hi + 1, 0] += yaw_delta_deg
    return modified


def timing_affected_frames(sample: SampleBundle, segment_id: str, delta_s: float,
                            cfg: Config, margin_frames: int = 1) -> np.ndarray:
    """计算时间平移前后该段发声包络支撑区间的并集所覆盖的帧。"""
    segment_events = [e for e in sample.events if e["segment_id"] == segment_id]
    bounds: list[int] = []
    for event in segment_events:
        for onset in (float(event["onset_s"]), float(event["onset_s"]) + delta_s):
            support_start = onset
            support_end = onset + float(event["duration_s"]) + cfg.release_s
            bounds.append(int(np.floor(support_start * cfg.fps)))
            bounds.append(int(np.ceil(support_end * cfg.fps)))
    lo = max(0, min(bounds) - margin_frames)
    hi = min(cfg.n_frames - 1, max(bounds) + margin_frames)
    return np.arange(lo, hi + 1, dtype=np.int64)


def _compare_gain_arrays(local_gains: np.ndarray, full_gains: np.ndarray,
                        cfg: Config) -> dict[str, Any]:
    diff = np.abs(local_gains - full_gains)
    per_channel = diff.reshape(-1, cfg.n_channels).max(axis=0) if diff.size else np.zeros(cfg.n_channels)
    max_diff = float(diff.max()) if diff.size else 0.0
    return {
        "max_abs_gain_diff": max_diff,
        "max_abs_diff_per_channel": [float(v) for v in per_channel],
        "tolerance": cfg.gain_tol,
        "consistent": bool(max_diff <= cfg.gain_tol),
    }


def timing_recompute_check(sample: SampleBundle, boxes: np.ndarray, baseline: dict[str, Any],
                           cfg: Config) -> dict[str, Any]:
    """场景 A：平移 S0 的口播时刻 +0.40s，只重算受影响帧。"""
    segment_id = "S0"
    delta_s = 0.40
    affected = timing_affected_frames(sample, segment_id, delta_s, cfg)
    modified = shift_segment_timing(sample, segment_id, delta_s)
    modified_objects = build_source_objects(modified, boxes, cfg)

    full_result = compute_spatial(modified, modified_objects, boxes, cfg)
    partial_result = compute_spatial(modified, modified_objects, boxes, cfg, frame_indices=affected)

    stitched_gains = baseline["gains"].copy()
    stitched_pan = baseline["pan"].copy()
    stitched_gains[affected] = partial_result["gains"]
    stitched_pan[affected] = partial_result["pan"]

    comparison = _compare_gain_arrays(stitched_gains, full_result["gains"], cfg)
    return {
        "check": "timing_shift_local_recompute",
        "modification": {
            "type": "speech_onset_shift",
            "segment_id": segment_id,
            "delta_s": delta_s,
        },
        "affected_frame_range": [int(affected[0]), int(affected[-1])],
        "affected_frame_count": int(affected.size),
        "total_frame_count": cfg.n_frames,
        "recomputed_only_affected": True,
        **comparison,
        "conclusion": (
            "局部重算增益与全量重算逐帧一致（容差内）"
            if comparison["consistent"] else "局部重算与全量重算超出容差，需扩大受影响区间"
        ),
    }


def head_recompute_check(sample: SampleBundle, boxes: np.ndarray,
                          objects: list[dict[str, Any]], baseline: dict[str, Any],
                          cfg: Config) -> dict[str, Any]:
    """场景 B：把第 60–110 帧头部偏航角整体 +25°，只重算该区间。"""
    frame_lo, frame_hi, yaw_delta = 60, 110, 25.0
    affected = np.arange(frame_lo, frame_hi + 1, dtype=np.int64)
    modified = shift_head_orientation(sample, frame_lo, frame_hi, yaw_delta)

    full_result = compute_spatial(modified, objects, boxes, cfg)
    partial_result = compute_spatial(modified, objects, boxes, cfg, frame_indices=affected)

    stitched_gains = baseline["gains"].copy()
    stitched_pan = baseline["pan"].copy()
    stitched_gains[affected] = partial_result["gains"]
    stitched_pan[affected] = partial_result["pan"]

    comparison = _compare_gain_arrays(stitched_gains, full_result["gains"], cfg)
    return {
        "check": "head_orientation_local_recompute",
        "modification": {
            "type": "head_yaw_offset",
            "frame_range": [frame_lo, frame_hi],
            "yaw_delta_deg": yaw_delta,
            "pitch_unchanged": True,
        },
        "affected_frame_range": [frame_lo, frame_hi],
        "affected_frame_count": int(affected.size),
        "total_frame_count": cfg.n_frames,
        "recomputed_only_affected": True,
        **comparison,
        "conclusion": (
            "局部重算增益与全量重算逐帧一致（容差内）"
            if comparison["consistent"] else "局部重算与全量重算超出容差"
        ),
    }


def run_recompute_checks(sample: SampleBundle, boxes: np.ndarray,
                         objects: list[dict[str, Any]], baseline: dict[str, Any],
                         cfg: Config) -> dict[str, Any]:
    timing = timing_recompute_check(sample, boxes, baseline, cfg)
    head = head_recompute_check(sample, boxes, objects, baseline, cfg)
    return {
        "timing_shift": timing,
        "head_orientation": head,
        "all_consistent": bool(timing["consistent"] and head["consistent"]),
        "gain_tolerance": cfg.gain_tol,
    }
