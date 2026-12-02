from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .io_utils import ensure_dir


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    )
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_diagnostic(
    path: Path,
    denoised_mask: np.ndarray,
    skeleton: np.ndarray,
    connections: dict[str, Any],
    breaks: list[dict[str, Any]],
    false_connections: list[dict[str, Any]],
    se_scale: int,
    scale: int = 2,
) -> None:
    height, width = denoised_mask.shape
    base = np.full((height, width, 3), 250, dtype=np.uint8)
    base[denoised_mask] = np.array([196, 226, 211], dtype=np.uint8)

    # Truth outlines are kept faint so denoised mask retention can be audited.
    truth_layer = Image.fromarray(base, mode="RGB")
    truth_draw = ImageDraw.Draw(truth_layer, "RGBA")
    for throat in connections["throats"]:
        points = [tuple(point) for point in throat["centerline_px"]]
        truth_draw.line(points, fill=(32, 135, 86, 90), width=1, joint="curve")
    for pore in connections["pores"]:
        cx, cy = pore["center_px"]
        radius = pore["radius_px"]
        truth_draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            outline=(41, 101, 194, 80),
            width=1,
        )
    for gap in connections.get("injection_gaps", []):
        cx, cy = gap["center"]
        radius = max(6, int(gap["length_px"] / 2))
        truth_draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            outline=(230, 157, 28, 160),
            width=1,
        )

    skeleton_rgb = np.array(truth_layer)
    skeleton_rgb[skeleton] = np.array([20, 44, 96], dtype=np.uint8)
    for branchpoint in _branchpoints(skeleton):
        x, y = branchpoint["x"], branchpoint["y"]
        skeleton_rgb[
            max(0, y - 1) : min(height, y + 2),
            max(0, x - 1) : min(width, x + 2),
        ] = np.array([235, 159, 36], dtype=np.uint8)

    content = np.repeat(np.repeat(skeleton_rgb, scale, axis=0), scale, axis=1)
    legend_band = 105 * scale
    canvas = np.full(
        (content.shape[0] + legend_band, content.shape[1], 3),
        255,
        dtype=np.uint8,
    )
    canvas[: content.shape[0]] = content
    large = Image.fromarray(canvas)
    draw = ImageDraw.Draw(large, "RGBA")
    small_font = _font(13 * scale)
    body_font = _font(12 * scale)
    title_font = _font(16 * scale)

    for pore in connections["pores"]:
        x, y = pore["center_px"]
        draw.text(
            (int(x * scale) + 4, int(y * scale) - 5),
            pore["pore_id"],
            fill=(30, 58, 118, 255),
            font=small_font,
        )
    for throat in connections["throats"]:
        points = throat["centerline_px"]
        mid_a = points[len(points) // 2 - 1]
        mid_b = points[len(points) // 2]
        x = (mid_a[0] + mid_b[0]) / 2
        y = (mid_a[1] + mid_b[1]) / 2
        draw.text(
            (int(x * scale) + 5, int(y * scale) - 10),
            throat["throat_id"],
            fill=(22, 110, 72, 255),
            font=small_font,
        )

    for event in breaks:
        if not event.get("location_xy"):
            continue
        x, y = event["location_xy"]
        radius = 10 * scale
        cx, cy = int(x * scale), int(y * scale)
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            outline=(224, 48, 43, 255),
            width=2 * scale,
        )
        draw.line(
            (cx - radius + 3, cy - radius + 3, cx + radius - 3, cy + radius - 3),
            fill=(224, 48, 43, 255),
            width=1 * scale,
        )
        draw.line(
            (cx + radius - 3, cy - radius + 3, cx - radius + 3, cy + radius - 3),
            fill=(224, 48, 43, 255),
            width=1 * scale,
        )
        draw.text(
            (cx + radius + 3, cy - 8 * scale),
            f"{event['event_id']} BREAK",
            fill=(185, 30, 28, 255),
            font=body_font,
        )

    for event in false_connections:
        x, y = event["location_xy"]
        radius = 9 * scale
        cx, cy = int(x * scale), int(y * scale)
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            outline=(198, 34, 151, 255),
            width=2 * scale,
        )
        draw.line(
            (cx - radius, cy, cx + radius, cy),
            fill=(198, 34, 151, 255),
            width=1 * scale,
        )
        draw.line(
            (cx, cy - radius, cx, cy + radius),
            fill=(198, 34, 151, 255),
            width=1 * scale,
        )
        draw.text(
            (cx + radius + 3, cy - 8 * scale),
            f"{event['event_id']} FALSE LINK",
            fill=(174, 20, 132, 255),
            font=body_font,
        )

    legend_left = 8 * scale
    legend_top = height * scale + 4 * scale
    legend_width = 259 * scale
    legend_height = 98 * scale
    draw.rectangle(
        (legend_left, legend_top, legend_left + legend_width, legend_top + legend_height),
        fill=(255, 255, 255, 238),
        outline=(90, 100, 112, 255),
        width=1 * scale,
    )
    draw.text(
        (legend_left + 8 * scale, legend_top + 5 * scale),
        f"{connections['sample_id']}  SE={se_scale}x{se_scale}",
        fill=(22, 33, 45, 255),
        font=title_font,
    )
    lines = [
        ((196, 226, 211), "denoised mask"),
        ((20, 44, 96), "unit-width skeleton"),
        ((235, 159, 36), "branch point"),
        ((224, 48, 43), "break location"),
        ((198, 34, 151), "false connection"),
    ]
    for index, (color, label) in enumerate(lines):
        top = legend_top + (27 + index * 13) * scale
        draw.rectangle(
            (
                legend_left + 9 * scale,
                top,
                legend_left + 22 * scale,
                top + 8 * scale,
            ),
            fill=(*color, 255),
            outline=(100, 110, 120, 255),
        )
        draw.text(
            (legend_left + 29 * scale, top - 2 * scale),
            label,
            fill=(34, 42, 52, 255),
            font=body_font,
        )

    ensure_dir(path.parent)
    large.save(path)


def _branchpoints(skeleton: np.ndarray) -> list[dict[str, int]]:
    from .masks import degree_at

    points = []
    for y, x in np.argwhere(skeleton):
        degree = degree_at(skeleton, int(y), int(x))
        if degree >= 3:
            points.append({"x": int(x), "y": int(y), "degree": degree})
    return points
