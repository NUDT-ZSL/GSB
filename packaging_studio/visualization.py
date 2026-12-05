from __future__ import annotations

import math
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .generator import load_font
from .diagnostics import ISSUE_COLORS


PROTECTION_FILL = (255, 213, 79, 62)
PROTECTION_OUTLINE = (255, 179, 0, 255)
PANEL_OUTLINE = (225, 245, 255, 230)
FOLD_COLOR = (255, 64, 200, 255)
SEAM_VERTICAL_COLOR = (0, 229, 255, 210)
SEAM_HORIZONTAL_COLOR = (255, 193, 7, 210)
SEAM_SELECTED_COLOR = (0, 230, 118, 255)


def _draw_polyline(draw: ImageDraw.ImageDraw, points: list[list[float]], fill: tuple,
                   width: int = 2) -> None:
    if len(points) >= 2:
        draw.line([(float(x), float(y)) for x, y in points], fill=fill, width=width, joint="curve")


def render_unfolded_overlay(result: Any, draw_issues: bool = True) -> Image.Image:
    spec = result.spec
    geometry = result.geometry
    image = Image.fromarray(np.asarray(spec["_pattern"]), mode="RGB").convert("RGBA")
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    crossing_zones = {
        issue.get("zone_id")
        for issue in result.diagnostics.get("issues", [])
        if issue.get("category") == "protection_crossing"
    }
    for zone in spec.get("protection_zones", []):
        polygon = [(float(x), float(y)) for x, y in zone["polygon"]]
        draw.polygon(polygon, fill=PROTECTION_FILL)
        outline = (229, 57, 53, 255) if str(zone["id"]) in crossing_zones else PROTECTION_OUTLINE
        _draw_polyline(draw, zone["polygon"] + [zone["polygon"][0]], outline, 3)

    for panel in spec["panels"]:
        _draw_polyline(draw, panel["polygon"] + [panel["polygon"][0]], PANEL_OUTLINE, 2)

    for fold in spec.get("fold_lines", []):
        _draw_polyline(draw, fold["points"], FOLD_COLOR, 4)
        for point in fold["points"]:
            x, y = float(point[0]), float(point[1])
            draw.ellipse([x - 5, y - 5, x + 5, y + 5], fill=FOLD_COLOR, outline=(255, 255, 255, 255), width=2)

    seams = result.seams["seams_by_panel"]
    for pid, record in seams.items():
        vertical = record["vertical"]
        horizontal = record["horizontal"]
        if vertical["status"] == "ok":
            _draw_polyline(draw, vertical["path"], SEAM_VERTICAL_COLOR, 1)
        if horizontal["status"] == "ok":
            _draw_polyline(draw, horizontal["path"], SEAM_HORIZONTAL_COLOR, 1)
        selected = record["selected"]
        if selected["status"] == "ok":
            _draw_polyline(draw, selected["path"], SEAM_SELECTED_COLOR, 3)

    if draw_issues:
        font = load_font(16)
        for issue in result.diagnostics.get("issues", []):
            xy = issue.get("source_xy")
            if not xy:
                continue
            x, y = float(xy[0]), float(xy[1])
            color = ISSUE_COLORS.get(issue.get("category"), "#ffffff")
            rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
            radius = 9 if issue.get("severity") == "error" else 7
            draw.ellipse([x - radius, y - radius, x + radius, y + radius],
                         fill=rgb, outline=(255, 255, 255, 255), width=2)
            label = issue["id"].split("-")[-1]
            draw.text((x + 10, y - 10), label, font=font,
                       fill=(255, 255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 255))

    return Image.alpha_composite(image, overlay).convert("RGB")


