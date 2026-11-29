from __future__ import annotations

import copy
import csv
import math
from pathlib import Path
from typing import Any

import numpy as np

from .media import float_to_pcm16, write_npz_frames, write_pcm16_wav
from .util import ensure_dir, write_csv, write_json


SCENE_PROFILES: dict[str, dict[str, Any]] = {
    "low": {"stripe": 0.008, "checker": 0.0, "noise": 0.0, "shapes": 1},
    "medium": {"stripe": 0.025, "checker": 0.004, "noise": 0.0, "shapes": 2},
    "high": {"stripe": 0.055, "checker": 0.012, "noise": 0.0, "shapes": 3},
    "extreme": {"stripe": 0.085, "checker": 0.022, "noise": 0.0, "shapes": 3},
}


def generate_sample_dataset(out_dir: str | Path, seed: int = 20261130) -> dict[str, Any]:
    """Create deterministic source media, project files, truth and stress config."""
    root = ensure_dir(out_dir)
    media_dir = ensure_dir(root / "media")
    clip_dir = ensure_dir(media_dir / "clips")
    audio_dir = ensure_dir(media_dir / "audio")
    truth_dir = ensure_dir(root / "truth")
    curation_dir = ensure_dir(root / "curation")

    rng = np.random.default_rng(seed)
    clip_specs = _clip_specs()
    stages = _base_stages()
    revised_stages = copy.deepcopy(stages)
    revised_stages[1]["end_s"] = 5.0
    revised_stages[2]["start_s"] = 5.0
    revised_stages[2]["end_s"] = 6.0
    revised_stages[2]["source_in_s"] = 0.5
    revised_stages[2]["marker_offset_s"] = 0.5

    clip_durations = _required_clip_durations(stages, revised_stages, clip_specs)
    clip_truth: dict[str, Any] = {}
    for clip in clip_specs:
        duration = clip_durations[clip["id"]]
        frames, times_us, truth = _generate_clip(clip, duration, rng)
        write_npz_frames(
            clip_dir / f"{clip['id']}.npz",
            frames,
            frame_times_us=times_us,
            metadata={
                "clip_id": clip["id"],
                "kind": clip["kind"],
                "width": clip["width"],
                "height": clip["height"],
                "sar": [clip["sar_num"], clip["sar_den"]],
            },
        )
        clip_truth[clip["id"]] = truth

    total_duration_s = max(float(stage["end_s"]) for stage in stages)
    narration, ambience = _generate_audio(
        stages, clip_specs, total_duration_s, np.random.default_rng(seed + 100)
    )
    write_pcm16_wav(audio_dir / "narration_master.wav", narration[:, None], 48000, 1)
    write_pcm16_wav(audio_dir / "ambience_master.wav", ambience[:, None], 48000, 1)

    revised_narration, revised_ambience = _generate_audio(
        revised_stages, clip_specs, total_duration_s, np.random.default_rng(seed + 100)
    )
    write_pcm16_wav(audio_dir / "revised_narration_master.wav", revised_narration[:, None], 48000, 1)
    write_pcm16_wav(audio_dir / "revised_ambience_master.wav", revised_ambience[:, None], 48000, 1)

    project = _make_project(stages, clip_specs, root, audio_suffix="")
    revised = _make_project(revised_stages, clip_specs, root, audio_suffix="revised_")
    revised["project_id"] = "museum_loop_revised"
    revised["revision_note"] = "S2/S3 阶段边界调整；条形屏总码率预算调整"
    revised["terminals"]["bar"]["budget_kbps"] = 3300

    over_budget = copy.deepcopy(project)
    over_budget["project_id"] = "museum_loop_over_budget_stress"
    over_budget["diagnostic_stress"] = "条形屏预算低于所有片段最小视频码率之和"
    over_budget["terminals"]["bar"]["budget_kbps"] = 700
    over_budget["terminals"]["bar"]["min_video_kbps"] = 500

    write_json(root / "project.json", project)
    write_json(root / "project_revised.json", revised)
    write_json(root / "project_over_budget.json", over_budget)
    write_json(
        truth_dir / "ground_truth.json",
        _ground_truth(project, stages, clip_specs, clip_truth),
    )
    write_json(
        truth_dir / "ground_truth_revised.json",
        _ground_truth(revised, revised_stages, clip_specs, clip_truth),
    )
    _write_markers(curation_dir / "stage_markers.csv", stages, clip_specs, revised=False)
    _write_markers(curation_dir / "stage_markers_revised.csv", revised_stages, clip_specs, revised=True)
    write_json(
        root / "generation.json",
        {
            "seed": seed,
            "numpy_version": np.__version__,
            "files": {
                "project": "project.json",
                "revised_project": "project_revised.json",
                "over_budget_project": "project_over_budget.json",
                "truth": "truth/ground_truth.json",
            },
        },
    )
    return {
        "root": str(root),
        "project": str(root / "project.json"),
        "revised_project": str(root / "project_revised.json"),
        "over_budget_project": str(root / "project_over_budget.json"),
        "truth": str(truth_dir / "ground_truth.json"),
    }


