"""固定种子的同一设施双波段场景生成器（独立基准）。

一次生成产出：
- ``visible``：受水体散射软化、偏灰的可见光灰度影像（float [0,1]，HxW）；
- ``acoustic_intensity``：与设施几何对齐的声学反射强度场（float [0,1]），
  含海床杂波、结构边缘强回波带与声学异常高斯隆起；
- ``acoustic_rgb``：把强度场降采样到低分辨率（N/4）后过伪彩 LUT、再双线性
  放大回 N 的伪彩图（uint8 HxWx3），边界因此带彩色过渡带；
- ``edge_mask``：人工标注的结构边缘掩码（设施并集的外轮廓像素）；
- ``anomaly_mask`` / ``anomaly_regions``：声学异常区域真值（椭圆）；
- ``edge_segments``：已知边缘位置（按部件/边缘段给出的密集折线）；
- ``expected_pyramid_sizes``：每级金字塔近似层预期尺寸。

所有随机量来自单一 ``numpy.random.default_rng(seed)``，固定调用顺序，
重复生成结果逐像素一致。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

from .filters import ACOUSTIC_COLORMAP, apply_colormap, gaussian_blur
from .pyramid import expected_sizes

LOWRES_FACTOR = 4
DEFAULT_ANOMALY_BUMP_SCALE = 0.62


@dataclass
class EdgeSegment:
    component_id: str
    component_name: str
    segment_id: str
    segment_name: str
    points: np.ndarray  # (M,2)，列=x、行=y，按折线顺序
    closed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "component_id": self.component_id,
            "component_name": self.component_name,
            "segment_id": self.segment_id,
            "segment_name": self.segment_name,
            "closed": self.closed,
            "point_count": int(self.points.shape[0]),
            "points": [[float(x), float(y)] for x, y in self.points],
        }


@dataclass
class AnomalyRegion:
    region_id: str
    name: str
    component_id: Optional[str]
    cx: float
    cy: float
    rx: float
    ry: float
    amplitude: float
    description: str
    mask: np.ndarray = field(repr=False, default=None)  # type: ignore[assignment]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "region_id": self.region_id,
            "name": self.name,
            "component_id": self.component_id,
            "center_xy": [float(self.cx), float(self.cy)],
            "radii_xy": [float(self.rx), float(self.ry)],
            "amplitude": float(self.amplitude),
            "area_pixels": int(self.mask.sum()) if self.mask is not None else 0,
            "description": self.description,
        }


@dataclass
class Scene:
    seed: int
    size: int
    visible: np.ndarray
    acoustic_rgb: np.ndarray
    acoustic_intensity: np.ndarray
    acoustic_lowres: np.ndarray
    acoustic_rgb_lowres: np.ndarray
    edge_mask: np.ndarray
    anomaly_mask: np.ndarray
    anomaly_regions: List[AnomalyRegion]
    edge_segments: List[EdgeSegment]
    components: List[Dict[str, str]]
    expected_pyramid_sizes: Dict[int, Tuple[int, int]]
    pyramid_levels: int

    def meta_dict(self) -> Dict[str, Any]:
        return {
            "seed": self.seed,
            "size": self.size,
            "lowres_size": int(self.size // LOWRES_FACTOR),
            "lowres_factor": LOWRES_FACTOR,
            "pyramid_levels": self.pyramid_levels,
            "expected_pyramid_sizes": {
                str(level): list(size) for level, size in self.expected_pyramid_sizes.items()
            },
            "components": self.components,
            "edge_segments": [seg.to_dict() for seg in self.edge_segments],
            "anomaly_regions": [region.to_dict() for region in self.anomaly_regions],
        }


# ---------------------------------------------------------------------------
# 几何小工具
# ---------------------------------------------------------------------------

def _dense_line(p0: Tuple[float, float], p1: Tuple[float, float], step: float = 1.0) -> np.ndarray:
    p0 = np.asarray(p0, dtype=np.float64)
    p1 = np.asarray(p1, dtype=np.float64)
    length = float(np.hypot(p1[0] - p0[0], p1[1] - p0[1]))
    count = max(2, int(np.ceil(length / step)) + 1)
    return np.linspace(p0, p1, count)


def _arc_points(
    cx: float, cy: float, rx: float, ry: float,
    angle0: float, angle1: float, count: int = 48,
) -> np.ndarray:
    angles = np.linspace(angle0, angle1, count)
    return np.stack([cx + rx * np.cos(angles), cy + ry * np.sin(angles)], axis=1)


def _rect_mask(xx: np.ndarray, yy: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> np.ndarray:
    return (xx >= x0) & (xx <= x1) & (yy >= y0) & (yy <= y1)


def _ellipse_mask(xx: np.ndarray, yy: np.ndarray, cx: float, cy: float, rx: float, ry: float) -> np.ndarray:
    return ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 <= 1.0


def _boundary_of_union(fill: np.ndarray) -> np.ndarray:
    """并集填充的 4 邻域外轮廓（填充像素且至少一个 4 邻域为背景）。"""
    interior = np.ones_like(fill)
    interior[1:, :] &= fill[:-1, :]
    interior[:-1, :] &= fill[1:, :]
    interior[:, 1:] &= fill[:, :-1]
    interior[:, :-1] &= fill[:, 1:]
    return fill & (~interior)


# ---------------------------------------------------------------------------
# 主生成器
# ---------------------------------------------------------------------------

def generate_scene(
    seed: int = 20261205,
    size: int = 256,
    pyramid_levels: int = 4,
    anomaly_bump_scale: float = DEFAULT_ANOMALY_BUMP_SCALE,
) -> Scene:
    if size % (2 ** pyramid_levels) != 0:
        raise ValueError(f"size={size} 必须能被 2^{pyramid_levels} 整除")
    rng = np.random.default_rng(seed)
    scale = size / 256.0

    def s(value: float) -> float:
        return value * scale

    axis = np.arange(size, dtype=np.float64)
    xx, yy = np.meshgrid(axis, axis)

    # ---- 设施部件几何（256 基准坐标，按 scale 缩放）----
    # 每个部件记录填充掩码与已知外露边缘段（在连接处裁掉被并集吞没的段）。
    components: List[Dict[str, str]] = [
        {"component_id": "crossbeam", "component_name": "顶部横梁", "role": "横跨支撑梁"},
        {"component_id": "hangers", "component_name": "连接立柱", "role": "横梁与主舱连接件"},
        {"component_id": "main_hub", "component_name": "中央主舱", "role": "设施核心舱体"},
        {"component_id": "leg_left", "component_name": "左侧支撑腿", "role": "海床支撑结构"},
        {"component_id": "leg_right", "component_name": "右侧支撑腿", "role": "海床支撑结构"},
        {"component_id": "sensor_box", "component_name": "左侧传感器舱", "role": "外挂传感设备"},
        {"component_id": "pipeline", "component_name": "右侧输送管线", "role": "弯管与竖管"},
        {"component_id": "dome_tank", "component_name": "顶部储罐", "role": "横梁顶部椭圆储罐"},
    ]

    fill_parts: List[Tuple[str, np.ndarray, float]] = []  # (component_id, mask, reflectance)
    segments: List[EdgeSegment] = []

    def add_rect(component_id: str, name: str, bounds: Tuple[float, float, float, float],
                 reflectance: float) -> Tuple[float, float, float, float]:
        x0, y0, x1, y1 = (s(v) for v in bounds)
        mask = _rect_mask(xx, yy, x0, y0, x1, y1)
        fill_parts.append((component_id, mask, reflectance))
        return (x0, y0, x1, y1)

    def add_segment(component_id: str, component_name: str, segment_id: str,
                    segment_name: str, points: np.ndarray, closed: bool = False) -> None:
        segments.append(EdgeSegment(component_id, component_name, segment_id, segment_name,
                                    np.asarray(points, dtype=np.float64), closed))

    # 1) 顶部横梁 rect(56,44)-(200,66)
    cb = add_rect("crossbeam", "顶部横梁", (56, 44, 200, 66), 0.66)
    cname = "顶部横梁"
    add_segment("crossbeam", cname, "crossbeam.top_L", "横梁上边-左段",
                _dense_line((s(56), s(44)), (s(106), s(44))))
    add_segment("crossbeam", cname, "crossbeam.top_R", "横梁上边-右段",
                _dense_line((s(150), s(44)), (s(200), s(44))))
    add_segment("crossbeam", cname, "crossbeam.bottom_L", "横梁下边-左段",
                _dense_line((s(56), s(66)), (s(103), s(66))))
    add_segment("crossbeam", cname, "crossbeam.bottom_M", "横梁下边-中段",
                _dense_line((s(119), s(66)), (s(137), s(66))))
    add_segment("crossbeam", cname, "crossbeam.bottom_R", "横梁下边-右段",
                _dense_line((s(153), s(66)), (s(200), s(66))))
    add_segment("crossbeam", cname, "crossbeam.left", "横梁左端",
                _dense_line((s(56), s(44)), (s(56), s(66))))
    add_segment("crossbeam", cname, "crossbeam.right", "横梁右端",
                _dense_line((s(200), s(44)), (s(200), s(66))))

    # 2) 连接立柱两根 rect(104,66)-(118,104) / (138,66)-(152,104)
    add_rect("hangers", "连接立柱", (104, 66, 118, 104), 0.62)
    add_rect("hangers", "连接立柱", (138, 66, 152, 104), 0.62)
    hname = "连接立柱"
    add_segment("hangers", hname, "hanger_L.left", "左立柱左侧",
                _dense_line((s(104), s(67)), (s(104), s(103))))
    add_segment("hangers", hname, "hanger_L.right", "左立柱右侧",
                _dense_line((s(118), s(67)), (s(118), s(103))))
    add_segment("hangers", hname, "hanger_R.left", "右立柱左侧",
                _dense_line((s(138), s(67)), (s(138), s(103))))
    add_segment("hangers", hname, "hanger_R.right", "右立柱右侧",
                _dense_line((s(152), s(67)), (s(152), s(103))))

    # 3) 中央主舱 rect(92,104)-(164,164)
    add_rect("main_hub", "中央主舱", (92, 104, 164, 164), 0.70)
    mname = "中央主舱"
    add_segment("main_hub", mname, "main_hub.top_L", "主舱上边-左段",
                _dense_line((s(92), s(104)), (s(103), s(104))))
    add_segment("main_hub", mname, "main_hub.top_M", "主舱上边-中段",
                _dense_line((s(119), s(104)), (s(137), s(104))))
    add_segment("main_hub", mname, "main_hub.top_R", "主舱上边-右段",
                _dense_line((s(153), s(104)), (s(164), s(104))))
    add_segment("main_hub", mname, "main_hub.bottom_M", "主舱下边-跨腿中段",
                _dense_line((s(107), s(164)), (s(149), s(164))))
    add_segment("main_hub", mname, "main_hub.left", "主舱左侧",
                _dense_line((s(92), s(104)), (s(92), s(163))))
    add_segment("main_hub", mname, "main_hub.right_top", "主舱右侧-管接上段",
                _dense_line((s(164), s(104)), (s(164), s(127))))
    add_segment("main_hub", mname, "main_hub.right_bottom", "主舱右侧-管接下段",
                _dense_line((s(164), s(139)), (s(164), s(163))))

    # 4) 左右支撑腿
    add_rect("leg_left", "左侧支撑腿", (86, 164, 106, 226), 0.60)
    add_rect("leg_right", "右侧支撑腿", (150, 164, 170, 226), 0.60)
    lname, rname = "左侧支撑腿", "右侧支撑腿"
    add_segment("leg_left", lname, "leg_left.left_top", "左腿外侧-传感器舱上",
                _dense_line((s(86), s(164)), (s(86), s(178))))
    add_segment("leg_left", lname, "leg_left.left_bottom", "左腿外侧-传感器舱下",
                _dense_line((s(86), s(208)), (s(86), s(226))))
    add_segment("leg_left", lname, "leg_left.right", "左腿内侧",
                _dense_line((s(106), s(164)), (s(106), s(226))))
    add_segment("leg_left", lname, "leg_left.bottom", "左腿底端",
                _dense_line((s(86), s(226)), (s(106), s(226))))
    add_segment("leg_right", rname, "leg_right.left", "右腿内侧",
                _dense_line((s(150), s(164)), (s(150), s(226))))
    add_segment("leg_right", rname, "leg_right.right", "右腿外侧",
                _dense_line((s(170), s(164)), (s(170), s(226))))
    add_segment("leg_right", rname, "leg_right.bottom", "右腿底端",
                _dense_line((s(150), s(226)), (s(170), s(226))))

    # 5) 左侧传感器舱 rect(60,182)-(90,204)，右端嵌入左腿
    add_rect("sensor_box", "左侧传感器舱", (60, 182, 90, 204), 0.72)
    sname = "左侧传感器舱"
    add_segment("sensor_box", sname, "sensor_box.left", "传感器舱左侧",
                _dense_line((s(60), s(182)), (s(60), s(204))))
    add_segment("sensor_box", sname, "sensor_box.top", "传感器舱上边",
                _dense_line((s(60), s(182)), (s(85), s(182))))
    add_segment("sensor_box", sname, "sensor_box.bottom", "传感器舱下边",
                _dense_line((s(60), s(204)), (s(85), s(204))))

    # 6) 右侧管线：水平管 rect(160,128)-(226,138) + 竖直管 rect(218,128)-(228,192)
    add_rect("pipeline", "右侧输送管线", (160, 128, 226, 138), 0.64)
    add_rect("pipeline", "右侧输送管线", (218, 128, 228, 192), 0.64)
    pname = "右侧输送管线"
    add_segment("pipeline", pname, "pipeline.h_top", "水平管上边",
                _dense_line((s(165), s(128)), (s(226), s(128))))
    add_segment("pipeline", pname, "pipeline.h_bottom", "水平管下边",
                _dense_line((s(165), s(138)), (s(217), s(138))))
    add_segment("pipeline", pname, "pipeline.v_left", "竖直管左侧",
                _dense_line((s(218), s(139)), (s(218), s(192))))
    add_segment("pipeline", pname, "pipeline.v_right", "竖直管右侧",
                _dense_line((s(228), s(139)), (s(228), s(192))))
    add_segment("pipeline", pname, "pipeline.v_bottom", "竖直管底端",
                _dense_line((s(218), s(192)), (s(228), s(192))))

    # 7) 顶部椭圆储罐（下半嵌入横梁），只列外露弧段
    dome_cx, dome_cy, dome_rx, dome_ry = s(128), s(30), s(22), s(16)
    dome_mask = _ellipse_mask(xx, yy, dome_cx, dome_cy, dome_rx, dome_ry)
    fill_parts.append(("dome_tank", dome_mask, 0.74))
    dname = "顶部储罐"
    add_segment("dome_tank", dname, "dome_tank.arc_right", "储罐右外露弧",
                _arc_points(dome_cx, dome_cy, dome_rx, dome_ry, -1.45, 0.85, 56))
    add_segment("dome_tank", dname, "dome_tank.arc_left", "储罐左外露弧",
                _arc_points(dome_cx, dome_cy, dome_rx, dome_ry, 2.32, 4.84, 56))

    facility_union = np.zeros((size, size), dtype=bool)
    reflectance_map = np.zeros((size, size), dtype=np.float64)
    for _component, mask, reflectance in fill_parts:
        facility_union |= mask
        reflectance_map[mask] = reflectance
    edge_mask = _boundary_of_union(facility_union)

    # ---- 声学异常区域真值（椭圆）----
    anomaly_specs = [
        ("AN-01", "主舱内声学异常", "main_hub", 128, 134, 12, 9, 0.42,
         "主舱内部疑似渗漏/腔体异常，可见光下仅有淡色纹理"),
        ("AN-02", "主舱-管线接头异常", "pipeline", 180, 110, 12, 9, 0.52,
         "主舱右侧与水平管线接头附近的声学异常，可见光纹理微弱"),
        ("AN-03", "海床散落物异常", None, 200, 208, 15, 11, 0.52,
         "右下方海床散落物/气泡反射，可见光几乎无对应结构"),
        ("AN-04", "左腿基座外侧异常", "leg_left", 70, 232, 11, 9, 0.52,
         "左侧支撑腿基座外侧海床接触带的声学异常"),
    ]
    anomaly_regions: List[AnomalyRegion] = []
    anomaly_union = np.zeros((size, size), dtype=bool)
    anomaly_bump = np.zeros((size, size), dtype=np.float64)
    visible_stain = np.zeros((size, size), dtype=np.float64)
    for rid, rname_a, comp, cx0, cy0, rx0, ry0, amp, desc in anomaly_specs:
        cx, cy, rx, ry = (s(v) for v in (cx0, cy0, rx0, ry0))
        region_mask = _ellipse_mask(xx, yy, cx, cy, rx, ry)
        anomaly_union |= region_mask
        # 紧凑软核：真值椭圆内为高响应主体，尾部快速衰减，保证区域对比度可核
        bump_scale = anomaly_bump_scale
        rho2 = ((xx - cx) / max(rx, 1e-6)) ** 2 + ((yy - cy) / max(ry, 1e-6)) ** 2
        bump = np.exp(-rho2 / (2.0 * bump_scale ** 2))
        anomaly_bump += amp * bump
        visible_stain += -0.035 * bump
        anomaly_regions.append(AnomalyRegion(
            region_id=rid, name=rname_a, component_id=comp,
            cx=cx, cy=cy, rx=rx, ry=ry, amplitude=amp, description=desc, mask=region_mask,
        ))

    # ---- 可见光灰度影像（软、灰、散射）----
    seabed_low = gaussian_blur(rng.standard_normal((size, size)), sigma=7.0 * scale) * 0.045
    visible = 0.40 + seabed_low + rng.normal(0.0, 0.012, (size, size))

    # 设施本体反射率 + 面板纹理 + 确定性结构纹理
    texture = (
        0.030 * np.sin(xx * 0.55) * np.sin(yy * 0.47)
        + 0.018 * np.sin((xx + yy) * 0.9)
    )
    panel_lines = (
        ((np.mod(xx, s(12)) < s(1.2)) | (np.mod(yy, s(10)) < s(1.0)))
        * 0.05
    )
    shading = 0.10 * (1.0 - yy / max(size - 1, 1)) + 0.04 * (1.0 - xx / max(size - 1, 1))
    visible[facility_union] = (
        reflectance_map[facility_union]
        + texture[facility_union]
        - panel_lines[facility_union]
        + shading[facility_union]
        + rng.normal(0.0, 0.018, (size, size))[facility_union]
    )
    visible = visible + gaussian_blur(visible_stain, sigma=2.2 * scale)
    # 水体散射：模糊软化 + 环境光叠加压缩对比度
    visible = gaussian_blur(visible, sigma=1.5 * scale)
    turbidity = 0.18
    visible = visible * (1.0 - turbidity) + turbidity * 0.58
    visible = visible + rng.normal(0.0, 0.010, (size, size))
    visible = np.clip(visible, 0.0, 1.0)

    # ---- 声学强度场（全分析网格，强边缘回波 + 杂波 + 异常隆起）----
    acoustic = 0.16 + gaussian_blur(rng.standard_normal((size, size)), sigma=6.0 * scale) * 0.035
    acoustic += rng.normal(0.0, 0.012, (size, size))
    acoustic[facility_union] = np.maximum(
        acoustic[facility_union], reflectance_map[facility_union] * 0.55 + 0.12
    )
    # 声学斑点（乘性）
    acoustic *= 1.0 + 0.22 * rng.standard_normal((size, size))
    # 结构边缘强回波带（软轮廓，位于真实标注边缘）
    edge_band = gaussian_blur(edge_mask.astype(np.float64), sigma=1.15 * scale)
    acoustic += 0.52 * edge_band
    # 异常响应
    acoustic += anomaly_bump
    acoustic += rng.normal(0.0, 0.015, (size, size)) * anomaly_union
    acoustic = np.clip(acoustic, 0.0, 1.0)

    # ---- 声学伪彩图：低分辨率生成 -> LUT -> 双线性放大（彩色过渡带来源）----
    low = size // LOWRES_FACTOR
    acoustic_lowres = acoustic.reshape(low, LOWRES_FACTOR, low, LOWRES_FACTOR).mean(axis=(1, 3))
    acoustic_rgb_lowres = apply_colormap(acoustic_lowres, ACOUSTIC_COLORMAP)
    acoustic_rgb = np.asarray(
        Image.fromarray(acoustic_rgb_lowres, mode="RGB").resize((size, size), Image.BILINEAR),
        dtype=np.uint8,
    )

    pyramid_sizes = expected_sizes(size, pyramid_levels)
    return Scene(
        seed=seed,
        size=size,
        visible=visible.astype(np.float64),
        acoustic_rgb=acoustic_rgb,
        acoustic_intensity=acoustic.astype(np.float64),
        acoustic_lowres=acoustic_lowres.astype(np.float64),
        acoustic_rgb_lowres=acoustic_rgb_lowres,
        edge_mask=edge_mask,
        anomaly_mask=anomaly_union,
        anomaly_regions=anomaly_regions,
        edge_segments=segments,
        components=components,
        expected_pyramid_sizes=pyramid_sizes,
        pyramid_levels=pyramid_levels,
    )
