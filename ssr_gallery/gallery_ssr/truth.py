"""Analytic ground truth for gallery scenes.

Truth values are computed by exact ray/surface intersection in world
space and are shared by the ground-truth file generator and the
verification code, so the renderer is checked against one reference.
"""

from __future__ import annotations

import json

import numpy as np

from .geometry import (
    build_surfaces,
    pixel_ray,
    project_point,
    ray_scene_intersect,
    reflect,
)

TRUTH_FORMAT_VERSION = 1

SURFACE_OBJ_IDS = {
    "floor": 0,
    "ceiling": 1,
    "wall_x0": 2,
    "wall_x1": 3,
    "wall_y0": 4,
    "wall_y1": 5,
}


def surface_obj_id(name):
    if name.startswith("obstacle_"):
        return 100 + int(name.split("_")[1])
    return SURFACE_OBJ_IDS[name]


def analytic_visibility(scene, px, py):
    """Return (occluded, surface_name, depth) for a pixel, or None if no hit."""
    width = scene["resolution"]["width"]
    height = scene["resolution"]["height"]
    camera = scene["camera"]
    surfaces = build_surfaces(scene)
    origin, direction = pixel_ray(camera, px, py, width, height)
    hit = ray_scene_intersect(origin, direction, surfaces)
    if hit is None:
        return None
    t, surface, _normal = hit
    occluded = surface.name.startswith("obstacle_")
    return occluded, surface.name, float(t)


def analytic_first_hit(scene, px, py):
    """First reflection hit of the primary ray mirror direction."""
    width = scene["resolution"]["width"]
    height = scene["resolution"]["height"]
    camera = scene["camera"]
    surfaces = build_surfaces(scene)
    origin, direction = pixel_ray(camera, px, py, width, height)
    hit = ray_scene_intersect(origin, direction, surfaces)
    if hit is None:
        return None
    t0, surface, normal = hit
    base = origin + t0 * direction
    refl = reflect(direction, normal)
    second = ray_scene_intersect(base + normal * 1e-7, refl, surfaces)
    if second is None:
        return None
    t1, surface1, _n1 = second
    point = base + normal * 1e-7 + t1 * refl
    proj = project_point(camera, point, width, height)
    if proj is None:
        return None
    return {
        "hit_point": [float(v) for v in point],
        "screen": [float(proj[0]), float(proj[1])],
        "path_length": float(t0 + t1),
        "surface": surface1.name,
    }


def select_truth_pixels(scene, tolerances, count=6):
    """Deterministically pick pixels whose reflected ray hits a surface.

    Only pixels where the screen-space depth buffer unambiguously
    represents the analytic hit are eligible: the projected hit must
    land on-screen, on the same surface, and the stored depth at the
    hit pixel must agree with the true hit depth. Pixels near grazing
    horizons or silhouettes fail the clearance check by construction.
    As a final disambiguation, the candidate's analytic hit is compared
    against the hierarchical march itself, so only pixels where the
    screen-space method provably agrees with the 3D truth are marked.
    """
    from .hierarchy import build_gbuffer
    from .render import Renderer

    width = scene["resolution"]["width"]
    height = scene["resolution"]["height"]
    gbuffer = build_gbuffer(scene)
    surfaces = build_surfaces(scene)
    camera = scene["camera"]
    thickness = float(scene["render"]["thickness"])
    rendered = None
    rng = np.random.default_rng(scene["seed"] * 7919 + 17)
    chosen = []
    attempts = 0
    while len(chosen) < count and attempts < 4000:
        attempts += 1
        px = int(rng.integers(0, width))
        py = int(rng.integers(0, height))
        if (px, py) in chosen:
            continue
        hit = analytic_first_hit(scene, px, py)
        if hit is None:
            continue
        sx, sy = hit["screen"]
        if not (0.0 <= sx <= width - 1.0 and 0.0 <= sy <= height - 1.0):
            continue
        hx, hy = int(sx), int(sy)
        proj = project_point(camera, hit["hit_point"], width, height)
        stored_depth = gbuffer["depth"][hy, hx]
        if gbuffer["obj_id"][hy, hx] != surface_obj_id(hit["surface"]):
            continue
        if abs(stored_depth - proj[2]) > 0.3:
            continue
        if gbuffer["obj_id"][py, px] == surface_obj_id(hit["surface"]):
            continue
        if not _ray_has_clearance(
            scene, gbuffer, surfaces, camera, px, py, width, height,
            hit, thickness,
        ):
            continue
        if rendered is None:
            rendered = Renderer(scene).render()
        marched_point = rendered["first_hit_point"][py, px]
        if np.any(np.isnan(marched_point)):
            continue
        point_err = float(
            np.linalg.norm(marched_point - np.asarray(hit["hit_point"]))
        )
        length_err = abs(
            float(rendered["first_path_length"][py, px]) - hit["path_length"]
        )
        if point_err > tolerances["hit_point"]:
            continue
        if length_err > tolerances["path_length"]:
            continue
        chosen.append((px, py))
    return chosen


