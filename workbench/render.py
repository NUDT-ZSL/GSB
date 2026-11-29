from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .bitmap_font import draw_text, fit_text_scale, text_height, text_width
from .config import (
    TIME_EPS,
    caption_interval,
    config_hash,
    find_segment_at,
    get_segment,
    interval_frames,
    keyword_interval,
    window_interval,
)
from .io_utils import (
    atomic_save_npz,
    contiguous_ranges,
    ensure_dir,
    load_npz,
    save_json,
    save_npy,
    sha256_file,
)


def resize_bilinear(source: np.ndarray, out_height: int, out_width: int) -> np.ndarray:
    array = np.asarray(source)
    if array.shape[0] == out_height and array.shape[1] == out_width:
        return array.copy()
    in_height, in_width = array.shape[:2]
    y = (np.arange(out_height, dtype=np.float32) + 0.5) * in_height / out_height - 0.5
    x = (np.arange(out_width, dtype=np.float32) + 0.5) * in_width / out_width - 0.5
    y = np.clip(y, 0.0, in_height - 1.0)
    x = np.clip(x, 0.0, in_width - 1.0)
    y0 = np.floor(y).astype(np.int32)
    x0 = np.floor(x).astype(np.int32)
    y1 = np.minimum(y0 + 1, in_height - 1)
    x1 = np.minimum(x0 + 1, in_width - 1)
    wy = (y - y0).astype(np.float32)[:, None]
    wx = (x - x0).astype(np.float32)[None, :]

    def gather(yy: np.ndarray, xx: np.ndarray) -> np.ndarray:
        if array.ndim == 3:
            return array[yy][:, xx, :].astype(np.float32)
        return array[yy][:, xx].astype(np.float32)

    top_left = gather(y0, x0)
    top_right = gather(y0, x1)
    bottom_left = gather(y1, x0)
    bottom_right = gather(y1, x1)
    if array.ndim == 3:
        wy = wy[..., None]
        wx = wx[..., None]
    top = top_left * (1.0 - wx) + top_right * wx
    bottom = bottom_left * (1.0 - wx) + bottom_right * wx
    return top * (1.0 - wy) + bottom * wy


def window_geometry(
    config: dict[str, Any],
    segment: dict[str, Any],
) -> dict[str, Any]:
    frame_width = int(config["width"])
    frame_height = int(config["height"])
    source_size = int(config["sign_size"])
    requested_width = max(1, int(round(source_size * float(segment["window"]["scale"]))))
    requested_height = requested_width
    requested_x = int(round(float(segment["window"]["x"])))
    requested_y = int(round(float(segment["window"]["y"])))
    actual_width = min(requested_width, frame_width)
    actual_height = min(requested_height, frame_height)
    actual_x = int(np.clip(requested_x, 0, frame_width - actual_width))
    actual_y = int(np.clip(requested_y, 0, frame_height - actual_height))
    window_start, window_end = window_interval(segment)
    geometry = {
        "segment_id": int(segment["id"]),
        "requested_bounds": [
            requested_x,
            requested_y,
            requested_width,
            requested_height,
        ],
        "bounds": [actual_x, actual_y, actual_width, actual_height],
        "requested_scale": float(segment["window"]["scale"]),
        "effective_scale_x": actual_width / source_size,
        "effective_scale_y": actual_height / source_size,
        "clamped_x": actual_x != requested_x,
        "clamped_y": actual_y != requested_y,
        "clamped_size": [actual_width != requested_width, actual_height != requested_height],
        "position_deviation_px": float(
            math.hypot(actual_x - requested_x, actual_y - requested_y)
        ),
        "size_deviation_px": float(
            math.hypot(
                actual_width - requested_width,
                actual_height - requested_height,
            )
        ),
        "window_time": [window_start, window_end],
        "within_frame": (
            actual_x >= 0
            and actual_y >= 0
            and actual_x + actual_width <= frame_width
            and actual_y + actual_height <= frame_height
        ),
    }
    return geometry


def active_segment_at(config: dict[str, Any], timestamp: float) -> dict[str, Any] | None:
    return find_segment_at(config, timestamp)


def _active_window(
    config: dict[str, Any], segment: dict[str, Any] | None, timestamp: float
) -> bool:
    if segment is None:
        return False
    start, end = window_interval(segment)
    return start <= timestamp < end - TIME_EPS


