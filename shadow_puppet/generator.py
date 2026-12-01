"""固定种子逐步生成核心（业务要求 4）。

生成流程：
1. 由 (seed, step) 派生独立 numpy 随机流，保证每一步噪声唯一确定；
2. 三级图像金字塔（32 -> 64 -> 128），逐级细化关节角度与色块；
3. 前向运动学得到关节坐标，胶囊体光栅化为带肢体段编号的标签图；
4. 关节处渲染高亮点位，供核验阶段做局部结构定位；
5. 越界检测相对「轮廓掩码外扩 declared_margin 像素」的允许区域。
"""

import numpy as np

from . import geometry
from .skeleton import (
    DEFAULT_ANGLES,
    JOINT_INDEX,
    JOINT_NAMES,
    PARENT,
    SEGMENT_OF_JOINT,
    forward_kinematics,
)

PYRAMID_SIZES = (32, 64, 128)
STEPS_PER_LEVEL = 4
MARKER_VALUE = 255
LIMB_VALUE_BASE = 40
JOINT_MARKER_BASE = 160
# 结构性越界：肢体末端相对默认位置的允许活动半径（像素）
STRUCTURAL_LIMIT = 8.0


def step_rng(seed, step):
    """种子与步号唯一确定的随机流（SeedSequence 派生稳定）。"""
    sequence = np.random.SeedSequence([int(seed), int(step)])
    return np.random.default_rng(sequence)


def _blend_factor(step):
    # 角度从默认姿态平滑过渡到目标姿态
    total_steps = len(PYRAMID_SIZES) * STEPS_PER_LEVEL
    return min(1.0, (step + 1) / total_steps)


def resolve_angles(target_midpoints, seed):
    """逐步迭代相对角度：默认角度 + 目标增量 + 确定性微噪声。"""
    angles = dict(DEFAULT_ANGLES)
    step = 0
    trace = []
    touched = {name for name, delta in target_midpoints.items() if abs(delta) > 1e-9}
    for level, size in enumerate(PYRAMID_SIZES):
        for inner in range(STEPS_PER_LEVEL):
            rng = step_rng(seed, step)
            blend = _blend_factor(step)
            current = {}
            for name in JOINT_NAMES:
                if PARENT[name] is None:
                    current[name] = 0.0
                    continue
                target_delta = float(target_midpoints.get(name, 0.0))
                if name in touched:
                    # 仅被文本涉及的关节叠加随步数衰减的确定性噪声
                    noise_scale = 1.2 * (1.0 - blend) + 0.1
                    jitter = rng.normal(0.0, noise_scale)
                else:
                    # 未涉及肢体保持默认角度，不引入噪声
                    jitter = 0.0
                current[name] = DEFAULT_ANGLES[name] + blend * target_delta + jitter
            angles = current
            trace.append(
                {
                    "step": step,
                    "level": level,
                    "size": size,
                    "blend": round(blend, 4),
                    "angles": {name: round(value, 4) for name, value in angles.items()},
                }
            )
            step += 1
    # 末端确定性残差：把整条迭代链的步级噪声累积为一个小的角度偏移，
    # 保证不同种子在全分辨率下产生可区分、同种子严格可复现的结果。
    residual_rng = step_rng(seed, 9000)
    for name in touched:
        angles[name] = angles[name] + residual_rng.normal(0.0, 0.35)
    return angles, trace


def _rasterize_labels(shape, coords, radius):
    """光栅化角色为标签图：背景 0，肢体段写段编号，关节写唯一标记值。

    同时返回关节标记图（每关节一个唯一灰度，供核验精确定位）。
    """
    labels = np.zeros(shape, dtype=np.uint8)
    markers = np.zeros(shape, dtype=np.uint8)
    for name in JOINT_NAMES:
        parent = PARENT[name]
        if parent is None:
            continue
        segment = SEGMENT_OF_JOINT[name]
        value = LIMB_VALUE_BASE + segment
        capsule = geometry.capsule_mask(
            shape, coords[JOINT_INDEX[parent]], coords[JOINT_INDEX[name]], radius
        )
        labels[capsule] = value
    for idx, name in enumerate(JOINT_NAMES):
        disk = geometry.disk_mask(shape, coords[idx], max(1.5, radius * 0.38))
        marker_value = JOINT_MARKER_BASE + idx
        markers[disk] = marker_value
        labels[disk] = marker_value
    return labels, markers


def render_pyramid(coords, seed):
    """由粗到细渲染三级标签金字塔并返回全分辨率结果与细化痕迹。"""
    full_size = PYRAMID_SIZES[-1]
    pyramid = []
    for level, size in enumerate(PYRAMID_SIZES):
        scale = size / full_size
        scaled_coords = coords * scale
        radius = 3.6 if size < 64 else (5.2 if size < full_size else 7.2)
        labels, markers = _rasterize_labels((size, size), scaled_coords, radius)

        # 色块细化仅在粗尺度进行；全分辨率以胶囊体外沿为准，避免额外越界
        if size == full_size:
            pyramid.append(labels)
            full_markers = markers
            continue
        rng = step_rng(seed, 100 + level)
        color_field = np.zeros((size, size), dtype=np.float64)
        for idx in range(len(JOINT_NAMES)):
            color_field = geometry.splat_gaussian(
                color_field, scaled_coords[idx], sigma=radius * 0.9, rng=rng
            )
        fill = (color_field > 0.12) & (labels == 0)
        labels[fill] = LIMB_VALUE_BASE + 1
        pyramid.append(labels)
    return pyramid, full_markers


