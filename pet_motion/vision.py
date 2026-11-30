"""首帧视觉处理：宠物分割、外观特征提取与背景修复。

合成数据的背景由大面积纯色块构成，因此用"边框颜色量化 + 颜色距离阈值 +
最大连通域"即可稳定分割；不引入 OpenCV 等额外依赖。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .errors import ERR_NO_PET, PetMotionError

HIST_BINS_PER_CHANNEL = 8
HIST_TOTAL_BINS = HIST_BINS_PER_CHANNEL**3
MIN_PET_PIXELS = 64


@dataclass(frozen=True)
class Appearance:
    """首帧外观条件。"""

    width: int
    height: int
    bbox: tuple[int, int, int, int]          # x0, y0, x1, y1
    main_color: tuple[int, int, int]         # 宠物像素中位色
    color_histogram: np.ndarray              # 归一化 512 维直方图
    sprite: np.ndarray                       # 包围盒 RGBA 外观切片
    sprite_mask: np.ndarray                  # 包围盒内布尔掩码
    background: np.ndarray                   # 修复后的纯背景 RGB 图
    pixel_count: int


def load_rgb(path: str) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8)


def color_histogram(image: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """对掩码区域计算归一化 RGB 颜色直方图（每通道 8 桶，共 512 桶）。"""
    pixels = image[mask].astype(np.int64)
    quantized = np.minimum(pixels // 32, HIST_BINS_PER_CHANNEL - 1)
    indices = (
        quantized[:, 0] * HIST_BINS_PER_CHANNEL**2
        + quantized[:, 1] * HIST_BINS_PER_CHANNEL
        + quantized[:, 2]
    )
    hist = np.bincount(indices, minlength=HIST_TOTAL_BINS).astype(np.float64)
    total = hist.sum()
    if total > 0:
        hist /= total
    return hist


def histogram_distance(hist_a: np.ndarray, hist_b: np.ndarray) -> float:
    """L1 归一化直方图距离，取值 [0, 1]。"""
    return float(np.abs(hist_a - hist_b).sum())


def segment_pet(image: np.ndarray) -> Appearance:
    """从首帧分割宠物主体并提取外观特征。"""
    height, width = image.shape[:2]
    border = np.concatenate([
        image[0, :],
        image[-1, :],
        image[:, 0],
        image[:, -1],
    ], axis=0)
    # 边框按颜色聚类，仅保留占边框足够比例的颜色作为背景色板，
    # 避免偶尔贴边的前景小色块污染背景模型
    palette, counts = np.unique(border.reshape(-1, 3), axis=0, return_counts=True)
    order = np.argsort(counts)[::-1]
    palette = palette[order]
    counts = counts[order]
    dominant_fraction = counts[0] / counts.sum()
    keep = counts >= max(8, int(border.shape[0] * 0.05))
    if dominant_fraction < 0.5 and keep.sum() == 0:
        keep = np.zeros_like(counts, dtype=bool)
        keep[0] = True
    background_palette = palette[keep][:4]

    distances = np.min(
        np.linalg.norm(
            image[:, :, None, :].astype(np.int16)
            - background_palette[None, None, :, :].astype(np.int16),
            axis=3,
        ),
        axis=2,
    )
    candidate = distances > 45

    # 合成场景中可能存在地毯等内部装饰色块；宠物主体使用暖色
    # （红通道显著强于绿/蓝），用暖色加权挑选正确连通域。
    mask = _select_pet_component(candidate, image)
    if mask.sum() < MIN_PET_PIXELS:
        raise PetMotionError(
            ERR_NO_PET,
            "首帧中未检测到足够面积的宠物主体（连通像素 "
            f"{int(mask.sum())} < {MIN_PET_PIXELS}）",
        )

    ys, xs = np.where(mask)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1

    pet_pixels = image[mask]
    main_color = tuple(int(v) for v in np.median(pet_pixels, axis=0))
    histogram = color_histogram(image, mask)

    sprite, sprite_mask = _extract_sprite(image, mask, x0, y0, x1, y1)
    background = _inpaint_background(image, mask, background_palette)

    return Appearance(
        width=width,
        height=height,
        bbox=(x0, y0, x1, y1),
        main_color=main_color,
        color_histogram=histogram,
        sprite=sprite,
        sprite_mask=sprite_mask,
        background=background,
        pixel_count=int(mask.sum()),
    )


def detect_bbox(frame: np.ndarray, reference: Appearance) -> tuple[int, int, int, int]:
    """在生成帧中重新定位宠物包围盒，用于独立的轨迹指标计算。"""
    target = np.array(reference.main_color, dtype=np.int16)
    distance = np.linalg.norm(frame.astype(np.int16) - target, axis=2)
    mask = distance < 60
    mask = _largest_component(mask)
    if mask.sum() < MIN_PET_PIXELS // 2:
        return reference.bbox
    ys, xs = np.where(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def bbox_center(bbox: tuple[int, int, int, int]) -> tuple[float, float]:
    x0, y0, x1, y1 = bbox
    return (x0 + x1) / 2.0, (y0 + y1) / 2.0


def _extract_sprite(
    image: np.ndarray,
    mask: np.ndarray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
) -> tuple[np.ndarray, np.ndarray]:
    sprite = np.zeros((y1 - y0, x1 - x0, 4), dtype=np.uint8)
    sub_mask = mask[y0:y1, x0:x1]
    sprite[:, :, :3] = image[y0:y1, x0:x1]
    sprite[:, :, 3] = (sub_mask * 255).astype(np.uint8)
    return sprite, sub_mask


def _inpaint_background(
    image: np.ndarray,
    mask: np.ndarray,
    palette: np.ndarray,
) -> np.ndarray:
    """用最近背景色填充被宠物遮挡的区域，得到干净背景。"""
    background = image.copy()
    fill = palette[0].astype(np.uint8)
    background[mask] = fill
    return background


def _largest_component(mask: np.ndarray) -> np.ndarray:
    """4 邻接 BFS 求最大连通域，纯 NumPy/Python 实现。"""
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    best = np.zeros_like(mask, dtype=bool)
    best_size = 0
    for start_y, start_x in zip(*np.where(mask & ~visited)):
        if visited[start_y, start_x]:
            continue
        queue = deque([(start_y, start_x)])
        visited[start_y, start_x] = True
        members = []
        while queue:
            cy, cx = queue.popleft()
            members.append((cy, cx))
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if (
                    0 <= ny < height
                    and 0 <= nx < width
                    and mask[ny, nx]
                    and not visited[ny, nx]
                ):
                    visited[ny, nx] = True
                    queue.append((ny, nx))
        if len(members) > best_size:
            best_size = len(members)
            best = np.zeros_like(mask, dtype=bool)
            best[tuple(np.array(members).T)] = True
    return best


def _select_pet_component(mask: np.ndarray, image: np.ndarray) -> np.ndarray:
    """在候选连通域中按面积 + 暖色（宠物）评分挑选主体。"""
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    best = np.zeros_like(mask, dtype=bool)
    best_score = -np.inf
    for start_y, start_x in zip(*np.where(mask & ~visited)):
        if visited[start_y, start_x]:
            continue
        queue = deque([(start_y, start_x)])
        visited[start_y, start_x] = True
        members = []
        while queue:
            cy, cx = queue.popleft()
            members.append((cy, cx))
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if (
                    0 <= ny < height
                    and 0 <= nx < width
                    and mask[ny, nx]
                    and not visited[ny, nx]
                ):
                    visited[ny, nx] = True
                    queue.append((ny, nx))
        component = np.zeros_like(mask, dtype=bool)
        component[tuple(np.array(members).T)] = True
        pixels = image[component].astype(np.int16)
        warmness = float(
            np.mean(pixels[:, 0] - (pixels[:, 1] + pixels[:, 2]) / 2.0)
        )
        score = len(members) + warmness * 40.0
        if score > best_score:
            best_score = score
            best = component
    return best