def _active_keywords(config: dict[str, Any], timestamp: float) -> list[dict[str, Any]]:
    active = []
    for keyword in config["keywords"]:
        start, end = keyword_interval(keyword)
        if start <= timestamp < end - TIME_EPS:
            active.append(keyword)
    return active


def _active_captions(config: dict[str, Any], timestamp: float) -> list[dict[str, Any]]:
    active = []
    for caption in config["captions"]:
        segment = get_segment(config, int(caption["segment_id"]))
        start, end = caption_interval(caption, segment)
        if start <= timestamp < end - TIME_EPS:
            active.append({**caption, "interval": [start, end]})
    return active


def plan_frame(
    config: dict[str, Any],
    timestamps: np.ndarray,
    frame_index: int,
) -> dict[str, Any]:
    timestamp = float(timestamps[frame_index])
    segment = active_segment_at(config, timestamp)
    window_active = _active_window(config, segment, timestamp)
    geometry = (
        window_geometry(config, segment)
        if segment is not None and window_active
        else None
    )
    return {
        "frame": int(frame_index),
        "timestamp": timestamp,
        "segment_id": None if segment is None else int(segment["id"]),
        "window_active": bool(window_active),
        "window_geometry": geometry,
        "highlight_keyword_ids": [
            str(item["id"]) for item in _active_keywords(config, timestamp)
        ],
        "caption_ids": [
            str(item["id"]) for item in _active_captions(config, timestamp)
        ],
    }


def plan_sequence(config: dict[str, Any], timestamps: np.ndarray) -> list[dict[str, Any]]:
    return [plan_frame(config, timestamps, index) for index in range(len(timestamps))]


def _draw_highlight(canvas: np.ndarray, keyword: dict[str, Any]) -> None:
    height, width = canvas.shape[:2]
    x, y, rect_width, rect_height = [int(value) for value in keyword["rect"]]
    x0 = max(0, x)
    y0 = max(0, y)
    x1 = min(width, x + rect_width)
    y1 = min(height, y + rect_height)
    if x1 <= x0 or y1 <= y0:
        return
    color = np.array([255.0, 215.0, 42.0], dtype=np.float32)
    original = canvas[y0:y1, x0:x1].astype(np.float32)
    canvas[y0:y1, x0:x1] = np.clip(
        np.rint(original * 0.58 + color * 0.42), 0, 255
    ).astype(np.uint8)
    border_color = np.array([224, 126, 18], dtype=np.uint8)
    canvas[y0 : min(y0 + 2, y1), x0:x1] = border_color
    canvas[max(y0, y1 - 2) : y1, x0:x1] = border_color
    canvas[y0:y1, x0 : min(x0 + 2, x1)] = border_color
    canvas[y0:y1, max(x0, x1 - 2) : x1] = border_color


