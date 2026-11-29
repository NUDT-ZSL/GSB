"""Deterministic synthetic evacuation-drill project generator.

The generated project deliberately contains asynchronous camera clocks, late
starts, dropped frames, different frame rates, and different audio sample
rates.  A separate ``ground_truth.json`` is written for independent evaluation;
the analyzer never reads it.
"""

from __future__ import annotations

import json
import shutil
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np


PROJECT_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class PhaseSpec:
    phase_id: str
    name: str
    true_start_s: float
    expected_start_s: float
    expected_end_s: float
    action_lag_s: float
    color: tuple[int, int, int]
    installation: str
    preferred_camera: str


@dataclass(frozen=True)
class CameraSpec:
    camera_id: str
    role: str
    zone: str
    fps: float
    width: int
    height: int
    audio_sample_rate: int
    record_start_s: float
    record_end_s: float
    local_start_s: float
    clock_rate: float
    drop_intervals_s: tuple[tuple[float, float], ...]
    audio_noise: float
    color_offset: tuple[int, int, int]
    beacon_xy: tuple[int, int]
    priority: dict[str, int]


PHASES: tuple[PhaseSpec, ...] = (
    PhaseSpec(
        "alarm",
        "报警",
        0.65,
        0.90,
        8.20,
        0.20,
        (38, 48, 64),
        "lobby",
        "cam_lobby_fixed",
    ),
    PhaseSpec(
        "evacuation",
        "疏散引导",
        8.45,
        8.20,
        30.40,
        0.28,
        (67, 79, 101),
        "stair",
        "cam_stair_fixed",
    ),
    PhaseSpec(
        "stairwell",
        "楼梯间通行",
        30.20,
        30.40,
        45.20,
        0.18,
        (96, 73, 51),
        "stair",
        "cam_stair_fixed",
    ),
    PhaseSpec(
        "assembly",
        "集结点清点",
        44.60,
        45.20,
        54.00,
        0.26,
        (55, 88, 63),
        "assembly",
        "cam_assembly_fixed",
    ),
)


CAMERAS: tuple[CameraSpec, ...] = (
    CameraSpec(
        "cam_lobby_fixed",
        "fixed",
        "lobby",
        10.0,
        80,
        48,
        8000,
        0.15,
        28.70,
        2.40,
        0.9982,
        ((18.20, 18.95),),
        0.013,
        (4, 2, -2),
        (53, 29),
        {"alarm": 100, "evacuation": 92, "stairwell": 68, "assembly": 45},
    ),
    CameraSpec(
        "cam_stair_fixed",
        "fixed",
        "stair",
        12.0,
        72,
        48,
        16000,
        3.20,
        39.80,
        7.10,
        1.0015,
        ((11.40, 12.35), (32.00, 32.55)),
        0.011,
        (-2, 3, 4),
        (43, 25),
        {"alarm": 48, "evacuation": 100, "stairwell": 100, "assembly": 62},
    ),
    CameraSpec(
        "cam_body",
        "body",
        "follow",
        8.0,
        64,
        48,
        12000,
        0.85,
        52.40,
        0.45,
        0.9973,
        ((20.60, 21.35), (40.10, 40.58)),
        0.019,
        (2, -2, 5),
        (39, 31),
        {"alarm": 75, "evacuation": 88, "stairwell": 92, "assembly": 78},
    ),
    CameraSpec(
        "cam_assembly_fixed",
        "fixed",
        "assembly",
        5.0,
        96,
        54,
        8000,
        5.60,
        54.50,
        4.90,
        1.0022,
        ((26.80, 27.60),),
        0.012,
        (5, 1, 0),
        (66, 35),
        {"alarm": 30, "evacuation": 58, "stairwell": 66, "assembly": 100},
    ),
)


# (common time, whistle/PA frequency, duration, kind, role name)
CUE_SPECS: tuple[tuple[float, float, float, str, str], ...] = (
    (0.65, 600.0, 0.30, "pa", "报警广播"),
    (4.10, 1320.0, 0.15, "whistle", "准备哨"),
    (8.45, 1680.0, 0.17, "whistle", "疏散哨"),
    (13.20, 820.0, 0.26, "pa", "广播提示一"),
    (18.70, 1460.0, 0.16, "whistle", "通行哨一"),
    (24.40, 680.0, 0.25, "pa", "广播提示二"),
    (30.20, 980.0, 0.26, "pa", "楼梯间广播"),
    (36.80, 1760.0, 0.15, "whistle", "通行哨二"),
    (44.60, 1580.0, 0.17, "whistle", "集结哨"),
    (50.10, 740.0, 0.25, "pa", "清点广播"),
)


