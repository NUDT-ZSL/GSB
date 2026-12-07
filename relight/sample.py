"""Fixed-seed synthetic sample generator.

Produces, fully offline and deterministically:
  * the bronze relief surface (heightfield -> world points + true normals),
  * two lamp configurations ("before": central lamp positions,
    "after": two side-upper spotlights that make the image-space shadow
    directions flip between the oblique views),
  * per-view camera poses / intrinsics,
  * per-view acquired images rendered with the TRUE lamps (the physical
    world) plus light texture noise,
  * per-view world-space normal maps and surface-point index maps,
  * embedded ground truth: true lamp world positions, per-view true
    incident directions, true shadow directions and true highlight
    centroids.

The "after" plan additionally simulates a missing lux/cct measurement
record for lamp B in the "right" view, so the pipeline must mark that
lamp invalid for that view and fall back to single-lamp synthesis.
"""

import numpy as np

from . import geometry
from .metrics import highlight_centroid, shadow_direction

SEED = 20261208

SHOWCASE = {"width": 1.20, "height": 0.90, "depth": 0.80}  # metres

# Lamp world positions per plan.  Lamps are above the relief, slightly in
# front of the backboard (z > 0).
PLANS = {
    "before": {
        "description": "central lamp positions (pre-change)",
        "lamps": {
            "A": {"pos": (-0.10, 0.55, 0.55), "cct": 4000.0, "lux_1m": 1800.0},
            "B": {"pos": (0.10, 0.55, 0.55), "cct": 4000.0, "lux_1m": 1800.0},
        },
        "missing_records": set(),
    },
    "after": {
        "description": "two side-upper spotlights (post-change, shadow flip)",
        "lamps": {
            "A": {"pos": (-0.55, 0.30, 0.60), "cct": 3000.0, "lux_1m": 2600.0},
            "B": {"pos": (0.55, 0.30, 0.60), "cct": 5600.0, "lux_1m": 2400.0},
        },
        # (view, lamp) pairs whose measurement record is missing.
        "missing_records": {("right", "B")},
    },
}

BRONZE_RGB = np.array([0.72, 0.53, 0.30])
SPEC_STRENGTH = 0.55
SHININESS = 42.0


def _texture(seed, n):
    """Low-frequency + fine grain albedo texture in [0.9, 1.1]."""
    rng = np.random.RandomState(seed)
    coarse = rng.rand(7, 7)
    tex = np.kron(coarse, np.ones((n // 7 + 1, n // 7 + 1)))[:n, :n]
    tex = (tex - tex.mean()) / (tex.std() + 1e-9)
    fine = rng.rand(n, n) - 0.5
    t = 1.0 + 0.012 * tex + 0.008 * fine
    return np.clip(t, 0.85, 1.15)


def _true_shading(points, normals, cam_pos, lamps, albedo, centre):
    """The physical 'world' render with the true lamps (Blinn-Phong).

    Lamps are far enough from the relief that the world itself is well
    described by directional lights: every surface point sees the same
    incident direction (artefact centre -> lamp) and the same
    inverse-square illuminance evaluated at the centre distance.
    """
    rgb = np.zeros((points.shape[0], 3))
    for lamp in lamps.values():
        to_lamp = lamp["pos"] - centre
        dist = np.linalg.norm(to_lamp)
        ldir = to_lamp / dist
        illum = lamp["lux_1m"] / dist ** 2
        ndl = np.maximum(0.0, normals @ ldir)[:, None]
        view = cam_pos - points
        view /= np.linalg.norm(view, axis=1, keepdims=True)
        half = ldir + view
        half /= np.linalg.norm(half, axis=1, keepdims=True)
        ndh = np.maximum(0.0, np.sum(normals * half, axis=1, keepdims=True))
        spec = SPEC_STRENGTH * ndh ** SHININESS
        wrgb = cct_to_rgb(lamp["cct"])
        rgb += illum * wrgb * (albedo * ndl + spec)
    return rgb


def cct_to_rgb(cct):
    """Tanner-Helland style black-body approximation, normalised to max 1."""
    t = np.clip(cct, 1000.0, 12000.0) / 100.0
    if t <= 66.0:
        r = 255.0
        g = 99.4708025861 * np.log(t) - 161.1195681661
        b = 0.0 if t <= 19.0 else 138.5177312231 * np.log(t - 10.0) - 305.0447927307
    else:
        r = 329.698727446 * (t - 60.0) ** -0.1332047592
        g = 288.1221695283 * (t - 60.0) ** -0.0755148492
        b = 255.0
    rgb = np.clip(np.array([r, g, b]) / 255.0, 0.0, 1.0)
    return rgb / rgb.max()


def generate(plan_id):
    """Generate the full deterministic sample for one plan."""
    if plan_id not in PLANS:
        raise ValueError(f"unknown plan {plan_id!r}")
    plan = PLANS[plan_id]
    points, normals, _height = geometry.make_heightfield()
    albedo = _texture(SEED, geometry.GRID_N).reshape(-1, 1) * BRONZE_RGB

    lamps = {name: {"pos": np.array(spec["pos"], dtype=float),
                    "cct": spec["cct"], "lux_1m": spec["lux_1m"]}
             for name, spec in plan["lamps"].items()}

    centre = points.mean(axis=0)
    views = {}
    for view_name, yaw in geometry.VIEW_DEFS:
        cam = geometry.make_camera(yaw)
        rgb = _true_shading(points, normals, cam["pos"], lamps, albedo,
                            centre)
        img, nrm_map, idx_map, mask = geometry.render_view(
            cam, points, rgb, normals)
        views[view_name] = {
            "camera": cam,
            "image": img,
            "normal_map": nrm_map,
            "index_map": idx_map,
            "mask": mask,
        }

    # Measurement records: per (view, lamp); the "after" plan drops one.
    measurements = {}
    for view_name in views:
        for lamp_name, lamp in lamps.items():
            if (view_name, lamp_name) in plan["missing_records"]:
                continue
            measurements[(view_name, lamp_name)] = {
                "lux_1m": lamp["lux_1m"],
                "cct": lamp["cct"],
                "ref_dist": 1.0,
            }

    # Embedded ground truth, computed from the true-light renders.
    truth = {"lamp_pos": {k: v["pos"].tolist() for k, v in lamps.items()},
             "views": {}}
    for view_name, view in views.items():
        lum = view["image"].mean(axis=2)
        m = view["mask"]
        truth["views"][view_name] = {
            "light_dirs": {
                k: ((v["pos"] - centre)
                    / np.linalg.norm(v["pos"] - centre)).tolist()
                for k, v in lamps.items()
            },
            "shadow_dir_xy": shadow_direction(lum, m).tolist(),
            "highlight_centroid_xy": highlight_centroid(lum, m).tolist(),
        }

    return {
        "seed": SEED,
        "plan_id": plan_id,
        "description": plan["description"],
        "showcase": SHOWCASE,
        "points": points,
        "normals": normals,
        "lamps": lamps,
        "measurements": measurements,
        "views": views,
        "truth": truth,
    }

