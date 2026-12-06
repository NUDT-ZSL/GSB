"""灯幕正交投影、栅格化与轮廓连通性诊断。

投影模型：灯幕为三维平面，给定原点 ``origin`` 与法向 ``normal``（非零，
已在 schema 阶段校验）。由法向与木偶竖直参考轴构造正交基
``u = normalize(cross(up, n))``、``v = cross(n, u)``，
木偶点 ``(x, y, 0)`` 正交投影到屏幕坐标 ``(s, t)``，再按栅格参数
映射为像素坐标 ``(col, row)``（行向下为正，与图像数组一致）。

栅格化：骨骼边按笔画宽度做粗线段距离场盖章，关节按半径盖圆盘，
得到布尔前景掩膜。连通性诊断包含 8 邻接前景连通块、4 邻接背景
闭合环（孔洞）与跨块断裂缺口测量。
"""

from __future__ import annotations

import math
from collections import deque
from typing import Any, Iterable

import numpy as np


class ScreenProjector:
    def __init__(self, screen: dict[str, Any]) -> None:
        self.origin = np.asarray(screen["origin"], dtype=float)
        normal = np.asarray(screen["normal"], dtype=float)
        self.normal = normal / np.linalg.norm(normal)
        up_ref = np.array([0.0, 1.0, 0.0])
        u = np.cross(up_ref, self.normal)
        if np.linalg.norm(u) < 1e-9:
            up_ref = np.array([1.0, 0.0, 0.0])
            u = np.cross(up_ref, self.normal)
        self.u_axis = u / np.linalg.norm(u)
        self.v_axis = np.cross(self.normal, self.u_axis)

        grid = screen["grid"]
        self.width_px = int(grid["width_px"])
        self.height_px = int(grid["height_px"])
        self.units_per_pixel = float(grid["units_per_pixel"])
        self.center_s = float(grid.get("center_s", 0.0))
        self.center_t = float(grid.get("center_t", 0.0))
        half_w = self.width_px * self.units_per_pixel / 2.0
        half_h = self.height_px * self.units_per_pixel / 2.0
        self.s_min = self.center_s - half_w
        self.s_max = self.center_s + half_w
        self.t_min = self.center_t - half_h
        self.t_max = self.center_t + half_h

        regions = screen.get("regions", {})
        self.region_cols = int(regions.get("cols", 4))
        self.region_rows = int(regions.get("rows", 3))
        self.region_prefix = str(regions.get("id_prefix", "REGION"))

    def project_xy(self, x: float, y: float) -> dict[str, float]:
        point = np.array([float(x), float(y), 0.0], dtype=float)
        relative = point - self.origin
        s = float(np.dot(relative, self.u_axis))
        t = float(np.dot(relative, self.v_axis))
        px = (s - self.s_min) / self.units_per_pixel
        py = (self.t_max - t) / self.units_per_pixel
        return {"s": s, "t": t, "px": px, "py": py}

    def region_id_at_pixel(self, px: float, py: float) -> str:
        col = int(math.floor(px / (self.width_px / self.region_cols)))
        row = int(math.floor(py / (self.height_px / self.region_rows)))
        col = min(max(col, 0), self.region_cols - 1)
        row = min(max(row, 0), self.region_rows - 1)
        return f"{self.region_prefix}-r{row}-c{col}"

    def region_bounds_pixels(self) -> list[dict[str, Any]]:
        bounds = []
        cell_w = self.width_px / self.region_cols
        cell_h = self.height_px / self.region_rows
        for row in range(self.region_rows):
            for col in range(self.region_cols):
                bounds.append(
                    {
                        "region_id": f"{self.region_prefix}-r{row}-c{col}",
                        "col_min": col * cell_w,
                        "col_max": (col + 1) * cell_w,
                        "row_min": row * cell_h,
                        "row_max": (row + 1) * cell_h,
                        "center_px": [(col + 0.5) * cell_w, (row + 0.5) * cell_h],
                    }
                )
        return bounds


def _stamp_segment(
    mask: np.ndarray,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    radius_px: float,
) -> None:
    height, width = mask.shape
    pad = radius_px + 1.0
    col_start = max(0, int(math.floor(min(x0, x1) - pad)))
    col_end = min(width - 1, int(math.ceil(max(x0, x1) + pad)))
    row_start = max(0, int(math.floor(min(y0, y1) - pad)))
    row_end = min(height - 1, int(math.ceil(max(y0, y1) + pad)))
    if col_start > col_end or row_start > row_end:
        return
    cols = np.arange(col_start, col_end + 1)
    rows = np.arange(row_start, row_end + 1)
    grid_col, grid_row = np.meshgrid(cols, rows)
    dx = x1 - x0
    dy = y1 - y0
    length_sq = dx * dx + dy * dy
    if length_sq <= 1e-12:
        distance = np.hypot(grid_col - x0, grid_row - y0)
    else:
        t = np.clip(
            ((grid_col - x0) * dx + (grid_row - y0) * dy) / length_sq, 0.0, 1.0
        )
        closest_x = x0 + t * dx
        closest_y = y0 + t * dy
        distance = np.hypot(grid_col - closest_x, grid_row - closest_y)
    mask[row_start : row_end + 1, col_start : col_end + 1] |= distance <= radius_px


