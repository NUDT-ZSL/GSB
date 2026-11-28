"""Deterministic SVG display and GeoJSON aggregation."""

from __future__ import annotations

import html
from typing import Any, Iterable

from shapely.geometry import shape

from .util import clean_value, write_json, write_text


def _rings(geometry: Any) -> list[list[list[float]]]:
    if geometry.geom_type == "Polygon":
        return [
            [[float(x), float(y)] for x, y in geometry.exterior.coords]
        ] + [
            [[float(x), float(y)] for x, y in interior.coords]
            for interior in geometry.interiors
        ]
    if geometry.geom_type == "MultiPolygon":
        result = []
        for polygon in geometry.geoms:
            result.extend(_rings(polygon))
        return result
    return []


def _path_data(geometry: Any, transform: Any) -> str:
    commands: list[str] = []
    for ring in _rings(geometry):
        if len(ring) < 3:
            continue
        first = transform(ring[0])
        commands.append(f"M {first[0]:.3f} {first[1]:.3f}")
        for point in ring[1:]:
            x, y = transform(point)
            commands.append(f"L {x:.3f} {y:.3f}")
        commands.append("Z")
    return " ".join(commands)


def _line_path(coordinates: Iterable[Iterable[float]], transform: Any) -> str:
    points = list(coordinates)
    if len(points) < 2:
        return ""
    first = transform(points[0])
    commands = [f"M {first[0]:.3f} {first[1]:.3f}"]
    for point in points[1:]:
        x, y = transform(point)
        commands.append(f"L {x:.3f} {y:.3f}")
    return " ".join(commands)


