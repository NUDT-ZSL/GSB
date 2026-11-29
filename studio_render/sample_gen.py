"""Deterministic sample packaging-project generator.

Running :func:`generate_project` always returns the same project for the same
master seed: skin palette/pattern/gradient, Bezier paths with holes,
multilingual subtitle copy and a batch of valid plus deliberately invalid
revisions.  Geometry uses small seeded jitter so the generator is genuinely
data-driven while remaining pixel reproducible.
"""

from __future__ import annotations

import numpy as np

from . import rand

MASTER_SEED = 20261130


def _move(point):
    return {"type": "M", "to": list(point)}


def _line(point):
    return {"type": "L", "to": list(point)}


def _quad(control, point):
    return {"type": "Q", "control1": list(control), "to": list(point)}


def _cubic(control1, control2, point):
    return {"type": "C", "control1": list(control1),
            "control2": list(control2), "to": list(point)}


def _close(point):
    return {"type": "Z", "to": list(point)}


def _rect_contour(x, y, w, h, role="outer", hint="cw"):
    return {
        "role": role,
        "orientation_hint": hint,
        "segments": [
            _move((x, y)),
            _line((x + w, y)),
            _line((x + w, y + h)),
            _line((x, y + h)),
            _close((x, y)),
        ],
    }


def _jitter(seed: int, salt: int) -> float:
    key = rand.stream_key(seed, salt, 0, np.uint64(7), np.uint64(11))
    return float(rand.hash_unit(key)) * 4.0 - 2.0


def _rounded_card(seed: int):
    jx = _jitter(seed, 1)
    jy = _jitter(seed, 2)
    x, y = 60.0 + jx, 70.0 + jy
    w, h = 260.0, 150.0
    r = 18.0
    outer = {
        "role": "outer",
        "orientation_hint": "cw",
        "segments": [
            _move((x + r, y)),
            _line((x + w - r, y)),
            _quad((x + w, y), (x + w, y + r)),
            _line((x + w, y + h - r)),
            _quad((x + w, y + h), (x + w - r, y + h)),
            _line((x + r, y + h)),
            _quad((x, y + h), (x, y + h - r)),
            _line((x, y + r)),
            _quad((x, y), (x + r, y)),
            _close((x + r, y)),
        ],
    }
    hx, hy = x + 95, y + 45
    hole = _rect_contour(hx, hy, 70, 60, role="hole", hint="ccw")
    return {
        "id": "card_main",
        "kind": "card",
        "z": 10,
        "fill": [18, 34, 68, 220],
        "fill_rule": "nonzero",
        "contours": [outer, hole],
    }


def _bezel_card(seed: int):
    jx = _jitter(seed, 3)
    x, y = 400.0 + jx, 90.0
    outer = {
        "role": "outer",
        "orientation_hint": "cw",
        "segments": [
            _move((x, y)),
            _cubic((x + 60, y - 25), (x + 150, y + 25),
                   (x + 210, y)),
            _line((x + 210, y + 110)),
            _cubic((x + 150, y + 135), (x + 60, y + 85),
                   (x, y + 110)),
            _close((x, y)),
        ],
    }
    return {
        "id": "card_bezel",
        "kind": "card",
        "z": 20,
        "fill": [210, 224, 240, 200],
        "fill_rule": "evenodd",
        "contours": [outer],
    }


def _self_intersecting_card():
    # Bow-tie quadrilateral: explicitly self-intersecting outer contour.
    x, y = 420.0, 250.0
    return {
        "id": "card_bowtie",
        "kind": "card",
        "z": 15,
        "fill": [200, 60, 90, 180],
        "fill_rule": "nonzero",
        "contours": [{
            "role": "outer",
            "orientation_hint": "cw",
            "segments": [
                _move((x, y)),
                _line((x + 150, y + 90)),
                _line((x, y + 90)),
                _line((x + 150, y)),
                _close((x, y)),
            ],
        }],
    }


def _subtitle_bar(bar_id, x, y, w, h, fill):
    return {
        "id": bar_id,
        "kind": "bar",
        "z": 30,
        "fill": list(fill),
        "fill_rule": "nonzero",
        "contours": [_rect_contour(x, y, w, h)],
    }


def _offscreen_path():
    # Entirely outside the 640x360 frame and the safe area.
    return {
        "id": "card_offscreen",
        "kind": "card",
        "z": 5,
        "fill": [255, 0, 255, 255],
        "fill_rule": "nonzero",
        "contours": [_rect_contour(900, 500, 80, 80)],
    }


