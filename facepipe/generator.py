"""Deterministic, network-free synthetic facial animation sample generator."""

from __future__ import annotations

import argparse
import json
import math
import wave
from pathlib import Path
from typing import Any, Callable

import numpy as np

from .audio import (
    analyze_audio,
    build_condition_vectors,
    load_audio_tracks,
    load_emotion,
)
from .bind import check_all_frames, load_constraints
from .collision import UniformGridDetector
from .motion import drive_pose
from .rig import load_mesh_and_rig, skin_sequence
from .util import write_json

DEFAULT_SEED = 20261204
DEFAULT_HOP_SECONDS = 0.04
DEFAULT_TOLERANCE = 0.18
AUDIO_SECONDS = 6.6
AUDIO_RATE = 16000


def _face_z(x: float, y: float) -> float:
    return (
        0.240
        - 0.170 * (x / 0.70) ** 2
        - 0.080 * ((y - 0.02) / 0.82) ** 2
        + 0.045 * math.exp(-((x / 0.095) ** 2 + ((y - 0.14) / 0.19) ** 2))
        + 0.006 * math.sin(7.0 * x) * math.cos(5.0 * y)
    )


def _append_grid(
    vertices: list[list[float]],
    triangles: list[list[int]],
    vertex_regions: list[str],
    triangle_regions: list[str],
    xs: np.ndarray,
    ys: np.ndarray,
    z_function: Callable[[float, float], float],
    triangle_region: Callable[[float, float], str],
    vertex_region: str | Callable[[float, float], str],
) -> None:
    base = len(vertices)
    nx = len(xs)
    for y in ys:
        for x in xs:
            vertices.append([float(x), float(y), float(z_function(float(x), float(y)))])
            vertex_regions.append(
                vertex_region(float(x), float(y))
                if callable(vertex_region)
                else str(vertex_region)
            )
    for row in range(len(ys) - 1):
        for column in range(nx - 1):
            a = base + row * nx + column
            b = a + 1
            c = a + nx
            d = c + 1
            triangles.extend([[a, c, b], [b, c, d]])
            centroid_x = 0.25 * (xs[column] + xs[column + 1] + xs[column] + xs[column + 1])
            centroid_y = 0.25 * (ys[row] + ys[row] + ys[row + 1] + ys[row + 1])
            region = triangle_region(float(centroid_x), float(centroid_y))
            triangle_regions.extend([region, region])


def build_mesh() -> dict[str, Any]:
    vertices: list[list[float]] = []
    triangles: list[list[int]] = []
    vertex_regions: list[str] = []
    triangle_regions: list[str] = []

    def face_triangle_region(x: float, y: float) -> str:
        if y < -0.36:
            return "chin"
        if -0.34 < y < 0.20 and x < 0.0:
            return "cheek_L"
        if -0.34 < y < 0.20 and x > 0.0:
            return "cheek_R"
        if y > 0.28 and x < -0.10:
            return "brow_L"
        if y > 0.28 and x > 0.10:
            return "brow_R"
        return "face"

    _append_grid(
        vertices,
        triangles,
        vertex_regions,
        triangle_regions,
        np.linspace(-0.70, 0.70, 17),
        np.linspace(0.80, -0.82, 21),
        _face_z,
        face_triangle_region,
        "face",
    )
    _append_grid(
        vertices,
        triangles,
        vertex_regions,
        triangle_regions,
        np.linspace(-0.40, -0.06, 6),
        np.linspace(-0.20, 0.07, 5),
        lambda x, y: _face_z(x, y) + 0.062,
        lambda x, y: "corner_L",
        "corner_L",
    )
    _append_grid(
        vertices,
        triangles,
        vertex_regions,
        triangle_regions,
        np.linspace(0.06, 0.40, 6),
        np.linspace(-0.20, 0.07, 5),
        lambda x, y: _face_z(x, y) + 0.062,
        lambda x, y: "corner_R",
        "corner_R",
    )
    _append_grid(
        vertices,
        triangles,
        vertex_regions,
        triangle_regions,
        np.linspace(-0.20, 0.20, 11),
        np.linspace(-0.40, -0.24, 4),
        lambda x, y: _face_z(x, y) + 0.052,
        lambda x, y: "lower_lip",
        "lower_lip",
    )
    _append_grid(
        vertices,
        triangles,
        vertex_regions,
        triangle_regions,
        np.linspace(-0.54, -0.12, 5),
        np.linspace(0.34, 0.50, 4),
        lambda x, y: _face_z(x, y) + 0.030,
        lambda x, y: "brow_L",
        "brow_L",
    )
    _append_grid(
        vertices,
        triangles,
        vertex_regions,
        triangle_regions,
        np.linspace(0.12, 0.54, 5),
        np.linspace(0.34, 0.50, 4),
        lambda x, y: _face_z(x, y) + 0.030,
        lambda x, y: "brow_R",
        "brow_R",
    )
    return {
        "format": "facepipe.mesh.v1",
        "vertices": vertices,
        "triangles": triangles,
        "vertex_regions": vertex_regions,
        "triangle_regions": triangle_regions,
    }