def write_svg(
    path: str,
    project: dict[str, Any],
    axis: dict[str, Any],
    mesh: dict[str, Any],
    strokes: dict[str, Any],
    report: dict[str, Any],
) -> None:
    xs: list[float] = []
    ys: list[float] = []
    for branch in axis["branches"]:
        for sample in branch["samples"]:
            xs.append(float(sample["x"]))
            ys.append(float(sample["y"]))
    for section in project["sections"]:
        for point in section["points"]:
            xs.append(float(point[0]))
            ys.append(float(point[1]))
    if not xs:
        xs, ys = [0.0, 1.0], [0.0, 1.0]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    padding = 45.0
    width = 1200.0
    height = 760.0
    scale = min(
        (width - 2 * padding) / max(max_x - min_x, 1e-6),
        (height - 2 * padding) / max(max_y - min_y, 1e-6),
    )
    content_width = (max_x - min_x) * scale
    content_height = (max_y - min_y) * scale
    offset_x = (width - content_width) / 2.0
    offset_y = (height - content_height) / 2.0

    def transform(point: Iterable[float]) -> tuple[float, float]:
        return (
            offset_x + (float(point[0]) - min_x) * scale,
            height - (offset_y + (float(point[1]) - min_y) * scale),
        )

    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:.0f}" '
            f'height="{height:.0f}" viewBox="0 0 {width:.0f} {height:.0f}">'
        ),
        "<defs>",
        '<pattern id="grid" width="24" height="24" patternUnits="userSpaceOnUse">',
        '<path d="M 24 0 L 0 0 0 24" fill="none" stroke="#e8edf3" stroke-width="0.7"/>',
        "</pattern>",
        "</defs>",
        f'<rect width="{width:.0f}" height="{height:.0f}" fill="#f8fafc"/>',
        f'<rect x="{padding:.0f}" y="{padding:.0f}" width="{width-2*padding:.0f}" '
        f'height="{height-2*padding:.0f}" fill="url(#grid)" stroke="#cbd5e1"/>',
        f'<text x="{padding:.0f}" y="27" font-family="sans-serif" font-size="18" '
        f'font-weight="700" fill="#102a43">{html.escape(project["project_id"])} '
        "· 巷道轴线与分层描边展示</text>",
        f'<text x="{padding:.0f}" y="47" font-family="sans-serif" font-size="11" '
        f'fill="#486581">status={report["status"]} · geometry='
        f'{report["geometry_fingerprint"][:16]} · coordinate=plan XY</text>',
    ]

    for layer in strokes["layer_bands"]:
        geometry = shape(layer["geometry"])
        path_data = _path_data(geometry, transform)
        if not path_data:
            continue
        parts.append(
            f'<path d="{path_data}" fill="{html.escape(layer["color"])}" '
            f'fill-opacity="0.52" stroke="{html.escape(layer["color"])}" '
            'stroke-width="0.8" fill-rule="evenodd"/>'
        )

    for branch in axis["branches"]:
        coordinates = [(sample["x"], sample["y"]) for sample in branch["samples"]]
        path_data = _line_path(coordinates, transform)
        parts.append(
            f'<path d="{path_data}" fill="none" stroke="#0b4f6c" '
            'stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
        )

    for section in project["sections"]:
        points = section["points"] + [section["points"][0]]
        path_data = _line_path(points, transform)
        center = transform(
            (
                sum(point[0] for point in section["points"]) / len(section["points"]),
                sum(point[1] for point in section["points"]) / len(section["points"]),
            )
        )
        parts.append(
            f'<path d="{path_data}" fill="none" stroke="#334e68" '
            'stroke-width="1.0" opacity="0.82"/>'
        )
        parts.append(
            f'<circle cx="{center[0]:.3f}" cy="{center[1]:.3f}" r="2.6" '
            'fill="#ffffff" stroke="#0b4f6c" stroke-width="1.3"/>'
        )
        parts.append(
            f'<text x="{center[0] + 5:.3f}" y="{center[1] - 5:.3f}" '
            'font-family="sans-serif" font-size="8.5" fill="#243b53">'
            f"{html.escape(section['id'])}</text>"
        )

    for junction in strokes["junctions"]:
        x, y = transform(junction["point"])
        parts.append(
            f'<circle cx="{x:.3f}" cy="{y:.3f}" r="7.0" fill="none" '
            'stroke="#b42318" stroke-width="2.0"/>'
        )
        parts.append(
            f'<text x="{x + 9:.3f}" y="{y + 3:.3f}" font-family="sans-serif" '
            f'font-size="9" fill="#b42318">{html.escape(junction["id"])}</text>'
        )

    legend_x = width - 265
    legend_y = 67
    parts.extend(
        [
            f'<rect x="{legend_x:.0f}" y="{legend_y:.0f}" width="235" height="102" '
            'rx="6" fill="#ffffff" stroke="#bcccdc"/>',
            f'<text x="{legend_x+12:.0f}" y="{legend_y+20:.0f}" '
            'font-family="sans-serif" font-size="11" font-weight="700" '
            'fill="#102a43">图例</text>',
        ]
    )
    legend_items = [("轴线", "#0b4f6c")] + [
        (layer["name"], layer["color"]) for layer in strokes["layer_bands"]
    ]
    for index, (label, color) in enumerate(legend_items):
        y = legend_y + 38 + index * 17
        parts.append(
            f'<rect x="{legend_x+12:.0f}" y="{y-9:.0f}" width="18" height="9" '
            f'fill="{html.escape(color)}" stroke="#52606d" stroke-width="0.5"/>'
        )
        parts.append(
            f'<text x="{legend_x+38:.0f}" y="{y:.0f}" font-family="sans-serif" '
            f'font-size="9.5" fill="#243b53">{html.escape(label)}</text>'
        )

    scale_bar = 100.0
    scale_text = scale_bar / scale
    parts.extend(
        [
            f'<line x1="{padding:.0f}" y1="{height-padding+18:.0f}" '
            f'x2="{padding+scale_bar:.0f}" y2="{height-padding+18:.0f}" '
            'stroke="#102a43" stroke-width="2"/>',
            f'<text x="{padding:.0f}" y="{height-padding+34:.0f}" '
            f'font-family="sans-serif" font-size="10" fill="#102a43">'
            f"{scale_text:.1f} m</text>",
        ]
    )
    parts.append("</svg>")
    write_text(path, "\n".join(parts) + "\n")


def write_geojson(
    path: str,
    project: dict[str, Any],
    axis: dict[str, Any],
    strokes: dict[str, Any],
) -> None:
    features: list[dict[str, Any]] = []
    for branch in axis["branches"]:
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [sample["x"], sample["y"]] for sample in branch["samples"]
                    ],
                },
                "properties": {
                    "kind": "axis",
                    "branch_id": branch["id"],
                    "label": branch["label"],
                },
            }
        )
    for layer in strokes["layer_bands"]:
        features.append(
            {
                "type": "Feature",
                "geometry": layer["geometry"],
                "properties": {
                    "kind": "stroke_band",
                    "layer_id": layer["id"],
                    "name": layer["name"],
                    "nominal_width": layer["nominal_width"],
                },
            }
        )
    for section in project["sections"]:
        coordinates = [
            [float(point[0]), float(point[1])] for point in section["points"]
        ]
        if section["closed"] and coordinates:
            coordinates.append(coordinates[0])
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coordinates},
                "properties": {
                    "kind": "section",
                    "section_id": section["id"],
                    "branch_id": section["branch_id"],
                    "chainage": section["chainage"],
                    "closed": section["closed"],
                },
            }
        )
    for junction in strokes["junctions"]:
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": junction["point"]},
                "properties": {
                    "kind": "junction",
                    "junction_id": junction["id"],
                    "join_method": junction["join_method"],
                },
            }
        )
    write_json(
        path,
        clean_value(
            {
                "type": "FeatureCollection",
                "features": features,
            }
        ),
    )
