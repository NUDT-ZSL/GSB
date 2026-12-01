#!/usr/bin/env python3
"""Build the deterministic hand-crafted glyph draft fixture.

The draft is generated from explicit centreline control points and width
profiles so that every stroke has a *known* contour interval and known
geometry.  The emitted ``data/glyph_draft.json`` is the input draft used by
the workbench and by the acceptance harness.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from strokebench import geometry as geo  # noqa: E402
from strokebench.io_utils import write_json  # noqa: E402


def stroke_ring(controls, width_knots, samples_per_seg: int = 10) -> list[list[float]]:
    """Build a closed stroke silhouette from a centreline + half-width knots."""
    center = geo.catmull_rom_chain(controls, samples_per_seg=samples_per_seg)
    t = np.linspace(0.0, 1.0, len(center))
    knot_t = [k[0] for k in width_knots]
    knot_h = [k[1] for k in width_knots]
    half_width = np.interp(t, knot_t, knot_h)
    tangents = geo.central_tangents(center)
    normals = np.column_stack([-tangents[:, 1], tangents[:, 0]])
    left = center + normals * half_width[:, None]
    right = center - normals * half_width[:, None]
    ring = np.vstack([left, right[-2:0:-1]])
    return np.round(ring, 3).tolist()


def contour(cid: str, points) -> dict:
    return {"contour_id": cid, "points": points, "closed": True}


def interval(sid: str, name: str, kind: str, order: int, index: int) -> dict:
    return {
        "stroke_id": sid,
        "name": name,
        "kind": kind,
        "order": order,
        "contour_range": [index, index],
        "annotation": "closed-contour number interval (inclusive)",
    }


def build_yong() -> dict:
    strokes_spec = [
        ("yong-dian", "点", "dian", 1,
         [(52.0, 90.0), (54.5, 85.0), (56.0, 80.0)],
         [(0.0, 0.2), (0.25, 3.2), (0.6, 3.6), (0.85, 2.2), (1.0, 0.15)], 10),
        ("yong-heng", "横", "heng", 2,
         [(19.0, 70.5), (38.0, 71.8), (58.0, 72.4), (79.0, 73.2)],
         [(0.0, 0.35), (0.12, 3.0), (0.5, 3.3), (0.88, 2.9), (1.0, 0.35)], 10),
        ("yong-shu", "竖", "shu", 3,
         [(44.0, 70.5), (44.2, 56.0), (43.6, 40.0), (44.0, 23.0)],
         [(0.0, 0.5), (0.15, 2.7), (0.7, 2.5), (1.0, 0.6)], 10),
        ("yong-gou", "钩", "gou", 4,
         [(44.0, 23.5), (43.8, 20.0), (41.5, 17.2), (38.5, 17.5), (37.0, 20.5)],
         [(0.0, 2.0), (0.4, 1.7), (0.75, 1.2), (1.0, 0.12)], 8),
        ("yong-ti", "提", "ti", 5,
         [(25.0, 15.5), (33.0, 21.5), (41.0, 27.5), (48.0, 32.5)],
         [(0.0, 0.35), (0.3, 2.3), (0.7, 1.7), (1.0, 0.1)], 10),
        ("yong-pie", "撇", "pie", 6,
         [(42.0, 63.0), (39.0, 53.0), (34.0, 43.0), (28.0, 33.0), (21.0, 23.0), (15.0, 16.0)],
         [(0.0, 1.5), (0.2, 3.4), (0.5, 3.0), (0.8, 1.5), (1.0, 0.1)], 10),
        ("yong-zhuo", "短撇", "zhuo", 7,
         [(76.0, 66.0), (70.0, 60.0), (65.0, 55.0)],
         [(0.0, 1.0), (0.45, 2.3), (0.8, 1.5), (1.0, 0.1)], 10),
        ("yong-na", "捺", "na", 8,
         [(58.0, 58.0), (59.0, 50.0), (64.0, 42.0), (70.0, 34.0), (77.0, 26.0), (84.0, 19.0), (89.0, 14.0)],
         [(0.0, 1.4), (0.15, 2.6), (0.45, 4.2), (0.7, 5.6), (0.85, 5.2), (0.95, 2.6), (1.0, 0.15)], 10),
    ]
    contours = []
    intervals = []
    for index, (sid, name, kind, order, controls, knots, sps) in enumerate(strokes_spec):
        points = stroke_ring(controls, knots, samples_per_seg=sps)
        contours.append(contour(f"yong-c{index}", points))
        intervals.append(interval(sid, name, kind, order, index))
    return {
        "char": "永",
        "advance_pt": 100.0,
        "origin": {"x": 0.0, "y": 0.0, "note": "glyph baseline reference point"},
        "contours": contours,
        "stroke_intervals": intervals,
    }


def build_shui() -> dict:
    spec = [
        ("shui-shugou", "竖钩", "gou", 1,
         [(50.0, 88.0), (50.0, 60.0), (49.0, 32.0), (48.0, 18.0), (44.0, 15.0), (41.0, 18.0)],
         [(0.0, 0.6), (0.2, 2.8), (0.7, 2.5), (0.9, 1.6), (1.0, 0.12)], 10),
        ("shui-hengpie", "横撇", "heng", 2,
         [(22.0, 64.0), (38.0, 66.0), (50.0, 65.0), (44.0, 55.0), (34.0, 45.0), (26.0, 38.0)],
         [(0.0, 0.4), (0.2, 2.8), (0.45, 2.6), (0.8, 1.4), (1.0, 0.1)], 10),
        ("shui-pie", "撇", "pie", 3,
         [(56.0, 60.0), (52.0, 50.0), (44.0, 40.0), (34.0, 30.0), (24.0, 22.0)],
         [(0.0, 1.4), (0.3, 3.2), (0.7, 2.6), (1.0, 0.1)], 10),
        ("shui-na", "捺", "na", 4,
         [(54.0, 58.0), (60.0, 48.0), (68.0, 38.0), (76.0, 28.0), (84.0, 20.0), (88.0, 15.0)],
         [(0.0, 1.3), (0.2, 2.4), (0.5, 4.0), (0.75, 5.2), (0.9, 4.0), (1.0, 0.15)], 10),
    ]
    return _glyph_from_spec("水", 100.0, spec, "shui")


def build_mu() -> dict:
    spec = [
        ("mu-heng", "横", "heng", 1,
         [(18.0, 68.0), (40.0, 69.0), (60.0, 69.0), (82.0, 70.0)],
         [(0.0, 0.35), (0.15, 3.1), (0.5, 3.3), (0.85, 3.0), (1.0, 0.35)], 10),
        ("mu-shu", "竖", "shu", 2,
         [(50.0, 78.0), (50.0, 55.0), (50.0, 30.0), (50.0, 14.0)],
         [(0.0, 0.5), (0.2, 2.7), (0.8, 2.4), (1.0, 0.5)], 10),
        ("mu-pie", "撇", "pie", 3,
         [(50.0, 60.0), (44.0, 50.0), (36.0, 40.0), (26.0, 30.0), (16.0, 22.0)],
         [(0.0, 1.4), (0.3, 3.3), (0.7, 2.7), (1.0, 0.1)], 10),
        ("mu-na", "捺", "na", 4,
         [(50.0, 58.0), (58.0, 48.0), (66.0, 38.0), (74.0, 28.0), (84.0, 18.0), (90.0, 13.0)],
         [(0.0, 1.3), (0.2, 2.5), (0.5, 4.1), (0.75, 5.0), (0.9, 3.8), (1.0, 0.15)], 10),
    ]
    return _glyph_from_spec("木", 100.0, spec, "mu")


def build_he() -> dict:
    spec = [
        ("he-duanpie", "短撇", "zhuo", 1,
         [(52.0, 86.0), (47.0, 80.0), (42.0, 75.0)],
         [(0.0, 1.0), (0.45, 2.4), (0.8, 1.5), (1.0, 0.1)], 8),
        ("he-heng", "横", "heng", 2,
         [(18.0, 68.0), (40.0, 69.0), (60.0, 69.0), (82.0, 70.0)],
         [(0.0, 0.35), (0.15, 3.0), (0.5, 3.2), (0.85, 2.9), (1.0, 0.35)], 10),
        ("he-shu", "竖", "shu", 3,
         [(50.0, 82.0), (50.0, 55.0), (50.0, 30.0), (50.0, 12.0)],
         [(0.0, 0.5), (0.2, 2.6), (0.8, 2.3), (1.0, 0.5)], 10),
        ("he-pie", "撇", "pie", 4,
         [(50.0, 60.0), (44.0, 50.0), (34.0, 38.0), (22.0, 26.0), (14.0, 18.0)],
         [(0.0, 1.4), (0.3, 3.2), (0.7, 2.6), (1.0, 0.1)], 10),
        ("he-na", "捺", "na", 5,
         [(50.0, 58.0), (58.0, 48.0), (66.0, 38.0), (75.0, 28.0), (85.0, 19.0), (90.0, 14.0)],
         [(0.0, 1.3), (0.2, 2.4), (0.5, 4.0), (0.75, 5.1), (0.9, 3.9), (1.0, 0.15)], 10),
    ]
    return _glyph_from_spec("禾", 100.0, spec, "he")


def build_ben() -> dict:
    spec = [
        ("ben-heng-top", "横", "heng", 1,
         [(20.0, 72.0), (42.0, 73.0), (60.0, 73.0), (80.0, 74.0)],
         [(0.0, 0.35), (0.15, 3.0), (0.5, 3.2), (0.85, 2.9), (1.0, 0.35)], 10),
        ("ben-shu", "竖", "shu", 2,
         [(50.0, 82.0), (50.0, 55.0), (50.0, 30.0), (50.0, 12.0)],
         [(0.0, 0.5), (0.2, 2.6), (0.8, 2.3), (1.0, 0.5)], 10),
        ("ben-pie", "撇", "pie", 3,
         [(50.0, 58.0), (44.0, 48.0), (34.0, 38.0), (22.0, 28.0), (16.0, 22.0)],
         [(0.0, 1.4), (0.3, 3.2), (0.7, 2.6), (1.0, 0.1)], 10),
        ("ben-na", "捺", "na", 4,
         [(50.0, 56.0), (58.0, 46.0), (67.0, 36.0), (76.0, 26.0), (85.0, 19.0), (89.0, 15.0)],
         [(0.0, 1.3), (0.2, 2.4), (0.5, 4.0), (0.75, 5.0), (0.9, 3.8), (1.0, 0.15)], 10),
        ("ben-heng-bottom", "短横", "heng", 5,
         [(32.0, 24.0), (50.0, 25.0), (68.0, 24.0)],
         [(0.0, 0.3), (0.3, 2.5), (0.7, 2.4), (1.0, 0.3)], 10),
    ]
    return _glyph_from_spec("本", 100.0, spec, "ben")


def _glyph_from_spec(char: str, advance: float, spec: list[tuple], prefix: str) -> dict:
    contours = []
    intervals = []
    for index, (sid, name, kind, order, controls, knots, sps) in enumerate(spec):
        points = stroke_ring(controls, knots, samples_per_seg=sps)
        contours.append(contour(f"{prefix}-c{index}", points))
        intervals.append(interval(sid, name, kind, order, index))
    return {
        "char": char,
        "advance_pt": advance,
        "origin": {"x": 0.0, "y": 0.0, "note": "glyph baseline reference point"},
        "contours": contours,
        "stroke_intervals": intervals,
    }


def build_draft() -> dict:
    return {
        "schema": "stroke-draft/v1",
        "library": "demo-song-offline",
        "units": "pt",
        "coordinate_origin": "glyph-baseline-reference-point",
        "coordinate_convention": "x-right-y-up; 1 coordinate unit = 1 pt",
        "generator_note": "Deterministic fixture built by scripts/build_fixture.py from centreline + width knots.",
        "kerning_table": {
            "schema": "kerning-table/v1",
            "units": "pt",
            "default_safe_gap_pt": 2.0,
            "stroke_safe_gap_pt": 2.0,
            "char_safe_gap_pt": 8.0,
            "glyph_advances_pt": {"永": 100.0, "水": 100.0, "木": 100.0, "禾": 100.0, "本": 100.0},
            "pair_kerning_pt": [
                {"a": "永", "b": "水", "kern_pt": -2.0},
                {"a": "水", "b": "木", "kern_pt": -1.0},
                {"a": "木", "b": "禾", "kern_pt": 0.0},
                {"a": "禾", "b": "本", "kern_pt": -1.0},
            ],
            "stroke_pair_safe_gap_pt": [],
        },
        "glyphs": [build_yong(), build_shui(), build_mu(), build_he(), build_ben()],
    }


def main() -> int:
    out = ROOT / "data" / "glyph_draft.json"
    write_json(out, build_draft())
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
