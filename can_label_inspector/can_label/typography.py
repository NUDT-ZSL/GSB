"""Character placement along a curved baseline.

The generator and the design comparator use the same arc-length placement
rules so nominal design positions match the rendered sample exactly.
"""
from __future__ import annotations

import numpy as np

from .glyphs import BASELINE_UNIT_Y, EM_UNITS


def char_width_px(char, font_size, advance_table):
    advance = float(advance_table.get(char, EM_UNITS * 0.6))
    return advance * font_size / EM_UNITS


def track_px(font_size, tracking_units):
    return float(tracking_units) * font_size / EM_UNITS


def layout_chars(curve, text, font_size, tracking_units, advance_table,
                 start_arc=0.0, extra_gaps=None):
    """Place characters on ``curve``.

    ``extra_gaps`` is a list of ``{"after_index": i, "px": d}`` inserting an
    extra arc gap after character ``i`` (0-based).  Returns one dict per
    non-space character with its cell arc interval and nominal metrics.
    """
    extra_by_after = {}
    for gap in extra_gaps or []:
        extra_by_after[int(gap["after_index"])] = float(gap.get("px", 0.0))
    track = track_px(font_size, tracking_units)
    cursor = float(start_arc)
    placed = []
    for index, char in enumerate(text):
        width = char_width_px(char, font_size, advance_table)
        if char != " ":
            placed.append({
                "char": char,
                "design_index": index,
                "s_start": cursor,
                "s_end": cursor + width,
                "s_center": cursor + width / 2.0,
                "width_px": width,
                "advance_units": float(advance_table.get(char, EM_UNITS * 0.6)),
                "track_px": track,
            })
        cursor += width + track
        cursor += extra_by_after.get(index, 0.0)
    total_end = cursor
    return placed, total_end


def centered_start_arc(curve_length, text, font_size, tracking_units,
                       advance_table, extra_gaps=None):
    _, total_end = layout_chars(
        None, text, font_size, tracking_units, advance_table,
        start_arc=0.0, extra_gaps=extra_gaps)
    return max(0.0, (curve_length - total_end) / 2.0)


def joint_alignment_start(curve, joint_arc, text, font_size, tracking_units,
                          advance_table, after_index, extra_gaps=None):
    """Shift layout so the gap after ``after_index`` sits at ``joint_arc``."""
    placed, _ = layout_chars(curve, text, font_size, tracking_units,
                             advance_table, start_arc=0.0, extra_gaps=extra_gaps)
    target_gap_arc = None
    for pos, item in enumerate(placed):
        if item["design_index"] == after_index:
            next_item = placed[pos + 1] if pos + 1 < len(placed) else None
            if next_item is not None:
                target_gap_arc = 0.5 * (item["s_end"] + next_item["s_start"])
            else:
                target_gap_arc = item["s_end"] + item["track_px"] / 2.0
            break
    if target_gap_arc is None:
        return centered_start_arc(curve.length, text, font_size,
                                  tracking_units, advance_table, extra_gaps)
    return float(joint_arc - target_gap_arc)


def nominal_char_quad(curve, placed_item, ink_bounds, font_size):
    """Map a glyph's nominal ink bounds (unit grid) to a canvas quad."""
    char = placed_item["char"]
    bounds = ink_bounds.get(char) or [10, 10, 90, BASELINE_UNIT_Y]
    scale = font_size / EM_UNITS
    ix0, iy0, ix1, iy1 = (float(v) for v in bounds)

    def corner(arc_offset, unit_y):
        s = placed_item["s_start"] + arc_offset * scale
        point, tangent, up = curve.frame_at_arc(float(s))
        distance_up = (BASELINE_UNIT_Y - unit_y) * scale
        return point + up * distance_up

    quad = np.array([
        corner(ix0, iy0),  # TL
        corner(ix1, iy0),  # TR
        corner(ix1, iy1),  # BR
        corner(ix0, iy1),  # BL
    ], dtype=float)
    return quad


def nominal_center_distance(placed_prev, placed_next):
    """Expected center-to-center arc distance for adjacent design chars."""
    return float(placed_prev["width_px"] / 2.0
                 + placed_prev["track_px"]
                 + placed_next["width_px"] / 2.0)
