"""Deterministic borehole scenario generation.

The canonical seed is the acceptance fixture used by the smoke report in
``artifacts/``.  Other seeds apply a small deterministic perturbation to the
same geological scenario, so a run is always reproducible for a given seed.
"""

from __future__ import annotations

import copy
import random
from typing import Any

CANONICAL_SEED = 20240517

LITHOLOGIES = [
    {"code": "SS", "name": "砂岩", "glyph": "S", "color": [214, 174, 92]},
    {"code": "SH", "name": "泥岩", "glyph": "H", "color": [112, 112, 134]},
    {"code": "LS", "name": "灰岩", "glyph": "L", "color": [158, 202, 170]},
    {"code": "GR", "name": "砾岩", "glyph": "G", "color": [150, 98, 78]},
    {"code": "CO", "name": "煤线", "glyph": "C", "color": [58, 58, 62]},
]

CONNECT_RULES = [
    {"litho_a": "SS", "litho_b": "SH", "compatible": True, "note": "砂泥岩沉积过渡"},
    {"litho_a": "SH", "litho_b": "LS", "compatible": True, "note": "泥灰岩沉积过渡"},
    {"litho_a": "SS", "litho_b": "LS", "compatible": True, "note": "砂灰岩相变过渡"},
    {"litho_a": "SS", "litho_b": "GR", "compatible": True, "note": "粒度渐变过渡"},
    {"litho_a": "SH", "litho_b": "GR", "compatible": False, "note": "粒度突变不连通"},
    {"litho_a": "LS", "litho_b": "GR", "compatible": False, "note": "岩相突变不连通"},
    {"litho_a": "CO", "litho_b": "SS", "compatible": False, "note": "煤线与围岩不连通"},
    {"litho_a": "CO", "litho_b": "SH", "compatible": False, "note": "煤线与围岩不连通"},
    {"litho_a": "CO", "litho_b": "LS", "compatible": False, "note": "煤线与围岩不连通"},
    {"litho_a": "CO", "litho_b": "GR", "compatible": False, "note": "煤线与围岩不连通"},
]

PARAMETERS = {
    "overlap_threshold": 0.25,
    "depth_tolerance": 2.0,
    "adjacency_radius": 180.0,
    "wedge_area_eps": 1e-6,
    "score_litho_weight": 0.55,
    "score_overlap_weight": 0.45,
}


def _canonical_scenario() -> list[dict[str, Any]]:
    """Return the canonical hole recipes.

    Each layer is ``(litho, top, bottom)`` and ``raw_index`` is generated in
    list order.  The scenario deliberately contains a zero-thickness layer,
    adjacent same-lithology layers, an unknown lithology, inverted depth,
    duplicate coordinates and an isolated hole.
    """

    return [
        {
            "hole_id": "BH01",
            "x": 0.0,
            "y": -5.414,
            "layers": [
                ("SS", 0.0, 4.768),
                ("SH", 4.768, 11.761),
                ("GR", 11.761, 11.761),
                ("LS", 11.761, 15.039),
                ("SS", 15.039, 17.567),
                ("SS", 17.567, 20.096),
            ],
        },
        {
            "hole_id": "BH02",
            "x": 100.0,
            "y": 7.117,
            "layers": [
                ("SS", 0.0, 4.988),
                ("SH", 4.988, 7.698),
                ("XX", 7.698, 9.053),
                ("SH", 9.053, 11.763),
                ("LS", 11.763, 14.809),
                ("SS", 14.809, 19.957),
            ],
        },
        {
            "hole_id": "BH03",
            "x": 200.0,
            "y": 6.36,
            "layers": [
                ("SS", 0.0, 4.845),
                ("SH", 4.845, 11.715),
                ("LS", 11.715, 15.192),
                ("SS", 15.192, 20.026),
                ("CO", 20.026, 23.796),
            ],
        },
        {
            "hole_id": "BH04",
            "x": 300.0,
            "y": 4.367,
            "layers": [
                ("SS", 0.0, 5.279),
                ("SH", 5.279, 12.277),
                ("LS", 12.277, 15.247),
                ("SS", 15.247, 19.894),
                ("CO", 19.894, 23.758),
            ],
        },
        {
            "hole_id": "BH05",
            "x": 400.0,
            "y": 1.648,
            "layers": [
                ("SS", 2.5, 7.209),
                ("SH", 7.209, 14.411),
                ("LS", 14.411, 17.512),
                ("SS", 17.512, 22.784),
            ],
        },
        {
            "hole_id": "BH06",
            "x": 500.0,
            "y": -0.521,
            "layers": [
                ("SS", 2.5, 7.349),
                ("SH", 7.349, 14.531),
                ("SS", 14.531, 22.213),
            ],
        },
        {
            "hole_id": "BH07",
            "x": 600.0,
            "y": 1.309,
            "layers": [
                ("SS", 2.5, 7.397),
                ("SH", 7.397, 14.689),
                ("LS", 14.689, 17.64),
                ("SS", 17.64, 22.532),
            ],
        },
        {
            "hole_id": "BH08",
            "x": 700.0,
            "y": -6.061,
            "layers": [
                ("SS", 0.0, 4.814),
                ("SH", 4.814, 12.232),
                ("LS", 12.232, 14.872),
                ("SS", 14.872, 19.728),
            ],
        },
        {
            "hole_id": "BH09",
            "x": 150.0,
            "y": 60.0,
            "layers": [
                ("SS", 0.0, 5.0),
                ("SH", 9.0, 6.0),
                ("LS", 9.0, 12.0),
            ],
        },
        {
            "hole_id": "BH10",
            "x": 200.0,
            "y": 6.36,
            "layers": [
                ("SS", 0.0, 4.0),
                ("SH", 4.0, 9.0),
            ],
        },
        {
            "hole_id": "BH11",
            "x": 5000.0,
            "y": 2000.0,
            "layers": [
                ("SS", 0.0, 6.0),
                ("LS", 6.0, 11.0),
            ],
        },
    ]


