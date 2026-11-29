from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any, Iterable

from .errors import ErrorRecord, InputFileError, ProjectValidationError
from .model import (
    Axis,
    DesignEscapement,
    DesignReference,
    Escapement,
    Gear,
    Hand,
    InitialState,
    Mesh,
    Operation,
    Project,
    RevisionChange,
    RevisionSet,
    Segment,
    Timeline,
)
from .units import UnitSystem, unit_for_field


_DIMENSIONLESS_FIELDS = {"teeth", "releases_per_period"}
_GEAR_FIELDS = {"teeth", "module"}
_ESCAPEMENT_FIELDS = {
    "inertia",
    "stiffness",
    "wheel_step_angle",
    "releases_per_period",
    "release_phases",
}
_AXIS_FIELDS = {
    "initial_angle",
    "position_x",
    "position_y",
    "position_z",
}


def load_json(path: str | Path) -> Any:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise InputFileError(f"无法读取 {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise InputFileError(
            f"JSON 解析失败 {path}:{exc.lineno}:{exc.colno}: {exc.msg}"
        ) from exc


def parse_project(
    raw: dict[str, Any],
    *,
    validate_geometry: bool = True,
) -> Project:
    if not isinstance(raw, dict):
        raise ProjectValidationError(
            [ErrorRecord("CW1001", "工程根节点必须是 JSON 对象", "$")]
        )

    errors: list[ErrorRecord] = []
    schema_version = _string(
        raw.get("schema_version"), "schema_version", errors, required=True
    )
    project_id = _string(raw.get("id"), "id", errors, required=True)
    name = _string(raw.get("name"), "name", errors, default=project_id or "")

    try:
        units = UnitSystem.from_raw(raw.get("units"))
    except ProjectValidationError as exc:
        errors.extend(exc.errors)
        units = None

    drive_root_axis_id = _string(
        raw.get("drive_root_axis_id"),
        "drive_root_axis_id",
        errors,
        required=True,
    )
    if units is None:
        _raise_if_errors(errors)
        raise AssertionError("unreachable")

    axes = _parse_axes(raw.get("axes"), units, errors)
    gears = _parse_gears(raw.get("gears"), axes, units, errors)
    design_ratios = _parse_design_ratios(
        raw.get("design_reference"), errors
    )
    meshes = _parse_meshes(
        raw.get("meshes"), gears, design_ratios, errors
    )
    _validate_graph(
        axes,
        gears,
        meshes,
        drive_root_axis_id,
        errors,
    )
    if validate_geometry:
        _validate_mesh_geometry(axes, gears, meshes, errors)
    escapement = _parse_escapement(raw.get("escapement"), axes, gears, units, errors)
    hands = _parse_hands(raw.get("hands"), axes, units, errors)
    timeline = _parse_timeline(raw, axes, units, errors)
    design_reference = _parse_design_reference(
        raw.get("design_reference"), axes, design_ratios, units, errors
    )
    _validate_escapement_anchor(escapement, axes, meshes, gears, errors)

    generator = raw.get("generator", {})
    if generator is None:
        generator = {}
    if not isinstance(generator, dict):
        errors.append(
            ErrorRecord("CW1001", "generator 必须是对象", "generator")
        )
        generator = {}

    _raise_if_errors(errors)

    assert schema_version is not None
    assert project_id is not None
    assert drive_root_axis_id is not None
    assert escapement is not None
    assert timeline is not None
    assert design_reference is not None

    return Project(
        id=project_id,
        name=name,
        schema_version=schema_version,
        units=units,
        root_axis_id=drive_root_axis_id,
        axes=axes,
        gears=gears,
        meshes=meshes,
        escapement=escapement,
        hands=hands,
        timeline=timeline,
        design_reference=design_reference,
        generator=generator,
        raw=copy.deepcopy(raw),
    )