def annotate_panel_map(panel_map: dict[str, Any], diagnostics: dict[str, Any] | None = None) -> Image.Image:
    image = Image.fromarray(np.asarray(panel_map["pattern"]), mode="RGB").convert("RGBA")
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for center in panel_map.get("protection_centers", []):
        expected = center["analytic_target_center"]
        measured = center["resampled_protection_center"]
        ex, ey = float(expected[0]), float(expected[1])
        draw.ellipse([ex - 7, ey - 7, ex + 7, ey + 7], outline=(0, 230, 118, 255), width=3)
        if measured and measured[0] is not None:
            mx, my = float(measured[0]), float(measured[1])
            draw.line([(ex, ey), (mx, my)], fill=(142, 36, 170, 255), width=3)
            draw.ellipse([mx - 5, my - 5, mx + 5, my + 5], fill=(142, 36, 170, 255))
        status_color = (0, 230, 118, 255) if center["within_tolerance"] else (229, 57, 53, 255)
        font = load_font(14)
        status_text = f"{center['zone_id']} d={center['center_displacement_norm_px']:.2f}px"
        bbox = draw.textbbox((0, 0), status_text, font=font)
        badge_width = bbox[2] - bbox[0] + 14
        badge_height = bbox[3] - bbox[1] + 10
        draw.rectangle([0, 0, badge_width, badge_height], fill=(15, 23, 42, 210))
        draw.text((7, 4), status_text, font=font, fill=status_color)

    if diagnostics:
        for issue in diagnostics.get("issues", []):
            target_xy = issue.get("target_xy", {}).get(panel_map["panel_id"])
            if not target_xy:
                continue
            x, y = float(target_xy[0]), float(target_xy[1])
            color = ISSUE_COLORS.get(issue.get("category"), "#ffffff")
            rgb = tuple(int(color[i:i + 2], 16) for i in (1, 3, 5)) + (255,)
            draw.ellipse([x - 9, y - 9, x + 9, y + 9], outline=rgb, width=4)
    return Image.alpha_composite(image, overlay).convert("RGB")


def render_mapping_sheet(result: Any, thumb_max: int = 300) -> Image.Image:
    annotated = []
    for pid, panel_map in result.panel_maps.items():
        image = annotate_panel_map(panel_map, result.diagnostics)
        scale = min(1.0, thumb_max / max(image.width, image.height))
        if scale < 1.0:
            image = image.resize((max(1, int(image.width * scale)),
                                  max(1, int(image.height * scale))), Image.Resampling.LANCZOS)
        annotated.append((pid, image))
    columns = min(3, max(1, len(annotated)))
    cell_width = max(image.width for _, image in annotated) + 24
    cell_height = max(image.height for _, image in annotated) + 54
    rows = math.ceil(len(annotated) / columns)
    sheet = Image.new("RGB", (columns * cell_width, rows * cell_height), (245, 247, 250))
    draw = ImageDraw.Draw(sheet)
    font = load_font(18)
    for index, (pid, image) in enumerate(annotated):
        row, col = divmod(index, columns)
        x = col * cell_width + 12
        y = row * cell_height + 34
        panel_map = result.panel_maps[pid]
        draw.text((x, row * cell_height + 8),
                  f"{pid}  {panel_map['target_width']}x{panel_map['target_height']}",
                  font=font, fill=(15, 23, 42))
        sheet.paste(image, (x, y))
        draw.rectangle([x - 1, y - 1, x + image.width, y + image.height],
                        outline=(148, 163, 184), width=1)
    return sheet


def render_phase_profile_image(phase_result: dict[str, Any], width: int = 720,
                               height: int = 220) -> Image.Image:
    profiles = phase_result["profiles"]
    u = np.asarray(profiles["u"], dtype=float)
    a = np.asarray(profiles["profile_a"], dtype=float)
    b = np.asarray(profiles["profile_b"], dtype=float)
    aligned = np.asarray(profiles["aligned_profile_b"], dtype=float)
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    all_values = np.concatenate([a, b, aligned])
    low, high = float(np.min(all_values)), float(np.max(all_values))
    if high <= low:
        high = low + 1.0

    def xy(index: int, value: float) -> tuple[float, float]:
        x = 36 + (u[index] - u[0]) / max(1e-9, u[-1] - u[0]) * (width - 52)
        y = height - 28 - (value - low) / (high - low) * (height - 56)
        return x, y

    for series, color in ((a, (37, 99, 235)), (b, (245, 158, 11)), (aligned, (16, 185, 129))):
        points = [xy(i, float(value)) for i, value in enumerate(series)]
        draw.line(points, fill=color, width=2)
    for region in phase_result.get("excess_regions", []):
        u0, u1 = region["u_range_px"]
        x0 = 36 + (u0 - u[0]) / max(1e-9, u[-1] - u[0]) * (width - 52)
        x1 = 36 + (u1 - u[0]) / max(1e-9, u[-1] - u[0]) * (width - 52)
        draw.rectangle([x0, 24, x1, height - 28], outline=(251, 140, 0), width=2)
    font = load_font(14)
    draw.text((8, 6), f"{phase_result['fold_id']} phase shift={phase_result['global_shift_px']}px",
              font=font, fill=(15, 23, 42))
    draw.text((width - 190, 6), "A blue / B orange / aligned green", font=font, fill=(71, 85, 105))
    return image
