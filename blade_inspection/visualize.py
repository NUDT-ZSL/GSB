from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Any

import numpy as np

from .schema import ValidatedSample
from .util import write_json


def _rotation_matrix(yaw_deg: float, pitch_deg: float) -> np.ndarray:
    yaw = math.radians(yaw_deg)
    pitch = math.radians(pitch_deg)
    rz = np.array(
        [
            [math.cos(yaw), -math.sin(yaw), 0.0],
            [math.sin(yaw), math.cos(yaw), 0.0],
            [0.0, 0.0, 1.0],
        ]
    )
    rx = np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, math.cos(pitch), -math.sin(pitch)],
            [0.0, math.sin(pitch), math.cos(pitch)],
        ]
    )
    return rx @ rz


def _project(points: np.ndarray, rotation: np.ndarray) -> np.ndarray:
    rotated = points @ rotation.T
    return np.stack((rotated[:, 0], -rotated[:, 2]), axis=1)


def _svg_polyline(points: np.ndarray, **attrs: Any) -> str:
    if len(points) == 0:
        return ""
    d = " ".join(f"{point[0]:.2f},{point[1]:.2f}" for point in points)
    attributes = " ".join(
        f'{key.replace("_", "-")}="{html.escape(str(value), quote=True)}"'
        for key, value in attrs.items()
    )
    return f'<polyline points="{d}" {attributes}/>'


def _svg_polygon(points: np.ndarray, **attrs: Any) -> str:
    if len(points) < 3:
        return ""
    d = " ".join(f"{point[0]:.2f},{point[1]:.2f}" for point in points)
    attributes = " ".join(
        f'{key.replace("_", "-")}="{html.escape(str(value), quote=True)}"'
        for key, value in attrs.items()
    )
    return f'<polygon points="{d}" {attributes}/>'


def _stroke_boundary_polygons(layer: dict[str, Any]) -> list[np.ndarray]:
    polygons = []
    for run in layer.get("boundary_runs", []):
        left = np.asarray([point["position"] for point in run["left"]], dtype=float)
        right = np.asarray([point["position"] for point in run["right"]], dtype=float)
        if len(left) >= 2 and len(right) >= 2:
            polygons.append(np.vstack((left, right[::-1])))
    return polygons


def _find_centerline_position(centerline: dict[str, Any], arc: float) -> np.ndarray | None:
    best = None
    best_distance = float("inf")
    for segment in centerline["segments"]:
        for record in segment["samples"]:
            distance = abs(float(record["arc_length"]) - float(arc))
            if distance < best_distance:
                best_distance = distance
                best = np.asarray(record["position"], dtype=float)
    return best


