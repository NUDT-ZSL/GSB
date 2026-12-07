"""Fixed-seed synthetic room-acoustics survey map generator (req 8).

Produces a complete survey: microphone array ledger (per-point SPL and
third-octave spectra in array coordinates), the room component layout
with control points, and embedded ground-truth defect regions with
component labels.  The same parameter set yields byte-identical output.

Scenarios:
  "coexist"  - a broadband reverberation elevation and a narrowband
               component resonance overlap at the same location.
  "boundary" - a resonance defect sits on the shared edge of two
               components (boundary attribution is ambiguous).
  "mixed"    - both of the above plus an extra reverberation anomaly.
"""

import json
import math

import numpy as np

from .constants import (
    MATERIAL_RESONANCE_HZ,
    N_BANDS,
    THIRD_OCTAVE_BANDS_HZ,
)

ROOM_WIDTH_M = 8.0
ROOM_HEIGHT_M = 6.0

# Fixed array->plan transform used to place ledger points in the array
# frame (rotation + translation, no scaling).
_ARRAY_ROT_DEG = 4.0
_ARRAY_TRANSLATE = (12.0, 7.0)


def _array_transform(point):
    theta = math.radians(_ARRAY_ROT_DEG)
    c, s = math.cos(theta), math.sin(theta)
    x, y = point
    return [
        c * x - s * y + _ARRAY_TRANSLATE[0],
        s * x + c * y + _ARRAY_TRANSLATE[1],
    ]


def _default_components():
    return [
        {
            "component_id": "glass_wall_south",
            "material": "glass",
            "polygon": [[0.0, 0.0], [8.0, 0.0], [8.0, 0.3], [0.0, 0.3]],
        },
        {
            "component_id": "gypsum_wall_north",
            "material": "gypsum_board",
            "polygon": [[0.0, 5.7], [8.0, 5.7], [8.0, 6.0], [0.0, 6.0]],
        },
        {
            "component_id": "wood_panel_a",
            "material": "wood_panel",
            "polygon": [[3.0, 1.5], [4.0, 1.5], [4.0, 4.5], [3.0, 4.5]],
        },
        {
            "component_id": "gypsum_panel_b",
            "material": "gypsum_board",
            "polygon": [[4.0, 1.5], [5.0, 1.5], [5.0, 4.5], [4.0, 4.5]],
        },
        {
            "component_id": "steel_duct",
            "material": "steel_panel",
            "polygon": [[1.0, 4.2], [2.5, 4.2], [2.5, 4.7], [1.0, 4.7]],
        },
    ]


def _defects_for_scenario(scenario):
    coexist = [
        {
            "defect_id": "d_rev_coexist",
            "kind": "reverberation",
            "center": [1.75, 4.45],
            "radius": 1.0,
            "amp_db": 6.0,
            "component_labels": [],
        },
        {
            "defect_id": "d_res_coexist",
            "kind": "resonance",
            "center": [1.75, 4.45],
            "radius": 0.8,
            "amp_db": 8.0,
            "component_labels": ["steel_duct"],
        },
    ]
    boundary = [
        {
            "defect_id": "d_res_boundary",
            "kind": "resonance",
            "center": [4.0, 3.0],
            "radius": 0.7,
            "amp_db": 8.0,
            "component_labels": ["wood_panel_a", "gypsum_panel_b"],
        }
    ]
    extra_rev = [
        {
            "defect_id": "d_rev_glass",
            "kind": "reverberation",
            "center": [1.5, 1.15],
            "radius": 0.85,
            "amp_db": 5.0,
            "component_labels": [],
        }
    ]
    if scenario == "coexist":
        return coexist
    if scenario == "boundary":
        return boundary
    if scenario == "mixed":
        return coexist + boundary + extra_rev
    raise ValueError(f"unknown scenario: {scenario}")


def _base_spectrum():
    return np.array(
        [74.0 - 1.1 * i + 1.5 * math.sin(0.7 * i) for i in range(N_BANDS)]
    )


def _resonance_band_index(component_id, components):
    material = next(c["material"] for c in components if c["component_id"] == component_id)
    centre = MATERIAL_RESONANCE_HZ[material]
    return min(range(N_BANDS), key=lambda i: abs(THIRD_OCTAVE_BANDS_HZ[i] - centre))


