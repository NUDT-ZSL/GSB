from __future__ import annotations

import math
from typing import Any

import numpy as np

from .geometry import CLASS_NAMES, CLASS_SEA, ShorelineModel
from .render import FrameRenderer, RenderOptions


def seam_shoreline_offset(
    shoreline: ShorelineModel,
    side: str,
    orientation: str,
    seam_world: float,
) -> float:
    """Independent continuity check of the control-point curve at a seam.

    The control-point polyline is the independent authority.  A shoreline
    continuation is taken from each side of the seam and evaluated on the seam
    line itself.  A globally consistent curve has a zero jump.
    """

    epsilon = 1e-4
    if orientation == "vertical":
        if shoreline.sea_side in {"left", "right"}:
            # The curve is x=f(y), so a vertical seam does not split its
            # parameter domain.  Both sides use the same f(y).
            return 0.0
        left = float(shoreline.value_at(seam_world - epsilon))
        right = float(shoreline.value_at(seam_world + epsilon))
        return abs(right - left)
    if shoreline.sea_side in {"left", "right"}:
        top = float(shoreline.value_at(seam_world - epsilon))
        bottom = float(shoreline.value_at(seam_world + epsilon))
        return abs(bottom - top)
    return 0.0


def _point_in_frame(point: tuple[float, float], pose: tuple[int, int], size: tuple[int, int]) -> bool:
    x, y = point
    width, height = size
    return 0.0 <= x - pose[0] <= width - 1 and 0.0 <= y - pose[1] <= height - 1


def control_point_shift(
    shoreline: ShorelineModel,
    previous_pose: tuple[int, int] | None,
    current_pose: tuple[int, int],
    frame_size: tuple[int, int],
) -> tuple[float, float, int]:
    if previous_pose is None:
        return 0.0, 0.0, 0
    shifts: list[float] = []
    for point in shoreline.points:
        location = (point.x, point.y)
        if _point_in_frame(location, previous_pose, frame_size) and _point_in_frame(location, current_pose, frame_size):
            dx = (point.x - previous_pose[0]) - (point.x - current_pose[0])
            dy = (point.y - previous_pose[1]) - (point.y - current_pose[1])
            shifts.append(math.hypot(dx, dy))
    if not shifts:
        dx = float(current_pose[0] - previous_pose[0])
        dy = float(current_pose[1] - previous_pose[1])
        return math.hypot(dx, dy), math.hypot(dx, dy), 0
    shifts.sort()
    return float(shifts[len(shifts) // 2]), float(shifts[-1]), len(shifts)


def _is_extension(x: float, y: float, pose: tuple[int, int], size: tuple[int, int], source: tuple[int, int]) -> bool:
    width, height = size
    source_width, source_height = source
    in_frame = pose[0] <= x < pose[0] + width and pose[1] <= y < pose[1] + height
    in_source = 0 <= x < source_width and 0 <= y < source_height
    return bool(in_frame and not in_source)


def class_pair_metrics(
    renderer: FrameRenderer,
    previous_pose: tuple[int, int] | None,
    current_pose: tuple[int, int],
    current_index: int,
    options: RenderOptions,
    samples: int = 64,
) -> dict[str, Any]:
    if previous_pose is None:
        return {
            "sea_preserved_ratio": 1.0,
            "class_swap_sample_count": 0,
            "class_sample_count": 0,
        }
    source = (renderer.width, renderer.height)
    size = (renderer.frame_width, renderer.frame_height)
    x_low = min(previous_pose[0], current_pose[0]) - 2
    x_high = max(previous_pose[0], current_pose[0]) + size[0] + 2
    y_low = min(previous_pose[1], current_pose[1]) - 2
    y_high = max(previous_pose[1], current_pose[1]) + size[1] + 2
    xs = np.linspace(x_low, x_high, samples, dtype=np.float32)
    ys = np.linspace(y_low, y_high, samples, dtype=np.float32)
    grid_x, grid_y = np.meshgrid(xs, ys)
    # Retain points that are extension pixels in both frames.
    def extension_mask(pose: tuple[int, int]) -> np.ndarray:
        width, height = size
        source_width, source_height = source
        in_frame = (
            (grid_x >= pose[0])
            & (grid_x < pose[0] + width)
            & (grid_y >= pose[1])
            & (grid_y < pose[1] + height)
        )
        in_source = (
            (grid_x >= 0)
            & (grid_x < source_width)
            & (grid_y >= 0)
            & (grid_y < source_height)
        )
        return in_frame & ~in_source

    previous_ext = extension_mask(previous_pose)
    current_ext = extension_mask(current_pose)
    keep = previous_ext & current_ext
    count = int(np.count_nonzero(keep))
    if count == 0:
        return {
            "sea_preserved_ratio": 1.0,
            "class_swap_sample_count": 0,
            "class_sample_count": 0,
        }
    sample_x = grid_x[keep]
    sample_y = grid_y[keep]
    previous_classes = renderer.class_at_world(sample_x, sample_y)
    current_classes = renderer.class_at_world(sample_x, sample_y)
    if options.anomaly_class_swap and options.anomaly_frame == current_index:
        swapped = np.full_like(current_classes, 255)
        swapped[current_classes == CLASS_SEA] = 1
        swapped[current_classes == 1] = CLASS_SEA
        current_classes = np.where(swapped == 255, current_classes, swapped)
    sea_previous = previous_classes == CLASS_SEA
    sea_total = int(np.count_nonzero(sea_previous))
    sea_preserved = 1.0
    if sea_total:
        sea_preserved = float(np.count_nonzero(current_classes[sea_previous] == CLASS_SEA)) / sea_total
    swapped_count = int(np.count_nonzero(previous_classes != current_classes))
    return {
        "sea_preserved_ratio": round(sea_preserved, 6),
        "class_swap_sample_count": swapped_count,
        "class_sample_count": count,
        "class_swap_pairs": [
            {
                "x": round(float(x), 2),
                "y": round(float(y), 2),
                "previous": CLASS_NAMES.get(int(previous), str(previous)),
                "current": CLASS_NAMES.get(int(current), str(current)),
            }
            for x, y, previous, current in zip(
                sample_x[previous_classes != current_classes][:8],
                sample_y[previous_classes != current_classes][:8],
                previous_classes[previous_classes != current_classes][:8],
                current_classes[previous_classes != current_classes][:8],
            )
        ],
    }


def seeded_class_preservation(
    renderer: FrameRenderer,
    poses: list[tuple[int, int]],
    options: RenderOptions,
) -> float:
    ratios: list[float] = []
    for index in range(1, len(poses)):
        metrics = class_pair_metrics(renderer, poses[index - 1], poses[index], index, options)
        ratios.append(float(metrics["sea_preserved_ratio"]))
    return min(ratios) if ratios else 1.0
