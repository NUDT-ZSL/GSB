from __future__ import annotations

import copy
import json
import math
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

import jsonschema
import numpy as np

from .errors import BusinessError


DEFAULT_CONFIG: dict[str, Any] = {
    "gaze": {
        "head_weight": 0.65,
        "body_weight": 0.35,
    },
    "turns": {
        "trend_window": 3,
        "response_deadline_frames": 15,
        "response_confirm_frames": 3,
        "end_confirm_frames": 1,
    },
    "summary": {
        "min_gaze_hold_ms": 600.0,
        "max_response_delay_ms": 250.0,
    },
}


@dataclass(frozen=True, slots=True)
class BoundingBox:
    prop_id: str
    minimum: np.ndarray
    maximum: np.ndarray

    @property
    def center(self) -> np.ndarray:
        return (self.minimum + self.maximum) * 0.5


@dataclass(slots=True)
class LoadedProject:
    raw: dict[str, Any]
    project_id: str
    seed: int
    fps: float
    frame_count: int
    timecodes_ms: list[float]
    camera: dict[str, Any]
    joint_names: dict[str, list[str]]
    keypoints: dict[str, list[dict[str, np.ndarray]]]
    props: dict[str, BoundingBox]
    events: list[dict[str, Any]]
    config: dict[str, Any]

    @property
    def frame_duration_ms(self) -> float:
        return 1000.0 / self.fps


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _schema_path(parts: list[Any]) -> str:
    if not parts:
        return "$"
    result = "$"
    for part in parts:
        if isinstance(part, int):
            result += f"[{part}]"
        else:
            result += f".{part}"
    return result


def _schema_error(error: jsonschema.ValidationError) -> BusinessError:
    path = _schema_path(list(error.absolute_path))
    return BusinessError(
        code="E_SCHEMA",
        message=error.message,
        path=path,
        frame=None,
    )


