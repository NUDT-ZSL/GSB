from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np


SUPPORTED_ROTATION_ORDERS = frozenset(
    {
        "X",
        "Y",
        "Z",
        "XY",
        "XZ",
        "YX",
        "YZ",
        "ZX",
        "ZY",
        "XYZ",
        "XZY",
        "YXZ",
        "YZX",
        "ZXY",
        "ZYX",
    }
)


@dataclass(frozen=True)
class SchemaIssue:
    bone: str | None
    field: str
    message: str
    code: str = "E_SCHEMA"

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "bone": self.bone,
            "field": self.field,
            "message": self.message,
        }


class SchemaValidationError(ValueError):
    def __init__(self, issues: list[SchemaIssue]):
        self.issues = issues
        super().__init__(f"E_SCHEMA: {len(issues)} invalid item(s)")

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": "E_SCHEMA",
            "message": "scene schema validation failed",
            "errors": [issue.as_dict() for issue in self.issues],
        }


@dataclass(frozen=True)
class Bone:
    name: str
    parent: str | None
    offset: np.ndarray
    rotation_order: str
    angle_min: float
    angle_max: float
    initial_angle: float

    @property
    def angle_range(self) -> tuple[float, float]:
        return self.angle_min, self.angle_max


@dataclass(frozen=True)
class Target:
    id: str
    position: np.ndarray
    end_effector_bone: str | None = None
    tolerance: float | None = None


@dataclass(frozen=True)
class ProjectionPlane:
    origin: np.ndarray
    u: np.ndarray
    v: np.ndarray
    width: float
    height: float
    resolution: tuple[int, int]
    shadow_width: float
    gap_threshold_px: float = 2.5


@dataclass(frozen=True)
class Scene:
    raw: dict[str, Any]
    seed: int | None
    production: str
    bones: dict[str, Bone]
    order: tuple[str, ...]
    roots: tuple[str, ...]
    end_effector_bone: str
    tip_offset: np.ndarray
    targets: tuple[Target, ...]
    projection: ProjectionPlane
    tolerance: float
    max_iterations: int
    initial_angles: dict[str, float]

    def target(self, target_id: str) -> Target:
        for target in self.targets:
            if target.id == target_id:
                return target
        raise KeyError(target_id)

    def ancestors_of(self, bone_name: str) -> tuple[str, ...]:
        """Return active joints from root to the requested bone, inclusive."""
        chain: list[str] = []
        current: str | None = bone_name
        while current is not None:
            chain.append(current)
            current = self.bones[current].parent
        return tuple(reversed(chain))

    def children_of(self, bone_name: str) -> tuple[str, ...]:
        return tuple(
            bone.name for bone in self.bones.values() if bone.parent == bone_name
        )


def _as_vec3(value: Any) -> np.ndarray | None:
    if not isinstance(value, (list, tuple)) or len(value) not in (2, 3):
        return None
    if not all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in value):
        return None
    arr = np.asarray(value, dtype=float)
    if arr.size == 2:
        arr = np.array([arr[0], arr[1], 0.0], dtype=float)
    if not np.all(np.isfinite(arr)):
        return None
    return arr


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _add(
    issues: list[SchemaIssue],
    bone: str | None,
    field: str,
    message: str,
) -> None:
    issues.append(SchemaIssue(bone=bone, field=field, message=message))


