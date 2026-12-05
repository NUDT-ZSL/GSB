"""Parsing and validation for frame, gain field, blocks and shared seams."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"description must be a JSON object: {path}")
    return data


def resolve_asset(description_path: str | Path, relative_path: str) -> Path:
    """Resolve a data asset relative to the description, repo root or CWD."""
    description_path = Path(description_path).resolve()
    candidate = Path(relative_path)
    candidates = [
        description_path.parent / candidate,
        Path.cwd() / candidate,
        Path(__file__).resolve().parent.parent / candidate,
    ]
    if candidate.is_absolute():
        return candidate
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def rect_to_tuple(rect: Any) -> tuple[int, int, int, int]:
    if isinstance(rect, dict):
        return (
            int(rect["x0"]),
            int(rect["y0"]),
            int(rect["x1"]),
            int(rect["y1"]),
        )
    if isinstance(rect, (list, tuple)) and len(rect) == 4:
        return tuple(int(value) for value in rect)  # type: ignore[return-value]
    raise ValueError(f"invalid rectangle: {rect!r}")


def _point(value: Any) -> tuple[int, int]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"invalid point: {value!r}")
    return int(value[0]), int(value[1])


def validate_geometry(description: dict[str, Any], frame_size: tuple[int, int],
                      gain_shape: tuple[int, int]) -> dict[str, Any]:
    """Validate all geometric records and return legal processing geometry."""
    width, height = (int(frame_size[0]), int(frame_size[1]))
    gain_height, gain_width = (int(gain_shape[0]), int(gain_shape[1]))

    frame_declared = description.get("frame", {})
    declared_width = int(frame_declared.get("width", width))
    declared_height = int(frame_declared.get("height", height))
    frame_size_ok = (
        declared_width == width
        and declared_height == height
        and gain_width == width
        and gain_height == height
    )

    gain_declared = description.get("gain_field", {})
    domain = gain_declared.get("domain", {})
    domain_ok = (
        int(domain.get("x_min", 0)) == 0
        and int(domain.get("y_min", 0)) == 0
        and int(domain.get("x_max", width)) == width
        and int(domain.get("y_max", height)) == height
    )
    gain_shape_ok = gain_shape == (height, width)
    gain_domain_ok = frame_size_ok and domain_ok and gain_shape_ok

    legal_blocks: list[dict[str, Any]] = []
    invalid_blocks: list[dict[str, Any]] = []
    blocks_by_id: dict[str, dict[str, Any]] = {}

    for raw_block in description.get("blocks", []):
        block_id = str(raw_block.get("block_id", "<missing>"))
        reasons: list[str] = []
        try:
            x0, y0, x1, y1 = rect_to_tuple(raw_block.get("rect"))
        except Exception as exc:  # noqa: BLE001 - report malformed records
            invalid_blocks.append({
                "block_id": block_id,
                "rect": raw_block.get("rect"),
                "reasons": [f"rect_parse_error: {exc}"],
            })
            continue

        if x0 < 0 or y0 < 0 or x1 > width or y1 > height:
            reasons.append(
                f"out_of_bounds: rect=({x0},{y0},{x1},{y1}) "
                f"frame=({width},{height})"
            )
        if x1 <= x0 or y1 <= y0:
            reasons.append(f"empty_or_invalid_rect: width={x1 - x0}, height={y1 - y0}")
        if raw_block.get("closed", True) is not True:
            reasons.append("block_not_closed: closed flag is not true")
        if not isinstance(raw_block.get("curve"), dict):
            reasons.append("missing_curve_parameters")

        record = {
            "block_id": block_id,
            "rect": [x0, y0, x1, y1],
            "x0": x0,
            "y0": y0,
            "x1": x1,
            "y1": y1,
            "width": x1 - x0,
            "height": y1 - y0,
            "area_px": max(0, x1 - x0) * max(0, y1 - y0),
            "closed": bool(raw_block.get("closed", True)),
            "curve": raw_block.get("curve", {}),
            "parameter_version": int(raw_block.get("parameter_version", 1)),
            "source_record": raw_block,
        }
        if reasons:
            invalid_blocks.append({
                "block_id": block_id,
                "rect": [x0, y0, x1, y1],
                "reasons": reasons,
            })
        else:
            legal_blocks.append(record)
            blocks_by_id[block_id] = record

    legal_boundaries: list[dict[str, Any]] = []
    invalid_boundaries: list[dict[str, Any]] = []
    seen_boundary_ids: set[str] = set()
    edge_coordinate = {
        "left": lambda block: block["x0"],
        "right": lambda block: block["x1"],
        "top": lambda block: block["y0"],
        "bottom": lambda block: block["y1"],
    }

    for raw_boundary in description.get("boundaries", []):
        boundary_id = str(raw_boundary.get("boundary_id", "<missing>"))
        reasons: list[str] = []
        if boundary_id in seen_boundary_ids:
            reasons.append("duplicate_boundary_id")
        seen_boundary_ids.add(boundary_id)

        block_a_id = str(raw_boundary.get("block_a", ""))
        block_b_id = str(raw_boundary.get("block_b", ""))
        block_a = blocks_by_id.get(block_a_id)
        block_b = blocks_by_id.get(block_b_id)
        if block_a is None:
            reasons.append(f"missing_or_invalid_block_a: {block_a_id}")
        if block_b is None:
            reasons.append(f"missing_or_invalid_block_b: {block_b_id}")

        orientation = str(raw_boundary.get("orientation", ""))
        line = raw_boundary.get("line", {})
        try:
            start = _point(raw_boundary.get("start", [0, 0]))
            end = _point(raw_boundary.get("end", [0, 0]))
        except Exception as exc:  # noqa: BLE001
            start, end = (0, 0), (0, 0)
            reasons.append(f"endpoint_parse_error: {exc}")

        coordinate = None
        length = 0
        if orientation == "vertical":
            coordinate = int(line.get("coordinate", start[0]))
            if start[0] != coordinate or end[0] != coordinate:
                reasons.append("vertical_endpoints_do_not_share_line_coordinate")
            length = abs(end[1] - start[1])
            if block_a and block_b:
                edge_a = str(raw_boundary.get("edge_a", "right"))
                edge_b = str(raw_boundary.get("edge_b", "left"))
                if edge_a not in edge_coordinate or edge_b not in edge_coordinate:
                    reasons.append(f"unknown_edge: {edge_a}/{edge_b}")
                else:
                    coord_a = edge_coordinate[edge_a](block_a)
                    coord_b = edge_coordinate[edge_b](block_b)
                    if coordinate != coord_a:
                        reasons.append(
                            f"coordinate {coordinate} != {block_a_id}.{edge_a} {coord_a}"
                        )
                    if coordinate != coord_b:
                        reasons.append(
                            f"coordinate {coordinate} != {block_b_id}.{edge_b} {coord_b}"
                        )
                    y0, y1 = sorted((start[1], end[1]))
                    if y0 < block_a["y0"] or y1 > block_a["y1"]:
                        reasons.append("boundary_segment_outside_block_a_y_range")
                    if y0 < block_b["y0"] or y1 > block_b["y1"]:
                        reasons.append("boundary_segment_outside_block_b_y_range")
        elif orientation == "horizontal":
            coordinate = int(line.get("coordinate", start[1]))
            if start[1] != coordinate or end[1] != coordinate:
                reasons.append("horizontal_endpoints_do_not_share_line_coordinate")
            length = abs(end[0] - start[0])
            if block_a and block_b:
                edge_a = str(raw_boundary.get("edge_a", "bottom"))
                edge_b = str(raw_boundary.get("edge_b", "top"))
                if edge_a not in edge_coordinate or edge_b not in edge_coordinate:
                    reasons.append(f"unknown_edge: {edge_a}/{edge_b}")
                else:
                    coord_a = edge_coordinate[edge_a](block_a)
                    coord_b = edge_coordinate[edge_b](block_b)
                    if coordinate != coord_a:
                        reasons.append(
                            f"coordinate {coordinate} != {block_a_id}.{edge_a} {coord_a}"
                        )
                    if coordinate != coord_b:
                        reasons.append(
                            f"coordinate {coordinate} != {block_b_id}.{edge_b} {coord_b}"
                        )
                    x0, x1 = sorted((start[0], end[0]))
                    if x0 < block_a["x0"] or x1 > block_a["x1"]:
                        reasons.append("boundary_segment_outside_block_a_x_range")
                    if x0 < block_b["x0"] or x1 > block_b["x1"]:
                        reasons.append("boundary_segment_outside_block_b_x_range")
        else:
            reasons.append(f"unsupported_orientation: {orientation!r}")

        if length <= 0:
            reasons.append("boundary_length_must_be_positive")
        sample_width = int(raw_boundary.get("sample_width_px", 4))
        if sample_width <= 0:
            reasons.append("sample_width_px_must_be_positive")

        record = {
            "boundary_id": boundary_id,
            "block_a": block_a_id,
            "block_b": block_b_id,
            "orientation": orientation,
            "coordinate": coordinate,
            "start": list(start),
            "end": list(end),
            "length_px": length,
            "sample_width_px": sample_width,
            "threshold": float(
                raw_boundary.get(
                    "threshold",
                    description.get("reference", {}).get("seam_threshold_default", 0.025),
                )
            ),
            "injected_cause": str(raw_boundary.get("injected_cause", "unknown")),
            "injection": raw_boundary.get("injection", {}),
            "source_record": raw_boundary,
        }
        if reasons:
            invalid_boundaries.append({"boundary_id": boundary_id, "reasons": reasons})
        else:
            legal_boundaries.append(record)

    connected_components = _boundary_components(legal_boundaries)
    processing_allowed = (
        frame_size_ok
        and gain_domain_ok
        and bool(legal_blocks)
        and bool(legal_boundaries)
    )
    has_excluded_records = bool(invalid_blocks or invalid_boundaries)
    if not processing_allowed:
        status = "failed"
    elif has_excluded_records:
        status = "valid_with_excluded_geometry"
    else:
        status = "ok"

    return {
        "status": status,
        "processing_allowed": processing_allowed,
        "frame_size_ok": frame_size_ok,
        "gain_domain_ok": gain_domain_ok,
        "frame": {"width": width, "height": height},
        "gain_shape": [gain_height, gain_width],
        "legal_blocks": legal_blocks,
        "invalid_blocks": invalid_blocks,
        "legal_boundaries": legal_boundaries,
        "invalid_boundaries": invalid_boundaries,
        "topology_connected": len(connected_components) == 1,
        "connected_components": connected_components,
        "summary": {
            "declared_blocks": len(description.get("blocks", [])),
            "legal_block_count": len(legal_blocks),
            "invalid_block_count": len(invalid_blocks),
            "declared_boundaries": len(description.get("boundaries", [])),
            "legal_boundary_count": len(legal_boundaries),
            "invalid_boundary_count": len(invalid_boundaries),
        },
    }


def _boundary_components(boundaries: list[dict[str, Any]]) -> list[list[str]]:
    adjacency: dict[str, set[str]] = {}
    for boundary in boundaries:
        for node in (boundary["block_a"], boundary["block_b"]):
            adjacency.setdefault(node, set())
    for boundary in boundaries:
        adjacency[boundary["block_a"]].add(boundary["block_b"])
        adjacency[boundary["block_b"]].add(boundary["block_a"])
    seen: set[str] = set()
    components: list[list[str]] = []
    for node in sorted(adjacency):
        if node in seen:
            continue
        stack = [node]
        component: list[str] = []
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            component.append(current)
            stack.extend(sorted(adjacency[current] - seen))
        components.append(sorted(component))
    return components
