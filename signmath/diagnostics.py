"""逐帧诊断标注与本地 PPM 可视化（仅 NumPy + 标准库，无外部图像依赖）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config

OBJECT_COLORS = [
    (0, 220, 90),    # S0 绿
    (255, 210, 0),   # S1 黄
    (0, 200, 255),   # S2 青
    (255, 120, 220), # S3 品红
    (255, 140, 60),  # S4 橙
]
SUBTITLE_COLOR = (70, 130, 255)
OVERLAP_COLOR = (255, 60, 60)
MAIN_PAN_COLOR = (255, 255, 255)


def _draw_rect_outline(image: np.ndarray, rect: tuple[int, int, int, int],
                       color: tuple[int, int, int], thickness: int = 1) -> None:
    height, width = image.shape[:2]
    x, y, w, h = rect
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(width, x + w), min(height, y + h)
    for offset in range(thickness):
        if y0 + offset < y1:
            image[y0 + offset, x0:x1] = color
        if y1 - 1 - offset >= y0:
            image[y1 - 1 - offset, x0:x1] = color
        if x0 + offset < x1:
            image[y0:y1, x0 + offset] = color
        if x1 - 1 - offset >= x0:
            image[y0:y1, x1 - 1 - offset] = color


def _draw_filled_rect(image: np.ndarray, rect: tuple[int, int, int, int],
                      color: tuple[int, int, int]) -> None:
    height, width = image.shape[:2]
    x, y, w, h = rect
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(width, x + w), min(height, y + h)
    if x1 > x0 and y1 > y0:
        image[y0:y1, x0:x1] = color


def _blend_rect(image: np.ndarray, rect: tuple[int, int, int, int],
                color: tuple[int, int, int], alpha: float) -> None:
    height, width = image.shape[:2]
    x, y, w, h = rect
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(width, x + w), min(height, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    region = image[y0:y1, x0:x1].astype(np.float64)
    blended = region * (1.0 - alpha) + np.asarray(color, dtype=np.float64) * alpha
    image[y0:y1, x0:x1] = np.clip(np.rint(blended), 0, 255).astype(np.uint8)


def _az_to_x(az_deg: float, width: int) -> int:
    return int(round((az_deg + 180.0) / 360.0 * (width - 1)))


def annotate_frame(frame: np.ndarray, frame_index: int, sample, boxes: np.ndarray,
                   objects: list[dict[str, Any]], spatial: dict[str, Any],
                   occlusion_rows_by_frame: dict[int, list[dict[str, Any]]],
                   cfg: Config) -> np.ndarray:
    """在单帧上叠加字幕框、手势提取框、重叠区与顶部方位标尺。"""
    image = frame.copy()
    subtitle_rect = tuple(int(v) for v in sample.subtitle[frame_index])
    _draw_rect_outline(image, subtitle_rect, SUBTITLE_COLOR, thickness=1)

    overlaps = occlusion_rows_by_frame.get(frame_index, [])
    for row in overlaps:
        intersection = tuple(row["intersection_rect"])
        if intersection[2] > 0 and intersection[3] > 0:
            _blend_rect(image, intersection, OVERLAP_COLOR, alpha=0.55)

    for obj_index, obj in enumerate(objects):
        box = boxes[obj_index, frame_index]
        if int(box[0]) < 0:
            continue
        color = OBJECT_COLORS[obj_index % len(OBJECT_COLORS)]
        rect = tuple(int(v) for v in box)
        _draw_rect_outline(image, rect, color, thickness=1)
        center_x = int(round(rect[0] + rect[2] / 2.0))
        center_y = int(round(rect[1] + rect[3] / 2.0))
        _draw_filled_rect(image, (center_x - 1, center_y - 1, 3, 3), color)

    # 顶部方位标尺：-180..180 映射到整幅宽度；刻度与声源/主声像标记。
    _draw_filled_rect(image, (0, 0, cfg.width, 5), (20, 20, 24))
    for tick_az in (-180.0, -90.0, 0.0, 90.0, 180.0):
        tick_x = _az_to_x(tick_az, cfg.width)
        _draw_filled_rect(image, (tick_x, 0, 1, 5), (110, 110, 120))

    row_position = int(np.where(spatial["frame_indices"] == frame_index)[0][0])
    for obj_index in range(len(objects)):
        az = spatial["head_az"][row_position, obj_index]
        if np.isnan(az):
            continue
        marker_x = _az_to_x(float(az), cfg.width)
        color = OBJECT_COLORS[obj_index % len(OBJECT_COLORS)]
        _draw_filled_rect(image, (marker_x - 1, 1, 3, 3), color)

    focus_id = int(spatial["focus_index"][row_position])
    if focus_id >= 0 and not np.isnan(spatial["main_az"][row_position]):
        main_x = _az_to_x(float(spatial["main_az"][row_position]), cfg.width)
        _draw_filled_rect(image, (main_x - 1, 0, 2, 5), MAIN_PAN_COLOR)
    return image


def write_ppm(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    height, width = image.shape[:2]
    header = f"P6\n{width} {height}\n255\n".encode("ascii")
    with open(path, "wb") as handle:
        handle.write(header)
        handle.write(np.ascontiguousarray(image, dtype=np.uint8).tobytes())


def write_diagnostics(sample, boxes: np.ndarray, objects: list[dict[str, Any]],
                      spatial: dict[str, Any], occlusion: dict[str, Any],
                      cfg: Config, diag_dir: Path | str) -> dict[str, Any]:
    diag_dir = Path(diag_dir)
    annotated_dir = diag_dir / "annotated"
    annotated_dir.mkdir(parents=True, exist_ok=True)

    rows_by_frame: dict[int, list[dict[str, Any]]] = {}
    for row in occlusion["rows"]:
        rows_by_frame.setdefault(int(row["frame"]), []).append(row)

    jsonl_path = diag_dir / "annotations.jsonl"
    with open(jsonl_path, "w", encoding="utf-8") as handle:
        for frame_index in range(cfg.n_frames):
            row_position = int(np.where(spatial["frame_indices"] == frame_index)[0][0])
            source_records = []
            for obj_index, obj in enumerate(objects):
                box = boxes[obj_index, frame_index]
                if int(box[0]) < 0:
                    continue
                source_records.append({
                    "object_id": obj["object_id"],
                    "label": obj["label"],
                    "gesture_box": [int(v) for v in box],
                    "world_azimuth_deg": _round_or_none(spatial["world_az"][row_position, obj_index]),
                    "world_elevation_deg": _round_or_none(spatial["world_el"][row_position, obj_index]),
                    "head_azimuth_deg": _round_or_none(spatial["head_az"][row_position, obj_index]),
                    "head_elevation_deg": _round_or_none(spatial["head_el"][row_position, obj_index]),
                    "pan_gains": [round(float(v), 9) for v in spatial["pan"][row_position, obj_index]],
                    "channel_gains": [round(float(v), 9) for v in spatial["gains"][row_position, obj_index]],
                })
            focus_id = int(spatial["focus_index"][row_position])
            annotation = {
                "frame": frame_index,
                "time_s": round(frame_index / cfg.fps, 6),
                "head_yaw_deg": round(float(sample.head[frame_index, 0]), 6),
                "head_pitch_deg": round(float(sample.head[frame_index, 1]), 6),
                "subtitle_rect": [int(v) for v in sample.subtitle[frame_index]],
                "sources": source_records,
                "main_pan": (
                    {
                        "object_id": objects[focus_id]["object_id"],
                        "label": objects[focus_id]["label"],
                        "azimuth_deg": round(float(spatial["main_az"][row_position]), 6),
                        "energy_share": round(float(spatial["main_share"][row_position]), 6),
                    }
                    if focus_id >= 0 else None
                ),
                "overlaps": [
                    {
                        "object_id": row["object_id"],
                        "intersection_rect": row["intersection_rect"],
                        "overlap_area_px": row["overlap_area_px"],
                        "overlap_ratio_gesture": row["overlap_ratio_gesture"],
                        "occluded": row["occluded"],
                    }
                    for row in rows_by_frame.get(frame_index, [])
                    if row["overlap_area_px"] > 0
                ],
            }
            handle.write(json.dumps(annotation, ensure_ascii=False, sort_keys=True) + "\n")

            annotated = annotate_frame(
                sample.frames[frame_index], frame_index, sample, boxes, objects,
                spatial, rows_by_frame, cfg,
            )
            write_ppm(annotated_dir / f"frame_{frame_index:04d}.ppm", annotated)

    contact_path = _write_contact_sheet(
        sample, boxes, objects, spatial, rows_by_frame, cfg, diag_dir / "contact_sheet.ppm"
    )
    return {
        "annotations_jsonl": str(jsonl_path),
        "annotated_frame_dir": str(annotated_dir),
        "annotated_frame_count": cfg.n_frames,
        "contact_sheet": str(contact_path),
        "legend": {
            "gesture_box_colors": {
                obj["object_id"]: "#%02X%02X%02X" % OBJECT_COLORS[i % len(OBJECT_COLORS)]
                for i, obj in enumerate(objects)
            },
            "subtitle_rect_color": "#%02X%02X%02X" % SUBTITLE_COLOR,
            "overlap_fill_color": "#%02X%02X%02X" % OVERLAP_COLOR,
            "main_pan_marker_color": "#FFFFFF",
            "ruler": "顶部黑条为方位标尺，x 映射 -180°..180°；彩色小方块为各声源头部方位，白色竖线为主声像。",
        },
    }


def _round_or_none(value: float) -> float | None:
    if np.isnan(value):
        return None
    return round(float(value), 6)


def _write_contact_sheet(sample, boxes, objects, spatial, rows_by_frame, cfg,
                          path: Path, every: int = 10, columns: int = 5) -> Path:
    selected = list(range(0, cfg.n_frames, every))
    rows = (len(selected) + columns - 1) // columns
    gap = 2
    sheet_width = columns * cfg.width + (columns + 1) * gap
    sheet_height = rows * cfg.height + (rows + 1) * gap
    sheet = np.full((sheet_height, sheet_width, 3), 32, dtype=np.uint8)
    for index, frame_index in enumerate(selected):
        annotated = annotate_frame(
            sample.frames[frame_index], frame_index, sample, boxes, objects,
            spatial, rows_by_frame, cfg,
        )
        col = index % columns
        row = index // columns
        x0 = gap + col * (cfg.width + gap)
        y0 = gap + row * (cfg.height + gap)
        sheet[y0:y0 + cfg.height, x0:x0 + cfg.width] = annotated
    write_ppm(path, sheet)
    return path
