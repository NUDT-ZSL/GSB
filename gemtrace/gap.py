"""Gap leakage synthesis and occlusion visibility.

Three layers are provided:

* :func:`build_seat_mesh` / :func:`build_prong_meshes` construct the setting
  metal (annular seat + oriented claw boxes) as deterministic triangle soup;
* :func:`analyze_main_gap` casts camera-directed visibility rays on an
  azimuth x height grid in the gem/seat clearance and synthesises leak cells;
* :func:`hand_derive_fixture` is the independent 3D slab interval derivation
  for the two hand-constructed width fixtures; the kernel ray tester must
  reproduce its binary leak regions cell by cell.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from .geom import Mesh, intersect_rays, mesh_from_dict
from .optics import normalize


# ---------------------------------------------------------------------------
# Metal geometry factories
# ---------------------------------------------------------------------------

def _box_corners(center: np.ndarray, axes: np.ndarray, half: np.ndarray) -> np.ndarray:
    center = np.asarray(center, dtype=np.float64)
    axes = np.asarray(axes, dtype=np.float64)
    half = np.asarray(half, dtype=np.float64)
    corners = []
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                corners.append(center + axes[0] * (sx * half[0])
                                + axes[1] * (sy * half[1]) + axes[2] * (sz * half[2]))
    return np.asarray(corners)


def box_mesh_dict(box_id: str, center: Sequence_float, axes: Sequence_axes,
                  half: Sequence_float, facet_prefix: str, group: str = "metal_box") -> dict[str, Any]:
    """Axis/oriented box as a per-face-vertex triangle soup with outward normals."""
    center_a = np.asarray(center, dtype=np.float64)
    axes_a = np.asarray(axes, dtype=np.float64)
    half_a = np.asarray(half, dtype=np.float64)
    corners = _box_corners(center_a, axes_a, half_a)
    # corner index layout: index = (sx_i<<2)|(sy_i<<1)|sz_i with signs order (-,-,-),(-,-,+),...
    def c(sx: int, sy: int, sz: int) -> int:
        return ((0 if sx < 0 else 1) << 2) | ((0 if sy < 0 else 1) << 1) | (0 if sz < 0 else 1)
    quads = [
        (c(1, -1, -1), c(1, 1, -1), c(1, 1, 1), c(1, -1, 1)),   # +axis0
        (c(-1, -1, -1), c(-1, -1, 1), c(-1, 1, 1), c(-1, 1, -1)),  # -axis0
        (c(-1, 1, -1), c(-1, 1, 1), c(1, 1, 1), c(1, 1, -1)),   # +axis1
        (c(-1, -1, -1), c(1, -1, -1), c(1, -1, 1), c(-1, -1, 1)),  # -axis1
        (c(-1, -1, 1), c(1, -1, 1), c(1, 1, 1), c(-1, 1, 1)),   # +axis2
        (c(-1, -1, -1), c(-1, 1, -1), c(1, 1, -1), c(1, -1, -1)),  # -axis2
    ]
    vertices: list[list[float]] = []
    faces: list[list[int]] = []
    facet_ids: list[str] = []
    groups: list[str] = []
    normals: list[list[float]] = []
    tri_id = 0
    for qi, quad in enumerate(quads):
        a, b, cc, d = quad
        for tri in ((a, b, cc), (a, cc, d)):
            pts = corners[list(tri)]
            base = len(vertices)
            vertices.extend(pts.tolist())
            faces.append([base, base + 1, base + 2])
            fid = f"{facet_prefix}{box_id}__T{tri_id:02d}"
            facet_ids.append(fid)
            groups.append(group)
            n = normalize(np.cross(pts[1] - pts[0], pts[2] - pts[0]))
            face_center = pts.mean(axis=0)
            outward = face_center - center_a
            if float(np.dot(n, outward)) < 0:
                n = -n
            normals.append(n.tolist())
            tri_id += 1
    return {
        "schema": "gemtrace.mesh/v1", "name": f"box_{box_id}", "unit": "mm",
        "length_scale_to_mm": 1.0, "vertices": vertices, "faces": faces,
        "facet_ids": facet_ids, "groups": groups, "normals": normals,
    }


# typing aliases kept simple at runtime
Sequence_float = Any
Sequence_axes = Any


def build_seat_mesh_dict(r_gem: float, gap: float, n_seg: int = 48,
                         z_bottom: float = -1.15, z_top: float = 0.72,
                         thickness: float = 0.95, prefix: str = "MS") -> dict[str, Any]:
    """Annular metal seat/collet around the girdle.

    Inner radius is ``r_gem + gap``; the ring spans ``z_bottom..z_top`` with
    radial thickness ``thickness``.  All faces are per-face triangles with
    outward-from-metal-solid winding (inner wall normals point toward axis).
    """
    r_in = r_gem + gap
    r_out = r_in + thickness
    verts: list[list[float]] = []
    faces: list[list[int]] = []
    fids: list[str] = []
    groups: list[str] = []
    normals: list[list[float]] = []
    tid = 0

    def add_tri(points: np.ndarray, normal_hint: np.ndarray, group: str) -> None:
        nonlocal tid
        n = normalize(np.cross(points[1] - points[0], points[2] - points[0]))
        if float(np.dot(n, normal_hint)) < 0:
            n = -n
        base = len(verts)
        verts.extend(points.tolist())
        faces.append([base, base + 1, base + 2])
        fids.append(f"{prefix}{tid:04d}")
        groups.append(group)
        normals.append(n.tolist())
        tid += 1

    def ring(r: float, z: float) -> np.ndarray:
        return np.array([[r * math.cos(2 * math.pi * i / n_seg),
                           r * math.sin(2 * math.pi * i / n_seg), z] for i in range(n_seg)])

    ib = ring(r_in, z_bottom)
    it = ring(r_in, z_top)
    ob = ring(r_out, z_bottom)
    ot = ring(r_out, z_top)
    for i in range(n_seg):
        j = (i + 1) % n_seg
        phi_mid = 2 * math.pi * (i + 0.5) / n_seg
        radial = np.array([math.cos(phi_mid), math.sin(phi_mid), 0.0])
        # outer wall (normal +radial)
        add_tri(np.array([ob[i], ob[j], ot[j]]), radial, "seat_outer_wall")
        add_tri(np.array([ob[i], ot[j], ot[i]]), radial, "seat_outer_wall")
        # inner wall of the metal solid (normal -radial, toward the gap)
        add_tri(np.array([ib[i], it[j], ib[j]]), -radial, "seat_inner_wall")
        add_tri(np.array([ib[i], it[i], it[j]]), -radial, "seat_inner_wall")
        # top annulus (normal +z)
        add_tri(np.array([it[i], ot[i], ot[j]]), np.array([0.0, 0.0, 1.0]), "seat_top_ring")
        add_tri(np.array([it[i], ot[j], it[j]]), np.array([0.0, 0.0, 1.0]), "seat_top_ring")
        # bottom annulus (normal -z)
        add_tri(np.array([ib[i], ob[j], ob[i]]), np.array([0.0, 0.0, -1.0]), "seat_bottom_ring")
        add_tri(np.array([ib[i], ib[j], ob[j]]), np.array([0.0, 0.0, -1.0]), "seat_bottom_ring")
    return {
        "schema": "gemtrace.mesh/v1", "name": "metal_seat", "unit": "mm",
        "length_scale_to_mm": 1.0, "vertices": verts, "faces": faces,
        "facet_ids": fids, "groups": groups, "normals": normals,
        "seat_spec": {"r_gem": r_gem, "gap": gap, "r_inner": r_in, "r_outer": r_out,
                      "z_bottom": z_bottom, "z_top": z_top, "n_seg": n_seg},
    }


def prong_box_spec(phi_deg: float, r_center: float = 5.05, z_center: float = 0.95,
                   half_radial: float = 0.55, half_tangent: float = 0.30,
                   half_z: float = 0.85) -> dict[str, Any]:
    phi = math.radians(phi_deg)
    er = np.array([math.cos(phi), math.sin(phi), 0.0])
    et = np.array([-math.sin(phi), math.cos(phi), 0.0])
    ez = np.array([0.0, 0.0, 1.0])
    return {
        "id": f"prong_{int(round(phi_deg)):03d}",
        "phi_deg": phi_deg,
        "center": (er * r_center + ez * z_center).tolist(),
        "axes": [er.tolist(), et.tolist(), ez.tolist()],
        "half": [half_radial, half_tangent, half_z],
    }


def prong_mesh_dict(spec: dict[str, Any]) -> dict[str, Any]:
    return box_mesh_dict(spec["id"], spec["center"], spec["axes"], spec["half"],
                         facet_prefix="MP", group="metal_prong")


def combine_mesh_dicts(parts: list[dict[str, Any]], name: str = "metal_setting") -> dict[str, Any]:
    vertices: list[list[float]] = []
    faces: list[list[int]] = []
    fids: list[str] = []
    groups: list[str] = []
    normals: list[list[float]] = []
    for part in parts:
        offset = len(vertices)
        vertices.extend(part["vertices"])
        for f, fid, g, n in zip(part["faces"], part["facet_ids"], part["groups"], part["normals"]):
            faces.append([int(f[0]) + offset, int(f[1]) + offset, int(f[2]) + offset])
            fids.append(fid)
            groups.append(g)
            normals.append(n)
    return {"schema": "gemtrace.mesh/v1", "name": name, "unit": "mm",
            "length_scale_to_mm": 1.0, "vertices": vertices, "faces": faces,
            "facet_ids": fids, "groups": groups, "normals": normals}


def point_in_oriented_box(p: np.ndarray, spec: dict[str, Any], tol: float = 1e-9) -> bool:
    p = np.asarray(p, dtype=np.float64)
    c = np.asarray(spec["center"], dtype=np.float64)
    axes = np.asarray(spec["axes"], dtype=np.float64)
    half = np.asarray(spec["half"], dtype=np.float64)
    rel = p - c
    for k in range(3):
        if abs(float(np.dot(rel, axes[k]))) > half[k] + tol:
            return False
    return True


# ---------------------------------------------------------------------------
# Hand-derived fixture occlusion (independent slab interval arithmetic)
# ---------------------------------------------------------------------------

def slab_ray_box(origin: np.ndarray, direction: np.ndarray, box: dict[str, float],
                 t_min: float = 1e-9) -> float | None:
    """Exact 3D slab intersection for an axis-aligned box with x/y/z bounds."""
    o = np.asarray(origin, dtype=np.float64)
    d = np.asarray(direction, dtype=np.float64)
    t_near = -np.inf
    t_far = np.inf
    for axis, lo_key, hi_key in (("x", "x_min", "x_max"),
                                 ("y", "y_min", "y_max"),
                                 ("z", "z_min", "z_max")):
        lo = float(box[lo_key])
        hi = float(box[hi_key])
        oa = float(o["xyz".index(axis)])
        da = float(d["xyz".index(axis)])
        if abs(da) < 1e-15:
            if oa < lo - 1e-12 or oa > hi + 1e-12:
                return None
            continue
        t1 = (lo - oa) / da
        t2 = (hi - oa) / da
        if t1 > t2:
            t1, t2 = t2, t1
        t_near = max(t_near, t1)
        t_far = min(t_far, t2)
    enter = max(t_near, t_min)
    if t_far >= enter and t_far >= 0.0:
        return float(enter)
    return None


def fixture_grid_centers(spec: dict[str, Any]) -> list[dict[str, float]]:
    grid = spec["grid"]
    n_z = int(grid["n_z"])
    z_min = float(grid["z_min"])
    z_max = float(grid["z_max"])
    step = (z_max - z_min) / n_z
    r_cell = float(spec["r_gem"]) + float(spec["width_mm"]) * float(spec.get("cell_radial_fraction", 0.5))
    phi = math.radians(float(grid.get("phi_deg", 0.0)))
    cells = []
    for k in range(n_z):
        zc = z_min + (k + 0.5) * step
        cells.append({"z_bin": k, "z": zc, "phi_deg": float(grid.get("phi_deg", 0.0)),
                      "position": [r_cell * math.cos(phi), r_cell * math.sin(phi), zc],
                      "r_cell": r_cell})
    return cells


def hand_derive_fixture(spec: dict[str, Any]) -> dict[str, Any]:
    """Hand derivation: per-cell slab occlusion along the fixed view direction."""
    view = normalize(np.asarray(spec["view_dir"], dtype=np.float64))
    cells_out = []
    for cell in fixture_grid_centers(spec):
        p = np.asarray(cell["position"], dtype=np.float64)
        blocked_by = None
        hit_t = None
        for box in spec["boxes"]:
            t = slab_ray_box(p, view, box)
            if t is not None and (hit_t is None or t < hit_t):
                blocked_by = box["id"]
                hit_t = t
        visible = blocked_by is None
        cells_out.append({
            "z_bin": cell["z_bin"], "z": cell["z"],
            "position": cell["position"], "visible": visible,
            "blocked_by": blocked_by, "hand_hit_t": hit_t,
            "basis": ("no slab interval overlap with any metal box" if visible
                      else f"ray intersects {blocked_by} at t={hit_t:.9f} via slab intervals"),
        })
    visible_zs = [c["z"] for c in cells_out if c["visible"]]
    return {
        "fixture_id": spec["id"], "width_mm": float(spec["width_mm"]),
        "view_dir": view.tolist(),
        "method": "independent 3D slab interval arithmetic (hand derivation)",
        "n_cells": len(cells_out),
        "visible_z_centers": visible_zs,
        "visible_z_bins": [c["z_bin"] for c in cells_out if c["visible"]],
        "blocked_z_bins": [c["z_bin"] for c in cells_out if not c["visible"]],
        "cells": cells_out,
    }


def run_fixture_kernel(spec: dict[str, Any]) -> dict[str, Any]:
    """Run the ray/triangle occlusion kernel on the same hand-built boxes."""
    mesh_dict = combine_mesh_dicts([box_mesh_dict(b["id"], b["center"], b["axes"], b["half"],
                                                  facet_prefix="FX", group="fixture_metal")
                                    if "axes" in b else _axis_box_dict(b)
                                    for b in spec["boxes"]], name=f"fixture_{spec['id']}")
    mesh = mesh_from_dict(mesh_dict)
    from .geom import validate_or_raise
    validate_or_raise(mesh)
    cells = fixture_grid_centers(spec)
    origins = np.asarray([c["position"] for c in cells], dtype=np.float64)
    view = normalize(np.asarray(spec["view_dir"], dtype=np.float64))
    dirs = np.repeat(view[None, :], len(cells), axis=0)
    hit = intersect_rays(origins, dirs, mesh.tri_verts)
    face_to_box = [fid.split("__T")[0].replace("FX", "", 1) for fid in mesh.facet_ids]
    # facet ids look like FX<boxid>__T..; recover box id by stripping FX prefix
    face_to_box = [fid[2:].split("__T")[0] for fid in mesh.facet_ids]
    kernel_cells = []
    for k, cell in enumerate(cells):
        if bool(hit["hit"][k]):
            blocked = face_to_box[int(hit["face"][k])]
            visible = False
        else:
            blocked = None
            visible = True
        kernel_cells.append({"z_bin": cell["z_bin"], "z": cell["z"], "visible": visible,
                             "blocked_by": blocked, "kernel_hit_t": float(hit["t"][k]) if visible is False else None})
    hand = hand_derive_fixture(spec)
    mismatches = []
    for kc, hc in zip(kernel_cells, hand["cells"]):
        if bool(kc["visible"]) != bool(hc["visible"]):
            mismatches.append({"z_bin": kc["z_bin"], "kernel_visible": kc["visible"],
                               "hand_visible": hc["visible"], "z": kc["z"]})
        elif kc["blocked_by"] != hc["blocked_by"] and kc["blocked_by"] is not None:
            mismatches.append({"z_bin": kc["z_bin"], "kind": "blocker_id",
                               "kernel": kc["blocked_by"], "hand": hc["blocked_by"]})
    return {
        "fixture_id": spec["id"], "width_mm": float(spec["width_mm"]),
        "kernel_cells": kernel_cells,
        "hand": hand,
        "matches_hand": len(mismatches) == 0,
        "mismatches": mismatches,
        "n_visible_kernel": sum(1 for c in kernel_cells if c["visible"]),
        "n_visible_hand": len(hand["visible_z_bins"]),
    }


def _axis_box_dict(b: dict[str, Any]) -> dict[str, Any]:
    center = [(b["x_min"] + b["x_max"]) / 2, (b["y_min"] + b["y_max"]) / 2,
              (b["z_min"] + b["z_max"]) / 2]
    half = [(b["x_max"] - b["x_min"]) / 2, (b["y_max"] - b["y_min"]) / 2,
            (b["z_max"] - b["z_min"]) / 2]
    axes = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    return box_mesh_dict(b["id"], center, axes, half, facet_prefix="FX", group="fixture_metal")


# ---------------------------------------------------------------------------
# Main gap grid + width sweep
# ---------------------------------------------------------------------------

def camera_lens_samples(camera: dict[str, Any], k: int = 16) -> np.ndarray:
    """Deterministic 4x4 stratified lens-disk sample offsets (mm)."""
    pos = np.asarray(camera["position"], dtype=np.float64)
    target = np.asarray(camera.get("target", [0, 0, 0]), dtype=np.float64)
    fwd = normalize(target - pos)
    up = np.asarray(camera.get("up", [0, 0, 1.0]), dtype=np.float64)
    right = normalize(np.cross(fwd, up))
    cam_up = normalize(np.cross(right, fwd))
    radius = float(camera.get("lens_radius_mm", 0.35))
    side = int(math.isqrt(k))
    offsets = []
    for i in range(side):
        for j in range(side):
            if len(offsets) >= k:
                break
            u = (i + 0.5) / side - 0.5
            v = (j + 0.5) / side - 0.5
            offsets.append(right * (u * 2 * radius) + cam_up * (v * 2 * radius))
    return np.asarray(offsets)


def gap_grid_cells(r_gem: float, gap: float, n_phi: int, n_z: int,
                   z_min: float, z_max: float) -> list[dict[str, float]]:
    r_mid = r_gem + gap / 2.0
    dz = (z_max - z_min) / n_z
    dphi = 2 * math.pi / n_phi
    cells = []
    for j in range(n_phi):
        phi = 2 * math.pi * (j + 0.5) / n_phi
        for k in range(n_z):
            z = z_min + (k + 0.5) * dz
            cells.append({"phi_bin": j, "z_bin": k, "phi_deg": math.degrees(phi),
                          "z": z, "r_mid": r_mid,
                          "position": [r_mid * math.cos(phi), r_mid * math.sin(phi), z],
                          "area_mm2": r_mid * dphi * dz,
                          "radial_normal": [math.cos(phi), math.sin(phi), 0.0]})
    return cells


def visibility_fractions(cells: list[dict[str, Any]], metal: Mesh, camera: dict[str, Any],
                        prong_boxes: list[dict[str, Any]], n_rays: int = 16) -> np.ndarray:
    """Return per-cell camera visibility fraction and nearest occluder facet."""
    n_cells = len(cells)
    vis = np.zeros(n_cells, dtype=np.float64)
    occluder = [None] * n_cells
    lens = camera_lens_samples(camera, k=n_rays)
    cam_pos = np.asarray(camera["position"], dtype=np.float64)
    origins: list[np.ndarray] = []
    dirs: list[np.ndarray] = []
    cell_index: list[int] = []
    for ci, cell in enumerate(cells):
        p = np.asarray(cell["position"], dtype=np.float64)
        if any(point_in_oriented_box(p, b) for b in prong_boxes):
            cell["status"] = "covered_by_prong"
            continue
        cell["status"] = "free_gap"
        for li, lo in enumerate(lens):
            target = cam_pos + lo
            d = normalize(target - p)
            origins.append(p)
            dirs.append(d)
            cell_index.append(ci)
    if origins:
        hit = intersect_rays(np.asarray(origins), np.asarray(dirs), metal.tri_verts)
        counts = np.zeros(n_cells, dtype=np.int64)
        first_face: dict[int, int] = {}
        for row, ci in enumerate(cell_index):
            if bool(hit["hit"][row]):
                counts[ci] += 1
                first_face.setdefault(ci, int(hit["face"][row]))
        for ci in range(n_cells):
            if cells[ci]["status"] == "free_gap":
                k_total = len(lens)
                vis[ci] = 1.0 - counts[ci] / k_total
                if ci in first_face:
                    occluder[ci] = metal.facet_ids[first_face[ci]]
    return vis, occluder


def analyze_main_gap(params: dict[str, Any], setting: dict[str, Any],
                     camera: dict[str, Any]) -> dict[str, Any]:
    gp = params["gap"]
    r_gem = float(params["geometry"]["girdle_radius_mm"])
    g0 = float(gp["nominal_width_mm"])
    n_phi = int(gp["phi_bins"])
    n_z = int(gp["z_bins"])
    z_min = float(gp["z_min_mm"])
    z_max = float(gp["z_max_mm"])
    n_rays = int(gp["visibility_rays"])
    src_i = float(gp["source_leak_irradiance"])

    metal = mesh_from_dict(setting["metal_mesh"])
    from .geom import validate_or_raise
    validate_or_raise(metal)
    prong_boxes = setting["prong_boxes"]
    cells = gap_grid_cells(r_gem, g0, n_phi, n_z, z_min, z_max)
    vis, occluder = visibility_fractions(cells, metal, camera, prong_boxes, n_rays)
    cam_pos = np.asarray(camera["position"], dtype=np.float64)
    out_cells = []
    total_power = 0.0
    intensity_sum = 0.0
    visible_cells = 0
    for ci, cell in enumerate(cells):
        p = np.asarray(cell["position"])
        to_cam = normalize(cam_pos - p)
        vf = max(0.0, float(np.dot(np.asarray(cell["radial_normal"]), to_cam)))
        intensity = src_i * float(vis[ci]) * vf
        power = intensity * cell["area_mm2"]
        total_power += power
        intensity_sum += intensity
        if vis[ci] > 0.0 and cell["status"] == "free_gap":
            visible_cells += 1
        out_cells.append({
            "phi_bin": cell["phi_bin"], "z_bin": cell["z_bin"],
            "phi_deg": round(cell["phi_deg"], 6), "z_mm": round(cell["z"], 6),
            "position": [round(float(x), 6) for x in cell["position"]],
            "status": cell["status"],
            "visibility": round(float(vis[ci]), 9),
            "view_factor": round(vf, 9),
            "leak_intensity": round(float(intensity), 9),
            "area_mm2": round(cell["area_mm2"], 9),
            "leak_power": round(float(power), 12),
            "occluded_by": occluder[ci],
        })

    curve = []
    for g in gp["width_sweep_mm"]:
        g = float(g)
        seat_dict = build_seat_mesh_dict(r_gem, g)
        prong_dicts = [prong_mesh_dict(b) for b in prong_boxes]
        sweep_metal = mesh_from_dict(combine_mesh_dicts([seat_dict] + prong_dicts,
                                                        name=f"metal_g{g:.3f}"))
        sweep_cells = gap_grid_cells(r_gem, g, n_phi, n_z, z_min, z_max)
        sv, _ = visibility_fractions(sweep_cells, sweep_metal, camera, prong_boxes, n_rays)
        tp = 0.0
        isum = 0.0
        nvis = 0
        for ci, cell in enumerate(sweep_cells):
            p = np.asarray(cell["position"])
            vf = max(0.0, float(np.dot(np.asarray(cell["radial_normal"]),
                                       normalize(cam_pos - p))))
            intensity = src_i * float(sv[ci]) * vf
            tp += intensity * cell["area_mm2"]
            isum += intensity
            if sv[ci] > 0 and cell["status"] == "free_gap":
                nvis += 1
        curve.append({
            "width_mm": g,
            "mean_visibility": float(np.mean(sv)),
            "mean_leak_intensity": isum / len(sweep_cells),
            "total_leak_power": tp,
            "visible_cells": nvis,
            "grid_cells": len(sweep_cells),
        })

    return {
        "schema": "gemtrace.gap/v1",
        "nominal_width_mm": g0,
        "r_girdle_mm": r_gem,
        "grid": {"phi_bins": n_phi, "z_bins": n_z, "z_min_mm": z_min, "z_max_mm": z_max,
                 "visibility_rays_per_cell": n_rays, "camera_lens_radius_mm": camera.get("lens_radius_mm", 0.35)},
        "source_leak_irradiance": src_i,
        "summary": {
            "grid_cells": len(cells),
            "visible_cells": visible_cells,
            "covered_by_prong_cells": sum(1 for c in out_cells if c["status"] == "covered_by_prong"),
            "mean_leak_intensity": intensity_sum / len(cells),
            "total_leak_power": total_power,
            "max_cell_leak_intensity": max(c["leak_intensity"] for c in out_cells),
        },
        "cells": out_cells,
        "width_curve": curve,
    }
