"""确定性程序化工具绘制（Pillow）。

所有工具都在同一局部坐标系中定义：端点（工作尖端）位于局部原点 (0,0)，
工具主体沿局部 -x 方向延伸；绘制时按姿态角 theta（像素坐标系 atan2(dy,dx)）
旋转并平移到端点像素位置。生成器的工具照片与演示帧渲染共用本模块，
因此“真值端点”与画面中绘制的端点严格同源。
"""
from __future__ import annotations

import math
from typing import Callable, Sequence

from PIL import Image, ImageDraw

from .config import TIP_MARKER_RGB, TIP_MARKER_RADIUS

STEEL = (168, 176, 184)
STEEL_LIGHT = (216, 224, 232)
STEEL_DARK = (116, 124, 134)
WOOD = (158, 99, 52)
WOOD_DARK = (112, 66, 32)
WOOD_LIGHT = (192, 134, 76)
ABRASIVE = (86, 76, 66)
HOLE_DARK = (88, 56, 28)
OUTLINE = (74, 54, 38)

# 各工具局部包围范围（含端点标记），用于工具照片自动取景
TOOL_LOCAL_EXTENT: dict[str, tuple[float, float, float, float]] = {
    "mortise_chisel": (-216.0, 8.0, -20.0, 20.0),
    "hand_saw": (-340.0, 8.0, -34.0, 26.0),
    "hand_plane": (-176.0, 8.0, -48.0, 10.0),
    "sanding_block": (-158.0, 8.0, -58.0, 10.0),
    "marking_knife": (-216.0, 8.0, -16.0, 16.0),
}


def _rot_point(lx: float, ly: float, tip: tuple[float, float], theta: float, scale: float) -> tuple[float, float]:
    c, s = math.cos(theta), math.sin(theta)
    x = lx * scale
    y = ly * scale
    return (tip[0] + x * c - y * s, tip[1] + x * s + y * c)


def _poly(draw: ImageDraw.ImageDraw, points: Sequence[tuple[float, float]], tip, theta, scale, fill, outline=None, width: int = 1):
    transformed = [_rot_point(x, y, tip, theta, scale) for x, y in points]
    draw.polygon(transformed, fill=fill, outline=outline)
    if outline is not None and width > 1:
        draw.line(transformed + [transformed[0]], fill=outline, width=width, joint="curve")


def _circle_poly(cx: float, cy: float, rx: float, ry: float, n: int = 28) -> list[tuple[float, float]]:
    return [
        (cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n))
        for i in range(n)
    ]


