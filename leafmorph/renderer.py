"""Deterministic, morphology-constrained organ line-art generation."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image, ImageDraw

from .util import (
    acute_angle_between_deg,
    digest_json,
    euclidean,
    polyline_length,
    resample_polyline,
    rounded_points,
    roubnd,
    unit_vector,
)

RENDERER_SCHEMA_VERSION = "morphology-renderer-1.0"
RENDERER_SEED = 20261204


def _shape_parameters(term_code: str | None, organ_id: str) -> tuple[float, float, bool]:
    code = term_code or ""
    if code == "LEAF_OVATE":
        return 0.90, 0.22, False
    if code == "LEAF_ELLIPTIC":
        return 1.00, 0.00, False
    if code in ("LEAF_LANCEOLATE", "LEAF_OBLANCEOLATE"):
        return 1.10, -0.05, False
    if code == "PETAL_OBOVATE":
        return 0.92, -0.22, False
    if code == "PETAL_OBLANCEOLATE":
        return 1.08, -0.08, False
    if code == "PETAL_SPATULATE":
        return 1.18, -0.18, False
    if code == "SEPAL_TRIANGULAR":
        return 0.90, 0.00, True
    if organ_id == "leaf":
        return 1.00, 0.00, False
    return 0.95, 0.00, False


def _half_width_profile(term_code: str | None, organ_id: str, samples: int) -> tuple[list[float], bool]:
    exponent, skew, triangular = _shape_parameters(term_code, organ_id)
    values: list[float] = []
    for index in range(samples):
        u = index / max(1, samples - 1)
        if triangular:
            value = u**exponent
        else:
            value = (math.sin(math.pi * u) ** exponent) * (1.0 + skew * (u - 0.5))
            value = max(0.0, value)
        values.append(value)
    peak = max(values) if values else 1.0
    if peak <= 0.0:
        peak = 1.0
    return [value / peak for value in values], triangular


def _shape_polygon(
    center_x: float,
    top_y: float,
    bottom_y: float,
    width_px: float,
    term_code: str | None,
    organ_id: str,
) -> list[list[float]]:
    side_samples = 49
    profile, _ = _half_width_profile(term_code, organ_id, side_samples)
    right: list[list[float]] = []
    left: list[list[float]] = []
    for index, value in enumerate(profile):
        u = index / (side_samples - 1)
        y = top_y + (bottom_y - top_y) * u
        half_width = width_px * 0.5 * value
        right.append([center_x + half_width, y])
        left.append([center_x - half_width, y])
    polygon = right + list(reversed(left[1:-1])) + [right[0]]
    return polygon


def _point_inside_polygon(point: Sequence[float], polygon: Sequence[Sequence[float]]) -> bool:
    x, y = float(point[0]), float(point[1])
    inside = False
    j = len(polygon) - 1
    for i in range(len(polygon)):
        xi, yi = float(polygon[i][0]), float(polygon[i][1])
        xj, yj = float(polygon[j][0]), float(polygon[j][1])
        intersects = ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def _clip_polyline(
    path: Sequence[Sequence[float]], polygon: Sequence[Sequence[float]]
) -> list[list[float]]:
    output: list[list[float]] = []
    for point in path:
        rounded = [float(point[0]), float(point[1])]
        if _point_inside_polygon(rounded, polygon):
            output.append(rounded)
        elif output:
            break
        else:
            output.append(rounded)
    if len(output) >= 2:
        return output
    return [[float(point[0]), float(point[1])] for point in path[:2]]


def _chaikin(points: Sequence[Sequence[float]], iterations: int = 2) -> list[list[float]]:
    current = [[float(point[0]), float(point[1])] for point in points]
    if len(current) < 3:
        return current
    for _ in range(iterations):
        output: list[list[float]] = [current[0]]
        for index in range(len(current) - 1):
            p0 = current[index]
            p1 = current[index + 1]
            q = [0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1]]
            r = [0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1]]
            output.append(q)
            output.append(r)
        output.append(current[-1])
        current = output
    return current


def _initial_tangent(path: Sequence[Sequence[float]]) -> np.ndarray:
    cumulative = [0.0]
    for index in range(1, len(path)):
        cumulative.append(cumulative[-1] + euclidean(path[index - 1], path[index]))
    if cumulative[-1] <= 1e-9:
        return np.array([0.0, 1.0])
    start = 0
    for index, distance in enumerate(cumulative):
        if distance >= min(8.0, cumulative[-1] * 0.2):
            start = index
            break
    end = len(path) - 1
    target = min(cumulative[-1], cumulative[start] + 16.0)
    for index in range(start, len(path)):
        if cumulative[index] >= target:
            end = index
            break
    return unit_vector(
        np.asarray(path[end], dtype=float) - np.asarray(path[start], dtype=float)
    )


def _main_tangent_at(path: Sequence[Sequence[float]], point: Sequence[float]) -> np.ndarray:
    index = min(
        range(len(path)),
        key=lambda candidate: euclidean(path[candidate], point),
    )
    low = max(0, index - 8)
    high = min(len(path) - 1, index + 8)
    return unit_vector(
        np.asarray(path[high], dtype=float) - np.asarray(path[low], dtype=float)
    )


def _generation_trace(
    streams: Sequence[Sequence[Sequence[float]]],
    steps: int,
    is_contour: Sequence[bool],
) -> list[dict[str, int]]:
    trace: list[dict[str, int]] = []
    point_counts = [len(stream) for stream in streams]
    for step in range(steps):
        added_vein = 0
        added_contour = 0
        for count, contour in zip(point_counts, is_contour):
            start = int(math.floor(step * count / steps))
            end = int(math.floor((step + 1) * count / steps))
            amount = max(0, end - start)
            if contour:
                added_contour += amount
            else:
                added_vein += amount
        trace.append(
            {
                "step": step + 1,
                "added_vein_points": added_vein,
                "added_contour_points": added_contour,
            }
        )
    return trace


def _render_organ_image(
    organ_object: dict[str, Any],
    generation_config: dict[str, Any],
) -> Image.Image:
    width = int(generation_config["canvas_width"])
    height = int(generation_config["canvas_height"])
    supersample = 2
    image = Image.new("L", (width * supersample, height * supersample), 255)
    draw = ImageDraw.Draw(image)
    contour_pen = max(1, int(generation_config["line_width"])) * supersample
    vein_pen = max(1, int(generation_config["line_width"]) - 1) * supersample

    def draw_path(path: Sequence[Sequence[float]], pen: int, gray: int) -> None:
        scaled = [
            (float(point[0]) * supersample, float(point[1]) * supersample)
            for point in path
        ]
        if len(scaled) >= 2:
            draw.line(scaled, fill=gray, width=pen, joint="curve")

    draw_path(organ_object["contour_polyline"], contour_pen, 12)
    if organ_object.get("main_vein_polyline"):
        draw_path(organ_object["main_vein_polyline"], vein_pen, 34)
    for branch in organ_object.get("branch_polylines", []):
        draw_path(branch, vein_pen, 48)
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    return image


def render_lineart(
    species: dict[str, Any],
    structure: dict[str, Any],
    alignment: dict[str, Any],
    measurements: dict[str, Any],
    image_config: dict[str, Any],
    generation_config: dict[str, Any],
    output_dir: str | Path,
) -> dict[str, Any]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    measurement_lookup = {
        str(record["organ_id"]): record for record in measurements["organs"]
    }
    canvas_width = int(generation_config["canvas_width"])
    canvas_height = int(generation_config["canvas_height"])
    padding = int(generation_config["padding"])
    steps = int(generation_config["steps"])
    step_length = float(generation_config["step_length"])
    source_height = float(image_config["height"])
    source_main = structure["main_vein"]["points"]
    source_main_length = polyline_length(source_main)
    source_main_start = source_main[0]
    main_relative_from_scan = (
        source_main_length / source_height if source_height > 0.0 else 0.9
    )

    organs_object: list[dict[str, Any]] = []
    rendered_images: list[Image.Image] = []
    for organ_index, organ_id in enumerate(species["organs"]):
        measurement = measurement_lookup.get(str(organ_id))
        if measurement is None:
            raise ValueError(f"missing measurements for organ {organ_id}")
        constraint = alignment["organs"][str(organ_id)]
        length_mm = float(measurement["length_mm"])
        width_mm = float(measurement["width_mm"])
        measured_ratio = length_mm / width_mm
        available_width = canvas_width - 2 * padding
        available_height = canvas_height - 2 * padding
        target_length_px = min(
            available_height,
            available_width * measured_ratio,
        )
        target_width_px = target_length_px / measured_ratio
        center_x = canvas_width / 2.0
        center_y = canvas_height / 2.0
        top_y = center_y - target_length_px / 2.0
        bottom_y = center_y + target_length_px / 2.0
        term_code = constraint.get("primary_shape_term")
        polygon = _shape_polygon(
            center_x,
            top_y,
            bottom_y,
            target_width_px,
            str(term_code) if term_code else None,
            str(organ_id),
        )

        primary_venation = constraint.get("primary_venation_term")
        branch_polylines: list[list[list[float]]] = []
        branch_angles: list[float] = []
        main_polyline: list[list[float]] = []
        if str(organ_id) == "leaf" and source_main:
            target_main_length = target_length_px * min(1.0, main_relative_from_scan)
            uniform_scale = (
                target_main_length / source_main_length
                if source_main_length > 0.0
                else 1.0
            )
            target_main_start_y = center_y - target_main_length / 2.0

            def transform(point: Sequence[float]) -> list[float]:
                return [
                    center_x
                    + (float(point[0]) - float(source_main_start[0])) * uniform_scale,
                    target_main_start_y + (float(point[1]) - float(source_main_start[1])) * uniform_scale,
                ]

            raw_main = [transform(point) for point in source_main]
            main_polyline, _ = resample_polyline(
                _chaikin(raw_main, iterations=2), spacing=max(2.0, step_length)
            )
            for branch in structure.get("accepted_branches", []):
                transformed = [transform(point) for point in branch["polyline"]]
                transformed = _clip_polyline(transformed, polygon)
                if len(transformed) < 2:
                    continue
                smoothed, _ = resample_polyline(
                    _chaikin(transformed, iterations=2),
                    spacing=max(2.0, step_length / 2.0),
                )
                if len(smoothed) < 2:
                    continue
                angle = roubnd(
                    acute_angle_between_deg(
                        _main_tangent_at(main_polyline, smoothed[0]),
                        _initial_tangent(smoothed),
                    )
                )
                branch_polylines.append(smoothed)
                branch_angles.append(angle)
        else:
            midrib_relative = 0.84
            midrib_length = target_length_px * midrib_relative
            top = center_y - midrib_length / 2.0
            bottom = center_y + midrib_length / 2.0
            wiggle = (target_width_px * 0.015) * (1.0 if organ_index % 2 == 0 else -1.0)
            raw_midrib = [
                [center_x, top],
                [center_x + wiggle, center_y],
                [center_x, bottom],
            ]
            main_polyline, _ = resample_polyline(
                _chaikin(raw_midrib, iterations=1), spacing=max(2.0, step_length)
            )

        contour_smoothed, _ = resample_polyline(
            _chaikin(polygon, iterations=2),
            spacing=max(2.0, step_length / 2.0),
        )
        streams = [contour_smoothed, main_polyline] + branch_polylines
        contours = [True, False] + [False] * len(branch_polylines)
        trace = _generation_trace(streams, steps, contours)
        main_relative_length = (
            polyline_length(main_polyline) / target_length_px
            if target_length_px > 0.0
            else 0.0
        )
        organ_object = {
            "organ_id": str(organ_id),
            "organ_label": str(measurement["label"]),
            "primary_shape_term": str(term_code) if term_code else None,
            "primary_venation_term": (
                str(primary_venation) if primary_venation else None
            ),
            "actual_length_mm": roubnd(length_mm),
            "actual_width_mm": roubnd(width_mm),
            "actual_ratio": roubnd(measured_ratio),
            "target_pixel": {
                "length": roubnd(target_length_px),
                "width": roubnd(target_width_px),
                "ratio": roubnd(target_length_px / target_width_px),
                "canvas_width": canvas_width,
                "canvas_height": canvas_height,
            },
            "main_relative_length": roubnd(main_relative_length),
            "branch_angles_deg": branch_angles,
            "branch_polylines": [
                rounded_points(branch_path) for branch_path in branch_polylines
            ],
            "contour_polyline": rounded_points(contour_smoothed),
            "main_vein_polyline": rounded_points(main_polyline),
            "generation_steps": trace,
        }
        geometry_payload = {
            "organ_id": organ_id,
            "contour_polyline": organ_object["contour_polyline"],
            "main_vein_polyline": organ_object["main_vein_polyline"],
            "branch_polylines": organ_object["branch_polylines"],
            "generation_steps": trace,
        }
        organ_object["generation_digest"] = digest_json(geometry_payload)
        organs_object.append(organ_object)
        image = _render_organ_image(organ_object, generation_config)
        image.save(output_path / f"lineart_{organ_id}.png", format="PNG", optimize=False)
        rendered_images.append(image)

    if rendered_images:
        panel_width = 380
        panel_height = 380
        separator = 14
        plate = Image.new(
            "L",
            (len(rendered_images) * panel_width + (len(rendered_images) - 1) * separator, panel_height),
            242,
        )
        for index, image in enumerate(rendered_images):
            panel = image.resize((panel_width, panel_height), Image.Resampling.LANCZOS)
            plate.paste(panel, (index * (panel_width + separator), 0))
        plate.save(output_path / "lineart_plate.png", format="PNG", optimize=False)

    document = {
        "schema_version": RENDERER_SCHEMA_VERSION,
        "seed": int(RENDERER_SEED),
        "generation_parameters": {
            "steps": steps,
            "step_length": roubnd(step_length),
            "canvas_width": canvas_width,
            "canvas_height": canvas_height,
            "padding": padding,
            "line_width": int(generation_config["line_width"]),
        },
        "organs": organs_object,
    }
    document["pointwise_digest"] = digest_json(
        [
            {
                "organ_id": organ["organ_id"],
                "contour_polyline": organ["contour_polyline"],
                "main_vein_polyline": organ["main_vein_polyline"],
                "branch_polylines": organ["branch_polylines"],
            }
            for organ in organs_object
        ]
    )
    return document