def parse_revisions(
    raw: Any, baseline_project: Project
) -> tuple[Project, RevisionSet, dict[str, Any]]:
    errors: list[ErrorRecord] = []
    if not isinstance(raw, dict):
        raise ProjectValidationError(
            [ErrorRecord("CW6001", "修订文件根节点必须是 JSON 对象", "$")]
        )

    schema_version = _string(
        raw.get("schema_version"), "schema_version", errors, required=True
    )
    project_id_value = raw.get("project_id")
    project_id = None
    if project_id_value is not None:
        project_id = _string(
            project_id_value, "project_id", errors, required=True
        )
        if project_id != baseline_project.id:
            errors.append(
                ErrorRecord(
                    "CW6001",
                    "修订文件的 project_id 与工程不匹配",
                    "project_id",
                    {
                        "expected": baseline_project.id,
                        "actual": project_id,
                    },
                )
            )

    raw_revisions = raw.get("revisions")
    if not isinstance(raw_revisions, list):
        errors.append(
            ErrorRecord("CW6001", "revisions 必须是数组", "revisions")
        )
        raw_revisions = []

    changes: list[RevisionChange] = []
    seen_ids: set[str] = set()
    seen_orders: set[int] = set()
    for index, item in enumerate(raw_revisions):
        path = f"revisions[{index}]"
        if not isinstance(item, dict):
            errors.append(
                ErrorRecord("CW6001", "修订条目必须是对象", path)
            )
            continue
        revision_id = _string(
            item.get("id"), f"{path}.id", errors, required=True
        )
        order = _integer(
            item.get("order"), f"{path}.order", errors, required=True
        )
        if revision_id is not None:
            if revision_id in seen_ids:
                errors.append(
                    ErrorRecord(
                        "CW2001", f"修订 id 重复: {revision_id}", f"{path}.id"
                    )
                )
            seen_ids.add(revision_id)
        if order is not None:
            if order in seen_orders:
                errors.append(
                    ErrorRecord(
                        "CW6001",
                        f"修订 order 重复: {order}",
                        f"{path}.order",
                    )
                )
            seen_orders.add(order)

        target_type = _string(
            item.get("target_type"),
            f"{path}.target_type",
            errors,
            required=True,
        )
        target_id = _string(
            item.get("target_id"), f"{path}.target_id", errors, required=True
        )
        field = _string(
            item.get("field"), f"{path}.field", errors, required=True
        )
        reason = _string(
            item.get("reason"),
            f"{path}.reason",
            errors,
            default="",
        )
        unit = item.get("unit")
        if unit is not None and not isinstance(unit, str):
            errors.append(
                ErrorRecord("CW6001", "unit 必须是字符串", f"{path}.unit")
            )
            unit = None
        if "old_value" not in item:
            errors.append(
                ErrorRecord(
                    "CW6001", "修订条目缺少 old_value", f"{path}.old_value"
                )
            )
            old_value = None
        else:
            old_value = item["old_value"]
        if "new_value" not in item:
            errors.append(
                ErrorRecord(
                    "CW6001", "修订条目缺少 new_value", f"{path}.new_value"
                )
            )
            new_value = None
        else:
            new_value = item["new_value"]

        if not all(
            value is not None
            for value in (
                revision_id,
                order,
                target_type,
                target_id,
                field,
            )
        ):
            continue

        target_raw, target_path = _find_revision_target(
            baseline_project.raw, target_type, target_id
        )
        supported_fields = _supported_fields(target_type)
        if target_raw is None:
            errors.append(
                ErrorRecord(
                    "CW6001",
                    f"修订目标不存在: {target_type}/{target_id}",
                    path,
                )
            )
            continue
        if field not in supported_fields:
            errors.append(
                ErrorRecord(
                    "CW6001",
                    f"修订目标 {target_type} 不支持字段 {field}",
                    f"{path}.field",
                    {"supported": sorted(supported_fields)},
                )
            )
            continue

        current_raw, current_path = _read_target_field(
            target_raw, target_type, field, target_path
        )
        if current_raw is None:
            errors.append(
                ErrorRecord(
                    "CW6001",
                    f"目标缺少字段 {field}",
                    current_path,
                )
            )
            continue

        try:
            old_normalized = _normalize_revision_value(
                old_value,
                target_type,
                field,
                unit,
                baseline_project.units,
            )
            new_normalized = _normalize_revision_value(
                new_value,
                target_type,
                field,
                unit,
                baseline_project.units,
            )
            current_normalized = _normalize_revision_value(
                current_raw,
                target_type,
                field,
                None,
                baseline_project.units,
            )
        except ProjectValidationError as exc:
            for error in exc.errors:
                error.path = f"{path}.{error.path}" if error.path else path
                errors.append(error)
            continue

        if not _values_equal(old_normalized, current_normalized):
            errors.append(
                ErrorRecord(
                    "CW6002",
                    f"修订基线值已过期: {field}",
                    f"{path}.old_value",
                    {
                        "expected_current": current_normalized,
                        "provided_old": old_normalized,
                        "target": f"{target_type}/{target_id}",
                    },
                )
            )
            continue

        if target_type == "gear" and field == "teeth":
            if not _is_positive_integer_value(new_normalized):
                errors.append(
                    ErrorRecord(
                        "CW3001",
                        "修订后的齿数必须为正整数",
                        f"{path}.new_value",
                    )
                )
                continue
            new_normalized = int(new_normalized)
        if target_type == "gear" and field == "module":
            if not _is_positive_number(new_normalized):
                errors.append(
                    ErrorRecord(
                        "CW3002",
                        "修订后的模数必须为正数",
                        f"{path}.new_value",
                    )
                )
                continue
        if target_type == "escapement":
            if field in {"inertia", "stiffness", "wheel_step_angle"}:
                if not _is_positive_number(new_normalized):
                    errors.append(
                        ErrorRecord(
                            "CW4001",
                            f"修订后的 {field} 必须为正数",
                            f"{path}.new_value",
                        )
                    )
                    continue
            if field == "releases_per_period" and not _is_positive_integer_value(
                new_normalized
            ):
                errors.append(
                    ErrorRecord(
                        "CW4001",
                        "修订后的每周期释放次数必须为正整数",
                        f"{path}.new_value",
                    )
                )
                continue
            if field == "release_phases":
                if not isinstance(new_normalized, list) or not new_normalized:
                    errors.append(
                        ErrorRecord(
                            "CW4001",
                            "修订后的释放相位必须是非空数组",
                            f"{path}.new_value",
                        )
                    )
                    continue

        changes.append(
            RevisionChange(
                id=revision_id,
                order=order,
                target_type=target_type,
                target_id=target_id,
                field=field,
                old_value=old_value,
                new_value=new_value,
                unit=unit,
                old_normalized=old_normalized,
                new_normalized=new_normalized,
                reason=reason,
            )
        )

    _raise_if_errors(errors)
    assert schema_version is not None
    revision_set = RevisionSet(
        project_id=project_id,
        schema_version=schema_version,
        changes=tuple(sorted(changes, key=lambda change: change.order)),
        raw=copy.deepcopy(raw),
    )

    revised_raw = copy.deepcopy(baseline_project.raw)
    applied: list[dict[str, Any]] = []
    for change in revision_set.changes:
        target_raw, target_path = _find_revision_target(
            revised_raw, change.target_type, change.target_id
        )
        if target_raw is None:
            raise ProjectValidationError(
                [
                    ErrorRecord(
                        "CW6001",
                        f"应用修订时目标消失: {change.target_type}/{change.target_id}",
                        f"revisions.{change.id}",
                    )
                ]
            )
        _write_target_field(
            target_raw,
            change.target_type,
            change.field,
            _denormalize_revision_value(
                change.new_normalized,
                change.target_type,
                change.field,
                baseline_project.units,
            ),
        )
        applied.append(
            {
                "id": change.id,
                "order": change.order,
                "target": f"{change.target_type}/{change.target_id}",
                "field": change.field,
                "old_value": change.old_value,
                "new_value": change.new_value,
                "unit": change.unit,
                "old_normalized": change.old_normalized,
                "new_normalized": change.new_normalized,
                "reason": change.reason,
            }
        )

    try:
        revised_project = parse_project(
            revised_raw,
            validate_geometry=False,
        )
    except ProjectValidationError as exc:
        wrapped = [
            ErrorRecord(
                "CW6003",
                f"修订后工程校验失败: {error.message}",
                error.path,
                {"original_code": error.code, **error.details},
            )
            for error in exc.errors
        ]
        raise ProjectValidationError(wrapped) from exc

    return (
        revised_project,
        revision_set,
        {
            "revision_ids": [change.id for change in revision_set.changes],
            "applied": applied,
        },
    )