def draw_tool_on_image(
    image: Image.Image,
    tool_id: str,
    tip_xy: tuple[float, float],
    theta_rad: float,
    scale: float = 1.0,
    *,
    marker: bool = True,
    marker_radius: int = TIP_MARKER_RADIUS,
) -> None:
    """在给定 PIL 图像上绘制工具，端点精确落在 tip_xy。"""
    draw = ImageDraw.Draw(image)
    tip = (float(tip_xy[0]), float(tip_xy[1]))
    k = scale

    if tool_id == "mortise_chisel":
        _poly(draw, [(-212 * k, -13 * k), (-150 * k, -17 * k), (-196 * k, -16 * k),
                     (-208 * k, -10 * k), (-212 * k, 0), (-208 * k, 10 * k),
                     (-196 * k, 16 * k), (-150 * k, 17 * k), (-112 * k, 13 * k),
                     (-112 * k, -13 * k)], tip, theta_rad, 1.0, WOOD, WOOD_DARK, 2)
        _poly(draw, [(-112 * k, -11 * k), (-100 * k, -11 * k), (-100 * k, 11 * k), (-112 * k, 11 * k)],
              tip, theta_rad, 1.0, STEEL_DARK)
        _poly(draw, [(-100 * k, -8 * k), (-6 * k, -10 * k), (0, -9 * k), (0, 9 * k),
                     (-6 * k, 10 * k), (-100 * k, 8 * k)], tip, theta_rad, 1.0, STEEL, STEEL_DARK)
        _poly(draw, [(-3 * k, -9 * k), (0, -9 * k), (0, 9 * k), (-3 * k, 9 * k)],
              tip, theta_rad, 1.0, STEEL_LIGHT)

    elif tool_id == "hand_saw":
        _poly(draw, [(-252 * k, -16 * k), (-280 * k, -30 * k), (-322 * k, -26 * k),
                     (-336 * k, -8 * k), (-330 * k, 14 * k), (-300 * k, 26 * k),
                     (-262 * k, 20 * k), (-250 * k, 16 * k)], tip, theta_rad, 1.0, WOOD, WOOD_DARK, 2)
        _poly(draw, _circle_poly(-296 * k, -2 * k, 15 * k, 9 * k), tip, theta_rad, 1.0, HOLE_DARK)
        _poly(draw, [(-250 * k, -14 * k), (0, -2.5 * k), (0, 2.5 * k), (-250 * k, 16 * k)],
              tip, theta_rad, 1.0, STEEL, STEEL_DARK)
        for i in range(1, 27):
            x = -246 * k + i * 9 * k
            if x > -12 * k:
                break
            y_edge = 2.5 * k + 13.5 * k * (-x / (250 * k))
            _poly(draw, [(x - 4 * k, y_edge - 0.4 * k), (x + 4 * k, y_edge + 0.4 * k),
                         (x, y_edge + 7 * k)], tip, theta_rad, 1.0, (150, 158, 166), STEEL_DARK)

    elif tool_id == "hand_plane":
        _poly(draw, [(-172 * k, -30 * k), (-16 * k, -30 * k), (-8 * k, -6 * k),
                     (-10 * k, -2 * k), (-172 * k, -4 * k)], tip, theta_rad, 1.0, WOOD, WOOD_DARK, 2)
        _poly(draw, [(-150 * k, -4 * k), (-132 * k, -4 * k), (-130 * k, -30 * k),
                     (-140 * k, -44 * k), (-156 * k, -40 * k), (-160 * k, -24 * k)],
              tip, theta_rad, 1.0, WOOD_LIGHT, WOOD_DARK)
        _poly(draw, _circle_poly(-143 * k, -26 * k, 6 * k, 9 * k), tip, theta_rad, 1.0, HOLE_DARK)
        _poly(draw, _circle_poly(-70 * k, -28 * k, 16 * k, 13 * k), tip, theta_rad, 1.0, WOOD_LIGHT, WOOD_DARK)
        _poly(draw, [(-26 * k, -34 * k), (-12 * k, -34 * k), (-10 * k, -2 * k), (-24 * k, -2 * k)],
              tip, theta_rad, 1.0, STEEL_DARK, STEEL)
        _poly(draw, [(-172 * k, -4 * k), (-8 * k, -4 * k), (0, 0), (-8 * k, 4 * k), (-172 * k, 4 * k)],
              tip, theta_rad, 1.0, STEEL_DARK)

    elif tool_id == "sanding_block":
        _poly(draw, [(-92 * k, -46 * k), (-68 * k, -46 * k), (-68 * k, -34 * k), (-92 * k, -34 * k)],
              tip, theta_rad, 1.0, WOOD_DARK)
        _poly(draw, _circle_poly(-80 * k, -48 * k, 22 * k, 13 * k), tip, theta_rad, 1.0, WOOD_LIGHT, WOOD_DARK)
        _poly(draw, [(-150 * k, -34 * k), (-6 * k, -34 * k), (-6 * k, -7 * k), (-150 * k, -7 * k)],
              tip, theta_rad, 1.0, WOOD, WOOD_DARK, 2)
        _poly(draw, [(-150 * k, -7 * k), (0, -7 * k), (0, 7 * k), (-150 * k, 7 * k)],
              tip, theta_rad, 1.0, ABRASIVE, (52, 46, 40))

    elif tool_id == "marking_knife":
        _poly(draw, [(-205 * k, -13 * k), (-122 * k, -10 * k), (-122 * k, 10 * k),
                     (-205 * k, 13 * k), (-212 * k, 0)], tip, theta_rad, 1.0, WOOD, WOOD_DARK, 2)
        _poly(draw, [(-128 * k, -11 * k), (-118 * k, -11 * k), (-118 * k, 11 * k), (-128 * k, 11 * k)],
              tip, theta_rad, 1.0, STEEL_DARK)
        _poly(draw, [(-120 * k, -6 * k), (0, 0), (-120 * k, 6 * k)], tip, theta_rad, 1.0, STEEL, STEEL_DARK)
        _poly(draw, [(-118 * k, -1.6 * k), (0, 0), (-118 * k, 1.6 * k)], tip, theta_rad, 1.0, STEEL_LIGHT)
    else:  # pragma: no cover - 注册表外工具不应进入渲染
        raise ValueError(f"未知工具 id: {tool_id}")

    if marker:
        radius = marker_radius
        draw.ellipse(
            [tip[0] - radius, tip[1] - radius, tip[0] + radius, tip[1] + radius],
            fill=TIP_MARKER_RGB,
            outline=(255, 255, 255),
            width=1,
        )


def photo_placement(tool_id: str, theta_rad: float, canvas_w: int, canvas_h: int, margin: int = 26):
    """计算工具照片中使工具居中且完整入画的 (tip_xy, scale)。"""
    xmin, xmax, ymin, ymax = TOOL_LOCAL_EXTENT[tool_id]
    corners = [(xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax)]
    c, s = math.cos(theta_rad), math.sin(theta_rad)

    def bbox_at(scale: float):
        xs, ys = [], []
        for lx, ly in corners:
            x = lx * scale
            y = ly * scale
            xs.append(x * c - y * s)
            ys.append(x * s + y * c)
        return min(xs), max(xs), min(ys), max(ys)

    bw0, bw1, bh0, bh1 = bbox_at(1.0)
    scale = min((canvas_w - 2 * margin) / (bw1 - bw0), (canvas_h - 2 * margin) / (bh1 - bh0), 1.1)
    bx0, bx1, by0, by1 = bbox_at(scale)
    tip_x = canvas_w / 2.0 - (bx0 + bx1) / 2.0
    tip_y = canvas_h / 2.0 - (by0 + by1) / 2.0
    return (tip_x, tip_y), scale


def render_tool_photo(tool_id: str, theta_rad: float, background_rgb: tuple[int, int, int],
                      canvas_w: int, canvas_h: int) -> tuple[Image.Image, tuple[float, float], float]:
    """渲染一张工具轮廓照片，返回 (图像, 真值端点像素, 缩放)。"""
    image = Image.new("RGB", (canvas_w, canvas_h), background_rgb)
    tip, scale = photo_placement(tool_id, theta_rad, canvas_w, canvas_h)
    draw_tool_on_image(image, tool_id, tip, theta_rad, scale=scale, marker=True)
    return image, tip, scale
