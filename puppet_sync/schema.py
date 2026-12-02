"""Project schema, deterministic defaults, and tolerant project loading."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import SCHEMA_CODE


DEFAULT_POLICIES: dict[str, float] = {
    "beat_tolerance_s": 0.02,
    "min_psnr_db": 27.0,
    "min_ssim": 0.90,
    "max_interpolation_ratio": 0.60,
    "max_occlusion_ratio": 0.15,
    "max_me_failure_ratio": 0.25,
    "integer_ratio_tolerance": 0.02,
    "boundary_window_s": 0.05,
    "motion_block_size": 8.0,
    "motion_search_radius": 6.0,
    "occlusion_diff_threshold": 28.0,
    "consistency_tolerance_px": 3.0,
}


@dataclass
class SchemaIssue:
    code: str
    entity: str
    field_path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "entity": self.entity,
            "field_path": self.field_path,
            "message": self.message,
        }


@dataclass
class CameraSpec:
    camera_id: str
    name: str
    role: str
    fps: float
    start_timestamp_s: float
    width: int
    height: int
    frames_file: str
    timestamps_file: str | None = None
    parity_file: str | None = None
    interlaced: bool = False
    field_parity_top_value: int = 1
    notes: str = ""


@dataclass
class ShotSpec:
    shot_id: str
    title: str
    start_time_s: float
    end_time_s: float
    master_camera_id: str


@dataclass
class BeatSpec:
    beat_id: str
    seq: int
    beat_type: str
    shot_id: str
    time_s: float
    label: str = ""


@dataclass
class BindingSpec:
    shot_id: str
    camera_id: str
    role: str


@dataclass
class Project:
    root: Path
    project_id: str
    seed: int
    target_fps: float
    program_duration_s: float
    policies: dict[str, float]
    cameras: list[CameraSpec] = field(default_factory=list)
    shots: list[ShotSpec] = field(default_factory=list)
    beats: list[BeatSpec] = field(default_factory=list)
    bindings: list[BindingSpec] = field(default_factory=list)
    issues: list[SchemaIssue] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def camera(self, camera_id: str) -> CameraSpec:
        for camera in self.cameras:
            if camera.camera_id == camera_id:
                return camera
        raise KeyError(camera_id)

    def shot(self, shot_id: str) -> ShotSpec:
        for shot in self.shots:
            if shot.shot_id == shot_id:
                return shot
        raise KeyError(shot_id)

    def beats_for_shot(self, shot_id: str) -> list[BeatSpec]:
        return [beat for beat in self.beats if beat.shot_id == shot_id]


@dataclass
class CameraClip:
    spec: CameraSpec
    frames: np.ndarray
    timestamps_s: np.ndarray
    parity: np.ndarray | None = None


class ProjectSchemaError(RuntimeError):
    def __init__(self, issues: list[SchemaIssue]):
        self.issues = issues
        super().__init__(json.dumps([issue.to_dict() for issue in issues], ensure_ascii=False))


def _issue(
    issues: list[SchemaIssue],
    entity: str,
    field_path: str,
    message: str,
    code: str = SCHEMA_CODE,
) -> None:
    issues.append(SchemaIssue(code=code, entity=entity, field_path=field_path, message=message))


def _number(value: Any) -> bool:
    return isinstance(value, (int, float, np.number)) and not isinstance(value, bool) and np.isfinite(float(value))


def load_project(path: str | Path) -> Project:
    """Load and validate a project directory or ``project.json`` file.

    Camera and beat problems are collected independently so valid cameras and
    beats still load. Fatal top-level problems raise ``ProjectSchemaError``.
    """

    path = Path(path)
    project_file = path / "project.json" if path.is_dir() else path
    root = project_file.parent
    if not project_file.is_file():
        raise FileNotFoundError(f"project manifest not found: {project_file}")

    with project_file.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)

    issues: list[SchemaIssue] = []
    target_fps = raw.get("target_fps")
    if not _number(target_fps) or float(target_fps) <= 0:
        _issue(issues, "project", "target_fps", "target frame rate must be a positive finite number")
        raise ProjectSchemaError(issues)
    target_fps = float(target_fps)

    duration = raw.get("program_duration_s")
    if not _number(duration) or float(duration) <= 0:
        _issue(issues, "project", "program_duration_s", "program duration must be positive")
        raise ProjectSchemaError(issues)
    duration = float(duration)

    policies = dict(DEFAULT_POLICIES)
    raw_policies = raw.get("policies", {})
    if not isinstance(raw_policies, dict):
        _issue(issues, "project", "policies", "policies must be an object")
    else:
        for key, value in raw_policies.items():
            if key in DEFAULT_POLICIES:
                if not _number(value):
                    _issue(issues, "project", f"policies.{key}", "policy value must be numeric")
                    continue
                policies[key] = float(value)
            else:
                policies[key] = value  # type: ignore[assignment]

    project = Project(
        root=root,
        project_id=str(raw.get("project_id", root.name)),
        seed=int(raw.get("seed", 0)),
        target_fps=target_fps,
        program_duration_s=duration,
        policies=policies,  # type: ignore[arg-type]
        issues=issues,
        raw=raw,
    )

    seen_camera_ids: set[str] = set()
    for index, camera_raw in enumerate(raw.get("cameras", [])):
        path_prefix = f"cameras[{index}]"
        camera_id = str(camera_raw.get("camera_id", f"camera_{index}"))
        entity = f"camera:{camera_id}"
        valid = True

        if not camera_raw.get("camera_id"):
            _issue(issues, entity, f"{path_prefix}.camera_id", "camera_id is required")
            valid = False
        elif camera_id in seen_camera_ids:
            _issue(issues, entity, f"{path_prefix}.camera_id", "duplicate camera_id")
            valid = False
        else:
            seen_camera_ids.add(camera_id)

        fps = camera_raw.get("fps")
        if not _number(fps) or float(fps) <= 0:
            _issue(issues, entity, f"{path_prefix}.fps", "frame rate must be positive")
            valid = False
            fps = None

        start = camera_raw.get("start_timestamp_s")
        if not _number(start):
            _issue(issues, entity, f"{path_prefix}.start_timestamp_s", "start timestamp must be finite seconds")
            valid = False
            start = 0.0

        width = camera_raw.get("width")
        height = camera_raw.get("height")
        if not isinstance(width, int) or width <= 0 or not isinstance(height, int) or height <= 0:
            _issue(issues, entity, f"{path_prefix}.width/height", "width and height must be positive integers")
            valid = False
            width, height = 0, 0

        frames_file = camera_raw.get("frames_file")
        if not isinstance(frames_file, str) or not (root / frames_file).is_file():
            _issue(issues, entity, f"{path_prefix}.frames_file", "frame array file does not exist")
            valid = False

        timestamps_file = camera_raw.get("timestamps_file")
        if timestamps_file is not None and not (root / str(timestamps_file)).is_file():
            _issue(issues, entity, f"{path_prefix}.timestamps_file", "timestamp array file does not exist")
            valid = False

        parity_file = camera_raw.get("parity_file")
        if parity_file is not None and not (root / str(parity_file)).is_file():
            _issue(issues, entity, f"{path_prefix}.parity_file", "parity array file does not exist")
            valid = False

        if not valid:
            continue

        project.cameras.append(
            CameraSpec(
                camera_id=camera_id,
                name=str(camera_raw.get("name", camera_id)),
                role=str(camera_raw.get("role", "camera")),
                fps=float(fps),
                start_timestamp_s=float(start),
                width=int(width),
                height=int(height),
                frames_file=str(frames_file),
                timestamps_file=str(timestamps_file) if timestamps_file else None,
                parity_file=str(parity_file) if parity_file else None,
                interlaced=bool(camera_raw.get("interlaced", False)),
                field_parity_top_value=int(camera_raw.get("field_parity_top_value", 1)),
                notes=str(camera_raw.get("notes", "")),
            )
        )

    shot_ids: set[str] = set()
    for index, shot_raw in enumerate(raw.get("shots", [])):
        path_prefix = f"shots[{index}]"
        shot_id = str(shot_raw.get("shot_id", f"shot_{index}"))
        entity = f"shot:{shot_id}"
        valid = True
        if not shot_raw.get("shot_id") or shot_id in shot_ids:
            _issue(issues, entity, f"{path_prefix}.shot_id", "shot_id is required and must be unique")
            valid = False
        else:
            shot_ids.add(shot_id)

        start_time = shot_raw.get("start_time_s")
        end_time = shot_raw.get("end_time_s")
        if not _number(start_time) or not _number(end_time) or float(start_time) < 0 or float(end_time) > duration:
            _issue(issues, entity, f"{path_prefix}.start_time_s/end_time_s", "shot interval is outside program duration")
            valid = False
        elif float(end_time) <= float(start_time):
            _issue(issues, entity, f"{path_prefix}.end_time_s", "shot end must be later than start")
            valid = False

        master = shot_raw.get("master_camera_id")
        if master not in seen_camera_ids:
            _issue(issues, entity, f"{path_prefix}.master_camera_id", "master camera is not a loaded camera")
            valid = False

        if valid:
            project.shots.append(
                ShotSpec(
                    shot_id=shot_id,
                    title=str(shot_raw.get("title", shot_id)),
                    start_time_s=float(start_time),
                    end_time_s=float(end_time),
                    master_camera_id=str(master),
                )
            )

    seen_beat_seqs: set[int] = set()
    seen_beat_ids: set[str] = set()
    for index, beat_raw in enumerate(raw.get("beats", [])):
        path_prefix = f"beats[{index}]"
        beat_id = str(beat_raw.get("beat_id", f"beat_{index}"))
        entity = f"beat:{beat_id}"
        valid = True

        if not beat_raw.get("beat_id") or beat_id in seen_beat_ids:
            _issue(issues, entity, f"{path_prefix}.beat_id", "beat_id is required and must be unique")
            valid = False
        else:
            seen_beat_ids.add(beat_id)

        seq = beat_raw.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq <= 0:
            _issue(issues, entity, f"{path_prefix}.seq", "beat sequence must be a positive integer")
            valid = False
        elif seq in seen_beat_seqs:
            _issue(issues, entity, f"{path_prefix}.seq", f"duplicate beat sequence {seq}")
            valid = False
        else:
            seen_beat_seqs.add(int(seq))

        shot_id = beat_raw.get("shot_id")
        if shot_id not in shot_ids:
            _issue(issues, entity, f"{path_prefix}.shot_id", "beat references an unknown shot")
            valid = False

        beat_time = beat_raw.get("time_s")
        if not _number(beat_time):
            _issue(issues, entity, f"{path_prefix}.time_s", "beat time must be numeric")
            valid = False
        elif float(beat_time) < 0 or float(beat_time) > duration:
            _issue(
                issues,
                entity,
                f"{path_prefix}.time_s",
                f"beat time {float(beat_time):.6f}s is outside [0, {duration:.6f}]s",
            )
            valid = False

        if valid:
            project.beats.append(
                BeatSpec(
                    beat_id=beat_id,
                    seq=int(seq),
                    beat_type=str(beat_raw.get("beat_type", "action")),
                    shot_id=str(shot_id),
                    time_s=float(beat_time),
                    label=str(beat_raw.get("label", "")),
                )
            )

    for index, binding_raw in enumerate(raw.get("camera_bindings", [])):
        path_prefix = f"camera_bindings[{index}]"
        shot_id = binding_raw.get("shot_id")
        camera_id = binding_raw.get("camera_id")
        role = str(binding_raw.get("role", "secondary"))
        if shot_id not in shot_ids:
            _issue(issues, f"binding:{shot_id}", f"{path_prefix}.shot_id", "binding references unknown shot")
            continue
        if camera_id not in seen_camera_ids:
            _issue(issues, f"binding:{camera_id}", f"{path_prefix}.camera_id", "binding references unknown camera")
            continue
        if role not in {"master", "secondary"}:
            _issue(issues, f"binding:{shot_id}:{camera_id}", f"{path_prefix}.role", "role must be master or secondary")
            continue
        project.bindings.append(BindingSpec(str(shot_id), str(camera_id), role))

    return project


def load_camera_clip(project: Project, spec: CameraSpec) -> CameraClip | None:
    """Load one camera array and validate monotonic timestamps and parity."""

    issues = project.issues
    entity = f"camera:{spec.camera_id}"
    frames_path = project.root / spec.frames_file
    try:
        frames = np.load(frames_path, allow_pickle=False)
    except Exception as exc:  # pragma: no cover - filesystem corruption guard
        _issue(issues, entity, spec.frames_file, f"cannot load frame array: {exc}")
        return None

    if not np.issubdtype(frames.dtype, np.integer):
        _issue(issues, entity, spec.frames_file, "frame pixels must be integer RGB arrays")
        return None
    if frames.ndim != 4 or frames.shape[-1] != 3:
        _issue(issues, entity, spec.frames_file, f"expected shape (N,H,W,3), got {frames.shape}")
        return None
    if frames.min() < 0 or frames.max() > 255:
        _issue(issues, entity, spec.frames_file, "RGB pixels must be in [0, 255]")
        return None

    if spec.timestamps_file:
        timestamps = np.load(project.root / spec.timestamps_file, allow_pickle=False).astype(np.float64)
    else:
        timestamps = spec.start_timestamp_s + np.arange(frames.shape[0], dtype=np.float64) / spec.fps

    if timestamps.shape != (frames.shape[0],):
        _issue(issues, entity, f"cameras.{spec.camera_id}.timestamps_s", "timestamp count does not match frame count")
        return None
    if np.any(~np.isfinite(timestamps)) or np.any(np.diff(timestamps) <= 0):
        _issue(
            issues,
            entity,
            f"cameras.{spec.camera_id}.timestamps_s",
            f"frame timestamps in {spec.timestamps_file or 'derived timestamps'} must be strictly monotonic",
        )
        return None

    parity = None
    if spec.interlaced:
        if spec.parity_file:
            parity = np.load(project.root / spec.parity_file, allow_pickle=False).astype(np.int8)
        else:
            parity = np.zeros(frames.shape[0], dtype=np.int8)
            parity[0::2] = spec.field_parity_top_value
        if parity.shape != (frames.shape[0],):
            _issue(issues, entity, spec.parity_file or "parity", "parity count does not match field count")
            return None
        if np.any((parity != 0) & (parity != 1)):
            _issue(issues, entity, spec.parity_file or "parity", "field parity must be 0 or 1")
            return None
        expected_field_height = spec.height // 2
        if frames.shape[1] != expected_field_height or frames.shape[2] != spec.width:
            _issue(
                issues,
                entity,
                spec.frames_file,
                f"interlaced field shape must be (N,{expected_field_height},{spec.width},3), got {frames.shape}",
            )
            return None
    elif frames.shape[1] != spec.height or frames.shape[2] != spec.width:
        _issue(
            issues,
            entity,
            spec.frames_file,
            f"progressive frame shape must be (N,{spec.height},{spec.width},3), got {frames.shape}",
        )
        return None

    return CameraClip(spec=spec, frames=frames, timestamps_s=timestamps, parity=parity)


def load_project_bundle(path: str | Path) -> tuple[Project, dict[str, CameraClip]]:
    project = load_project(path)
    clips: dict[str, CameraClip] = {}
    for spec in project.cameras:
        clip = load_camera_clip(project, spec)
        if clip is not None:
            clips[spec.camera_id] = clip
    return project, clips


def schema_issue_dict(project: Project) -> list[dict[str, str]]:
    return [issue.to_dict() for issue in project.issues]
