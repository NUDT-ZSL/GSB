"""Project data model, defaults and strict validation."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import numpy as np

from .errors import (
    E_CHAINAGE_MONOTONIC,
    E_CHAINAGE_REFERENCE,
    E_CONFIDENCE_RANGE,
    E_CONNECTION,
    E_DUPLICATE_ID,
    E_PARAMETER,
    E_SCHEMA,
    E_SECTION_GEOMETRY,
    E_SECTION_REFERENCE,
    ValidationError,
)
from .util import as_float, polygon_area, principal_axis, unit

SCHEMA = "mine-survey/v1"

DEFAULT_CONFIG: dict[str, Any] = {
    "confidence_threshold": 0.55,
    "design_width": 8.0,
    "resample_count": 32,
    "axis_step": 0.5,
    "miter_limit": 2.5,
    "junction_radius_ratio": 0.65,
    "offset_quad_segs": 16,
    "stroke_layers": [
        {
            "id": "clearance",
            "name": "净空带",
            "inner_ratio": 0.0,
            "outer_ratio": 0.30,
            "color": "#f6c85f",
        },
        {
            "id": "support",
            "name": "支护带",
            "inner_ratio": 0.30,
            "outer_ratio": 0.65,
            "color": "#6cb6ff",
        },
        {
            "id": "boundary",
            "name": "设计边界带",
            "inner_ratio": 0.65,
            "outer_ratio": 1.00,
            "color": "#e76f8a",
        },
    ],
    "tolerances": {
        "axis": 0.25,
        "orientation_deg": 2.5,
        "stroke_width": 0.12,
        "width_jump": 0.06,
        "corner_angle_deg": 3.0,
        "corner_radius": 0.25,
        "coverage": 0.03,
        "increment": 1e-9,
    },
}


def _require_mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValidationError(E_SCHEMA, "expected an object", path)
    return value


def _require_list(value: Any, path: str, minimum: int = 0) -> list[Any]:
    if not isinstance(value, list):
        raise ValidationError(E_SCHEMA, "expected an array", path)
    if len(value) < minimum:
        raise ValidationError(E_SCHEMA, f"expected at least {minimum} item(s)", path)
    return value


def _require_text(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(E_SCHEMA, "expected a non-empty string", path)
    return value


def _unique_ids(items: list[dict[str, Any]], path: str) -> None:
    seen: set[str] = set()
    for index, item in enumerate(items):
        item_id = _require_text(item.get("id"), f"{path}[{index}].id")
        if item_id in seen:
            raise ValidationError(
                E_DUPLICATE_ID,
                f"duplicate id {item_id!r}",
                f"{path}[{index}].id",
                {"id": item_id},
            )
        seen.add(item_id)


def _validate_config(config: Any) -> dict[str, Any]:
    raw = _require_mapping(config, "$.config")
    merged = copy.deepcopy(DEFAULT_CONFIG)
    for key, value in raw.items():
        if key == "tolerances":
            merged["tolerances"].update(_require_mapping(value, "$.config.tolerances"))
        else:
            merged[key] = copy.deepcopy(value)

    confidence_threshold = as_float(
        merged["confidence_threshold"], "$.config.confidence_threshold"
    )
    if not 0.0 <= confidence_threshold <= 1.0:
        raise ValidationError(
            E_CONFIDENCE_RANGE,
            "confidence threshold must be within [0, 1]",
            "$.config.confidence_threshold",
        )
    design_width = as_float(merged["design_width"], "$.config.design_width")
    if design_width <= 0:
        raise ValidationError(
            E_PARAMETER, "design_width must be positive", "$.config.design_width"
        )
    resample_count = merged["resample_count"]
    if isinstance(resample_count, bool) or not isinstance(resample_count, int):
        raise ValidationError(
            E_PARAMETER,
            "resample_count must be an integer",
            "$.config.resample_count",
        )
    if not 8 <= resample_count <= 4096:
        raise ValidationError(
            E_PARAMETER,
            "resample_count must be between 8 and 4096",
            "$.config.resample_count",
        )
    axis_step = as_float(merged["axis_step"], "$.config.axis_step")
    if not 0.02 <= axis_step <= 50:
        raise ValidationError(
            E_PARAMETER,
            "axis_step must be between 0.02 and 50",
            "$.config.axis_step",
        )
    miter_limit = as_float(merged["miter_limit"], "$.config.miter_limit")
    if not 1.0 <= miter_limit <= 20.0:
        raise ValidationError(
            E_PARAMETER,
            "miter_limit must be between 1 and 20",
            "$.config.miter_limit",
        )
    junction_ratio = as_float(
        merged["junction_radius_ratio"], "$.config.junction_radius_ratio"
    )
    if not 0.0 < junction_ratio <= 2.0:
        raise ValidationError(
            E_PARAMETER,
            "junction_radius_ratio must be within (0, 2]",
            "$.config.junction_radius_ratio",
        )
    quad_segs = merged["offset_quad_segs"]
    if isinstance(quad_segs, bool) or not isinstance(quad_segs, int):
        raise ValidationError(
            E_PARAMETER,
            "offset_quad_segs must be an integer",
            "$.config.offset_quad_segs",
        )
    if not 4 <= quad_segs <= 128:
        raise ValidationError(
            E_PARAMETER,
            "offset_quad_segs must be between 4 and 128",
            "$.config.offset_quad_segs",
        )

    layers = _require_list(merged["stroke_layers"], "$.config.stroke_layers", 1)
    parsed_layers: list[dict[str, Any]] = []
    previous_outer = 0.0
    layer_ids: set[str] = set()
    for index, layer in enumerate(layers):
        path = f"$.config.stroke_layers[{index}]"
        item = _require_mapping(layer, path)
        layer_id = _require_text(item.get("id"), f"{path}.id")
        if layer_id in layer_ids:
            raise ValidationError(
                E_DUPLICATE_ID, f"duplicate layer id {layer_id!r}", f"{path}.id"
            )
        layer_ids.add(layer_id)
        inner_ratio = as_float(item.get("inner_ratio"), f"{path}.inner_ratio")
        outer_ratio = as_float(item.get("outer_ratio"), f"{path}.outer_ratio")
        if inner_ratio < 0.0 or outer_ratio <= inner_ratio:
            raise ValidationError(
                E_PARAMETER,
                "layer must satisfy 0 <= inner_ratio < outer_ratio",
                path,
            )
        if outer_ratio > 1.0 + 1e-12:
            raise ValidationError(
                E_PARAMETER,
                "layer outer_ratio must not exceed design half width (ratio 1.0)",
                f"{path}.outer_ratio",
            )
        if inner_ratio + 1e-9 < previous_outer:
            raise ValidationError(
                E_PARAMETER,
                "stroke layers must be ordered and must not overlap",
                f"{path}.inner_ratio",
            )
        previous_outer = max(previous_outer, outer_ratio)
        parsed_layers.append(
            {
                "id": layer_id,
                "name": str(item.get("name", layer_id)),
                "inner_ratio": inner_ratio,
                "outer_ratio": outer_ratio,
                "color": str(item.get("color", "#888888")),
            }
        )
    merged["stroke_layers"] = parsed_layers

    tolerances = _require_mapping(merged["tolerances"], "$.config.tolerances")
    for key in (
        "axis",
        "orientation_deg",
        "stroke_width",
        "width_jump",
        "corner_angle_deg",
        "corner_radius",
        "coverage",
        "increment",
    ):
        value = as_float(tolerances.get(key), f"$.config.tolerances.{key}")
        if value < 0:
            raise ValidationError(
                E_PARAMETER,
                "tolerance must be non-negative",
                f"$.config.tolerances.{key}",
            )
        tolerances[key] = value

    merged["confidence_threshold"] = confidence_threshold
    merged["design_width"] = design_width
    merged["axis_step"] = axis_step
    merged["miter_limit"] = miter_limit
    merged["junction_radius_ratio"] = junction_ratio
    merged["offset_quad_segs"] = quad_segs
    return merged


def validate_project(raw: Any) -> dict[str, Any]:
    """Validate and return a normalized deep copy of the project.

    Validation never repairs geometry or reorders source arrays. Only defaults
    for absent optional configuration keys are filled.
    """
    project = _require_mapping(raw, "$")
    if project.get("schema") != SCHEMA:
        raise ValidationError(
            E_SCHEMA,
            f"expected schema {SCHEMA!r}",
            "$.schema",
        )
    project_id = _require_text(project.get("project_id"), "$.project_id")
    config = _validate_config(project.get("config", {}))

    points = _require_list(project.get("centerline_points"), "$.centerline_points", 2)
    point_objects: list[dict[str, Any]] = []
    for index, point in enumerate(points):
        path = f"$.centerline_points[{index}]"
        item = _require_mapping(point, path)
        point_id = _require_text(item.get("id"), f"{path}.id")
        chainage = as_float(item.get("chainage"), f"{path}.chainage")
        x = as_float(item.get("x"), f"{path}.x")
        y = as_float(item.get("y"), f"{path}.y")
        confidence = as_float(item.get("confidence"), f"{path}.confidence")
        if not 0.0 <= confidence <= 1.0:
            raise ValidationError(
                E_CONFIDENCE_RANGE,
                "confidence must be within [0, 1]",
                f"{path}.confidence",
                {"point_id": point_id, "confidence": confidence},
            )
        point_objects.append(
            {
                "id": point_id,
                "chainage": chainage,
                "x": x,
                "y": y,
                "confidence": confidence,
            }
        )
    _unique_ids(point_objects, "$.centerline_points")
    points_by_id = {item["id"]: item for item in point_objects}

    branches = _require_list(project.get("branches"), "$.branches", 1)
    branch_objects: list[dict[str, Any]] = []
    for index, branch in enumerate(branches):
        path = f"$.branches[{index}]"
        item = _require_mapping(branch, path)
        branch_id = _require_text(item.get("id"), f"{path}.id")
        parent_id = item.get("parent_id")
        if parent_id is not None:
            parent_id = _require_text(parent_id, f"{path}.parent_id")
        point_ids = _require_list(item.get("point_ids"), f"{path}.point_ids", 2)
        parsed_ids: list[str] = []
        for point_index, point_id in enumerate(point_ids):
            point_id = _require_text(point_id, f"{path}.point_ids[{point_index}]")
            if point_id not in points_by_id:
                raise ValidationError(
                    E_SECTION_REFERENCE,
                    f"branch references unknown centerline point {point_id!r}",
                    f"{path}.point_ids[{point_index}]",
                    {"branch_id": branch_id, "point_id": point_id},
                )
            parsed_ids.append(point_id)
        if len(set(parsed_ids)) != len(parsed_ids):
            raise ValidationError(
                E_CHAINAGE_MONOTONIC,
                "a branch must not reference the same centerline point twice",
                f"{path}.point_ids",
            )
        chainages = [points_by_id[point_id]["chainage"] for point_id in parsed_ids]
        for point_index in range(1, len(chainages)):
            if chainages[point_index] <= chainages[point_index - 1]:
                raise ValidationError(
                    E_CHAINAGE_MONOTONIC,
                    "centerline chainage must be strictly increasing within a branch",
                    f"{path}.point_ids[{point_index}]",
                    {
                        "branch_id": branch_id,
                        "previous": chainages[point_index - 1],
                        "current": chainages[point_index],
                    },
                )
        branch_objects.append(
            {
                "id": branch_id,
                "parent_id": parent_id,
                "junction_ref": item.get("junction_ref"),
                "point_ids": parsed_ids,
                "label": str(item.get("label", branch_id)),
            }
        )
    _unique_ids(branch_objects, "$.branches")
    branch_by_id = {item["id"]: item for item in branch_objects}

    for index, branch in enumerate(branch_objects):
        parent_id = branch["parent_id"]
        if parent_id is not None:
            if parent_id not in branch_by_id:
                raise ValidationError(
                    E_CONNECTION,
                    f"unknown parent branch {parent_id!r}",
                    f"$.branches[{index}].parent_id",
                )
            if branch["junction_ref"] not in branch_by_id[parent_id]["point_ids"]:
                raise ValidationError(
                    E_CONNECTION,
                    "child junction_ref must occur in the parent branch",
                    f"$.branches[{index}].junction_ref",
                )
            if branch["junction_ref"] not in branch["point_ids"]:
                raise ValidationError(
                    E_CONNECTION,
                    "child junction_ref must be the branch attachment point",
                    f"$.branches[{index}].junction_ref",
                )
            first_point = points_by_id[branch["point_ids"][0]]
            if first_point["id"] != branch["junction_ref"]:
                raise ValidationError(
                    E_CONNECTION,
                    "a child branch point list must start at its junction_ref",
                    f"$.branches[{index}].point_ids[0]",
                )
        else:
            if branch["junction_ref"] is not None:
                raise ValidationError(
                    E_CONNECTION,
                    "root branch must not define junction_ref",
                    f"$.branches[{index}].junction_ref",
                )

    # Reject cycles in the branch parent graph.
    for branch in branch_objects:
        seen = {branch["id"]}
        cursor = branch
        while cursor["parent_id"] is not None:
            parent_id = cursor["parent_id"]
            if parent_id in seen:
                raise ValidationError(
                    E_CONNECTION,
                    "branch parent graph contains a cycle",
                    f"$.branches[{branch['id']}].parent_id",
                )
            seen.add(parent_id)
            cursor = branch_by_id[parent_id]

    connections = _require_list(project.get("connections", []), "$.connections")
    connection_objects: list[dict[str, Any]] = []
    connected_children: set[str] = set()
    for index, connection in enumerate(connections):
        path = f"$.connections[{index}]"
        item = _require_mapping(connection, path)
        connection_id = _require_text(item.get("id"), f"{path}.id")
        parent_branch = _require_text(
            item.get("parent_branch"), f"{path}.parent_branch"
        )
        child_branch = _require_text(item.get("child_branch"), f"{path}.child_branch")
        node_ref = _require_text(item.get("node_ref"), f"{path}.node_ref")
        kind = str(item.get("kind", "fork"))
        if parent_branch not in branch_by_id or child_branch not in branch_by_id:
            raise ValidationError(
                E_CONNECTION,
                "connection references an unknown branch",
                path,
            )
        if branch_by_id[child_branch]["parent_id"] != parent_branch:
            raise ValidationError(
                E_CONNECTION,
                "connection parent/child does not match branch parent_id",
                path,
            )
        if node_ref != branch_by_id[child_branch]["junction_ref"]:
            raise ValidationError(
                E_CONNECTION,
                "connection node_ref does not match child junction_ref",
                f"{path}.node_ref",
            )
        if child_branch in connected_children:
            raise ValidationError(
                E_CONNECTION,
                "a child branch may have only one connection record",
                f"{path}.child_branch",
            )
        connected_children.add(child_branch)
        connection_objects.append(
            {
                "id": connection_id,
                "kind": kind,
                "parent_branch": parent_branch,
                "child_branch": child_branch,
                "node_ref": node_ref,
            }
        )
    _unique_ids(connection_objects, "$.connections")
    for branch in branch_objects:
        if branch["parent_id"] is not None and branch["id"] not in connected_children:
            raise ValidationError(
                E_CONNECTION,
                "every child branch must have a connection record",
                "$.connections",
                {"child_branch": branch["id"]},
            )

    sections = _require_list(project.get("sections"), "$.sections", 1)
    section_objects: list[dict[str, Any]] = []
    referenced_points: set[str] = set()
    for index, section in enumerate(sections):
        path = f"$.sections[{index}]"
        item = _require_mapping(section, path)
        section_id = _require_text(item.get("id"), f"{path}.id")
        branch_id = _require_text(item.get("branch_id"), f"{path}.branch_id")
        centerline_ref = _require_text(
            item.get("centerline_ref"), f"{path}.centerline_ref"
        )
        if branch_id not in branch_by_id:
            raise ValidationError(
                E_SECTION_REFERENCE,
                f"unknown branch {branch_id!r}",
                f"{path}.branch_id",
            )
        if centerline_ref not in points_by_id:
            raise ValidationError(
                E_SECTION_REFERENCE,
                f"unknown centerline point {centerline_ref!r}",
                f"{path}.centerline_ref",
            )
        if centerline_ref not in branch_by_id[branch_id]["point_ids"]:
            raise ValidationError(
                E_SECTION_REFERENCE,
                "section centerline_ref does not belong to its branch",
                f"{path}.centerline_ref",
            )
        if centerline_ref in referenced_points:
            raise ValidationError(
                E_SECTION_REFERENCE,
                "multiple sections reference the same centerline point",
                f"{path}.centerline_ref",
            )
        referenced_points.add(centerline_ref)
        chainage = as_float(item.get("chainage"), f"{path}.chainage")
        reference_chainage = points_by_id[centerline_ref]["chainage"]
        if abs(chainage - reference_chainage) > 1e-7:
            raise ValidationError(
                E_CHAINAGE_REFERENCE,
                "section chainage must equal its centerline point chainage",
                f"{path}.chainage",
                {
                    "section_chainage": chainage,
                    "centerline_chainage": reference_chainage,
                },
            )
        closed = item.get("closed", True)
        if not isinstance(closed, bool):
            raise ValidationError(E_SCHEMA, "closed must be boolean", f"{path}.closed")
        points = _require_list(item.get("points"), f"{path}.points", 3 if closed else 2)
        parsed_points: list[list[float]] = []
        for point_index, point in enumerate(points):
            point_path = f"{path}.points[{point_index}]"
            pair = _require_list(point, point_path, 2)
            if len(pair) != 2:
                raise ValidationError(
                    E_SCHEMA, "section point must have exactly 2 coordinates", point_path
                )
            x = as_float(pair[0], f"{point_path}[0]")
            y = as_float(pair[1], f"{point_path}[1]")
            parsed_points.append([x, y])
        closed_duplicate_removed = False
        normalized_points = parsed_points
        if closed and np.allclose(parsed_points[0], parsed_points[-1], atol=1e-10):
            normalized_points = parsed_points[:-1]
            closed_duplicate_removed = True
        if closed:
            if len(normalized_points) < 3:
                raise ValidationError(
                    E_SECTION_GEOMETRY,
                    "closed section needs at least three unique vertices",
                    f"{path}.points",
                )
            if abs(polygon_area(np.asarray(normalized_points))) < 1e-10:
                raise ValidationError(
                    E_SECTION_GEOMETRY,
                    "closed section has zero area",
                    f"{path}.points",
                )
        for point_index in range(1, len(normalized_points)):
            if np.allclose(
                normalized_points[point_index],
                normalized_points[point_index - 1],
                atol=1e-12,
            ):
                raise ValidationError(
                    E_SECTION_GEOMETRY,
                    "section contains duplicate consecutive points",
                    f"{path}.points[{point_index}]",
                )
        array = np.asarray(normalized_points, dtype=float)
        orientation = principal_axis(array)
        section_objects.append(
            {
                "id": section_id,
                "branch_id": branch_id,
                "centerline_ref": centerline_ref,
                "chainage": chainage,
                "closed": closed,
                "points": normalized_points,
                "closed_duplicate_removed": closed_duplicate_removed,
                "confidence": points_by_id[centerline_ref]["confidence"],
                "declared_angle_deg": item.get("declared_angle_deg"),
                "pca_major": orientation[0],
                "pca_eigenvalue": orientation[1],
            }
        )
    _unique_ids(section_objects, "$.sections")

    # Section chainages are allowed to arrive unordered, but duplicates are
    # ambiguous for one-to-one surface stitching.
    by_branch: dict[str, list[float]] = {}
    for section in section_objects:
        by_branch.setdefault(section["branch_id"], []).append(section["chainage"])
    for branch_id, chainages in by_branch.items():
        ordered = sorted(chainages)
        for previous, current in zip(ordered, ordered[1:]):
            if current - previous <= 1e-9:
                raise ValidationError(
                    E_CHAINAGE_MONOTONIC,
                    "sections on a branch must have distinct chainages",
                    "$.sections",
                    {"branch_id": branch_id, "chainages": [previous, current]},
                )

    normalized = {
        "schema": SCHEMA,
        "project_id": project_id,
        "seed": project.get("seed"),
        "config": config,
        "centerline_points": point_objects,
        "branches": branch_objects,
        "connections": connection_objects,
        "sections": section_objects,
    }
    return normalized


def load_project(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValidationError(
            "E001_IO",
            f"cannot read project: {exc}",
            str(source),
        ) from exc
    except json.JSONDecodeError as exc:
        raise ValidationError(
            E_SCHEMA,
            f"invalid JSON: {exc.msg}",
            f"{source}:{exc.lineno}:{exc.colno}",
        ) from exc
    return validate_project(raw)


def project_index(project: dict[str, Any]) -> dict[str, Any]:
    points = {item["id"]: item for item in project["centerline_points"]}
    branches = {item["id"]: item for item in project["branches"]}
    sections = {item["id"]: item for item in project["sections"]}
    sections_by_branch: dict[str, list[dict[str, Any]]] = {}
    for section in project["sections"]:
        sections_by_branch.setdefault(section["branch_id"], []).append(section)
    for items in sections_by_branch.values():
        items.sort(key=lambda item: (item["chainage"], item["id"]))
    return {
        "points": points,
        "branches": branches,
        "sections": sections,
        "sections_by_branch": sections_by_branch,
    }


def safe_unit(vector: np.ndarray) -> np.ndarray:
    return unit(vector)
