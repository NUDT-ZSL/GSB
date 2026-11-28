"""Analytic 3D geometry: planes, boxes, ray intersection, projection."""

from __future__ import annotations

import numpy as np

EPS = 1e-9


def normalize(vec):
    vec = np.asarray(vec, dtype=np.float64)
    norm = float(np.linalg.norm(vec))
    if norm < EPS:
        raise ValueError("cannot normalize near-zero vector")
    return vec / norm


class Plane:
    __slots__ = ("point", "normal", "color", "reflectivity", "name")

    def __init__(self, point, normal, color, reflectivity, name):
        self.point = np.asarray(point, dtype=np.float64)
        self.normal = normalize(normal)
        self.color = np.asarray(color, dtype=np.float64)
        self.reflectivity = float(reflectivity)
        self.name = str(name)

    def intersect(self, origin, direction):
        denom = float(np.dot(self.normal, direction))
        if abs(denom) < EPS:
            return None
        t = float(np.dot(self.normal, self.point - origin) / denom)
        if t <= EPS:
            return None
        return t


class Box:
    __slots__ = ("bmin", "bmax", "color", "reflectivity", "name")

    def __init__(self, bmin, bmax, color, reflectivity, name):
        self.bmin = np.asarray(bmin, dtype=np.float64)
        self.bmax = np.asarray(bmax, dtype=np.float64)
        self.color = np.asarray(color, dtype=np.float64)
        self.reflectivity = float(reflectivity)
        self.name = str(name)

    def intersect(self, origin, direction):
        tmin = -np.inf
        tmax = np.inf
        hit_axis = 0
        hit_sign = 0.0
        for axis in range(3):
            d = direction[axis]
            o = origin[axis]
            if abs(d) < EPS:
                if o < self.bmin[axis] or o > self.bmax[axis]:
                    return None
                continue
            t1 = (self.bmin[axis] - o) / d
            t2 = (self.bmax[axis] - o) / d
            sign = -1.0
            if t1 > t2:
                t1, t2 = t2, t1
                sign = 1.0
            if t1 > tmin:
                tmin = t1
                hit_axis = axis
                hit_sign = sign
            tmax = min(tmax, t2)
            if tmin > tmax:
                return None
        if tmax <= EPS:
            return None
        if tmin <= EPS:
            return None
        normal = np.zeros(3, dtype=np.float64)
        normal[hit_axis] = hit_sign
        return float(tmin), normal


def build_surfaces(scene):
    surfaces = []
    room = scene["room"]
    rmin = np.asarray(room["min"], dtype=np.float64)
    rmax = np.asarray(room["max"], dtype=np.float64)
    mats = room["materials"]

    def mat(name):
        entry = mats[name]
        return entry["color"], entry["reflectivity"]

    specs = [
        ("floor", [rmin[0], rmin[1], rmin[2]], [0.0, 0.0, 1.0]),
        ("ceiling", [rmin[0], rmin[1], rmax[2]], [0.0, 0.0, -1.0]),
        ("wall_x0", [rmin[0], rmin[1], rmin[2]], [1.0, 0.0, 0.0]),
        ("wall_x1", [rmax[0], rmin[1], rmin[2]], [-1.0, 0.0, 0.0]),
        ("wall_y0", [rmin[0], rmin[1], rmin[2]], [0.0, 1.0, 0.0]),
        ("wall_y1", [rmin[0], rmax[1], rmin[2]], [0.0, -1.0, 0.0]),
    ]
    for name, point, normal in specs:
        color, refl = mat(name)
        surfaces.append(Plane(point, normal, color, refl, name))
    for index, obs in enumerate(scene["obstacles"]):
        color = obs["color"]
        refl = obs["reflectivity"]
        surfaces.append(
            Box(obs["min"], obs["max"], color, refl, "obstacle_%d" % index)
        )
    return surfaces


def ray_scene_intersect(origin, direction, surfaces):
    best_t = None
    best_surface = None
    best_normal = None
    for surface in surfaces:
        result = surface.intersect(origin, direction)
        if result is None:
            continue
        if isinstance(result, tuple):
            t, normal = result
        else:
            t, normal = result, surface.normal
        if best_t is None or t < best_t - EPS:
            best_t = t
            best_surface = surface
            best_normal = normal
    if best_t is None:
        return None
    return best_t, best_surface, best_normal


def reflect(direction, normal):
    direction = np.asarray(direction, dtype=np.float64)
    normal = np.asarray(normal, dtype=np.float64)
    return direction - 2.0 * float(np.dot(direction, normal)) * normal


def look_at_basis(position, target, up):
    position = np.asarray(position, dtype=np.float64)
    forward = normalize(np.asarray(target, dtype=np.float64) - position)
    up = np.asarray(up, dtype=np.float64)
    right = np.cross(forward, up)
    right = normalize(right)
    true_up = np.cross(right, forward)
    return position, right, true_up, forward


def pixel_ray(camera, px, py, width, height):
    """Camera-space ray for pixel center (px + 0.5, py + 0.5)."""
    position, right, up, forward = look_at_basis(
        camera["position"], camera["target"], camera["up"]
    )
    fov = float(camera["fov_y_deg"]) * np.pi / 180.0
    half_h = np.tan(fov * 0.5)
    half_w = half_h * (float(width) / float(height))
    ndc_x = ((px + 0.5) / float(width)) * 2.0 - 1.0
    ndc_y = 1.0 - ((py + 0.5) / float(height)) * 2.0
    direction = forward + ndc_x * half_w * right + ndc_y * half_h * up
    return position, normalize(direction)


def project_point(camera, point, width, height):
    """Project a world point to pixel coordinates. Returns (x, y, depth) or None."""
    position, right, up, forward = look_at_basis(
        camera["position"], camera["target"], camera["up"]
    )
    rel = np.asarray(point, dtype=np.float64) - position
    cx = float(np.dot(rel, right))
    cy = float(np.dot(rel, up))
    cz = float(np.dot(rel, forward))
    if cz <= EPS:
        return None
    fov = float(camera["fov_y_deg"]) * np.pi / 180.0
    half_h = np.tan(fov * 0.5)
    half_w = half_h * (float(width) / float(height))
    ndc_x = cx / (cz * half_w)
    ndc_y = cy / (cz * half_h)
    x = (ndc_x + 1.0) * 0.5 * float(width)
    y = (1.0 - ndc_y) * 0.5 * float(height)
    return x, y, cz