def _stamp_disk(mask: np.ndarray, cx: float, cy: float, radius_px: float) -> None:
    _stamp_segment(mask, cx, cy, cx, cy, radius_px)


def rasterize_contour(
    projector: ScreenProjector,
    segments: Iterable[dict[str, Any]],
    disks: Iterable[dict[str, Any]],
) -> np.ndarray:
    """栅格化影子轮廓。

    segments: ``{"p0_xy":[x,y], "p1_xy":[x,y], "width_units":float}``
    disks:    ``{"xy":[x,y], "radius_units":float}``
    """
    mask = np.zeros((projector.height_px, projector.width_px), dtype=bool)
    upp = projector.units_per_pixel
    for segment in segments:
        p0 = projector.project_xy(*segment["p0_xy"])
        p1 = projector.project_xy(*segment["p1_xy"])
        radius_px = max(0.6, float(segment["width_units"]) / (2.0 * upp))
        _stamp_segment(mask, p0["px"], p0["py"], p1["px"], p1["py"], radius_px)
    for disk in disks:
        point = projector.project_xy(*disk["xy"])
        radius_px = max(0.6, float(disk["radius_units"]) / upp)
        _stamp_disk(mask, point["px"], point["py"], radius_px)
    return mask


def foreground_pixel_coords(mask: np.ndarray) -> np.ndarray:
    rows, cols = np.nonzero(mask)
    return np.column_stack([cols, rows]).astype(int)  # [col, row]