def _parse_axes(
    raw_axes: Any,
    units: UnitSystem,
    errors: list[ErrorRecord],
) -> dict[str, Axis]:
    result: dict[str, Axis] = {}
    if not isinstance(raw_axes, list) or not raw_axes:
        errors.append(
            ErrorRecord("CW1001", "axes 必须是非空数组", "axes")
        )
        return result
    positions: dict[tuple[float, float, float], str] = {}
    for index, item in enumerate(raw_axes):
        path = f"axes[{index}]"
        if not isinstance(item, dict):
            errors.append(ErrorRecord("CW1001", "轴必须是对象", path))
            continue
        axis_id = _string(item.get("id"), f"{path}.id", errors, required=True)
        label = _string(
            item.get("label"), f"{path}.label", errors, default=axis_id or ""
        )
        position_raw = item.get("position")
        position_values: list[float] = []
        if not isinstance(position_raw, dict):
            errors.append(
                ErrorRecord("CW1001", "position 必须是对象", f"{path}.position")
            )
        else:
            for component in ("x", "y", "z"):
                value = _number(
                    position_raw.get(component),
                    f"{path}.position.{component}",
                    errors,
                    required=True,
                )
                position_values.append(
                    0.0 if value is None else units.length_to_m(value)
                )
        initial_angle = _number(
            item.get("initial_angle"),
            f"{path}.initial_angle",
            errors,
            default=0.0,
        )
        if axis_id is not None and axis_id in result:
            errors.append(
                ErrorRecord(
                    "CW2001", f"轴 id 重复: {axis_id}", f"{path}.id"
                )
            )
            continue
        if len(position_values) == 3 and axis_id is not None:
            key = tuple(round(value, 12) for value in position_values)
            if key in positions:
                errors.append(
                    ErrorRecord(
                        "CW3005",
                        f"轴 {axis_id} 与 {positions[key]} 位置重合",
                        f"{path}.position",
                    )
                )
            else:
                positions[key] = axis_id
            result[axis_id] = Axis(
                id=axis_id,
                label=label,
                position_m=(
                    position_values[0],
                    position_values[1],
                    position_values[2],
                ),
                initial_angle_rad=units.angle_to_rad(initial_angle or 0.0),
            )
    return result


def _parse_gears(
    raw_gears: Any,
    axes: dict[str, Axis],
    units: UnitSystem,
    errors: list[ErrorRecord],
) -> dict[str, Gear]:
    result: dict[str, Gear] = {}
    if not isinstance(raw_gears, list) or not raw_gears:
        errors.append(
            ErrorRecord("CW1001", "gears 必须是非空数组", "gears")
        )
        return result
    for index, item in enumerate(raw_gears):
        path = f"gears[{index}]"
        if not isinstance(item, dict):
            errors.append(ErrorRecord("CW1001", "齿轮必须是对象", path))
            continue
        gear_id = _string(item.get("id"), f"{path}.id", errors, required=True)
        axis_id = _string(
            item.get("axis_id"), f"{path}.axis_id", errors, required=True
        )
        teeth = _integer(
            item.get("teeth"), f"{path}.teeth", errors, required=True
        )
        module = _number(
            item.get("module"), f"{path}.module", errors, required=True
        )
        role = _string(
            item.get("role"), f"{path}.role", errors, default="wheel"
        )
        if gear_id is not None and gear_id in result:
            errors.append(
                ErrorRecord(
                    "CW2001", f"齿轮 id 重复: {gear_id}", f"{path}.id"
                )
            )
            continue
        if axis_id is not None and axis_id not in axes:
            errors.append(
                ErrorRecord(
                    "CW2002",
                    f"齿轮 {gear_id} 引用了不存在的轴 {axis_id}",
                    f"{path}.axis_id",
                )
            )
        if teeth is not None and teeth <= 0:
            errors.append(
                ErrorRecord(
                    "CW3001",
                    f"齿轮 {gear_id} 齿数必须为正整数，当前为 {teeth}",
                    f"{path}.teeth",
                )
            )
        if module is not None and module <= 0:
            errors.append(
                ErrorRecord(
                    "CW3002",
                    f"齿轮 {gear_id} 模数必须为正数，当前为 {module}",
                    f"{path}.module",
                )
            )
        if (
            gear_id is not None
            and axis_id is not None
            and teeth is not None
            and teeth > 0
            and module is not None
            and module > 0
        ):
            result[gear_id] = Gear(
                id=gear_id,
                axis_id=axis_id,
                teeth=teeth,
                module_m=units.length_to_m(module),
                role=role,
            )
    return result


def _parse_design_ratios(
    raw_design: Any, errors: list[ErrorRecord]
) -> dict[str, float]:
    if not isinstance(raw_design, dict):
        errors.append(
            ErrorRecord(
                "CW1001", "design_reference 必须是对象", "design_reference"
            )
        )
        return {}
    raw_ratios = raw_design.get("mesh_ratios")
    if not isinstance(raw_ratios, dict):
        errors.append(
            ErrorRecord(
                "CW1001",
                "design_reference.mesh_ratios 必须是对象",
                "design_reference.mesh_ratios",
            )
        )
        return {}
    result: dict[str, float] = {}
    for mesh_id, value in raw_ratios.items():
        ratio = _number(
            value,
            f"design_reference.mesh_ratios.{mesh_id}",
            errors,
            required=True,
        )
        if ratio is not None and ratio <= 0:
            errors.append(
                ErrorRecord(
                    "CW3003",
                    f"设计传动比必须为正数: {mesh_id}",
                    f"design_reference.mesh_ratios.{mesh_id}",
                )
            )
        elif ratio is not None:
            result[str(mesh_id)] = ratio
    return result


def _parse_meshes(
    raw_meshes: Any,
    gears: dict[str, Gear],
    design_ratios: dict[str, float],
    errors: list[ErrorRecord],
) -> dict[str, Mesh]:
    result: dict[str, Mesh] = {}
    if not isinstance(raw_meshes, list) or not raw_meshes:
        errors.append(
            ErrorRecord("CW1001", "meshes 必须是非空数组", "meshes")
        )
        return result
    for index, item in enumerate(raw_meshes):
        path = f"meshes[{index}]"
        if not isinstance(item, dict):
            errors.append(ErrorRecord("CW1001", "啮合边必须是对象", path))
            continue
        mesh_id = _string(item.get("id"), f"{path}.id", errors, required=True)
        branch_id = _string(
            item.get("branch_id"), f"{path}.branch_id", errors, required=True
        )
        driver_gear_id = _string(
            item.get("driver_gear_id"),
            f"{path}.driver_gear_id",
            errors,
            required=True,
        )
        driven_gear_id = _string(
            item.get("driven_gear_id"),
            f"{path}.driven_gear_id",
            errors,
            required=True,
        )
        engagement, direction_sign = _parse_engagement(item, path, errors)
        if mesh_id is not None and mesh_id in result:
            errors.append(
                ErrorRecord(
                    "CW2001", f"啮合 id 重复: {mesh_id}", f"{path}.id"
                )
            )
            continue
        driver = gears.get(driver_gear_id) if driver_gear_id else None
        driven = gears.get(driven_gear_id) if driven_gear_id else None
        if driver_gear_id and driver is None:
            errors.append(
                ErrorRecord(
                    "CW2002",
                    f"啮合 {mesh_id} 引用了不存在的主动齿轮 {driver_gear_id}",
                    f"{path}.driver_gear_id",
                )
            )
        if driven_gear_id and driven is None:
            errors.append(
                ErrorRecord(
                    "CW2002",
                    f"啮合 {mesh_id} 引用了不存在的从动齿轮 {driven_gear_id}",
                    f"{path}.driven_gear_id",
                )
            )
        if driver is not None and driven is not None:
            if driver.axis_id == driven.axis_id:
                errors.append(
                    ErrorRecord(
                        "CW2003",
                        f"啮合 {mesh_id} 连接了同一根轴 {driver.axis_id}，形成自环",
                        path,
                    )
                )
            if not math.isclose(
                driver.module_m,
                driven.module_m,
                rel_tol=1e-9,
                abs_tol=1e-12,
            ):
                errors.append(
                    ErrorRecord(
                        "CW3003",
                        f"啮合 {mesh_id} 两侧模数不一致",
                        path,
                        {
                            "driver_module_m": driver.module_m,
                            "driven_module_m": driven.module_m,
                        },
                    )
                )
        design_ratio = design_ratios.get(mesh_id or "")
        if mesh_id is not None and design_ratio is None:
            errors.append(
                ErrorRecord(
                    "CW1001",
                    f"啮合 {mesh_id} 缺少设计参考传动比",
                    f"design_reference.mesh_ratios.{mesh_id}",
                )
            )
        if (
            mesh_id is not None
            and branch_id is not None
            and driver_gear_id is not None
            and driven_gear_id is not None
            and engagement is not None
            and direction_sign is not None
            and design_ratio is not None
            and driver is not None
            and driven is not None
        ):
            result[mesh_id] = Mesh(
                id=mesh_id,
                branch_id=branch_id,
                driver_gear_id=driver_gear_id,
                driven_gear_id=driven_gear_id,
                engagement=engagement,
                direction_sign=direction_sign,
                design_ratio=design_ratio,
            )
    return result