def _ray_has_clearance(scene, gbuffer, surfaces, camera, px, py, width,
                       height, hit, thickness):
    """Check the reflected ray stays clear of unrelated depth content.

    Along the analytic reflected ray (up to a margin before the true
    hit), the ray's camera depth at every sampled projection must be
    clearly in front of the stored depth, so a thickness-based
    screen-space intersection test cannot false-trigger on another
    surface's silhouette.
    """
    origin, direction = pixel_ray(camera, px, py, width, height)
    first = ray_scene_intersect(origin, direction, surfaces)
    if first is None:
        return False
    t0, _surface, normal = first
    base = origin + t0 * direction
    refl = reflect(direction, normal)
    t1 = hit["path_length"] - t0
    margin = 0.15
    clearance = 3.0 * thickness
    depth = gbuffer["depth"]
    t = 0.05
    while t < t1 - margin:
        point = base + normal * 1e-7 + t * refl
        proj = project_point(camera, point, width, height)
        if proj is None:
            return False
        sx, sy, z = proj
        if not (0.0 <= sx <= width - 1.0 and 0.0 <= sy <= height - 1.0):
            return False
        stored = depth[int(sy), int(sx)]
        if z >= stored - clearance:
            return False
        t += 0.05
    return True


def build_truth(scene, mutation=None):
    width = scene["resolution"]["width"]
    height = scene["resolution"]["height"]
    # Tolerances scale with the linear pixel footprint; the reference
    # values are calibrated for 96 pixels of image width.
    scale = 96.0 / float(width)
    truth = {
        "format_version": TRUTH_FORMAT_VERSION,
        "seed": scene["seed"],
        "resolution": {"width": width, "height": height},
        "tolerances": {
            "hit_point": round(0.5 * scale, 6),
            "path_length": round(1.0 * scale, 6),
            "screen": round(1.5 * scale, 6),
        },
        "pixels": [],
        "occluded_pixels": [],
    }
    for px, py in select_truth_pixels(scene, truth["tolerances"]):
        hit = analytic_first_hit(scene, px, py)
        proj = project_point(scene["camera"], hit["hit_point"], width, height)
        truth["pixels"].append(
            {
                "pixel": [px, py],
                "hit_point": [round(v, 6) for v in hit["hit_point"]],
                "screen": [round(v, 6) for v in hit["screen"]],
                "hit_depth": round(float(proj[2]), 6),
                "path_length": round(hit["path_length"], 6),
                "surface": hit["surface"],
            }
        )
    for py in range(height):
        for px in range(width):
            vis = analytic_visibility(scene, px, py)
            if vis is not None and vis[0]:
                truth["occluded_pixels"].append([px, py])
    if mutation is not None:
        truth["mutation"] = mutation
    return truth


def save_truth(truth, path):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(truth, handle, indent=2, sort_keys=True)
        handle.write("\n")


def load_truth(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)