def generate_survey(
    seed=42,
    room_id="room_a",
    batch_id="batch_001",
    scenario="mixed",
    plan_version="plan_v1",
    inject_offset=None,
):
    """Generate a synthetic survey map.

    inject_offset: optional dict {"point_id": ..., "dx": ..., "dy": ...}
    shifting one ledger point's array-frame position (req 1 fault case).
    """
    rng = np.random.default_rng(seed)
    components = _default_components()
    defects = _defects_for_scenario(scenario)

    for comp in components:
        control_points = []
        for k, corner in enumerate(comp["polygon"]):
            control_points.append(
                {
                    "control_id": f"{comp['component_id']}#c{k}",
                    "plan_xy": [round(float(corner[0]), 6), round(float(corner[1]), 6)],
                    "array_xy": [round(v, 6) for v in _array_transform(corner)],
                }
            )
        comp["control_points"] = control_points

    base = _base_spectrum()
    points = []
    idx = 0
    xs = np.linspace(0.5, ROOM_WIDTH_M - 0.5, 13)
    ys = np.linspace(0.5, ROOM_HEIGHT_M - 0.5, 10)
    for gy in ys:
        for gx in xs:
            px = gx + float(rng.uniform(-0.12, 0.12))
            py = gy + float(rng.uniform(-0.12, 0.12))
            spec = base.copy()
            # Room standing-wave pattern, strongest in the lowest bands.
            standing = 3.0 * math.cos(math.pi * px / ROOM_WIDTH_M) * math.cos(
                2.0 * math.pi * py / ROOM_HEIGHT_M
            )
            for b in range(N_BANDS):
                spec[b] += standing * max(0.0, 1.0 - b / 5.0)
            for defect in defects:
                dx = px - defect["center"][0]
                dy = py - defect["center"][1]
                sigma = defect["radius"] / 1.5
                weight = defect["amp_db"] * math.exp(-(dx * dx + dy * dy) / (2 * sigma * sigma))
                if defect["kind"] == "reverberation":
                    spec += weight  # broadband elevation on every band
                else:
                    centre_idx = _resonance_band_index(
                        defect["component_labels"][0], components
                    )
                    bump = np.exp(-((np.arange(N_BANDS) - centre_idx) / 1.2) ** 2)
                    spec += weight * bump  # narrowband resonance peak
            spec += rng.normal(0.0, 0.25, N_BANDS)
            spl = 10.0 * math.log10(float(np.sum(10.0 ** (spec / 10.0))))
            points.append(
                {
                    "point_id": f"p_{idx:04d}",
                    "plan_xy": [round(px, 6), round(py, 6)],
                    "array_xy": [round(v, 6) for v in _array_transform((px, py))],
                    "spl_db": round(spl, 6),
                    "spectrum_db": [round(float(v), 6) for v in spec],
                }
            )
            idx += 1

    if inject_offset:
        for point in points:
            if point["point_id"] == inject_offset["point_id"]:
                point["array_xy"][0] = round(point["array_xy"][0] + inject_offset["dx"], 6)
                point["array_xy"][1] = round(point["array_xy"][1] + inject_offset["dy"], 6)
                break
        else:
            raise ValueError(f"unknown point_id: {inject_offset['point_id']}")

    truth_defects = []
    for defect in defects:
        cx, cy = defect["center"]
        r = defect["radius"]
        truth_defects.append(
            {
                "defect_id": defect["defect_id"],
                "kind": defect["kind"],
                "center": [cx, cy],
                "radius": r,
                "box": [cx - r, cy - r, cx + r, cy + r],
                "component_labels": list(defect["component_labels"]),
            }
        )

    return {
        "room_id": room_id,
        "batch_id": batch_id,
        "seed": seed,
        "scenario": scenario,
        "plan_version": plan_version,
        "room": {"width": ROOM_WIDTH_M, "height": ROOM_HEIGHT_M},
        "bands_hz": list(THIRD_OCTAVE_BANDS_HZ),
        "components": components,
        "measurement_points": points,
        "ground_truth": {"defects": truth_defects},
    }


def survey_to_bytes(survey):
    """Canonical byte serialization; identical parameters give identical bytes."""
    return json.dumps(survey, sort_keys=True, separators=(",", ":")).encode("utf-8")
