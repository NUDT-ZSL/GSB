"""Cue-onset and visual gesture-marker detection."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .utils import read_ppm


def _envelope(audio: np.ndarray, window: int) -> np.ndarray:
    values = np.abs(audio)
    kernel = np.ones(window, dtype=np.float64) / window
    return np.convolve(values, kernel, mode="same")


def detect_cue_onset(
    audio: np.ndarray,
    sample_rate: int,
    near_time_s: float,
    *,
    search_radius_s: float = 0.34,
) -> dict[str, Any]:
    """Find the start of the spoken-cue tone in an aligned audio track."""

    center = int(round(near_time_s * sample_rate))
    radius = int(search_radius_s * sample_rate)
    start = max(0, center - radius)
    end = min(audio.size, center + radius)
    if end <= start:
        return {
            "found": False,
            "time_s": float(near_time_s),
            "sample": int(center),
            "method": "fallback_missing_audio",
        }
    window = max(1, int(0.005 * sample_rate))
    envelope = _envelope(audio[start:end], window)
    local_max = float(np.max(envelope))
    threshold = max(0.004, 0.025 * local_max)
    crossings = np.flatnonzero(envelope > threshold)
    if crossings.size == 0:
        return {
            "found": False,
            "time_s": float(near_time_s),
            "sample": int(center),
            "method": "fallback_no_onset_crossing",
        }
    onset = start + int(crossings[0]) - window // 2
    return {
        "found": True,
        "time_s": float(onset / sample_rate),
        "sample": int(onset),
        "method": "aligned_energy_onset",
        "threshold": float(threshold),
    }


def _gesture_score(image: np.ndarray) -> int:
    region = image[34:50, 62:82]
    red = region[..., 0]
    green = region[..., 1]
    blue = region[..., 2]
    yellow = (red > 235) & (green > 190) & (blue < 160)
    return int(np.count_nonzero(yellow))


def detect_gesture_frame(
    data_root: Path,
    timecode_descriptor: dict[str, Any],
    camera_model: dict[str, float],
    near_local_time_s: float,
    *,
    search_radius_s: float = 0.34,
) -> dict[str, Any]:
    """Decode the first frame where the hand marker is unambiguously visible."""

    frames = timecode_descriptor["frames"]
    center_local = near_local_time_s
    candidates = [
        frame
        for frame in frames
        if abs(frame["local_time_s"] - center_local) <= search_radius_s
    ]
    candidates.sort(key=lambda frame: frame["local_time_s"])
    for frame in candidates:
        image = read_ppm(data_root / frame["path"])
        score = _gesture_score(image)
        if score >= 40:
            local_time = frame["local_time_s"]
            unified_time = camera_model["offset_s"] + camera_model["rate"] * local_time
            return {
                "found": True,
                "source_frame": int(frame["index"]),
                "source_local_time_s": float(local_time),
                "unified_tick": int(round(unified_time * 48000)),
                "time_s": float(unified_time),
                "marker_pixels": score,
                "method": "embedded_frame_visual_marker",
            }
    nearest = min(
        candidates,
        key=lambda frame: abs(frame["local_time_s"] - center_local),
        default=None,
    )
    if nearest is None:
        return {
            "found": False,
            "source_frame": None,
            "source_local_time_s": None,
            "unified_tick": None,
            "time_s": None,
            "marker_pixels": 0,
            "method": "fallback_no_frame",
        }
    local_time = nearest["local_time_s"]
    unified_time = camera_model["offset_s"] + camera_model["rate"] * local_time
    return {
        "found": False,
        "source_frame": int(nearest["index"]),
        "source_local_time_s": float(local_time),
        "unified_tick": int(round(unified_time * 48000)),
        "time_s": float(unified_time),
        "marker_pixels": 0,
        "method": "fallback_nearest_frame",
    }
