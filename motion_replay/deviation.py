"""生成关键点 vs 原始标记轨迹的逐帧偏差统计与超阈区间归因（要求 5）。

归因按固定优先级每个区间只赋予一个类别，保证同一偏移不被重复计入：
1. gap_interpolation：区间内该类别标记存在插值补全帧并可交叉到遮挡清单；
2. condition_semantic_mismatch：区间与文本对齐告警（缺阶段/顺序矛盾/覆盖缺口）
   定位的帧范围相交；
3. generation_drift：其余残差（种子潜变量漂移、增量跟踪滞后），并附标记侧
   故障交叉引用作为证据，避免把点云注入故障误记到生成环节。
"""
from __future__ import annotations

from typing import Any

import numpy as np

from .config import PipelineConfig
from .generator import GeneratedPose
from .markers import MarkerProcessResult
from .skeleton import Skeleton
from .textparse import AlignmentResult

CATEGORIES = ("root", "spine", "arm_left", "arm_right", "leg_left", "leg_right")


def category_of(joint_spec) -> str:
    if joint_spec.category == "root":
        return "root"
    if joint_spec.category == "spine":
        return "spine"
    if joint_spec.category == "arm":
        return "arm_left" if joint_spec.chain == "left" else "arm_right"
    if joint_spec.category == "leg":
        return "leg_left" if joint_spec.chain == "left" else "leg_right"
    return "spine"


def resample_generated_to_marker_grid(
    gen_positions: np.ndarray, pose: GeneratedPose, n_marker_frames: int
) -> tuple[np.ndarray, str]:
    m_steps = gen_positions.shape[0]
    if m_steps == n_marker_frames:
        return gen_positions, "identity"
    step_coord = np.linspace(0.0, n_marker_frames - 1, m_steps)
    frame_grid = np.arange(n_marker_frames)
    out = np.empty((n_marker_frames, gen_positions.shape[1], 3))
    for j in range(gen_positions.shape[1]):
        for c in range(3):
            out[:, j, c] = np.interp(frame_grid, step_coord, gen_positions[:, j, c])
    return out, "resampled_linear"