def build_rig() -> dict[str, Any]:
    return {
        "format": "facepipe.rig.v1",
        "coordinate_system": "x=right, y=up, z=front",
        "euler_order": "Rz @ Ry @ Rx (extrinsic xyz degrees)",
        "joints": [
            {"name": "root", "parent": None, "position": [0.0, 0.0, 0.0], "influence_radius": 0.6},
            {"name": "head", "parent": "root", "position": [0.0, 0.10, 0.0], "influence_radius": 0.55},
            {"name": "jaw", "parent": "head", "position": [0.0, -0.18, 0.02], "influence_radius": 0.42},
            {"name": "chin", "parent": "jaw", "position": [0.0, -0.42, 0.05], "influence_radius": 0.30},
            {
                "name": "corner_L",
                "parent": "head",
                "position": [-0.40, -0.12, 0.236],
                "influence_radius": 0.22,
            },
            {
                "name": "corner_R",
                "parent": "head",
                "position": [0.40, -0.12, 0.236],
                "influence_radius": 0.22,
            },
            {
                "name": "brow_L",
                "parent": "head",
                "position": [-0.34, 0.44, 0.18],
                "influence_radius": 0.25,
            },
            {
                "name": "brow_R",
                "parent": "head",
                "position": [0.34, 0.44, 0.18],
                "influence_radius": 0.25,
            },
        ],
    }


def build_constraints() -> dict[str, Any]:
    return {
        "format": "facepipe.bind.v1",
        "units": "degrees",
        "joint_limits": {
            "root": {"x": [-1.0, 1.0], "y": [-1.0, 1.0], "z": [-1.0, 1.0]},
            "head": {"x": [-6.0, 6.0], "y": [-6.0, 6.0], "z": [-6.0, 6.0]},
            "jaw": {"x": [-4.0, 28.0], "y": [-2.0, 2.0], "z": [-2.0, 2.0]},
            "chin": {"x": [-5.0, 12.0], "y": [-2.0, 2.0], "z": [-2.0, 2.0]},
            "corner_L": {"x": [-2.0, 2.0], "y": [0.0, 12.0], "z": [-2.0, 2.0]},
            "corner_R": {"x": [-2.0, 2.0], "y": [-12.0, 0.0], "z": [-2.0, 2.0]},
            "brow_L": {"x": [-14.0, 14.0], "y": [-3.0, 3.0], "z": [-3.0, 3.0]},
            "brow_R": {"x": [-14.0, 14.0], "y": [-3.0, 3.0], "z": [-3.0, 3.0]},
        },
        "coupling": [
            {
                "id": "smile_left_jaw_link",
                "target_joint": "corner_L",
                "target_axis": "y",
                "source_joint": "jaw",
                "source_axis": "x",
                "op": "le",
                "scale": 0.35,
                "offset": 3.0,
            },
            {
                "id": "smile_right_jaw_link",
                "target_joint": "corner_R",
                "target_axis": "y",
                "source_joint": "jaw",
                "source_axis": "x",
                "op": "ge",
                "scale": -0.35,
                "offset": -3.0,
            },
            {
                "id": "chin_follows_jaw",
                "target_joint": "chin",
                "target_axis": "x",
                "source_joint": "jaw",
                "source_axis": "x",
                "op": "le",
                "scale": 0.40,
                "offset": 3.0,
            },
        ],
    }


