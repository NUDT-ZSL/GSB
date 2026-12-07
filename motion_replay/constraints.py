"""逐帧关节限位与足底接触约束核验（要求 4）。

越限/滑步行同时来自两条姿态路径：
- generated_rotation：流水线种子生成的逐帧旋转与 FK 关键点，归因 generation_direct；
- marker_keypoint：规范化/插值后的标记点重建几何角与足部轨迹，按遮挡/噪声交叉证据
  路由为 gap_interpolation / marker_noise / marker_measurement。
"""
from __future__ import annotations

from typing import Any

import numpy as np

from .config import PipelineConfig
from .generator import GeneratedPose
from .markers import MarkerProcessResult
from .skeleton import Skeleton


def _foot_groups(skeleton: Skeleton) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {"left": [], "right": []}
    for marker in skeleton.foot_markers:
        if marker.endswith("_l"):
            groups["left"].append(marker)
        elif marker.endswith("_r"):
            groups["right"].append(marker)
    return groups


def check_violations(
    skeleton: Skeleton,
    config: PipelineConfig,
    pose: GeneratedPose,
    generated_positions: np.ndarray,
    marker_result: MarkerProcessResult,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    # ---- 生成路径：Euler 活动度表（直接核对逐帧旋转 + 增量证据）----
    euler_rows = skeleton.euler_limit_violations(pose.rotations_deg)
    axis_index = {"x": 0, "y": 1, "z": 2}
    for row in euler_rows:
        j = skeleton.index[row["joint"]]
        ai = axis_index[row["axis"]]
        f = row["frame"]
        increment = float(pose.increments_deg[f, j, ai])
        rows.append(
            {
                **row,
                "source": "generated_rotation",
                "pose_source": "generated",
                "attribution": "generation_direct",
                "cause_class": "generation_direct",
                "increment_deg": round(increment, 4),
                "occlusion_refs": [],
                "evidence": {
                    "rotation_component_deg": row["angle_deg"],
                    "increment_component_deg": round(increment, 4),
                    "threshold_config": {
                        "rom_axis_range": skeleton.by_id[row["joint"]]
                        .rom_euler_deg[row["axis"]]
                    },
                },
            }
        )

    # ---- 生成路径：FK 几何折角 vs 屈曲限位 ----
    gen_bend_rows = skeleton.bend_limit_violations(generated_positions)
    gen_bends = skeleton.geometric_bend_angles(generated_positions)
    for row in gen_bend_rows:
        j = skeleton.index[row["joint"]]
        f = row["frame"]
        prev_bend = float(gen_bends[f - 1, j]) if f > 0 else 0.0
        delta_bend = float(row["angle_deg"]) - prev_bend if np.isfinite(prev_bend) else None
        rows.append(
            {
                **row,
                "source": "generated_fk",
                "pose_source": "generated",
                "attribution": "generation_direct",
                "cause_class": "generation_direct",
                "increment_deg": None
                if delta_bend is None
                else round(delta_bend, 4),
                "occlusion_refs": [],
                "evidence": {"delta_bend_deg": None if delta_bend is None else round(delta_bend, 4)},
            }
        )

    # ---- 标记路径：插值后关键点重建几何折角 ----
    marker_bend_rows = skeleton.bend_limit_violations(marker_result.positions_filled)
    for row in marker_bend_rows:
        joint_id = row["joint"]
        f = row["frame"]
        defining = [joint_id]
        spec = skeleton.by_id[joint_id]
        if spec.parent:
            defining.append(spec.parent)
        child = skeleton.primary_child_of(joint_id)
        if child:
            defining.append(child)
        occ_refs: list[str] = []
        noise_refs: list[str] = []
        for marker in defining:
            occ_refs.extend(marker_result.occlusion_refs_at(marker, f))
            if marker_result.is_noise_frame(marker, f):
                noise_refs.append(f"NOISE-{marker}-{f}")
        occ_refs = sorted(set(occ_refs))
        noise_refs = sorted(set(noise_refs))
        if occ_refs:
            attribution = "gap_interpolation"
            cause_class = "marker_gap"
        elif noise_refs:
            attribution = "marker_noise"
            cause_class = "marker_quality"
        else:
            attribution = "marker_measurement"
            cause_class = "marker_quality"
        rows.append(
            {
                **row,
                "source": "marker_keypoint",
                "pose_source": "marker",
                "attribution": attribution,
                "cause_class": cause_class,
                "increment_deg": None,
                "occlusion_refs": occ_refs,
                "noise_refs": noise_refs,
                "evidence": {
                    "defining_markers": defining,
                    "cross_ref_frames": [f],
                },
            }
        )

    rows.sort(key=lambda r: (r["frame"], r["joint"], r["metric"], r["source"]))
    return rows


def detect_slip_segments(
    positions: np.ndarray,
    skeleton: Skeleton,
    config: PipelineConfig,
    source: str,
    marker_result: MarkerProcessResult | None = None,
) -> list[dict[str, Any]]:
    """按最低足部关键点高度与水平位移判定疑似滑步片段。"""
    groups = _foot_groups(skeleton)
    n = positions.shape[0]
    segments: list[dict[str, Any]] = []
    window = max(1, int(config.slip_window_frames))

    for side, markers in groups.items():
        idx = [skeleton.index[m] for m in markers if m in skeleton.index]
        if not idx:
            continue
        foot_xyz = positions[:, idx, :]
        foot_min_y = np.nanmin(foot_xyz[:, :, 1], axis=1)
        # 水平平面为 X-Z（Y 为竖直向上），不能取前两维 x-y
        foot_xy = np.nanmean(foot_xyz[:, :, [0, 2]], axis=1)  # 足部标记水平中心
        contact = foot_min_y <= config.contact_height_m

        speed = np.zeros(n)
        speed[1:] = np.linalg.norm(np.diff(foot_xy, axis=0), axis=1)
        window_disp = np.zeros(n)
        for f in range(window, n):
            window_disp[f] = np.linalg.norm(foot_xy[f] - foot_xy[f - window])

        moving = contact & (
            (speed >= config.slip_speed_m_per_frame)
            | (window_disp >= config.slip_window_disp_m)
        )
        for start, end in _bool_runs(moving):
            if end - start + 1 < int(getattr(config, "slip_min_run", 1)):
                continue
            seg_speed = speed[start : end + 1]
            path_disp = float(seg_speed.sum())
            net_disp = float(np.linalg.norm(foot_xy[end] - foot_xy[start]))
            occ_refs: list[str] = []
            noise_refs: list[str] = []
            if marker_result is not None and source == "marker_keypoint":
                for f in range(start, end + 1):
                    for marker in markers:
                        occ_refs.extend(marker_result.occlusion_refs_at(marker, f))
                        if marker_result.is_noise_frame(marker, f):
                            noise_refs.append(f"NOISE-{marker}-{f}")
            occ_refs = sorted(set(occ_refs))
            noise_refs = sorted(set(noise_refs))
            if source == "generated_fk":
                attribution = "generation_direct"
                cause_class = "generation_direct"
            elif occ_refs:
                attribution = "gap_interpolation"
                cause_class = "marker_gap"
            else:
                attribution = "marker_trajectory"
                cause_class = "marker_quality"
            segments.append(
                {
                    "side": side,
                    "foot": f"foot_{side}",
                    "start_frame": int(start),
                    "end_frame": int(end),
                    "frame_count": int(end - start + 1),
                    "peak_speed_m_per_frame": round(float(seg_speed.max()), 6),
                    "total_path_disp_m": round(path_disp, 6),
                    "net_disp_m": round(net_disp, 6),
                    "max_window_disp_m": round(float(window_disp[start : end + 1].max()), 6),
                    "contact_min_height_m": round(float(np.nanmin(foot_min_y[start : end + 1])), 6),
                    "source": source,
                    "attribution": attribution,
                    "cause_class": cause_class,
                    "occlusion_refs": occ_refs,
                    "noise_refs": noise_refs,
                    "thresholds": {
                        "contact_height_m": config.contact_height_m,
                        "slip_speed_m_per_frame": config.slip_speed_m_per_frame,
                        "slip_window_frames": window,
                        "slip_window_disp_m": config.slip_window_disp_m,
                    "slip_min_run": int(getattr(config, "slip_min_run", 1)),
                    },
                }
            )

    segments.sort(key=lambda s: (s["start_frame"], s["side"], s["source"]))
    return segments


def check_slips(
    skeleton: Skeleton,
    config: PipelineConfig,
    generated_positions: np.ndarray,
    marker_result: MarkerProcessResult,
) -> list[dict[str, Any]]:
    marker_segments = detect_slip_segments(
        marker_result.positions_filled,
        skeleton,
        config,
        source="marker_keypoint",
        marker_result=marker_result,
    )
    generated_segments = detect_slip_segments(
        generated_positions, skeleton, config, source="generated_fk"
    )
    return marker_segments + generated_segments


def _bool_runs(mask: np.ndarray) -> list[tuple[int, int]]:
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


def attribution_summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for row in rows:
        key = str(row.get("attribution", "unknown"))
        summary[key] = summary.get(key, 0) + 1
    return dict(sorted(summary.items()))