def _expect_number(value: Any, code: str, path: str, frame: int | None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BusinessError(code, "expected a numeric value", frame=frame, path=path)
    number = float(value)
    if not math.isfinite(number):
        raise BusinessError(code, "expected a finite numeric value", frame=frame, path=path)
    return number


def _vec3(value: Any, path: str, frame: int | None, code: str = "E_VECTOR_INVALID") -> np.ndarray:
    if not isinstance(value, list) or len(value) != 3:
        raise BusinessError(code, "expected an array of exactly 3 numbers", frame=frame, path=path)
    return np.asarray(
        [_expect_number(component, code, f"{path}[{index}]", frame) for index, component in enumerate(value)],
        dtype=np.float64,
    )


def _load_skeleton(
    actor: str,
    skeleton: dict[str, Any],
    frame_count: int,
    timecodes_ms: list[float],
    camera: dict[str, Any],
) -> tuple[list[str], list[dict[str, np.ndarray]]]:
    base_path = f"skeletons.{actor}"
    joint_names = skeleton["joint_names"]
    joint_set = set(joint_names)
    frames_by_index: dict[int, dict[str, Any]] = {}

    for position, frame_entry in enumerate(skeleton["frames"]):
        frame_path = f"{base_path}.frames[{position}]"
        frame = frame_entry["frame"]
        if not isinstance(frame, int) or isinstance(frame, bool):
            raise BusinessError("E_FRAME_INVALID", "frame must be an integer", frame=None, path=f"{frame_path}.frame")
        if frame < 0 or frame >= frame_count:
            raise BusinessError(
                "E_FRAME_OUT_OF_RANGE",
                f"keypoint frame must be in [0, {frame_count - 1}]",
                frame=frame,
                path=f"{frame_path}.frame",
            )
        if frame in frames_by_index:
            raise BusinessError(
                "E_KEYPOINT_FRAME_DUPLICATE",
                f"duplicate keypoint frame {frame}",
                frame=frame,
                path=f"{frame_path}.frame",
            )
        frames_by_index[frame] = frame_entry

    for frame in range(frame_count):
        if frame not in frames_by_index:
            raise BusinessError(
                "E_KEYPOINT_FRAME_MISSING",
                f"missing keypoint frame {frame} for actor {actor}",
                frame=frame,
                path=f"{base_path}.frames",
            )

    focal_length = float(camera["focal_length_px"])
    principal_x, principal_y = (float(value) for value in camera["principal_point"])
    keypoints: list[dict[str, np.ndarray]] = []

    for frame in range(frame_count):
        frame_entry = frames_by_index[frame]
        position = skeleton["frames"].index(frame_entry)
        frame_path = f"{base_path}.frames[{position}]"
        if frame_entry["frame"] != frame:
            raise BusinessError(
                "E_KEYPOINT_FRAME_MISMATCH",
                f"skeleton frame entry {frame_entry['frame']} is stored at frame position {frame}",
                frame=frame,
                path=f"{frame_path}.frame",
            )
        expected_timecode = timecodes_ms[frame]
        actual_timecode = float(frame_entry["timecode_ms"])
        if abs(actual_timecode - expected_timecode) > 1e-6:
            raise BusinessError(
                "E_TIMECODE_MISMATCH",
                f"keypoint timecode {actual_timecode} does not align with video timecode {expected_timecode}",
                frame=frame,
                path=f"{frame_path}.timecode_ms",
            )

        keypoint_map = frame_entry["keypoints"]
        if not isinstance(keypoint_map, dict):
            raise BusinessError(
                "E_KEYPOINT_INVALID",
                "keypoints must be an object keyed by joint name",
                frame=frame,
                path=f"{frame_path}.keypoints",
            )

        missing = [name for name in joint_names if name not in keypoint_map]
        for name in missing:
            raise BusinessError(
                "E_KEYPOINT_MISSING",
                f"missing keypoint '{name}' for actor {actor}",
                frame=frame,
                path=f"{frame_path}.keypoints.{name}",
            )
        extra = sorted(set(keypoint_map) - joint_set)
        if extra:
            raise BusinessError(
                "E_KEYPOINT_EXTRA",
                f"unexpected keypoint '{extra[0]}' for actor {actor}",
                frame=frame,
                path=f"{frame_path}.keypoints.{extra[0]}",
            )
        if len(keypoint_map) != len(joint_names):
            raise BusinessError(
                "E_KEYPOINT_COUNT_MISMATCH",
                f"expected {len(joint_names)} keypoints, got {len(keypoint_map)}",
                frame=frame,
                path=f"{frame_path}.keypoints",
            )

        resolved: dict[str, np.ndarray] = {}
        for name in joint_names:
            point_path = f"{frame_path}.keypoints.{name}"
            point = keypoint_map[name]
            if not isinstance(point, dict):
                raise BusinessError("E_KEYPOINT_INVALID", "keypoint must be an object", frame=frame, path=point_path)
            if "xyz" in point:
                resolved[name] = _vec3(point["xyz"], f"{point_path}.xyz", frame, "E_KEYPOINT_INVALID")
                continue
            if not {"u", "v", "depth"}.issubset(point):
                raise BusinessError(
                    "E_KEYPOINT_INVALID",
                    "keypoint requires u, v and depth parameters (or xyz)",
                    frame=frame,
                    path=point_path,
                )
            u = _expect_number(point["u"], "E_KEYPOINT_INVALID", f"{point_path}.u", frame)
            v = _expect_number(point["v"], "E_KEYPOINT_INVALID", f"{point_path}.v", frame)
            depth = _expect_number(point["depth"], "E_KEYPOINT_INVALID", f"{point_path}.depth", frame)
            if depth <= 0:
                raise BusinessError(
                    "E_KEYPOINT_INVALID",
                    "depth must be positive",
                    frame=frame,
                    path=f"{point_path}.depth",
                )
            resolved[name] = np.asarray(
                [
                    (u - principal_x) * depth / focal_length,
                    (v - principal_y) * depth / focal_length,
                    depth,
                ],
                dtype=np.float64,
            )
        keypoints.append(resolved)

    return list(joint_names), keypoints


def _validate_business(data: dict[str, Any]) -> tuple[
    float,
    int,
    list[float],
    dict[str, list[str]],
    dict[str, list[dict[str, np.ndarray]]],
    dict[str, BoundingBox],
    list[dict[str, Any]],
    dict[str, Any],
]:
    video = data["video"]
    fps = float(video["fps"])
    frame_count = int(video["frame_count"])
    timecodes = [float(value) for value in video["timecodes_ms"]]

    if len(timecodes) != frame_count:
        raise BusinessError(
            "E_VIDEO_TIMECODE_COUNT",
            f"video.frame_count is {frame_count}, but {len(timecodes)} timecodes were supplied",
            frame=None,
            path="video.timecodes_ms",
        )

    for frame, timecode in enumerate(timecodes):
        expected = round(frame * 1000.0 / fps, 6)
        if abs(timecode - expected) > 1e-3:
            raise BusinessError(
                "E_VIDEO_TIMECODE",
                f"timecode {timecode} is not aligned to frame {frame} at {fps:g} fps (expected {expected})",
                frame=frame,
                path=f"video.timecodes_ms[{frame}]",
            )

    props: dict[str, BoundingBox] = {}
    for prop_id, prop in data["props"].items():
        minimum = _vec3(prop["min"], f"props.{prop_id}.min", None, "E_PROP_BOUNDS")
        maximum = _vec3(prop["max"], f"props.{prop_id}.max", None, "E_PROP_BOUNDS")
        if np.any(minimum >= maximum):
            raise BusinessError(
                "E_PROP_BOUNDS",
                "a bounding-box minimum must be strictly smaller than its maximum on every axis",
                frame=None,
                path=f"props.{prop_id}.min",
            )
        props[prop_id] = BoundingBox(prop_id=prop_id, minimum=minimum, maximum=maximum)

    events = data["events"]
    seen_event_ids: set[str] = set()
    for index, event in enumerate(events):
        event_path = f"events[{index}]"
        event_id = event["id"]
        if event_id in seen_event_ids:
            raise BusinessError(
                "E_EVENT_DUPLICATE",
                f"duplicate event id '{event_id}'",
                frame=int(event["start_frame"]),
                path=f"{event_path}.id",
            )
        seen_event_ids.add(event_id)
        start = int(event["start_frame"])
        end = int(event["end_frame"])
        if start > end:
            raise BusinessError(
                "E_EVENT_RANGE",
                f"event start frame {start} is after end frame {end}",
                frame=start,
                path=f"{event_path}.start_frame",
            )
        if start < 0 or end >= frame_count:
            raise BusinessError(
                "E_EVENT_RANGE",
                f"event frame range [{start}, {end}] is outside video [0, {frame_count - 1}]",
                frame=start,
                path=f"{event_path}.start_frame",
            )
        prop_id = event.get("prop_id")
        if prop_id is not None and prop_id not in props:
            raise BusinessError(
                "E_PROP_UNKNOWN",
                f"event '{event_id}' references unknown prop '{prop_id}'",
                frame=start,
                path=f"{event_path}.prop_id",
            )
        if event["kind"] in {"gesture", "snack_present"} and prop_id is None:
            raise BusinessError(
                "E_EVENT_PROP_REQUIRED",
                f"event kind '{event['kind']}' requires prop_id",
                frame=start,
                path=f"{event_path}.prop_id",
            )
        if "direction" in event:
            _vec3(event["direction"], f"{event_path}.direction", start, "E_EVENT_DIRECTION")

    camera = data["camera"]
    joint_names: dict[str, list[str]] = {}
    keypoints: dict[str, list[dict[str, np.ndarray]]] = {}
    for actor in ("pet", "owner"):
        actor_joint_names, actor_keypoints = _load_skeleton(
            actor,
            data["skeletons"][actor],
            frame_count,
            timecodes,
            camera,
        )
        joint_names[actor] = actor_joint_names
        keypoints[actor] = actor_keypoints

    config = _deep_merge(DEFAULT_CONFIG, data.get("config", {}))
    gaze_config = config["gaze"]
    head_weight = float(gaze_config["head_weight"])
    body_weight = float(gaze_config["body_weight"])
    if head_weight < 0 or body_weight < 0 or head_weight + body_weight <= 0:
        raise BusinessError(
            "E_CONFIG_INVALID",
            "gaze head_weight and body_weight must be non-negative and sum to a value greater than zero",
            frame=None,
            path="config.gaze",
        )
    return (
        fps,
        frame_count,
        timecodes,
        joint_names,
        keypoints,
        props,
        events,
        config,
    )


def load_data(data: dict[str, Any]) -> LoadedProject:
    schema = json.loads(resources.files("pet_interaction").joinpath("schema.json").read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(data), key=lambda error: list(error.absolute_path))
    if errors:
        raise _schema_error(errors[0])

    (
        fps,
        frame_count,
        timecodes,
        joint_names,
        keypoints,
        props,
        events,
        config,
    ) = _validate_business(data)
    return LoadedProject(
        raw=data,
        project_id=data["project_id"],
        seed=int(data["seed"]),
        fps=fps,
        frame_count=frame_count,
        timecodes_ms=timecodes,
        camera=data["camera"],
        joint_names=joint_names,
        keypoints=keypoints,
        props=props,
        events=events,
        config=config,
    )


def load_project(path: str | Path) -> LoadedProject:
    source = Path(path)
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise BusinessError("E_IO", f"cannot read project: {exc}", path=str(source)) from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise BusinessError(
            "E_JSON_PARSE",
            f"invalid JSON: {exc.msg}",
            path=f"line {exc.lineno}, column {exc.colno}",
        ) from exc
    if not isinstance(data, dict):
        raise BusinessError("E_SCHEMA", "project root must be a JSON object", path="$")
    return load_data(data)