def generate_project(master_seed: int = MASTER_SEED) -> dict:
    frame = {
        "width": 640,
        "height": 360,
        "frame_count": 3,
        "tile_w": 64,
        "tile_h": 64,
        "safe_area": [24, 24, 616, 336],
    }
    skin = {
        "version": 1,
        "pattern_seed": 104729,
        "palette": {
            "background_a": [12, 26, 54],
            "background_b": [36, 74, 124],
            "accent": [255, 196, 64],
        },
        "gradient": {"angle_deg": 115.0, "offset": 0.05,
                     "frame_drift": 0.15},
        "octaves": [
            {"index": 0, "frequency": 0.012, "amplitude": 0.55,
             "noise": "gradient", "region": None},
            {"index": 1, "frequency": 0.045, "amplitude": 0.30,
             "noise": "gradient",
             "region": [0.0, 0.0, 320.0, 180.0]},
            {"index": 2, "frequency": 0.11, "amplitude": 0.18,
             "noise": "value",
             "region": [260.0, 140.0, 380.0, 220.0]},
            {"index": 3, "frequency": 0.25, "amplitude": 0.08,
             "noise": "value",
             "region": [40.0, 220.0, 300.0, 120.0]},
        ],
    }

    paths = [
        _offscreen_path(),
        _rounded_card(master_seed),
        _bezel_card(master_seed),
        _self_intersecting_card(),
        _subtitle_bar("bar_en", 40, 286, 300, 46, [10, 18, 36, 235]),
        _subtitle_bar("bar_ar", 360, 286, 250, 46, [24, 18, 40, 235]),
        _subtitle_bar("bar_ru", 40, 232, 260, 36, [30, 44, 72, 220]),
    ]

    texts = [
        {
            "id": "txt_en", "lang": "en",
            "text": "NEWS AT HOUR", "font_size": 20,
            "origin": [52, 294], "color": [80, 120, 175, 255],
            "bar_id": "bar_en", "direction": "ltr",
        },
        {
            "id": "txt_ar", "lang": "ar",
            "text": "تغطية إخبارية دولية مباشرة الآن",
            "font_size": 14,
            "origin": [372, 298], "color": [210, 214, 225, 255],
            "bar_id": "bar_ar", "direction": "rtl",
        },
        {
            "id": "txt_ru", "lang": "ru",
            "text": "ИНТЕРВЬЮ С ПОСЛОМ",
            "font_size": 16,
            "origin": [52, 240], "color": [188, 200, 224, 255],
            "bar_id": "bar_ru", "direction": "ltr",
        },
        {
            "id": "txt_zh", "lang": "zh",
            "text": "环球新闻深度访谈直播特别报道长标题测试",
            "font_size": 12,
            "origin": [360, 246], "color": [120, 128, 140, 255],
            "bar_id": "bar_ru", "direction": "ltr",
        },
    ]

    revisions = [
        {
            "id": "R1_skin_octave_weight",
            "kind": "skin",
            "baseline": 1,
            "frame": 0,
            "target": {
                "path": "octaves.1.amplitude",
                "value": 0.42,
            },
        },
        {
            "id": "R2_path_bar_shift",
            "kind": "path",
            "baseline": 2,
            "frame": 0,
            "element_id": "bar_en",
            # Pull the bar out from under its subtitle: the white headline is
            # then judged directly against the textured background, which
            # changes the contrast grade and can flip the readability verdict.
            "target": {"translate": [0, 60]},
        },
        {
            "id": "R3_bad_field",
            "kind": "skin",
            "baseline": 1,
            "frame": 0,
            "target": {"path": "palette.gloss", "value": [1, 2, 3]},
        },
        {
            "id": "R4_bad_layer",
            "kind": "skin",
            "baseline": 1,
            "frame": 0,
            "target": {"path": "octaves.9.amplitude", "value": 0.2},
        },
        {
            "id": "R5_bad_element",
            "kind": "path",
            "baseline": 1,
            "frame": 0,
            "element_id": "bar_missing",
            "target": {"translate": [2, 2]},
        },
        {
            "id": "R6_bad_frame",
            "kind": "skin",
            "baseline": 1,
            "frame": 99,
            "target": {"path": "gradient.offset", "value": 0.2},
        },
        {
            "id": "R7_bad_baseline",
            "kind": "path",
            "baseline": 99,
            "frame": 0,
            "element_id": "bar_en",
            "target": {"translate": [4, 0]},
        },
    ]

    return {
        "name": "global_broadcast_pack",
        "master_seed": master_seed,
        "frame": frame,
        "skin": skin,
        "paths": paths,
        "texts": texts,
        "revisions": revisions,
    }
