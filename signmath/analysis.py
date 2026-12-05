"""声场能量水平方位分箱、手势焦点切换声像跳变与逐时刻主声像摘要。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config


def write_csv(path: Path | str, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def azimuth_bin_distribution(spatial: dict[str, Any], cfg: Config) -> dict[str, Any]:
    """把全部活跃声源能量按头部相对方位分箱（24 箱，每箱 15°）。"""
    edges = np.linspace(-180.0, 180.0, cfg.bin_count + 1)
    energy_sum = np.zeros(cfg.bin_count, dtype=np.float64)
    hit_count = np.zeros(cfg.bin_count, dtype=np.int64)

    az = spatial["head_az"]
    energy = spatial["energy"]
    valid = ~np.isnan(az) & (energy > 1e-15)
    for row, obj_index in np.argwhere(valid):
        angle = float(az[row, obj_index])
        bin_index = int(np.floor((angle + 180.0) / 360.0 * cfg.bin_count))
        bin_index = min(cfg.bin_count - 1, max(0, bin_index))
        energy_sum[bin_index] += float(energy[row, obj_index])
        hit_count[bin_index] += 1

    total = float(energy_sum.sum())
    rows = []
    for index in range(cfg.bin_count):
        left, right = float(edges[index]), float(edges[index + 1])
        rows.append({
            "bin_index": index,
            "az_left_deg": round(left, 3),
            "az_right_deg": round(right, 3),
            "az_center_deg": round((left + right) / 2.0, 3),
            "energy": round(energy_sum[index], 9),
            "energy_share": round(energy_sum[index] / total, 9) if total > 0 else 0.0,
            "source_frame_hits": int(hit_count[index]),
        })
    return {
        "bin_count": cfg.bin_count,
        "range_deg": [-180.0, 180.0],
        "bin_width_deg": 360.0 / cfg.bin_count,
        "total_energy": total,
        "rows": rows,
    }


def _circular_delta_deg(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def detect_focus_jumps(sample, objects: list[dict[str, Any]], spatial: dict[str, Any],
                       cfg: Config) -> list[dict[str, Any]]:
    """识别手势焦点运行段之间的声像跳变时刻。

    焦点 = 每帧能量最大的声源对象；连续同一焦点构成一个运行段（词段之间的
    静音间隙被合并/跳过），相邻运行段切换即焦点切换时刻。
    """
    focus = spatial["focus_index"]
    head_az = spatial["head_az"]
    frame_indices = spatial["frame_indices"]

    runs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for row, focus_id in enumerate(focus):
        frame_index = int(frame_indices[row])
        if focus_id < 0:
            if current is not None:
                runs.append(current)
                current = None
            continue
        focus_id = int(focus_id)
        if current is not None and current["object_index"] == focus_id:
            current["end_row"] = row
            current["end_frame"] = frame_index
        else:
            if current is not None:
                runs.append(current)
            current = {
                "object_index": focus_id,
                "object_id": objects[focus_id]["object_id"],
                "label": objects[focus_id]["label"],
                "start_row": row,
                "end_row": row,
                "start_frame": frame_index,
                "end_frame": frame_index,
            }
    if current is not None:
        runs.append(current)

    jumps: list[dict[str, Any]] = []
    for previous, following in zip(runs[:-1], runs[1:]):
        prev_obj = previous["object_index"]
        next_obj = following["object_index"]
        az_from = float(head_az[previous["end_row"], prev_obj])
        az_to = float(head_az[following["start_row"], next_obj])
        delta = _circular_delta_deg(az_from, az_to)
        jump_frame = following["start_frame"]
        jumps.append({
            "jump_index": len(jumps),
            "frame": jump_frame,
            "time_s": round(jump_frame / cfg.fps, 6),
            "from_object_id": previous["object_id"],
            "from_label": previous["label"],
            "to_object_id": following["object_id"],
            "to_label": following["label"],
            "az_from_deg": round(az_from, 6),
            "az_to_deg": round(az_to, 6),
            "azimuth_delta_deg": round(delta, 6),
            "is_pan_jump": bool(delta >= cfg.jump_delta_deg),
            "threshold_deg": cfg.jump_delta_deg,
        })
    return jumps


def pan_summary_rows(sample, objects: list[dict[str, Any]], spatial: dict[str, Any]) -> list[dict[str, Any]]:
    """逐帧主声像方位与能量占比摘要行。"""
    rows: list[dict[str, Any]] = []
    for row, frame_index in enumerate(spatial["frame_indices"]):
        focus_id = int(spatial["focus_index"][row])
        has_focus = focus_id >= 0
        rows.append({
            "frame": int(frame_index),
            "time_s": round(float(frame_index) / sample.cfg.fps, 6),
            "head_yaw_deg": round(float(sample.head[int(frame_index), 0]), 6),
            "head_pitch_deg": round(float(sample.head[int(frame_index), 1]), 6),
            "focus_object_id": objects[focus_id]["object_id"] if has_focus else "",
            "focus_label": objects[focus_id]["label"] if has_focus else "",
            "main_azimuth_deg": round(float(spatial["main_az"][row]), 6) if has_focus else "",
            "centroid_azimuth_deg": (
                round(float(spatial["centroid_az"][row]), 6)
                if not np.isnan(spatial["centroid_az"][row]) else ""
            ),
            "main_energy": round(float(spatial["energy"][row, focus_id]), 9) if has_focus else 0.0,
            "total_energy": round(float(spatial["total_energy"][row]), 9),
            "main_energy_share": round(float(spatial["main_share"][row]), 6),
            "gain_FL": round(float(spatial["channel_curve"][row, 0]), 9),
            "gain_FR": round(float(spatial["channel_curve"][row, 1]), 9),
            "gain_RL": round(float(spatial["channel_curve"][row, 2]), 9),
            "gain_RR": round(float(spatial["channel_curve"][row, 3]), 9),
        })
    return rows


def active_source_rows(sample, objects: list[dict[str, Any]], boxes: np.ndarray,
                       spatial: dict[str, Any]) -> list[dict[str, Any]]:
    """逐时刻 × 逐声源对象的完整清单（含区域框、角度、权重与四声道增益）。"""
    rows: list[dict[str, Any]] = []
    channel_names = spatial["channel_names"]
    for row, frame_index in enumerate(spatial["frame_indices"]):
        for obj_index, obj in enumerate(objects):
            box = boxes[obj_index, int(frame_index)]
            box_valid = int(box[0]) >= 0
            gains = spatial["gains"][row, obj_index]
            pan = spatial["pan"][row, obj_index]
            row_data: dict[str, Any] = {
                "frame": int(frame_index),
                "time_s": round(float(frame_index) / sample.cfg.fps, 6),
                "object_id": obj["object_id"],
                "segment_id": obj["segment_id"],
                "label": obj["label"],
                "box_valid": bool(box_valid),
                "box_x": int(box[0]) if box_valid else "",
                "box_y": int(box[1]) if box_valid else "",
                "box_w": int(box[2]) if box_valid else "",
                "box_h": int(box[3]) if box_valid else "",
                "center_x": round(float(box[0] + box[2] / 2.0), 3) if box_valid else "",
                "center_y": round(float(box[1] + box[3] / 2.0), 3) if box_valid else "",
                "head_yaw_deg": round(float(sample.head[int(frame_index), 0]), 6),
                "head_pitch_deg": round(float(sample.head[int(frame_index), 1]), 6),
                "weight": round(float(spatial["weights"][row, obj_index]), 6),
                "distance_m": round(float(spatial["distance_m"][row, obj_index]), 6),
                "attenuation": round(float(spatial["attenuation"][row, obj_index]), 6),
                "world_azimuth_deg": (
                    round(float(spatial["world_az"][row, obj_index]), 6)
                    if not np.isnan(spatial["world_az"][row, obj_index]) else ""
                ),
                "world_elevation_deg": (
                    round(float(spatial["world_el"][row, obj_index]), 6)
                    if not np.isnan(spatial["world_el"][row, obj_index]) else ""
                ),
                "head_azimuth_deg": (
                    round(float(spatial["head_az"][row, obj_index]), 6)
                    if not np.isnan(spatial["head_az"][row, obj_index]) else ""
                ),
                "head_elevation_deg": (
                    round(float(spatial["head_el"][row, obj_index]), 6)
                    if not np.isnan(spatial["head_el"][row, obj_index]) else ""
                ),
            }
            for channel_index, name in enumerate(channel_names):
                row_data[f"pan_{name}"] = round(float(pan[channel_index]), 9)
                row_data[f"gain_{name}"] = round(float(gains[channel_index]), 9)
            rows.append(row_data)
    return rows


def write_json(path: Path | str, payload: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True, ensure_ascii=False)
        handle.write("\n")
