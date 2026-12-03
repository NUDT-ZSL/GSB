"""Binding constraint parsing, validation, and frame checks."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import FacePipeError
from .util import read_json

AXES = ("x", "y", "z")
AXIS_INDEX = {axis: index for index, axis in enumerate(AXES)}


@dataclass(frozen=True)
class CouplingRule:
    rule_id: str
    target_joint: str
    target_axis: str
    source_joint: str
    source_axis: str
    op: str
    scale: float
    offset: float


@dataclass
class BindConstraints:
    joint_limits: dict[str, dict[str, tuple[float, float]]]
    coupling: list[CouplingRule]


def _load_constraint_object(path, required: bool = True) -> dict[str, Any]:
    try:
        return read_json(path)
    except FileNotFoundError:
        if required:
            raise FacePipeError(
                "E_INPUT",
                "missing binding constraint file",
                {"missing": [str(path)]},
            ) from None
        return {}
    except (OSError, ValueError) as exc:
        raise FacePipeError(
            "E_BIND",
            f"cannot parse binding constraint file: {exc}",
            {"entry": str(path)},
        ) from None


def _limit_entry_error(path: str, coordinate: str, reason: str, **extra: Any) -> FacePipeError:
    details = {"entry": f"{path}:{coordinate}", "reason": reason, **extra}
    return FacePipeError("E_BIND", f"invalid binding entry {coordinate}: {reason}", details)


def load_constraints(path, joint_names: list[str]) -> BindConstraints:
    raw = _load_constraint_object(path)
    limit_table = raw.get("joint_limits")
    if not isinstance(limit_table, dict):
        raise _limit_entry_error(str(path), "joint_limits", "missing object field")

    parsed: dict[str, dict[str, tuple[float, float]]] = {}
    for joint in joint_names:
        if joint not in limit_table:
            raise _limit_entry_error(
                str(path),
                f"joint_limits.{joint}",
                "joint entry missing",
                joint=joint,
            )
        entry = limit_table[joint]
        if not isinstance(entry, dict):
            raise _limit_entry_error(
                str(path),
                f"joint_limits.{joint}",
                "joint entry must be an object",
                joint=joint,
            )
        unknown = sorted(set(entry) - set(AXES))
        if unknown:
            raise _limit_entry_error(
                str(path),
                f"joint_limits.{joint}.{unknown[0]}",
                "unknown axis name",
                joint=joint,
                axis=unknown[0],
            )
        axes: dict[str, tuple[float, float]] = {}
        for axis in AXES:
            if axis not in entry:
                raise _limit_entry_error(
                    str(path),
                    f"joint_limits.{joint}.{axis}",
                    "axis limit missing",
                    joint=joint,
                    axis=axis,
                )
            bounds = entry[axis]
            if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
                raise _limit_entry_error(
                    str(path),
                    f"joint_limits.{joint}.{axis}",
                    "limit must be a two-number interval",
                    joint=joint,
                    axis=axis,
                )
            try:
                low, high = float(bounds[0]), float(bounds[1])
            except (TypeError, ValueError):
                raise _limit_entry_error(
                    str(path),
                    f"joint_limits.{joint}.{axis}",
                    "limit values must be numeric",
                    joint=joint,
                    axis=axis,
                ) from None
            if not (math.isfinite(low) and math.isfinite(high)) or low > high:
                raise _limit_entry_error(
                    str(path),
                    f"joint_limits.{joint}.{axis}",
                    "limit interval is invalid",
                    joint=joint,
                    axis=axis,
                    allowed=[low, high],
                )
            axes[axis] = (low, high)
        parsed[joint] = axes

    extra_joints = sorted(set(limit_table) - set(joint_names))
    if extra_joints:
        raise _limit_entry_error(
            str(path),
            f"joint_limits.{extra_joints[0]}",
            "joint is not present in rig",
            joint=extra_joints[0],
        )

    raw_coupling = raw.get("coupling", [])
    if raw_coupling is None:
        raw_coupling = []
    if not isinstance(raw_coupling, list):
        raise _limit_entry_error(str(path), "coupling", "must be an array")

    coupling: list[CouplingRule] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw_coupling):
        where = f"coupling[{index}]"
        if not isinstance(item, dict):
            raise _limit_entry_error(str(path), where, "rule must be an object")
        for field in (
            "id",
            "target_joint",
            "target_axis",
            "source_joint",
            "source_axis",
            "op",
        ):
            if field not in item:
                raise _limit_entry_error(
                    str(path),
                    f"{where}.{field}",
                    "required field missing",
                )
        rule_id = str(item["id"])
        if not rule_id or rule_id in seen_ids:
            raise _limit_entry_error(str(path), f"{where}.id", "id must be unique")
        seen_ids.add(rule_id)
        target_joint = str(item["target_joint"])
        source_joint = str(item["source_joint"])
        for field, joint in (
            ("target_joint", target_joint),
            ("source_joint", source_joint),
        ):
            if joint not in parsed:
                raise _limit_entry_error(
                    str(path),
                    f"{where}.{field}",
                    "joint is not present in rig",
                    joint=joint,
                )
        for field, axis in (
            ("target_axis", str(item["target_axis"])),
            ("source_axis", str(item["source_axis"])),
        ):
            if axis not in AXIS_INDEX:
                raise _limit_entry_error(
                    str(path),
                    f"{where}.{field}",
                    "unknown axis name",
                    axis=axis,
                )
        op = str(item["op"])
        if op not in {"le", "ge", "abs_le"}:
            raise _limit_entry_error(
                str(path),
                f"{where}.op",
                "unsupported coupling operator",
                operator=op,
            )
        try:
            scale = float(item.get("scale", 1.0))
            offset = float(item.get("offset", 0.0))
        except (TypeError, ValueError):
            raise _limit_entry_error(
                str(path),
                where,
                "scale/offset must be numeric",
            ) from None
        if not (math.isfinite(scale) and math.isfinite(offset)):
            raise _limit_entry_error(str(path), where, "scale/offset must be finite")
        coupling.append(
            CouplingRule(
                rule_id=rule_id,
                target_joint=target_joint,
                target_axis=str(item["target_axis"]),
                source_joint=source_joint,
                source_axis=str(item["source_axis"]),
                op=op,
                scale=scale,
                offset=offset,
            )
        )

    return BindConstraints(joint_limits=parsed, coupling=coupling)


def _axis_value(curves: np.ndarray, joint_index: dict[str, int], joint: str, axis: str, frame: int) -> float:
    return float(curves[frame, joint_index[joint], AXIS_INDEX[axis]])


def check_frame(
    curves: np.ndarray,
    frame: int,
    joint_index: dict[str, int],
    constraints: BindConstraints,
) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for joint, axes in constraints.joint_limits.items():
        for axis, (low, high) in axes.items():
            actual = _axis_value(curves, joint_index, joint, axis, frame)
            if actual < low - 1e-9 or actual > high + 1e-9:
                excess = low - actual if actual < low else actual - high
                violations.append(
                    {
                        "frame": frame,
                        "type": "limit",
                        "joint": joint,
                        "axis": axis,
                        "actual_deg": round(actual, 8),
                        "allowed_deg": [round(low, 8), round(high, 8)],
                        "excess_deg": round(excess, 8),
                    }
                )
    for rule in constraints.coupling:
        target = _axis_value(
            curves, joint_index, rule.target_joint, rule.target_axis, frame
        )
        source = _axis_value(
            curves, joint_index, rule.source_joint, rule.source_axis, frame
        )
        if rule.op == "le":
            allowed_high = rule.offset + rule.scale * source
            allowed_low = -math.inf
            actual_metric = target
            excess = target - allowed_high
        elif rule.op == "ge":
            allowed_low = rule.offset + rule.scale * source
            allowed_high = math.inf
            actual_metric = target
            excess = allowed_low - target
        else:
            allowed_high = abs(rule.offset + rule.scale * source)
            allowed_low = -allowed_high
            actual_metric = abs(target)
            excess = actual_metric - allowed_high
        if excess > 1e-9:
            reported_allowed = [
                None if not math.isfinite(allowed_low) else round(allowed_low, 8),
                None if not math.isfinite(allowed_high) else round(allowed_high, 8),
            ]
            violations.append(
                {
                    "frame": frame,
                    "type": "coupling",
                    "rule": rule.rule_id,
                    "joint": rule.target_joint,
                    "axis": rule.target_axis,
                    "actual_deg": round(target, 8),
                    "allowed_deg": reported_allowed,
                    "excess_deg": round(excess, 8),
                    "source_joint": rule.source_joint,
                    "source_axis": rule.source_axis,
                    "source_deg": round(source, 8),
                }
            )
    return violations


def check_all_frames(
    curves: np.ndarray,
    joint_names: list[str],
    constraints: BindConstraints,
) -> list[dict[str, Any]]:
    joint_index = {name: index for index, name in enumerate(joint_names)}
    violations: list[dict[str, Any]] = []
    for frame in range(curves.shape[0]):
        violations.extend(check_frame(curves, frame, joint_index, constraints))
    return violations


def clamp_frame(
    curves: np.ndarray,
    frame: int,
    joint_index: dict[str, int],
    constraints: BindConstraints,
) -> None:
    for joint, axes in constraints.joint_limits.items():
        joint_position = joint_index[joint]
        for axis, (low, high) in axes.items():
            curves[frame, joint_position, AXIS_INDEX[axis]] = np.clip(
                curves[frame, joint_position, AXIS_INDEX[axis]], low, high
            )
    for _ in range(12):
        changed = False
        for rule in constraints.coupling:
            target_pos = (joint_index[rule.target_joint], AXIS_INDEX[rule.target_axis])
            source = float(
                curves[
                    frame,
                    joint_index[rule.source_joint],
                    AXIS_INDEX[rule.source_axis],
                ]
            )
            low, high = constraints.joint_limits[rule.target_joint][rule.target_axis]
            target_value = float(curves[frame, target_pos[0], target_pos[1]])
            if rule.op == "le":
                upper = min(high, rule.offset + rule.scale * source)
                new_value = min(target_value, upper)
            elif rule.op == "ge":
                lower = max(low, rule.offset + rule.scale * source)
                new_value = max(target_value, lower)
            else:
                bound = min(high, abs(rule.offset + rule.scale * source))
                new_value = float(np.clip(target_value, -bound, bound))
            new_value = float(np.clip(new_value, low, high))
            if abs(new_value - target_value) > 1e-10:
                curves[frame, target_pos[0], target_pos[1]] = new_value
                changed = True
        if not changed:
            break


def clamp_all(curves: np.ndarray, joint_names: list[str], constraints: BindConstraints) -> np.ndarray:
    result = np.array(curves, dtype=np.float64, copy=True)
    joint_index = {name: index for index, name in enumerate(joint_names)}
    for frame in range(result.shape[0]):
        clamp_frame(result, frame, joint_index, constraints)
    return result