def labels_to_rgb(labels):
    """标签图转可回看的 RGB 图像（确定性调色板）。"""
    height, width = labels.shape
    rgb = np.zeros((height, width, 3), dtype=np.uint8)
    palette = _palette()
    for value in np.unique(labels):
        if value == 0:
            continue
        rgb[labels == value] = palette[int(value)]
    return rgb


def _palette():
    palette = {MARKER_VALUE: (255, 214, 90)}
    rng = np.random.default_rng(np.random.SeedSequence(7777))
    for idx in range(14):
        color = rng.integers(180, 256, size=3, dtype=np.int16)
        palette[JOINT_MARKER_BASE + idx] = tuple(int(channel) for channel in color)
    base = np.array([34, 28, 46], dtype=np.uint8)
    for segment in range(1, 14):
        rng = np.random.default_rng(np.random.SeedSequence([9001, segment]))
        tint = rng.integers(0, 60, size=3, dtype=np.int16)
        color = np.clip(base.astype(np.int16) + tint, 0, 255).astype(np.uint8)
        palette[LIMB_VALUE_BASE + segment] = tuple(int(channel) for channel in color)
    return palette


def detect_out_of_bounds(labels, mask, declared_margin):
    """相对外扩余量检测越界像素，返回越界清单与首个越界坐标。"""
    allowed = geometry.dilate_mask(mask, declared_margin)
    character = labels > 0
    oob = character & ~allowed
    coords_list = np.argwhere(oob)
    entries = []
    first_pixel = None
    if coords_list.size:
        first_y, first_x = coords_list[0]
        first_pixel = [int(first_x), int(first_y)]
    for y, x in coords_list:
        entries.append(
            {
                "pixel": [int(x), int(y)],
                "segment": int(labels[y, x]),
                "is_joint_marker": bool(labels[y, x] == MARKER_VALUE),
            }
        )
    by_segment = {}
    for entry in entries:
        by_segment[entry["segment"]] = by_segment.get(entry["segment"], 0) + 1
    return {
        "oob_mask": oob,
        "entries": entries,
        "count": int(oob.sum()),
        "first_pixel": first_pixel,
        "by_segment": by_segment,
        "allowed_mask": allowed,
    }


def detect_structural_overflow(labels, input_coords, generated_coords):
    """检测结构性越界：关节实际位置偏离默认坐标超过允许活动半径。

    用于捕捉肢体摆入躯干包络内部、像素越界为零但姿态已超出轮廓允许
    活动范围的情况（例如高抬的腿落入躯干区域）。
    """
    entries = []
    by_segment = {}
    first_pixel = None
    for idx, name in enumerate(JOINT_NAMES):
        parent = PARENT[name]
        if parent is None:
            continue
        displacement = float(np.hypot(*(generated_coords[idx] - input_coords[idx])))
        if displacement <= STRUCTURAL_LIMIT:
            continue
        segment = SEGMENT_OF_JOINT[name]
        x, y = generated_coords[idx]
        pixel = [int(round(float(x))), int(round(float(y)))]
        entries.append(
            {
                "pixel": pixel,
                "segment": LIMB_VALUE_BASE + segment,
                "is_joint_marker": True,
                "structural": True,
                "joint": name,
                "displacement_px": round(displacement, 4),
            }
        )
        by_segment[LIMB_VALUE_BASE + segment] = by_segment.get(LIMB_VALUE_BASE + segment, 0) + 1
        if first_pixel is None:
            first_pixel = pixel
    return {
        "entries": entries,
        "count": len(entries),
        "first_pixel": first_pixel,
        "by_segment": by_segment,
        "limit_px": STRUCTURAL_LIMIT,
    }


def generate(mask, coords, parsed_pose, seed, declared_margin=3):
    """完整生成：角度迭代 -> 金字塔渲染 -> 越界检测。

    返回包含标签图、RGB、关节真值、越界结果、迭代痕迹的 dict。
    """
    from .parser import midpoint_targets

    target_midpoints = midpoint_targets(parsed_pose)
    angles, trace = resolve_angles(target_midpoints, seed)
    root_xy = coords[JOINT_INDEX["root"]]
    generated_coords = forward_kinematics(root_xy, angles)
    pyramid, markers = render_pyramid(generated_coords, seed)
    labels = pyramid[-1]
    rgb = labels_to_rgb(labels)
    oob = detect_out_of_bounds(labels, mask, declared_margin)
    structural = detect_structural_overflow(labels, coords, generated_coords)
    return {
        "seed": int(seed),
        "labels": labels,
        "markers": markers,
        "pyramid": pyramid,
        "rgb": rgb,
        "angles": angles,
        "generated_coords": generated_coords,
        "input_coords": np.asarray(coords, dtype=np.float64),
        "trace": trace,
        "oob": oob,
        "structural_oob": structural,
        "declared_margin": declared_margin,
        "target_midpoints": target_midpoints,
    }
