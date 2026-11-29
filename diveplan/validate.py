"""Structural, dimensional, referential, and physical validation."""

from __future__ import annotations

import math
from typing import Any, Iterable

from .errors import fail
from .fields import in_terrain_domain, terrain_depth_at
from .util import is_number


SUPPORTED_SCHEMA = "1.0"
TOL = 1e-6


def _mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise fail("DIVE-E003", f"{path} 必须是对象", path=path)
    return value


def _sequence(value: Any, path: str, minimum: int = 0) -> list[Any]:
    if not isinstance(value, list):
        raise fail("DIVE-E003", f"{path} 必须是数组", path=path)
    if len(value) < minimum:
        raise fail("DIVE-E003", f"{path} 至少需要 {minimum} 个元素", path=path)
    return value


def _number(value: Any, path: str) -> float:
    if not is_number(value):
        raise fail("DIVE-E003", f"{path} 必须是数值", path=path)
    number = float(value)
    if not math.isfinite(number):
        raise fail("DIVE-E010", f"{path} 必须是有限数值", path=path)
    return number


def _positive(value: Any, path: str, *, allow_zero: bool = False) -> float:
    number = _number(value, path)
    if allow_zero:
        if number < 0.0:
            raise fail("DIVE-E010", f"{path} 不能为负", path=path)
    elif number <= 0.0:
        raise fail("DIVE-E010", f"{path} 必须大于 0", path=path)
    return number


def _require(mapping: dict[str, Any], key: str, path: str) -> Any:
    if key not in mapping:
        raise fail("DIVE-E003", f"{path}.{key} 缺失", path=f"{path}.{key}")
    return mapping[key]


def _unique_ids(items: Iterable[dict[str, Any]], kind: str) -> None:
    seen: set[str] = set()
    for index, item in enumerate(items):
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id:
            raise fail("DIVE-E003", f"{kind}[{index}].id 必须是非空字符串", kind=kind)
        if item_id in seen:
            raise fail(
                "DIVE-E005",
                f"{kind} 出现重复 id: {item_id}",
                kind=kind,
                id=item_id,
            )
        seen.add(item_id)


def _validate_terrain(project: dict[str, Any]) -> None:
    terrain = _mapping(_require(project, "terrain", "project"), "terrain")
    grid = _mapping(_require(terrain, "grid", "terrain"), "terrain.grid")
    x_values = _sequence(_require(grid, "x_m", "terrain.grid"), "terrain.grid.x_m", 2)
    y_values = _sequence(_require(grid, "y_m", "terrain.grid"), "terrain.grid.y_m", 2)
    matrix = _sequence(
        _require(grid, "depth_m", "terrain.grid"), "terrain.grid.depth_m", 2
    )

    x = [_number(value, f"terrain.grid.x_m[{i}]") for i, value in enumerate(x_values)]
    y = [_number(value, f"terrain.grid.y_m[{i}]") for i, value in enumerate(y_values)]
    for index in range(1, len(x)):
        if x[index] <= x[index - 1]:
            raise fail(
                "DIVE-E003",
                "terrain.grid.x_m 必须严格递增",
                index=index,
            )
    for index in range(1, len(y)):
        if y[index] <= y[index - 1]:
            raise fail(
                "DIVE-E003",
                "terrain.grid.y_m 必须严格递增",
                index=index,
            )

    if len(matrix) != len(y):
        raise fail(
            "DIVE-E003",
            "地形 depth_m 行数与 y_m 长度不一致",
            expected=len(y),
            actual=len(matrix),
        )
    for row_index, row in enumerate(matrix):
        cells = _sequence(row, f"terrain.grid.depth_m[{row_index}]", len(x))
        if len(cells) != len(x):
            raise fail(
                "DIVE-E003",
                "地形 depth_m 列数与 x_m 长度不一致",
                row=row_index,
                expected=len(x),
                actual=len(cells),
            )
        for col_index, cell in enumerate(cells):
            value = _number(cell, f"terrain.grid.depth_m[{row_index}][{col_index}]")
            if value <= 0.0:
                raise fail(
                    "DIVE-E006",
                    "地形水深必须大于 0",
                    row=row_index,
                    col=col_index,
                    value=value,
                )

    declared_max = _positive(_require(terrain, "max_depth_m", "terrain"), "terrain.max_depth_m")
    actual_max = max(max(float(v) for v in row) for row in matrix)
    if declared_max + TOL < actual_max:
        raise fail(
            "DIVE-E003",
            "terrain.max_depth_m 小于网格实际最大水深",
            declared_max=declared_max,
            actual_max=actual_max,
        )
    interpolation = terrain.get("interpolation", "bilinear")
    if interpolation != "bilinear":
        raise fail(
            "DIVE-E003",
            "仅支持 bilinear 地形插值",
            interpolation=interpolation,
        )


