"""Fixed-frame sample sheet layout and SVG contour-stroke rendering."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from . import geometry as geo
from .draft import Draft
from .io_utils import write_json
from .synth import SynthesizedGlyph

DEFAULT_CANVAS = {
    "width_pt": 760.0,
    "height_pt": 340.0,
    "margin_pt": 36.0,
    "baseline_from_top_pt": 250.0,
}

COLOR_ORIGINAL = "#262b33"
COLOR_REDRAWN = "#c0392b"
COLOR_REFERENCE = "#3d4654"
COLOR_BBOX = "#9aa4b2"


def _canvas_transform(points_design: np.ndarray, origin_x: float, baseline_y_top: float) -> np.ndarray:
    """Design coords (x-right, y-up, baseline y=0) -> canvas (x-right, y-down)."""
    pts = np.asarray(points_design, dtype=float)
    out = np.empty_like(pts)
    out[:, 0] = origin_x + pts[:, 0]
    out[:, 1] = baseline_y_top - pts[:, 1]
    return out


def _polygon_points_attr(points_canvas: np.ndarray, *, precision: int = 2) -> str:
    return " ".join(f"{float(x):.{precision}f},{float(y):.{precision}f}" for x, y in points_canvas)


def build_sample_sheet(
    draft: Draft,
    edited_synth: SynthesizedGlyph,
    reference_chars: list[str],
    out_dir: str | Path,
    *,
    canvas_config: dict[str, Any] | None = None,
    edited_command_id: str | None = None,
) -> dict[str, Any]:
    """Lay the edited glyph and reference glyphs into the fixed canvas.

    Placement starts from the kerning-table advances and pair kernings; a
    final collision enforcement pass guarantees that any two *actual contour*
    bounding boxes are disjoint (with the table's character gap).
    """
    canvas = dict(DEFAULT_CANVAS)
    if canvas_config:
        canvas.update({k: float(v) for k, v in canvas_config.items() if k in DEFAULT_CANVAS or k in ("width_pt", "height_pt", "margin_pt", "baseline_from_top_pt")})
    width = float(canvas["width_pt"])
    height = float(canvas["height_pt"])
    margin = float(canvas["margin_pt"])
    baseline_top = float(canvas["baseline_from_top_pt"])
    char_gap = draft.kerning.char_safe_gap_pt

    # Build the ordered item list: edited glyph first, then reference glyphs.
    items: list[dict[str, Any]] = []
    items.append(
        {
            "char": edited_synth.char,
            "role": "edited",
            "command_id": edited_command_id,
            "synth": edited_synth,
            "draft_glyph": draft.glyph(edited_synth.char),
        }
    )
    for ch in reference_chars:
        glyph = draft.glyph(ch)
        if glyph is None:
            continue
        items.append({"char": ch, "role": "reference", "command_id": None, "synth": None, "draft_glyph": glyph})

    placements: list[dict[str, Any]] = []
    stroke_data: list[dict[str, Any]] = []
    svg_parts: list[str] = []

    pen_x = margin
    previous_char: str | None = None
    placed_world_boxes: list[tuple[str, tuple[float, float, float, float]]] = []

    for item in items:
        char = item["char"]
        glyph = item["draft_glyph"]
        advance = draft.kerning.advance_for(char, glyph.advance_pt)
        kern = draft.kerning.pair_kern(previous_char or "", char) if previous_char else 0.0
        kerning_pen_x = pen_x + kern

        # Actual design-space bbox over all contours of this item.
        if item["role"] == "edited":
            all_design = np.vstack([np.asarray(c.points, dtype=float) for c in edited_synth.contours])
        else:
            all_design = np.vstack([c.points for c in glyph.contours])
        local_bbox = geo.bbox_of(all_design)

        placement_x = kerning_pen_x
        shift_reasons: list[str] = []
        for other_char, other_box in placed_world_boxes:
            candidate_box = (
                placement_x + local_bbox[0],
                local_bbox[1],
                placement_x + local_bbox[2],
                local_bbox[3],
            )
            if geo.bbox_intersects(candidate_box, other_box, gap=char_gap):
                required_x = other_box[2] + char_gap - local_bbox[0]
                if required_x > placement_x:
                    placement_x = required_x
                    shift_reasons.append(f"separate from {other_char}")

        world_bbox = (
            placement_x + local_bbox[0],
            local_bbox[1],
            placement_x + local_bbox[2],
            local_bbox[3],
        )
        placed_world_boxes.append((char, world_bbox))

        placement_record = {
            "char": char,
            "role": item["role"],
            "command_id": item["command_id"],
            "kerning_pen_x_pt": round(kerning_pen_x, 4),
            "final_origin_x_pt": round(placement_x, 4),
            "placement_shift_pt": round(placement_x - kerning_pen_x, 4),
            "adjusted_for_bbox_disjoint": bool(placement_x != kerning_pen_x),
            "shift_reasons": shift_reasons,
            "advance_pt": round(advance, 4),
            "pair_kerning_pt": round(kern, 4),
            "baseline_canvas_y_pt": round(baseline_top, 4),
            "actual_world_bbox_pt": [round(v, 4) for v in world_bbox],
            "actual_canvas_bbox_pt": [
                round(world_bbox[0], 4),
                round(baseline_top - world_bbox[3], 4),
                round(world_bbox[2], 4),
                round(baseline_top - world_bbox[1], 4),
            ],
        }
        placements.append(placement_record)

        # --- contour stroke data in canvas coordinates ---
        if item["role"] == "edited":
            contours = edited_synth.contours
            for sc in contours:
                pts_design = np.asarray(sc.points, dtype=float)
                pts_canvas = _canvas_transform(pts_design, placement_x, baseline_top)
                is_redrawn = sc.regenerated
                stroke_data.append(
                    {
                        "char": char,
                        "role": "edited",
                        "command_id": item["command_id"],
                        "contour_id": sc.contour_id,
                        "stroke_id": sc.stroke_id,
                        "regenerated": is_redrawn,
                        "point_sources": sc.point_sources,
                        "canvas_points": [[round(float(x), 2), round(float(y), 2)] for x, y in pts_canvas],
                        "design_points": [[round(float(x), 4), round(float(y), 4)] for x, y in pts_design],
                        "render": {
                            "fill": COLOR_REDRAWN if is_redrawn else COLOR_ORIGINAL,
                            "stroke": "#7b241c" if is_redrawn else "#111418",
                            "stroke_width_pt": 0.8 if is_redrawn else 0.6,
                        },
                    }
                )
        else:
            for contour in glyph.contours:
                pts_canvas = _canvas_transform(contour.points, placement_x, baseline_top)
                stroke_data.append(
                    {
                        "char": char,
                        "role": "reference",
                        "command_id": None,
                        "contour_id": contour.contour_id,
                        "stroke_id": _stroke_id_for_contour(glyph, contour.index),
                        "regenerated": False,
                        "point_sources": ["original"] * len(contour.points),
                        "canvas_points": [[round(float(x), 2), round(float(y), 2)] for x, y in pts_canvas],
                        "design_points": [[round(float(x), 4), round(float(y), 4)] for x, y in contour.points],
                        "render": {"fill": COLOR_REFERENCE, "stroke": "#222831", "stroke_width_pt": 0.6},
                    }
                )

        pen_x = placement_x + advance
        previous_char = char

    # --- pairwise non-intersection verification on actual bboxes ---
    intersections: list[dict[str, Any]] = []
    gaps: list[dict[str, Any]] = []
    for i in range(len(placed_world_boxes)):
        for j in range(i + 1, len(placed_world_boxes)):
            ca, ba = placed_world_boxes[i]
            cb, bb = placed_world_boxes[j]
            gap_x = max(ba[0] - bb[2], bb[0] - ba[2])
            gap_y = max(ba[1] - bb[3], bb[1] - ba[3])
            # Positive gap in at least one axis means rectangles disjoint.
            disjoint = gap_x > 0 or gap_y > 0
            intersections.append(
                {
                    "char_pair": [ca, cb],
                    "bbox_disjoint": bool(disjoint),
                    "gap_x_pt": round(gap_x, 4),
                    "gap_y_pt": round(gap_y, 4),
                }
            )
            gaps.append({"pair": [ca, cb], "min_axis_gap_pt": round(max(gap_x, gap_y), 4)})

    layout = {
        "schema": "sample-layout/v1",
        "canvas_pt": {"width": width, "height": height, "margin_pt": margin, "baseline_from_top_pt": baseline_top},
        "coordinate_system": "canvas user units = pt; origin top-left; y down for render data",
        "kerning_table_used": {
            "glyph_advances_pt": draft.kerning.glyph_advances_pt,
            "pair_kerning_pt": {f"{a}|{b}": v for (a, b), v in draft.kerning.pair_kerning_pt.items()},
            "char_safe_gap_pt": char_gap,
        },
        "placements": placements,
        "stroke_render_data": stroke_data,
        "bbox_pair_checks": intersections,
        "all_actual_bboxes_disjoint": all(item["bbox_disjoint"] for item in intersections),
    }

    out_dir = Path(out_dir)
    write_json(out_dir / "sample_layout.json", layout)
    svg_path = out_dir / "sample_sheet.svg"
    svg_path.write_text(render_svg(layout, draft), encoding="utf-8")
    layout["svg_file"] = svg_path.name
    write_json(out_dir / "sample_layout.json", layout)
    return layout


def _stroke_id_for_contour(glyph: Draft | Any, contour_index: int) -> str | None:
    for stroke in glyph.strokes:
        if contour_index in stroke.contour_indices:
            return stroke.stroke_id
    return None


def render_svg(layout: dict[str, Any], draft: Draft) -> str:
    canvas = layout["canvas_pt"]
    width = canvas["width"]
    height = canvas["height"]
    baseline_top = canvas["baseline_from_top_pt"]
    parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}pt" height="{height:g}pt" '
        f'viewBox="0 0 {width:g} {height:g}" font-family="Noto Sans CJK SC, Microsoft YaHei, sans-serif">',
        f'<rect x="0" y="0" width="{width:g}" height="{height:g}" fill="#ffffff"/>',
        f'<line x1="{canvas["margin_pt"]:g}" y1="{baseline_top:g}" x2="{width - canvas["margin_pt"]:g}" '
        f'y2="{baseline_top:g}" stroke="#d7dbe2" stroke-width="0.8" stroke-dasharray="4 4"/>',
        f'<text x="{canvas["margin_pt"]:g}" y="26" font-size="15" fill="#1f2937" font-weight="700">'
        f'永字捺笔 · 离线工作台样张（红点=重绘轮廓，深灰=原稿/参照字）</text>',
        f'<text x="{canvas["margin_pt"]:g}" y="44" font-size="10.5" fill="#6b7280">'
        f'画幅 {width:g}×{height:g} pt；基线 y={baseline_top:g}（画布坐标，自上而下）；字距取自草稿字距表</text>',
    ]

    for placement in layout["placements"]:
        x = placement["final_origin_x_pt"]
        box = placement["actual_canvas_bbox_pt"]
        color = COLOR_REDRAWN if placement["role"] == "edited" else COLOR_BBOX
        dash = ' stroke-dasharray="5 3"' if placement["role"] == "edited" else ' stroke-dasharray="2 3"'
        parts.append(
            f'<rect x="{box[0]:.2f}" y="{box[1]:.2f}" width="{box[2] - box[0]:.2f}" '
            f'height="{box[3] - box[1]:.2f}" fill="none" stroke="{color}" stroke-width="0.7"{dash}/>'
        )
        label_y = min(height - 12, baseline_top + 34)
        title = placement["char"]
        if placement["role"] == "edited":
            title += "（编辑后）"
        else:
            title += "（参照）"
        parts.append(
            f'<text x="{x + 6:g}" y="{label_y:g}" font-size="13" fill="#1f2937" font-weight="600">{title}</text>'
        )
        parts.append(
            f'<text x="{x + 6:g}" y="{label_y + 15:g}" font-size="9" fill="#6b7280">'
            f'x={placement["final_origin_x_pt"]:.1f}pt</text>'
        )

    for stroke in layout["stroke_render_data"]:
        pts = np.asarray(stroke["canvas_points"], dtype=float)
        attr = _polygon_points_attr(pts)
        render = stroke["render"]
        parts.append(
            f'<polygon points="{attr}" fill="{render["fill"]}" fill-opacity="0.92" '
            f'stroke="{render["stroke"]}" stroke-width="{render["stroke_width_pt"]}" '
            f'stroke-linejoin="round" stroke-linecap="round"/>'
        )

    parts.append("</svg>")
    return "\n".join(parts)
