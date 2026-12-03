"""Deterministic built-in vector stroke font.

The sample generator renders text from these stroke polylines so that sample
generation needs no network access and no system font.  The unit grid is
100 units per em, the baseline is at ``y=82`` and cap top near ``y=10``.
Every uppercase/digit glyph used by the samples is one connected stroke
network (an injected break is the only source of detached fragments).
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw

BASELINE_UNIT_Y = 82.0
EM_UNITS = 100.0


def _g(adv, strokes):
    return {"advance": float(adv), "strokes": [list(map(tuple, s)) for s in strokes]}


GLYPHS = {
    " ": _g(36, []),
    "-": _g(46, [[(8, 48), (38, 48)]]),
    ".": _g(24, [[(11, 74), (13, 80)]]),
    "0": _g(78, [[(40, 10), (60, 16), (70, 34), (70, 58), (60, 76),
                  (40, 82), (20, 76), (10, 58), (10, 34), (20, 16), (40, 10)]]),
    "1": _g(40, [[(12, 22), (24, 10), (24, 82)], [(10, 82), (38, 82)]]),
    "2": _g(70, [[(10, 20), (22, 10), (50, 10), (60, 20), (60, 34),
                  (12, 78), (10, 82), (60, 82)]]),
    "3": _g(68, [[(12, 12), (52, 10), (62, 20), (60, 34), (40, 44),
                  (58, 52), (64, 64), (58, 78), (40, 82), (14, 80), (8, 70)]]),
    "4": _g(72, [[(52, 10), (12, 52), (62, 52)], [(52, 10), (52, 82)]]),
    "5": _g(68, [[(58, 10), (14, 10), (12, 44), (44, 44), (60, 54),
                  (62, 68), (52, 80), (30, 82), (12, 76)]]),
    "6": _g(70, [[(56, 12), (30, 10), (14, 24), (10, 48), (12, 70),
                  (28, 82), (48, 82), (62, 70), (62, 56), (50, 46),
                  (28, 46), (12, 54)]]),
    "7": _g(68, [[(10, 10), (60, 10), (28, 82)], [(20, 46), (48, 46)]]),
    "8": _g(72, [[(36, 10), (54, 16), (60, 28), (54, 42), (36, 46),
                  (18, 42), (12, 28), (18, 16), (36, 10)],
                 [(36, 46), (56, 50), (62, 64), (54, 78), (36, 82),
                  (18, 78), (10, 64), (16, 50), (36, 46)]]),
    "9": _g(70, [[(14, 20), (28, 10), (50, 10), (60, 22), (60, 38),
                  (48, 48), (26, 48), (12, 38), (12, 24)],
                 [(60, 30), (60, 62), (50, 80), (28, 82), (14, 72)]]),
    "A": _g(78, [[(10, 82), (39, 12), (68, 82)], [(22, 52), (56, 52)]]),
    "B": _g(72, [[(12, 10), (12, 82)],
                 [(12, 10), (48, 10), (62, 20), (62, 34), (48, 44), (12, 44)],
                 [(12, 44), (52, 44), (66, 56), (66, 70), (52, 82), (12, 82)]]),
    "C": _g(74, [[(66, 16), (52, 10), (28, 10), (14, 24), (10, 46),
                  (14, 68), (28, 82), (52, 82), (66, 76)]]),
    "D": _g(76, [[(12, 10), (12, 82)],
                 [(12, 10), (44, 10), (62, 22), (68, 46), (62, 70), (44, 82), (12, 82)]]),
    "E": _g(66, [[(12, 10), (12, 82)], [(12, 10), (60, 10)],
                 [(12, 46), (52, 46)], [(12, 82), (60, 82)]]),
    "F": _g(62, [[(12, 10), (12, 82)], [(12, 10), (56, 10)], [(12, 46), (48, 46)]]),
    "G": _g(78, [[(68, 18), (52, 10), (28, 10), (14, 24), (10, 46),
                  (14, 68), (28, 82), (52, 82), (66, 74), (66, 52), (44, 52)]]),
    "H": _g(72, [[(12, 10), (12, 82)], [(60, 10), (60, 82)], [(12, 46), (60, 46)]]),
    "I": _g(34, [[(8, 10), (26, 10)], [(17, 10), (17, 82)], [(8, 82), (26, 82)]]),
    "J": _g(58, [[(14, 10), (50, 10)],
                 [(50, 10), (50, 66), (44, 78), (30, 84), (16, 78), (12, 66)]]),
    "K": _g(72, [[(12, 10), (12, 82)], [(12, 46), (58, 10)], [(12, 46), (62, 82)]]),
    "L": _g(60, [[(12, 10), (12, 82), (54, 82)]]),
    "M": _g(92, [[(10, 82), (10, 10), (46, 55), (82, 10), (82, 82)]]),
    "N": _g(80, [[(12, 82), (12, 10), (68, 82), (68, 10)]]),
    "O": _g(78, [[(40, 10), (60, 16), (70, 34), (70, 58), (60, 76),
                  (40, 82), (20, 76), (10, 58), (10, 34), (20, 16), (40, 10)]]),
    "P": _g(68, [[(12, 10), (12, 82)],
                 [(12, 10), (48, 10), (60, 20), (60, 36), (48, 46), (12, 46)]]),
    "Q": _g(80, [[(40, 10), (60, 16), (70, 34), (70, 58), (60, 76),
                  (40, 82), (20, 76), (10, 58), (10, 34), (20, 16), (40, 10)],
                 [(44, 62), (74, 86)]]),
    "R": _g(72, [[(12, 10), (12, 82)],
                 [(12, 10), (48, 10), (60, 20), (60, 36), (48, 46), (12, 46)],
                 [(44, 46), (66, 82)]]),
    "S": _g(68, [[(60, 16), (48, 10), (24, 10), (12, 20), (12, 34),
                  (26, 44), (46, 46), (58, 56), (58, 70), (46, 80),
                  (22, 82), (10, 72), (10, 60)]]),
    "T": _g(70, [[(8, 10), (62, 10)], [(35, 10), (35, 82)]]),
    "U": _g(76, [[(12, 10), (12, 62), (18, 76), (38, 82), (58, 76), (64, 62), (64, 10)]]),
    "V": _g(76, [[(10, 10), (38, 82), (66, 10)]]),
    "W": _g(100, [[(8, 10), (24, 82), (50, 38), (76, 82), (92, 10)]]),
    "X": _g(74, [[(12, 10), (62, 82)], [(62, 10), (12, 82)]]),
    "Y": _g(72, [[(10, 10), (36, 48), (62, 10)], [(36, 48), (36, 82)]]),
    "Z": _g(70, [[(10, 10), (60, 10), (10, 82), (60, 82)]]),
}


def advance_table():
    return {ch: round(info["advance"], 3) for ch, info in GLYPHS.items()}


def ink_bounds_table():
    table = {}
    for ch, info in GLYPHS.items():
        pts = [p for stroke in info["strokes"] for p in stroke]
        if not pts:
            table[ch] = [0.0, 0.0, 0.0, 0.0]
            continue
        arr = np.asarray(pts, dtype=float)
        table[ch] = [float(arr[:, 0].min()), float(arr[:, 1].min()),
                     float(arr[:, 0].max()), float(arr[:, 1].max())]
    return table


def stroke_length_table():
    """Total centerline stroke length per glyph in unit-grid units."""
    table = {}
    for ch, info in GLYPHS.items():
        total = 0.0
        for stroke in info["strokes"]:
            pts = np.asarray(stroke, dtype=float)
            if len(pts) >= 2:
                total += float(np.linalg.norm(np.diff(pts, axis=0), axis=1).sum())
        table[ch] = round(total, 3)
    return table


@lru_cache(maxsize=None)
def glyph_box_units(stroke_units=11.0, supersample=3):
    """Nominal outer ink box of each glyph in 100-unit em coordinates.

    Rendering at font size 100 and reading the thresholded patch bbox gives
    the same outer-edge convention the character detector reports, including
    stroke caps and rasterisation.
    """
    table = {}
    for ch in GLYPHS:
        if ch == " ":
            table[ch] = [0.0, 0.0, 0.0, 0.0]
            continue
        _patch, pb, geom = render_glyph_patch(
            ch, 100.0, stroke_units=stroke_units, supersample=supersample)
        if pb is None:
            table[ch] = ink_bounds_table().get(ch, [0, 0, 100, 100])
            continue
        scale = geom["scale"]
        table[ch] = [
            round(geom["ox"] + pb[0] / scale, 2),
            round(geom["oy"] + pb[1] / scale, 2),
            round(geom["ox"] + pb[2] / scale, 2),
            round(geom["oy"] + pb[3] / scale, 2),
        ]
    return table


def _point_at_fraction(points, fraction):
    pts = np.asarray(points, dtype=float)
    lengths = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    total = float(lengths.sum())
    target = float(np.clip(fraction, 0.0, 1.0)) * total
    if total <= 1e-9:
        return tuple(pts[0])
    cumulative = np.concatenate([[0.0], np.cumsum(lengths)])
    seg = int(np.searchsorted(cumulative, target, side="right") - 1)
    seg = max(0, min(seg, len(lengths) - 1))
    span = lengths[seg]
    local = 0.0 if span <= 1e-9 else (target - cumulative[seg]) / span
    point = pts[seg] + local * (pts[seg + 1] - pts[seg])
    return (float(point[0]), float(point[1]))


def split_stroke_skip_range(points, f0, f1):
    """Return the two polyline pieces with arc range [f0, f1] removed."""
    pts = [np.asarray(p, dtype=float) for p in points]
    lengths = [float(np.linalg.norm(pts[i + 1] - pts[i]))
               for i in range(len(pts) - 1)]
    total = sum(lengths)
    if total <= 1e-9:
        return [[tuple(pts[0])], [tuple(pts[-1])]]
    cumulative = [0.0]
    for length in lengths:
        cumulative.append(cumulative[-1] + length)
    cut0 = float(np.clip(f0, 0.0, 1.0)) * total
    cut1 = float(np.clip(f1, 0.0, 1.0)) * total

    def point_at(target):
        seg = int(np.searchsorted(cumulative, target, side="right") - 1)
        seg = max(0, min(seg, len(lengths) - 1))
        span = lengths[seg]
        local = 0.0 if span <= 1e-9 else (target - cumulative[seg]) / span
        point = pts[seg] + local * (pts[seg + 1] - pts[seg])
        return (float(point[0]), float(point[1]))

    cut_point_0 = point_at(cut0)
    cut_point_1 = point_at(cut1)
    piece_before = [(float(pts[0][0]), float(pts[0][1]))]
    for i in range(1, len(pts)):
        if cumulative[i] <= cut0 + 1e-9:
            piece_before.append((float(pts[i][0]), float(pts[i][1])))
        else:
            break
    piece_before.append(cut_point_0)

    piece_after = [cut_point_1]
    for i in range(1, len(pts)):
        if cumulative[i] >= cut1 - 1e-9:
            piece_after.append((float(pts[i][0]), float(pts[i][1])))
    last = (float(pts[-1][0]), float(pts[-1][1]))
    if piece_after[-1] != last:
        piece_after.append(last)
    return [piece_before, piece_after]


def render_glyph_patch(char, font_size, stroke_units=11.0, x_scale=1.0,
                       y_scale=1.0, coverage_scale=1.0, break_spec=None,
                       supersample=3):
    """Render one glyph to an anti-aliased float coverage patch.

    Stretches are applied about the glyph's advance center (x) and baseline
    (y), so injected width/height anomalies stay anchored in the layout cell
    and do not collide with neighbours.  Returns
    ``(patch, ink_bbox, geom)`` where ``geom`` maps patch pixels back to unit
    coordinates and the layout anchor.
    """
    info = GLYPHS.get(char)
    if info is None:
        raise KeyError(f"内置字体缺少字符: {char!r}")
    scale = font_size / EM_UNITS
    advance = info["advance"]

    def stretch_unit(x, y):
        xu = advance / 2.0 + (x - advance / 2.0) * x_scale
        yu = BASELINE_UNIT_Y + (y - BASELINE_UNIT_Y) * y_scale
        return xu, yu

    transformed = [stretch_unit(x, y)
                   for stroke in info["strokes"] for x, y in stroke]
    if transformed:
        tx = [p[0] for p in transformed]
        ty = [p[1] for p in transformed]
        margin = stroke_units * 0.65
        ox, oy = min(tx) - margin, min(ty) - margin
        ox1, oy1 = max(tx) + margin, max(ty) + margin
    else:
        ox, oy, ox1, oy1 = 0.0, 0.0, advance, EM_UNITS
    width_px = max(4, int(round((ox1 - ox) * scale)))
    height_px = max(4, int(round((oy1 - oy) * scale)))
    ss = max(1, int(supersample))
    big_w, big_h = width_px * ss, height_px * ss
    image = Image.new("L", (big_w, big_h), 0)
    draw = ImageDraw.Draw(image)
    stroke_width = max(1, int(round(stroke_units * scale * ss)))

    def transform(points):
        out = []
        for x, y in points:
            xu, yu = stretch_unit(x, y)
            out.append(((xu - ox) * scale * ss, (yu - oy) * scale * ss))
        return out

    for stroke_index, stroke in enumerate(info["strokes"]):
        pieces = [stroke]
        if break_spec and int(break_spec.get("stroke", -1)) == stroke_index:
            f0, f1 = break_spec.get("frac", [0.4, 0.7])
            pieces = split_stroke_skip_range(stroke, float(f0), float(f1))
        for piece in pieces:
            if len(piece) < 2:
                continue
            draw.line(transform(piece), fill=255, width=stroke_width, joint="curve")

    patch_img = image.resize((width_px, height_px), Image.LANCZOS)
    patch = np.asarray(patch_img, dtype=float) / 255.0
    if coverage_scale != 1.0:
        patch = np.clip(patch * float(coverage_scale), 0.0, 1.0)
    ink = np.where(patch > 0.18)
    if len(ink[0]) == 0:
        return patch, None, {"ox": ox, "oy": oy, "scale": scale,
                             "width_px": width_px, "height_px": height_px}
    y_min, x_min = int(ink[0].min()), int(ink[1].min())
    y_max, x_max = int(ink[0].max()), int(ink[1].max())
    geom = {"ox": float(ox), "oy": float(oy), "scale": float(scale),
            "width_px": width_px, "height_px": height_px,
            "baseline_unit_y": BASELINE_UNIT_Y}
    return patch, (x_min, y_min, x_max, y_max), geom
