"""矩形厅堂的镜像声源法几何计算。

坐标约定（全部为整数厘米）：
- x 轴：厅堂面宽，``x=0`` 为 x_minus 墙，``x=Lx`` 为 x_plus 墙；
- y 轴：厅堂进深，``y=0`` 为 y_minus 墙，``y=Ly`` 为 y_plus 墙（神龛/仪式端）；
- z 轴：高度，``z=0`` 为地面 z_minus，``z=Lz`` 为天花 z_plus。

听音点朝向由 ``facing_deg`` 给出：0° 朝向 +y，正向右转朝向 +x。

枚举采用镜像格点 + 直线穿格面的精确 ISM：每个镜像声源坐标仍是整数厘米，
到达时刻由整数坐标差的欧氏距离精确计算；阶数（反射次数）由展开直线穿过的
网格面数给出，候选半径由可闻早期窗 ``early_window_s`` 决定，因此阶数上限
是时间窗口的函数而不是写死的常数。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .schema import (
    SURFACE_AXIS,
    SURFACE_KEYS,
    SURFACE_SIDE,
    Room,
    SourceSpec,
)


@dataclass(frozen=True)
class Reflection:
    """一条镜像反射路径（order=0 为直达声）。"""

    order: int
    image_cm: tuple[int, int, int]
    sequence_surfaces: tuple[str, ...]
    sequence_materials: tuple[str, ...]
    path_length_cm: float
    direct_length_cm: float
    excess_cm: float
    delay_s: float
    delay_samples_exact: float
    tap_sample: int
    az_deg: float
    el_deg: float
    direction_unit: tuple[float, float, float]
    absorption_product: float
    distance_gain: float
    amplitude_gain: float
    energy_reflection_factor: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "order": self.order,
            "image_cm": list(self.image_cm),
            "sequence_surfaces": list(self.sequence_surfaces),
            "sequence_materials": list(self.sequence_materials),
            "path_length_cm": round(self.path_length_cm, 6),
            "direct_length_cm": round(self.direct_length_cm, 6),
            "excess_cm": round(self.excess_cm, 6),
            "arrival_delay_s": round(self.delay_s, 9),
            "arrival_delay_ms": round(self.delay_s * 1000.0, 6),
            "delay_samples_exact": round(self.delay_samples_exact, 4),
            "tap_sample": self.tap_sample,
            "azimuth_deg": round(self.az_deg, 4),
            "elevation_deg": round(self.el_deg, 4),
            "direction_unit_from_listener": [round(v, 6) for v in self.direction_unit],
            "absorption_product": round(self.absorption_product, 8),
            "distance_gain": round(self.distance_gain, 8),
            "amplitude_gain": round(self.amplitude_gain, 8),
            "energy_reflection_factor": round(self.energy_reflection_factor, 8),
        }


def listener_basis(facing_deg: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """返回听音点的前、右、上单位向量（厘米坐标系下）。"""
    theta = math.radians(facing_deg)
    front = np.array([math.sin(theta), math.cos(theta), 0.0], dtype=np.float64)
    right = np.array([math.cos(theta), -math.sin(theta), 0.0], dtype=np.float64)
    up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    return front, right, up


def bearing_angles(
    point_cm: np.ndarray,
    listener_cm: np.ndarray,
    facing_deg: float,
) -> tuple[float, float, tuple[float, float, float]]:
    """计算从听音点指向目标（声源/镜像）的方位角与仰角。

    方位角以听音点正前方为 0°，向其右侧为正，范围 (-180, 180]；
    仰角相对水平面，向上为正。
    """
    delta = np.asarray(point_cm, dtype=np.float64) - np.asarray(listener_cm, dtype=np.float64)
    norm = float(np.linalg.norm(delta))
    if norm < 1e-12:
        return 0.0, 0.0, (0.0, 0.0, 0.0)
    unit = delta / norm
    front, right, _ = listener_basis(facing_deg)
    fwd = float(np.dot(delta[:2], front[:2]))
    rgt = float(np.dot(delta[:2], right[:2]))
    az = math.degrees(math.atan2(rgt, fwd))
    horizontal = math.hypot(float(delta[0]), float(delta[1]))
    el = math.degrees(math.atan2(float(delta[2]), horizontal)) if horizontal > 1e-12 else (
        90.0 if delta[2] > 0 else -90.0
    )
    return az, el, (float(unit[0]), float(unit[1]), float(unit[2]))


def mirror_coordinate(
    point_cm: tuple[int, int, int], surface_key: str, dims_cm: tuple[int, int, int]
) -> tuple[int, int, int]:
    """把整数厘米点关于某一面所在平面做镜面反射（结果仍为整数厘米）。"""
    axis = SURFACE_AXIS[surface_key]
    side = SURFACE_SIDE[surface_key]
    coords = list(point_cm)
    if side == 0:  # 0 平面：p_axis -> -p_axis
        coords[axis] = -coords[axis]
    else:  # D 平面：p_axis -> 2D - p_axis
        coords[axis] = 2 * dims_cm[axis] - coords[axis]
    return coords[0], coords[1], coords[2]  # type: ignore[return-value]


def _orbit_coordinates(source_coord: int, dim: int, listener_coord: int, radius_cm: float) -> list[int]:
    """单轴镜像格点轨道 {2kD + s, 2kD - s} 中落在听音点半径内的整数坐标。"""
    k_max = int(math.ceil((radius_cm + max(source_coord, dim - source_coord) + dim) / (2 * dim))) + 2
    values: set[int] = set()
    for k in range(-k_max, k_max + 1):
        for value in (2 * k * dim + source_coord, 2 * k * dim - source_coord):
            if abs(value - listener_coord) <= radius_cm + 1e-9:
                values.add(int(value))
    return sorted(values)


def _crossing_sequence(
    image_cm: tuple[int, int, int],
    listener_cm: tuple[int, int, int],
    dims_cm: tuple[int, int, int],
) -> tuple[str, ...]:
    """展开直线 听音点 -> 镜像 穿过的网格面，按声源->听音点的反射顺序返回面键。

    网格平面位于 ``m * D_axis``；偶数 m 折回 0 面（x_minus 等），奇数 m 折回 D 面。
    """
    crossings: list[tuple[float, str]] = []
    for axis, axis_name in enumerate(("x", "y", "z")):
        r = float(listener_cm[axis])
        p = float(image_cm[axis])
        d = dims_cm[axis]
        if abs(p - r) < 1e-12:
            continue
        lo, hi = min(r, p), max(r, p)
        m_first = math.floor(lo / d) - 1
        m_last = math.ceil(hi / d) + 1
        for m in range(m_first, m_last + 1):
            plane = m * d
            if lo < plane < hi:
                t = (plane - r) / (p - r)
                surface = f"{axis_name}_{'minus' if m % 2 == 0 else 'plus'}"
                crossings.append((t, surface))
    # t 沿 听音点->镜像 递增（从接收端向外）；反射发生顺序（声源->接收端）取反。
    crossings.sort(key=lambda item: item[0])
    return tuple(surface for _, surface in reversed(crossings))


def _absorption_amplitude(room: Room, sequence: tuple[str, ...], mode: str) -> tuple[float, float, tuple[str, ...]]:
    products = 1.0
    energy_factor = 1.0
    materials: list[str] = []
    for surface_key in sequence:
        material_id = room.surfaces[surface_key].material_id
        alpha = room.materials[material_id].effective_alpha()
        materials.append(material_id)
        if mode == "sqrt_energy":
            # 压力反射系数 = sqrt(1-alpha)，能量反射率 = 1-alpha（物理一致）。
            products *= math.sqrt(max(0.0, 1.0 - alpha))
        else:
            # 题目约定的幅度累乘：反射幅度系数取 (1 - alpha)。
            products *= max(0.0, 1.0 - alpha)
        energy_factor *= max(0.0, 1.0 - alpha)
    return products, energy_factor, tuple(materials)


def enumerate_reflections(
    room: Room,
    source: SourceSpec,
    early_window_s: float | None = None,
) -> list[Reflection]:
    """枚举某声源在早期可闻窗内的全部镜像反射（含直达 order=0）。

    阶数上限由 ``early_window_s`` 决定：候选镜像到听音点的路径长度不得超过
    ``直达距离 + c * 早期窗``。窗口缺省取房间渲染配置。
    """
    if early_window_s is None:
        early_window_s = float(room.render_config["early_window_ms"]) / 1000.0
    sr = room.sample_rate
    c_cm_s = room.c * 100.0
    listener = room.listener.position_cm
    src = source.position_cm
    dims = room.dims_cm

    direct_vec = np.asarray(src, dtype=np.float64) - np.asarray(listener, dtype=np.float64)
    direct_length = float(np.linalg.norm(direct_vec))
    max_path = direct_length + c_cm_s * early_window_s

    axis_candidates: list[list[int]] = []
    for axis in range(3):
        axis_candidates.append(
            _orbit_coordinates(src[axis], dims[axis], listener[axis], max_path)
        )

    mode = str(room.render_config.get("reflection_gain_mode", "one_minus_alpha"))
    reflections: list[Reflection] = []

    for cx in axis_candidates[0]:
        for cy in axis_candidates[1]:
            for cz in axis_candidates[2]:
                image = (cx, cy, cz)
                path_vec = np.asarray(image, dtype=np.float64) - np.asarray(listener, dtype=np.float64)
                path_length = float(np.linalg.norm(path_vec))
                if path_length > max_path + 1e-9:
                    continue
                excess = path_length - direct_length
                delay_s = excess / c_cm_s
                if delay_s < -1e-9:
                    continue
                delay_s = max(0.0, delay_s)
                tap_sample = int(round(delay_s * sr))
                sequence = _crossing_sequence(image, listener, dims)
                # 直达像就是声源本身：穿面序列为空、阶数 0。
                is_direct = image == src
                order = 0 if is_direct else len(sequence)
                if not is_direct and order == 0:
                    # 坐标落在同一格点但非声源本身时不应出现；保守跳过。
                    continue
                az, el, unit = bearing_angles(image, listener, room.listener.facing_deg)
                abs_product, energy_factor, mat_seq = _absorption_amplitude(room, sequence, mode)
                distance_gain = direct_length / path_length if path_length > 1e-9 else 1.0
                amplitude_gain = distance_gain * abs_product if order > 0 else 1.0
                reflections.append(
                    Reflection(
                        order=order,
                        image_cm=image,
                        sequence_surfaces=sequence,
                        sequence_materials=mat_seq,
                        path_length_cm=path_length,
                        direct_length_cm=direct_length,
                        excess_cm=excess,
                        delay_s=delay_s,
                        delay_samples_exact=delay_s * sr,
                        tap_sample=tap_sample,
                        az_deg=az,
                        el_deg=el,
                        direction_unit=unit,
                        absorption_product=abs_product,
                        distance_gain=distance_gain,
                        amplitude_gain=amplitude_gain,
                        energy_reflection_factor=energy_factor,
                    )
                )

    reflections.sort(key=lambda r: (r.delay_s, r.order, r.image_cm))
    return reflections


def enumerate_sequences_for_point(
    point_cm: tuple[int, int, int],
    dims_cm: tuple[int, int, int],
    max_order: int,
) -> list[tuple[tuple[int, int, int], tuple[str, ...]]]:
    """对任意整数厘米点做逐阶面序列镜像枚举（相邻同面跳过）。"""
    out: list[tuple[tuple[int, int, int], tuple[str, ...]]] = [(point_cm, ())]
    frontier: list[tuple[tuple[int, int, int], tuple[str, ...]]] = [(point_cm, ())]
    for _order in range(1, max_order + 1):
        next_frontier: list[tuple[tuple[int, int, int], tuple[str, ...]]] = []
        for image, seq in frontier:
            for surface in SURFACE_KEYS:
                if seq and seq[-1] == surface:
                    continue  # 同一面连续两次反射构成抵消回路，无物理贡献
                new_image = mirror_coordinate(image, surface, dims_cm)
                new_seq = seq + (surface,)
                next_frontier.append((new_image, new_seq))
                out.append((new_image, new_seq))
        frontier = next_frontier
    return out


def window_order_cap(room: Room, early_window_s: float) -> dict[str, Any]:
    """由可闻窗口推导阶数上限的几何界（供报告与断言使用）。

    对阶数 k 的路径，展开直线在三个轴向上穿越的网格面数满足
    ``k <= D_max * (1/Lx + 1/Ly + 1/Lz) + 3``，其中
    ``D_max = d_direct_max + c*T`` 取所有声源直达距离的保守上界。
    """
    c_cm_s = room.c * 100.0
    listener = np.asarray(room.listener.position_cm, dtype=np.float64)
    d_direct_max = max(
        float(np.linalg.norm(np.asarray(s.position_cm, dtype=np.float64) - listener))
        for s in room.sources
    )
    d_max = d_direct_max + c_cm_s * early_window_s
    lx, ly, lz = room.dims_cm
    cap = int(math.floor(d_max * (1.0 / lx + 1.0 / ly + 1.0 / lz) + 3.0))
    return {
        "early_window_s": early_window_s,
        "c_m_s": room.c,
        "direct_distance_max_cm": round(d_direct_max, 3),
        "max_path_length_cm": round(d_max, 3),
        "order_cap_geometric_bound": cap,
        "formula": "k <= floor(D_max*(1/Lx+1/Ly+1/Lz)) + 3",
    }