def _moving_mean(values: np.ndarray, window: int) -> np.ndarray:
    window = max(1, int(window))
    if window == 1:
        return values.copy()
    kernel = np.ones(window, dtype=float) / window
    padded = np.pad(values, (window // 2, window - 1 - window // 2), mode="edge")
    return np.convolve(padded, kernel, mode="valid")[: values.shape[0]]


def _warning_frame_ranges(alignment: AlignmentResult) -> list[tuple[int, int, str]]:
    ranges: list[tuple[int, int, str]] = []
    stage_ranges = {
        s.stage_id: (s.start_frame, s.end_frame)
        for s in alignment.stages
        if s.start_frame is not None and s.end_frame is not None
    }
    for warning in alignment.warnings:
        loc = warning.location or {}
        frames = loc.get("frames")
        if isinstance(frames, (list, tuple)) and len(frames) == 2:
            ranges.append((int(frames[0]), int(frames[1]), warning.code))
        if warning.stage_id and warning.stage_id in stage_ranges:
            start, end = stage_ranges[warning.stage_id]
            ranges.append((int(start), int(end), warning.code))
    return ranges


def analyze_deviation(
    skeleton: Skeleton,
    config: PipelineConfig,
    pose: GeneratedPose,
    generated_positions: np.ndarray,
    marker_result: MarkerProcessResult,
    alignment: AlignmentResult,
    violation_rows: list[dict[str, Any]] | None = None,
    slip_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    n = marker_result.num_frames
    gen_on_marker, grid_mode = resample_generated_to_marker_grid(
        generated_positions, pose, n
    )
    marker_pos = marker_result.positions_filled

    diff = gen_on_marker - marker_pos  # (N,J,3)
    per_marker_norm = np.linalg.norm(diff, axis=2)  # (N,J)

    category_members: dict[str, list[int]] = {cat: [] for cat in CATEGORIES}
    for j, joint_id in enumerate(skeleton.ids):
        category_members[category_of(skeleton.by_id[joint_id])].append(j)

    warning_ranges = _warning_frame_ranges(alignment)

    def _violation_refs_for(category: str, start: int, end: int) -> list[str]:
        refs: list[str] = []
        for row in violation_rows or []:
            f = int(row["frame"])
            if start <= f <= end and category_of(skeleton.by_id[row["joint"]]) == category:
                refs.append(
                    row.get("issue_id")
                    or f"VIOL-{row['joint']}-{f}-{row['metric']}-{row.get('attribution', '?')}"
                )
        return sorted(set(refs))

    def _slip_refs_for(category: str, start: int, end: int) -> list[str]:
        # 仅把标记点路径的滑步清单作为“标记侧故障”证据；生成路径滑步本身属于生成归因
        wanted = {"leg_left": "left", "leg_right": "right"}.get(category)
        if wanted is None:
            return []
        refs: list[str] = []
        for row in slip_rows or []:
            if row.get("source") != "marker_keypoint" or row.get("side") != wanted:
                continue
            if int(row["start_frame"]) <= end and int(row["end_frame"]) >= start:
                refs.append(
                    f"SLIP-marker-{row['side']}-{row['start_frame']}-{row['end_frame']}"
                )
        return sorted(set(refs))

    category_output: dict[str, Any] = {}
    all_intervals: list[dict[str, Any]] = []
    interval_seq = 0

    for category in CATEGORIES:
        members = category_members[category]
        if not members:
            continue
        member_ids = [skeleton.ids[j] for j in members]
        # 类别逐帧 RMS 偏差
        squared = diff[:, members, :] ** 2
        rms = np.sqrt(squared.mean(axis=(1, 2)))  # (N,)
        smoothed = _moving_mean(rms, config.dev_window)

        over = smoothed >= config.dev_threshold_m
        runs = _runs(over)
        intervals: list[dict[str, Any]] = []
        for start, end in runs:
            if end - start + 1 < int(config.dev_min_run):
                continue
            interval_seq += 1
            seg_rms = rms[start : end + 1]
            peak_frame = int(start + int(np.argmax(seg_rms)))

            occl_refs: set[str] = set()
            gap_frames: list[int] = []
            for f in range(start, end + 1):
                for j in members:
                    marker = skeleton.ids[j]
                    if marker_result.filled_mask[f, j]:
                        gap_frames.append(f)
                        occl_refs.update(marker_result.occlusion_refs_at(marker, f))
            warn_codes: list[str] = []
            condition_hit = False
            for w_start, w_end, code in warning_ranges:
                if start <= w_end and w_start <= end:
                    condition_hit = True
                    if code not in warn_codes:
                        warn_codes.append(code)

            fault_refs: set[str] = set()
            for f in range(start, end + 1):
                for j in members:
                    marker = skeleton.ids[j]
                    if marker_result.is_noise_frame(marker, f):
                        fault_refs.add(f"NOISE-{marker}-{f}")
            fault_refs.update(_violation_refs_for(category, start, end))
            fault_refs.update(_slip_refs_for(category, start, end))

            # 互斥归因：固定优先级，仅取一个类别
            if occl_refs:
                attribution = "gap_interpolation"
            elif condition_hit:
                attribution = "condition_semantic_mismatch"
            else:
                attribution = "generation_drift"

            interval = {
                "interval_id": f"DEV-{interval_seq:04d}",
                "category": category,
                "marker_ids": member_ids,
                "start_frame": int(start),
                "end_frame": int(end),
                "frame_count": int(end - start + 1),
                "max_rms_m": round(float(seg_rms.max()), 6),
                "mean_rms_m": round(float(seg_rms.mean()), 6),
                "peak_frame": peak_frame,
                "threshold_m": float(config.dev_threshold_m),
                "window": int(config.dev_window),
                "attribution": attribution,
                "attribution_evidence": {
                    "occlusion_refs": sorted(occl_refs),
                    "gap_frames": sorted(set(gap_frames)),
                    "warning_codes": warn_codes,
                    "marker_fault_refs": sorted(fault_refs),
                },
            }
            intervals.append(interval)
            all_intervals.append(interval)

        category_output[category] = {
            "marker_ids": member_ids,
            "rms_per_frame_m": [round(float(v), 6) for v in rms],
            "smoothed_rms_per_frame_m": [round(float(v), 6) for v in smoothed],
            "mean_rms_m": round(float(rms.mean()), 6),
            "max_rms_m": round(float(rms.max()), 6),
            "peak_frame": int(np.argmax(rms)),
            "intervals": intervals,
        }

    attribution_summary: dict[str, int] = {}
    for interval in all_intervals:
        attribution_summary[interval["attribution"]] = (
            attribution_summary.get(interval["attribution"], 0) + 1
        )

    assigned = sum(attribution_summary.values())
    return {
        "grid_alignment": grid_mode,
        "comparison_target": "marker_positions_filled_world",
        "threshold_config": {
            "dev_threshold_m": config.dev_threshold_m,
            "dev_window": config.dev_window,
            "dev_min_run": config.dev_min_run,
        },
        "categories": category_output,
        "intervals": all_intervals,
        "attribution_summary": dict(sorted(attribution_summary.items())),
        "mutual_exclusion": {
            "total_intervals": len(all_intervals),
            "assigned_intervals": assigned,
            "each_interval_single_attribution": all(
                i["attribution"]
                in ("gap_interpolation", "condition_semantic_mismatch", "generation_drift")
                for i in all_intervals
            ),
            "counts_partition_total": assigned == len(all_intervals),
        },
        "per_marker_max_dev_m": {
            marker: round(float(per_marker_norm[:, j].max()), 6)
            for j, marker in enumerate(skeleton.ids)
        },
    }


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    n = mask.shape[0]
    f = 0
    while f < n:
        if not mask[f]:
            f += 1
            continue
        start = f
        while f + 1 < n and mask[f + 1]:
            f += 1
        runs.append((start, f))
        f += 1
    return runs
