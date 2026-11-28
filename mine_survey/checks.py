"""Independent QC checks over generated mesh and stroke geometry."""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np
from shapely.geometry import LineString, shape
from shapely.validation import explain_validity

from .util import clean_value, sha256_json


def _issue(
    issue_type: str,
    severity: str,
    message: str,
    *,
    branch_id: str | None = None,
    layer_id: str | None = None,
    segment: dict[str, Any] | None = None,
    coordinates: list[list[float]] | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": issue_type,
        "severity": severity,
        "message": message,
    }
    if branch_id is not None:
        payload["branch_id"] = branch_id
    if layer_id is not None:
        payload["layer_id"] = layer_id
    if segment is not None:
        payload["segment"] = segment
    if coordinates:
        payload["coordinates"] = coordinates
    if extra:
        payload.update(extra)
    return payload


def _line_self_intersection_points(coordinates: Iterable[Iterable[float]]) -> list[list[float]]:
    points = [(float(item[0]), float(item[1])) for item in coordinates]
    if len(points) < 4:
        return []
    line = LineString(points)
    if line.is_simple:
        return []
    segments = []
    for index in range(len(points) - 1):
        if points[index] == points[index + 1]:
            continue
        segment = LineString([points[index], points[index + 1]])
        segments.append((index, segment))
    found: list[list[float]] = []
    for first_index in range(len(segments)):
        first_original, first = segments[first_index]
        for second_index in range(first_index + 1, len(segments)):
            second_original, second = segments[second_index]
            if second_original == first_original + 1:
                continue
            if first_original == 0 and second_original == len(segments) - 1:
                continue
            if not first.envelope.intersects(second.envelope):
                continue
            intersection = first.intersection(second)
            if intersection.is_empty:
                continue
            if intersection.geom_type == "Point":
                candidates = [intersection]
            elif hasattr(intersection, "geoms"):
                candidates = list(intersection.geoms)
            else:
                continue
            for candidate in candidates:
                if candidate.geom_type == "Point":
                    coordinate = [round(float(candidate.x), 8), round(float(candidate.y), 8)]
                    if coordinate not in found:
                        found.append(coordinate)
    return found


def _band_geometry_intersections(geometry: Any) -> list[list[float]]:
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        boundaries = [geometry.exterior] + list(geometry.interiors)
    elif geometry.geom_type == "MultiPolygon":
        boundaries = []
        for polygon in geometry.geoms:
            boundaries.append(polygon.exterior)
            boundaries.extend(polygon.interiors)
    else:
        return []
    points: list[list[float]] = []
    for boundary in boundaries:
        for point in _line_self_intersection_points(boundary.coords):
            if point not in points:
                points.append(point)
    return points


def _nearest_axis_chainage(
    point: tuple[float, float],
    samples: list[dict[str, Any]],
) -> float:
    return min(
        samples,
        key=lambda sample: (sample["x"] - point[0]) ** 2
        + (sample["y"] - point[1]) ** 2,
    )["chainage"]