def _parse_engagement(
    item: dict[str, Any], path: str, errors: list[ErrorRecord]
) -> tuple[str | None, int | None]:
    engagement_raw = item.get("engagement")
    direction_raw = item.get("direction")
    if engagement_raw is None and isinstance(direction_raw, str):
        engagement_raw = direction_raw
    if not isinstance(engagement_raw, str):
        errors.append(
            ErrorRecord(
                "CW3004",
                "啮合方向必须声明为 external 或 internal",
                f"{path}.engagement",
            )
        )
        return None, None
    normalized = engagement_raw.strip().lower()
    if normalized in {"external", "opposite", "opposed"}:
        engagement = "external"
        sign = -1
    elif normalized in {"internal", "same", "aligned"}:
        engagement = "internal"
        sign = 1
    else:
        errors.append(
            ErrorRecord(
                "CW3004",
                f"不支持的啮合方向 {engagement_raw!r}",
                f"{path}.engagement",
            )
        )
        return None, None
    explicit_sign = item.get("direction_sign")
    if explicit_sign is not None:
        if isinstance(explicit_sign, bool) or explicit_sign not in {-1, 1, -1.0, 1.0}:
            errors.append(
                ErrorRecord(
                    "CW3004",
                    "direction_sign 只能是 -1 或 +1",
                    f"{path}.direction_sign",
                )
            )
        elif int(explicit_sign) != sign:
            errors.append(
                ErrorRecord(
                    "CW3004",
                    "direction_sign 与 engagement 互相矛盾",
                    f"{path}.direction_sign",
                )
            )
    return engagement, sign


def _validate_graph(
    axes: dict[str, Axis],
    gears: dict[str, Gear],
    meshes: dict[str, Mesh],
    root_axis_id: str | None,
    errors: list[ErrorRecord],
) -> None:
    if root_axis_id is not None and root_axis_id not in axes:
        errors.append(
            ErrorRecord(
                "CW2002",
                f"驱动根轴不存在: {root_axis_id}",
                "drive_root_axis_id",
            )
        )
        return
    adjacency: dict[str, list[str]] = {axis_id: [] for axis_id in axes}
    indegree: dict[str, int] = {axis_id: 0 for axis_id in axes}
    edge_count = 0
    for mesh in meshes.values():
        if (
            mesh.driver_gear_id not in gears
            or mesh.driven_gear_id not in gears
        ):
            continue
        driver = gears[mesh.driver_gear_id]
        driven = gears[mesh.driven_gear_id]
        if driver.axis_id not in adjacency or driven.axis_id not in adjacency:
            continue
        adjacency[driver.axis_id].append(driven.axis_id)
        indegree[driven.axis_id] += 1
        edge_count += 1

    for axis_id, count in indegree.items():
        if count > 1:
            parents = [
                mesh.id
                for mesh in meshes.values()
                if gears[mesh.driven_gear_id].axis_id == axis_id
            ]
            errors.append(
                ErrorRecord(
                    "CW2005",
                    f"轴 {axis_id} 被 {count} 条啮合边驱动，轮系必须是单驱动树",
                    f"axes.{axis_id}",
                    {"driving_meshes": parents},
                )
            )

    if edge_count:
        in_degree_work = dict(indegree)
        queue = [axis_id for axis_id, value in in_degree_work.items() if value == 0]
        visited = 0
        while queue:
            axis_id = queue.pop()
            visited += 1
            for child in adjacency.get(axis_id, []):
                in_degree_work[child] -= 1
                if in_degree_work[child] == 0:
                    queue.append(child)
        if visited != len(axes):
            cycle_axes = [
                axis_id
                for axis_id, value in in_degree_work.items()
                if value > 0
            ]
            errors.append(
                ErrorRecord(
                    "CW2003",
                    "轮系拓扑存在环，拒绝推演",
                    "meshes",
                    {"cycle_axes": cycle_axes},
                )
            )
            return

    if root_axis_id is None or root_axis_id not in axes:
        return
    reachable: set[str] = set()
    stack = [root_axis_id]
    while stack:
        axis_id = stack.pop()
        if axis_id in reachable:
            continue
        reachable.add(axis_id)
        stack.extend(adjacency.get(axis_id, []))
    disconnected = sorted(set(axes) - reachable)
    if disconnected:
        errors.append(
            ErrorRecord(
                "CW2004",
                "存在无法从驱动根轴到达的轴",
                "axes",
                {"unreachable_axes": disconnected},
            )
        )


