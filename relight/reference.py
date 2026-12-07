"""Independent directional-light reference implementation.

This module deliberately shares NO code with `lights.py` / `synth.py`.
It consumes the already-derived per-view light parameter table and the
per-view normal map, and recomputes diffuse + specular shading with a
classic Phong reflect-vector formulation (main implementation uses the
Blinn half vector), so that derivation bias and synthesis bias can be
told apart.
"""

import numpy as np

KS = 0.55
EXP = 42.0


def reference_render(normal_map, index_map, mask, points, cam_pos,
                     light_table, albedo):
    """Return the reference brightness (luminance) map, shape (H, W)."""
    h, w = normal_map.shape[:2]
    nrm = normal_map.astype(np.float64)
    diffuse = np.zeros((h, w), dtype=np.float64)
    specular = np.zeros((h, w), dtype=np.float64)

    # Per-pixel view direction from the camera position through the
    # back-projected surface point.
    surf = points[np.clip(index_map, 0, None)]
    vdir = cam_pos[None, None, :] - surf
    vdir /= np.linalg.norm(vdir, axis=2, keepdims=True)

    for lamp in light_table:
        if not lamp["valid"]:
            continue
        l = np.array(lamp["direction"], dtype=np.float64)
        l = l / np.linalg.norm(l)
        cosi = np.sum(nrm * l, axis=2)
        cosi = np.clip(cosi, 0.0, None)
        # Phong reflect vector r = 2 (n.l) n - l
        refl = 2.0 * cosi[..., None] * nrm - l
        rv = np.clip(np.sum(refl * vdir, axis=2), 0.0, None)
        weight = float(np.mean(lamp["cct_weight"]))
        diffuse += lamp["lux"] * weight * cosi
        specular += lamp["lux"] * weight * KS * rv ** EXP

    out = albedo * diffuse + specular
    out[~mask] = 0.0
    return out
