"""全局常量与业务码。"""
from __future__ import annotations

import os

# 画布尺寸（工件照片与演示帧共用同一像素坐标系）
FRAME_W = 720
FRAME_H = 460
TOOL_W = 480
TOOL_H = 340

# 单次行程采样密度：每帧沿行程推进的毫米数；
# 单个单程帧数 f = max(MIN_FRAMES_PER_STROKE, ceil(stroke_mm / MM_PER_FRAME))。
# 一个循环 = 一次工作行程（沿主方向）+ 一次空程返回，故每循环 2*f 帧。
MM_PER_FRAME = 6.0
MIN_FRAMES_PER_STROKE = 8

# 轨迹贴合度默认像素容差
DRIFT_TOL_PX = 10.0

# 平面可见范围相对边界的内缩余量（像素），避免端点贴出轮廓
PLANE_MARGIN_PX = 8.0

# 渲染器在工具端点绘制的高对比标定圆点颜色（洋红），定位器优先检测
TIP_MARKER_RGB = (255, 40, 200)
TIP_MARKER_RADIUS = 4

# 工件照片 / 工具照片背景色
BG_WORKPIECE_RGB = (236, 239, 241)
BG_TOOL_RGB = (240, 242, 244)
TOP_FACE_RGB = (214, 178, 122)
SIDE_FACE_A_RGB = (150, 104, 60)
SIDE_FACE_B_RGB = (168, 120, 70)
GRAIN_RGB = (202, 165, 108)

DEFAULT_SEED = 20261204

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class BusinessCode:
    E_STEP_PARSE = "E_STEP_PARSE"
    E_TRACK_DRIFT = "E_TRACK_DRIFT"
    E_META_GAP = "E_META_GAP"


class CoverageStatus:
    COVERED = "covered"
    MISSING = "missing"
    OUT_OF_ORDER = "out_of_order"


def frame_file_name(frame_index: int) -> str:
    """0-based 全局帧序号 -> 文件名（5 位补零）。"""
    return f"frame_{frame_index:05d}.png"
