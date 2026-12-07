"""Main relighting synthesis (directional-light / irradiance model).

For every pixel:  L = albedo * sum_lights  w_cct * E * (n . l)
                       + sum_lights  w_cct * E * ks * (n . h)^s
with h the Blinn half vector and v the per-pixel view direction recovered
from the camera pose and the surface-point index map.
"""

import numpy as np

SPEC_STRENGTH = 0.55
SHININESS = 42.0


def relight(normal_map, index_map, mask, points, cam_pos, light_table,
            albedo):
    """Main implementation.  Returns (rgb image, ledger rows)."""
    size = normal_map.shape[0]
    flat_idx = index_map.reshape(-1)
    pix_points = points[np.clip(flat_idx, 0, None)]          # (H*W, 3)
    view_dir = cam_pos - pix_points
    view_dir /= np.linalg.norm(view_dir, axis=1, keepdims=True)
    nrm = normal_map.reshape(-1, 3)

    diffuse = np.zeros((flat_idx.shape[0], 3))
    specular = np.zeros((flat_idx.shape[0], 3))
    ledger = []
    for entry in light_table:
        if not entry["valid"]:
            ledger.append({
                "view": entry["view"],
                "lamp": entry["lamp"],
                "direction": entry["direction"],
                "lux": 0.0,
                "cct": entry["cct"],
                "cct_weight": entry["cct_weight"],
                "n_pixels": 0,
                "status": f"invalid: {entry['reason']}",
            })
            continue
        ldir = np.asarray(entry["direction"])
        ndl = np.maximum(0.0, nrm @ ldir)
        half = ldir + view_dir
        half /= np.linalg.norm(half, axis=1, keepdims=True)
        ndh = np.maximum(0.0, np.einsum("ij,ij->i", nrm, half))
        w = np.asarray(entry["cct_weight"])
        e = entry["lux"]
        diffuse += e * w * ndl[:, None]
        specular += e * w * (SPEC_STRENGTH * ndh[:, None] ** SHININESS)
        ledger.append({
            "view": entry["view"],
            "lamp": entry["lamp"],
            "direction": entry["direction"],
            "lux": entry["lux"],
            "cct": entry["cct"],
            "cct_weight": entry["cct_weight"],
            "n_pixels": int(np.count_nonzero(
                (ndl > 0) & mask.reshape(-1))),
            "status": "ok",
        })

    # Dielectric model: diffuse is modulated by albedo, specular is not.
    rgb = albedo.reshape(-1, 1) * diffuse + specular
    rgb = rgb.reshape(size, size, 3)
    rgb[~mask] = 0.0
    return rgb, ledger