def _clip_specs() -> list[dict[str, Any]]:
    common = {"archive_start_us": 100_000_000, "marker_source_s": 1.0, "frame_handling": "nearest"}
    return [
        {
            **common,
            "id": "clip_24_4x3",
            "kind": "progressive",
            "fps_num": 24,
            "fps_den": 1,
            "width": 256,
            "height": 192,
            "sar_num": 1,
            "sar_den": 1,
            "texture_profile": "low",
            "frame_handling": "blend",
        },
        {
            **common,
            "id": "clip_25_anamorphic",
            "kind": "progressive",
            "fps_num": 25,
            "fps_den": 1,
            "width": 192,
            "height": 144,
            "sar_num": 4,
            "sar_den": 3,
            "texture_profile": "high",
        },
        {
            **common,
            "id": "clip_30_square",
            "kind": "progressive",
            "fps_num": 30,
            "fps_den": 1,
            "width": 256,
            "height": 144,
            "sar_num": 1,
            "sar_den": 1,
            "texture_profile": "extreme",
        },
        {
            **common,
            "id": "clip_50i_clean",
            "kind": "interlaced",
            "fps_num": 25,
            "fps_den": 1,
            "field_rate_num": 50,
            "field_rate_den": 1,
            "width": 256,
            "height": 144,
            "sar_num": 1,
            "sar_den": 1,
            "actual_field_order": "top_first",
            "declared_field_order": "top_first",
            "texture_profile": "medium",
            "scan_jitter": False,
        },
        {
            **common,
            "id": "clip_50i_mislabel",
            "kind": "interlaced",
            "fps_num": 25,
            "fps_den": 1,
            "field_rate_num": 50,
            "field_rate_den": 1,
            "width": 256,
            "height": 144,
            "sar_num": 1,
            "sar_den": 1,
            "actual_field_order": "bottom_first",
            "declared_field_order": "top_first",
            "texture_profile": "high",
            "scan_jitter": False,
        },
        {
            **common,
            "id": "clip_50i_jitter",
            "kind": "interlaced",
            "fps_num": 25,
            "fps_den": 1,
            "field_rate_num": 50,
            "field_rate_den": 1,
            "width": 256,
            "height": 144,
            "sar_num": 1,
            "sar_den": 1,
            "actual_field_order": "top_first",
            "declared_field_order": "top_first",
            "texture_profile": "medium",
            "scan_jitter": True,
        },
    ]


def _base_stages() -> list[dict[str, Any]]:
    specs = [
        ("stage_01", "序章：城市旧影", "clip_24_4x3", 0.0, 2.0),
        ("stage_02", "迁徙与街巷", "clip_25_anamorphic", 2.0, 4.0),
        ("stage_03", "建设年代", "clip_30_square", 4.0, 6.0),
        ("stage_04", "口述：第一班车", "clip_50i_clean", 6.0, 8.0),
        ("stage_05", "口述：桥下的人", "clip_50i_mislabel", 8.0, 10.0),
        ("stage_06", "余响与离场", "clip_50i_jitter", 10.0, 12.0),
    ]
    stages: list[dict[str, Any]] = []
    for index, (stage_id, title, clip_id, start, end) in enumerate(specs):
        stage = {
            "id": stage_id,
            "title": title,
            "start_s": start,
            "end_s": end,
            "clip_id": clip_id,
            "source_in_s": 0.0,
            "source_timestamp_us": 100_000_000,
            "marker_offset_s": 1.0,
            "audio_sync_injection_ms": 0.0,
        }
        if stage_id == "stage_02":
            stage["audio_sync_injection_ms"] = 27.3
        if stage_id == "stage_03":
            stage["audio_sync_injection_ms"] = 1000.0 / 30.0
            stage["source_timestamp_us"] = None
        stages.append(stage)
    return stages


