"""代表帧证据图：关键区域框、候选字幕矩形与视线跳变方向标注。

输出二进制 PPM（P6），任何看图器均可打开，且只依赖 NumPy。
颜色约定：
- 绿色：检测到的手部关键区域框；
- 红色：最优候选字幕矩形；
- 黄色：次优候选（最多画两个，避免画面过载）；
- 青色箭头：关键区域中心 → 字幕中心的视线跳变方向。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .assessment import SegmentVerdict
from .datasynth import Sample
from .geometry import Rect
from .segments import SegmentAggregate

GREEN = (60, 230, 90)
RED = (235, 70, 70)
YELLOW = (235, 210, 70)
CYAN = (70, 210, 235)


def _draw_rect(image: np.ndarray, rect: Rect, color: tuple[int, int, int]) -> None:
    if rect.is_empty:
        return
    height, width = image.shape[:2]
    x0 = max(0, rect.x)
    y0 = max(0, rect.y)
    x1 = min(width - 1, rect.x2 - 1)
    y1 = min(height - 1, rect.y2 - 1)
    image[y0, x0 : x1 + 1] = color
    image[y1, x0 : x1 + 1] = color
    image[y0 : y1 + 1, x0] = color
    image[y0 : y1 + 1, x1] = color


def _draw_line(
    image: np.ndarray,
    start: tuple[int, int],
    end: tuple[int, int],
    color: tuple[int, int, int],
) -> None:
    height, width = image.shape[:2]
    x0, y0 = start
    x1, y1 = end
    steps = max(abs(x1 - x0), abs(y1 - y0), 1)
    for step in range(steps + 1):
        x = round(x0 + (x1 - x0) * step / steps)
        y = round(y0 + (y1 - y0) * step / steps)
        if 0 <= x < width and 0 <= y < height:
            image[y, x] = color


def _draw_arrow(
    image: np.ndarray,
    start: tuple[float, float],
    end: tuple[float, float],
    color: tuple[int, int, int],
) -> None:
    start_i = (round(start[0]), round(start[1]))
    end_i = (round(end[0]), round(end[1]))
    _draw_line(image, start_i, end_i, color)
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = max(np.hypot(dx, dy), 1.0)
    ux, uy = dx / length, dy / length
    head = 3.0
    for side in (-1.0, 1.0):
        tip_x = end[0] - ux * head + side * uy * head * 0.7
        tip_y = end[1] - uy * head - side * ux * head * 0.7
        _draw_line(image, end_i, (round(tip_x), round(tip_y)), color)


def render_segment_evidence(
    sample: Sample,
    aggregate: SegmentAggregate,
    verdict: SegmentVerdict,
    output_path: str | Path,
) -> Path:
    """在片段代表帧（中间帧）上叠加标注并写出 PPM。"""
    representative = (aggregate.start + aggregate.end) // 2
    gray = sample.frames[representative]
    image = np.repeat(gray[:, :, None], 3, axis=2).astype(np.uint8)

    key_bbox = aggregate.frame_bboxes[representative - aggregate.start]
    _draw_rect(image, key_bbox, GREEN)

    ranked = verdict.ranked_evaluations
    for evaluation in ranked[1:3]:
        _draw_rect(image, evaluation.candidate.rect, YELLOW)
    best_rect = ranked[0].candidate.rect
    _draw_rect(image, best_rect, RED)

    if not key_bbox.is_empty:
        _draw_arrow(image, key_bbox.center, best_rect.center, CYAN)

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    height, width = image.shape[:2]
    with target.open("wb") as handle:
        header = f"P6\n{width} {height}\n255\n".encode("ascii")
        handle.write(header)
        handle.write(image.astype(np.uint8).tobytes())
    return target