def _validate_mesh_geometry(
    axes: dict[str, Axis],
    gears: dict[str, Gear],
    meshes: dict[str, Mesh],
    errors: list[ErrorRecord],
) -> None:
    for mesh in meshes.values():
        driver = gears.get(mesh.driver_gear_id)
        driven = gears.get(mesh.driven_gear_id)
        if driver is None or driven is None:
            continue
        driver_axis = axes.get(driver.axis_id)
        driven_axis = axes.get(driven.axis_id)
        if driver_axis is None or driven_axis is None:
            continue
        actual_distance = math.dist(
            driver_axis.position_m,
            driven_axis.position_m,
        )
        expected_distance = (
            driver.teeth + driven.teeth
        ) * driver.module_m / 2.0
        tolerance = max(1.0e-6, expected_distance * 1.0e-6)
        if abs(actual_distance - expected_distance) > tolerance:
            errors.append(
                ErrorRecord(
                    "CW3006",
                    f"啮合 {mesh.id} 的轴中心距与节圆半径之和不一致",
                    f"meshes.{mesh.id}",
                    {
                        "actual_center_distance_m": actual_distance,
                        "expected_center_distance_m": expected_distance,
                        "tolerance_m": tolerance,
                    },
                )
            )


def _parse_escapement(
    raw: Any,
    axes: dict[str, Axis],
    gears: dict[str, Gear],
    units: UnitSystem,
    errors: list[ErrorRecord],
) -> Escapement | None:
    if not isinstance(raw, dict):
        errors.append(
            ErrorRecord("CW1001", "escapement 必须是对象", "escapement")
        )
        return None
    esc_id = _string(raw.get("id"), "escapement.id", errors, required=True)
    axis_id = _string(
        raw.get("axis_id"), "escapement.axis_id", errors, required=True
    )
    wheel_gear_id = _string(
        raw.get("wheel_gear_id"),
        "escapement.wheel_gear_id",
        errors,
        required=True,
    )
    inertia = _number(
        raw.get("inertia"), "escapement.inertia", errors, required=True
    )
    stiffness = _number(
        raw.get("stiffness"), "escapement.stiffness", errors, required=True
    )
    step_angle = _number(
        raw.get("wheel_step_angle"),
        "escapement.wheel_step_angle",
        errors,
        required=True,
    )
    releases_per_period = _integer(
        raw.get("releases_per_period"),
        "escapement.releases_per_period",
        errors,
        required=True,
    )
    phases = _angle_list(
        raw.get("release_phases"),
        "escapement.release_phases",
        units,
        errors,
    )
    if axis_id is not None and axis_id not in axes:
        errors.append(
            ErrorRecord(
                "CW2002",
                f"擒纵轴不存在: {axis_id}",
                "escapement.axis_id",
            )
        )
    wheel_gear = gears.get(wheel_gear_id) if wheel_gear_id else None
    if wheel_gear_id and wheel_gear is None:
        errors.append(
            ErrorRecord(
                "CW2002",
                f"擒纵轮齿轮不存在: {wheel_gear_id}",
                "escapement.wheel_gear_id",
            )
        )
    if wheel_gear is not None and axis_id is not None:
        if wheel_gear.axis_id != axis_id:
            errors.append(
                ErrorRecord(
                    "CW4001",
                    "擒纵轮齿轮不在声明的擒纵轴上",
                    "escapement.wheel_gear_id",
                    {
                        "gear_axis": wheel_gear.axis_id,
                        "declared_axis": axis_id,
                    },
                )
            )
    if inertia is not None and inertia <= 0:
        errors.append(
            ErrorRecord(
                "CW4001",
                "摆轮惯量必须为正数",
                "escapement.inertia",
            )
        )
    if stiffness is not None and stiffness <= 0:
        errors.append(
            ErrorRecord(
                "CW4001",
                "游丝刚度必须为正数",
                "escapement.stiffness",
            )
        )
    if step_angle is not None and not (0 < step_angle < 360):
        errors.append(
            ErrorRecord(
                "CW4001",
                "擒纵轮步进角必须在 (0, 360) 度内",
                "escapement.wheel_step_angle",
            )
        )
    if releases_per_period is not None and releases_per_period <= 0:
        errors.append(
            ErrorRecord(
                "CW4001",
                "每周期释放次数必须为正整数",
                "escapement.releases_per_period",
            )
        )
    if releases_per_period is not None and phases is not None:
        if len(phases) != releases_per_period:
            errors.append(
                ErrorRecord(
                    "CW4001",
                    "释放相位数量必须等于 releases_per_period",
                    "escapement.release_phases",
                )
            )
    if phases is not None:
        if len(set(round(phase, 12) for phase in phases)) != len(phases):
            errors.append(
                ErrorRecord(
                    "CW4001",
                    "释放相位不得重复",
                    "escapement.release_phases",
                )
            )
    if (
        esc_id is not None
        and axis_id is not None
        and wheel_gear_id is not None
        and inertia is not None
        and inertia > 0
        and stiffness is not None
        and stiffness > 0
        and step_angle is not None
        and 0 < step_angle < 360
        and releases_per_period is not None
        and releases_per_period > 0
        and phases is not None
        and len(phases) == releases_per_period
    ):
        return Escapement(
            id=esc_id,
            axis_id=axis_id,
            wheel_gear_id=wheel_gear_id,
            inertia_kg_m2=units.inertia_to_si(inertia),
            stiffness_nm_per_rad=units.stiffness_to_si(stiffness),
            wheel_step_rad=units.angle_to_rad(step_angle),
            releases_per_period=releases_per_period,
            release_phases_rad=tuple(sorted(phases)),
        )
    return None


def _parse_hands(
    raw_hands: Any,
    axes: dict[str, Axis],
    units: UnitSystem,
    errors: list[ErrorRecord],
) -> tuple[Hand, ...]:
    if raw_hands is None:
        return ()
    if not isinstance(raw_hands, list):
        errors.append(ErrorRecord("CW1001", "hands 必须是数组", "hands"))
        return ()
    result: list[Hand] = []
    seen: set[str] = set()
    for index, item in enumerate(raw_hands):
        path = f"hands[{index}]"
        if not isinstance(item, dict):
            errors.append(ErrorRecord("CW1001", "表针必须是对象", path))
            continue
        hand_id = _string(item.get("id"), f"{path}.id", errors, required=True)
        hand_name = _string(
            item.get("name"), f"{path}.name", errors, default=hand_id or ""
        )
        axis_id = _string(
            item.get("axis_id"), f"{path}.axis_id", errors, required=True
        )
        offset = _number(
            item.get("offset_angle"),
            f"{path}.offset_angle",
            errors,
            default=0.0,
        )
        if hand_id is not None:
            if hand_id in seen:
                errors.append(
                    ErrorRecord(
                        "CW2001", f"表针 id 重复: {hand_id}", f"{path}.id"
                    )
                )
                continue
            seen.add(hand_id)
        if axis_id is not None and axis_id not in axes:
            errors.append(
                ErrorRecord(
                    "CW2002",
                    f"表针 {hand_id} 引用了不存在的轴 {axis_id}",
                    f"{path}.axis_id",
                )
            )
            continue
        if hand_id is not None and axis_id is not None:
            result.append(
                Hand(
                    id=hand_id,
                    name=hand_name,
                    axis_id=axis_id,
                    offset_angle_rad=units.angle_to_rad(offset or 0.0),
                )
            )
    return tuple(result)


