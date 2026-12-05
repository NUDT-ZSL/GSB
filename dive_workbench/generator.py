"""Deterministic synthetic dive-training media generator.

The generator writes actual PPM frame sequences with an embedded 24-bit
timecode, mono 16-bit PCM clap tracks, per-frame occlusion masks, annotations,
and a separate truth table.  All random choices derive from one integer seed.
"""

from __future__ import annotations

import csv
import math
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    CAMERA_LABELS,
    CAMERAS,
    DATA_SCHEMA_VERSION,
    DURATION_S,
    FPS,
    FRAME_HEIGHT,
    FRAME_WIDTH,
    SAMPLE_RATE,
)
from .utils import embed_timecode, relative_path, write_json, write_npy, write_ppm, write_wav


SEGMENT_SPECS = (
    {
        "id": "S01",
        "label": "水面准备",
        "caption": "SURFACE BRIEF",
        "main_camera": "poolside",
        "pip_camera": "wide",
        "start_s": 0.55,
        "end_s": 3.62,
    },
    {
        "id": "S02",
        "label": "下潜手势",
        "caption": "DESCENT SIGNAL",
        "main_camera": "handheld",
        "pip_camera": "poolside",
        "start_s": 3.62,
        "end_s": 7.08,
    },
    {
        "id": "S03",
        "label": "水下换气",
        "caption": "MASK CLEAR",
        "main_camera": "wide",
        "pip_camera": "handheld",
        "start_s": 7.08,
        "end_s": 10.58,
    },
    {
        "id": "S04",
        "label": "安全停留",
        "caption": "SAFETY STOP",
        "main_camera": "handheld",
        "pip_camera": "poolside",
        "start_s": 10.58,
        "end_s": 14.05,
    },
    {
        "id": "S05",
        "label": "上升结束",
        "caption": "ASCENT COMPLETE",
        "main_camera": "wide",
        "pip_camera": "handheld",
        "start_s": 14.05,
        "end_s": 17.35,
    },
)


def _camera_models(seed: int) -> dict[str, dict[str, float]]:
    rng = np.random.default_rng(seed)
    handheld_offset = float(0.058 + rng.uniform(0.0, 0.035))
    handheld_drift_ppm = float(rng.uniform(24.0, 62.0))
    wide_offset = float(0.091 + rng.uniform(0.0, 0.035))
    wide_drift_ppm = float(-rng.uniform(12.0, 48.0))
    return {
        "poolside": {"offset_s": 0.0, "rate": 1.0, "drift_ppm": 0.0},
        "handheld": {
            "offset_s": handheld_offset,
            "rate": 1.0 + handheld_drift_ppm * 1e-6,
            "drift_ppm": handheld_drift_ppm,
        },
        "wide": {
            "offset_s": wide_offset,
            "rate": 1.0 + wide_drift_ppm * 1e-6,
            "drift_ppm": wide_drift_ppm,
        },
    }


def _event_schedule(seed: int) -> dict[str, Any]:
    rng = np.random.default_rng(seed + 101)
    boundaries = [0.55, 3.62, 7.08, 10.58, 14.05, 17.35]
    for index in range(1, len(boundaries) - 1):
        boundaries[index] += float(rng.uniform(-0.10, 0.10))

    segments: list[dict[str, Any]] = []
    for spec, start, end in zip(SEGMENT_SPECS, boundaries[:-1], boundaries[1:]):
        duration = end - start
        cue_global = start + float(rng.uniform(0.55, 0.75)) * duration
        gesture_global = cue_global + float(rng.uniform(1.0, 2.4)) / FPS
        segments.append(
            {
                **spec,
                "start_s": round(float(start), 9),
                "end_s": round(float(end), 9),
                "cue_global_s": round(cue_global, 9),
                "gesture_global_s": round(gesture_global, 9),
            }
        )

    clap_times = np.linspace(1.32, 16.92, 9)
    clap_times += rng.uniform(-0.11, 0.11, size=clap_times.shape)
    clap_times = np.sort(clap_times)
    return {
        "segments": segments,
        "clap_global_s": [round(float(value), 9) for value in clap_times],
    }