def label_components(mask: np.ndarray, connectivity: int = 8) -> tuple[np.ndarray, int]:
    """迭代 BFS 连通块标记，返回标签图（0=背景）与块数。"""
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    neighbors = (
        [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
        if connectivity == 8
        else [(-1, 0), (1, 0), (0, -1), (0, 1)]
    )
    component_id = 0
    for start_row in range(height):
        for start_col in range(width):
            if not mask[start_row, start_col] or labels[start_row, start_col] != 0:
                continue
            component_id += 1
            labels[start_row, start_col] = component_id
            queue = deque([(start_row, start_col)])
            while queue:
                row, col = queue.popleft()
                for dr, dc in neighbors:
                    nr, nc = row + dr, col + dc
                    if (
                        0 <= nr < height
                        and 0 <= nc < width
                        and mask[nr, nc]
                        and labels[nr, nc] == 0
                    ):
                        labels[nr, nc] = component_id
                        queue.append((nr, nc))
    return labels, component_id


def find_closed_loops(mask: np.ndarray) -> list[dict[str, Any]]:
    """统计闭合环：4 邻接背景连通块中不接触图像边界的孔洞。"""
    height, width = mask.shape
    background = ~mask
    labels, count = label_components(background, connectivity=4)
    loops: list[dict[str, Any]] = []
    for component_id in range(1, count + 1):
        coords = np.argwhere(labels == component_id)  # [row, col]
        touches_border = bool(
            np.any(coords[:, 0] == 0)
            or np.any(coords[:, 0] == height - 1)
            or np.any(coords[:, 1] == 0)
            or np.any(coords[:, 1] == width - 1)
        )
        if not touches_border:
            center_row = float(coords[:, 0].mean())
            center_col = float(coords[:, 1].mean())
            loops.append(
                {
                    "loop_id": f"LOOP-{len(loops) + 1:02d}",
                    "pixel_count": int(len(coords)),
                    "centroid_xy": [round(center_col, 2), round(center_row, 2)],
                    "bbox_xy": [
                        int(coords[:, 1].min()),
                        int(coords[:, 0].min()),
                        int(coords[:, 1].max()),
                        int(coords[:, 0].max()),
                    ],
                }
            )
    return loops


def _min_pair_distance(
    coords_a: np.ndarray, coords_b: np.ndarray
) -> tuple[float, list[int], list[int]]:
    """两组 [col,row] 像素间的最小欧氏距离及最近像素对（分块防内存峰值）。"""
    best_distance = float("inf")
    best_a = coords_a[0]
    best_b = coords_b[0]
    chunk = 256
    for start in range(0, len(coords_a), chunk):
        block_a = coords_a[start : start + chunk]
        delta = block_a[:, None, :] - coords_b[None, :, :]
        distances = np.sqrt((delta**2).sum(axis=2))
        flat_index = int(np.argmin(distances))
        local_a, local_b = np.unravel_index(flat_index, distances.shape)
        distance = float(distances[local_a, local_b])
        if distance < best_distance:
            best_distance = distance
            best_a = block_a[local_a]
            best_b = coords_b[local_b]
    return best_distance, [int(best_a[0]), int(best_a[1])], [
        int(best_b[0]),
        int(best_b[1]),
    ]


def find_breaks(mask: np.ndarray, labels: np.ndarray, component_count: int) -> list[dict[str, Any]]:
    """跨前景连通块检测断裂处，输出最近像素坐标与缺口宽度。"""
    if component_count <= 1:
        return []
    component_coords: dict[int, np.ndarray] = {}
    for component_id in range(1, component_count + 1):
        rows, cols = np.nonzero(labels == component_id)
        component_coords[component_id] = np.column_stack([cols, rows]).astype(int)
    breaks: list[dict[str, Any]] = []
    for i in range(1, component_count + 1):
        for j in range(i + 1, component_count + 1):
            distance, pixel_a, pixel_b = _min_pair_distance(
                component_coords[i], component_coords[j]
            )
            breaks.append(
                {
                    "break_id": f"BREAK-{len(breaks) + 1:02d}",
                    "component_a": f"FG-{i:02d}",
                    "component_b": f"FG-{j:02d}",
                    "pixel_a_xy": pixel_a,
                    "pixel_b_xy": pixel_b,
                    "gap_distance_px": round(distance, 3),
                    "gap_width_px": round(max(0.0, distance - 1.0), 3),
                }
            )
    breaks.sort(key=lambda item: item["gap_distance_px"])
    return breaks


def connectivity_diagnostics(mask: np.ndarray) -> dict[str, Any]:
    """完整连通性诊断：前景集合、连通块、闭合环、断裂缺口。"""
    coords = foreground_pixel_coords(mask)
    labels, component_count = label_components(mask, connectivity=8)
    components = []
    for component_id in range(1, component_count + 1):
        comp_coords = coords[labels[coords[:, 1], coords[:, 0]] == component_id]
        components.append(
            {
                "component_id": f"FG-{component_id:02d}",
                "pixel_count": int(len(comp_coords)),
                "bbox_xy": [
                    int(comp_coords[:, 0].min()),
                    int(comp_coords[:, 1].min()),
                    int(comp_coords[:, 0].max()),
                    int(comp_coords[:, 1].max()),
                ],
                "centroid_xy": [
                    round(float(comp_coords[:, 0].mean()), 2),
                    round(float(comp_coords[:, 1].mean()), 2),
                ],
            }
        )
    loops = find_closed_loops(mask)
    breaks = find_breaks(mask, labels, component_count)
    return {
        "grid": {"width_px": int(mask.shape[1]), "height_px": int(mask.shape[0])},
        "foreground_pixel_count": int(len(coords)),
        "foreground_pixels": coords.tolist(),
        "component_count": component_count,
        "components": components,
        "closed_loop_count": len(loops),
        "closed_loops": loops,
        "break_count": len(breaks),
        "breaks": breaks,
        "max_gap_width_px": max(
            (item["gap_width_px"] for item in breaks), default=0.0
        ),
    }


def diff_masks(mask_clamped: np.ndarray, mask_unclamped: np.ndarray) -> dict[str, Any]:
    """未钳制初始角度投影与钳制投影的差异像素统计。"""
    if mask_clamped.shape != mask_unclamped.shape:
        raise ValueError("两张掩膜栅格尺寸不一致，无法做差异统计")
    changed = mask_clamped ^ mask_unclamped
    added = mask_clamped & ~mask_unclamped
    removed = mask_unclamped & ~mask_clamped
    rows, cols = np.nonzero(changed)
    coords = np.column_stack([cols, rows]).astype(int)
    return {
        "clamped_foreground_count": int(mask_clamped.sum()),
        "unclamped_foreground_count": int(mask_unclamped.sum()),
        "changed_pixel_count": int(changed.sum()),
        "clamped_only_count": int(added.sum()),
        "unclamped_only_count": int(removed.sum()),
        "diff_pixels_xy": coords.tolist(),
        "diff_bbox_xy": (
            [int(cols.min()), int(rows.min()), int(cols.max()), int(rows.max())]
            if len(coords)
            else None
        ),
    }


def diff_by_region(
    projector: ScreenProjector, diff: dict[str, Any]
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for col, row in diff["diff_pixels_xy"]:
        region_id = projector.region_id_at_pixel(float(col), float(row))
        counts[region_id] = counts.get(region_id, 0) + 1
    return dict(sorted(counts.items()))