def _parse_timeline(
    raw: dict[str, Any],
    axes: dict[str, Axis],
    units: UnitSystem,
    errors: list[ErrorRecord],
) -> Timeline | None:
    raw_timeline = raw.get("timeline")
    if not isinstance(raw_timeline, dict):
        errors.append(
            ErrorRecord("CW1001", "timeline 必须是对象", "timeline")
        )
        return None
    raw_initial = raw_timeline.get("initial_state")
    if not isinstance(raw_initial, dict):
        errors.append(
            ErrorRecord(
                "CW1001",
                "timeline.initial_state 必须是对象",
                "timeline.initial_state",
            )
        )
        raw_initial = {}
    mainspring_turns = _number(
        raw_initial.get("mainspring_turns"),
        "timeline.initial_state.mainspring_turns",
        errors,
        default=0.0,
    )
    if mainspring_turns is not None and mainspring_turns < 0:
        errors.append(
            ErrorRecord(
                "CW5001",
                "初始上弦量不得为负",
                "timeline.initial_state.mainspring_turns",
            )
        )
    oscillating = raw_initial.get("oscillating", False)
    if not isinstance(oscillating, bool):
        errors.append(
            ErrorRecord(
                "CW5001",
                "oscillating 必须是布尔值",
                "timeline.initial_state.oscillating",
            )
        )
        oscillating = False
    phase = _number(
        raw_initial.get("oscillator_phase"),
        "timeline.initial_state.oscillator_phase",
        errors,
        default=0.0,
    )

    raw_segments = raw_timeline.get("segments")
    if not isinstance(raw_segments, list) or not raw_segments:
        errors.append(
            ErrorRecord(
                "CW5001",
                "timeline.segments 必须是非空数组",
                "timeline.segments",
            )
        )
        return None

    all_raw_operations: list[tuple[dict[str, Any], str]] = []
    raw_top_operations = raw.get("operations")
    if raw_top_operations is not None:
        if not isinstance(raw_top_operations, list):
            errors.append(
                ErrorRecord("CW5002", "operations 必须是数组", "operations")
            )
        else:
            for index, item in enumerate(raw_top_operations):
                all_raw_operations.append((item, f"operations[{index}]"))

    segment_defs: list[tuple[int, str, str, float, list[Operation]]] = []
    seen_segment_ids: set[str] = set()
    seen_sequences: set[int] = set()
    for index, item in enumerate(raw_segments):
        path = f"timeline.segments[{index}]"
        if not isinstance(item, dict):
            errors.append(ErrorRecord("CW5001", "演示段必须是对象", path))
            continue
        segment_id = _string(
            item.get("id"), f"{path}.id", errors, required=True
        )
        sequence = _integer(
            item.get("sequence"), f"{path}.sequence", errors, required=True
        )
        label = _string(
            item.get("label"), f"{path}.label", errors, default=segment_id or ""
        )
        duration = _number(
            item.get("duration"), f"{path}.duration", errors, required=True
        )
        if segment_id is not None:
            if segment_id in seen_segment_ids:
                errors.append(
                    ErrorRecord(
                        "CW2001",
                        f"演示段 id 重复: {segment_id}",
                        f"{path}.id",
                    )
                )
            seen_segment_ids.add(segment_id)
        if sequence is not None:
            if sequence <= 0:
                errors.append(
                    ErrorRecord(
                        "CW5001",
                        "演示段 sequence 必须为正整数",
                        f"{path}.sequence",
                    )
                )
            if sequence in seen_sequences:
                errors.append(
                    ErrorRecord(
                        "CW5001",
                        f"演示段 sequence 重复: {sequence}",
                        f"{path}.sequence",
                    )
                )
            seen_sequences.add(sequence)
        if duration is not None and duration <= 0:
            errors.append(
                ErrorRecord(
                    "CW5001",
                    "演示段时长必须为正数",
                    f"{path}.duration",
                )
            )
        nested_ops = item.get("operations", [])
        if nested_ops is not None:
            if not isinstance(nested_ops, list):
                errors.append(
                    ErrorRecord(
                        "CW5002",
                        "演示段 operations 必须是数组",
                        f"{path}.operations",
                    )
                )
            else:
                for op_index, op_item in enumerate(nested_ops):
                    if isinstance(op_item, dict) and "segment_id" not in op_item:
                        op_item = {**op_item, "segment_id": segment_id}
                    all_raw_operations.append(
                        (op_item, f"{path}.operations[{op_index}]")
                    )
        if (
            segment_id is not None
            and sequence is not None
            and sequence > 0
            and duration is not None
            and duration > 0
        ):
            segment_defs.append((sequence, segment_id, label, duration, []))

    valid_segment_ids = {item[1] for item in segment_defs}
    operations_by_segment: dict[str, list[Operation]] = {
        segment_id: [] for segment_id in valid_segment_ids
    }
    seen_operation_ids: set[str] = set()
    seen_operation_orders: set[tuple[str, int]] = set()
    for raw_op, path in all_raw_operations:
        if not isinstance(raw_op, dict):
            errors.append(ErrorRecord("CW5002", "操作必须是对象", path))
            continue
        op_id = _string(raw_op.get("id"), f"{path}.id", errors, required=True)
        op_sequence = _integer(
            raw_op.get("sequence"), f"{path}.sequence", errors, required=True
        )
        segment_id = _string(
            raw_op.get("segment_id"),
            f"{path}.segment_id",
            errors,
            required=True,
        )
        op_type = _string(
            raw_op.get("type"), f"{path}.type", errors, required=True
        )
        if op_id is not None:
            if op_id in seen_operation_ids:
                errors.append(
                    ErrorRecord(
                        "CW2001", f"操作 id 重复: {op_id}", f"{path}.id"
                    )
                )
            seen_operation_ids.add(op_id)
        if segment_id is not None:
            if segment_id not in valid_segment_ids:
                errors.append(
                    ErrorRecord(
                        "CW5002",
                        f"操作引用了不存在的演示段 {segment_id}",
                        f"{path}.segment_id",
                    )
                )
            elif op_sequence is not None:
                key = (segment_id, op_sequence)
                if key in seen_operation_orders:
                    errors.append(
                        ErrorRecord(
                            "CW5002",
                            f"演示段 {segment_id} 内操作 sequence 重复: {op_sequence}",
                            f"{path}.sequence",
                        )
                    )
                seen_operation_orders.add(key)
        if op_sequence is not None and op_sequence <= 0:
            errors.append(
                ErrorRecord(
                    "CW5002",
                    "操作 sequence 必须为正整数",
                    f"{path}.sequence",
                )
            )

        amount_turns = None
        target_axis_id = None
        target_angle_rad = None
        enabled = None
        normalized_type = op_type.strip().lower() if op_type else None
        if normalized_type == "wind":
            amount_turns = _number(
                raw_op.get("amount_turns"),
                f"{path}.amount_turns",
                errors,
                required=True,
            )
            if amount_turns is not None and amount_turns <= 0:
                errors.append(
                    ErrorRecord(
                        "CW5002",
                        "上弦量必须为正数",
                        f"{path}.amount_turns",
                    )
                )
        elif normalized_type == "set_hands":
            target_axis_id = _string(
                raw_op.get("target_axis_id"),
                f"{path}.target_axis_id",
                errors,
                required=True,
            )
            if target_axis_id is not None and target_axis_id not in axes:
                errors.append(
                    ErrorRecord(
                        "CW5002",
                        f"拨针目标轴不存在: {target_axis_id}",
                        f"{path}.target_axis_id",
                    )
                )
            target_angle = _number(
                raw_op.get("target_angle"),
                f"{path}.target_angle",
                errors,
                required=True,
            )
            if target_angle is not None:
                target_angle_rad = units.angle_to_rad(target_angle)
        elif normalized_type == "start_oscillation":
            enabled = True
        elif normalized_type == "stop_oscillation":
            enabled = False
        elif normalized_type == "set_oscillation":
            raw_enabled = raw_op.get("enabled")
            if not isinstance(raw_enabled, bool):
                errors.append(
                    ErrorRecord(
                        "CW5002",
                        "set_oscillation.enabled 必须是布尔值",
                        f"{path}.enabled",
                    )
                )
            else:
                enabled = raw_enabled
        else:
            errors.append(
                ErrorRecord(
                    "CW5002",
                    f"不支持的操作类型: {op_type}",
                    f"{path}.type",
                    {
                        "supported": [
                            "wind",
                            "set_hands",
                            "start_oscillation",
                            "stop_oscillation",
                            "set_oscillation",
                        ]
                    },
                )
            )
            continue

        if (
            op_id is not None
            and op_sequence is not None
            and op_sequence > 0
            and segment_id in operations_by_segment
            and normalized_type is not None
        ):
            operations_by_segment[segment_id].append(
                Operation(
                    id=op_id,
                    sequence=op_sequence,
                    segment_id=segment_id,
                    type=normalized_type,
                    amount_turns=amount_turns,
                    target_axis_id=target_axis_id,
                    target_angle_rad=target_angle_rad,
                    enabled=enabled,
                    raw=dict(raw_op),
                )
            )

    segments: list[Segment] = []
    for sequence, segment_id, label, duration, _ in sorted(segment_defs):
        segments.append(
            Segment(
                id=segment_id,
                sequence=sequence,
                label=label,
                duration_s=units.time_to_s(duration),
                operations=tuple(
                    sorted(
                        operations_by_segment[segment_id],
                        key=lambda operation: operation.sequence,
                    )
                ),
            )
        )

    if mainspring_turns is None or phase is None:
        return None
    return Timeline(
        initial_state=InitialState(
            mainspring_turns=mainspring_turns,
            oscillating=oscillating,
            oscillator_phase_rad=units.angle_to_rad(phase),
        ),
        segments=tuple(segments),
    )