def _clap_kernel(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed + 201)
    length = int(0.045 * SAMPLE_RATE)
    time = np.arange(length) / SAMPLE_RATE
    noise = rng.normal(0.0, 1.0, length)
    tone = 0.55 * np.sin(2 * np.pi * 1550 * time + 0.3)
    envelope = np.exp(-time / 0.0075)
    kernel = (noise + tone) * envelope
    kernel[: max(1, int(0.0015 * SAMPLE_RATE))] *= np.linspace(
        0.0, 1.0, max(1, int(0.0015 * SAMPLE_RATE))
    )
    kernel /= np.max(np.abs(kernel))
    return kernel.astype(np.float64)


def _add_pulse(
    audio: np.ndarray,
    local_time_s: float,
    kernel: np.ndarray,
    amplitude: float,
    echo_delay_s: float,
) -> None:
    start = int(round(local_time_s * SAMPLE_RATE))
    if start < 0 or start >= audio.size:
        return
    end = min(audio.size, start + kernel.size)
    audio[start:end] += amplitude * kernel[: end - start]
    echo_start = int(round((local_time_s + echo_delay_s) * SAMPLE_RATE))
    if 0 <= echo_start < audio.size:
        echo_end = min(audio.size, echo_start + kernel.size)
        audio[echo_start:echo_end] += 0.34 * amplitude * kernel[: echo_end - echo_start]


def _add_cue(audio: np.ndarray, local_time_s: float) -> None:
    duration = 0.26
    start = int(round(local_time_s * SAMPLE_RATE))
    length = int(duration * SAMPLE_RATE)
    if start < 0 or start >= audio.size:
        return
    end = min(audio.size, start + length)
    time = np.arange(end - start) / SAMPLE_RATE
    envelope = np.sin(np.pi * np.minimum(time / duration, 1.0)) ** 2
    tone = np.sin(2 * np.pi * (820 + 180 * time / duration) * time)
    audio[start:end] += 0.18 * envelope * tone


def _audio_for_camera(
    camera: str,
    model: dict[str, float],
    clap_events: list[float],
    cue_events: list[float],
    kernel: np.ndarray,
    seed: int,
    camera_index: int,
) -> np.ndarray:
    local_end = (DURATION_S - model["offset_s"]) / model["rate"]
    length = int(math.ceil(local_end * SAMPLE_RATE)) + 2
    rng = np.random.default_rng(seed + 1000 + camera_index * 97)
    audio = rng.normal(0.0, 0.0018, length)
    echo_delays = {"poolside": 0.050, "handheld": 0.038, "wide": 0.061}
    for global_time in clap_events:
        local_time = (global_time - model["offset_s"]) / model["rate"]
        _add_pulse(audio, local_time, kernel, 0.86, echo_delays[camera])
    for global_time in cue_events:
        local_time = (global_time - model["offset_s"]) / model["rate"]
        _add_cue(audio, local_time)
    peak = float(np.max(np.abs(audio)))
    if peak > 0.95:
        audio *= 0.95 / peak
    return audio


def _ellipse_mask(
    mask: np.ndarray, center_x: float, center_y: float, radius_x: float, radius_y: float
) -> None:
    yy, xx = np.mgrid[0 : mask.shape[0], 0 : mask.shape[1]]
    inside = ((xx - center_x) / radius_x) ** 2 + ((yy - center_y) / radius_y) ** 2 <= 1.0
    mask[inside] = 1


