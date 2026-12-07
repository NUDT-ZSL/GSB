"""Per-view incident-light derivation from showcase geometry.

For every view and every lamp we derive, from pure geometry:
  * the incident direction unit vector (artefact centre -> lamp),
  * the relative illuminance in lux (inverse-square from the 1 m
    reference measurement),
  * the colour-temperature weight used in synthesis.

A lamp is invalid for a view when its measurement record is missing or
when it falls on the back side of the relief (dot(dir, mean normal) <= 0).
"""

import numpy as np

from .sample import cct_to_rgb


def derive_view_lights(sample, view_name):
    """Return the two-lamp parameter table for one view."""
    centre = sample["points"].mean(axis=0)
    mean_normal = sample["normals"].mean(axis=0)
    mean_normal /= np.linalg.norm(mean_normal)

    table = []
    for lamp_name, lamp in sorted(sample["lamps"].items()):
        rec = sample["measurements"].get((view_name, lamp_name))
        to_lamp = lamp["pos"] - centre
        dist = float(np.linalg.norm(to_lamp))
        direction = to_lamp / dist
        entry = {
            "view": view_name,
            "lamp": lamp_name,
            "lamp_pos": lamp["pos"].tolist(),
            "direction": direction.tolist(),
            "distance_m": dist,
            "valid": True,
            "reason": "",
        }
        if rec is None:
            entry.update(valid=False, reason="missing measurement record",
                         lux=0.0, cct=None, cct_weight=[0.0, 0.0, 0.0])
        else:
            lux = rec["lux_1m"] * (rec["ref_dist"] / dist) ** 2
            entry.update(lux=float(lux), cct=rec["cct"],
                         cct_weight=cct_to_rgb(rec["cct"]).tolist())
            if float(direction @ mean_normal) <= 0.0:
                entry.update(valid=False, reason="lamp on back side of relief")
        table.append(entry)
    return table
