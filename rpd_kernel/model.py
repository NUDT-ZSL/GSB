"""Project schema parsing and deterministic business validation."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable

from .errors import (
    BusinessError,
    duplicate_id,
    invalid_type,
    missing,
    out_of_range,
    unknown_ref,
)
from .util import deep_copy, is_int, is_number

COMPONENT_KINDS = {"clasp", "base", "artificial_tooth"}
OPERATION_KINDS = {
    "prepare_tooth",
    "place_clasp",
    "place_base",
    "place_artificial_tooth",
}


def _required(mapping: dict[str, Any], key: str, path: str) -> Any:
    if key not in mapping:
        raise missing(path, key)
    return mapping[key]


def _as_dict(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise invalid_type(path, "object", value)
    return value


def _as_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise invalid_type(path, "array", value)
    return value


def _as_str(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value:
        raise invalid_type(path, "non-empty string", value)
    return value


def _as_int(value: Any, path: str) -> int:
    if not is_int(value):
        raise invalid_type(path, "integer", value)
    return value


def _as_number(value: Any, path: str) -> float:
    if not is_number(value):
        raise invalid_type(path, "number", value)
    return float(value)


def _as_int_vector(value: Any, path: str, length: int) -> list[int]:
    values = _as_list(value, path)
    if len(values) != length:
        raise BusinessError(
            "E_INVALID_LENGTH",
            path,
            f"向量长度应为 {length}",
            {"actual": len(values)},
        )
    return [_as_int(item, f"{path}[{index}]") for index, item in enumerate(values)]


def _check_range(value: int | float, path: str, minimum: int | float, maximum: int | float) -> None:
    if value < minimum or value > maximum:
        raise out_of_range(path, value, minimum, maximum)


def _parse_limit(
    value: Any,
    path: str,
    *,
    integer: bool = True,
) -> dict[str, int | float]:
    raw = _as_dict(value, path)
    minimum = _required(raw, "min", path)
    maximum = _required(raw, "max", path)
    if integer:
        minimum = _as_int(minimum, f"{path}.min")
        maximum = _as_int(maximum, f"{path}.max")
    else:
        minimum = _as_number(minimum, f"{path}.min")
        maximum = _as_number(maximum, f"{path}.max")
    if minimum > maximum:
        raise BusinessError(
            "E_INVALID_RANGE",
            path,
            "min 不得大于 max",
            {"min": minimum, "max": maximum},
        )
    return {"min": minimum, "max": maximum}


def _validate_scalar_against_allowed(
    value: int | float,
    allowed: dict[str, Any],
    path: str,
) -> None:
    _check_range(value, path, allowed["min"], allowed["max"])


def _validate_vector_against_allowed(
    values: list[int],
    allowed: dict[str, Any],
    path: str,
) -> None:
    mins = allowed["min"]
    maxs = allowed["max"]
    for index, value in enumerate(values):
        _check_range(value, f"{path}[{index}]", mins[index], maxs[index])


@dataclass
class Project:
    data: dict[str, Any]
    teeth: dict[str, dict[str, Any]]
    components: dict[str, dict[str, Any]]
    edges: list[dict[str, Any]]
    operations: list[dict[str, Any]]
    rules: list[dict[str, Any]]
    revisions: list[dict[str, Any]]
    undo_scenarios: list[dict[str, Any]]
    insertion_direction: tuple[float, float, float]
    operation_paths: list[str]
    revision_operation_paths: dict[str, str]
    rules_by_id: dict[str, dict[str, Any]]
    objects: dict[str, dict[str, Any]]

    @classmethod
    def from_dict(cls, raw: Any) -> "Project":
        data = deep_copy(_as_dict(raw, "$"))
        schema_version = _required(data, "schema_version", "$")
        _as_str(schema_version, "$.schema_version")
        if schema_version != "1.0":
            raise BusinessError(
                "E_UNSUPPORTED_SCHEMA",
                "$.schema_version",
                "仅支持 schema_version=1.0",
                {"actual": schema_version},
            )
        _required(data, "project_id", "$")
        _as_str(data["project_id"], "$.project_id")
        _as_int(_required(data, "seed", "$"), "$.seed")

        units = _as_dict(_required(data, "units", "$"), "$.units")
        for key, expected in (("length", "um"), ("angle", "degree"), ("force", "mN")):
            _required(units, key, "$.units")
            if units[key] != expected:
                raise BusinessError(
                    "E_UNIT_MISMATCH",
                    f"$.units.{key}",
                    f"本内核要求单位 {expected}",
                    {"actual": units[key]},
                )

        insertion_raw = _as_dict(
            _required(data, "insertion_direction", "$"),
            "$.insertion_direction",
        )
        vector_raw = _as_list(
            _required(insertion_raw, "vector", "$.insertion_direction"),
            "$.insertion_direction.vector",
        )
        if len(vector_raw) != 3:
            raise BusinessError(
                "E_INVALID_LENGTH",
                "$.insertion_direction.vector",
                "就位道向量必须包含 3 个分量",
            )
        vector = [_as_number(item, f"$.insertion_direction.vector[{i}]") for i, item in enumerate(vector_raw)]
        norm = math.sqrt(sum(item * item for item in vector))
        if norm < 1e-9:
            raise BusinessError(
                "E_INVALID_INSERTION_DIRECTION",
                "$.insertion_direction.vector",
                "就位道向量不能为零向量",
            )
        unit = tuple(item / norm for item in vector)
        if unit[2] <= 0.5:
            raise BusinessError(
                "E_INVALID_INSERTION_DIRECTION",
                "$.insertion_direction.vector",
                "就位道必须具有足够的冠向分量（z > 0.5）",
                {"normalized_z": unit[2]},
            )

        objects: dict[str, dict[str, Any]] = {}
        teeth: dict[str, dict[str, Any]] = {}
        raw_teeth = _as_list(_required(data, "teeth", "$"), "$.teeth")
        if not raw_teeth:
            raise BusinessError("E_EMPTY_COLLECTION", "$.teeth", "至少需要一颗基牙")
        for index, raw_tooth in enumerate(raw_teeth):
            path = f"$.teeth[{index}]"
            tooth = _parse_tooth(_as_dict(raw_tooth, path), path)
            if tooth["id"] in objects:
                raise duplicate_id(f"{path}.id", tooth["id"])
            objects[tooth["id"]] = tooth
            teeth[tooth["id"]] = tooth

        components: dict[str, dict[str, Any]] = {}
        raw_components = _as_list(
            _required(data, "components", "$"),
            "$.components",
        )
        for index, raw_component in enumerate(raw_components):
            path = f"$.components[{index}]"
            component = _parse_component(_as_dict(raw_component, path), path, teeth)
            if component["id"] in objects:
                raise duplicate_id(f"{path}.id", component["id"])
            objects[component["id"]] = component
            components[component["id"]] = component

        edges: list[dict[str, Any]] = []
        edge_ids: set[str] = set()
        for index, raw_edge in enumerate(_as_list(_required(data, "edges", "$"), "$.edges")):
            path = f"$.edges[{index}]"
            edge = _as_dict(raw_edge, path)
            edge_id = _as_str(_required(edge, "id", path), f"{path}.id")
            if edge_id in edge_ids:
                raise duplicate_id(f"{path}.id", edge_id)
            edge_ids.add(edge_id)
            source = _required(edge, "from", path)
            target = _required(edge, "to", path)
            if source not in objects:
                raise unknown_ref(f"{path}.from", source)
            if target not in objects:
                raise unknown_ref(f"{path}.to", target)
            kind = _as_str(_required(edge, "kind", path), f"{path}.kind")
            parsed = {
                "id": edge_id,
                "from": source,
                "to": target,
                "kind": kind,
                "path": path,
            }
            if "constraint" in edge:
                parsed["constraint"] = _as_str(edge["constraint"], f"{path}.constraint")
            edges.append(parsed)

        operations, operation_paths = _parse_operations(
            _required(data, "operations", "$"),
            "$.operations",
            objects,
        )

        rules: list[dict[str, Any]] = []
        rules_by_id: dict[str, dict[str, Any]] = {}
        for index, raw_rule in enumerate(_as_list(_required(data, "rules", "$"), "$.rules")):
            path = f"$.rules[{index}]"
            rule = _parse_rule(_as_dict(raw_rule, path), path)
            if rule["id"] in rules_by_id:
                raise duplicate_id(f"{path}.id", rule["id"])
            rules_by_id[rule["id"]] = rule
            rules.append(rule)
        if not rules:
            raise BusinessError("E_EMPTY_COLLECTION", "$.rules", "规则表不能为空")

        # A component with no applicable rule is a project-level contract violation.
        for component in components.values():
            if component["kind"] == "artificial_tooth":
                continue
            tooth = teeth[component["tooth_id"]]
            matching = [rule for rule in rules if _rule_matches(rule, component, tooth)]
            if not matching:
                raise BusinessError(
                    "E_NO_APPLICABLE_RULE",
                    f"$.components.{component['id']}",
                    "部件没有任何可适用的规则",
                    {"component_id": component["id"], "kind": component["kind"]},
                )

        revisions: list[dict[str, Any]] = []
        revision_ids: set[str] = set()
        revision_operation_paths: dict[str, str] = {}
        for index, raw_revision in enumerate(
            _as_list(data.get("revisions", []), "$.revisions")
        ):
            path = f"$.revisions[{index}]"
            revision = _as_dict(raw_revision, path)
            revision_id = _as_str(
                _required(revision, "id", path),
                f"{path}.id",
            )
            if revision_id in revision_ids:
                raise duplicate_id(f"{path}.id", revision_id)
            if revision_id in revisions:
                raise duplicate_id(f"{path}.id", revision_id)
            revision_ids.add(revision_id)
            at_step = _as_int(_required(revision, "at_step", path), f"{path}.at_step")
            if at_step < 1 or at_step > len(operations):
                raise out_of_range(f"{path}.at_step", at_step, 1, len(operations))
            operation_path = f"{path}.operation"
            operation = _parse_operation(
                _as_dict(_required(revision, "operation", path), operation_path),
                operation_path,
                objects,
            )
            description = revision.get("description", "")
            _as_str(description, f"{path}.description") if description else None
            revisions.append(
                {
                    "id": revision_id,
                    "at_step": at_step,
                    "operation": operation,
                    "description": description,
                    "path": path,
                }
            )
            revision_operation_paths[revision_id] = operation_path

        undo_scenarios: list[dict[str, Any]] = []
        undo_ids: set[str] = set()
        for index, raw_scenario in enumerate(
            _as_list(data.get("undo_scenarios", []), "$.undo_scenarios")
        ):
            path = f"$.undo_scenarios[{index}]"
            scenario = _as_dict(raw_scenario, path)
            scenario_id = _as_str(
                _required(scenario, "id", path),
                f"{path}.id",
            )
            if scenario_id in undo_ids:
                raise duplicate_id(f"{path}.id", scenario_id)
            undo_ids.add(scenario_id)
            undo_steps = _as_int(
                _required(scenario, "undo_steps", path),
                f"{path}.undo_steps",
            )
            _check_range(undo_steps, f"{path}.undo_steps", 1, max(1, len(operations)))
            undo_scenarios.append(
                {
                    "id": scenario_id,
                    "undo_steps": undo_steps,
                    "description": scenario.get("description", ""),
                    "path": path,
                }
            )

        return cls(
            data=data,
            teeth=teeth,
            components=components,
            edges=edges,
            operations=operations,
            rules=rules,
            revisions=revisions,
            undo_scenarios=undo_scenarios,
            insertion_direction=unit,
            operation_paths=operation_paths,
            revision_operation_paths=revision_operation_paths,
            rules_by_id=rules_by_id,
            objects=objects,
        )

    def initial_state(self) -> dict[str, Any]:
        return {
            "teeth": {
                tooth_id: {
                    "axial_reduction_um": 0,
                    "convergence_delta_deg": 0.0,
                }
                for tooth_id in sorted(self.teeth)
            },
            "components": {
                component_id: deep_copy(component["state"])
                for component_id, component in sorted(self.components.items())
            },
        }

    def operation_path(self, index: int, operation: dict[str, Any]) -> str:
        if index < len(self.operation_paths):
            return self.operation_paths[index]
        return f"$.operations[{index}]"

    def component_ids(self, kind: str | None = None) -> list[str]:
        return sorted(
            component_id
            for component_id, component in self.components.items()
            if kind is None or component["kind"] == kind
        )

    def tooth_ids(self) -> list[str]:
        return sorted(self.teeth)


def _parse_tooth(raw: dict[str, Any], path: str) -> dict[str, Any]:
    tooth_id = _as_str(_required(raw, "id", path), f"{path}.id")
    label = _as_str(_required(raw, "label", path), f"{path}.label")
    tooth_type = _as_str(_required(raw, "tooth_type", path), f"{path}.tooth_type")
    crown_height = _as_int(
        _required(raw, "crown_height_um", path),
        f"{path}.crown_height_um",
    )
    _check_range(crown_height, f"{path}.crown_height_um", 1000, 15000)
    center = _as_int_vector(_required(raw, "center_um", path), f"{path}.center_um", 3)

    profiles_raw = _as_list(
        _required(raw, "surface_profiles", path),
        f"{path}.surface_profiles",
    )
    if not profiles_raw:
        raise BusinessError("E_EMPTY_COLLECTION", f"{path}.surface_profiles", "轴面轮廓不能为空")
    profiles: list[dict[str, Any]] = []
    aspects: set[str] = set()
    for profile_index, raw_profile in enumerate(profiles_raw):
        profile_path = f"{path}.surface_profiles[{profile_index}]"
        profile = _as_dict(raw_profile, profile_path)
        aspect = _as_str(
            _required(profile, "aspect", profile_path),
            f"{profile_path}.aspect",
        )
        if aspect in aspects:
            raise BusinessError(
                "E_DUPLICATE_ASPECT",
                f"{profile_path}.aspect",
                f"轴面 {aspect!r} 重复",
            )
        aspects.add(aspect)
        angle = _as_number(
            _required(profile, "angle_deg", profile_path),
            f"{profile_path}.angle_deg",
        )
        _check_range(angle, f"{profile_path}.angle_deg", 0, 360)
        stations_raw = _as_list(
            _required(profile, "stations", profile_path),
            f"{profile_path}.stations",
        )
        if len(stations_raw) < 2:
            raise BusinessError(
                "E_INVALID_GEOMETRY",
                f"{profile_path}.stations",
                "每个轴面至少需要两个轮廓采样点",
            )
        stations: list[dict[str, int]] = []
        seen_heights: set[int] = set()
        for station_index, raw_station in enumerate(stations_raw):
            station_path = f"{profile_path}.stations[{station_index}]"
            station = _as_dict(raw_station, station_path)
            height = _as_int(
                _required(station, "height_um", station_path),
                f"{station_path}.height_um",
            )
            radius = _as_int(
                _required(station, "radius_um", station_path),
                f"{station_path}.radius_um",
            )
            _check_range(height, f"{station_path}.height_um", 0, crown_height)
            _check_range(radius, f"{station_path}.radius_um", 500, 10000)
            if height in seen_heights:
                raise BusinessError(
                    "E_DUPLICATE_STATION",
                    f"{station_path}.height_um",
                    "轮廓采样高度重复",
                )
            seen_heights.add(height)
            stations.append({"height_um": height, "radius_um": radius})
        stations.sort(key=lambda item: item["height_um"])
        if stations[0]["height_um"] != 0 or stations[-1]["height_um"] != crown_height:
            raise BusinessError(
                "E_INVALID_GEOMETRY",
                f"{profile_path}.stations",
                "轮廓必须覆盖牙龈端 0 与牙冠高度",
                {
                    "first_height_um": stations[0]["height_um"],
                    "last_height_um": stations[-1]["height_um"],
                    "crown_height_um": crown_height,
                },
            )
        profiles.append(
            {
                "aspect": aspect,
                "angle_deg": angle,
                "stations": stations,
            }
        )

    limits_raw = _as_dict(
        _required(raw, "preparation_limits", path),
        f"{path}.preparation_limits",
    )
    limits = {
        "axial_reduction_um": _parse_limit(
            _required(limits_raw, "axial_reduction_um", f"{path}.preparation_limits"),
            f"{path}.preparation_limits.axial_reduction_um",
        ),
        "convergence_delta_deg": _parse_limit(
            _required(limits_raw, "convergence_delta_deg", f"{path}.preparation_limits"),
            f"{path}.preparation_limits.convergence_delta_deg",
            integer=False,
        ),
    }
    return {
        "id": tooth_id,
        "label": label,
        "tooth_type": tooth_type,
        "center_um": center,
        "crown_height_um": crown_height,
        "surface_profiles": profiles,
        "preparation_limits": limits,
        "path": path,
    }


def _parse_component(
    raw: dict[str, Any],
    path: str,
    teeth: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    component_id = _as_str(_required(raw, "id", path), f"{path}.id")
    kind = _as_str(_required(raw, "kind", path), f"{path}.kind")
    if kind not in COMPONENT_KINDS:
        raise BusinessError(
            "E_UNKNOWN_COMPONENT_KIND",
            f"{path}.kind",
            f"未知部件类型 {kind!r}",
            {"allowed": sorted(COMPONENT_KINDS)},
        )
    tooth_id = _as_str(_required(raw, "tooth_id", path), f"{path}.tooth_id")
    if tooth_id not in teeth:
        raise unknown_ref(f"{path}.tooth_id", tooth_id, "基牙")
    tooth = teeth[tooth_id]
    aspect = _as_str(_required(raw, "aspect", path), f"{path}.aspect")
    if aspect not in {profile["aspect"] for profile in tooth["surface_profiles"]}:
        raise unknown_ref(f"{path}.aspect", aspect, "该基牙的轴面")

    state = _as_dict(_required(raw, "state", path), f"{path}.state")
    allowed_raw = _as_dict(_required(raw, "allowed", path), f"{path}.allowed")
    parsed_state: dict[str, Any] = {}
    parsed_allowed: dict[str, Any] = {}
    geometry: dict[str, Any] = {}

    if kind == "clasp":
        for field_name in ("arm_length_um", "tip_height_um"):
            parsed_state[field_name] = _as_int(
                _required(state, field_name, f"{path}.state"),
                f"{path}.state.{field_name}",
            )
            parsed_allowed[field_name] = _parse_limit(
                _required(allowed_raw, field_name, f"{path}.allowed"),
                f"{path}.allowed.{field_name}",
            )
        _check_range(
            parsed_state["tip_height_um"],
            f"{path}.state.tip_height_um",
            0,
            tooth["crown_height_um"],
        )
        for field_name in ("arm_length_um", "tip_height_um"):
            _validate_scalar_against_allowed(
                parsed_state[field_name],
                parsed_allowed[field_name],
                f"{path}.state.{field_name}",
            )

    elif kind == "base":
        geometry_raw = _as_dict(
            _required(raw, "geometry", path),
            f"{path}.geometry",
        )
        for field_name in ("required_gap_um", "seat_height_um"):
            geometry[field_name] = _as_int(
                _required(geometry_raw, field_name, f"{path}.geometry"),
                f"{path}.geometry.{field_name}",
            )
        geometry["inner_radius_um"] = _as_int(
            _required(geometry_raw, "inner_radius_um", f"{path}.geometry"),
            f"{path}.geometry.inner_radius_um",
        )
        _check_range(geometry["required_gap_um"], f"{path}.geometry.required_gap_um", 0, 2000)
        _check_range(geometry["inner_radius_um"], f"{path}.geometry.inner_radius_um", 500, 10000)
        _check_range(
            geometry["seat_height_um"],
            f"{path}.geometry.seat_height_um",
            0,
            tooth["crown_height_um"],
        )
        parsed_state["fit_gap_um"] = _as_int(
            _required(state, "fit_gap_um", f"{path}.state"),
            f"{path}.state.fit_gap_um",
        )
        parsed_state["offset_um"] = _as_int_vector(
            _required(state, "offset_um", f"{path}.state"),
            f"{path}.state.offset_um",
            2,
        )
        parsed_allowed["fit_gap_um"] = _parse_limit(
            _required(allowed_raw, "fit_gap_um", f"{path}.allowed"),
            f"{path}.allowed.fit_gap_um",
        )
        parsed_allowed["offset_um"] = _parse_vector_limit(
            _required(allowed_raw, "offset_um", f"{path}.allowed"),
            f"{path}.allowed.offset_um",
            2,
        )
        _validate_scalar_against_allowed(
            parsed_state["fit_gap_um"],
            parsed_allowed["fit_gap_um"],
            f"{path}.state.fit_gap_um",
        )
        _validate_vector_against_allowed(
            parsed_state["offset_um"],
            parsed_allowed["offset_um"],
            f"{path}.state.offset_um",
        )

    else:  # artificial_tooth
        parsed_state["position_um"] = _as_int_vector(
            _required(state, "position_um", f"{path}.state"),
            f"{path}.state.position_um",
            3,
        )
        parsed_state["rotation_deg"] = _as_number(
            _required(state, "rotation_deg", f"{path}.state"),
            f"{path}.state.rotation_deg",
        )
        parsed_allowed["position_um"] = _parse_vector_limit(
            _required(allowed_raw, "position_um", f"{path}.allowed"),
            f"{path}.allowed.position_um",
            3,
        )
        parsed_allowed["rotation_deg"] = _parse_limit(
            _required(allowed_raw, "rotation_deg", f"{path}.allowed"),
            f"{path}.allowed.rotation_deg",
            integer=False,
        )
        _validate_vector_against_allowed(
            parsed_state["position_um"],
            parsed_allowed["position_um"],
            f"{path}.state.position_um",
        )
        _validate_scalar_against_allowed(
            parsed_state["rotation_deg"],
            parsed_allowed["rotation_deg"],
            f"{path}.state.rotation_deg",
        )

    return {
        "id": component_id,
        "kind": kind,
        "tooth_id": tooth_id,
        "aspect": aspect,
        "state": parsed_state,
        "allowed": parsed_allowed,
        "geometry": geometry,
        "path": path,
    }


def _parse_vector_limit(value: Any, path: str, length: int) -> dict[str, list[int]]:
    raw = _as_dict(value, path)
    minimum = _as_int_vector(_required(raw, "min", path), f"{path}.min", length)
    maximum = _as_int_vector(_required(raw, "max", path), f"{path}.max", length)
    for index, (low, high) in enumerate(zip(minimum, maximum)):
        if low > high:
            raise BusinessError(
                "E_INVALID_RANGE",
                f"{path}[{index}]",
                "min 不得大于 max",
                {"min": low, "max": high},
            )
    return {"min": minimum, "max": maximum}


def _parse_operations(
    raw: Any,
    path: str,
    objects: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    operations_raw = _as_list(raw, path)
    if not operations_raw:
        raise BusinessError("E_EMPTY_COLLECTION", path, "操作序列不能为空")
    operations: list[dict[str, Any]] = []
    paths: list[str] = []
    operation_ids: set[str] = set()
    for index, raw_operation in enumerate(operations_raw):
        operation_path = f"{path}[{index}]"
        operation = _parse_operation(_as_dict(raw_operation, operation_path), operation_path, objects)
        if operation["id"] in operation_ids:
            raise duplicate_id(f"{operation_path}.id", operation["id"])
        operation_ids.add(operation["id"])
        operations.append(operation)
        paths.append(operation_path)
    return operations, paths


def _parse_operation(
    raw: dict[str, Any],
    path: str,
    objects: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    operation_id = _as_str(_required(raw, "id", path), f"{path}.id")
    kind = _as_str(_required(raw, "kind", path), f"{path}.kind")
    if kind not in OPERATION_KINDS:
        raise BusinessError(
            "E_UNKNOWN_OPERATION_KIND",
            f"{path}.kind",
            f"未知操作类型 {kind!r}",
            {"allowed": sorted(OPERATION_KINDS)},
        )
    target = _as_str(_required(raw, "target", path), f"{path}.target")
    if target not in objects:
        raise unknown_ref(f"{path}.target", target)
    params = _as_dict(_required(raw, "params", path), f"{path}.params")
    return {
        "id": operation_id,
        "kind": kind,
        "target": target,
        "params": deep_copy(params),
        "path": path,
    }


def _parse_rule(raw: dict[str, Any], path: str) -> dict[str, Any]:
    rule_id = _as_str(_required(raw, "id", path), f"{path}.id")
    priority = _as_int(_required(raw, "priority", path), f"{path}.priority")
    _check_range(priority, f"{path}.priority", 0, 1_000_000)
    applies_to = _as_str(_required(raw, "applies_to", path), f"{path}.applies_to")
    if applies_to not in COMPONENT_KINDS:
        raise BusinessError(
            "E_UNKNOWN_COMPONENT_KIND",
            f"{path}.applies_to",
            f"规则不能应用于未知部件类型 {applies_to!r}",
        )
    tooth_types_raw = raw.get("tooth_types", [])
    tooth_types = _as_list(tooth_types_raw, f"{path}.tooth_types")
    tooth_types = [_as_str(item, f"{path}.tooth_types[{index}]") for index, item in enumerate(tooth_types)]
    component_ids_raw = raw.get("component_ids", [])
    component_ids = _as_list(component_ids_raw, f"{path}.component_ids")
    component_ids = [
        _as_str(item, f"{path}.component_ids[{index}]")
        for index, item in enumerate(component_ids)
    ]

    parsed: dict[str, Any] = {
        "id": rule_id,
        "priority": priority,
        "applies_to": applies_to,
        "tooth_types": tooth_types,
        "component_ids": component_ids,
        "path": path,
    }
    for field_name in ("retention_min_mn", "retention_max_mn", "min_undercut_um", "max_interference_um"):
        if field_name not in raw or raw[field_name] is None:
            parsed[field_name] = None
        else:
            parsed[field_name] = _as_int(raw[field_name], f"{path}.{field_name}")
            _check_range(parsed[field_name], f"{path}.{field_name}", 0, 100000)
    if (
        parsed["retention_min_mn"] is not None
        and parsed["retention_max_mn"] is not None
        and parsed["retention_min_mn"] > parsed["retention_max_mn"]
    ):
        raise BusinessError(
            "E_INVALID_RANGE",
            f"{path}.retention_min_mn",
            "固位力下限不得大于上限",
        )
    coefficient = raw.get("retention_coefficient", 4)
    coefficient = _as_int(coefficient, f"{path}.retention_coefficient")
    _check_range(coefficient, f"{path}.retention_coefficient", 1, 100)
    parsed["retention_coefficient"] = coefficient
    if applies_to == "clasp":
        for field_name in ("retention_min_mn", "retention_max_mn", "min_undercut_um"):
            if parsed[field_name] is None:
                raise BusinessError(
                    "E_MISSING_RULE_FIELD",
                    f"{path}.{field_name}",
                    "卡环规则必须定义固位力区间和最小倒凹",
                )
    return parsed


def _rule_matches(
    rule: dict[str, Any],
    component: dict[str, Any],
    tooth: dict[str, Any],
) -> bool:
    if rule["applies_to"] != component["kind"]:
        return False
    if rule["tooth_types"] and tooth["tooth_type"] not in rule["tooth_types"]:
        return False
    if rule["component_ids"] and component["id"] not in rule["component_ids"]:
        return False
    return True


def rule_matches(
    rule: dict[str, Any],
    component: dict[str, Any],
    tooth: dict[str, Any],
) -> bool:
    return _rule_matches(rule, component, tooth)


def iter_matching_rules(
    project: Project,
    component_id: str,
) -> Iterable[dict[str, Any]]:
    component = project.components[component_id]
    tooth = project.teeth[component["tooth_id"]]
    return (rule for rule in project.rules if _rule_matches(rule, component, tooth))


def select_rule(
    project: Project,
    component_id: str,
) -> tuple[dict[str, Any], list[str]]:
    matching = list(iter_matching_rules(project, component_id))
    matching.sort(key=lambda rule: (-rule["priority"], rule["id"]))
    return matching[0], [rule["id"] for rule in matching]