def _perturb(recipe: list[dict[str, Any]], seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    result = copy.deepcopy(recipe)
    for hole in result:
        # Keep the anomaly holes spatially distinct while allowing legitimate
        # section holes to vary a little with the seed.
        if hole["hole_id"] in {"BH09", "BH10", "BH11"}:
            continue
        hole["y"] = round(hole["y"] + rng.uniform(-0.9, 0.9), 3)
        depth_shift = rng.uniform(-0.12, 0.12)
        scale = rng.uniform(0.985, 1.015)
        layers = []
        for litho, top, bottom in hole["layers"]:
            if top == bottom:
                layers.append((litho, top, bottom))
                continue
            layers.append(
                (
                    litho,
                    round(max(0.0, top * scale + depth_shift), 3),
                    round(max(0.0, bottom * scale + depth_shift), 3),
                )
            )
        hole["layers"] = layers
    return result


def generate_dataset(seed: int = CANONICAL_SEED, with_anomalies: bool = True) -> dict[str, Any]:
    """Generate a complete, deterministic input dataset.

    The same seed and ``with_anomalies`` flag always produce byte-identical
    JSON when serialized with the bundled CLI.
    """

    recipe = _canonical_scenario()
    if seed != CANONICAL_SEED:
        recipe = _perturb(recipe, seed)

    boreholes: list[dict[str, Any]] = []
    for hole in recipe:
        raw_layers = []
        for index, (litho, top, bottom) in enumerate(hole["layers"], start=1):
            raw_layers.append(
                {
                    "raw_index": index,
                    "litho": litho,
                    "top": round(float(top), 3),
                    "bottom": round(float(bottom), 3),
                }
            )
            if not with_anomalies and litho == "XX":
                raw_layers[-1]["litho"] = "SH"
            if not with_anomalies and abs(raw_layers[-1]["bottom"] - raw_layers[-1]["top"]) < 1e-12:
                raw_layers.pop()
        if not with_anomalies and hole["hole_id"] == "BH09":
            raw_layers[1]["top"], raw_layers[1]["bottom"] = 6.0, 9.0
            for i, layer in enumerate(raw_layers, start=1):
                layer["raw_index"] = i
        boreholes.append(
            {
                "hole_id": hole["hole_id"],
                "x": round(float(hole["x"]), 3),
                "y": round(float(hole["y"]), 3),
                "raw_layers": raw_layers,
            }
        )

    return {
        "seed": int(seed),
        "parameters": copy.deepcopy(PARAMETERS),
        "lithologies": copy.deepcopy(LITHOLOGIES),
        "connect_rules": copy.deepcopy(CONNECT_RULES),
        "boreholes": boreholes,
    }


__all__ = [
    "CANONICAL_SEED",
    "CONNECT_RULES",
    "LITHOLOGIES",
    "PARAMETERS",
    "generate_dataset",
]