def _parse_design_reference(
    raw_design: Any,
    axes: dict[str, Axis],
    design_ratios: dict[str, float],
    units: UnitSystem,
    errors: list[ErrorRecord],
) -> DesignReference | None:
    if not isinstance(raw_design, dict):
        return None
    raw_esc = raw_design.get("escapement")
    if not isinstance(raw_esc, dict):
        errors.append(
            ErrorRecord(
                "CW1001",
                "design_reference.escapement 必须是对象",
                "design_reference.escapement",
            )
        )
        return None
    inertia = _number(
        raw_esc.get("inertia"),
        "design_reference.escapement.inertia",
        errors,
        required=True,
    )
    stiffness = _number(
        raw_esc.get("stiffness"),
        "design_reference.escapement.stiffness",
        errors,
        required=True,
    )
    step_angle = _number(
        raw_esc.get("wheel_step_angle"),
        "design_reference.escapement.wheel_step_angle",
        errors,
        required=True,
    )
    releases_per_period = _integer(
        raw_esc.get("releases_per_period"),
        "design_reference.escapement.releases_per_period",
        errors,
        required=True,
    )
    phases = _angle_list(
        raw_esc.get("release_phases"),
        "design_reference.escapement.release_phases",
        units,
        errors,
    )
    timekeeping_axis_id = _string(
        raw_design.get("timekeeping_axis_id"),
        "design_reference.timekeeping_axis_id",
        errors,
        required=True,
    )
    if timekeeping_axis_id is not None and timekeeping_axis_id not in axes:
        errors.append(
            ErrorRecord(
                "CW2002",
                f"走时参考轴不存在: {timekeeping_axis_id}",
                "design_reference.timekeeping_axis_id",
            )
        )
    if (
        inertia is not None
        and inertia > 0
        and stiffness is not None
        and stiffness > 0
        and step_angle is not None
        and 0 < step_angle < 360
        and releases_per_period is not None
        and releases_per_period > 0
        and phases is not None
        and len(phases) == releases_per_period
        and timekeeping_axis_id is not None
        and timekeeping_axis_id in axes
    ):
        return DesignReference(
            mesh_ratios=design_ratios,
            escapement=DesignEscapement(
                inertia_kg_m2=units.inertia_to_si(inertia),
                stiffness_nm_per_rad=units.stiffness_to_si(stiffness),
                wheel_step_rad=units.angle_to_rad(step_angle),
                releases_per_period=releases_per_period,
                release_phases_rad=tuple(sorted(phases)),
            ),
            timekeeping_axis_id=timekeeping_axis_id,
        )
    return None


def _validate_escapement_anchor(
    escapement: Escapement | None,
    axes: dict[str, Axis],
    meshes: dict[str, Mesh],
    gears: dict[str, Gear],
    errors: list[ErrorRecord],
) -> None:
    if escapement is None:
        return
    reachable = False
    for mesh in meshes.values():
        if gears[mesh.driven_gear_id].axis_id == escapement.axis_id:
            reachable = True
            break
    if not reachable:
        errors.append(
            ErrorRecord(
                "CW4001",
                "擒纵轴未被任何啮合边驱动，无法把擒纵周期传递到轮系",
                "escapement.axis_id",
            )
        )