def _measure_band_widths(
    project: dict[str, Any],
    axis: dict[str, Any],
    strokes: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    config = project["config"]
    half_width = float(config["design_width"]) / 2.0
    max_offset = half_width * max(float(layer["outer_ratio"]) for layer in config["stroke_layers"])
    branch_bands = {
        (item["branch_id"], item["layer_id"]): shape(item["geometry"])
        for item in strokes["branch_bands"]
        if item["geometry"].get("type") not in {"GeometryCollection", None}
    }
    axis_by_branch = {item["id"]: item for item in axis["branches"]}
    junctions = project["connections"]
    summaries: list[dict[str, Any]] = []
    width_jump_issues: list[dict[str, Any]] = []
    width_tolerance = float(config["tolerances"]["stroke_width"])
    jump_tolerance = float(config["tolerances"]["width_jump"])
    coverage_tolerance = float(config["tolerances"]["coverage"])

    for layer in config["stroke_layers"]:
        nominal = half_width * (float(layer["outer_ratio"]) - float(layer["inner_ratio"]))
        layer_summaries = []
        for branch in axis["branches"]:
            geometry = branch_bands.get((branch["id"], layer["id"]))
            if geometry is None or geometry.is_empty:
                continue
            samples = branch["samples"]
            start_chainage = samples[0]["chainage"] + max_offset * 1.1
            end_chainage = samples[-1]["chainage"] - max_offset * 1.1
            junction_chainages = [
                item["chainage"]
                for item in project["centerline_points"]
                if item["id"] in {connection["node_ref"] for connection in junctions}
            ]
            measurements: list[dict[str, Any]] = []
            previous_chainage = -math.inf
            for sample in samples:
                chainage = float(sample["chainage"])
                if chainage < start_chainage or chainage > end_chainage:
                    continue
                if any(abs(chainage - node_chainage) < max_offset * 1.25 for node_chainage in junction_chainages):
                    continue
                if chainage - previous_chainage < 1.6:
                    continue
                previous_chainage = chainage
                heading = math.radians(float(sample["heading_deg"]))
                normal = np.array([-math.sin(heading), math.cos(heading)], dtype=float)
                point = np.array([float(sample["x"]), float(sample["y"])], dtype=float)
                left_ray = LineString(
                    [point, point + normal * (max_offset * 1.8)]
                )
                right_ray = LineString(
                    [point, point - normal * (max_offset * 1.8)]
                )
                left_width = float(geometry.intersection(left_ray).length)
                right_width = float(geometry.intersection(right_ray).length)
                measurements.append(
                    {
                        "chainage": chainage,
                        "left_width": left_width,
                        "right_width": right_width,
                        "max_error": max(
                            abs(left_width - nominal), abs(right_width - nominal)
                        ),
                    }
                )
            if not measurements:
                continue
            max_error = max(item["max_error"] for item in measurements)
            max_jump = 0.0
            jump_location = None
            for previous, current in zip(measurements, measurements[1:]):
                jump = abs(current["left_width"] - previous["left_width"])
                jump = max(jump, abs(current["right_width"] - previous["right_width"]))
                if jump > max_jump:
                    max_jump = jump
                    jump_location = [previous["chainage"], current["chainage"]]
            width_fail = max_error > width_tolerance
            jump_fail = max_jump > jump_tolerance
            coverage_gap_samples = [
                {
                    "chainage": item["chainage"],
                    "left_width": item["left_width"],
                    "right_width": item["right_width"],
                }
                for item in measurements
                if min(item["left_width"], item["right_width"])
                < nominal - coverage_tolerance
            ]
            if jump_fail and jump_location is not None:
                width_jump_issues.append(
                    _issue(
                        "stroke_width_jump",
                        "error",
                        (
                            f"adjacent stroke widths change by {max_jump:.6f} m, "
                            f"above tolerance {jump_tolerance:.6f} m"
                        ),
                        branch_id=branch["id"],
                        layer_id=layer["id"],
                        segment={
                            "from_chainage": jump_location[0],
                            "to_chainage": jump_location[1],
                        },
                        extra={"measured_jump": max_jump},
                    )
                )
            layer_summaries.append(
                {
                    "branch_id": branch["id"],
                    "layer_id": layer["id"],
                    "nominal_width": nominal,
                    "sample_count": len(measurements),
                    "max_abs_width_error": max_error,
                    "max_adjacent_width_jump": max_jump,
                    "width_error_within_tolerance": not width_fail,
                    "width_jump_within_tolerance": not jump_fail,
                    "coverage_gap_samples": coverage_gap_samples,
                    "worst_sample": max(measurements, key=lambda item: item["max_error"]),
                    "status": (
                        "pass"
                        if not width_fail and not jump_fail and not coverage_gap_samples
                        else "fail"
                    ),
                }
            )
        summaries.extend(layer_summaries)
    return summaries, width_jump_issues


def _configured_coverage_gaps(
    project: dict[str, Any],
) -> list[dict[str, Any]]:
    layers = project["config"]["stroke_layers"]
    tolerance = float(project["config"]["tolerances"]["coverage"])
    issues: list[dict[str, Any]] = []
    previous_outer = 0.0
    for layer in layers:
        inner = float(layer["inner_ratio"])
        if inner - previous_outer > tolerance:
            issues.append(
                _issue(
                    "coverage_gap",
                    "error",
                    (
                        f"configured stroke gap of {inner - previous_outer:.6f} "
                        f"(ratio) before layer {layer['id']}"
                    ),
                    layer_id=layer["id"],
                    segment={"from_ratio": previous_outer, "to_ratio": inner},
                )
            )
        previous_outer = max(previous_outer, float(layer["outer_ratio"]))
    if 1.0 - previous_outer > tolerance:
        issues.append(
            _issue(
                "coverage_gap",
                "error",
                f"stroke layers stop {1.0 - previous_outer:.6f} before design boundary",
                layer_id=layers[-1]["id"],
                segment={"from_ratio": previous_outer, "to_ratio": 1.0},
            )
        )
    return issues


def run_checks(
    project: dict[str, Any],
    axis: dict[str, Any],
    mesh: dict[str, Any],
    strokes: dict[str, Any],
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    layers = project["config"]["stroke_layers"]
    layer_geometries = {
        item["id"]: shape(item["geometry"])
        for item in strokes["layer_bands"]
        if item["geometry"].get("type") not in {"GeometryCollection", None}
    }
    axis_by_branch = {item["id"]: item for item in axis["branches"]}

    # Geometry validity and explicit boundary self-intersections.
    for layer in strokes["layer_bands"]:
        geometry = layer_geometries.get(layer["id"])
        if geometry is None or geometry.is_empty:
            issues.append(
                _issue(
                    "missing_band",
                    "error",
                    "layer band geometry is empty",
                    layer_id=layer["id"],
                )
            )
            continue
        if not geometry.is_valid:
            intersections = _band_geometry_intersections(geometry)
            issues.append(
                _issue(
                    "self_intersection",
                    "error",
                    f"invalid band: {explain_validity(geometry)}",
                    layer_id=layer["id"],
                    coordinates=intersections,
                )
            )
        elif not geometry.boundary.is_simple:
            intersections = _band_geometry_intersections(geometry)
            issues.append(
                _issue(
                    "self_intersection",
                    "error",
                    "layer band boundary is not simple",
                    layer_id=layer["id"],
                    coordinates=intersections,
                )
            )

    # Offset line self-intersections, with nearest branch chainage attached.
    for offset in strokes["branch_offset_lines"]:
        samples = axis_by_branch.get(offset["branch_id"], {}).get("samples", [])
        for key in ("inner_offset_line", "outer_offset_line"):
            coordinates = offset.get(key, [])
            intersections = _line_self_intersection_points(coordinates)
            for coordinate in intersections:
                chainage = (
                    _nearest_axis_chainage(tuple(coordinate), samples)
                    if samples
                    else None
                )
                issues.append(
                    _issue(
                        "offset_line_self_intersection",
                        "error",
                        f"{key} self-intersects",
                        branch_id=offset["branch_id"],
                        layer_id=offset["layer_id"],
                        segment=(
                            {"chainage": chainage} if chainage is not None else None
                        ),
                        coordinates=[coordinate],
                    )
                )

    # Cross-layer interpenetration. Touching boundaries have zero area and are
    # permitted; positive-area overlap is not.
    layer_list = [layer for layer in layers if layer["id"] in layer_geometries]
    for first_index in range(len(layer_list)):
        first = layer_geometries[layer_list[first_index]["id"]]
        for second_index in range(first_index + 1, len(layer_list)):
            second = layer_geometries[layer_list[second_index]["id"]]
            intersection = first.intersection(second)
            if not intersection.is_empty and intersection.area > 1e-7:
                representative = intersection.representative_point()
                issues.append(
                    _issue(
                        "layer_interpenetration",
                        "error",
                        (
                            f"layers {layer_list[first_index]['id']} and "
                            f"{layer_list[second_index]['id']} overlap"
                        ),
                        layer_id=layer_list[second_index]["id"],
                        coordinates=[[float(representative.x), float(representative.y)]],
                        extra={"overlap_area": float(intersection.area)},
                    )
                )

    issues.extend(_configured_coverage_gaps(project))
    width_segments, width_issues = _measure_band_widths(project, axis, strokes)
    issues.extend(width_issues)
    stroke_tolerance = float(project["config"]["tolerances"]["stroke_width"])
    for summary in width_segments:
        if not summary["width_error_within_tolerance"]:
            issues.append(
                _issue(
                    "stroke_width_error",
                    "error",
                    (
                        f"width error {summary['max_abs_width_error']:.6f} m exceeds "
                        f"tolerance {stroke_tolerance:.6f} m"
                    ),
                    branch_id=summary["branch_id"],
                    layer_id=summary["layer_id"],
                    segment={
                        "chainage": summary["worst_sample"]["chainage"],
                    },
                )
            )
        if summary.get("coverage_gap_samples"):
            first_gap = summary["coverage_gap_samples"][0]
            issues.append(
                _issue(
                    "coverage_gap",
                    "error",
                    (
                        f"measured lateral coverage {min(first_gap['left_width'], first_gap['right_width']):.6f} m "
                        f"is below nominal {summary['nominal_width']:.6f} m with "
                        f"coverage tolerance {project['config']['tolerances']['coverage']:.6f} m"
                    ),
                    branch_id=summary["branch_id"],
                    layer_id=summary["layer_id"],
                    segment={"chainage": first_gap["chainage"]},
                    coordinates=None,
                )
            )

    # Mesh topology checks. Plan projection may legitimately overlap on the
    # concave side of a closed contour sweep; parameter-space orientation is the
    # authoritative flip test.
    for branch in mesh["branches"]:
        checks = branch.get("surface_checks", {})
        if checks.get("parameter_space_flips", 0) > 0:
            issues.append(
                _issue(
                    "mesh_flip",
                    "error",
                    f"{checks['parameter_space_flips']} triangles flip in parameter space",
                    branch_id=branch["id"],
                )
            )
        if checks.get("degenerate_triangles", 0) > 0:
            issues.append(
                _issue(
                    "mesh_degenerate",
                    "error",
                    f"{checks['degenerate_triangles']} degenerate triangles",
                    branch_id=branch["id"],
                )
            )
        max_start_error = float(
            checks.get("max_ring_start_alignment_error_deg", 0.0)
        )
        max_allowed = 360.0 / max(int(mesh.get("resample_count", 1)), 1)
        if max_start_error > max_allowed:
            issues.append(
                _issue(
                    "mesh_start_twist",
                    "error",
                    (
                        f"ring start alignment error {max_start_error:.6f} deg "
                        f"exceeds one-sample-step limit {max_allowed:.6f} deg"
                    ),
                    branch_id=branch["id"],
                )
            )
        if branch.get("status") == "insufficient_sections":
            issues.append(
                _issue(
                    "mesh_insufficient_sections",
                    "warning",
                    "branch has fewer than two sections; no span generated",
                    branch_id=branch["id"],
                )
            )

    # Junction annulus validity.
    for junction in strokes["junctions"]:
        for layer in junction["layers"]:
            geometry = shape(layer["geometry"])
            if not geometry.is_valid:
                issues.append(
                    _issue(
                        "junction_geometry_invalid",
                        "error",
                        f"junction fillet is invalid: {explain_validity(geometry)}",
                        layer_id=layer["layer_id"],
                        coordinates=[
                            [junction["point"][0], junction["point"][1]]
                        ],
                        extra={"junction_id": junction["id"]},
                    )
                )

    severity_rank = {"error": 0, "warning": 1, "info": 2}
    issues.sort(
        key=lambda item: (
            severity_rank.get(item["severity"], 9),
            item["type"],
            item.get("branch_id", ""),
            item.get("layer_id", ""),
            str(item.get("segment", "")),
        )
    )
    for index, issue in enumerate(issues, start=1):
        issue["id"] = f"QC-{index:04d}"
        issue["issue_code"] = issue.pop("type")
    counts: dict[str, int] = {}
    for issue in issues:
        key = issue["issue_code"]
        counts[key] = counts.get(key, 0) + 1
    return clean_value(
        {
            "schema": "mine-survey-checks/v1",
            "project_id": project["project_id"],
            "geometry_fingerprint": sha256_json(
                {
                    "axis": axis,
                    "mesh": mesh,
                    "strokes": strokes,
                }
            ),
            "summary": {
                "issue_count": len(issues),
                "error_count": sum(item["severity"] == "error" for item in issues),
                "warning_count": sum(item["severity"] == "warning" for item in issues),
                "by_code": counts,
                "self_intersection_count": counts.get(
                    "self_intersection", 0
                )
                + counts.get("offset_line_self_intersection", 0),
                "coverage_gap_count": counts.get("coverage_gap", 0),
                "width_jump_count": counts.get("stroke_width_jump", 0),
            },
            "width_segments": width_segments,
            "issues": issues,
        }
    )
