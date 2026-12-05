"""Embedded timecode reading and unified integer frame timeline construction."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .constants import CAMERAS, FPS, SAMPLE_RATE
from .utils import read_ppm_timecode, relative_path


def read_embedded_timecodes(
    manifest: dict[str, Any], data_root: Path
) -> dict[str, dict[str, Any]]:
    """Decode every PPM's embedded timecode rather than trusting sidecars."""

    result: dict[str, dict[str, Any]] = {}
    for camera_index, camera in enumerate(CAMERAS):
        descriptor = manifest["cameras"][camera]
        with (data_root / descriptor["frames_manifest_path"]).open(
            "r", encoding="utf-8"
        ) as handle:
            frames_document = json.load(handle)
        frames = []
        for record in frames_document["frames"]:
            path = data_root / record["path"]
            frame_number = read_ppm_timecode(path, camera_index)
            frames.append(
                {
                    "index": frame_number,
                    "local_time_s": frame_number / FPS,
                    "path": relative_path(data_root, path),
                }
            )
        if not frames:
            raise ValueError(f"Camera {camera} has no frames")
        result[camera] = {
            "fps": FPS,
            "frame_count": len(frames),
            "frames": frames,
            "local_times_s": np.array(
                [frame["local_time_s"] for frame in frames], dtype=np.float64
            ),
        }
    return result


def _nearest_frame(
    local_times: np.ndarray, desired_local_time: float
) -> tuple[int | None, float | None]:
    if local_times.size == 0:
        return None, None
    insertion = int(np.searchsorted(local_times, desired_local_time))
    candidates = []
    if insertion > 0:
        candidates.append(insertion - 1)
    if insertion < local_times.size:
        candidates.append(insertion)
    if not candidates:
        return None, None
    best = min(candidates, key=lambda index: abs(local_times[index] - desired_local_time))
    return best, float(local_times[best])


def build_unified_frame_plans(
    timecodes: dict[str, dict[str, Any]],
    camera_models: dict[str, dict[str, float]],
    duration_s: float,
) -> dict[str, Any]:
    """Map each camera's decoded frames onto a 30 fps integer-tick timeline."""

    target_frame_count = int(round(duration_s * FPS))
    plans: list[dict[str, Any]] = []
    ordered_by_camera: dict[str, list[dict[str, Any]]] = {}

    for camera, descriptor in timecodes.items():
        local_times = descriptor["local_times_s"]
        model = camera_models[camera]
        mapped_ticks = np.rint(
            (model["offset_s"] + model["rate"] * local_times) * SAMPLE_RATE
        ).astype(np.int64)
        order = np.argsort(mapped_ticks, kind="stable")
        ordered_by_camera[camera] = [
            {
                "source_frame": int(local_times_index),
                "source_local_time_s": float(local_times[local_times_index]),
                "unified_tick": int(mapped_ticks[local_times_index]),
            }
            for local_times_index in order
        ]

    tolerance_s = 0.75 / FPS
    for frame_index in range(target_frame_count):
        global_time = frame_index / FPS
        tick = frame_index * (SAMPLE_RATE // FPS)
        sources: dict[str, Any] = {}
        for camera, descriptor in timecodes.items():
            model = camera_models[camera]
            desired_local = (global_time - model["offset_s"]) / model["rate"]
            nearest, nearest_local = _nearest_frame(
                descriptor["local_times_s"], desired_local
            )
            if nearest is None or nearest_local is None:
                sources[camera] = None
                continue
            mapped_global = model["offset_s"] + model["rate"] * nearest_local
            if abs(mapped_global - global_time) > tolerance_s:
                sources[camera] = None
                continue
            frame = descriptor["frames"][nearest]
            sources[camera] = {
                "local_frame": int(frame["index"]),
                "local_timecode_s": float(nearest_local),
                "remapped_tick": int(
                    round(
                        (model["offset_s"] + model["rate"] * nearest_local)
                        * SAMPLE_RATE
                    )
                ),
                "remapped_time_s": float(mapped_global),
                "path": frame["path"],
                "time_delta_ms": float((mapped_global - global_time) * 1e3),
            }
        plans.append(
            {
                "unified_frame": frame_index,
                "unified_tick": tick,
                "unified_time_s": global_time,
                "sources": sources,
            }
        )

    return {
        "fps": FPS,
        "sample_rate": SAMPLE_RATE,
        "tick_duration_s": 1.0 / SAMPLE_RATE,
        "target_frame_count": target_frame_count,
        "tolerance_s": tolerance_s,
        "frames": plans,
        "ordered_by_camera": ordered_by_camera,
    }
