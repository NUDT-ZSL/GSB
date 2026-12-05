"""字幕安全区矩形与手势动作区域的逐帧重叠检测与调整标记。"""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import Config


def rectangle_intersection(a: np.ndarray | tuple[int, int, int, int],
                           b: np.ndarray | tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """半开矩形 ``[x, y, w, h]`` 的交集 ``[ix, iy, iw, ih]``。"""
    ax, ay, aw, ah = (int(v) for v in a)
    bx, by, bw, bh = (int(v) for v in b)
    ix0 = max(ax, bx)
    iy0 = max(ay, by)
    ix1 = min(ax + aw, bx + bw)
    iy1 = min(ay + ah, by + bh)
    if ix1 <= ix0 or iy1 <= iy0:
        return (0, 0, 0, 0)
    return (ix0, iy0, ix1 - ix0, iy1 - iy0)


def rectangle_area(rect: tuple[int, int, int, int] | np.ndarray) -> int:
    return int(rect[2]) * int(rect[3])


def compute_occlusion(sample, boxes: np.ndarray, objects: list[dict[str, Any]],
                      cfg: Config) -> dict[str, Any]:
    """逐帧逐对象计算重叠指标，并把连续遮挡帧聚合为调整条目。

    返回 ``rows``（逐帧明细）与 ``marks``（需要调整字幕位置或手势窗口的条目）。
    """
    rows: list[dict[str, Any]] = []
    per_object_frames: dict[str, list[dict[str, Any]]] = {
        obj["object_id"]: [] for obj in objects
    }

    for frame_index in range(cfg.n_frames):
        subtitle_rect = tuple(int(v) for v in sample.subtitle[frame_index])
        subtitle_area = rectangle_area(subtitle_rect)
        for obj_index, obj in enumerate(objects):
            box = boxes[obj_index, frame_index]
            if int(box[0]) < 0:
                continue
            gesture_rect = tuple(int(v) for v in box)
            gesture_area = rectangle_area(gesture_rect)
            intersection = rectangle_intersection(gesture_rect, subtitle_rect)
            overlap_area = rectangle_area(intersection)
            ratio_gesture = overlap_area / gesture_area if gesture_area > 0 else 0.0
            ratio_subtitle = overlap_area / subtitle_area if subtitle_area > 0 else 0.0
            occluded = bool(overlap_area > 0 and ratio_gesture >= cfg.occl_ratio_frame)
            row = {
                "frame": frame_index,
                "time_s": round(frame_index / cfg.fps, 6),
                "object_id": obj["object_id"],
                "segment_id": obj["segment_id"],
                "label": obj["label"],
                "sound_source_id": obj["object_id"],
                "gesture_box": list(gesture_rect),
                "subtitle_rect": list(subtitle_rect),
                "intersection_rect": list(intersection),
                "overlap_area_px": overlap_area,
                "gesture_area_px": gesture_area,
                "subtitle_area_px": subtitle_area,
                "overlap_ratio_gesture": round(ratio_gesture, 6),
                "overlap_ratio_subtitle": round(ratio_subtitle, 6),
                "occluded": occluded,
            }
            rows.append(row)
            per_object_frames[obj["object_id"]].append(row)

    marks = _aggregate_marks(per_object_frames, objects, cfg)
    return {"rows": rows, "marks": marks}


def _aggregate_marks(per_object_frames: dict[str, list[dict[str, Any]]],
                     objects: list[dict[str, Any]], cfg: Config) -> list[dict[str, Any]]:
    object_by_id = {obj["object_id"]: obj for obj in objects}
    marks: list[dict[str, Any]] = []
    mark_index = 0
    for object_id, frame_rows in per_object_frames.items():
        run: list[dict[str, Any]] = []
        for row in frame_rows:
            if row["occluded"]:
                run.append(row)
            else:
                if run:
                    marks.append(_build_mark(mark_index, object_id, run, object_by_id[object_id], cfg))
                    mark_index += 1
                    run = []
        if run:
            marks.append(_build_mark(mark_index, object_id, run, object_by_id[object_id], cfg))
            mark_index += 1
    marks.sort(key=lambda mark: (mark["start_frame"], mark["object_id"]))
    for index, mark in enumerate(marks):
        mark["mark_index"] = index
    return marks


def _build_mark(mark_index: int, object_id: str, run: list[dict[str, Any]],
                obj: dict[str, Any], cfg: Config) -> dict[str, Any]:
    ratios = [row["overlap_ratio_gesture"] for row in run]
    max_ratio = max(ratios)
    mean_ratio = sum(ratios) / len(ratios)
    start_frame = run[0]["frame"]
    end_frame = run[-1]["frame"]
    frame_count = len(run)

    if max_ratio >= cfg.occl_strong_ratio and frame_count >= cfg.occl_strong_frames:
        action = "move_subtitle_safe_area"
        reason = (f"手势区域最大重叠 {max_ratio:.2%}、持续 {frame_count} 帧，"
                 "建议把字幕安全区移出手势窗口（如上移或换侧）。")
    elif frame_count >= cfg.occl_mark_min_frames and max_ratio >= cfg.occl_alert_ratio:
        action = "move_gesture_window"
        reason = (f"重叠持续 {frame_count} 帧、最大比例 {max_ratio:.2%}，"
                 "建议调整该手势段的取景窗口或拍摄/演示位置。")
    else:
        action = "monitor"
        reason = f"短暂/轻微重叠（{frame_count} 帧，最大 {max_ratio:.2%}），建议持续观察。"

    return {
        "mark_index": mark_index,
        "object_id": object_id,
        "segment_id": obj["segment_id"],
        "label": obj["label"],
        "sound_source_id": obj["object_id"],
        "associated_focus": {
            "focus_object_id": obj["object_id"],
            "label": obj["label"],
            "gesture_frame_interval": obj["gesture_frame_interval"],
            "valid_interval_s": obj["valid_interval_s"],
        },
        "start_frame": start_frame,
        "end_frame": end_frame,
        "start_time_s": round(start_frame / cfg.fps, 6),
        "end_time_s": round(end_frame / cfg.fps, 6),
        "overlap_frame_count": frame_count,
        "max_overlap_ratio_gesture": round(max_ratio, 6),
        "mean_overlap_ratio_gesture": round(mean_ratio, 6),
        "recommended_action": action,
        "reason": reason,
        "thresholds": {
            "frame_ratio": cfg.occl_ratio_frame,
            "alert_ratio": cfg.occl_alert_ratio,
            "mark_min_frames": cfg.occl_mark_min_frames,
            "strong_ratio": cfg.occl_strong_ratio,
            "strong_frames": cfg.occl_strong_frames,
        },
    }
