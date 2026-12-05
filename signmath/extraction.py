"""从帧序列与词汇标签中提取手势动作区域并建立声源对象。

严格约束：动作区域真值（``segments[*].gt_boxes``）不会被本模块读取；
提取只使用 ``frames`` 与词汇标签给出的词段帧区间。
"""

from __future__ import annotations

from collections import deque
from typing import Any

import numpy as np

from .config import Config
from .samples import SampleBundle


def estimate_background(frames: np.ndarray) -> np.ndarray:
    """用时序中值估计静态背景。

    每个像素在任一词段中被手势覆盖的帧数远小于总帧数，因此中值落在背景上；
    确定性传感器噪声在中值后残差不超过 1 个灰度级。
    """
    median = np.median(frames.astype(np.int16), axis=0)
    return np.rint(median).astype(np.int16)


def difference_mask(frame: np.ndarray, background: np.ndarray, threshold: int) -> np.ndarray:
    """手势轮廓与背景的逐像素最大通道差二值掩码。"""
    delta = np.abs(frame.astype(np.int32) - background.astype(np.int32))
    return np.max(delta, axis=2) >= threshold


def largest_component_bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    """返回最大 4-连通分量的外接框 ``[x, y, w, h]``；无前景时返回 None。"""
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    best_points: list[tuple[int, int]] = []
    for start_y, start_x in np.argwhere(mask):
        start_y, start_x = int(start_y), int(start_x)
        if visited[start_y, start_x]:
            continue
        queue: deque[tuple[int, int]] = deque([(start_y, start_x)])
        visited[start_y, start_x] = True
        component: list[tuple[int, int]] = []
        while queue:
            y, x = queue.popleft()
            component.append((y, x))
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ny, nx = y + dy, x + dx
                if (0 <= ny < height and 0 <= nx < width
                        and mask[ny, nx] and not visited[ny, nx]):
                    visited[ny, nx] = True
                    queue.append((ny, nx))
        if len(component) > len(best_points):
            best_points = component
    if not best_points:
        return None
    ys = [point[0] for point in best_points]
    xs = [point[1] for point in best_points]
    x_min, x_max = min(xs), max(xs)
    y_min, y_max = min(ys), max(ys)
    return x_min, y_min, x_max - x_min + 1, y_max - y_min + 1


def extract_gesture_boxes(sample: SampleBundle, cfg: Config) -> tuple[np.ndarray, np.ndarray]:
    """对每个词汇词段逐帧提取动作区域外接框。

    返回 ``boxes`` 形状 ``(S, T, 4)``（非词段帧为 -1）与估计背景。
    """
    background = estimate_background(sample.frames)
    segment_count = len(sample.segments)
    boxes = np.full((segment_count, cfg.n_frames, 4), -1, dtype=np.int64)

    for seg_index, segment in enumerate(sample.segments):
        f0, f1 = int(segment["start_frame"]), int(segment["end_frame"])
        for frame_index in range(f0, f1):
            mask = difference_mask(sample.frames[frame_index], background, cfg.diff_threshold)
            bbox = largest_component_bbox(mask)
            if bbox is not None:
                boxes[seg_index, frame_index] = np.asarray(bbox, dtype=np.int64)
    return boxes, background


def union_box(boxes: np.ndarray) -> list[int] | None:
    """把若干 ``[x,y,w,h]`` 框合并为并集外接框。"""
    valid = boxes[boxes[:, 0] >= 0]
    if valid.size == 0:
        return None
    x_min = int(valid[:, 0].min())
    y_min = int(valid[:, 1].min())
    x_max = int((valid[:, 0] + valid[:, 2]).max())
    y_max = int((valid[:, 1] + valid[:, 3]).max())
    return [x_min, y_min, x_max - x_min, y_max - y_min]


def event_envelope(time_s: float, onset_s: float, duration_s: float,
                   attack_s: float, release_s: float) -> float:
    """单个口播事件的分段线性发声包络（攻击-保持-释放）。"""
    tau = time_s - onset_s
    if tau < 0.0:
        return 0.0
    if tau < attack_s:
        return max(0.0, tau / attack_s)
    if tau <= duration_s:
        return 1.0
    if tau < duration_s + release_s:
        return (duration_s + release_s - tau) / release_s
    return 0.0


def object_weight_at(object_record: dict[str, Any], time_s: float) -> float:
    """声源对象在某一时刻的发声强度映射值（多事件包络按峰值叠加）。"""
    mapping = object_record["intensity_map"]
    weight = 0.0
    for event in mapping["events"]:
        weight += float(event["peak"]) * event_envelope(
            time_s,
            float(event["onset_s"]),
            float(event["duration_s"]),
            float(mapping["attack_s"]),
            float(mapping["release_s"]),
        )
    return weight


def build_source_objects(sample: SampleBundle, boxes: np.ndarray, cfg: Config) -> list[dict[str, Any]]:
    """把提取区域与口播事件绑定为声源对象。

    每个对象包含：有效时间区间（由口播事件时刻推导）、发声强度映射参数、
    提取区域逐帧框与并集框。对象 ID 与词汇段/遮挡标记/声源渲染一一对应。
    """
    objects: list[dict[str, Any]] = []
    for seg_index, segment in enumerate(sample.segments):
        seg_id = segment["segment_id"]
        seg_events = [event for event in sample.events if event["segment_id"] == seg_id]
        mapped_events = [
            {
                "event_id": event["event_id"],
                "word": event["word"],
                "onset_s": event["onset_s"],
                "duration_s": event["duration_s"],
                "peak": event["intensity"],
                "f0_hz": event["f0_hz"],
                "phase": event["phase"],
            }
            for event in seg_events
        ]
        onset_min = min(float(event["onset_s"]) for event in seg_events)
        support_end = max(
            float(event["onset_s"]) + float(event["duration_s"]) + cfg.release_s
            for event in seg_events
        )
        segment_boxes = boxes[seg_index, int(segment["start_frame"]):int(segment["end_frame"])]
        objects.append({
            "object_id": f"src_{seg_id}",
            "segment_id": seg_id,
            "label": segment["label"],
            "segment_index": seg_index,
            "gesture_frame_interval": [int(segment["start_frame"]), int(segment["end_frame"])],
            "valid_interval_s": [round(onset_min, 6), round(support_end, 6)],
            "intensity_map": {
                "mapping": "sum_of_event_attack_hold_release_envelopes",
                "attack_s": cfg.attack_s,
                "release_s": cfg.release_s,
                "events": mapped_events,
            },
            "extracted_box_union": union_box(segment_boxes),
        })
    return objects


def weight_matrix(objects: list[dict[str, Any]], times_s: np.ndarray) -> np.ndarray:
    """计算 ``(T, S)`` 逐时刻声源强度权重。"""
    weights = np.zeros((times_s.shape[0], len(objects)), dtype=np.float64)
    for obj_index, obj in enumerate(objects):
        for frame_index, time_s in enumerate(times_s):
            weights[frame_index, obj_index] = object_weight_at(obj, float(time_s))
    return weights