def render_svg(sample: ValidatedSample, analysis: dict[str, Any]) -> str:
    width = 1500
    height = 950
    margin = 64
    all_points = [sample.vertices_before, sample.vertices_after]
    for stroke_key in ("stroke_before", "stroke_after"):
        for layer in analysis[stroke_key]["layers"]:
            for run in layer.get("boundary_runs", []):
                all_points.append(
                    np.asarray([point["position"] for point in run["left"]], dtype=float)
                )
                all_points.append(
                    np.asarray([point["position"] for point in run["right"]], dtype=float)
                )
    points = np.vstack([point for point in all_points if len(point)])
    center = 0.5 * (np.min(points, axis=0) + np.max(points, axis=0))
    rotation = _rotation_matrix(-54.0, 24.0)
    projected = _project(points, rotation)
    x_min, y_min = np.min(projected, axis=0)
    x_max, y_max = np.max(projected, axis=0)
    span_x = max(1e-9, x_max - x_min)
    span_y = max(1e-9, y_max - y_min)
    scale = min((width - 2 * margin) / span_x, (height - 2 * margin - 54) / span_y)
    offset_x = 0.5 * (width - scale * span_x) - scale * x_min
    offset_y = 86.0 + 0.5 * (height - 86.0 - margin - scale * span_y) - scale * y_min

    def project(values: np.ndarray) -> np.ndarray:
        result = _project(np.asarray(values, dtype=float), rotation)
        result[:, 0] = result[:, 0] * scale + offset_x
        result[:, 1] = result[:, 1] * scale + offset_y
        return result

    def project_one(value: list[float]) -> np.ndarray:
        return project(np.asarray([value], dtype=float))[0]

    def depth_color_base(value: float) -> float:
        rotated_depth = float((np.asarray(value, dtype=float) - center) @ rotation.T[1])
        return max(0.0, min(1.0, 0.55 + 0.10 * rotated_depth))

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        "<defs>",
        '<filter id="glow" x="-60%" y="-60%" width="220%" height="220%">'
        '<feGaussianBlur stdDeviation="3" result="blur"/>'
        '<feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>'
        "</filter>",
        '<pattern id="grid" width="32" height="32" patternUnits="userSpaceOnUse">'
        '<path d="M 32 0 L 0 0 0 32" fill="none" stroke="#1d2a39" stroke-width="0.6"/>'
        "</pattern>",
        "</defs>",
        f'<rect width="{width}" height="{height}" fill="#08111d"/>',
        f'<rect width="{width}" height="{height}" fill="url(#grid)" opacity="0.65"/>',
        '<text x="34" y="39" fill="#e6edf5" font-family="monospace" font-size="21" font-weight="700">'
        "Blade inspection stroke diagnostic / before vs aero-load deformation</text>",
        f'<text x="34" y="64" fill="#8fa6ba" font-family="monospace" font-size="13">'
        f"{html.escape(sample.data['sample_id'])} | seed={sample.data['seed']} | scenario={html.escape(str(sample.data.get('scenario')))}</text>",
    ]
    # Mesh wireframe (after deformation).
    triangles = sample.triangles
    vertices_after_projected = project(sample.vertices_after)
    mesh_lines = []
    for triangle in triangles[::3]:
        polygon = vertices_after_projected[triangle]
        d = " ".join(f"{point[0]:.2f},{point[1]:.2f}" for point in polygon)
        mesh_lines.append(
            f'<polyline points="{d} {d.split(" ")[0]}" fill="none" '
            'stroke="#53687e" stroke-width="0.38" opacity="0.26"/>'
        )
    parts.append('<g id="blade-mesh">' + "".join(mesh_lines) + "</g>")

    # Before-deformation strokes as a neutral dashed ghost.
    parts.append('<g id="before-strokes">')
    for layer in analysis["stroke_before"]["layers"]:
        for polygon in _stroke_boundary_polygons(layer):
            points_2d = project(polygon)
            parts.append(
                _svg_polygon(
                    points_2d,
                    fill="none",
                    stroke="#8c9bad",
                    stroke_width=1.0,
                    stroke_dasharray="4 4",
                    opacity=0.58,
                )
            )
    parts.append("</g>")

    # After-deformation stroke layers.
    parts.append('<g id="after-strokes">')
    for layer in analysis["stroke_after"]["layers"]:
        color = str(layer.get("color") or "#60a5fa")
        opacity = float(layer.get("opacity", 0.75))
        for polygon in _stroke_boundary_polygons(layer):
            points_2d = project(polygon)
            parts.append(
                _svg_polygon(
                    points_2d,
                    fill=color,
                    fill_opacity=max(0.06, opacity * 0.16),
                    stroke=color,
                    stroke_width=1.6,
                    stroke_opacity=0.88,
                )
            )
    parts.append("</g>")

    # Highlight anomalous centerline sections.
    detections_after = analysis["detections_after"]
    detections_before = analysis["detections_before"]
    self_segments = {
        int(value)
        for item in detections_after
        if item["kind"] == "self_intersection"
        for value in item["segment_indices"]
    }
    jump_segments = {
        int(value)
        for item in detections_after
        if item["kind"] == "width_jump"
        for value in (item["path_segment_before"], item["path_segment_after"])
    }
    before_self_segments = {
        int(value)
        for item in detections_before
        if item["kind"] == "self_intersection"
        for value in item["segment_indices"]
    }
    centerline = analysis["centerline_after"]
    parts.append('<g id="anomalous-sections">')
    for segment_index, segment in enumerate(centerline["segments"]):
        if not segment["samples"]:
            continue
        points_2d = project(np.asarray([row["position"] for row in segment["samples"]]))
        if segment_index in before_self_segments:
            parts.append(
                _svg_polyline(
                    points_2d,
                    fill="none",
                    stroke="#64748b",
                    stroke_width=4.0,
                    stroke_dasharray="8 6",
                    opacity=0.48,
                )
            )
        if segment_index in self_segments:
            parts.append(
                _svg_polyline(
                    points_2d,
                    fill="none",
                    stroke="#ef4444",
                    stroke_width=3.4,
                    opacity=0.90,
                    filter="url(#glow)",
                )
            )
        elif segment_index in jump_segments:
            parts.append(
                _svg_polyline(
                    points_2d,
                    fill="none",
                    stroke="#f59e0b",
                    stroke_width=3.0,
                    opacity=0.88,
                )
            )
    parts.append("</g>")

    # Anomaly markers.
    parts.append('<g id="anomaly-markers" font-family="monospace" font-size="11">')
    for item in detections_after:
        if item["kind"] == "self_intersection":
            point = project_one(item["intersection"])
            parts.append(
                f'<circle cx="{point[0]:.2f}" cy="{point[1]:.2f}" r="7.2" fill="#ef4444" opacity="0.28"/>'
                f'<circle cx="{point[0]:.2f}" cy="{point[1]:.2f}" r="3.2" fill="none" stroke="#ef4444" stroke-width="1.8"/>'
                f'<text x="{point[0] + 10:.2f}" y="{point[1] - 7:.2f}" fill="#fca5a5">SI '
                f'{html.escape(",".join(item["segment_ids"]))}</text>'
            )
        elif item["kind"] == "width_jump":
            point = project_one(item["position"])
            parts.append(
                f'<circle cx="{point[0]:.2f}" cy="{point[1]:.2f}" r="5.5" fill="#f59e0b" fill-opacity="0.32" stroke="#f59e0b"/>'
                f'<text x="{point[0] + 9:.2f}" y="{point[1] - 6:.2f}" fill="#fcd34d">WJ '
                f'{html.escape(item["path_segment_before_id"])}→{html.escape(item["path_segment_after_id"])} '
                f'{item["before_width"]:.3f}→{item["after_width"]:.3f}</text>'
            )
        elif item["kind"] == "coverage_gap":
            for segment_index in item["segment_indices"][:1]:
                if segment_index >= len(centerline["segments"]):
                    continue
                arc = 0.5 * (
                    float(item["arc_length_start"]) + float(item["arc_length_end"])
                )
                position = _find_centerline_position(centerline, arc)
                if position is None:
                    continue
                point = project_one([float(value) for value in position])
                parts.append(
                    f'<rect x="{point[0] - 5:.2f}" y="{point[1] - 5:.2f}" width="10" height="10" '
                    'fill="none" stroke="#a78bfa" stroke-width="1.5" stroke-dasharray="2 2"/>'
                    f'<text x="{point[0] + 9:.2f}" y="{point[1] + 14:.2f}" fill="#c4b5fd">GAP '
                    f'{html.escape(item["segment_ids"][0])}</text>'
                )
    parts.append("</g>")

    # Region deviation over-limit pins.
    report = analysis["region_report"]
    over_segments = set()
    for region in report["over_limit_regions"]:
        combined = report["regions"][region]["combined"]
        over_segments.update(int(v) for v in combined["over_limit_segment_indices"])
    if over_segments:
        parts.append('<g id="deviation-pins" font-family="monospace" font-size="10">')
        for segment_index in sorted(over_segments):
            if segment_index >= len(centerline["segments"]):
                continue
            segment = centerline["segments"][segment_index]
            if not segment["samples"]:
                continue
            middle = segment["samples"][len(segment["samples"]) // 2]
            point = project_one(middle["position"])
            region = segment["region"]
            parts.append(
                f'<line x1="{point[0]:.2f}" y1="{point[1]:.2f}" x2="{point[0]:.2f}" y2="{point[1] - 24:.2f}" '
                'stroke="#e879f9" stroke-width="1.5"/>'
                f'<circle cx="{point[0]:.2f}" cy="{point[1] - 24:.2f}" r="3.2" fill="#e879f9"/>'
                f'<text x="{point[0] + 6:.2f}" y="{point[1] - 20:.2f}" fill="#f0abfc">DEV '
                f'{html.escape(region)} {html.escape(segment["segment_id"])}</text>'
            )
        parts.append("</g>")

    # Region labels.
    parts.append('<g id="region-labels" font-family="monospace" font-size="12" font-weight="700">')
    for region in sample.regions:
        name = str(region["region"])
        lo, hi = region["x_range"]
        selector = np.asarray(sample.vertices_after[:, 0] >= lo) & np.asarray(
            sample.vertices_after[:, 0] < hi
        )
        if not np.any(selector):
            continue
        candidates = sample.vertices_after[selector]
        representative = np.array(
            [0.5 * (float(lo) + float(hi)), float(np.mean(candidates[:, 1])), float(np.max(candidates[:, 2]))]
        )
        point = project_one([float(v) for v in representative])
        parts.append(
            f'<text x="{point[0]:.2f}" y="{point[1] - 10:.2f}" fill="#94a3b8" text-anchor="middle">'
            f"{html.escape(name.upper())}</text>"
        )
    parts.append("</g>")

    # Legend.
    legend_x = 34
    legend_y = height - 54
    legend_items = [
        ("#8c9bad", "before deformation (dashed)"),
        ("#ef4444", "self-intersection / segment"),
        ("#f59e0b", "width jump"),
        ("#e879f9", "deviation over limit"),
        ("#a78bfa", "coverage gap"),
    ]
    for index, (color, label) in enumerate(legend_items):
        x = legend_x + index * 278
        parts.append(
            f'<line x1="{x}" y1="{legend_y}" x2="{x + 22}" y2="{legend_y}" stroke="{color}" stroke-width="4"/>'
        )
        parts.append(
            f'<text x="{x + 29}" y="{legend_y + 4}" fill="#b8c5d4" font-family="monospace" font-size="11">'
            f"{html.escape(label)}</text>"
        )
    parts.append(
        '<text x="34" y="86" fill="#5f7287" font-family="monospace" font-size="11">'
        "Orthographic 3D projection, layered stroke boundaries, fixed critical fixtures</text>"
    )
    parts.append("</svg>")
    return "".join(parts)


def write_diagnostic_view(
    out_dir: str | Path, sample: ValidatedSample, analysis: dict[str, Any]
) -> dict[str, str]:
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    svg = render_svg(sample, analysis)
    svg_path = target / "diagnostic.svg"
    svg_path.write_text(svg, encoding="utf-8")
    html_document = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Blade inspection diagnostic</title>
<style>
html,body{{margin:0;background:#08111d;color:#dce6f1;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}}
.toolbar{{display:flex;gap:10px;align-items:center;padding:12px 18px;background:#0d1928;border-bottom:1px solid #203044}}
button{{background:#17273a;color:#dce6f1;border:1px solid #365168;border-radius:6px;padding:7px 12px;cursor:pointer}}
button:hover{{background:#20364d}}
.stage{{width:100%;overflow:auto;padding:16px;box-sizing:border-box}}
svg{{max-width:100%;height:auto;display:block;margin:0 auto;box-shadow:0 12px 40px #0008}}
</style>
</head>
<body>
<div class="toolbar">
<strong>{html.escape(sample.data["sample_id"])}</strong>
<span>snapshot diagnostic / self-intersection, width jump, gap and region deviation</span>
<button id="download">Save SVG</button>
</div>
<div class="stage">{svg}</div>
<script>
document.getElementById('download').addEventListener('click', () => {{
  const svg = document.querySelector('svg').outerHTML;
  const blob = new Blob([svg], {{type:'image/svg+xml;charset=utf-8'}});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'blade-diagnostic.svg';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}});
</script>
</body>
</html>
"""
    html_path = target / "diagnostic_view.html"
    html_path.write_text(html_document, encoding="utf-8")
    metadata = {
        "svg": str(svg_path),
        "html": str(html_path),
        "view": "orthographic-3d",
        "highlight_colors": {
            "before_stroke": "#8c9bad dashed",
            "self_intersection": "#ef4444",
            "width_jump": "#f59e0b",
            "coverage_gap": "#a78bfa",
            "deviation_over_limit": "#e879f9",
        },
    }
    write_json(target / "diagnostic_view.json", metadata)
    return {"svg": str(svg_path), "html": str(html_path)}