def build_highlight_overlay(
    config: dict[str, Any],
    timestamps: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Build the reusable RGBA highlight layer independently from the hand window."""
    frame_count = len(timestamps)
    height = int(config["height"])
    width = int(config["width"])
    rgba = np.zeros((frame_count, height, width, 4), dtype=np.uint8)
    mask = np.zeros((frame_count, height, width), dtype=bool)
    fill_rgb = np.array([255, 215, 42, 107], dtype=np.uint8)
    border_rgba = np.array([224, 126, 18, 255], dtype=np.uint8)
    for frame_index, timestamp in enumerate(timestamps):
        for keyword in _active_keywords(config, float(timestamp)):
            x, y, rect_width, rect_height = [int(value) for value in keyword["rect"]]
            x0 = max(0, x)
            y0 = max(0, y)
            x1 = min(width, x + rect_width)
            y1 = min(height, y + rect_height)
            if x1 <= x0 or y1 <= y0:
                continue
            rgba[frame_index, y0:y1, x0:x1] = fill_rgb
            mask[frame_index, y0:y1, x0:x1] = True
            border_y = [
                (y0, min(y0 + 2, y1)),
                (max(y0, y1 - 2), y1),
            ]
            border_x = [
                (x0, min(x0 + 2, x1)),
                (max(x0, x1 - 2), x1),
            ]
            for top, bottom in border_y:
                if bottom > top:
                    rgba[frame_index, top:bottom, x0:x1] = border_rgba
            for left, right in border_x:
                if right > left:
                    rgba[frame_index, y0:y1, left:right] = border_rgba
    return rgba, mask


def _draw_caption(canvas: np.ndarray, captions: list[dict[str, Any]]) -> None:
    if not captions:
        return
    height, width = canvas.shape[:2]
    text = " / ".join(str(caption["text"]) for caption in captions)
    bar_top = max(0, height - 27)
    bar_bottom = min(height, height - 3)
    original = canvas[bar_top:bar_bottom].astype(np.float32)
    canvas[bar_top:bar_bottom] = np.clip(
        np.rint(original * 0.20 + np.array([5.0, 8.0, 12.0]) * 0.80),
        0,
        255,
    ).astype(np.uint8)
    scale = fit_text_scale(text, max(8, width - 16), preferred=2, minimum=1)
    while scale > 1 and text_width(text, scale) > width - 16:
        scale -= 1
    x = max(4, (width - text_width(text, scale)) // 2)
    y = bar_top + max(2, ((bar_bottom - bar_top) - text_height(scale)) // 2)
    draw_text(
        canvas,
        text,
        x,
        y,
        (242, 244, 235),
        scale=scale,
        spacing=1,
        shadow=(0, 0, 0),
    )


def render_frame(
    config: dict[str, Any],
    main_frame: np.ndarray,
    alpha: np.ndarray,
    foreground: np.ndarray,
    frame_index: int,
    timestamps: np.ndarray,
) -> tuple[np.ndarray, dict[str, Any]]:
    canvas = np.asarray(main_frame, dtype=np.uint8).copy()
    timestamp = float(timestamps[frame_index])
    decision = plan_frame(config, timestamps, frame_index)
    window_crop = None

    for keyword in _active_keywords(config, timestamp):
        _draw_highlight(canvas, keyword)

    if decision["window_active"] and decision["window_geometry"] is not None:
        geometry = decision["window_geometry"]
        x, y, target_width, target_height = [int(value) for value in geometry["bounds"]]
        source_index = int(frame_index)
        frame_alpha = resize_bilinear(alpha[source_index], target_height, target_width)
        frame_foreground = resize_bilinear(
            foreground[source_index], target_height, target_width
        )
        target = canvas[y : y + target_height, x : x + target_width].astype(np.float32)
        alpha_channel = frame_alpha[..., None]
        composited = frame_foreground * alpha_channel + target * (1.0 - alpha_channel)
        canvas[y : y + target_height, x : x + target_width] = np.clip(
            np.rint(composited), 0, 255
        ).astype(np.uint8)
        window_crop = canvas[y : y + target_height, x : x + target_width].copy()

    _draw_caption(canvas, _active_captions(config, timestamp))
    decision["window_crop"] = window_crop
    decision["window_source_frame"] = int(frame_index) if window_crop is not None else None
    return canvas, decision


def render_sequence(
    config: dict[str, Any],
    main_frames: np.ndarray,
    alpha: np.ndarray,
    foreground: np.ndarray,
    timestamps: np.ndarray,
    frame_indices: Iterable[int] | None = None,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    indices = (
        list(range(len(timestamps)))
        if frame_indices is None
        else sorted(int(index) for index in frame_indices)
    )
    frames = np.empty((len(indices),) + main_frames.shape[1:], dtype=np.uint8)
    decisions: list[dict[str, Any]] = []
    for output_index, frame_index in enumerate(indices):
        frame, decision = render_frame(
            config,
            main_frames[frame_index],
            alpha,
            foreground,
            frame_index,
            timestamps,
        )
        frames[output_index] = frame
        decisions.append(decision)
    return frames, decisions


def build_geometry_report(
    config: dict[str, Any],
    timestamps: np.ndarray,
    decisions: list[dict[str, Any]],
    version: str,
) -> dict[str, Any]:
    segments_report = []
    for segment in config["segments"]:
        indices = interval_frames(timestamps, float(segment["start"]), float(segment["end"]))
        decision_by_frame = {int(item["frame"]): item for item in decisions}
        active_frames = []
        for frame_index in indices:
            decision = decision_by_frame.get(frame_index)
            if decision is None:
                decision = plan_frame(config, timestamps, frame_index)
            if decision["window_active"] and decision["window_geometry"] is not None:
                active_frames.append(
                    {
                        "frame": frame_index,
                        "timestamp": decision["timestamp"],
                        **decision["window_geometry"],
                        "source_sign_frame": frame_index,
                    }
                )
        deviations = [item["position_deviation_px"] for item in active_frames]
        segments_report.append(
            {
                "segment_id": int(segment["id"]),
                "interval": [float(segment["start"]), float(segment["end"])],
                "frame_range": [indices[0], indices[-1]] if indices else None,
                "window_interval": list(window_interval(segment)),
                "window_active_frame_count": len(active_frames),
                "max_position_deviation_px": max(deviations) if deviations else 0.0,
                "mean_position_deviation_px": float(np.mean(deviations)) if deviations else 0.0,
                "frames": active_frames,
            }
        )
    return {
        "version": version,
        "frame_size": [int(config["width"]), int(config["height"])],
        "segment_frame_policy": "[start, end) on frame timestamps",
        "segments": segments_report,
    }


def save_full_frames(path: str | Path, frames: np.ndarray) -> None:
    atomic_save_npz(path, frames=frames)


def load_full_frames(path: str | Path) -> np.ndarray:
    archive = load_npz(path)
    return archive["frames"]


def save_version_snapshot(
    version_dir: str | Path,
    version: str,
    frames: np.ndarray,
    decisions: list[dict[str, Any]],
    config: dict[str, Any],
    timestamps: np.ndarray,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    target = ensure_dir(version_dir)
    geometry = build_geometry_report(config, timestamps, decisions, version)
    save_full_frames(target / "full_frames.npz", frames)
    save_json(target / "geometry.json", geometry)
    save_json(target / "config.json", config)

    segment_dir = ensure_dir(target / "segments")
    segment_info = []
    for segment in config["segments"]:
        segment_id = int(segment["id"])
        indices = interval_frames(timestamps, float(segment["start"]), float(segment["end"]))
        frame_array = frames[indices] if indices else np.empty((0,) + frames.shape[1:], dtype=np.uint8)
        window_frames = []
        window_crops = []
        window_bounds = []
        for frame_index in indices:
            decision = plan_frame(config, timestamps, frame_index)
            if decision["window_active"] and decision["window_geometry"] is not None:
                x, y, width, height = decision["window_geometry"]["bounds"]
                window_frames.append(frame_index)
                window_bounds.append([x, y, width, height])
                window_crops.append(frames[frame_index, y : y + height, x : x + width])
        if window_crops:
            crop_array = np.stack(window_crops, axis=0).astype(np.uint8)
        else:
            crop_array = np.empty((0, 0, 0, 3), dtype=np.uint8)
        npz_path = segment_dir / f"segment_{segment_id}.npz"
        atomic_save_npz(
            npz_path,
            frames=frame_array,
            frame_indices=np.asarray(indices, dtype=np.int32),
            window_crops=crop_array,
            window_frame_indices=np.asarray(window_frames, dtype=np.int32),
            window_bounds=np.asarray(window_bounds, dtype=np.int32),
        )
        segment_info.append(
            {
                "segment_id": segment_id,
                "frame_range": [indices[0], indices[-1]] if indices else None,
                "frame_count": len(indices),
                "window_frame_count": len(window_frames),
                "snapshot_file": str(npz_path.relative_to(target)),
                "snapshot_sha256": sha256_file(npz_path),
            }
        )
    full_info = {
        "file": "full_frames.npz",
        "sha256": sha256_file(target / "full_frames.npz"),
        "shape": list(frames.shape),
        "dtype": str(frames.dtype),
    }
    final_metadata = {
        "version": version,
        "config_hash": config_hash(config),
        "frame_size": [int(config["width"]), int(config["height"])],
        "frame_count": len(timestamps),
        "full_frames": full_info,
        "segments": segment_info,
        **metadata,
    }
    save_json(target / "metadata.json", final_metadata)
    return final_metadata


def decision_window_crop(frames: np.ndarray, decision: dict[str, Any]) -> np.ndarray | None:
    geometry = decision.get("window_geometry")
    if not decision.get("window_active") or geometry is None:
        return None
    x, y, width, height = [int(value) for value in geometry["bounds"]]
    return frames[int(decision["frame"]), y : y + height, x : x + width]