def _validate_water(project: dict[str, Any]) -> None:
    water = _mapping(_require(project, "water", "project"), "water")
    for key in [
        "background_ntu",
        "clear_water_attenuation_per_m",
        "turbidity_attenuation_per_ntu_per_m",
        "depth_light_attenuation_per_m",
        "reference_contrast",
        "contrast_threshold",
        "max_visual_distance_m",
    ]:
        _positive(_require(water, key, "water"), f"water.{key}", allow_zero=key.startswith("background"))

    if float(water["reference_contrast"]) <= float(water["contrast_threshold"]):
        raise fail(
            "DIVE-E010",
            "water.reference_contrast 必须大于 contrast_threshold",
        )
    event_interval = water.get("event_interval", "start_inclusive_end_exclusive")
    if event_interval != "start_inclusive_end_exclusive":
        raise fail(
            "DIVE-E010",
            "仅支持 start_inclusive_end_exclusive 事件边界口径",
            event_interval=event_interval,
        )

    thresholds = _sequence(
        _require(water, "grade_thresholds", "water"),
        "water.grade_thresholds",
        1,
    )
    previous: float | None = None
    grade_names: set[str] = set()
    for index, item in enumerate(thresholds):
        item = _mapping(item, f"water.grade_thresholds[{index}]")
        name = _require(item, "grade", f"water.grade_thresholds[{index}]")
        if not isinstance(name, str) or not name:
            raise fail("DIVE-E010", "浑浊等级名称必须是非空字符串", index=index)
        if name in grade_names:
            raise fail("DIVE-E005", f"浑浊等级重复: {name}", grade=name)
        grade_names.add(name)
        maximum = _require(item, "max_ntu", f"water.grade_thresholds[{index}]")
        if maximum is None:
            if index != len(thresholds) - 1:
                raise fail(
                    "DIVE-E010",
                    "只有最后一个浑浊等级允许 max_ntu=null",
                    index=index,
                )
            previous = None
        else:
            number = _positive(maximum, f"water.grade_thresholds[{index}].max_ntu")
            if previous is not None and number <= previous:
                raise fail(
                    "DIVE-E010",
                    "浑浊等级阈值必须严格递增",
                    index=index,
                )
            previous = number

    bands = _sequence(
        _require(water, "visibility_bands", "water"),
        "water.visibility_bands",
        1,
    )
    previous_band: float | None = None
    band_names: set[str] = set()
    for index, item in enumerate(bands):
        item = _mapping(item, f"water.visibility_bands[{index}]")
        name = _require(item, "band", f"water.visibility_bands[{index}]")
        if not isinstance(name, str) or not name:
            raise fail("DIVE-E010", "能见度区段名称必须是非空字符串", index=index)
        if name in band_names:
            raise fail("DIVE-E005", f"能见度区段重复: {name}", band=name)
        band_names.add(name)
        minimum = _positive(
            _require(item, "min_m", f"water.visibility_bands[{index}]"),
            f"water.visibility_bands[{index}].min_m",
            allow_zero=True,
        )
        if previous_band is not None and minimum >= previous_band:
            raise fail(
                "DIVE-E010",
                "能见度区段 min_m 必须严格递减",
                index=index,
            )
        previous_band = minimum
    if float(bands[-1]["min_m"]) != 0.0:
        raise fail("DIVE-E010", "最后一个能见度区段的 min_m 必须为 0")