def _required_clip_durations(
    stages: list[dict[str, Any]],
    revised_stages: list[dict[str, Any]],
    clips: list[dict[str, Any]],
) -> dict[str, float]:
    result: dict[str, float] = {}
    clip_ids = {clip["id"] for clip in clips}
    for stage in stages + revised_stages:
        clip_id = stage["clip_id"]
        if clip_id not in clip_ids:
            continue
        needed = float(stage["source_in_s"]) + float(stage["end_s"]) - float(stage["start_s"]) + 1.0
        result[clip_id] = max(result.get(clip_id, 0.0), needed)
    return result


def _generate_clip(
    clip: dict[str, Any],
    duration_s: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    width = int(clip["width"])
    height = int(clip["height"])
    profile = SCENE_PROFILES[clip["texture_profile"]]
    marker_s = float(clip["marker_source_s"])
    if clip["kind"] == "progressive":
        fps = clip["fps_num"] / clip["fps_den"]
        count = int(math.ceil(duration_s * fps)) + 1
        times = np.arange(count, dtype=np.int64)
        frame_times_us = np.rint(times * 1_000_000.0 * clip["fps_den"] / clip["fps_num"]).astype(np.int64)
        frames = np.empty((count, height, width, 3), dtype=np.uint8)
        for index in range(count):
            t = index / fps
            frames[index] = _scene_frame(t, width, height, clip["id"], profile)
        flash_index = int(round(marker_s * fps))
        flash_index = min(max(flash_index, 0), count - 1)
        frames[flash_index] = 255
        truth = {
            "actual_field_order": "progressive",
            "declared_field_order": "progressive",
            "field_order_matches": True,
            "scan_jitter": False,
            "frame_shape": [count, height, width, 3],
            "flash_frame_index": flash_index,
            "display_aspect": (width * clip["sar_num"]) / (height * clip["sar_den"]),
        }
        return frames, frame_times_us, truth

    field_rate = clip["field_rate_num"] / clip["field_rate_den"]
    n_fields = int(math.ceil(duration_s * field_rate)) + 1
    fields = np.empty((n_fields, height, width, 3), dtype=np.uint8)
    row_rng = np.random.default_rng(rng.integers(0, 2**32 - 1))
    for index in range(n_fields):
        t = index / field_rate
        frame = _scene_frame(t, width, height, clip["id"], profile)
        if clip.get("scan_jitter", False):
            shifts = row_rng.integers(-3, 4, size=height)
            for row, shift in enumerate(shifts):
                if shift:
                    frame[row] = np.roll(frame[row], int(shift), axis=0)
        fields[index] = frame
    flash_field = int(round(marker_s * field_rate))
    flash_field = min(max(flash_field, 0), n_fields - 1)
    fields[flash_field] = 255

    n_frames = n_fields // 2
    frames = np.empty((n_frames, height, width, 3), dtype=np.uint8)
    actual = clip["actual_field_order"]
    for frame_index in range(n_frames):
        first = fields[2 * frame_index]
        second = fields[2 * frame_index + 1]
        if actual == "top_first":
            frames[frame_index, 0::2] = first[0::2]
            frames[frame_index, 1::2] = second[1::2]
        else:
            frames[frame_index, 1::2] = first[1::2]
            frames[frame_index, 0::2] = second[0::2]
    frame_times_us = np.rint(
        np.arange(n_frames, dtype=np.int64) * 1_000_000.0 * clip["fps_den"] / clip["fps_num"]
    ).astype(np.int64)
    truth = {
        "actual_field_order": actual,
        "declared_field_order": clip["declared_field_order"],
        "field_order_matches": actual == clip["declared_field_order"],
        "scan_jitter": bool(clip.get("scan_jitter", False)),
        "frame_shape": [n_frames, height, width, 3],
        "field_count": n_fields,
        "flash_field_index": flash_field,
        "display_aspect": (width * clip["sar_num"]) / (height * clip["sar_den"]),
    }
    return frames, frame_times_us, truth


def _scene_frame(
    t: float,
    width: int,
    height: int,
    clip_id: str,
    profile: dict[str, Any],
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    x = xx.astype(np.float32) / max(width - 1, 1)
    y = yy.astype(np.float32) / max(height - 1, 1)
    seed = sum((index + 1) * ord(char) for index, char in enumerate(clip_id)) % 97
    phase = seed * 0.13
    base = np.stack(
        [
            0.13 + 0.18 * x + 0.035 * np.sin(6.0 * y + t * 1.1 + phase),
            0.16 + 0.16 * y + 0.035 * np.sin(5.0 * x - t * 0.8 + phase),
            0.20 + 0.10 * (x + y) / 2 + 0.030 * np.sin(7.0 * x + t * 0.7),
        ],
        axis=-1,
    )
    stripe = profile["stripe"] * (0.5 + 0.5 * np.sin(2.0 * math.pi * x * 19 + t * 5.0))
    base[..., 0] += stripe
    base[..., 1] += stripe * 0.45
    checker = profile["checker"] * (((xx // 8 + yy // 8) % 2).astype(np.float32))
    base += checker[..., None]

    moving_x = 0.22 + 0.30 * (0.5 + 0.5 * math.sin(t * 1.25 + phase))
    moving_y = 0.50 + 0.18 * math.sin(t * 0.9 + phase * 1.7)
    for shape_index in range(profile["shapes"]):
        cx = moving_x + shape_index * 0.20
        cy = moving_y + (shape_index - 1) * 0.14
        radius_x = 0.075 + 0.015 * math.sin(t * 0.8 + shape_index)
        radius_y = 0.15 + 0.02 * math.cos(t * 0.6 + shape_index)
        mask = ((x - cx) / radius_x) ** 2 + ((y - cy) / radius_y) ** 2 <= 1.0
        color = np.array(
            [
                0.84 - shape_index * 0.15,
                0.34 + shape_index * 0.14,
                0.18 + shape_index * 0.19,
            ],
            dtype=np.float32,
        )
        base[mask] = 0.72 * color + 0.28 * base[mask]

    # A fixed vertical registration stripe makes scan-line registration
    # measurable independently of moving picture content.
    stripe_x = int(round(width * 0.618))
    base[:, max(0, stripe_x - 1) : min(width, stripe_x + 2)] = np.array(
        [0.98, 0.02, 0.94], dtype=np.float32
    )
    border = 3
    border_color = np.array([0.96, 0.82, 0.12], dtype=np.float32)
    base[:border, :, :] = border_color
    base[-border:, :, :] = border_color
    base[:, :border, :] = border_color
    base[:, -border:, :] = border_color
    return np.clip(np.rint(base * 255.0), 0, 255).astype(np.uint8)


def _generate_audio(
    stages: list[dict[str, Any]],
    clips: list[dict[str, Any]],
    total_duration_s: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    rate = 48000
    n_samples = int(round(total_duration_s * rate))
    t = np.arange(n_samples, dtype=np.float64) / rate
    narration = np.zeros(n_samples, dtype=np.float32)
    ambience = np.zeros(n_samples, dtype=np.float32)
    clip_by_id = {clip["id"]: clip for clip in clips}

    ambience += 0.010 * np.sin(2.0 * math.pi * 50.0 * t)
    ambience += 0.006 * np.sin(2.0 * math.pi * 120.0 * t + 0.7)
    ambience += 0.0035 * rng.standard_normal(n_samples)
    ambience = _one_pole_lowpass(ambience, 0.08)

    for stage_index, stage in enumerate(stages):
        start = float(stage["start_s"])
        duration = float(stage["end_s"]) - start
        mask = (t >= start) & (t < float(stage["end_s"]))
        local_t = t[mask] - start
        amplitude = 0.060 + 0.012 * (stage_index % 3)
        envelope = 0.55 + 0.45 * np.sin(2.0 * math.pi * 0.62 * local_t + stage_index) ** 2
        voice = (
            np.sin(2.0 * math.pi * (155.0 + stage_index * 9.0) * local_t)
            + 0.45 * np.sin(2.0 * math.pi * (310.0 + stage_index * 17.0) * local_t + 0.4)
            + 0.20 * np.sin(2.0 * math.pi * (465.0 + stage_index * 13.0) * local_t + 1.1)
        )
        narration[mask] += (amplitude * envelope * voice).astype(np.float32)
        ambience[mask] += (0.010 + 0.002 * stage_index * (0.5 + 0.5 * np.sin(local_t * 2.0))).astype(np.float32)

        clip = clip_by_id[stage["clip_id"]]
        marker_program_s = start + float(stage["marker_offset_s"])
        marker_program_s += float(stage.get("audio_sync_injection_ms", 0.0)) / 1000.0
        _add_click(narration, rate, marker_program_s, amplitude=0.70)

    # Keep the click dominant, so independent verification can locate it without
    # relying on pipeline metadata.
    narration = np.clip(narration, -0.85, 0.85)
    ambience = np.clip(ambience, -0.20, 0.20)
    return narration.astype(np.float32), ambience.astype(np.float32)


def _add_click(signal: np.ndarray, rate: int, at_s: float, amplitude: float = 0.7) -> None:
    center = int(round(at_s * rate))
    length = int(round(0.006 * rate))
    start = center - length // 2
    if start < 0 or start + length >= signal.size:
        return
    local = np.arange(length, dtype=np.float64) / rate
    window = np.hanning(length)
    click = amplitude * window * np.sin(2.0 * math.pi * 2000.0 * local)
    signal[start : start + length] += click.astype(np.float32)


def _one_pole_lowpass(signal: np.ndarray, alpha: float) -> np.ndarray:
    # A short FIR approximation keeps the generator NumPy-only and deterministic.
    taps = max(1, int(round(1 / alpha)))
    kernel = np.ones(taps, dtype=np.float32) / taps
    return np.convolve(signal, kernel, mode="same").astype(np.float32)


def _make_project(
    stages: list[dict[str, Any]],
    clips: list[dict[str, Any]],
    root: Path,
    *,
    audio_suffix: str,
) -> dict[str, Any]:
    project_clips: list[dict[str, Any]] = []
    for clip in clips:
        project_clips.append(
            {
                "id": clip["id"],
                "path": f"media/clips/{clip['id']}.npz",
                "kind": clip["kind"],
                "fps": [clip["fps_num"], clip["fps_den"]],
                "field_rate": [clip.get("field_rate_num", 0), clip.get("field_rate_den", 1)]
                if clip["kind"] == "interlaced"
                else None,
                "width": clip["width"],
                "height": clip["height"],
                "sar": [clip["sar_num"], clip["sar_den"]],
                "declared_field_order": clip.get("declared_field_order", "progressive"),
                "frame_handling": clip.get("frame_handling", "nearest"),
                "marker_source_s": clip["marker_source_s"],
                "archive_start_us": clip["archive_start_us"],
            }
        )

    project_stages = copy.deepcopy(stages)
    for stage in project_stages:
        clip = next(item for item in clips if item["id"] == stage["clip_id"])
        if stage.get("source_timestamp_us") is not None:
            stage["source_timestamp_us"] = int(
                round(clip["archive_start_us"] + float(stage["source_in_s"]) * 1_000_000)
            )

    return {
        "schema_version": 1,
        "project_id": "museum_loop",
        "ground_truth_path": f"truth/ground_truth{'_revised' if audio_suffix else ''}.json",
        "timebase": {
            "tick_hz": 90000,
            "target_fps": [30, 1],
            "audio_rate": 48000,
        },
        "sync_tolerance_ms": 20.0,
        "stages": project_stages,
        "clips": project_clips,
        "audio": {
            "narration_path": f"media/audio/{audio_suffix}narration_master.wav",
            "ambience_path": f"media/audio/{audio_suffix}ambience_master.wav",
            "sample_rate": 48000,
            "stem_target_lufs": {"narration": -20.0, "ambience": -31.0},
            "loudness_tolerance_lu": 1.0,
        },
        "terminals": {
            "projection": {
                "name": "投影幕",
                "width": 960,
                "height": 540,
                "fps": [30, 1],
                "fit": "contain",
                "channels": 2,
                "channel_layout": "stereo",
                "audio_rate": 48000,
                "video_codec": "h264",
                "audio_codec": "aac",
                "profile": "high",
                "budget_kbps": 6500,
                "audio_kbps": 128,
                "min_video_kbps": 250,
                "budget_reserve_fraction": 0.10,
                "max_aspect_error": 0.005,
                "max_black_overflow_px": 1,
            },
            "bar": {
                "name": "条形屏",
                "width": 1280,
                "height": 360,
                "fps": [30, 1],
                "fit": "contain",
                "channels": 1,
                "channel_layout": "mono",
                "audio_rate": 44100,
                "video_codec": "h264",
                "audio_codec": "aac",
                "profile": "main",
                "budget_kbps": 3600,
                "audio_kbps": 96,
                "min_video_kbps": 250,
                "budget_reserve_fraction": 0.10,
                "max_aspect_error": 0.005,
                "max_black_overflow_px": 1,
            },
            "rotunda": {
                "name": "圆厅环幕",
                "width": 1200,
                "height": 400,
                "fps": [30, 1],
                "fit": "contain",
                "channels": 6,
                "channel_layout": "5.1",
                "audio_rate": 48000,
                "video_codec": "h264",
                "audio_codec": "aac",
                "profile": "high",
                "budget_kbps": 8000,
                "audio_kbps": 256,
                "min_video_kbps": 250,
                "budget_reserve_fraction": 0.10,
                "max_aspect_error": 0.005,
                "max_black_overflow_px": 1,
            },
        },
    }


def _ground_truth(
    project: dict[str, Any],
    stages: list[dict[str, Any]],
    clips: list[dict[str, Any]],
    clip_truth: dict[str, Any],
) -> dict[str, Any]:
    clip_by_id = {clip["id"]: clip for clip in clips}
    stage_rows = []
    for stage in stages:
        clip = clip_by_id[stage["clip_id"]]
        stage_rows.append(
            {
                "stage_id": stage["id"],
                "start_s": float(stage["start_s"]),
                "end_s": float(stage["end_s"]),
                "start_tick": int(round(float(stage["start_s"]) * project["timebase"]["tick_hz"])),
                "end_tick": int(round(float(stage["end_s"]) * project["timebase"]["tick_hz"])),
                "clip_id": stage["clip_id"],
                "source_timestamp_us": stage.get("source_timestamp_us"),
                "source_in_s": float(stage["source_in_s"]),
                "marker_program_s": float(stage["start_s"]) + float(stage["marker_offset_s"]),
                "audio_sync_injection_ms": float(stage.get("audio_sync_injection_ms", 0.0)),
                "actual_field_order": clip_truth[clip["id"]]["actual_field_order"],
                "declared_field_order": clip.get("declared_field_order", "progressive"),
                "field_order_matches": clip_truth[clip["id"]]["field_order_matches"],
                "scan_jitter": clip_truth[clip["id"]]["scan_jitter"],
                "pixel_aspect_ratio": clip["sar_num"] / clip["sar_den"],
                "display_aspect_ratio": clip_truth[clip["id"]]["display_aspect"],
            }
        )
    return {
        "project_id": project["project_id"],
        "timebase": project["timebase"],
        "stages": stage_rows,
        "clips": clip_truth,
        "anomalies": {
            "field_order_mislabeled_stage": "stage_05",
            "scan_jitter_stage": "stage_06",
            "missing_source_timestamp_stage": "stage_03",
            "audio_offsets": {"stage_02": 27.3, "stage_03": 1000.0 / 30.0},
        },
    }


def _write_markers(
    path: Path,
    stages: list[dict[str, Any]],
    clips: list[dict[str, Any]],
    *,
    revised: bool,
) -> None:
    clip_by_id = {clip["id"]: clip for clip in clips}
    ensure_dir(path.parent)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["stage_id", "marker", "program_start_s", "program_end_s", "source_timestamp_us", "note"],
        )
        writer.writeheader()
        for stage in stages:
            clip = clip_by_id[stage["clip_id"]]
            source_ts = stage.get("source_timestamp_us")
            note = ""
            if source_ts is None:
                note = "timestamp intentionally missing; recover from stage marker and source_in"
            writer.writerow(
                {
                    "stage_id": stage["id"],
                    "marker": stage["title"],
                    "program_start_s": stage["start_s"],
                    "program_end_s": stage["end_s"],
                    "source_timestamp_us": "" if source_ts is None else source_ts,
                    "note": note,
                }
            )