def _bubble_parameters(seed: int, camera_index: int) -> list[dict[str, float]]:
    rng = np.random.default_rng(seed + 400 + camera_index * 31)
    bubbles = []
    count = 24 if camera_index != 0 else 17
    for _ in range(count):
        bubbles.append(
            {
                "x": float(rng.uniform(5, FRAME_WIDTH - 5)),
                "y": float(rng.uniform(27, FRAME_HEIGHT - 4)),
                "rx": float(rng.uniform(2.0, 6.5)),
                "ry": float(rng.uniform(1.5, 5.0)),
                "phase": float(rng.uniform(0, 2 * np.pi)),
                "speed": float(rng.uniform(0.10, 0.30)),
                "wobble": float(rng.uniform(2.0, 6.0)),
            }
        )
    return bubbles


def _base_scene(camera: str, local_time_s: float) -> np.ndarray:
    yy, xx = np.mgrid[0:FRAME_HEIGHT, 0:FRAME_WIDTH]
    image = np.zeros((FRAME_HEIGHT, FRAME_WIDTH, 3), dtype=np.float32)
    phase = (local_time_s * 0.8) % 1.0

    if camera == "poolside":
        image[..., 0] = 104 + 14 * (yy / FRAME_HEIGHT)
        image[..., 1] = 119 + 12 * (yy / FRAME_HEIGHT)
        image[..., 2] = 126 + 10 * (yy / FRAME_HEIGHT)
        water = yy >= 31
        image[water, 0] = 25 + 5 * np.sin(xx[water] / 9 + phase)
        image[water, 1] = 104 + 10 * np.sin(xx[water] / 11 - phase)
        image[water, 2] = 145 + 12 * np.sin(xx[water] / 13 + phase)
        image[31, :, :] = [192, 216, 222]
        image[:, 31:34, :] = [210, 211, 190]
        image[:, 94:97, :] = [218, 220, 202]
        # A seated coach silhouette and a raised signalling arm.
        _ellipse_mask_scene(image, 108, 26, 7, 7, (35, 44, 50))
        image[27:51, 104:109, :] = [34, 43, 51]
        image[14:42, 107:111, :] = [45, 58, 64]
    elif camera == "handheld":
        image[..., 0] = 14 + 7 * (yy / FRAME_HEIGHT)
        image[..., 1] = 73 + 30 * (yy / FRAME_HEIGHT)
        image[..., 2] = 112 + 39 * (yy / FRAME_HEIGHT)
        image[..., 0] += 7 * np.sin(xx / 17 + yy / 23 + phase)
        image[..., 1] += 8 * np.sin(xx / 21 - yy / 19 + phase * 0.7)
        _ellipse_mask_scene(image, 72, 49, 16, 10, (75, 132, 150))
        image[42:61, 61:89, :] = [84, 145, 163]
        image[28:51, 72:81, :] = [73, 129, 146]
    else:
        image[..., 0] = 121 + 10 * (yy / FRAME_HEIGHT)
        image[..., 1] = 133 + 8 * (yy / FRAME_HEIGHT)
        image[..., 2] = 130 + 7 * (yy / FRAME_HEIGHT)
        water = yy >= 24
        lane = ((xx - 15) % 32) < 2
        image[water, 0] = 26
        image[water, 1] = 124
        image[water, 2] = 166
        image[water & lane, :] = [186, 56, 52]
        image[:, :5, :] = [208, 204, 184]
        image[:, 123:, :] = [208, 204, 184]
        image[30:36, 7:122, :] = [197, 214, 220]
    return np.clip(image, 0, 255)


def _ellipse_mask_scene(
    image: np.ndarray,
    center_x: float,
    center_y: float,
    radius_x: float,
    radius_y: float,
    colour: tuple[int, int, int],
) -> None:
    yy, xx = np.mgrid[0 : image.shape[0], 0 : image.shape[1]]
    inside = ((xx - center_x) / radius_x) ** 2 + ((yy - center_y) / radius_y) ** 2 <= 1
    image[inside] = colour