def _validate_turbidity(project: dict[str, Any]) -> None:
    turbidity = _mapping(_require(project, "turbidity", "project"), "turbidity")
    zones = _sequence(_require(turbidity, "zones", "turbidity"), "turbidity.zones", 1)
    for index, raw in enumerate(zones):
        zone = _mapping(raw, f"turbidity.zones[{index}]")
        for key in [
            "x_min_m",
            "x_max_m",
            "y_min_m",
            "y_max_m",
            "depth_min_m",
            "depth_max_m",
            "base_ntu",
            "vertical_gradient_ntu_per_m",
            "lateral_gradient_ntu_per_m",
        ]:
            _number(_require(zone, key, f"turbidity.zones[{index}]"), f"turbidity.zones[{index}].{key}")
        if float(zone["x_min_m"]) >= float(zone["x_max_m"]):
            raise fail("DIVE-E010", "浑浊区 x 范围非法", zone=zone.get("id"))
        if float(zone["y_min_m"]) >= float(zone["y_max_m"]):
            raise fail("DIVE-E010", "浑浊区 y 范围非法", zone=zone.get("id"))
        if float(zone["depth_min_m"]) < 0.0:
            raise fail("DIVE-E006", "浑浊区最小深度不能为负", zone=zone.get("id"))
        if float(zone["depth_min_m"]) >= float(zone["depth_max_m"]):
            raise fail("DIVE-E010", "浑浊区深度范围非法", zone=zone.get("id"))
        if float(zone["base_ntu"]) < 0.0:
            raise fail("DIVE-E010", "浑浊区 base_ntu 不能为负", zone=zone.get("id"))
    _unique_ids(zones, "turbidity zone")


def _validate_events(project: dict[str, Any]) -> None:
    events = _sequence(_require(project, "events", "project"), "events")
    zone_ids = {str(zone["id"]) for zone in project["turbidity"]["zones"]}
    for index, raw in enumerate(events):
        event = _mapping(raw, f"events[{index}]")
        zone_id = _require(event, "zone_id", f"events[{index}]")
        if zone_id not in zone_ids:
            raise fail(
                "DIVE-E004",
                f"事件引用了不存在的浑浊区: {zone_id}",
                event=event.get("id"),
                zone_id=zone_id,
            )
        start = _positive(_require(event, "start_s", f"events[{index}]"), f"events[{index}].start_s", allow_zero=True)
        end = _positive(_require(event, "end_s", f"events[{index}]"), f"events[{index}].end_s", allow_zero=True)
        if end <= start:
            raise fail(
                "DIVE-E009",
                "事件区间必须满足 start_s < end_s",
                event=event.get("id"),
                start_s=start,
                end_s=end,
            )
        _number(event.get("delta_ntu", 0.0), f"events[{index}].delta_ntu")
        scale = _number(event.get("scale", 1.0), f"events[{index}].scale")
        if scale < 0.0:
            raise fail("DIVE-E010", "事件 scale 不能为负", event=event.get("id"))
    _unique_ids(events, "event")

    by_zone: dict[str, list[dict[str, Any]]] = {}
    for event in events:
        by_zone.setdefault(str(event["zone_id"]), []).append(event)
    for zone_id, zone_events in by_zone.items():
        ordered = sorted(zone_events, key=lambda item: float(item["start_s"]))
        for previous, current in zip(ordered, ordered[1:]):
            if float(current["start_s"]) < float(previous["end_s"]) - TOL:
                raise fail(
                    "DIVE-E009",
                    "同一浑浊区的浑浊事件区间不能重叠",
                    zone_id=zone_id,
                    previous=previous.get("id"),
                    current=current.get("id"),
                )


