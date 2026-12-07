"""逐帧标记点解析、层级规范化、遮挡插值与遮挡/噪声清单（要求 1）。"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .config import PipelineConfig
from .errors import InputLoadError
from .skeleton import Skeleton


@dataclass
class MarkerDataset:
    path: Path
    fps: int
    frame_base: int
    frame_numbers: list[int]
    marker_ids: list[str]
    positions_raw: np.ndarray  # (N, K_file, 3)，缺失为 NaN
    visible_raw: np.ndarray  # (N, K_file) bool


def load_marker_dataset(path: str | Path) -> MarkerDataset:
    path = Path(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise InputLoadError(f"标记点文件不存在: {path}") from exc
    except json.JSONDecodeError as exc:
        raise InputLoadError(f"标记点 JSON 解析失败 {path}: {exc}") from exc

    frames = payload.get("frames")
    if not isinstance(frames, list) or not frames:
        raise InputLoadError(f"标记点文件缺少非空 frames 列表: {path}")

    marker_ids = list(payload.get("markers") or [])
    if not marker_ids:
        marker_ids = list(frames[0].get("positions", {}).keys())
    k_file = len(marker_ids)
    marker_index = {m: i for i, m in enumerate(marker_ids)}

    frame_numbers: list[int] = []
    positions = np.full((len(frames), k_file, 3), np.nan, dtype=float)
    visible = np.zeros((len(frames), k_file), dtype=bool)
    for f, frame in enumerate(frames):
        frame_numbers.append(int(frame.get("frame", f)))
        pos_map = frame.get("positions", {}) or {}
        vis_map = frame.get("visibility", {}) or {}
        for marker, idx in marker_index.items():
            coord = pos_map.get(marker)
            is_vis = bool(vis_map.get(marker, coord is not None))
            visible[f, idx] = is_vis and coord is not None
            if coord is not None:
                arr = np.asarray(coord, dtype=float)
                if arr.shape != (3,):
                    raise InputLoadError(
                        f"标记点 {marker} 第 {f} 帧坐标不是 3 维: {coord}",
                        details={"frame": f, "marker": marker},
                    )
                positions[f, idx, :] = arr

    return MarkerDataset(
        path=path,
        fps=int(payload.get("fps", 30)),
        frame_base=int(payload.get("frame_index_base", 0)),
        frame_numbers=frame_numbers,
        marker_ids=marker_ids,
        positions_raw=positions,
        visible_raw=visible,
    )


@dataclass
class MarkerProcessResult:
    num_frames: int
    marker_ids: list[str]  # 与骨架对齐后的顺序
    positions_raw: np.ndarray  # (N, K, 3) 对齐骨架，缺失 NaN
    visible_raw: np.ndarray  # (N, K)
    positions_filled: np.ndarray  # 插值后（边缘缺口仍为 NaN）
    filled_mask: np.ndarray  # (N, K) 该帧由插值补全
    unfilled_mask: np.ndarray  # (N, K) 边缘缺口无法补
    positions_normalized: np.ndarray  # 根节点相对坐标（米）
    occlusion_issues: list[dict[str, Any]] = field(default_factory=list)
    noise_issues: list[dict[str, Any]] = field(default_factory=list)
    occlusion_index: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    occlusion_frame_lookup: dict[tuple[str, int], str] = field(default_factory=dict)
    noise_frame_lookup: set[tuple[str, int]] = field(default_factory=set)

    @property
    def issues(self) -> list[dict[str, Any]]:
        return self.occlusion_issues + self.noise_issues

    def occlusion_refs_at(self, marker: str, frame: int) -> list[str]:
        """返回某标记在某帧所属遮挡区间的 issue_id 列表（用于归因交叉）。"""
        refs: list[str] = []
        for occ in self.occlusion_index.get(marker, []):
            if int(occ["start_frame"]) <= frame <= int(occ["end_frame"]):
                refs.append(str(occ["issue_id"]))
        return refs

    def is_noise_frame(self, marker: str, frame: int) -> bool:
        return (marker, frame) in self.noise_frame_lookup

    def keypoint_rows(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        root_idx = self.marker_ids.index("root") if "root" in self.marker_ids else 0
        for f in range(self.num_frames):
            root_xyz = self.positions_filled[f, root_idx]
            for k, marker in enumerate(self.marker_ids):
                xyz = self.positions_normalized[f, k]
                rows.append(
                    {
                        "frame": f,
                        "marker": marker,
                        "x": None if np.isnan(xyz[0]) else round(float(xyz[0]), 6),
                        "y": None if np.isnan(xyz[1]) else round(float(xyz[1]), 6),
                        "z": None if np.isnan(xyz[2]) else round(float(xyz[2]), 6),
                        "root_x": None if np.isnan(root_xyz[0]) else round(float(root_xyz[0]), 6),
                        "root_y": None if np.isnan(root_xyz[1]) else round(float(root_xyz[1]), 6),
                        "root_z": None if np.isnan(root_xyz[2]) else round(float(root_xyz[2]), 6),
                        "visible": bool(self.visible_raw[f, k]),
                        "filled": bool(self.filled_mask[f, k]),
                        "unfilled": bool(self.unfilled_mask[f, k]),
                    }
                )
        return rows

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "num_frames": self.num_frames,
            "marker_count": len(self.marker_ids),
            "occlusion_count": len(self.occlusion_issues),
            "noise_count": len(self.noise_issues),
            "occlusion_issues": self.occlusion_issues,
            "noise_issues": self.noise_issues,
        }


def process_markers(
    dataset: MarkerDataset,
    skeleton: Skeleton,
    config: PipelineConfig,
) -> MarkerProcessResult:
    """对齐骨架节点、插值缺口、输出遮挡与噪声清单。"""
    marker_ids = list(skeleton.ids)
    file_index = {m: i for i, m in enumerate(dataset.marker_ids)}
    missing_in_file = [m for m in marker_ids if m not in file_index]
    if missing_in_file:
        raise InputLoadError(
            "标记点轨迹缺少骨架所需标记",
            details={"missing_markers": missing_in_file},
        )

    n = len(dataset.frame_numbers)
    k = len(marker_ids)
    raw = np.full((n, k, 3), np.nan, dtype=float)
    visible = np.zeros((n, k), dtype=bool)
    for j, marker in enumerate(marker_ids):
        src = file_index[marker]
        raw[:, j, :] = dataset.positions_raw[:, src, :]
        visible[:, j] = dataset.visible_raw[:, src]

    missing = ~visible | np.isnan(raw[..., 0])
    filled = raw.copy()
    filled_mask = np.zeros((n, k), dtype=bool)
    unfilled_mask = np.zeros((n, k), dtype=bool)

    for j in range(k):
        miss_frames = np.where(missing[:, j])[0]
        if miss_frames.size == 0:
            continue
        visible_frames = np.where(~missing[:, j])[0]
        for run_start, run_end in _runs(miss_frames):
            before = [f for f in visible_frames if f < run_start]
            after = [f for f in visible_frames if f > run_end]
            if before and after:
                f0, f1 = before[-1], after[0]
                for f in range(run_start, run_end + 1):
                    alpha = (f - f0) / max(1, f1 - f0)
                    filled[f, j, :] = raw[f0, j, :] + alpha * (
                        raw[f1, j, :] - raw[f0, j, :]
                    )
                    filled_mask[f, j] = True
            else:
                for f in range(run_start, run_end + 1):
                    unfilled_mask[f, j] = True

    root_idx = skeleton.index[skeleton.root_id]
    normalized = filled - filled[:, root_idx, :][:, None, :]
    # 根坐标自身在根缺口未补时为 NaN；样本中根始终可见
    normalized[np.isnan(filled)] = np.nan

    result = MarkerProcessResult(
        num_frames=n,
        marker_ids=marker_ids,
        positions_raw=raw,
        visible_raw=visible,
        positions_filled=filled,
        filled_mask=filled_mask,
        unfilled_mask=unfilled_mask,
        positions_normalized=normalized,
    )

    _build_occlusion_list(result, missing, marker_ids)
    _build_noise_list(result, skeleton, config)
    return result


def _runs(frames: np.ndarray) -> list[tuple[int, int]]:
    if frames.size == 0:
        return []
    runs: list[tuple[int, int]] = []
    start = int(frames[0])
    prev = start
    for value in frames[1:]:
        value = int(value)
        if value == prev + 1:
            prev = value
        else:
            runs.append((start, prev))
            start = prev = value
    runs.append((start, prev))
    return runs


def _build_occlusion_list(
    result: MarkerProcessResult, missing: np.ndarray, marker_ids: list[str]
) -> None:
    for j, marker in enumerate(marker_ids):
        for start, end in _runs(np.where(missing[:, j])[0]):
            issue_id = f"OCC-{marker}-{start}-{end}"
            record = {
                "issue_id": issue_id,
                "kind": "occlusion",
                "frame": start,
                "start_frame": start,
                "end_frame": end,
                "marker": marker,
                "gap_length": end - start + 1,
                "filled_count": int(result.filled_mask[start : end + 1, j].sum()),
                "unfilled_count": int(result.unfilled_mask[start : end + 1, j].sum()),
                "fill_method": "linear_interp_both_sides"
                if result.filled_mask[start, j]
                else "edge_unfilled",
            }
            result.occlusion_issues.append(record)
            result.occlusion_index.setdefault(marker, []).append(record)
            for f in range(start, end + 1):
                result.occlusion_frame_lookup[(marker, f)] = issue_id


def _build_noise_list(
    result: MarkerProcessResult, skeleton: Skeleton, config: PipelineConfig
) -> None:
    n = result.num_frames
    positions = result.positions_filled
    for j, marker in enumerate(result.marker_ids):
        spec = skeleton.by_id[marker]
        if spec.parent is None:
            continue  # 根标记没有“所在肢段”长度可核对
        parent_j = skeleton.index[spec.parent]
        rest_len = float(np.linalg.norm(spec.rest_offset))
        if rest_len <= 1e-9:
            continue
        segment_length = np.linalg.norm(
            positions[:, j, :] - positions[:, parent_j, :], axis=1
        )
        length_dev = np.abs(segment_length - rest_len) / rest_len
        # 相对邻帧的二阶差分加速度（米/帧^2）
        accel = np.full(n, np.nan)
        delta = positions[1:, j, :] - positions[:-1, j, :]
        accel[1:-1] = np.linalg.norm(delta[1:] - delta[:-1], axis=1)
        for f in range(1, n - 1):
            if not result.visible_raw[f, j]:
                continue  # 噪声判定只针对原始可见帧，避免把插值误判为噪声
            accel_mag = float(accel[f])
            len_dev = float(length_dev[f])
            if (
                accel_mag >= config.noise_accel_thr_m
                and len_dev >= config.noise_seg_len_dev_thr
            ):
                issue_id = f"NOISE-{marker}-{f}"
                record = {
                    "issue_id": issue_id,
                    "kind": "noise",
                    "frame": f,
                    "start_frame": f,
                    "end_frame": f,
                    "marker": marker,
                    "gap_length": 0,
                    "accel_mag_m_per_frame2": round(accel_mag, 6),
                    "accel_threshold": config.noise_accel_thr_m,
                    "segment_length_m": round(float(segment_length[f]), 6),
                    "segment_rest_length_m": round(rest_len, 6),
                    "seg_len_dev": round(len_dev, 6),
                    "seg_len_dev_threshold": config.noise_seg_len_dev_thr,
                    "criteria": ["accel_above_threshold", "seg_length_deviation_above_threshold"],
                }
                result.noise_issues.append(record)
                result.noise_frame_lookup.add((marker, f))


def write_keypoints_csv(path: str | Path, result: MarkerProcessResult) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = result.keypoint_rows()
    fieldnames = [
        "frame",
        "marker",
        "x",
        "y",
        "z",
        "root_x",
        "root_y",
        "root_z",
        "visible",
        "filled",
        "unfilled",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_issues_csv(path: str | Path, result: MarkerProcessResult) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "issue_id",
        "kind",
        "frame",
        "start_frame",
        "end_frame",
        "marker",
        "gap_length",
        "filled_count",
        "fill_method",
        "accel_mag_m_per_frame2",
        "seg_len_dev",
    ]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for issue in result.issues:
            writer.writerow(issue)
    return path


def write_keypoints_json(path: str | Path, result: MarkerProcessResult) -> Path:
    """导出规范化关键点表 JSON：根相对坐标 + 世界坐标 + 可见/插值标记。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    root_idx = result.marker_ids.index("root") if "root" in result.marker_ids else 0
    frames: list[dict[str, Any]] = []
    for f in range(result.num_frames):
        root_world = result.positions_filled[f, root_idx]
        keypoints: dict[str, Any] = {}
        for k, marker in enumerate(result.marker_ids):
            norm_xyz = result.positions_normalized[f, k]
            world_xyz = result.positions_filled[f, k]
            keypoints[marker] = {
                "xyz_normalized_root_relative_m": [
                    None if np.isnan(v) else round(float(v), 6) for v in norm_xyz
                ],
                "xyz_world_m": [
                    None if np.isnan(v) else round(float(v), 6) for v in world_xyz
                ],
                "visible": bool(result.visible_raw[f, k]),
                "filled_by_interpolation": bool(result.filled_mask[f, k]),
                "unfilled_edge_gap": bool(result.unfilled_mask[f, k]),
            }
        frames.append(
            {
                "frame": f,
                "root_position_world_m": [
                    None if np.isnan(v) else round(float(v), 6) for v in root_world
                ],
                "keypoints": keypoints,
            }
        )
    payload = {
        "format": "gsb-normalized-keypoints-v1",
        "coordinate_convention": "Y-up; forward +Z; normalized = world - root_world",
        "frame_index_base": 0,
        "num_frames": result.num_frames,
        "marker_ids": result.marker_ids,
        "frames": frames,
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path