def validate_scene(data: Any) -> Scene:
    """Validate a scene and return typed objects.

    All validation failures are collected so the caller sees the complete
    set of bad bone names and field paths instead of only the first error.
    """
    issues: list[SchemaIssue] = []
    if not isinstance(data, dict):
        raise SchemaValidationError(
            [SchemaIssue(bone=None, field="$", message="scene root must be an object")]
        )

    raw_bones = data.get("bones")
    if not isinstance(raw_bones, list) or not raw_bones:
        raise SchemaValidationError(
            [
                SchemaIssue(
                    bone=None,
                    field="bones",
                    message="bones must be a non-empty array",
                )
            ]
        )

    bone_records: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for index, record in enumerate(raw_bones):
        path = f"bones[{index}]"
        if not isinstance(record, dict):
            _add(issues, None, path, "bone entry must be an object")
            continue
        bone_records.append(record)
        name = record.get("name")
        if not isinstance(name, str) or not name.strip():
            _add(issues, None, f"{path}.name", "name must be a non-empty string")
            continue
        if name in seen_names:
            _add(issues, name, f"{path}.name", f"duplicate bone name {name!r}")
            continue
        seen_names.add(name)

    parsed: dict[str, Bone] = {}
    for index, record in enumerate(bone_records):
        path = f"bones[{index}]"
        name_value = record.get("name")
        name = name_value if isinstance(name_value, str) and name_value.strip() else None
        bone_label = name or f"<bones[{index}]>"

        parent_value = record.get("parent")
        if parent_value is not None and not isinstance(parent_value, str):
            _add(issues, bone_label, f"{path}.parent", "parent must be null or a bone name")
        elif isinstance(parent_value, str):
            if parent_value not in seen_names:
                _add(
                    issues,
                    bone_label,
                    f"{path}.parent",
                    f"unknown parent bone {parent_value!r}",
                )
            elif parent_value == name:
                _add(issues, bone_label, f"{path}.parent", "a bone cannot parent itself")

        offset_value = _as_vec3(record.get("offset"))
        if offset_value is None:
            _add(
                issues,
                bone_label,
                f"{path}.offset",
                "offset must be a finite [x, y] or [x, y, z] vector",
            )

        rotation_order = record.get("rotation_order")
        if not isinstance(rotation_order, str) or rotation_order not in SUPPORTED_ROTATION_ORDERS:
            _add(
                issues,
                bone_label,
                f"{path}.rotation_order",
                f"unsupported rotation order {rotation_order!r}",
            )

        angle_range = record.get("angle_range")
        angle_min: float | None = None
        angle_max: float | None = None
        if not isinstance(angle_range, dict):
            _add(
                issues,
                bone_label,
                f"{path}.angle_range",
                "angle_range must be an object with min and max",
            )
        else:
            angle_min = _number(angle_range.get("min"))
            angle_max = _number(angle_range.get("max"))
            if angle_min is None:
                _add(
                    issues,
                    bone_label,
                    f"{path}.angle_range.min",
                    "lower angle bound must be finite",
                )
            if angle_max is None:
                _add(
                    issues,
                    bone_label,
                    f"{path}.angle_range.max",
                    "upper angle bound must be finite",
                )
            if angle_min is not None and angle_max is not None and angle_min > angle_max:
                _add(
                    issues,
                    bone_label,
                    f"{path}.angle_range",
                    "lower bound must not exceed upper bound",
                )

        initial_angle = _number(record.get("initial_angle", 0.0))
        if initial_angle is None:
            _add(
                issues,
                bone_label,
                f"{path}.initial_angle",
                "initial_angle must be finite",
            )
        elif (
            angle_min is not None
            and angle_max is not None
            and not (angle_min <= initial_angle <= angle_max)
        ):
            _add(
                issues,
                bone_label,
                f"{path}.initial_angle",
                "initial_angle must lie within angle_range",
            )

        if (
            name is not None
            and offset_value is not None
            and isinstance(rotation_order, str)
            and rotation_order in SUPPORTED_ROTATION_ORDERS
            and angle_min is not None
            and angle_max is not None
            and angle_min <= angle_max
            and initial_angle is not None
        ):
            parsed[name] = Bone(
                name=name,
                parent=parent_value,
                offset=offset_value,
                rotation_order=rotation_order,
                angle_min=angle_min,
                angle_max=angle_max,
                initial_angle=initial_angle,
            )

    for index, record in enumerate(bone_records):
        name = record.get("name")
        parent = record.get("parent")
        if not isinstance(name, str) or parent is None:
            continue
        if not isinstance(parent, str):
            continue
        state: dict[str, int] = {}
        current: str | None = name
        while current is not None:
            if state.get(current) == 1:
                _add(
                    issues,
                    name,
                    f"bones[{index}].parent",
                    f"parent-child cycle detected through {current!r}",
                )
                break
            state[current] = 1
            current = parsed[current].parent if current in parsed else None

    order: list[str] = []
    roots: list[str] = []
    if not issues and parsed:
        roots = sorted(name for name, bone in parsed.items() if bone.parent is None)
        if not roots:
            _add(issues, None, "bones", "skeleton must contain at least one root")
        pending = set(parsed)
        while pending:
            progressed = False
            for name in sorted(pending):
                parent = parsed[name].parent
                if parent is None or parent in order:
                    order.append(name)
                    pending.remove(name)
                    progressed = True
            if not progressed:
                break
        if pending:
            _add(issues, None, "bones", "skeleton hierarchy is not acyclic")

    end_effector_bone = data.get("end_effector_bone")
    if not isinstance(end_effector_bone, str) or end_effector_bone not in seen_names:
        _add(
            issues,
            end_effector_bone if isinstance(end_effector_bone, str) else None,
            "end_effector_bone",
            "end_effector_bone must name an existing bone",
        )

    tip_offset = _as_vec3(data.get("tip_offset"))
    if tip_offset is None:
        _add(
            issues,
            end_effector_bone if isinstance(end_effector_bone, str) else None,
            "tip_offset",
            "tip_offset must be a finite [x, y] or [x, y, z] vector",
        )

    targets_value = data.get("targets")
    targets: list[Target] = []
    target_ids: set[str] = set()
    if not isinstance(targets_value, list) or not targets_value:
        _add(issues, None, "targets", "targets must be a non-empty array")
    else:
        for index, target_value in enumerate(targets_value):
            path = f"targets[{index}]"
            if not isinstance(target_value, dict):
                _add(issues, None, path, "target entry must be an object")
                continue
            target_id = target_value.get("id")
            if not isinstance(target_id, str) or not target_id.strip():
                _add(issues, None, f"{path}.id", "target id must be a non-empty string")
                continue
            if target_id in target_ids:
                _add(issues, None, f"{path}.id", f"duplicate target id {target_id!r}")
                continue
            target_ids.add(target_id)
            position = _as_vec3(target_value.get("position"))
            target_bone = target_value.get("end_effector_bone", end_effector_bone)
            if position is None:
                _add(
                    issues,
                    None,
                    f"{path}.position",
                    "position must be a finite [x, y] or [x, y, z] vector",
                )
            if not isinstance(target_bone, str) or target_bone not in seen_names:
                _add(
                    issues,
                    target_bone if isinstance(target_bone, str) else None,
                    f"{path}.end_effector_bone",
                    "end_effector_bone must name an existing bone",
                )
            target_tolerance = target_value.get("tolerance")
            tolerance_value: float | None = None
            if target_tolerance is not None:
                tolerance_value = _number(target_tolerance)
                if tolerance_value is None or tolerance_value <= 0:
                    _add(
                        issues,
                        None,
                        f"{path}.tolerance",
                        "tolerance must be a positive finite number",
                    )
            if (
                position is not None
                and isinstance(target_bone, str)
                and target_bone in seen_names
                and (target_tolerance is None or tolerance_value is not None)
            ):
                targets.append(
                    Target(
                        id=target_id,
                        position=position,
                        end_effector_bone=target_bone,
                        tolerance=tolerance_value,
                    )
                )

    projection_value = data.get("projection")
    projection: ProjectionPlane | None = None
    if not isinstance(projection_value, dict):
        _add(issues, None, "projection", "projection must be an object")
    else:
        origin = _as_vec3(projection_value.get("origin", [0, 0, 0]))
        u = _as_vec3(projection_value.get("u", [1, 0, 0]))
        v = _as_vec3(projection_value.get("v", [0, 1, 0]))
        width = _number(projection_value.get("width"))
        height = _number(projection_value.get("height"))
        shadow_width = _number(projection_value.get("shadow_width"))
        resolution_value = projection_value.get("resolution")
        resolution: tuple[int, int] | None = None
        if (
            isinstance(resolution_value, (list, tuple))
            and len(resolution_value) == 2
            and all(isinstance(item, int) and not isinstance(item, bool) for item in resolution_value)
            and resolution_value[0] > 0
            and resolution_value[1] > 0
        ):
            resolution = (int(resolution_value[0]), int(resolution_value[1]))
        else:
            _add(
                issues,
                None,
                "projection.resolution",
                "resolution must be a pair of positive integers",
            )
        for field, value in (("origin", origin), ("u", u), ("v", v)):
            if value is None:
                _add(issues, None, f"projection.{field}", "must be a finite 3D vector")
        for field, value in (("width", width), ("height", height), ("shadow_width", shadow_width)):
            if value is None or value <= 0:
                _add(issues, None, f"projection.{field}", "must be a positive finite number")
        gap_threshold = _number(projection_value.get("gap_threshold_px", 2.5))
        if gap_threshold is None or gap_threshold < 0:
            _add(
                issues,
                None,
                "projection.gap_threshold_px",
                "must be a non-negative finite number",
            )
        if (
            origin is not None
            and u is not None
            and v is not None
            and width is not None
            and height is not None
            and shadow_width is not None
            and resolution is not None
            and gap_threshold is not None
        ):
            norm_u = np.linalg.norm(u)
            norm_v = np.linalg.norm(v)
            dot = float(np.dot(u, v))
            if not (math.isclose(norm_u, 1.0, abs_tol=1e-6) and math.isclose(norm_v, 1.0, abs_tol=1e-6)):
                _add(issues, None, "projection.u", "u and v must be unit vectors")
            elif abs(dot) > 1e-6:
                _add(issues, None, "projection.v", "u and v must be orthogonal")
            else:
                projection = ProjectionPlane(
                    origin=origin,
                    u=u,
                    v=v,
                    width=width,
                    height=height,
                    resolution=resolution,
                    shadow_width=shadow_width,
                    gap_threshold_px=gap_threshold,
                )

    tolerance = _number(data.get("tolerance", 0.01))
    if tolerance is None or tolerance <= 0:
        _add(issues, None, "tolerance", "tolerance must be a positive finite number")

    max_iterations_value = data.get("max_iterations", 80)
    if (
        isinstance(max_iterations_value, bool)
        or not isinstance(max_iterations_value, int)
        or max_iterations_value <= 0
    ):
        _add(issues, None, "max_iterations", "max_iterations must be a positive integer")
        max_iterations = 80
    else:
        max_iterations = max_iterations_value

    seed_value = data.get("seed")
    if seed_value is not None and (
        isinstance(seed_value, bool) or not isinstance(seed_value, int)
    ):
        _add(issues, None, "seed", "seed must be an integer when present")

    production = data.get("production", "shadow-puppet-rehearsal")
    if not isinstance(production, str) or not production.strip():
        _add(issues, None, "production", "production must be a non-empty string")
        production = "shadow-puppet-rehearsal"

    if issues:
        raise SchemaValidationError(issues)

    assert projection is not None
    assert targets
    assert end_effector_bone is not None
    assert tip_offset is not None
    assert tolerance is not None
    initial_angles = {name: parsed[name].initial_angle for name in order}
    return Scene(
        raw=data,
        seed=seed_value,
        production=production,
        bones=parsed,
        order=tuple(order),
        roots=tuple(roots),
        end_effector_bone=end_effector_bone,
        tip_offset=tip_offset,
        targets=tuple(targets),
        projection=projection,
        tolerance=float(tolerance),
        max_iterations=max_iterations,
        initial_angles=initial_angles,
    )


def load_scene(path: str | Path) -> Scene:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as error:
        raise SchemaValidationError(
            [
                SchemaIssue(
                    bone=None,
                    field="$",
                    message=f"scene file is not valid JSON: {error}",
                )
            ]
        ) from error
    return validate_scene(data)
