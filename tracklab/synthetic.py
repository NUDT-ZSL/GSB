from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .util import normalize, read_json, write_json


FEATURE_DIM = 16
FPS = 24
FRAME_WIDTH = 1280
FRAME_HEIGHT = 720


@dataclass(frozen=True)
class TargetPlan:
    target_id: str
    subject_id: str
    start: tuple[float, float]
    velocity: tuple[float, float]
    size: tuple[float, float]
    missing_frames: tuple[int, ...] = ()
    occlusion: tuple[int, int] | None = None
    drift_scale: float = 0.12
    drift_toward_subject: str | None = None
    drift_toward_amount: float = 0.0


@dataclass(frozen=True)
class ShotPlan:
    shot_id: str
    order: int
    frame_count: int
    targets: tuple[TargetPlan, ...]


SHOT_PLANS: tuple[ShotPlan, ...] = (
    ShotPlan(
        "S01",
        1,
        32,
        (
            TargetPlan("A", "SUBJ_A", (170, 298), (28, 2.0), (92, 176), (13,), None, 0.10),
            TargetPlan("B", "SUBJ_B", (1104, 334), (-27, 3.8), (90, 168), (7,), None, 0.12),
            TargetPlan("C", "SUBJ_C", (312, 592), (21, -1.8), (76, 148), (21,), None, 0.08),
        ),
    ),
    ShotPlan(
        "S02",
        2,
        30,
        (
            TargetPlan("A", "SUBJ_A", (218, 348), (26, -1.2), (94, 180), (5,), (8, 18), 0.22),
            TargetPlan(
                "B",
                "SUBJ_B",
                (1084, 386),
                (-25, 2.2),
                (88, 170),
                (19,),
                None,
                0.16,
                "SUBJ_A",
                0.35,
            ),
            TargetPlan("C", "SUBJ_C", (300, 138), (22, 3.0), (78, 150), (11,), None, 0.10),
        ),
    ),
    ShotPlan(
        "S03",
        3,
        29,
        (
            TargetPlan("A", "SUBJ_A", (1022, 356), (-27, 1.4), (92, 178), (9,), None, 0.42),
            TargetPlan("B", "SUBJ_B", (412, 556), (18, -1.0), (86, 166), (18,), None, 0.20),
            TargetPlan("C", "SUBJ_C", (218, 330), (25, 3.2), (78, 150), (12,), None, 0.18),
            TargetPlan("E", "SUBJ_E", (854, 646), (-17, -1.2), (72, 142), (4,), None, 0.13),
        ),
    ),
)


