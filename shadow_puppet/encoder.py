"""条件张量编码（业务要求 3）。

统一条件张量共 10 个 float32 通道：
0 内距场（按画布尺寸归一化）
1 外距场（按画布尺寸归一化）
2 边界法向 x 分量
3 边界法向 y 分量
4 关节深度归一化位置通道（深度/最大深度，沿关节高斯分布）
5 关节 x 归一化位置通道
6 关节 y 归一化位置通道
7 父子相对角度通道（角度归一化到 [-1, 1]）
8 文本目标角度区间下限通道
9 文本目标角度区间上限通道

输入非法时抛 ConditionError(E_COND)，并给出首个问题关节或像素坐标。
"""

import math

import numpy as np

from . import geometry
from .errors import ConditionError
from .skeleton import (
    DEFAULT_ANGLES,
    DEPTHS,
    JOINT_INDEX,
    JOINT_NAMES,
    MAX_TREE_DEPTH,
    PARENT,
    check_tree_links,
)

CHANNEL_NAMES = [
    "inner_distance",
    "outer_distance",
    "boundary_normal_x",
    "boundary_normal_y",
    "joint_depth",
    "joint_pos_x",
    "joint_pos_y",
    "parent_child_angle",
    "target_angle_low",
    "target_angle_high",
]


def validate_inputs(mask, coords, angle_ranges=None):
    """按顺序检查空掩码、断链、坐标出界，返回首个问题描述。"""
    mask = np.asarray(mask, dtype=bool)
    coords = np.asarray(coords, dtype=np.float64)

    if mask.size == 0 or not mask.any():
        raise ConditionError(
            "轮廓掩码为空，无法构造条件张量",
            {"problem": "empty_mask", "first_pixel": [0, 0]},
        )

    broken = check_tree_links()
    if broken is not None:
        raise ConditionError(
            f"关节树在 {broken} 处断链",
            {"problem": "broken_tree", "first_joint": broken},
        )

    height, width = mask.shape
    if coords.shape != (len(JOINT_NAMES), 2):
        raise ConditionError(
            "关节坐标数组形状应为 (14, 2)",
            {"problem": "bad_shape", "first_joint": JOINT_NAMES[0]},
        )

    for idx, name in enumerate(JOINT_NAMES):
        x, y = coords[idx]
        if not (0 <= x < width and 0 <= y < height):
            raise ConditionError(
                f"关节 {name} 坐标 ({x:.2f},{y:.2f}) 落在画布外",
                {
                    "problem": "joint_outside_canvas",
                    "first_joint": name,
                    "first_pixel": [int(round(x)), int(round(y))],
                },
            )
        px, py = int(round(x)), int(round(y))
        if not mask[py, px]:
            raise ConditionError(
                f"关节 {name} 坐标 ({x:.2f},{y:.2f}) 落在轮廓掩码外",
                {
                    "problem": "joint_outside_mask",
                    "first_joint": name,
                    "first_pixel": [px, py],
                },
            )

    # 父子链可达性复核
    for name in JOINT_NAMES:
        parent = PARENT[name]
        if parent is None:
            continue
        if JOINT_INDEX[parent] >= len(coords):
            raise ConditionError(
                f"关节 {name} 的父关节 {parent} 缺失",
                {"problem": "broken_tree", "first_joint": name},
            )
    return True


def encode(mask, coords, angle_ranges=None):
    """构造 (10, H, W) 条件张量与条件摘要。"""
    validate_inputs(mask, coords, angle_ranges)
    mask = np.asarray(mask, dtype=bool)
    coords = np.asarray(coords, dtype=np.float64)
    height, width = mask.shape
    scale = float(max(height, width))

    inner = geometry.inner_distance_field(mask) / scale
    outer = geometry.outer_distance_field(mask) / scale
    nx, ny = geometry.boundary_normals(mask)

    depth_channel = np.zeros((height, width), dtype=np.float32)
    pos_x = np.zeros((height, width), dtype=np.float32)
    pos_y = np.zeros((height, width), dtype=np.float32)
    angle_channel = np.zeros((height, width), dtype=np.float32)
    target_low = np.zeros((height, width), dtype=np.float32)
    target_high = np.zeros((height, width), dtype=np.float32)

    yy, xx = np.mgrid[0:height, 0:width]
    ranges = angle_ranges or {}
    for idx, name in enumerate(JOINT_NAMES):
        cx, cy = coords[idx]
        sigma = 1.6
        gaussian = np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * sigma * sigma))
        depth_value = DEPTHS[name] / MAX_TREE_DEPTH
        depth_channel = np.maximum(depth_channel, (depth_value * gaussian).astype(np.float32))
        pos_x = np.maximum(pos_x, (cx / (width - 1) * gaussian).astype(np.float32))
        pos_y = np.maximum(pos_y, (cy / (height - 1) * gaussian).astype(np.float32))
        angle_value = DEFAULT_ANGLES[name] / 180.0
        angle_channel = np.maximum(angle_channel, (angle_value * gaussian).astype(np.float32))
        low, high = ranges.get(name, (0.0, 0.0))
        target_low = np.maximum(target_low, (low / 180.0 * gaussian).astype(np.float32))
        target_high = np.maximum(target_high, (high / 180.0 * gaussian).astype(np.float32))

    tensor = np.stack(
        [
            inner.astype(np.float32),
            outer.astype(np.float32),
            nx,
            ny,
            depth_channel,
            pos_x,
            pos_y,
            angle_channel,
            target_low,
            target_high,
        ],
        axis=0,
    )
    summary = condition_summary(mask, coords, angle_ranges)
    return tensor, summary


def condition_summary(mask, coords, angle_ranges=None):
    """用于归档的紧凑条件摘要（含可复算的哈希输入）。"""
    mask = np.asarray(mask, dtype=bool)
    coords = np.asarray(coords, dtype=np.float64)
    ranges = angle_ranges or {}
    joints = {}
    for idx, name in enumerate(JOINT_NAMES):
        low, high = ranges.get(name, (0.0, 0.0))
        joints[name] = {
            "x": round(float(coords[idx, 0]), 4),
            "y": round(float(coords[idx, 1]), 4),
            "depth": DEPTHS[name],
            "target_low": round(float(low), 3),
            "target_high": round(float(high), 3),
        }
    return {
        "canvas": list(mask.shape),
        "mask_pixels": int(mask.sum()),
        "joint_count": len(JOINT_NAMES),
        "channels": list(CHANNEL_NAMES),
        "joints": joints,
    }


def tensor_hash_parts(mask, coords, angle_ranges):
    """稳定的数组序列化片段，供内容哈希使用。"""
    mask = np.asarray(mask, dtype=np.uint8)
    coords = np.asarray(coords, dtype=np.float64)
    ranges = np.array(
        [angle_ranges.get(name, (0.0, 0.0)) for name in JOINT_NAMES],
        dtype=np.float64,
    )
    return mask.tobytes(), coords.tobytes(), ranges.tobytes()


def normalize_angle(value):
    return math.tanh(value / 90.0)
