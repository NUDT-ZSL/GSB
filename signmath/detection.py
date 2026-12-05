"""逐帧手部关键区域定位：背景差 + 相邻帧差的阈值分割。

分割规则（业务要求 2）：
1. 与背景基线差值超过背景阈值的像素构成背景差掩码；
2. 与上一帧差值超过帧差阈值的像素构成运动掩码；
3. 对背景差掩码做连通域分析，若某连通域与运动掩码相交则视为运动中的手，
   否则视为静止手；仅保留与手部尺寸相当的连通域，剔除散粒噪声；
4. 取保留连通域的并集外接矩形作为该帧关键区域框。

第 0 帧没有上一帧，运动掩码退化为全 False，连通域全部按静止手处理。
真值框只用于交并比核对，不参与任何候选计算。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Rules
from .datasynth import HandTruth, Sample
from .geometry import Rect, bbox_from_mask, center_displacement, iou, union_bbox

# 连通域最小面积（像素），低于该值视为噪声而非手部
MIN_COMPONENT_AREA = 60


@dataclass(frozen=True)
class FrameDetection:
    frame_index: int
    bbox: Rect
    displacement: float
    truth_iou: float
    within_tolerance: bool


def _foreground_masks(
    frames: np.ndarray, background: np.ndarray, rules: Rules
) -> tuple[np.ndarray, np.ndarray]:
    bg_mask = np.abs(frames.astype(np.int16) - background.astype(np.int16)) > (
        rules.bg_diff_threshold
    )
    motion_mask = np.zeros_like(bg_mask)
    motion_mask[1:] = (
        np.abs(frames[1:].astype(np.int16) - frames[:-1].astype(np.int16))
        > rules.frame_diff_threshold
    )
    return bg_mask, motion_mask


def _label_components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """4-邻接连通域标记（纯 NumPy 迭代实现，避免引入额外依赖）。"""
    labels = np.zeros(mask.shape, dtype=np.int32)
    next_label = 1
    equivalences: dict[int, int] = {}

    def root(label: int) -> int:
        while equivalences.get(label, label) != label:
            label = equivalences[label]
        return label

    rows, cols = np.where(mask)
    for r, c in zip(rows.tolist(), cols.tolist()):
        neighbors = []
        if r > 0 and labels[r - 1, c]:
            neighbors.append(int(labels[r - 1, c]))
        if c > 0 and labels[r, c - 1]:
            neighbors.append(int(labels[r, c - 1]))
        if not neighbors:
            labels[r, c] = next_label
            equivalences[next_label] = next_label
            next_label += 1
            continue
        roots = sorted({root(label) for label in neighbors})
        chosen = roots[0]
        labels[r, c] = chosen
        for other in roots[1:]:
            equivalences[other] = chosen

    # 第二遍：按等价关系扁平化标签
    remap = {label: root(label) for label in range(1, next_label)}
    canonical = {value: idx + 1 for idx, value in enumerate(sorted(set(remap.values())))}
    flat = np.zeros_like(labels)
    for old, new in remap.items():
        flat[labels == old] = canonical[new]
    return flat, len(canonical)


def _frame_bbox(bg_frame: np.ndarray, motion_frame: np.ndarray) -> Rect:
    labeled, count = _label_components(bg_frame)
    if count == 0:
        return Rect.empty()
    kept = np.zeros_like(bg_frame)
    for label in range(1, count + 1):
        component = labeled == label
        if component.sum() < MIN_COMPONENT_AREA:
            continue
        # 与运动掩码相交 = 运动中的手；不相交 = 静止手，两种均保留
        kept |= component
    return bbox_from_mask(kept)


def detect_key_regions(sample: Sample) -> list[FrameDetection]:
    """对全部帧执行分割定位，并与真值框核对交并比与位移。"""
    rules = sample.rules
    bg_mask, motion_mask = _foreground_masks(sample.frames, sample.background, rules)

    detections: list[FrameDetection] = []
    previous: Rect = Rect.empty()
    for frame_index in range(sample.frame_count):
        bbox = _frame_bbox(bg_mask[frame_index], motion_mask[frame_index])
        displacement = center_displacement(previous, bbox)
        truth: HandTruth = sample.hand_truth[frame_index]
        score = iou(bbox, truth.union)
        detections.append(
            FrameDetection(
                frame_index=frame_index,
                bbox=bbox,
                displacement=displacement,
                truth_iou=score,
                within_tolerance=score >= rules.iou_tolerance,
            )
        )
        previous = bbox
    return detections


def verify_detections(detections: list[FrameDetection], rules: Rules) -> dict:
    """汇总真值核对结果，返回最小/平均交并比与越界帧。"""
    scores = np.array([d.truth_iou for d in detections], dtype=float)
    failed = [d.frame_index for d in detections if not d.within_tolerance]
    return {
        "iou_tolerance": rules.iou_tolerance,
        "min_iou": float(scores.min()),
        "mean_iou": float(scores.mean()),
        "out_of_tolerance_frames": failed,
    }


def segment_union_bbox(
    detections: list[FrameDetection], start: int, end: int
) -> Rect:
    """片段内逐帧检测框的并集外接框（边界严格限定在标签起止帧内）。"""
    return union_bbox(d.bbox for d in detections[start : end + 1])