def _render_frame(
    camera: str,
    camera_index: int,
    frame_index: int,
    local_time_s: float,
    global_time_s: float,
    gesture_global_s: float | None,
    clap_global_s: list[float],
    bubbles: list[dict[str, float]],
) -> tuple[np.ndarray, np.ndarray]:
    image = _base_scene(camera, local_time_s)
    mask = np.zeros((FRAME_HEIGHT, FRAME_WIDTH), dtype=np.uint8)
    yy, xx = np.mgrid[0:FRAME_HEIGHT, 0:FRAME_WIDTH]

    for bubble in bubbles:
        y = 27 + ((bubble["y"] - 27 - bubble["speed"] * local_time_s) % (FRAME_HEIGHT - 27))
        x = bubble["x"] + bubble["wobble"] * np.sin(
            local_time_s * 1.15 + bubble["phase"]
        )
        rx = bubble["rx"]
        ry = bubble["ry"]
        inside = ((xx - x) / rx) ** 2 + ((yy - y) / ry) ** 2 <= 1
        mask[inside] = 1
        ring = ((xx - x) / (rx * 0.88)) ** 2 + ((yy - y) / (ry * 0.88)) ** 2 <= 1
        ring &= ~(((xx - x) / (rx * 0.70)) ** 2 + ((yy - y) / (ry * 0.70)) ** 2 <= 1)
        image[ring] = np.maximum(image[ring], [176, 220, 235])

    # Low moving water fog is an occlusion too, but it is kept away from the
    # reserved subtitle band at the top of the frame.
    fog_center = 59 + 6 * math.sin(local_time_s * 0.7 + camera_index)
    fog = (yy >= fog_center) & (
        (yy - fog_center) < 9 + 4 * np.sin(xx / 7 + local_time_s)
    )
    mask[fog] = 1
    image[fog] = 0.55 * image[fog] + 0.45 * np.array([64, 129, 158])

    if gesture_global_s is not None and global_time_s >= gesture_global_s:
        if global_time_s <= gesture_global_s + 0.42:
            image[35:49, 64:80, :] = [248, 226, 92]
            image[38:46, 67:77, :] = [255, 250, 230]
            image[40:44, 69:75, :] = [236, 188, 54]

    for clap_global in clap_global_s:
        is_clap_frame = abs(global_time_s - clap_global) <= 0.6 / FPS
        if is_clap_frame:
            image[23:31, 40:88, :] = [241, 242, 225]
            image[25:29, 42:86, :] = [32, 46, 55]

    embed_timecode(image, frame_index, camera_index)
    return image.astype(np.uint8), mask


def _pair_truth(models: dict[str, dict[str, float]]) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    for left_index, left in enumerate(CAMERAS):
        for right in CAMERAS[left_index + 1 :]:
            rate_a = models[left]["rate"]
            rate_b = models[right]["rate"]
            slope = rate_a / rate_b
            offset_at_zero = (models[left]["offset_s"] - models[right]["offset_s"]) / rate_b
            pairs.append(
                {
                    "pair_id": f"{left}__{right}",
                    "cameras": [left, right],
                    "local_b_intercept_s": offset_at_zero,
                    "local_b_slope": slope,
                    "drift_ppm": (slope - 1.0) * 1e6,
                }
            )
    return pairs


