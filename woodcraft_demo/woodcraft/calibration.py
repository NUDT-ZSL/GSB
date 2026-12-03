"""轮廓标定：分割工具细长主体与工件轮廓，恢复端点与工作台平面约束。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np

from .config import (
    BG_TOOL_RGB,
    BG_WORKPIECE_RGB,
    PLANE_MARGIN_PX,
)
from .geometry import (
    convex_hull,
    quad_map,
    ray_polygon_t,
    rdp_simplify,
    unit_vector,
)
from .vision import (
    background_distance_mask,
    contour_pixels,
    fill_holes,
    largest_component,
    load_rgb,
    marker_centroid,
    marker_mask,
    pca_axis,
)


@dataclass
class PlaneConstraint:
    """工作台接触面在工件坐标系与图像像素坐标系下的平面约束。"""

    quad_px: list[list[float]]            # Q00,Q10,Q11,Q01（像素，已按 X/Y 方向标定）
    board_mm: tuple[float, float, float]  # L, W, T
    normal_w: tuple[float, float, float] = (0.0, 0.0, 1.0)
    equation_w: str = "0*x + 0*y + 1*z + 0 = 0  (接触面 z=0)"
    ax_px_per_mm: tuple[float, float] = (0.0, 0.0)   # +X 方向每毫米像素向量
    ay_px_per_mm: tuple[float, float] = (0.0, 0.0)   # +Y 方向每毫米像素向量
    normal_projection_px: Optional[list[float]] = None
    thickness_shift_px: Optional[list[float]] = None
    fit_diagnostics: dict[str, Any] = field(default_factory=dict)

    def map_norm(self, s: float, t: float) -> tuple[float, float]:
        return quad_map(self.quad_px, s, t)

    def direction_to_image(self, direction_w: tuple[float, float, float]):
        """工件坐标系单位方向 -> (图像平面单位方向, 该方向每毫米像素长度)。

        先把方向投影到接触面 z=0；纯法向方向在平面上无切向行程，返回 None。
        """
        d = np.asarray(direction_w, dtype=np.float64)
        n = np.asarray(self.normal_w, dtype=np.float64)
        d_plane = d - float(d @ n) * n
        if float(np.linalg.norm(d_plane)) < 1e-9:
            return None
        px_vec = d_plane[0] * np.asarray(self.ax_px_per_mm) + d_plane[1] * np.asarray(self.ay_px_per_mm)
        scale = float(np.linalg.norm(px_vec))
        unit = px_vec / scale
        return (float(unit[0]), float(unit[1])), scale

    def max_travel_px(self, origin_px: tuple[float, float], direction_img: tuple[float, float],
                       margin_px: float = PLANE_MARGIN_PX) -> Optional[float]:
        t = ray_polygon_t(origin_px, direction_img, self.quad_px)
        if t is None:
            return None
        return max(0.0, t - margin_px)

    def to_dict(self) -> dict[str, Any]:
        return {
            "coordinate_frames": {
                "workpiece": {
                    "unit": "mm",
                    "equation": self.equation_w,
                    "coefficients_ax_by_cz_d": [0.0, 0.0, 1.0, 0.0],
                    "normal": list(self.normal_w),
                    "contact_face": "top surface z=0",
                    "board_mm": {"length_x": self.board_mm[0], "width_y": self.board_mm[1],
                                 "thickness_z": self.board_mm[2]},
                },
                "image_pixel": {
                    "unit": "pixel",
                    "quad_order_Q00_Q10_Q11_Q01": self.quad_px,
                    "affine_origin_Q00": self.quad_px[0],
                    "axis_x_px_per_mm": list(self.ax_px_per_mm),
                    "axis_y_px_per_mm": list(self.ay_px_per_mm),
                    "plane_region_polygon": self.quad_px,
                    "normal_projection_unit_px": self.normal_projection_px,
                    "thickness_shift_px": self.thickness_shift_px,
                },
            },
            "fit_diagnostics": self.fit_diagnostics,
        }


def _fit_top_quad(top_mask: np.ndarray) -> tuple[list[list[float]], dict[str, Any]]:
    """从顶面掩膜恢复四边形四角，按相机约定标注 Q00,Q10,Q11,Q01。"""
    filled = fill_holes(top_mask)
    component = largest_component(filled)
    if int(component.sum()) < 500:
        raise ValueError("工件顶面分割失败：最大连通域过小")
    boundary = contour_pixels(component)
    hull = convex_hull(boundary)

    chosen: list[list[float]] | None = None
    used_epsilon = None
    for epsilon in (0.8, 1.4, 2.2, 3.2, 4.5, 6.0, 8.0, 11.0):
        closed = hull + [hull[0]]
        simplified = rdp_simplify(closed, epsilon)
        corners = simplified[:-1] if len(simplified) > 1 and np.allclose(simplified[-1], simplified[0], atol=1.0) else simplified
        if len(corners) == 4:
            chosen = corners
            used_epsilon = epsilon
            break
    if chosen is None:
        # 兜底：在凸包顶点中按面积最大四边形选取
        chosen = _largest_quad_from_hull(hull)
        used_epsilon = -1.0

    corners = [np.asarray(p, dtype=np.float64) for p in chosen]
    quad_arr, label_info = _label_quad_corners(corners)
    lengths = label_info["cycle_edge_lengths"]
    quad = [[float(p[0]), float(p[1])] for p in quad_arr]
    diag = {
        "top_mask_pixels": int(top_mask.sum()),
        "component_pixels": int(component.sum()),
        "hull_vertices": len(hull),
        "rdp_epsilon": used_epsilon,
        "edge_lengths_px": [round(v, 2) for v in lengths],
        "label_rule": label_info["rule"],
    }
    return quad, diag


def _label_quad_corners(corners: list[np.ndarray]) -> tuple[list[np.ndarray], dict]:
    """把 RDP 得到的四个循环角点标注为 Q00,Q10,Q11,Q01。

    固定斜投影相机约定（与生成器一致）：
    - 板长 X 边明显长于板宽 Y 边（约 2.6:1）；
    - +X 的图像方向 v 分量为正（向右下）；
    - +Y 的图像方向 v 分量为负（向右上）。
    据此先定向长边沿为 Q00->Q10，再用 Q00 处短边邻点的方向区分
    前侧 t=0 边（邻点沿 +Y，dv<0）与后侧 t=1 边。
    """
    n = len(corners)
    adjacency: dict[int, list[int]] = {i: [] for i in range(n)}
    cycle_edges: list[tuple[int, int]] = []
    for i in range(n):
        j = (i + 1) % n
        adjacency[i].extend([j])
        adjacency[j].append(i)
        cycle_edges.append((i, j))
    edge_lengths = [float(np.linalg.norm(corners[j] - corners[i])) for i, j in cycle_edges]
    max_len = max(edge_lengths)
    long_edges = [(i, j) for i, j in cycle_edges
                  if float(np.linalg.norm(corners[j] - corners[i])) > 0.55 * max_len]

    for i, j in long_edges:
        a, b = corners[i], corners[j]
        if (b - a)[1] > 0:  # 定向为 +X 图像方向（dv>0）
            x0, xl = i, j
        else:
            x0, xl = j, i
        x0_point, xl_point = corners[x0], corners[xl]
        other_neighbors = [k for k in adjacency[x0] if k != xl]
        if not other_neighbors:
            continue
        y_neighbor = other_neighbors[0]
        y_vec = corners[y_neighbor] - x0_point
        if y_vec[1] < 0:  # Q00 -> Q01 沿 +Y（向上）
            q00, q10, q01 = x0_point, xl_point, corners[y_neighbor]
            used = {x0, xl, y_neighbor}
            q11 = next(corners[k] for k in range(n) if k not in used)
            return [q00, q10, q11, q01], {
                "rule": "long X edge oriented dv>0; Q00 short neighbor dv<0 => +Y",
                "cycle_edge_lengths": edge_lengths,
            }
    # 兜底：按最长边 + 简单方向约定
    i = int(np.argmax(edge_lengths))
    j = (i + 1) % n
    if (corners[j] - corners[i])[1] < 0:
        i, j = j, i
    return [corners[i], corners[j], corners[(j + 1) % n], corners[(i - 1) % n]], {
        "rule": "fallback longest-edge labeling",
        "cycle_edge_lengths": edge_lengths,
    }


def _largest_quad_from_hull(hull: list[list[float]]) -> list[list[float]]:
    pts = [np.asarray(p) for p in hull]
    best_area = -1.0
    best: list[list[float]] = hull[:4]
    n = len(pts)
    if n <= 4:
        return hull
    step = max(1, n // 24)
    idxs = list(range(0, n, step))
    for i in range(len(idxs)):
        for j in range(i + 1, len(idxs)):
            for k in range(j + 1, len(idxs)):
                for l in range(k + 1, len(idxs)):
                    quad = [pts[idxs[i]], pts[idxs[j]], pts[idxs[k]], pts[idxs[l]]]
                    area = abs(float(np.cross(quad[1] - quad[0], quad[2] - quad[0]))) + \
                        abs(float(np.cross(quad[2] - quad[0], quad[3] - quad[0])))
                    if area > best_area:
                        best_area = area
                        best = [list(map(float, p)) for p in quad]
    return best


def _recover_thickness_shift(arr: np.ndarray, quad: list[list[float]], thickness_mm: float) -> tuple[list[float], list[float]] | None:
    """从侧面暗色轮廓估计板厚方向像素位移 δ（顶面 -> 底面）。"""
    board_mask = background_distance_mask(arr, BG_WORKPIECE_RGB, tol=26)
    h, w = board_mask.shape
    shifts = []
    for corner_index in (0, 1):  # Q00、Q10 为前侧长边两端
        u, v = quad[corner_index]
        u0 = int(round(u))
        col_window = board_mask[:, max(0, u0 - 5):min(w, u0 + 6)]
        rows = np.nonzero(col_window)[0]
        if len(rows) == 0:
            continue
        v_bottom = float(rows.max())
        if v_bottom - v < 2 or v_bottom - v > 40:
            continue
        shifts.append((0.0, v_bottom - v))
    if not shifts:
        return None
    delta = np.mean(np.asarray(shifts), axis=0)
    az = -delta / thickness_mm  # 底面 z=-T：δ = -T * AZ
    az_unit = unit_vector(az)
    return [float(delta[0]), float(delta[1])], [float(az_unit[0]), float(az_unit[1])]


def calibrate_workpiece(image_path: str, dims) -> PlaneConstraint:
    """读取工件轮廓 PNG，分割顶面、拟合平面四边形并换算平面约束。"""
    arr = load_rgb(image_path)
    r = arr[:, :, 0].astype(np.int16)
    g = arr[:, :, 1].astype(np.int16)
    b = arr[:, :, 2].astype(np.int16)
    top_mask = (
        (r >= 180) & (r <= 238) & (g >= 140) & (g <= 206) & (b >= 88) & (b <= 168)
        & ((r - b) >= 45) & ((r - g) >= 16)
    )
    quad, diag = _fit_top_quad(top_mask)
    length_mm, width_mm, thickness_mm = dims.length_mm, dims.width_mm, dims.thickness_mm
    q00, q10, _q11, q01 = [np.asarray(p) for p in quad]
    ax = (q10 - q00) / length_mm
    ay = (q01 - q00) / width_mm

    thickness_info = _recover_thickness_shift(arr, quad, thickness_mm)
    delta = thickness_info[0] if thickness_info else None
    normal_proj = thickness_info[1] if thickness_info else None

    diag["recovered_axis_x_px_per_mm"] = [round(float(ax[0]), 4), round(float(ax[1]), 4)]
    diag["recovered_axis_y_px_per_mm"] = [round(float(ay[0]), 4), round(float(ay[1]), 4)]
    diag["image_size"] = [int(arr.shape[1]), int(arr.shape[0])]
    return PlaneConstraint(
        quad_px=quad,
        board_mm=(length_mm, width_mm, thickness_mm),
        ax_px_per_mm=(float(ax[0]), float(ax[1])),
        ay_px_per_mm=(float(ay[0]), float(ay[1])),
        normal_projection_px=normal_proj,
        thickness_shift_px=delta,
        fit_diagnostics=diag,
    )


def calibrate_tool(image_path: str, tool_id: str) -> dict[str, Any]:
    """标定单张工具照片：分割细长主体、PCA 主轴、确定工作端点像素坐标。"""
    arr = load_rgb(image_path)
    marker = marker_centroid(arr)
    mask = background_distance_mask(arr, BG_TOOL_RGB, tol=26) | marker_mask(arr)
    body = largest_component(mask)
    ys, xs = np.nonzero(body)
    if len(xs) < 50:
        raise ValueError(f"工具 {tool_id} 照片主体分割失败：像素数 {len(xs)}")
    pts = np.stack([xs.astype(np.float64), ys.astype(np.float64)], axis=1)
    centroid, axis = pca_axis(pts)

    if marker is not None:
        mx, my, marker_count = marker
        sign = 1.0 if (np.asarray([mx, my]) - centroid) @ axis >= 0 else -1.0
        endpoint = (mx, my)
        method = "tip_marker_centroid"
    else:
        # 无标记时用钢色工作端侧选向
        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)
        steel = (np.abs(r - 168) < 55) & (np.abs(g - 176) < 55) & (np.abs(b - 184) < 55)
        steel_pts = pts[steel[ys, xs]] if steel[ys, xs].any() else pts
        steel_centroid = steel_pts.mean(axis=0)
        sign = 1.0 if (steel_centroid - centroid) @ axis >= 0 else -1.0
        endpoint, _ = _extreme(body, centroid, axis, sign)
        marker_count = 0
        method = "body_pca_steel_side"

    axis_tip = axis * sign
    (gx, gy), t_extreme = _extreme(body, centroid, axis, sign)
    (lo_x, lo_y), t_lo = _extreme(body, centroid, axis, -sign)
    body_length = abs(t_extreme - t_lo)
    return {
        "tool_id": tool_id,
        "image_path": image_path,
        "endpoint_px": [round(float(endpoint[0]), 3), round(float(endpoint[1]), 3)],
        "endpoint_method": method,
        "marker_count": int(marker_count),
        "endpoint_geometric_px": [round(float(gx), 3), round(float(gy), 3)],
        "body_centroid_px": [round(float(centroid[0]), 3), round(float(centroid[1]), 3)],
        "body_axis_tip_unit": [round(float(axis_tip[0]), 5), round(float(axis_tip[1]), 5)],
        "body_length_px": round(float(body_length), 2),
        "body_pixels": int(body.sum()),
    }


def _extreme(mask: np.ndarray, centroid: np.ndarray, axis: np.ndarray, sign: float):
    ys, xs = np.nonzero(mask)
    pts = np.stack([xs.astype(np.float64), ys.astype(np.float64)], axis=1)
    projections = (pts - centroid) @ axis
    target = sign * float(projections.max() if sign > 0 else -projections.min())
    band = pts[np.abs(projections - target) <= 2.0]
    tip = band.mean(axis=0) if len(band) else pts[np.argmax(sign * projections)]
    return (float(tip[0]), float(tip[1])), float(target)