def _validate_depth_point(
    project: dict[str, Any],
    x: float,
    y: float,
    depth: float,
    *,
    path: str,
    entity_id: str | None = None,
) -> None:
    terrain = project["terrain"]
    training = project["training"]
    if not in_terrain_domain(terrain, x, y):
        raise fail(
            "DIVE-E006",
            f"{path} 的平面位置超出地形网格",
            entity_id=entity_id,
            x_m=x,
            y_m=y,
            x_domain=[terrain["grid"]["x_m"][0], terrain["grid"]["x_m"][-1]],
            y_domain=[terrain["grid"]["y_m"][0], terrain["grid"]["y_m"][-1]],
        )
    if depth < -TOL:
        raise fail(
            "DIVE-E006",
            f"{path} 深度不能为负",
            entity_id=entity_id,
            depth_m=depth,
        )
    max_training = float(training["max_depth_m"])
    if depth > max_training + TOL:
        raise fail(
            "DIVE-E006",
            f"{path} 深度超过训练深度上限",
            entity_id=entity_id,
            depth_m=depth,
            max_training_depth_m=max_training,
        )
    seabed = terrain_depth_at(terrain, x, y)
    if depth > seabed + 0.05:
        raise fail(
            "DIVE-E006",
            f"{path} 深度超过该位置地形水深",
            entity_id=entity_id,
            depth_m=depth,
            seabed_depth_m=seabed,
        )


def _validate_route(project: dict[str, Any]) -> None:
    route = _mapping(_require(project, "route", "project"), "route")
    segments = _sequence(_require(route, "segments", "route"), "route.segments", 1)
    _unique_ids(segments, "route segment")

    for index, raw in enumerate(segments):
        segment = _mapping(raw, f"route.segments[{index}]")
        start = _positive(_require(segment, "start_s", f"route.segments[{index}]"), f"route.segments[{index}].start_s", allow_zero=True)
        end = _positive(_require(segment, "end_s", f"route.segments[{index}]"), f"route.segments[{index}].end_s", allow_zero=True)
        if end <= start:
            raise fail(
                "DIVE-E008",
                "路线分段必须满足 start_s < end_s",
                segment=segment.get("id"),
            )
        samples = _sequence(
            _require(segment, "samples", f"route.segments[{index}]"),
            f"route.segments[{index}].samples",
            2,
        )
        previous_t: float | None = None
        for sample_index, raw_sample in enumerate(samples):
            sample = _mapping(raw_sample, f"route.segments[{index}].samples[{sample_index}]")
            t_s = _number(
                _require(sample, "t_s", f"route.segments[{index}].samples[{sample_index}]"),
                f"route.segments[{index}].samples[{sample_index}].t_s",
            )
            x = _number(_require(sample, "x_m", ""), f"route.segments[{index}].samples[{sample_index}].x_m")
            y = _number(_require(sample, "y_m", ""), f"route.segments[{index}].samples[{sample_index}].y_m")
            depth = _number(_require(sample, "depth_m", ""), f"route.segments[{index}].samples[{sample_index}].depth_m")
            if previous_t is not None and t_s <= previous_t + TOL:
                raise fail(
                    "DIVE-E007",
                    "路线采样时间必须严格递增",
                    segment=segment.get("id"),
                    sample_index=sample_index,
                    previous_t_s=previous_t,
                    t_s=t_s,
                )
            previous_t = t_s
            _validate_depth_point(
                project,
                x,
                y,
                depth,
                path=f"route.segments[{index}].samples[{sample_index}]",
                entity_id=segment.get("id"),
            )

        if abs(float(samples[0]["t_s"]) - start) > TOL:
            raise fail(
                "DIVE-E007",
                "路线首采样时刻必须等于分段 start_s",
                segment=segment.get("id"),
                start_s=start,
                first_t_s=samples[0]["t_s"],
            )
        if abs(float(samples[-1]["t_s"]) - end) > TOL:
            raise fail(
                "DIVE-E007",
                "路线末采样时刻必须等于分段 end_s",
                segment=segment.get("id"),
                end_s=end,
                last_t_s=samples[-1]["t_s"],
            )

    ordered = sorted(segments, key=lambda item: float(item["start_s"]))
    if ordered != segments:
        raise fail("DIVE-E008", "route.segments 必须按 start_s 升序排列且不重叠")
    for index, (previous, current) in enumerate(zip(segments, segments[1:])):
        if abs(float(current["start_s"]) - float(previous["end_s"])) > TOL:
            raise fail(
                "DIVE-E008",
                "路线分段之间必须首尾相接，不允许重叠或断裂",
                previous=previous.get("id"),
                current=current.get("id"),
            )
        previous_last = previous["samples"][-1]
        current_first = current["samples"][0]
        for key in ["x_m", "y_m", "depth_m"]:
            if abs(float(previous_last[key]) - float(current_first[key])) > 0.05:
                raise fail(
                    "DIVE-E008",
                    "相邻路线分段边界的位置不连续",
                    previous=previous.get("id"),
                    current=current.get("id"),
                    field=key,
                    previous_value=previous_last[key],
                    current_value=current_first[key],
                )