ANALYSIS_START_S = PHASES[0].true_start_s
ANALYSIS_END_S = PHASES[-1].expected_end_s
REFERENCE_SAMPLE_RATE = 8000
REFERENCE_DURATION_S = 55.0


def _json_dump(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _write_wav(path: Path, samples: np.ndarray, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = np.rint(clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


def _marker_wave(t: np.ndarray, frequency: float, duration: float, kind: str) -> np.ndarray:
    result = np.zeros_like(t, dtype=np.float64)
    active = (t >= 0.0) & (t < duration)
    if not np.any(active):
        return result
    tau = t[active]
    envelope = np.sin(np.pi * tau / duration) ** 2
    envelope *= np.exp(-0.7 * tau / duration)
    chirp = 0.035 * frequency * tau * tau / max(duration, 1e-9)
    if kind == "whistle":
        wave_data = np.sin(2.0 * np.pi * (frequency * tau + chirp))
        wave_data += 0.16 * np.sin(4.0 * np.pi * (frequency * tau + chirp))
    else:
        wave_data = np.sin(2.0 * np.pi * frequency * tau)
        wave_data += 0.55 * np.sin(2.0 * np.pi * frequency * 1.25 * tau)
        wave_data *= 0.78
    result[active] = envelope * wave_data
    return result


def _render_audio(
    sample_rate: int,
    local_times: np.ndarray,
    common_times: np.ndarray,
    rng: np.random.Generator,
    noise_scale: float,
    muted_intervals: Iterable[tuple[float, float]] = (),
) -> np.ndarray:
    signal = (
        0.014 * np.sin(2.0 * np.pi * 113.0 * common_times)
        + 0.010 * np.sin(2.0 * np.pi * 221.0 * common_times + 0.7)
        + 0.006 * np.sin(2.0 * np.pi * 317.0 * common_times + 1.2)
    )
    signal += rng.normal(0.0, noise_scale, size=common_times.size)
    for cue_time, frequency, duration, kind, _ in CUE_SPECS:
        if cue_time + duration < common_times[0] or cue_time > common_times[-1]:
            continue
        relative = common_times - cue_time
        amplitude = 0.42 if kind == "pa" else 0.50
        signal += amplitude * _marker_wave(relative, frequency, duration, kind)
    for start, end in muted_intervals:
        signal[(common_times >= start) & (common_times < end)] *= 0.04
    # A tiny, deterministic sample-clock jitter prevents unrealistically
    # perfect metadata while preserving integer PCM.
    signal += rng.normal(0.0, noise_scale * 0.18, size=signal.size)
    return np.clip(signal, -0.98, 0.98)


def _phase_color_sequence(times: np.ndarray) -> list[tuple[int, int, int]]:
    pre = (25, 28, 34)
    action_times = [p.true_start_s + p.action_lag_s for p in PHASES]
    colors: list[tuple[int, int, int]] = []
    for value in times:
        step = int(np.searchsorted(action_times, value, side="right"))
        colors.append(pre if step == 0 else PHASES[step - 1].color)
    return colors


def _make_frames(
    camera: CameraSpec,
    common_frame_times: np.ndarray,
    rng: np.random.Generator,
) -> np.ndarray:
    count = common_frame_times.size
    height, width = camera.height, camera.width
    frames = np.empty((count, height, width, 3), dtype=np.uint8)
    colors = _phase_color_sequence(common_frame_times)
    yy, xx = np.mgrid[0:height, 0:width]
    stripe_mask = ((xx + camera.width // 7) % 23) < 2
    floor_mask = yy > int(height * 0.72)
    action_times = np.asarray([p.true_start_s + p.action_lag_s for p in PHASES])

    for index, (common_t, base) in enumerate(zip(common_frame_times, colors)):
        image = np.empty((height, width, 3), dtype=np.int16)
        frame_base = np.asarray(base, dtype=np.int16) + np.asarray(camera.color_offset)
        image[:] = frame_base
        image[floor_mask] += np.asarray((16, 14, 12), dtype=np.int16)
        image[stripe_mask] += np.asarray((8, 8, 6), dtype=np.int16)

        # A moving scene element makes the frames resemble a real recording
        # while keeping the synthetic data small and deterministic.
        cx = int((0.17 * width + 2.1 * common_t) % max(width - 8, 1))
        cy = int(0.58 * height)
        image[cy : cy + 5, cx : cx + 4] += np.asarray((28, 26, 22), dtype=np.int16)

        bx, by = camera.beacon_xy
        image[by : by + 4, bx : bx + 4] = np.asarray((35, 35, 35), dtype=np.int16)
        phase_index = int(np.searchsorted(action_times, common_t, side="right"))
        if phase_index > 0:
            since_action = common_t - action_times[phase_index - 1]
            if 0.0 <= since_action < 0.24:
                image[by : by + 4, bx : bx + 4] = np.asarray((245, 245, 225), dtype=np.int16)
            else:
                color = np.asarray(PHASES[phase_index - 1].color, dtype=np.int16)
                image[by : by + 4, bx : bx + 4] = np.clip(color + 85, 0, 255)

        noise = rng.integers(-2, 3, size=image.shape, dtype=np.int16)
        frames[index] = np.clip(image + noise, 0, 255).astype(np.uint8)
    return frames


def _timestamp_arrays(camera: CameraSpec) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    intercept = camera.record_start_s - camera.clock_rate * camera.local_start_s
    nominal_count = (
        int(np.floor((camera.record_end_s - camera.record_start_s) / camera.clock_rate * camera.fps))
        + 2
    )
    frame_index = np.arange(nominal_count, dtype=np.int64)
    local_times = camera.local_start_s + frame_index.astype(np.float64) / camera.fps
    common_times = intercept + camera.clock_rate * local_times
    keep = (common_times >= camera.record_start_s) & (common_times <= camera.record_end_s)
    for start, end in camera.drop_intervals_s:
        keep &= ~((common_times >= start) & (common_times < end))
    return local_times[keep], common_times[keep], frame_index[keep]


def _camera_intercept(camera: CameraSpec) -> float:
    return camera.record_start_s - camera.clock_rate * camera.local_start_s


def _truth_nearest_frame(
    local_times: np.ndarray,
    common_times: np.ndarray,
    boundary_s: float,
) -> dict[str, Any] | None:
    if local_times.size == 0:
        return None
    index = int(np.argmin(np.abs(common_times - boundary_s)))
    return {
        "frame_index": index,
        "local_time_s": round(float(local_times[index]), 6),
        "common_time_s": round(float(common_times[index]), 6),
        "distance_s": round(float(abs(common_times[index] - boundary_s)), 6),
    }


def _truth_action_frame(
    local_times: np.ndarray,
    common_times: np.ndarray,
    action_s: float,
) -> dict[str, Any] | None:
    if local_times.size == 0:
        return None
    index = int(np.searchsorted(common_times, action_s, side="left"))
    if index >= local_times.size:
        index = local_times.size - 1
    return {
        "frame_index": index,
        "local_time_s": round(float(local_times[index]), 6),
        "common_time_s": round(float(common_times[index]), 6),
        "lag_from_action_s": round(float(common_times[index] - action_s), 6),
    }


def generate_project(
    output_dir: str | Path,
    seed: int = 20261130,
    force: bool = False,
) -> dict[str, Any]:
    """Generate a complete drill project and return its manifest."""

    root = Path(output_dir)
    if root.exists() and any(root.iterdir()):
        if not force:
            raise FileExistsError(
                f"{root} is not empty; pass --force to replace the sample project"
            )
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)

    master_sequence = np.random.SeedSequence(seed)
    camera_sequences = master_sequence.spawn(len(CAMERAS) + 1)
    camera_state: dict[str, dict[str, Any]] = {}
    manifest_cameras: list[dict[str, Any]] = []
    truth_cameras: dict[str, dict[str, Any]] = {}

    for index, camera in enumerate(CAMERAS):
        rng = np.random.default_rng(camera_sequences[index])
        local_times, common_times, source_indices = _timestamp_arrays(camera)
        frames = _make_frames(camera, common_times, rng)
        stem = Path("cameras") / camera.camera_id
        frames_path = root / stem / "frames.npy"
        timestamps_path = root / stem / "timestamps_s.npy"
        audio_path = root / stem / "audio.wav"
        frames_path.parent.mkdir(parents=True, exist_ok=True)
        np.save(frames_path, frames)
        np.save(timestamps_path, local_times.astype(np.float64))

        audio_local_start = camera.local_start_s
        audio_count = int(
            np.floor(
                (camera.record_end_s - camera.record_start_s)
                / camera.clock_rate
                * camera.audio_sample_rate
            )
        )
        audio_local_times = audio_local_start + np.arange(audio_count) / camera.audio_sample_rate
        audio_common_times = _camera_intercept(camera) + camera.clock_rate * audio_local_times
        audio = _render_audio(
            camera.audio_sample_rate,
            audio_local_times,
            audio_common_times,
            rng,
            camera.audio_noise,
            camera.drop_intervals_s,
        )
        _write_wav(audio_path, audio, camera.audio_sample_rate)

        camera_state[camera.camera_id] = {
            "local_times": local_times,
            "common_times": common_times,
            "source_indices": source_indices,
            "intercept": _camera_intercept(camera),
        }
        frame_period = 1.0 / camera.fps
        manifest_cameras.append(
            {
                "id": camera.camera_id,
                "role": camera.role,
                "zone": camera.zone,
                "width": camera.width,
                "height": camera.height,
                "fps": camera.fps,
                "start_timestamp_s": round(camera.local_start_s, 6),
                "timestamps_file": str(timestamps_path.relative_to(root)),
                "frames_file": str(frames_path.relative_to(root)),
                "audio_file": str(audio_path.relative_to(root)),
                "audio_sample_rate": camera.audio_sample_rate,
                "audio_channels": 1,
                "frame_count": int(local_times.size),
                "nominal_frame_period_s": round(frame_period, 9),
            }
        )

        coverage_intervals: list[dict[str, float]] = []
        segment_start = float(common_times[0])
        previous = float(common_times[0])
        for value in common_times[1:]:
            current = float(value)
            if current - previous > max(0.32, 2.8 * frame_period):
                coverage_intervals.append(
                    {
                        "start_s": round(segment_start, 6),
                        "end_s": round(previous + frame_period, 6),
                    }
                )
                segment_start = current
            previous = current
        coverage_intervals.append(
            {
                "start_s": round(segment_start, 6),
                "end_s": round(min(previous + frame_period, camera.record_end_s), 6),
            }
        )
        truth_cameras[camera.camera_id] = {
            "clock": {
                "intercept_s": round(_camera_intercept(camera), 9),
                "rate_ratio": camera.clock_rate,
            },
            "record_start_s": camera.record_start_s,
            "record_end_s": camera.record_end_s,
            "coverage_intervals_s": coverage_intervals,
            "dropped_frame_intervals_s": [
                {"start_s": start, "end_s": end, "kind": "dropped_frames"}
                for start, end in camera.drop_intervals_s
            ],
            "start_delay_s": round(max(0.0, camera.record_start_s - ANALYSIS_START_S), 6),
            "end_shortfall_s": round(max(0.0, ANALYSIS_END_S - camera.record_end_s), 6),
            "frames": {
                "count": int(local_times.size),
                "first_common_s": round(float(common_times[0]), 6),
                "last_common_s": round(float(common_times[-1]), 6),
            },
        }

    reference_rng = np.random.default_rng(camera_sequences[-1])
    reference_count = int(REFERENCE_DURATION_S * REFERENCE_SAMPLE_RATE)
    reference_times = np.arange(reference_count, dtype=np.float64) / REFERENCE_SAMPLE_RATE
    reference_audio = _render_audio(
        REFERENCE_SAMPLE_RATE,
        reference_times,
        reference_times,
        reference_rng,
        0.010,
    )
    reference_path = root / "reference" / "body_recorder.wav"
    _write_wav(reference_path, reference_audio, REFERENCE_SAMPLE_RATE)

    installations: list[dict[str, Any]] = []
    for camera in CAMERAS:
        installations.append(
            {
                "camera_id": camera.camera_id,
                "zone": camera.zone,
                "mount": (
                    "固定三脚架"
                    if camera.role == "fixed"
                    else "随行记录仪（胸前）"
                ),
                "phase_priority": camera.priority,
            }
        )

    phases_manifest: list[dict[str, Any]] = []
    true_boundaries = [p.true_start_s for p in PHASES]
    for index, phase in enumerate(PHASES):
        end_s = PHASES[index + 1].true_start_s if index + 1 < len(PHASES) else ANALYSIS_END_S
        phases_manifest.append(
            {
                "id": phase.phase_id,
                "name": phase.name,
                "expected_start_s": phase.expected_start_s,
                "expected_end_s": phase.expected_end_s,
                "installation": phase.installation,
                "preferred_camera": phase.preferred_camera,
                "true_start_s": phase.true_start_s,
                "true_end_s": end_s,
                "action_start_s": phase.true_start_s + phase.action_lag_s,
            }
        )

    manifest = {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "project_id": f"evac-drill-{seed}",
        "seed": seed,
        "created_by": "drill_timeline.generator",
        "session": {
            "name": "高层建筑疏散演练",
            "analysis_start_s": ANALYSIS_START_S,
            "analysis_end_s": ANALYSIS_END_S,
            "common_time_basis": "session seconds, reference recorder clock",
            "reference_recorder_id": "body_recorder",
        },
        "cameras": manifest_cameras,
        "installed_cameras": installations,
        "reference_recorder": {
            "id": "body_recorder",
            "pcm_file": str(reference_path.relative_to(root)),
            "sample_rate": REFERENCE_SAMPLE_RATE,
            "channels": 1,
            "start_timestamp_s": 0.0,
        },
        "script": {
            "phases": [
                {
                    "id": item["id"],
                    "name": item["name"],
                    "expected_start_s": item["expected_start_s"],
                    "expected_end_s": item["expected_end_s"],
                    "installation": item["installation"],
                }
                for item in phases_manifest
            ]
        },
        "audio_cue_profiles": [
            {
                "kind": kind,
                "frequency_hz": frequency,
                "duration_s": duration,
                "label": label,
            }
            for _, frequency, duration, kind, label in CUE_SPECS
        ],
        "truth_file": "ground_truth.json",
    }

    truth: dict[str, Any] = {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "seed": seed,
        "analysis_window_s": {"start_s": ANALYSIS_START_S, "end_s": ANALYSIS_END_S},
        "clock": {
            camera_id: details["clock"] for camera_id, details in truth_cameras.items()
        },
        "phases": [],
        "camera_coverage": truth_cameras,
        "audio_cues": [
            {
                "time_s": cue_time,
                "frequency_hz": frequency,
                "duration_s": duration,
                "kind": kind,
                "label": label,
            }
            for cue_time, frequency, duration, kind, label in CUE_SPECS
        ],
        "preferred_camera_by_phase": {
            phase.phase_id: phase.preferred_camera for phase in PHASES
        },
    }
    for phase in PHASES:
        phase_index = PHASES.index(phase)
        phase_end_s = (
            PHASES[phase_index + 1].true_start_s
            if phase_index + 1 < len(PHASES)
            else ANALYSIS_END_S
        )
        boundary_frames: dict[str, Any] = {}
        end_frames: dict[str, Any] = {}
        action_frames: dict[str, Any] = {}
        for camera in CAMERAS:
            state = camera_state[camera.camera_id]
            nearest = _truth_nearest_frame(
                state["local_times"], state["common_times"], phase.true_start_s
            )
            if nearest is not None:
                boundary_frames[camera.camera_id] = nearest
            nearest_end = _truth_nearest_frame(
                state["local_times"], state["common_times"], phase_end_s
            )
            if nearest_end is not None:
                end_frames[camera.camera_id] = nearest_end
            action_frame = _truth_action_frame(
                state["local_times"],
                state["common_times"],
                phase.true_start_s + phase.action_lag_s,
            )
            if action_frame is not None:
                action_frames[camera.camera_id] = action_frame
        truth["phases"].append(
            {
                "id": phase.phase_id,
                "name": phase.name,
                "true_start_s": phase.true_start_s,
                "true_end_s": phase_end_s,
                "cue_time_s": phase.true_start_s,
                "action_start_s": phase.true_start_s + phase.action_lag_s,
                "boundary_frames": boundary_frames,
                "end_frames": end_frames,
                "action_frames": action_frames,
            }
        )
    truth["true_boundary_times_s"] = true_boundaries + [ANALYSIS_END_S]

    _json_dump(root / "project.json", manifest)
    _json_dump(root / "ground_truth.json", truth)
    _json_dump(
        root / "sample_index.json",
        {
            "project_file": "project.json",
            "truth_file": "ground_truth.json",
            "camera_count": len(CAMERAS),
            "frame_count_total": sum(
                int(camera_state[c.camera_id]["local_times"].size) for c in CAMERAS
            ),
            "analysis_window_s": {
                "start_s": ANALYSIS_START_S,
                "end_s": ANALYSIS_END_S,
            },
        },
    )
    return manifest