def _orthogonal_direction(base: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    candidate = rng.normal(size=base.size)
    candidate -= np.dot(candidate, base) * base
    return normalize(candidate)


def _library(seed: int) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    subject_a = normalize(rng.normal(size=FEATURE_DIM))
    direction_b = _orthogonal_direction(subject_a, rng)
    subject_b = normalize(0.86 * subject_a + math.sqrt(1.0 - 0.86**2) * direction_b)
    direction_c = _orthogonal_direction(subject_a, rng)
    direction_c -= np.dot(direction_c, subject_b) * subject_b
    subject_c = normalize(direction_c)
    direction_d = _orthogonal_direction(subject_c, rng)
    direction_d -= np.dot(direction_d, subject_a) * subject_a
    direction_d -= np.dot(direction_d, subject_b) * subject_b
    subject_d = normalize(direction_d)
    direction_e = _orthogonal_direction(subject_d, rng)
    direction_e -= np.dot(direction_e, subject_a) * subject_a
    direction_e -= np.dot(direction_e, subject_b) * subject_b
    direction_e -= np.dot(direction_e, subject_c) * subject_c
    subject_e = normalize(direction_e)
    return {
        "schema_version": 1,
        "version": f"lib-{seed}-v1",
        "feature_dim": FEATURE_DIM,
        "metric": "cosine",
        "subjects": [
            {
                "subject_id": "SUBJ_A",
                "display_name": "主角 A",
                "feature": subject_a.tolist(),
            },
            {
                "subject_id": "SUBJ_B",
                "display_name": "相似干扰 B",
                "feature": subject_b.tolist(),
                "notes": "与 SUBJ_A 的余弦相似度约为 0.86",
            },
            {
                "subject_id": "SUBJ_C",
                "display_name": "配角 C",
                "feature": subject_c.tolist(),
            },
            {
                "subject_id": "SUBJ_D",
                "display_name": "库内未出现对象 D",
                "feature": subject_d.tolist(),
            },
            {
                "subject_id": "SUBJ_E",
                "display_name": "仅第三镜出现对象 E",
                "feature": subject_e.tolist(),
                "notes": "用于验证特征库局部变更的增量重算范围",
            },
        ],
    }


def _feature_for_frame(
    base: np.ndarray,
    drift: np.ndarray,
    frame_index: int,
    target: TargetPlan,
    crossing: bool,
    rng: np.random.Generator,
) -> list[float]:
    phase = (sum(ord(character) for character in target.target_id) % 17) * 0.37
    oscillation = 0.024 * math.sin(frame_index * 0.41 + phase)
    feature = base + drift + oscillation + rng.normal(scale=0.018, size=FEATURE_DIM)
    if crossing:
        crossing_noise = rng.normal(scale=0.49, size=FEATURE_DIM)
        crossing_noise -= np.dot(crossing_noise, normalize(feature)) * normalize(feature)
        feature += crossing_noise
    return normalize(feature).tolist()


def _positions(plan: ShotPlan) -> list[dict[str, tuple[float, float]]]:
    frames: list[dict[str, tuple[float, float]]] = []
    for frame_index in range(plan.frame_count):
        positions = {
            target.target_id: (
                target.start[0] + target.velocity[0] * frame_index,
                target.start[1] + target.velocity[1] * frame_index,
            )
            for target in plan.targets
        }
        frames.append(positions)
    return frames


def _shot_payload(
    plan: ShotPlan,
    global_start: int,
    start_time: float,
    library: dict[str, Any],
    rng: np.random.Generator,
) -> dict[str, Any]:
    base_by_subject = {
        subject["subject_id"]: normalize(subject["feature"])
        for subject in library["subjects"]
    }
    positions = _positions(plan)
    drift_by_target: dict[str, np.ndarray] = {}
    for target in plan.targets:
        base = base_by_subject[target.subject_id]
        drift_by_target[target.target_id] = (
            _orthogonal_direction(base, rng) * target.drift_scale
        )
        if target.drift_toward_subject and target.drift_toward_amount:
            drift_by_target[target.target_id] = (
                drift_by_target[target.target_id]
                + target.drift_toward_amount
                * base_by_subject[target.drift_toward_subject]
            )

    frames: list[dict[str, Any]] = []
    for frame_index in range(plan.frame_count):
        observations: list[dict[str, Any]] = []
        current_positions = positions[frame_index]
        for target in plan.targets:
            if target.occlusion and target.occlusion[0] <= frame_index <= target.occlusion[1]:
                continue
            if frame_index in target.missing_frames:
                continue

            center_x, center_y = current_positions[target.target_id]
            crossing = False
            for other in plan.targets:
                if other.target_id == target.target_id:
                    continue
                if other.occlusion and other.occlusion[0] <= frame_index <= other.occlusion[1]:
                    continue
                other_x, other_y = current_positions[other.target_id]
                if math.hypot(center_x - other_x, center_y - other_y) < 118:
                    crossing = True
                    break

            width = target.size[0] + float(rng.normal(scale=1.8))
            height = target.size[1] + float(rng.normal(scale=1.8))
            jitter_x = float(rng.normal(scale=1.5))
            jitter_y = float(rng.normal(scale=1.5))
            x = center_x - width / 2.0 + jitter_x
            y = center_y - height / 2.0 + jitter_y
            bbox = [round(x, 2), round(y, 2), round(width, 2), round(height, 2)]
            feature = _feature_for_frame(
                base_by_subject[target.subject_id],
                drift_by_target[target.target_id],
                frame_index,
                target,
                crossing,
                rng,
            )
            observations.append(
                {
                    "candidate_id": "",
                    "bbox": bbox,
                    "score": round(float(rng.uniform(0.82, 0.985)), 4),
                    "feature": [round(value, 6) for value in feature],
                    "_gt_subject": target.subject_id,
                    "_gt_target": target.target_id,
                }
            )

        rng.shuffle(observations)
        for candidate_index, observation in enumerate(observations):
            observation["candidate_id"] = (
                f"{plan.shot_id}-F{frame_index:03d}-C{candidate_index:02d}"
            )

        frames.append(
            {
                "frame_id": f"{plan.shot_id}-F{frame_index:03d}",
                "shot_id": plan.shot_id,
                "frame_index": frame_index,
                "global_frame_index": global_start + frame_index,
                "timestamp": round(start_time + frame_index / FPS, 6),
                "width": FRAME_WIDTH,
                "height": FRAME_HEIGHT,
                "candidates": observations,
            }
        )

    return {
        "schema_version": 1,
        "shot_id": plan.shot_id,
        "fps": FPS,
        "frame_width": FRAME_WIDTH,
        "frame_height": FRAME_HEIGHT,
        "frames": frames,
    }


def _corrupt_shot(shot: dict[str, Any], error_kind: str) -> None:
    if error_kind == "missing_field":
        frame = shot["frames"][4]
        if frame["candidates"]:
            frame["candidates"][0].pop("bbox", None)
    elif error_kind == "feature_dimension":
        frame = shot["frames"][6]
        if frame["candidates"]:
            frame["candidates"][0]["feature"] = frame["candidates"][0]["feature"][:8]


def generate_dataset(
    output_dir: str | Path,
    seed: int = 20260701,
    with_invalid_shots: bool = False,
) -> dict[str, Any]:
    """Generate a deterministic sample repository and return its manifest."""

    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    shots_dir = output / "shots"
    shots_dir.mkdir(parents=True, exist_ok=True)
    for stale in shots_dir.glob("*.json"):
        stale.unlink()
    rng = np.random.default_rng(seed)
    library = _library(seed)
    plans = list(SHOT_PLANS)

    if with_invalid_shots:
        plans.extend(
            [
                ShotPlan(
                    "S04",
                    4,
                    13,
                    (TargetPlan("D", "SUBJ_D", (220, 280), (22, 2), (82, 158), (), None, 0.12),),
                ),
                ShotPlan(
                    "S05",
                    5,
                    13,
                    (TargetPlan("D", "SUBJ_D", (250, 360), (19, 1), (82, 158), (), None, 0.12),),
                ),
                ShotPlan(
                    "S06",
                    6,
                    13,
                    (TargetPlan("D", "SUBJ_D", (280, 440), (17, 1), (82, 158), (), None, 0.12),),
                ),
            ]
        )

    boundaries: list[dict[str, Any]] = []
    shot_files: dict[str, str] = {}
    global_cursor = 0
    timeline_cursor = 0.0
    for index, plan in enumerate(plans):
        gap = 0.0 if index == 0 else 0.36
        start_time = timeline_cursor + gap
        duration = plan.frame_count / FPS
        end_time = start_time + max(0, plan.frame_count - 1) / FPS
        shot = _shot_payload(plan, global_cursor, start_time, library, rng)
        if with_invalid_shots and plan.shot_id == "S04":
            _corrupt_shot(shot, "missing_field")
        elif with_invalid_shots and plan.shot_id == "S05":
            _corrupt_shot(shot, "feature_dimension")

        boundary_end = global_cursor + plan.frame_count - 1
        boundary = {
            "shot_id": plan.shot_id,
            "order": plan.order,
            "start_global_frame": global_cursor,
            "end_global_frame": boundary_end,
            "start_time": round(start_time, 6),
            "end_time": round(end_time, 6),
            "duration": round(duration, 6),
            "label": f"镜头 {plan.order:02d}",
        }
        if with_invalid_shots and plan.shot_id == "S06":
            boundary["end_global_frame"] += 1
            boundary["label"] = "镜头 06（边界冲突样本）"
        boundaries.append(boundary)

        filename = f"shot_{plan.order:02d}.json"
        shot_files[plan.shot_id] = f"shots/{filename}"
        write_json(shots_dir / filename, shot)
        global_cursor += plan.frame_count
        timeline_cursor = end_time

    boundary_document = {
        "schema_version": 1,
        "version": f"boundaries-{seed}-v1",
        "fps": FPS,
        "shots": boundaries,
    }
    manifest = {
        "schema_version": 1,
        "seed": seed,
        "name": "含相似干扰与跨镜漂移的合成样本"
        + ("（含坏样本）" if with_invalid_shots else ""),
        "feature_dim": FEATURE_DIM,
        "library_version": library["version"],
        "boundary_version": boundary_document["version"],
        "shot_files": shot_files,
        "files": {
            "library": "library.json",
            "boundaries": "boundaries.json",
            "shots_dir": "shots",
        },
        "invalid_shots_expected": with_invalid_shots,
        "generator": "tracklab.synthetic.generate_dataset",
        "determinism": "fixed seed; no wall-clock or system random state",
    }
    write_json(output / "library.json", library)
    write_json(output / "boundaries.json", boundary_document)
    write_json(output / "manifest.json", manifest)
    return manifest


def mutate_library(
    data_dir: str | Path,
    subject_id: str = "SUBJ_A",
    drift: float = 0.10,
    version_suffix: str = "v2",
) -> dict[str, Any]:
    """Move one library embedding to exercise scoped incremental recompute."""

    root = Path(data_dir)
    library_path = root / "library.json"
    library = read_json(library_path)
    target = next(
        (subject for subject in library["subjects"] if subject["subject_id"] == subject_id),
        None,
    )
    if target is None:
        raise ValueError(f"unknown subject: {subject_id}")
    base = normalize(target["feature"])
    stable_seed = sum((index + 1) * ord(character) for index, character in enumerate(subject_id))
    rng = np.random.default_rng(stable_seed)
    direction = _orthogonal_direction(base, rng)
    target["feature"] = normalize(base + drift * direction).tolist()
    library["version"] = f"{library['version']}-{version_suffix}"
    write_json(library_path, library)

    manifest_path = root / "manifest.json"
    manifest = read_json(manifest_path)
    manifest["library_version"] = library["version"]
    write_json(manifest_path, manifest)
    return library


def mutate_boundary_time(
    data_dir: str | Path,
    shot_id: str = "S02",
    shift_seconds: float = 0.5,
) -> dict[str, Any]:
    """Adjust a valid shot's timeline without making its frames inconsistent."""

    root = Path(data_dir)
    path = root / "boundaries.json"
    document = read_json(path)
    target = next((shot for shot in document["shots"] if shot["shot_id"] == shot_id), None)
    if target is None:
        raise ValueError(f"unknown shot: {shot_id}")
    target["start_time"] = round(target["start_time"] + shift_seconds, 6)
    target["end_time"] = round(target["end_time"] + shift_seconds, 6)
    document["version"] = f"{document['version']}-timeline"
    write_json(path, document)

    manifest_path = root / "manifest.json"
    manifest = read_json(manifest_path)
    manifest["boundary_version"] = document["version"]
    write_json(manifest_path, manifest)
    return document


def clone_dataset(source: str | Path, destination: str | Path) -> None:
    source_path = Path(source)
    destination_path = Path(destination)
    if destination_path.exists():
        import shutil

        shutil.rmtree(destination_path)
    import shutil

    shutil.copytree(source_path, destination_path)