def _write_truth_csv(path: Path, truth: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(
            [
                "kind",
                "camera_or_pair",
                "offset_s",
                "rate",
                "drift_ppm",
                "pulse_local_s",
            ]
        )
        for camera in CAMERAS:
            model = truth["camera_models"][camera]
            writer.writerow(
                [
                    "camera",
                    camera,
                    f"{model['start_offset_s']:.12f}",
                    f"{model['clock_rate']:.12f}",
                    f"{model['drift_ppm']:.9f}",
                    ";".join(f"{value:.9f}" for value in model["clap_local_s"]),
                ]
            )
        for pair in truth["pair_truth"]:
            writer.writerow(
                [
                    "pair",
                    pair["pair_id"],
                    f"{pair['local_b_intercept_s']:.12f}",
                    f"{pair['local_b_slope']:.12f}",
                    f"{pair['drift_ppm']:.9f}",
                    "",
                ]
            )


def generate_samples(seed: int, output_dir: Path, *, overwrite: bool = True) -> dict[str, Any]:
    """Generate all deterministic source media and their truth table."""

    if seed < 0:
        raise ValueError("seed must be a non-negative integer")
    output_dir = output_dir.resolve()
    if overwrite and output_dir.exists():
        # Remove only the files this generator owns; the directory itself is
        # preserved so projects can share the data root.
        for child in output_dir.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    output_dir.mkdir(parents=True, exist_ok=True)

    models = _camera_models(seed)
    schedule = _event_schedule(seed)
    segments = schedule["segments"]
    clap_global = schedule["clap_global_s"]
    cue_global = [segment["cue_global_s"] for segment in segments]
    gesture_global = [segment["gesture_global_s"] for segment in segments]
    kernel = _clap_kernel(seed)

    manifest: dict[str, Any] = {
        "schema_version": DATA_SCHEMA_VERSION,
        "kind": "dive_training_media",
        "seed": int(seed),
        "sample_rate": SAMPLE_RATE,
        "fps": FPS,
        "duration_s": DURATION_S,
        "frame_width": FRAME_WIDTH,
        "frame_height": FRAME_HEIGHT,
        "timecode_encoding": {
            "location": "row 0, x=0..23 frame number MSB-first; x=24..26 camera id",
            "notes": "1 means RGB channel 0 > 127; PPM P6 RGB",
        },
        "cameras": {},
    }
    truth_models: dict[str, Any] = {}

    for camera_index, camera in enumerate(CAMERAS):
        model = models[camera]
        camera_dir = output_dir / "cameras" / camera
        frames_dir = camera_dir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        local_end = (DURATION_S - model["offset_s"]) / model["rate"]
        frame_count = int(math.floor(local_end * FPS)) + 1
        bubbles = _bubble_parameters(seed, camera_index)
        mask_volume = np.zeros((frame_count, FRAME_HEIGHT, FRAME_WIDTH), dtype=np.uint8)
        frame_records: list[dict[str, Any]] = []

        for frame_index in range(frame_count):
            local_time = frame_index / FPS
            global_time = model["offset_s"] + model["rate"] * local_time
            gesture = gesture_global[0]
            for event in gesture_global:
                if global_time >= event:
                    gesture = event
                else:
                    break
            image, mask = _render_frame(
                camera,
                camera_index,
                frame_index,
                local_time,
                global_time,
                gesture if any(
                    global_time >= event and global_time <= event + 0.42
                    for event in gesture_global
                ) else None,
                clap_global,
                bubbles,
            )
            frame_path = frames_dir / f"frame_{frame_index:04d}.ppm"
            write_ppm(frame_path, image)
            mask_volume[frame_index] = mask
            frame_records.append(
                {
                    "index": frame_index,
                    "timecode_s": round(local_time, 9),
                    "global_time_s_truth": round(global_time, 9),
                    "path": relative_path(output_dir, frame_path),
                }
            )

        audio = _audio_for_camera(
            camera,
            model,
            clap_global,
            cue_global,
            kernel,
            seed,
            camera_index,
        )
        audio_path = camera_dir / "audio.wav"
        write_wav(audio_path, audio, SAMPLE_RATE)
        mask_path = camera_dir / "masks.npy"
        write_npy(mask_path, mask_volume)
        frame_manifest_path = camera_dir / "frames.json"
        frames_document = {
            "camera": camera,
            "frame_count": frame_count,
            "fps": FPS,
            "width": FRAME_WIDTH,
            "height": FRAME_HEIGHT,
            "frames": frame_records,
        }
        write_json(frame_manifest_path, frames_document)

        clap_local = [
            round((event - model["offset_s"]) / model["rate"], 12) for event in clap_global
        ]
        cue_local = [
            round((event - model["offset_s"]) / model["rate"], 12) for event in cue_global
        ]
        manifest["cameras"][camera] = {
            "label": CAMERA_LABELS[camera],
            "audio_path": relative_path(output_dir, audio_path),
            "frames_manifest_path": relative_path(output_dir, frame_manifest_path),
            "frames_dir": relative_path(output_dir, frames_dir),
            "mask_path": relative_path(output_dir, mask_path),
            "frame_count": frame_count,
        }
        truth_models[camera] = {
            "camera": camera,
            "start_offset_s": model["offset_s"],
            "clock_rate": model["rate"],
            "drift_ppm": model["drift_ppm"],
            "local_duration_s": local_end,
            "frame_count": frame_count,
            "first_frame_local_s": 0.0,
            "first_frame_global_s": model["offset_s"],
            "last_frame_global_s": round(model["offset_s"] + model["rate"] * (frame_count - 1) / FPS, 12),
            "clap_global_s": clap_global,
            "clap_local_s": clap_local,
            "cue_global_s": cue_global,
            "cue_local_s": cue_local,
            "echo_delay_s": {"poolside": 0.050, "handheld": 0.038, "wide": 0.061}[camera],
        }

    annotation_segments: list[dict[str, Any]] = []
    for segment in segments:
        source_camera = segment["main_camera"]
        model = models[source_camera]
        annotation_segments.append(
            {
                "id": segment["id"],
                "label": segment["label"],
                "caption": segment["caption"],
                "source_camera": source_camera,
                "main_camera": segment["main_camera"],
                "pip_camera": segment["pip_camera"],
                "source_local_start_s": round(
                    (segment["start_s"] - model["offset_s"]) / model["rate"], 12
                ),
                "source_local_end_s": round(
                    (segment["end_s"] - model["offset_s"]) / model["rate"], 12
                ),
                "cue_source_local_s": round(
                    (segment["cue_global_s"] - model["offset_s"]) / model["rate"], 12
                ),
                "gesture_source_local_s": round(
                    (segment["gesture_global_s"] - model["offset_s"]) / model["rate"], 12
                ),
            }
        )

    annotations_path = output_dir / "annotations.json"
    write_json(
        annotations_path,
        {
            "kind": "gesture_vocabulary_annotations",
            "timebase": "source_camera_local",
            "note": "boundaries are intentionally authored on each source clock and must be remapped",
            "segments": annotation_segments,
        },
    )
    manifest["annotations_path"] = relative_path(output_dir, annotations_path)

    truth = {
        "schema_version": DATA_SCHEMA_VERSION,
        "kind": "truth",
        "seed": int(seed),
        "unified_time_reference": "poolside.local",
        "sample_rate": SAMPLE_RATE,
        "fps": FPS,
        "clap_global_s": clap_global,
        "cue_global_s": cue_global,
        "gesture_global_s": gesture_global,
        "camera_models": truth_models,
        "pair_truth": _pair_truth(models),
        "segments": [
            {
                "id": segment["id"],
                "label": segment["label"],
                "start_global_s": segment["start_s"],
                "end_global_s": segment["end_s"],
                "cue_global_s": segment["cue_global_s"],
                "gesture_global_s": segment["gesture_global_s"],
                "main_camera": segment["main_camera"],
                "pip_camera": segment["pip_camera"],
            }
            for segment in segments
        ],
    }
    truth_path = output_dir / "truth.json"
    write_json(truth_path, truth)
    manifest["truth_path"] = relative_path(output_dir, truth_path)
    manifest_path = output_dir / "manifest.json"
    write_json(manifest_path, manifest)
    _write_truth_csv(output_dir / "truth.csv", truth)

    checksums: dict[str, str] = {}
    for path in sorted(output_dir.rglob("*")):
        if path.is_file() and path.name != "checksums.json":
            import hashlib

            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            checksums[relative_path(output_dir, path)] = digest
    write_json(
        output_dir / "checksums.json",
        {"algorithm": "sha256", "files": checksums},
    )
    return manifest