def _validate_actions(project: dict[str, Any]) -> None:
    actions = _sequence(_require(project, "actions", "project"), "actions", 1)
    _unique_ids(actions, "action")
    segments = {str(segment["id"]): segment for segment in project["route"]["segments"]}
    for index, raw in enumerate(actions):
        action = _mapping(raw, f"actions[{index}]")
        action_id = action.get("id")
        segment_id = _require(action, "segment_id", f"actions[{index}]")
        if segment_id not in segments:
            raise fail(
                "DIVE-E004",
                f"动作引用了不存在的路线分段: {segment_id}",
                action=action_id,
                segment_id=segment_id,
            )
        segment = segments[str(segment_id)]
        t_s = _number(_require(action, "t_s", f"actions[{index}]"), f"actions[{index}].t_s")
        if t_s < float(segment["start_s"]) - TOL or t_s > float(segment["end_s"]) + TOL:
            raise fail(
                "DIVE-E011",
                "动作计划时刻不在所属路线分段内",
                action=action_id,
                t_s=t_s,
                segment_id=segment_id,
                segment_interval=[segment["start_s"], segment["end_s"]],
            )
        heading = _number(_require(action, "heading_deg", f"actions[{index}]"), f"actions[{index}].heading_deg")
        if heading < 0.0 or heading >= 360.0:
            raise fail(
                "DIVE-E010",
                "动作朝向必须在 [0, 360) 度内",
                action=action_id,
                heading_deg=heading,
            )
        minimum = _positive(
            _require(action, "min_visibility_m", f"actions[{index}]"),
            f"actions[{index}].min_visibility_m",
        )
        if minimum <= 0.0:
            raise fail("DIVE-E010", "动作最低能见度必须大于 0", action=action_id)
        max_angle = _positive(
            _require(action, "max_reference_angle_deg", f"actions[{index}]"),
            f"actions[{index}].max_reference_angle_deg",
        )
        if max_angle > 180.0:
            raise fail(
                "DIVE-E010",
                "动作最大参照夹角不能超过 180 度",
                action=action_id,
            )
        reference = _mapping(
            _require(action, "reference", f"actions[{index}]"),
            f"actions[{index}].reference",
        )
        x = _number(_require(reference, "x_m", ""), f"actions[{index}].reference.x_m")
        y = _number(_require(reference, "y_m", ""), f"actions[{index}].reference.y_m")
        depth = _number(_require(reference, "depth_m", ""), f"actions[{index}].reference.depth_m")
        _validate_depth_point(
            project,
            x,
            y,
            depth,
            path=f"actions[{index}].reference",
            entity_id=action_id,
        )