def _write_wav(path: Path, samples: np.ndarray, sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = np.rint(clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm.tobytes())


def build_audio(seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.Generator(np.random.PCG64(seed))
    sample_count = int(round(AUDIO_SECONDS * AUDIO_RATE))
    times = np.arange(sample_count, dtype=np.float64) / AUDIO_RATE

    dialogue = np.zeros(sample_count, dtype=np.float64)
    phrase_centers = [0.55, 1.25, 2.45, 3.15, 3.85, 4.55, 5.25, 5.85]
    for phrase_id, center_value in enumerate(phrase_centers):
        width = 0.34 + 0.04 * (phrase_id % 3)
        gate = np.clip(1.0 - np.abs(times - center_value) / width, 0.0, 1.0)
        gate = np.sin(0.5 * math.pi * gate) ** 2
        f0 = 118.0 + 19.0 * math.sin(phrase_id * 1.37) + 7.0 * np.sin(2.0 * math.pi * 2.1 * times)
        phase = 2.0 * math.pi * np.cumsum(f0) / AUDIO_RATE
        voiced = (
            0.45 * np.sin(phase)
            + 0.24 * np.sin(2.0 * phase + 0.3)
            + 0.13 * np.sin(3.0 * phase + 1.1)
        )
        dialogue += 0.10 * gate * voiced
    dialogue += 0.003 * rng.normal(size=sample_count)

    laugh = np.zeros(sample_count, dtype=np.float64)
    burst_starts = np.arange(1.75, 5.25, 0.32)
    for burst_id, start_value in enumerate(burst_starts):
        duration = 0.22 if burst_id % 2 == 0 else 0.18
        local = times - start_value
        mask = (local >= 0.0) & (local <= duration)
        gate = np.sin(0.5 * math.pi * np.clip(local / duration, 0.0, 1.0)) ** 2
        f0 = 235.0 + 26.0 * math.sin(burst_id * 0.91) + 14.0 * local
        phase = 2.0 * math.pi * np.cumsum(f0) / AUDIO_RATE
        burst = (
            0.44 * np.sin(phase)
            + 0.21 * np.sin(2.0 * phase + 0.8)
            + 0.12 * np.sin(3.0 * phase + 0.2)
            + 0.06 * np.sin(5.0 * phase + 1.3)
        )
        laugh += np.where(mask, 0.36 * gate * burst, 0.0)
    laugh += 0.0025 * rng.normal(size=sample_count)
    return dialogue, laugh


def build_emotions() -> dict[str, Any]:
    return {
        "format": "facepipe.emotions.v1",
        "profiles": {
            "neutral": {"valence": 0.0, "arousal": 0.08},
            "laugh": {"valence": 0.88, "arousal": 0.95},
            "amused": {"valence": 0.55, "arousal": 0.55},
            "speak": {"valence": 0.12, "arousal": 0.32},
        },
        "segments": [
            {"start_sec": 0.00, "end_sec": 0.72, "label": "neutral", "intensity": 0.02},
            {"start_sec": 0.72, "end_sec": 1.55, "label": "speak", "intensity": 0.22},
            {"start_sec": 1.55, "end_sec": 2.15, "label": "laugh", "intensity": 0.58},
            {"start_sec": 2.15, "end_sec": 2.95, "label": "laugh", "intensity": 0.90},
            {"start_sec": 2.95, "end_sec": 3.92, "label": "laugh", "intensity": 0.99},
            {"start_sec": 3.92, "end_sec": 4.68, "label": "laugh", "intensity": 0.82},
            {"start_sec": 4.68, "end_sec": 5.36, "label": "amused", "intensity": 0.42},
            {"start_sec": 5.36, "end_sec": 6.60, "label": "speak", "intensity": 0.18},
        ],
    }


def build_sample_metadata(seed: int, hop_seconds: float, tolerance: float) -> dict[str, Any]:
    return {
        "format": "facepipe.sample.v1",
        "seed": seed,
        "default_frame_shift_seconds": hop_seconds,
        "default_tolerance": tolerance,
        "audio_manifest": "audio/manifest.json",
        "mesh": "mesh.json",
        "rig": "rig.json",
        "bind_constraints": "bind_constraints.json",
        "emotions": "emotions.json",
        "truth": "truth.json",
        "expected_frame_rate": 1.0 / hop_seconds,
        "condition_schema": {
            "names": [
                "combined_energy",
                "f0_norm",
                "valence",
                "arousal",
                "intensity",
                "track:dialogue",
                "track:laugh",
            ],
            "frame_shift_seconds": hop_seconds,
            "emotion_weight_rule": (
                "per-frame intensity is the script segment intensity; profile valence/arousal "
                "are mapped directly into the control vector, and track energies are "
                "RMS/energy_reference clipped to [0,1]"
            ),
        },
        "drive_parameters": {
            "jaw_base": 3.0,
            "jaw_laugh_gain": 58.0,
            "jaw_intensity_gain": 2.0,
            "jaw_oscillation": 0.8,
            "chin_base": 1.0,
            "chin_laugh_gain": 8.0,
            "corner_base": 0.0,
            "corner_gain": 29.0,
            "corner_intensity_gain": 1.2,
            "corner_oscillation": 0.7,
            "brow_gain": 9.0,
            "brow_oscillation": 1.0,
            "head_gain": 2.8,
        },
    }


def _default_truth_paths(sample_dir: Path) -> list[str]:
    return [
        "mesh.json",
        "rig.json",
        "bind_constraints.json",
        "audio/manifest.json",
        "audio/dialogue.wav",
        "audio/laugh.wav",
        "emotions.json",
        "sample.json",
    ]


def generate_sample(output_dir: Path, seed: int = DEFAULT_SEED, hop_seconds: float = DEFAULT_HOP_SECONDS) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    sample = build_sample_metadata(seed, hop_seconds, DEFAULT_TOLERANCE)
    mesh = build_mesh()
    rig = build_rig()
    constraints = build_constraints()
    emotions = build_emotions()
    dialogue, laugh = build_audio(seed)
    write_json(output_dir / "mesh.json", mesh)
    write_json(output_dir / "rig.json", rig)
    write_json(output_dir / "bind_constraints.json", constraints)
    write_json(output_dir / "emotions.json", emotions)
    write_json(output_dir / "sample.json", sample)
    _write_wav(output_dir / "audio" / "dialogue.wav", dialogue, AUDIO_RATE)
    _write_wav(output_dir / "audio" / "laugh.wav", laugh, AUDIO_RATE)
    write_json(
        output_dir / "audio" / "manifest.json",
        {
            "format": "facepipe.audio.v1",
            "sample_rate": AUDIO_RATE,
            "window_seconds": 0.08,
            "energy_reference": 0.16,
            "f0_min_hz": 70.0,
            "f0_max_hz": 380.0,
            "tracks": [
                {"name": "dialogue", "path": "dialogue.wav", "gain": 1.0, "role": "speech"},
                {"name": "laugh", "path": "laugh.wav", "gain": 1.0, "role": "laugh"},
            ],
        },
    )

    mesh_data, loaded_rig = load_mesh_and_rig(output_dir / "mesh.json", output_dir / "rig.json")
    loaded_constraints = load_constraints(output_dir / "bind_constraints.json", loaded_rig.joint_names)
    tracks, audio_manifest = load_audio_tracks(output_dir / "audio", output_dir / "audio" / "manifest.json")
    analysis = analyze_audio(
        tracks, audio_manifest, frame_shift_seconds=hop_seconds
    )
    _, frame_emotions = load_emotion(output_dir / "emotions.json", analysis.times)
    conditions, _ = build_condition_vectors(analysis, frame_emotions)
    condition_names = list(sample["condition_schema"]["names"])
    raw_curves, root_translations = drive_pose(
        conditions,
        condition_names,
        loaded_rig.joint_names,
        drive_parameters=sample["drive_parameters"],
    )
    deformed = skin_sequence(
        np.asarray(mesh_data["vertices"], dtype=np.float64),
        loaded_rig,
        raw_curves,
        root_translations,
    )
    detector = UniformGridDetector(
        np.asarray(mesh_data["vertices"], dtype=np.float64),
        np.asarray(mesh_data["triangles"], dtype=np.int64),
        list(mesh_data["triangle_regions"]),
    )
    intersections = detector.detect_sequence(deformed)
    violations = check_all_frames(raw_curves, loaded_rig.joint_names, loaded_constraints)
    overshoot_frames = sorted({int(item["frame"]) for item in violations})
    intersection_frames = sorted({frame for frame, items in enumerate(intersections) if items})
    truth = {
        "format": "facepipe.truth.v1",
        "seed": seed,
        "frame_shift_seconds": analysis.frame_shift_seconds,
        "frame_count": analysis.frame_count,
        "sample_rate": analysis.sample_rate,
        "truth_generation_note": (
            "Generated independently from the sample design and stored for external checks; "
            "the run command never reads this file."
        ),
        "overshoot_frames": overshoot_frames,
        "intersection_frames": intersection_frames,
        "overlap_frames": sorted(set(overshoot_frames).intersection(intersection_frames)),
        "overshoot_details": violations,
        "intersections": [
            item.as_dict() for frame_items in intersections for item in frame_items
        ],
        "required_input_files": _default_truth_paths(output_dir),
        "expected": {
            "raw_has_overshoot": bool(overshoot_frames),
            "raw_has_intersections": bool(intersection_frames),
            "corrected_overshoot_count": 0,
            "corrected_intersection_count": 0,
        },
    }
    write_json(output_dir / "truth.json", truth)
    return {
        "sample_dir": str(output_dir),
        "seed": seed,
        "frame_count": analysis.frame_count,
        "overshoot_frame_count": len(overshoot_frames),
        "intersection_frame_count": len(intersection_frames),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m facepipe.generator",
        description="Generate deterministic facial animation sample inputs.",
    )
    parser.add_argument("--output-dir", required=True, help="directory for generated sample files")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--frame-shift", type=float, default=DEFAULT_HOP_SECONDS)
    args = parser.parse_args(argv)
    summary = generate_sample(Path(args.output_dir), args.seed, args.frame_shift)
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
