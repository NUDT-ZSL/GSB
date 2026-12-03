"""Deterministic street-axis layout from structured space elements."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any

from .determinism import sample_count, sample_interval, stable_fraction, stable_digest
from .models import Element, Interval
from .palette import MATERIAL_PALETTE, material_id, normalize_material
from .parser import ParseResult


DEFAULT_CONFIG: dict[str, float] = {
    "floor_height_m": 3.0,
    "default_depth_m": 8.0,
    "default_width_m": 12.0,
    "default_setback_m": 0.5,
    "default_spacing_m": 0.8,
    "sidewalk_width_m": 2.0,
    "ground_margin_m": 6.0,
}


@dataclass
class SceneBuildResult:
    scene: dict[str, Any]
    blocks: list[dict[str, Any]]
    ground_zones: list[dict[str, Any]]
    collision_resolutions: list[dict[str, Any]]
    object_catalog: list[dict[str, Any]]

    def to_scene_dict(self) -> dict[str, Any]:
        return self.scene


def build_scene(
    parse_result: ParseResult,
    *,
    seed: int,
    config: dict[str, float] | None = None,
) -> SceneBuildResult:
    cfg = {**DEFAULT_CONFIG, **(config or {})}
    _validate_config(cfg)
    axis = parse_result.street.effective.get("axis", "EW")
    if axis not in ("EW", "NS"):
        axis = "EW"
    street_width, street_width_realization = _realize_parameter(
        parse_result.street,
        "width_m",
        Interval(4.0, 6.0),
        seed,
        "street_width",
        other_key=parse_result.street.street_id,
    )
    road_half = max(1.0, float(street_width) / 2.0)

    blocks: list[dict[str, Any]] = []
    open_zones: list[dict[str, Any]] = []
    building_elements = [
        element for element in parse_result.elements if element.kind == "building"
    ]
    open_elements = [
        element for element in parse_result.elements if element.kind == "open_space"
    ]

    plans: list[dict[str, Any]] = []
    for element in building_elements:
        plan = _building_placement(
            element,
            axis=axis,
            road_half=road_half,
            seed=seed,
            cfg=cfg,
        )
        plans.append(plan)

    pending: list[dict[str, Any]] = []
    for along_center, t_center, plan in _layout_building_groups(plans):
        element = plan["element"]
        width_m = plan["width"]
        depth_m = plan["depth"]
        floors = plan["floors"]
        setback = plan["setback"]
        spacing = plan["spacing"]
        realizations = plan["realizations"]
        center, size, orientation = _local_box_to_world(
            axis,
            along_center,
            t_center,
            0.0,
            width_m,
            0.0,
            depth_m,
        )
        height_m = floors * cfg["floor_height_m"]
        size[1] = height_m
        center[1] = height_m / 2.0
        material = _element_material(element)
        block = {
            "block_id": f"BLK-{element.element_id}",
            "element_id": element.element_id,
            "kind": "building",
            "axis": axis,
            "side": element.side,
            "center": _point(center),
            "size": _size(size),
            "orientation_deg": orientation,
            "rotation_about_up_deg": orientation,
            "material": material,
            "material_id": material_id(material),
            "floors": int(floors),
            "height_m": round(float(height_m), 6),
            "width_m": round(float(width_m), 6),
            "depth_m": round(float(depth_m), 6),
            "setback_m": round(float(setback), 6),
            "spacing_m": round(float(spacing), 6),
            "along_center_m": round(float(along_center), 6),
            "t_center_m": round(float(t_center), 6),
            "along_interval_m": [
                round(float(along_center - width_m / 2.0), 6),
                round(float(along_center + width_m / 2.0), 6),
            ],
            "conflict_ids": list(element.conflict_ids),
            "ambiguity_ids": list(element.ambiguity_ids),
            "selection_records": dict(element.selection_records),
            "parameter_realization": realizations,
            "collision_ids": [],
            "_along_m": float(along_center),
            "_t_m": float(t_center),
            "_width": float(width_m),
            "_depth": float(depth_m),
            "_floors": int(floors),
            "_setback": float(setback),
            "_spacing": float(spacing),
            "side_binding": plan["side_binding"],
        }
        pending.append(block)

    reference_along_bounds = _along_bounds(pending)
    for element in open_elements:
        zone, local = _open_zone_placement(
            element,
            axis=axis,
            road_half=road_half,
            seed=seed,
            cfg=cfg,
            reference_along_bounds=reference_along_bounds,
            existing_zones=open_zones,
        )
        open_zones.append(zone)
        reference_along_bounds = (
            min(reference_along_bounds[0], local["along_min"]),
            max(reference_along_bounds[1], local["along_max"]),
        )

    accepted: list[dict[str, Any]] = []
    collision_resolutions: list[dict[str, Any]] = []
    collision_counter = 0
    for candidate in pending:
        attempts = 0
        while True:
            colliding = _find_collision(candidate, accepted)
            if colliding is None:
                break
            attempts += 1
            collision_counter += 1
            other, overlap = colliding
            original = dict(candidate["center"])
            original_local = (candidate["_along_m"], candidate["_t_m"])
            related_conflicts = sorted(
                set(candidate["conflict_ids"]) | set(other["conflict_ids"])
            )
            collision_id = f"COL{collision_counter:03d}"
            conflict_id = related_conflicts[0] if related_conflicts else collision_id
            if attempts <= 24:
                shift = _shift_along_to_avoid(candidate, other, axis)
                action = "shift_along_street"
            else:
                shift = _shift_out_to_avoid(candidate, other, axis)
                action = "shift_away_from_street_center"
            _apply_local_shift(candidate, axis, shift)
            candidate["collision_ids"].append(collision_id)
            other["collision_ids"].append(collision_id)
            collision_resolutions.append(
                {
                    "collision_id": collision_id,
                    "conflict_id": conflict_id,
                    "related_conflict_ids": related_conflicts,
                    "kind": "building_box_overlap",
                    "element_ids": [other["element_id"], candidate["element_id"]],
                    "detected_before_scene_write": True,
                    "overlap_bounds_xz": overlap,
                    "original_center": original,
                    "original_local_along_t_m": [
                        round(original_local[0], 6),
                        round(original_local[1], 6),
                    ],
                    "resolved_center": dict(candidate["center"]),
                    "resolved_local_along_t_m": [
                        round(candidate["_along_m"], 6),
                        round(candidate["_t_m"], 6),
                    ],
                    "action": action,
                    "shift": shift,
                    "attempt": attempts,
                }
            )
            if attempts >= 96:
                raise RuntimeError(
                    f"cannot resolve building overlap for {candidate['element_id']}"
                )
        accepted.append(candidate)

    blocks = [_finalize_block(block, axis) for block in accepted]
    _sort_blocks(blocks)
    blocks = [_public_block(block) for block in blocks]

    all_local_bounds = _world_zone_extents(blocks, open_zones, axis, cfg)
    street_zone = _street_ground_zone(
        parse_result,
        axis=axis,
        road_half=road_half,
        local_bounds=all_local_bounds,
        street_width=street_width,
        realization=street_width_realization,
    )
    base_zone = _base_ground_zone(all_local_bounds, axis, cfg)
    sidewalk_zones = _sidewalk_ground_zones(
        axis, road_half, all_local_bounds, cfg, street_zone
    )
    ground_zones = [base_zone, *sidewalk_zones, street_zone, *open_zones]
    ground_zones = [_finalize_ground_zone(zone) for zone in ground_zones]
    _sort_ground_zones(ground_zones)

    object_catalog = _build_object_catalog(blocks, ground_zones)
    bounds = _scene_bounds(blocks, ground_zones, cfg)
    overlap_after = _count_overlaps(blocks)
    scene_without_hash = {
        "schema_version": "1.0",
        "seed": seed,
        "coordinate_system": {
            "world": "x east, y up, z north, unit metre",
            "street_local": (
                "s along street axis; t perpendicular, positive north for EW and "
                "positive east for NS"
            ),
            "street_axis": axis,
            "street_axis_label": parse_result.street.effective.get("axis_label", "东西向"),
        },
        "street": {
            "street_id": parse_result.street.street_id,
            "axis": axis,
            "width_m": round(float(street_width), 6),
            "road_half_width_m": round(float(road_half), 6),
            "parameter_realization": street_width_realization,
            "conflict_ids": list(parse_result.street.conflict_ids),
            "selection_records": dict(parse_result.street.selection_records),
        },
        "config": {key: round(float(value), 6) for key, value in cfg.items()},
        "blocks": deepcopy_blocks(blocks),
        "ground_zones": [dict(zone) for zone in ground_zones],
        "objects": [dict(item) for item in object_catalog],
        "collision_check": {
            "detected_before_write": True,
            "resolutions": collision_resolutions,
            "overlapping_block_pairs_after_layout": overlap_after,
            "passed": overlap_after == 0,
        },
        "bounds_world": bounds,
    }
    fingerprint = _scene_fingerprint(scene_without_hash)
    scene_without_hash["scene_fingerprint"] = fingerprint
    return SceneBuildResult(
        scene=scene_without_hash,
        blocks=blocks,
        ground_zones=ground_zones,
        collision_resolutions=collision_resolutions,
        object_catalog=object_catalog,
    )


def deepcopy_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """JSON-safe copy that drops private layout fields."""

    return [_public_block(block) for block in blocks]


def build_blocks_document(result: SceneBuildResult) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "seed": result.scene["seed"],
        "street_axis": result.scene["street"]["axis"],
        "coordinate_system": result.scene["coordinate_system"],
        "blocks": deepcopy_blocks(result.blocks),
        "count": len(result.blocks),
        "scene_fingerprint": result.scene["scene_fingerprint"],
    }


def _building_placement(
    element: Element,
    *,
    axis: str,
    road_half: float,
    seed: int,
    cfg: dict[str, float],
) -> dict[str, Any]:
    floors_interval = element.interval("floors") or Interval(2, 2, "count")
    floors = sample_count(floors_interval, seed, element.element_id, "floors")
    floors = max(1, floors)
    depth, depth_rec = _realize_parameter(
        element,
        "depth_m",
        Interval(cfg["default_depth_m"], cfg["default_depth_m"]),
        seed,
        "depth_m",
        other_key=element.element_id,
    )
    width, width_rec = _realize_parameter(
        element,
        "width_m",
        Interval(cfg["default_width_m"], cfg["default_width_m"]),
        seed,
        "width_m",
        other_key=element.element_id,
    )
    setback, setback_rec = _realize_parameter(
        element,
        "setback_m",
        Interval(cfg["default_setback_m"], cfg["default_setback_m"]),
        seed,
        "setback_m",
        other_key=element.element_id,
    )
    spacing, spacing_rec = _realize_parameter(
        element,
        "spacing_m",
        Interval(cfg["default_spacing_m"], cfg["default_spacing_m"]),
        seed,
        "spacing_m",
        other_key=element.element_id,
    )
    depth = max(0.5, float(depth))
    width = max(0.5, float(width))
    setback = max(0.0, float(setback))
    spacing = max(0.0, float(spacing))

    t_sign, side_binding = _building_t_sign(axis, element.side, seed, element.element_id)
    group = f"{axis}:{t_sign:+d}"
    plan = {
        "element": element,
        "group": group,
        "width": width,
        "spacing": spacing,
        "depth": depth,
        "setback": setback,
        "t_sign": t_sign,
        "t_center": t_sign * (road_half + setback + depth / 2.0),
        "side_binding": side_binding,
        "floors": floors,
        "floor_interval": floors_interval.to_dict(),
        "realizations": {
            "floors": {
                "value": floors,
                "source_interval": floors_interval.to_dict(),
                "source": "element_interval",
            },
            "depth_m": depth_rec,
            "width_m": width_rec,
            "setback_m": setback_rec,
            "spacing_m": spacing_rec,
        },
    }
    return plan


def _realize_parameter(
    target: Element | Any,
    parameter: str,
    default: Interval,
    seed: int,
    salt: str,
    *,
    other_key: str,
) -> tuple[float, dict[str, Any]]:
    interval = target.effective.get(parameter)
    source_record = target.selection_records.get(parameter, {})
    if interval is None:
        source_interval = default
        source = "generator_default"
        realized = sample_interval(source_interval, seed, other_key, salt, "default")
    else:
        source_interval = Interval.from_value(interval)
        source = str(source_record.get("source", "element_interval"))
        realized = sample_interval(source_interval, seed, other_key, salt, "realize")
    record = {
        "value": round(float(realized), 6),
        "source_interval": source_interval.to_dict(),
        "source": source,
        "selection_record": source_record,
        "decision_digest": stable_digest(seed, other_key, salt, "realize"),
    }
    return float(realized), record


def _element_material(element: Element) -> str:
    material = element.effective.get("material")
    if isinstance(material, str):
        return normalize_material(material)
    if element.materials:
        return normalize_material(element.materials[0])
    return "unknown"


def _building_t_sign(axis: str, side: str, seed: int, element_id: str) -> tuple[int, dict[str, Any]]:
    side = (side or "unspecified").lower()
    if axis == "EW":
        if "north" in side:
            return 1, {"source": "described_side", "side": side, "t_sign": 1}
        if "south" in side:
            return -1, {"source": "described_side", "side": side, "t_sign": -1}
    else:
        if "east" in side:
            return 1, {"source": "described_side", "side": side, "t_sign": 1}
        if "west" in side:
            return -1, {"source": "described_side", "side": side, "t_sign": -1}
    fraction = stable_fraction(seed, element_id, "fallback_side")
    sign = 1 if fraction < 0.5 else -1
    return sign, {
        "source": "fallback_axis_mismatch",
        "side": side,
        "t_sign": sign,
        "note": "描述侧向与最终街道轴向不构成垂直侧向；按固定种子选择一侧，覆盖清单保留原描述。",
    }


def _layout_building_groups(
    plans: list[dict[str, Any]],
) -> list[tuple[float, float, dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for plan in plans:
        groups.setdefault(plan["group"], []).append(plan)
    arranged: list[tuple[float, float, dict[str, Any]]] = []
    for group_name in sorted(groups):
        group = groups[group_name]
        total = sum(item["width"] for item in group) + sum(
            item["spacing"] for item in group[:-1]
        )
        cursor = -total / 2.0
        for index, item in enumerate(group):
            center = cursor + item["width"] / 2.0
            arranged.append((center, item["t_center"], item))
            cursor += item["width"]
            if index < len(group) - 1:
                cursor += item["spacing"]
    return arranged


def _open_zone_placement(
    element: Element,
    *,
    axis: str,
    road_half: float,
    seed: int,
    cfg: dict[str, float],
    reference_along_bounds: tuple[float, float],
    existing_zones: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, float]]:
    width, width_rec = _realize_parameter(
        element,
        "width_m",
        Interval(6.0, 6.0),
        seed,
        "width_m",
        other_key=element.element_id,
    )
    depth, depth_rec = _realize_parameter(
        element,
        "depth_m",
        Interval(5.0, 5.0),
        seed,
        "depth_m",
        other_key=element.element_id,
    )
    width = max(0.5, float(width))
    depth = max(0.5, float(depth))
    material = _element_material(element)
    side = (element.side or "tail_end").lower()
    placement_kind, along_sign, t_sign = _open_side_binding(axis, side, seed, element.element_id)

    if placement_kind == "along_end":
        gap = 1.0
        if along_sign < 0:
            along_max = reference_along_bounds[0] - gap
            along_min = along_max - width
        else:
            along_min = reference_along_bounds[1] + gap
            along_max = along_min + width
        t_center = 0.0
        # Keep repeated end spaces ordered rather than coincident.
        collision_counter = 0
        while _zone_overlaps(axis, along_min, along_max, t_center - depth / 2, t_center + depth / 2, existing_zones):
            collision_counter += 1
            offset = (width + gap) * collision_counter
            if along_sign < 0:
                along_min -= offset
                along_max -= offset
            else:
                along_min += offset
                along_max += offset
            if collision_counter > 32:
                break
    else:
        t_center = t_sign * (road_half + depth / 2.0)
        along_min = reference_along_bounds[1] + 1.0
        along_max = along_min + width
        if along_sign < 0:
            along_min = reference_along_bounds[0] - 1.0 - width
            along_max = along_min + width

    center, size, orientation = _local_box_to_world(
        axis,
        (along_min + along_max) / 2.0,
        t_center,
        0.0,
        width,
        0.0,
        depth,
    )
    bounds = _world_bounds_from_local(axis, along_min, along_max, t_center - depth / 2.0, t_center + depth / 2.0)
    zone = {
        "zone_id": f"GND-{element.element_id}",
        "element_id": element.element_id,
        "kind": "open_space",
        "axis": axis,
        "side": element.side,
        "material": material,
        "material_id": material_id(material),
        "priority": 40,
        "center": _point(center),
        "size": _size(size),
        "width_m": round(float(width), 6),
        "depth_m": round(float(depth), 6),
        "orientation_deg": orientation,
        "bounds_xz": bounds,
        "along_interval_m": [round(float(along_min), 6), round(float(along_max), 6)],
        "t_interval_m": [round(float(t_center - depth / 2.0), 6), round(float(t_center + depth / 2.0), 6)],
        "placement": {
            "kind": placement_kind,
            "along_sign": along_sign,
            "t_sign": t_sign,
        },
        "parameter_realization": {"width_m": width_rec, "depth_m": depth_rec},
        "conflict_ids": list(element.conflict_ids),
        "ambiguity_ids": list(element.ambiguity_ids),
        "selection_records": dict(element.selection_records),
    }
    local = {"along_min": float(along_min), "along_max": float(along_max)}
    return zone, local


def _open_side_binding(axis: str, side: str, seed: int, element_id: str) -> tuple[str, int, int]:
    if side in ("tail_end", "end", "west", "south") and side not in ():
        if axis == "EW" and side in ("tail_end", "end", "west"):
            return "along_end", -1, 0
        if axis == "NS" and side in ("tail_end", "end", "south"):
            return "along_end", -1, 0
    if axis == "EW":
        if side in ("west_end",):
            return "along_end", -1, 0
        if side in ("east_end",):
            return "along_end", 1, 0
        if side in ("north_end", "northeast", "northwest", "north"):
            return "side", 1, 1
        if side in ("south_end", "southeast", "southwest", "south"):
            return "side", 1, -1
    else:
        if side in ("south_end",):
            return "along_end", -1, 0
        if side in ("north_end",):
            return "along_end", 1, 0
        if side in ("east_end", "northeast", "southeast", "east"):
            return "side", 1, 1
        if side in ("west_end", "northwest", "southwest", "west"):
            return "side", 1, -1
    # Unknown open-space side: put it at the negative end, which is the most
    # conservative interpretation of "the end of the lane".
    return "along_end", -1, 0


def _find_collision(
    candidate: dict[str, Any],
    accepted: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, float]] | None:
    for other in accepted:
        overlap = _box_overlap(candidate, other)
        if overlap is not None:
            return other, overlap
    return None


def _box_overlap(left: dict[str, Any], right: dict[str, Any]) -> dict[str, float] | None:
    lx0 = float(left["center"]["x"] - left["size"]["x"] / 2.0)
    lx1 = float(left["center"]["x"] + left["size"]["x"] / 2.0)
    lz0 = float(left["center"]["z"] - left["size"]["z"] / 2.0)
    lz1 = float(left["center"]["z"] + left["size"]["z"] / 2.0)
    rx0 = float(right["center"]["x"] - right["size"]["x"] / 2.0)
    rx1 = float(right["center"]["x"] + right["size"]["x"] / 2.0)
    rz0 = float(right["center"]["z"] - right["size"]["z"] / 2.0)
    rz1 = float(right["center"]["z"] + right["size"]["z"] / 2.0)
    x0, x1 = max(lx0, rx0), min(lx1, rx1)
    z0, z1 = max(lz0, rz0), min(lz1, rz1)
    if x1 <= x0 + 1e-6 or z1 <= z0 + 1e-6:
        return None
    return {
        "min_x": round(float(x0), 6),
        "max_x": round(float(x1), 6),
        "min_z": round(float(z0), 6),
        "max_z": round(float(z1), 6),
        "overlap_area_m2": round(float((x1 - x0) * (z1 - z0)), 6),
    }


def _shift_along_to_avoid(
    candidate: dict[str, Any],
    other: dict[str, Any],
    axis: str,
) -> dict[str, Any]:
    if axis == "EW":
        positive = candidate["_along_m"] >= other["_along_m"]
        overlap = min(
            candidate["center"]["x"] + candidate["size"]["x"] / 2.0,
            other["center"]["x"] + other["size"]["x"] / 2.0,
        ) - max(
            candidate["center"]["x"] - candidate["size"]["x"] / 2.0,
            other["center"]["x"] - other["size"]["x"] / 2.0,
        )
    else:
        positive = candidate["_along_m"] >= other["_along_m"]
        overlap = min(
            candidate["center"]["z"] + candidate["size"]["z"] / 2.0,
            other["center"]["z"] + other["size"]["z"] / 2.0,
        ) - max(
            candidate["center"]["z"] - candidate["size"]["z"] / 2.0,
            other["center"]["z"] - other["size"]["z"] / 2.0,
        )
    distance = max(0.01, float(overlap)) + max(0.01, float(candidate.get("_spacing", 0.0))) + 0.01
    if not positive:
        distance = -distance
    return {"axis": "s", "delta_m": round(float(distance), 6)}


def _shift_out_to_avoid(
    candidate: dict[str, Any],
    other: dict[str, Any],
    axis: str,
) -> dict[str, Any]:
    if axis == "EW":
        overlap = min(
            candidate["center"]["z"] + candidate["size"]["z"] / 2.0,
            other["center"]["z"] + other["size"]["z"] / 2.0,
        ) - max(
            candidate["center"]["z"] - candidate["size"]["z"] / 2.0,
            other["center"]["z"] - other["size"]["z"] / 2.0,
        )
        positive = candidate["_t_m"] >= other["_t_m"]
    else:
        overlap = min(
            candidate["center"]["x"] + candidate["size"]["x"] / 2.0,
            other["center"]["x"] + other["size"]["x"] / 2.0,
        ) - max(
            candidate["center"]["x"] - candidate["size"]["x"] / 2.0,
            other["center"]["x"] - other["size"]["x"] / 2.0,
        )
        positive = candidate["_t_m"] >= other["_t_m"]
    distance = max(0.01, float(overlap)) + 0.05
    if not positive:
        distance = -distance
    return {"axis": "t", "delta_m": round(float(distance), 6)}


def _apply_local_shift(candidate: dict[str, Any], axis: str, shift: dict[str, Any]) -> None:
    delta = float(shift["delta_m"])
    if shift["axis"] == "s":
        candidate["_along_m"] += delta
    else:
        candidate["_t_m"] += delta
    center, size, orientation = _local_box_to_world(
        axis,
        candidate["_along_m"],
        candidate["_t_m"],
        0.0,
        candidate["_width"],
        0.0,
        candidate["_depth"],
    )
    height = candidate["height_m"]
    size[1] = height
    center[1] = height / 2.0
    candidate["center"] = _point(center)
    candidate["size"] = _size(size)
    candidate["orientation_deg"] = orientation
    candidate["rotation_about_up_deg"] = orientation
    candidate["along_center_m"] = round(candidate["_along_m"], 6)
    candidate["t_center_m"] = round(candidate["_t_m"], 6)
    candidate["along_interval_m"] = [
        round(candidate["_along_m"] - candidate["_width"] / 2.0, 6),
        round(candidate["_along_m"] + candidate["_width"] / 2.0, 6),
    ]


def _local_box_to_world(
    axis: str,
    along: float,
    t: float,
    y: float,
    width_along: float,
    height: float,
    depth_perp: float,
) -> tuple[list[float], list[float], int]:
    if axis == "EW":
        center = [along, y, t]
        size = [width_along, height, depth_perp]
        orientation = 0
    else:
        center = [t, y, along]
        size = [depth_perp, height, width_along]
        orientation = 90
    return center, size, orientation


def _finalize_block(block: dict[str, Any], axis: str) -> dict[str, Any]:
    if axis == "EW":
        block["size"]["x"] = round(float(block["_width"]), 6)
        block["size"]["z"] = round(float(block["_depth"]), 6)
    else:
        block["size"]["x"] = round(float(block["_depth"]), 6)
        block["size"]["z"] = round(float(block["_width"]), 6)
    return block


def _public_block(block: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in block.items() if not key.startswith("_")}


def _sort_blocks(blocks: list[dict[str, Any]]) -> None:
    blocks.sort(key=lambda item: (item["element_id"], item["block_id"]))


def _sort_ground_zones(zones: list[dict[str, Any]]) -> None:
    zones.sort(key=lambda item: (int(item.get("priority", 0)), item.get("zone_id", "")))


def _along_bounds(blocks: list[dict[str, Any]]) -> tuple[float, float]:
    if not blocks:
        return -8.0, 8.0
    return (
        min(block["_along_m"] - block["_width"] / 2.0 for block in blocks),
        max(block["_along_m"] + block["_width"] / 2.0 for block in blocks),
    )


def _world_zone_extents(
    blocks: list[dict[str, Any]],
    open_zones: list[dict[str, Any]],
    axis: str,
    cfg: dict[str, float],
) -> dict[str, float]:
    along_min, along_max = _along_bounds_from_public(blocks, axis)
    t_min = -float(cfg["ground_margin_m"])
    t_max = float(cfg["ground_margin_m"])
    for block in blocks:
        if axis == "EW":
            t_min = min(t_min, float(block["center"]["z"] - block["size"]["z"] / 2.0))
            t_max = max(t_max, float(block["center"]["z"] + block["size"]["z"] / 2.0))
            along_min = min(along_min, float(block["center"]["x"] - block["size"]["x"] / 2.0))
            along_max = max(along_max, float(block["center"]["x"] + block["size"]["x"] / 2.0))
        else:
            t_min = min(t_min, float(block["center"]["x"] - block["size"]["x"] / 2.0))
            t_max = max(t_max, float(block["center"]["x"] + block["size"]["x"] / 2.0))
            along_min = min(along_min, float(block["center"]["z"] - block["size"]["z"] / 2.0))
            along_max = max(along_max, float(block["center"]["z"] + block["size"]["z"] / 2.0))
    for zone in open_zones:
        along_min = min(along_min, float(zone["along_interval_m"][0]))
        along_max = max(along_max, float(zone["along_interval_m"][1]))
        t_min = min(t_min, float(zone["t_interval_m"][0]))
        t_max = max(t_max, float(zone["t_interval_m"][1]))
    margin = float(cfg["ground_margin_m"])
    return {
        "along_min": along_min - margin / 2.0,
        "along_max": along_max + margin / 2.0,
        "t_min": min(t_min, -margin),
        "t_max": max(t_max, margin),
    }


def _along_bounds_from_public(blocks: list[dict[str, Any]], axis: str) -> tuple[float, float]:
    if not blocks:
        return -8.0, 8.0
    if axis == "EW":
        return (
            min(float(block["center"]["x"] - block["size"]["x"] / 2.0) for block in blocks),
            max(float(block["center"]["x"] + block["size"]["x"] / 2.0) for block in blocks),
        )
    return (
        min(float(block["center"]["z"] - block["size"]["z"] / 2.0) for block in blocks),
        max(float(block["center"]["z"] + block["size"]["z"] / 2.0) for block in blocks),
    )


def _street_ground_zone(
    parse_result: ParseResult,
    *,
    axis: str,
    road_half: float,
    local_bounds: dict[str, float],
    street_width: float,
    realization: dict[str, Any],
) -> dict[str, Any]:
    along_min = float(local_bounds["along_min"])
    along_max = float(local_bounds["along_max"])
    center, size, orientation = _local_box_to_world(
        axis, (along_min + along_max) / 2, 0.0, 0.0, along_max - along_min, 0.0, 2 * road_half
    )
    bounds = _world_bounds_from_local(axis, along_min, along_max, -road_half, road_half)
    return {
        "zone_id": "GND-STREET",
        "element_id": parse_result.street.street_id,
        "kind": "street",
        "axis": axis,
        "material": "asphalt",
        "material_id": material_id("asphalt"),
        "priority": 30,
        "center": _point(center),
        "size": _size([size[0], 0.0, size[2]]),
        "width_m": round(float(street_width), 6),
        "depth_m": round(float(along_max - along_min), 6),
        "orientation_deg": orientation,
        "bounds_xz": bounds,
        "along_interval_m": [round(along_min, 6), round(along_max, 6)],
        "t_interval_m": [round(-road_half, 6), round(road_half, 6)],
        "parameter_realization": {"width_m": realization},
        "conflict_ids": list(parse_result.street.conflict_ids),
        "selection_records": dict(parse_result.street.selection_records),
    }


def _sidewalk_ground_zones(
    axis: str,
    road_half: float,
    local_bounds: dict[str, float],
    cfg: dict[str, float],
    street_zone: dict[str, Any],
) -> list[dict[str, Any]]:
    zones: list[dict[str, Any]] = []
    width = float(cfg["sidewalk_width_m"])
    along_min = float(local_bounds["along_min"])
    along_max = float(local_bounds["along_max"])
    for sign, suffix in ((1, "N"), (-1, "S")):
        t0 = sign * road_half if sign > 0 else sign * (road_half + width)
        t1 = sign * (road_half + width) if sign > 0 else -road_half
        center, size, orientation = _local_box_to_world(
            axis,
            (along_min + along_max) / 2,
            (t0 + t1) / 2,
            0.0,
            along_max - along_min,
            0.0,
            abs(t1 - t0),
        )
        zones.append(
            {
                "zone_id": f"GND-SIDEWALK-{suffix}",
                "element_id": None,
                "kind": "sidewalk",
                "axis": axis,
                "material": "paving",
                "material_id": material_id("paving"),
                "priority": 20,
                "center": _point(center),
                "size": _size([size[0], 0.0, size[2]]),
                "width_m": round(float(abs(t1 - t0)), 6),
                "depth_m": round(float(along_max - along_min), 6),
                "orientation_deg": orientation,
                "bounds_xz": _world_bounds_from_local(axis, along_min, along_max, t0, t1),
                "along_interval_m": [round(along_min, 6), round(along_max, 6)],
                "t_interval_m": [round(min(t0, t1), 6), round(max(t0, t1), 6)],
                "parameter_realization": {},
                "conflict_ids": [],
            }
        )
    return zones


def _base_ground_zone(
    local_bounds: dict[str, float],
    axis: str,
    cfg: dict[str, float],
) -> dict[str, Any]:
    margin = float(cfg["ground_margin_m"])
    along_min = float(local_bounds["along_min"]) - margin
    along_max = float(local_bounds["along_max"]) + margin
    t_min = float(local_bounds["t_min"]) - margin
    t_max = float(local_bounds["t_max"]) + margin
    center, size, orientation = _local_box_to_world(
        axis,
        (along_min + along_max) / 2,
        (t_min + t_max) / 2,
        -0.02,
        along_max - along_min,
        0.0,
        t_max - t_min,
    )
    return {
        "zone_id": "GND-BASE",
        "element_id": None,
        "kind": "ground",
        "axis": axis,
        "material": "paving",
        "material_id": material_id("paving"),
        "priority": 10,
        "center": _point(center),
        "size": _size([size[0], 0.0, size[2]]),
        "width_m": round(float(t_max - t_min), 6),
        "depth_m": round(float(along_max - along_min), 6),
        "orientation_deg": orientation,
        "bounds_xz": _world_bounds_from_local(axis, along_min, along_max, t_min, t_max),
        "along_interval_m": [round(along_min, 6), round(along_max, 6)],
        "t_interval_m": [round(t_min, 6), round(t_max, 6)],
        "parameter_realization": {},
        "conflict_ids": [],
    }


def _world_bounds_from_local(
    axis: str,
    along_min: float,
    along_max: float,
    t_min: float,
    t_max: float,
) -> dict[str, float]:
    if axis == "EW":
        min_x, max_x = along_min, along_max
        min_z, max_z = t_min, t_max
    else:
        min_x, max_x = t_min, t_max
        min_z, max_z = along_min, along_max
    return {
        "min_x": round(float(min_x), 6),
        "max_x": round(float(max_x), 6),
        "min_z": round(float(min_z), 6),
        "max_z": round(float(max_z), 6),
    }


def _zone_overlaps(
    axis: str,
    along_min: float,
    along_max: float,
    t_min: float,
    t_max: float,
    existing_zones: list[dict[str, Any]],
) -> bool:
    candidate = _world_bounds_from_local(axis, along_min, along_max, t_min, t_max)
    for zone in existing_zones:
        bounds = zone["bounds_xz"]
        if (
            candidate["min_x"] < bounds["max_x"] - 1e-6
            and candidate["max_x"] > bounds["min_x"] + 1e-6
            and candidate["min_z"] < bounds["max_z"] - 1e-6
            and candidate["max_z"] > bounds["min_z"] + 1e-6
        ):
            return True
    return False


def _finalize_ground_zone(zone: dict[str, Any]) -> dict[str, Any]:
    zone["material"] = normalize_material(str(zone.get("material", "unknown")))
    zone["material_id"] = material_id(zone["material"])
    return zone


def _build_object_catalog(
    blocks: list[dict[str, Any]],
    ground_zones: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    catalog: list[dict[str, Any]] = []
    for block in blocks:
        index = len(catalog)
        block["object_index"] = index
        catalog.append(
            {
                "object_index": index,
                "object_id": block["block_id"],
                "element_id": block["element_id"],
                "category": "building",
                "material": block["material"],
                "material_id": block["material_id"],
                "label": f"建筑 {block['element_id']}",
            }
        )
    for zone in ground_zones:
        index = len(catalog)
        zone["object_index"] = index
        category = "ground_open_space" if zone["kind"] == "open_space" else "ground"
        label = (
            f"开放空间 {zone['element_id']}"
            if zone["element_id"] and zone["kind"] == "open_space"
            else ("街道地面" if zone["kind"] == "street" else f"地面 {zone['zone_id']}")
        )
        catalog.append(
            {
                "object_index": index,
                "object_id": zone["zone_id"],
                "element_id": zone["element_id"],
                "category": category,
                "material": zone["material"],
                "material_id": zone["material_id"],
                "label": label,
            }
        )
    return catalog


def _scene_bounds(
    blocks: list[dict[str, Any]],
    ground_zones: list[dict[str, Any]],
    cfg: dict[str, float],
) -> dict[str, float]:
    xs: list[float] = []
    zs: list[float] = []
    ys: list[float] = [0.0]
    for block in blocks:
        xs.extend(
            [
                float(block["center"]["x"] - block["size"]["x"] / 2.0),
                float(block["center"]["x"] + block["size"]["x"] / 2.0),
            ]
        )
        zs.extend(
            [
                float(block["center"]["z"] - block["size"]["z"] / 2.0),
                float(block["center"]["z"] + block["size"]["z"] / 2.0),
            ]
        )
        ys.append(float(block["size"]["y"]))
    for zone in ground_zones:
        bounds = zone["bounds_xz"]
        xs.extend([float(bounds["min_x"]), float(bounds["max_x"])])
        zs.extend([float(bounds["min_z"]), float(bounds["max_z"])])
    if not xs:
        xs = [-10.0, 10.0]
    if not zs:
        zs = [-10.0, 10.0]
    margin = float(cfg["ground_margin_m"])
    return {
        "min_x": round(min(xs), 6),
        "max_x": round(max(xs), 6),
        "min_y": 0.0,
        "max_y": round(max(ys), 6),
        "min_z": round(min(zs), 6),
        "max_z": round(max(zs), 6),
        "center_x": round((min(xs) + max(xs)) / 2.0, 6),
        "center_y": round(max(ys) / 2.0, 6),
        "center_z": round((min(zs) + max(zs)) / 2.0, 6),
        "radius_m": round(
            max(max(xs) - min(xs), max(zs) - min(zs), max(ys)) / 2.0 + margin,
            6,
        ),
        "ground_margin_m": margin,
    }


def _count_overlaps(blocks: list[dict[str, Any]]) -> int:
    count = 0
    for index, left in enumerate(blocks):
        for right in blocks[index + 1 :]:
            if _box_overlap(left, right) is not None:
                count += 1
    return count


def _validate_config(cfg: dict[str, float]) -> None:
    for key in DEFAULT_CONFIG:
        value = float(cfg[key])
        if not math.isfinite(value):
            raise ValueError(f"config {key} must be finite")
    if cfg["floor_height_m"] <= 0:
        raise ValueError("floor_height_m must be positive")
    if cfg["default_width_m"] <= 0 or cfg["default_depth_m"] <= 0:
        raise ValueError("default width/depth must be positive")
    if cfg["default_setback_m"] < 0 or cfg["default_spacing_m"] < 0:
        raise ValueError("default setback/spacing must be non-negative")


def _scene_fingerprint(scene: dict[str, Any]) -> str:
    payload = json.dumps(scene, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _point(values: list[float]) -> dict[str, float]:
    return {
        "x": round(float(values[0]), 6),
        "y": round(float(values[1]), 6),
        "z": round(float(values[2]), 6),
    }


def _size(values: list[float]) -> dict[str, float]:
    return {
        "x": round(float(values[0]), 6),
        "y": round(float(values[1]), 6),
        "z": round(float(values[2]), 6),
    }