def _validate_training_and_rules(project: dict[str, Any]) -> None:
    training = _mapping(_require(project, "training", "project"), "training")
    _positive(_require(training, "max_depth_m", "training"), "training.max_depth_m")
    _positive(
        _require(training, "sampling_interval_s", "training"),
        "training.sampling_interval_s",
    )
    _positive(training.get("time_origin_s", 0.0), "training.time_origin_s", allow_zero=True)
    rules = _mapping(_require(project, "cause_rules", "project"), "cause_rules")
    turbidity = _positive(
        _require(rules, "turbidity_min_ntu", "cause_rules"),
        "cause_rules.turbidity_min_ntu",
        allow_zero=True,
    )
    depth = _positive(
        _require(rules, "depth_min_m", "cause_rules"),
        "cause_rules.depth_min_m",
        allow_zero=True,
    )
    heading = _positive(
        _require(rules, "heading_min_deg", "cause_rules"),
        "cause_rules.heading_min_deg",
        allow_zero=True,
    )
    share = _positive(
        _require(rules, "secondary_share_min", "cause_rules"),
        "cause_rules.secondary_share_min",
        allow_zero=True,
    )
    if depth > float(project["training"]["max_depth_m"]):
        raise fail(
            "DIVE-E010",
            "cause_rules.depth_min_m 不能高于训练深度上限",
            depth_min_m=depth,
            max_depth_m=project["training"]["max_depth_m"],
        )
    if heading > 180.0:
        raise fail("DIVE-E010", "cause_rules.heading_min_deg 不能超过 180")
    if share > 1.0:
        raise fail("DIVE-E010", "cause_rules.secondary_share_min 必须在 [0,1]")
    if turbidity < 0.0:
        raise fail("DIVE-E010", "cause_rules.turbidity_min_ntu 不能为负")


def validate_revision_entries(
    project: dict[str, Any],
    revisions: list[dict[str, Any]],
) -> None:
    """Validate a list of revision entries against the current project."""
    revisions = _sequence(revisions, "revisions")
    _unique_ids(revisions, "revision")
    segments = {str(item["id"]) for item in project["route"]["segments"]}
    zones = {str(item["id"]) for item in project["turbidity"]["zones"]}
    events = {str(item["id"]) for item in project["events"]}
    actions = {str(item["id"]) for item in project["actions"]}
    supported = {
        "route_segment",
        "turbidity_param",
        "turbidity_event",
        "water_param",
        "action_threshold",
        "action_reference",
    }
    for index, raw in enumerate(revisions):
        revision = _mapping(raw, f"revisions[{index}]")
        revision_id = revision.get("id")
        revision_type = _require(revision, "type", f"revisions[{index}]")
        if revision_type not in supported:
            raise fail(
                "DIVE-E013",
                f"不支持的修订类型: {revision_type}",
                revision=revision_id,
                type=revision_type,
            )
        target_id = _require(revision, "target_id", f"revisions[{index}]")
        path = _require(revision, "path", f"revisions[{index}]")
        if not isinstance(path, str) or not path:
            raise fail("DIVE-E012", "修订 path 必须是非空字符串", revision=revision_id)
        if "value" not in revision:
            raise fail("DIVE-E012", "修订缺少 value", revision=revision_id)
        exists = True
        if revision_type == "route_segment":
            exists = target_id in segments
        elif revision_type == "turbidity_param":
            exists = target_id in zones or target_id == "WATER"
        elif revision_type == "turbidity_event":
            exists = target_id in events
        elif revision_type in {"action_threshold", "action_reference"}:
            exists = target_id in actions
        elif revision_type == "water_param":
            exists = target_id == "WATER"
        if not exists:
            raise fail(
                "DIVE-E012",
                f"修订目标节点不存在: {target_id}",
                revision=revision_id,
                target_id=target_id,
                type=revision_type,
            )


def validate_project(project: dict[str, Any], *, check_revisions: bool = True) -> None:
    """Raise :class:`BusinessError` on the first business-invalid condition."""
    project = _mapping(project, "project")
    version = _require(project, "schema_version", "project")
    if version != SUPPORTED_SCHEMA:
        raise fail(
            "DIVE-E002",
            f"不支持的 schema_version: {version}",
            supported=SUPPORTED_SCHEMA,
            actual=version,
        )
    _validate_terrain(project)
    _validate_water(project)
    _validate_turbidity(project)
    _validate_events(project)
    _validate_training_and_rules(project)
    _validate_route(project)
    _validate_actions(project)
    if check_revisions and "revisions" in project:
        validate_revision_entries(project, project["revisions"])
