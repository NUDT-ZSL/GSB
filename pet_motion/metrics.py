"""逐帧光流场、光流平滑度与目标轨迹连续性指标。

光流使用确定性分块匹配（SSD + NumPy stride tricks），不依赖 OpenCV；
所有计算无随机过程，同输入严格可复现。
"""

from __future__ import annotations

import numpy as np

from .text_parser import TextMotion
from .vision import bbox_center


def block_match_flow(
    frame_a: np.ndarray,
    frame_b: np.ndarray,
    block_size: int = 12,
    search_radius: int = 10,
    stride: int = 8,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """返回 (flow_u, flow_v, confidence)，网格覆盖在帧内部。"""
    gray_a = frame_a.mean(axis=2)
    gray_b = frame_b.mean(axis=2)
    height, width = gray_a.shape
    half = block_size // 2

    ys = np.arange(half, height - half, stride)
    xs = np.arange(half, width - half, stride)
    grid_y, grid_x = np.meshgrid(ys, xs, indexing="ij")
    flow_u = np.zeros(grid_y.shape, dtype=np.float64)
    flow_v = np.zeros_like(flow_u)
    confidence = np.zeros_like(flow_u)

    offsets = np.arange(-search_radius, search_radius + 1)
    for idx, (cy, cx) in enumerate(zip(grid_y.ravel(), grid_x.ravel())):
        patch_a = gray_a[cy - half:cy + half, cx - half:cx + half]
        best_cost = np.inf
        best_dy = best_dx = 0
        # 必须初始化为 inf：越界候选不参与计算，否则残留旧网格的代价
        costs = np.full(offsets.size * offsets.size, np.inf)
        k = 0
        for dy in offsets:
            ty = cy + dy
            if ty - half < 0 or ty + half > height:
                k += offsets.size
                continue
            for dx in offsets:
                tx = cx + dx
                if tx - half < 0 or tx + half > width:
                    k += 1
                    continue
                patch_b = gray_b[ty - half:ty + half, tx - half:tx + half]
                cost = float(np.sum((patch_a - patch_b) ** 2))
                costs[k] = cost
                k += 1
                if cost < best_cost:
                    best_cost = cost
                    best_dy, best_dx = int(dy), int(dx)
        row, col = np.unravel_index(idx, grid_y.shape)
        flow_v[row, col] = best_dy
        flow_u[row, col] = best_dx
        valid = costs[np.isfinite(costs)]
        if valid.size >= 2:
            ordered = np.sort(valid)
            second = ordered[1] if ordered.size > 1 else ordered[0]
            confidence[row, col] = float(
                (second - best_cost) / (second + 1e-9)
            )
    return flow_u, flow_v, confidence


def compute_all_flows(
    frames: list[np.ndarray],
) -> list[dict]:
    """逐帧计算光流与相邻光流变化量。"""
    flows: list[dict] = []
    prev_u = prev_v = None
    for index in range(len(frames) - 1):
        flow_u, flow_v, confidence = block_match_flow(frames[index], frames[index + 1])
        entry = {
            "frame_pair": [index, index + 1],
            "flow_u_mean": float(flow_u.mean()),
            "flow_v_mean": float(flow_v.mean()),
            "flow_magnitude_mean": float(
                np.sqrt(flow_u**2 + flow_v**2).mean()
            ),
            "confidence_mean": float(confidence.mean()),
        }
        if prev_u is not None:
            change = np.sqrt((flow_u - prev_u) ** 2 + (flow_v - prev_v) ** 2)
            entry["flow_change_l2_mean"] = float(change.mean())
            entry["flow_change_l2_p50"] = float(np.quantile(change, 0.5))
            entry["flow_change_l2_p90"] = float(np.quantile(change, 0.9))
            entry["flow_change_l2_p99"] = float(np.quantile(change, 0.99))
            entry["flow_change_l2_max"] = float(change.max())
        flows.append(entry)
        prev_u, prev_v = flow_u, flow_v
    return flows


def flow_smoothness_report(flows: list[dict]) -> dict:
    changes = [
        entry["flow_change_l2_mean"]
        for entry in flows
        if "flow_change_l2_mean" in entry
    ]
    p90 = [
        entry["flow_change_l2_p90"]
        for entry in flows
        if "flow_change_l2_p90" in entry
    ]
    if not changes:
        return {
            "flow_change_p50": 0.0,
            "flow_change_p90": 0.0,
            "flow_change_p99": 0.0,
            "flow_change_mean": 0.0,
            "sample_count": 0,
        }
    array = np.array(changes)
    return {
        "flow_change_p50": float(np.quantile(array, 0.5)),
        "flow_change_p90": float(np.quantile(array, 0.9)),
        "flow_change_p99": float(np.quantile(array, 0.99)),
        "flow_change_mean": float(array.mean()),
        "flow_change_pair_p90_max": float(np.max(p90)),
        "sample_count": len(changes),
    }


def trajectory_report(
    bboxes: list[tuple[int, int, int, int]],
    text_motion: TextMotion,
) -> dict:
    """包围盒中心点位移的单调性与方向一致性。"""
    centers = np.array([bbox_center(box) for box in bboxes])
    displacements = np.diff(centers, axis=0)
    distances = np.linalg.norm(displacements, axis=1)
    total_path = float(distances.sum())
    net = centers[-1] - centers[0]
    net_distance = float(np.linalg.norm(net))

    if text_motion.locomotion and total_path > 1e-6:
        ref = np.array([text_motion.dir_x, text_motion.dir_y])
        cosines = (displacements @ ref) / (distances + 1e-9)
        moving = distances > 0.5
        direction_consistency = (
            float(np.clip(cosines[moving], -1.0, 1.0).mean())
            if moving.any()
            else 0.0
        )
        aligned_steps = int(((cosines > 0.0) & moving).sum())
        dominant_axis = 0 if abs(ref[0]) >= abs(ref[1]) else 1
        axis_steps = displacements[moving, dominant_axis]
        monotonicity = (
            float((np.sign(axis_steps) == np.sign(ref[dominant_axis])).mean())
            if axis_steps.size
            else 0.0
        )
    else:
        direction_consistency = 1.0 if total_path <= 0.5 else 0.0
        aligned_steps = 0
        monotonicity = 1.0 if total_path <= 0.5 else 0.0

    straightness = (
        float(net_distance / total_path) if total_path > 1e-6 else 1.0
    )
    return {
        "centers": [[float(x), float(y)] for x, y in centers],
        "total_path_length": total_path,
        "net_displacement": net_distance,
        "straightness": straightness,
        "direction_consistency": direction_consistency,
        "aligned_step_count": aligned_steps,
        "monotonicity": monotonicity,
        "mean_step_distance": float(distances.mean()),
    }