def _find_revision_target(
    raw_project: dict[str, Any], target_type: str, target_id: str
) -> tuple[Any | None, str]:
    if target_type == "gear":
        collection = raw_project.get("gears")
        base_path = "gears"
    elif target_type == "axis":
        collection = raw_project.get("axes")
        base_path = "axes"
    elif target_type == "escapement":
        raw_escapement = raw_project.get("escapement")
        if isinstance(raw_escapement, dict) and raw_escapement.get("id") == target_id:
            return raw_escapement, "escapement"
        return None, "escapement"
    else:
        return None, target_type
    if not isinstance(collection, list):
        return None, base_path
    for index, item in enumerate(collection):
        if isinstance(item, dict) and item.get("id") == target_id:
            return item, f"{base_path}[{index}]"
    return None, base_path


def _supported_fields(target_type: str) -> set[str]:
    if target_type == "gear":
        return _GEAR_FIELDS
    if target_type == "escapement":
        return _ESCAPEMENT_FIELDS
    if target_type == "axis":
        return _AXIS_FIELDS
    return set()


def _read_target_field(
    target_raw: dict[str, Any],
    target_type: str,
    field: str,
    target_path: str,
) -> tuple[Any | None, str]:
    if target_type == "axis" and field.startswith("position_"):
        position = target_raw.get("position")
        component = field.removeprefix("position_")
        if isinstance(position, dict):
            value = position.get(component)
            return value, f"{target_path}.position.{component}"
        return None, f"{target_path}.position.{component}"
    value = target_raw.get(field)
    return value, f"{target_path}.{field}"


def _write_target_field(
    target_raw: dict[str, Any],
    target_type: str,
    field: str,
    value: Any,
) -> None:
    if target_type == "axis" and field.startswith("position_"):
        component = field.removeprefix("position_")
        target_raw.setdefault("position", {})[component] = value
        return
    target_raw[field] = value


def _normalize_revision_value(
    value: Any,
    target_type: str,
    field: str,
    declared_unit: str | None,
    units: UnitSystem,
) -> Any:
    if field == "release_phases":
        if not isinstance(value, list):
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                value = [value]
            else:
                raise ProjectValidationError(
                    [
                        ErrorRecord(
                            "CW6001",
                            "release_phases 必须是数值数组",
                            "value",
                        )
                    ]
                )
        if declared_unit is not None:
            return [units.angle_to_rad_from(float(v), declared_unit) for v in value]
        return [units.angle_to_rad(float(v)) for v in value]
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ProjectValidationError(
            [ErrorRecord("CW6001", f"{field} 必须是数值", "value")]
        )
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ProjectValidationError(
            [ErrorRecord("CW6001", f"{field} 必须是有限数值", "value")]
        )
    if field in _DIMENSIONLESS_FIELDS:
        if declared_unit not in {None, "teeth", "count", "dimensionless"}:
            raise ProjectValidationError(
                [
                    ErrorRecord(
                        "CW1002",
                        f"{field} 不应使用单位 {declared_unit!r}",
                        "value",
                    )
                ]
            )
        return int(numeric) if numeric.is_integer() else numeric
    category = unit_for_field(field)
    if category is None:
        return numeric
    if declared_unit is None:
        declared_unit = getattr(units, category)
    converters = {
        "length": units.length_to_m_from,
        "angle": units.angle_to_rad_from,
        "inertia": units.inertia_to_si_from,
        "stiffness": units.stiffness_to_si_from,
        "time": units.time_to_s_from,
    }
    return converters[category](numeric, declared_unit)


def _denormalize_revision_value(
    normalized: Any,
    target_type: str,
    field: str,
    units: UnitSystem,
) -> Any:
    if field == "release_phases":
        scale = units.scale("angle")
        return [rad / scale for rad in normalized]
    if field in _DIMENSIONLESS_FIELDS:
        return normalized
    category = unit_for_field(field)
    if category is None:
        return normalized
    project_unit = getattr(units, category)
    scale_by_category = {
        "length": units.length_to_m_from,
        "angle": units.angle_to_rad_from,
        "inertia": units.inertia_to_si_from,
        "stiffness": units.stiffness_to_si_from,
        "time": units.time_to_s_from,
    }
    scale = scale_by_category[category](1.0, project_unit)
    return normalized / scale


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            _values_equal(a, b) for a, b in zip(left, right)
        )
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return math.isclose(
            float(left), float(right), rel_tol=1e-9, abs_tol=1e-12
        )
    return left == right


def _angle_list(
    value: Any,
    path: str,
    units: UnitSystem,
    errors: list[ErrorRecord],
) -> tuple[float, ...] | None:
    if not isinstance(value, list) or not value:
        errors.append(
            ErrorRecord("CW4001", "释放相位必须是非空数组", path)
        )
        return None
    result: list[float] = []
    for index, item in enumerate(value):
        numeric = _number(item, f"{path}[{index}]", errors, required=True)
        if numeric is not None:
            result.append(units.angle_to_rad(numeric) % (2.0 * math.pi))
    return tuple(result) if len(result) == len(value) else None


def _string(
    value: Any,
    path: str,
    errors: list[ErrorRecord],
    *,
    required: bool = False,
    default: str = "",
) -> str | None:
    if value is None:
        if required:
            errors.append(ErrorRecord("CW1001", "缺少必填字段", path))
        return None
    if not isinstance(value, str) or (required and not value.strip()):
        errors.append(ErrorRecord("CW1001", "字段必须是非空字符串", path))
        return None
    return value


def _number(
    value: Any,
    path: str,
    errors: list[ErrorRecord],
    *,
    required: bool = False,
    default: float | None = None,
) -> float | None:
    if value is None:
        if required:
            errors.append(ErrorRecord("CW1001", "缺少必填数值字段", path))
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(ErrorRecord("CW1001", "字段必须是数值", path))
        return None
    numeric = float(value)
    if not math.isfinite(numeric):
        errors.append(ErrorRecord("CW1001", "字段必须是有限数值", path))
        return None
    return numeric


def _integer(
    value: Any,
    path: str,
    errors: list[ErrorRecord],
    *,
    required: bool = False,
) -> int | None:
    numeric = _number(value, path, errors, required=required)
    if numeric is None:
        return None
    if not numeric.is_integer():
        errors.append(ErrorRecord("CW1001", "字段必须是整数", path))
        return None
    return int(numeric)


def _is_positive_integer_value(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value).is_integer()
        and float(value) > 0
    )


def _is_positive_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) > 0
    )


def _raise_if_errors(errors: Iterable[ErrorRecord]) -> None:
    collected = list(errors)
    if collected:
        raise ProjectValidationError(collected)
