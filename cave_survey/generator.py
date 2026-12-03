"""Deterministic cave sample generator.

The main passage is a closed cross-section control curve swept along +X.
Three survey-relevant structures are built from fixed parameters:

* ``recess``  - a cylindrical 凹腔 bored into the +Y wall (with a smooth
  flared collar whose outer loop is the constructed contour anchor);
* ``rock``    - a capped vertical cylinder 突岩 standing on the floor;
* ``branch``  - a cylindrical 支洞入口 bored into the -Y wall.

All randomness comes from seeded ``numpy`` Generators with a fixed call
order, so repeated generation is bit-for-bit identical.  Analytic occlusion
expectations for designated probe pixels are derived from the same primitive
parameters that build the mesh (closed-form cone fraction for the cup probes
and a fixed-order Simpson integral for the floor-point/cylinder probe).
"""

from __future__ import annotations

import csv
import math
import os
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import (
    DEFAULT_CONFIG,
    TAG_SATELLITE,
    TAG_BRANCH,
    TAG_MAIN,
    TAG_RECESS,
    TAG_ROCK,
    Config,
)
from .geometry import Camera, deterministic_rng, save_json, save_npy

TAU = 2.0 * math.pi

# ---- Fixed structure layout (metres; world X = advance, Y = cross, Z = up) ----
X_START, X_END = 0.0, 26.0

X_RECESS = 13.5
A_RECESS = 0.55          # recess cylinder radius
D_RECESS = 0.90          # recess depth from wall plane to back cap
Z_RECESS_FALLBACK = 1.55

X_BRANCH = 19.0
A_BRANCH = 1.00
L_BRANCH = 2.60
Z_BRANCH_FALLBACK = 1.50

ROCK_CENTER = (15.00, 0.00)
A_ROCK = 0.72
H_ROCK = 1.05
ROCK_PROBE = (16.10, 0.25, 0.03)   # isolated floor point beside the boulder

OPEN_PROBE_ST01 = (7.20, -0.10, 0.03)
OPEN_PROBE_ST02 = (12.00, -0.30, 0.03)


@dataclass
class Dataset:
    cfg: Config
    vertices: np.ndarray
    faces: np.ndarray
    face_tags: np.ndarray
    cell_map: list[dict[str, Any]]
    cameras: dict[str, Camera]
    truth: list[dict[str, Any]]
    anchors: dict[str, Any]
    points: np.ndarray
    point_station: np.ndarray
    intensity: np.ndarray
    profile: dict[str, Any]
    structure_specs: dict[str, Any] = field(default_factory=dict)

    def camera(self, session_id: str) -> Camera:
        return self.cameras[session_id]


# --------------------------------------------------------------------------- #
# Analytic occlusion ground truth
# --------------------------------------------------------------------------- #

def cup_cone_ao(radius: float, length: float, sample_radius: float) -> tuple[float, dict[str, float]]:
    """Radius-limited hemispheric occlusion of a cup back-cap centre.

    Probe sits at the cap centre; the local normal points along the cup axis
    toward the mouth.  A direction at angle theta from that axis hits the
    cylindrical side at ``t = radius / sin(theta)``, provided the axial
    coordinate ``radius * cot(theta)`` does not exceed ``length``
    (``theta >= alpha = atan(radius/length)``).  It is counted only when the
    hit lies inside the sampling radius (``theta >= asin(radius/R)``).
    Uniform-solid-angle integration gives ``AO = cos(theta_lo)``.
    """
    alpha = math.atan2(radius, length)
    if sample_radius >= radius:
        theta_r = math.asin(min(1.0, radius / sample_radius))
    else:
        theta_r = math.pi / 2.0
    theta_lo = max(alpha, theta_r)
    ao = math.cos(theta_lo)
    return float(ao), {"alpha": alpha, "theta_radius": theta_r, "theta_lo": theta_lo}


def _simpson_integral(y: np.ndarray, x: np.ndarray) -> float:
    """Composite Simpson (even number of intervals); deterministic."""
    n = len(x) - 1
    if n % 2 == 1:
        n -= 1
    h = (x[n] - x[0]) / n
    total = y[0] + y[n] + 4.0 * np.sum(y[1:n:2]) + 2.0 * np.sum(y[2:n:2])
    return float(total * h / 3.0)


def cylinder_floor_ao(
    distance: float,
    radius: float,
    height: float,
    sample_radius: float,
    contact_radius: float,
    quadrature: int = 4096,
) -> tuple[float, bool, dict[str, float]]:
    """Analytic occlusion fraction for a floor point beside a vertical cylinder.

    Coordinates are rotation-invariant: the probe is at the origin and the
    cylinder axis at horizontal distance ``distance`` along +X.  For azimuth
    phi measured from the probe->axis direction, the near horizontal
    intersection with the base circle is ``s1(phi)``; the ray at elevation
    beta hits the side if ``s1*tan(beta) <= height`` and the hit is within
    ``sample_radius``.  Integrating the blocked solid angle yields the AO.
    """
    d = max(distance, radius + 1e-6)
    phi_max = math.asin(min(1.0, radius / d))
    n = quadrature if quadrature % 2 == 0 else quadrature + 1
    phi = np.linspace(-phi_max, phi_max, n + 1)
    sin_phi = np.sin(phi)
    inside = np.maximum(0.0, radius * radius - d * d * sin_phi * sin_phi)
    s1 = d * np.cos(phi) - np.sqrt(inside)
    s1 = np.maximum(s1, 0.0)
    beta_height = np.arctan2(height, s1)
    ratio = np.clip(s1 / max(sample_radius, 1e-9), 0.0, 1.0)
    beta_radius = np.arccos(ratio)
    beta_hi = np.minimum(beta_height, beta_radius)
    blocked = np.sin(beta_hi)
    integral = _simpson_integral(blocked, phi)
    ao = integral / TAU
    nearest_gap = d - radius
    contact_expected = bool(nearest_gap <= contact_radius + 1e-9)
    return float(ao), contact_expected, {
        "phi_max": float(phi_max),
        "nearest_gap": float(nearest_gap),
        "s1_min": float(np.min(s1)),
    }


# --------------------------------------------------------------------------- #
# Mesh construction
# --------------------------------------------------------------------------- #

class _Builder:
    def __init__(self) -> None:
        self.verts: list[list[float]] = []
        self.faces: list[list[int]] = []
        self.tags: list[int] = []
        self.cells: list[dict[str, Any]] = []

    def add_vertex(self, co: np.ndarray) -> int:
        self.verts.append([float(co[0]), float(co[1]), float(co[2])])
        return len(self.verts) - 1

    def add_face(self, indices: tuple[int, int, int], tag: int) -> int:
        face_id = len(self.faces)
        self.faces.append([int(indices[0]), int(indices[1]), int(indices[2])])
        self.tags.append(int(tag))
        return face_id

    def add_cell(self, cell: dict[str, Any], face_ids: list[int]) -> None:
        record = dict(cell)
        record["face_ids"] = [int(f) for f in face_ids]
        self.cells.append(record)

    def add_quad(self, a: int, b: int, c: int, d: int, tag: int, cell: dict[str, Any]) -> list[int]:
        f1 = self.add_face((a, b, c), tag)
        f2 = self.add_face((a, c, d), tag)
        self.add_cell(cell, [f1, f2])
        return [f1, f2]

    def add_tri_cell(self, a: int, b: int, c: int, tag: int, cell: dict[str, Any]) -> int:
        face_id = self.add_face((a, b, c), tag)
        self.add_cell(cell, [face_id])
        return face_id


def _section_point(theta: float, x: float, ry: float, rz: float) -> np.ndarray:
    c = math.cos(theta)
    s = math.sin(theta)
    y = ry * math.copysign(abs(c) ** 0.85, c)
    if s <= -0.55:
        z = 0.0
    else:
        t = (s + 0.55) / 1.55
        z = rz * (t ** 0.92)
    return np.array([x, y, z], dtype=np.float64)


def _circle_loop(center: np.ndarray, axis_u: np.ndarray, axis_v: np.ndarray, radius: float, n: int) -> list[np.ndarray]:
    loop = []
    for k in range(n):
        ang = TAU * k / n
        loop.append(center + radius * (math.cos(ang) * axis_u + math.sin(ang) * axis_v))
    return loop


def _build_cup(
    builder: _Builder,
    *,
    source_tag: int,
    source_key: str,
    origin: np.ndarray,
    axis: np.ndarray,
    radius: float,
    length: float,
    n_ang: int,
    cell_prefix: str,
    config: Config,
) -> dict[str, Any]:
    """Build a flared cylindrical cavity with a back cap.

    Ring A is the smooth outer collar edge (the designed contour anchor);
    ring B is the throat at the wall plane; ring C is the back rim; the
    back cap is a fan centred on the analytic probe point.
    """
    axis = axis / np.linalg.norm(axis)
    ref = np.array([1.0, 0.0, 0.0])
    if abs(float(axis @ ref)) > 0.9:
        ref = np.array([0.0, 0.0, 1.0])
    u = ref - axis * float(ref @ axis)
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    v /= np.linalg.norm(v)

    flare = 0.22 if source_key == "recess" else 0.25
    t_a, r_a = -0.18, radius + flare
    t_b, r_b = 0.06, radius
    t_c, r_c = length, radius

    rings: list[list[int]] = []
    for t, rad in ((t_a, r_a), (t_b, r_b), (t_c, r_c)):
        ring_center = origin + axis * t
        ids = [builder.add_vertex(ring_center + rad * (math.cos(TAU * k / n_ang) * u + math.sin(TAU * k / n_ang) * v))
               for k in range(n_ang)]
        rings.append(ids)

    cell_id = 0
    for band, (r0, r1, band_name) in enumerate(((rings[0], rings[1], "collar"), (rings[1], rings[2], "side"))):
        for k in range(n_ang):
            k2 = (k + 1) % n_ang
            cell = {
                "cell_id": f"{cell_prefix}_cell_{cell_id:04d}",
                "kind": f"{source_key}_{band_name}",
                "structure": source_key,
                "ring_band": band_name,
                "angle_index": k,
                "angle_deg": round(360.0 * k / n_ang, 6),
                "t0": t_a if band == 0 else t_b,
                "t1": t_b if band == 0 else t_c,
                "radius0": r_a if band == 0 else r_b,
                "radius1": r_b if band == 0 else r_c,
                "generation_params": {
                    "origin": [float(v) for v in origin],
                    "axis": [float(v) for v in axis],
                    "radius": radius,
                    "length": length,
                },
            }
            builder.add_quad(r0[k], r0[k2], r1[k2], r1[k], source_tag, cell)
            cell_id += 1

    cap_center = origin + axis * length
    cap_id = builder.add_vertex(cap_center)
    for k in range(n_ang):
        k2 = (k + 1) % n_ang
        cell = {
            "cell_id": f"{cell_prefix}_cap_{k:04d}",
            "kind": f"{source_key}_back_cap",
            "structure": source_key,
            "angle_index": k,
            "generation_params": {"cap_center": [float(v) for v in cap_center], "radius": radius},
        }
        builder.add_tri_cell(rings[2][k], rings[2][k2], cap_id, source_tag, cell)

    outer_loop = _circle_loop(origin + axis * t_a, u, v, r_a, 72)
    throat_loop = _circle_loop(origin + axis * t_b, u, v, r_b, 72)
    back_loop = _circle_loop(origin + axis * t_c, u, v, r_c, 72)
    return {
        "origin": [float(v) for v in origin],
        "axis": [float(v) for v in axis],
        "u": [float(v) for v in u],
        "v": [float(v) for v in v],
        "radius": radius,
        "length": length,
        "probe_point": [float(v) for v in cap_center],
        "anchor_loops": {
            "collar_outer": [p.tolist() for p in outer_loop],
            "throat": [p.tolist() for p in throat_loop],
            "back_rim": [p.tolist() for p in back_loop],
        },
    }


def _build_rock(builder: _Builder) -> dict[str, Any]:
    cx, cy = ROCK_CENTER
    n_ang = 24
    bottom: list[int] = []
    top: list[int] = []
    for k in range(n_ang):
        ang = TAU * k / n_ang
        co = np.array([cx + A_ROCK * math.cos(ang), cy + A_ROCK * math.sin(ang), 0.0])
        bottom.append(builder.add_vertex(co))
        top.append(builder.add_vertex(co + np.array([0.0, 0.0, H_ROCK])))
    top_center = builder.add_vertex(np.array([cx, cy, H_ROCK]))
    for k in range(n_ang):
        k2 = (k + 1) % n_ang
        cell = {
            "cell_id": f"rock_cell_{k:04d}",
            "kind": "rock_side",
            "structure": "rock",
            "angle_index": k,
            "angle_deg": round(360.0 * k / n_ang, 6),
            "generation_params": {"center": [cx, cy], "radius": A_ROCK, "height": H_ROCK},
        }
        builder.add_quad(bottom[k], bottom[k2], top[k2], top[k], TAG_ROCK, cell)
        cap_cell = {
            "cell_id": f"rock_top_{k:04d}",
            "kind": "rock_top_cap",
            "structure": "rock",
            "angle_index": k,
            "generation_params": {"center": [cx, cy, H_ROCK], "radius": A_ROCK},
        }
        builder.add_tri_cell(top[k], top[k2], top_center, TAG_ROCK, cap_cell)

    base_loop = _circle_loop(np.array([cx, cy, 0.002]), np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), A_ROCK, 72)
    top_loop = _circle_loop(np.array([cx, cy, H_ROCK]), np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), A_ROCK, 72)
    return {
        "center": [cx, cy],
        "radius": A_ROCK,
        "height": H_ROCK,
        "anchor_loops": {
            "base_contact": [p.tolist() for p in base_loop],
            "top_rim": [p.tolist() for p in top_loop],
        },
    }


def _build_satellite(builder: _Builder, center: tuple[float, float], radius: float, tag: int, prefix: str) -> None:
    """Small deterministic low-poly boulder for depth-interest."""
    cx, cy, cz = center
    n_ang, n_lat = 12, 6
    grid: list[list[int]] = []
    for li in range(n_lat + 1):
        phi = math.pi * li / n_lat  # 0 top .. pi bottom
        row = []
        for k in range(n_ang):
            theta = TAU * k / n_ang
            rr = radius * (1.0 + 0.06 * math.sin(3 * theta + 1.7 * li))
            co = np.array([
                cx + rr * math.sin(phi) * math.cos(theta),
                cy + rr * math.sin(phi) * math.sin(theta),
                max(0.0, cz + rr * math.cos(phi)),
            ])
            row.append(builder.add_vertex(co))
        grid.append(row)
    for li in range(n_lat):
        for k in range(n_ang):
            k2 = (k + 1) % n_ang
            cell = {
                "cell_id": f"{prefix}_cell_{li:02d}_{k:02d}",
                "kind": "satellite_rock",
                "structure": "satellite",
                "generation_params": {"center": [cx, cy, cz], "radius": radius},
            }
            builder.add_quad(grid[li][k], grid[li][k2], grid[li + 1][k2], grid[li + 1][k], tag, cell)


# --------------------------------------------------------------------------- #
# Dataset generation
# --------------------------------------------------------------------------- #

def build_cameras(cfg: Config) -> dict[str, Camera]:
    return {
        "st01_oblique": Camera(
            name="st01_oblique",
            station_id="ST-01",
            view_type="oblique",
            position=(3.2, -0.90, 1.65),
            target=(13.2, 0.25, 1.55),
            hfov_deg=62.0,
            width=480,
            height=360,
            seq=1,
        ),
        "st02_oblique": Camera(
            name="st02_oblique",
            station_id="ST-02",
            view_type="oblique",
            position=(8.6, -0.20, 1.70),
            target=(13.6, 1.20, 1.45),
            hfov_deg=66.0,
            width=480,
            height=360,
            seq=2,
        ),
        "st03_closeup": Camera(
            name="st03_closeup",
            station_id="ST-03",
            view_type="closeup",
            position=(10.6, -1.10, 1.70),
            target=(14.0, 1.20, 1.35),
            hfov_deg=68.0,
            width=512,
            height=384,
            seq=3,
        ),
        "st04_branch_closeup": Camera(
            name="st04_branch_closeup",
            station_id="ST-04",
            view_type="closeup",
            position=(19.0, -0.50, 1.55),
            target=(19.0, -3.40, 1.45),
            hfov_deg=58.0,
            width=512,
            height=384,
            seq=4,
        ),
        "st05_rock_closeup": Camera(
            name="st05_rock_closeup",
            station_id="ST-05",
            view_type="closeup",
            position=(15.55, 0.10, 3.00),
            target=(15.55, 0.10, 0.00),
            hfov_deg=62.0,
            width=512,
            height=384,
            seq=5,
        ),
    }


def generate_dataset(cfg: Config | None = None) -> Dataset:
    cfg = cfg or DEFAULT_CONFIG
    rng = deterministic_rng(cfg.seed, salt=101)
    phase = rng.uniform(0.0, TAU, size=4)
    amp = rng.uniform(0.10, 0.28, size=4)

    def ry(x: float) -> float:
        return (
            2.72
            + amp[0] * math.sin(TAU * x / 9.7 + phase[0])
            + amp[1] * math.sin(TAU * x / 4.3 + phase[1])
            + 0.22 * math.exp(-((x - X_RECESS) / 1.15) ** 2)
            + 0.10 * math.exp(-((x - X_BRANCH) / 1.30) ** 2)
        )

    def rz(x: float) -> float:
        return 3.75 + amp[2] * math.sin(TAU * x / 11.3 + phase[2]) + amp[3] * math.sin(TAU * x / 3.9 + phase[3])

    def z_at_wall_mid(x: float) -> float:
        return _section_point(0.0, x, ry(x), rz(x))[2]

    yw_recess = ry(X_RECESS)
    z_recess = z_at_wall_mid(X_RECESS)
    yw_branch = -ry(X_BRANCH)
    z_branch = z_at_wall_mid(X_BRANCH)

    builder = _Builder()
    n_rings = cfg.n_rings
    n_sect = cfg.n_section
    ring_x = [X_START + (X_END - X_START) * i / (n_rings - 1) for i in range(n_rings)]

    sweep_vertex_ids: list[list[int]] = []
    for i, x in enumerate(ring_x):
        row = []
        for j in range(n_sect):
            theta = TAU * j / n_sect
            co = _section_point(theta, x, ry(x), rz(x))
            row.append(builder.add_vertex(co))
        sweep_vertex_ids.append(row)

    # Decide which sweep cells are removed for the two wall openings.
    removed: dict[tuple[int, int], int] = {}
    hole_params = [
        {
            "source": TAG_RECESS,
            "key": "recess",
            "x": X_RECESS,
            "z": z_recess,
            "radius": A_RECESS + 0.05,
            "side": +1,
        },
        {
            "source": TAG_BRANCH,
            "key": "branch",
            "x": X_BRANCH,
            "z": z_branch,
            "radius": A_BRANCH + 0.05,
            "side": -1,
        },
    ]
    for i in range(n_rings - 1):
        for j in range(n_sect):
            j2 = (j + 1) % n_sect
            ids = [
                sweep_vertex_ids[i][j],
                sweep_vertex_ids[i][j2],
                sweep_vertex_ids[i + 1][j2],
                sweep_vertex_ids[i + 1][j],
            ]
            center = np.mean(np.array([builder.verts[idx] for idx in ids]), axis=0)
            for hp in hole_params:
                on_side = (center[1] > 0.5) if hp["side"] > 0 else (center[1] < -0.5)
                if not on_side:
                    continue
                q = ((center[0] - hp["x"]) / hp["radius"]) ** 2 + ((center[2] - hp["z"]) / hp["radius"]) ** 2
                if q < 1.0:
                    removed[(i, j)] = hp["source"]
                    break

    # Emit kept sweep cells.
    for i in range(n_rings - 1):
        xc = 0.5 * (ring_x[i] + ring_x[i + 1])
        for j in range(n_sect):
            j2 = (j + 1) % n_sect
            cell_key = (i, j)
            theta_c = TAU * (j + 0.5) / n_sect
            if cell_key in removed:
                builder.cells.append({
                    "cell_id": f"sweep_cell_{i:03d}_{j:03d}",
                    "kind": "sweep_quad_removed",
                    "structure": {TAG_RECESS: "recess", TAG_BRANCH: "branch"}[removed[cell_key]],
                    "removed": True,
                    "remove_reason": f"opening_hole:{removed[cell_key]}",
                    "ring_i": i,
                    "section_j": j,
                    "theta_center_deg": round(math.degrees(theta_c), 6),
                    "center_x": round(xc, 6),
                    "generation_params": {"ry": round(ry(xc), 6), "rz": round(rz(xc), 6)},
                    "face_ids": [],
                })
                continue
            a = sweep_vertex_ids[i][j]
            b = sweep_vertex_ids[i][j2]
            c = sweep_vertex_ids[i + 1][j2]
            d = sweep_vertex_ids[i + 1][j]
            cell = {
                "cell_id": f"sweep_cell_{i:03d}_{j:03d}",
                "kind": "sweep_quad",
                "structure": "main_passage",
                "ring_i": i,
                "section_j": j,
                "x_center": round(xc, 6),
                "theta_center_deg": round(math.degrees(theta_c), 6),
                "phi_section": round(theta_c, 6),
                "generation_params": {"ry": round(ry(xc), 6), "rz": round(rz(xc), 6),
                                       "section_shape": "superellipse_with_flat_floor"},
            }
            builder.add_quad(a, b, c, d, TAG_MAIN, cell)

    # Structures.
    recess_spec = _build_cup(
        builder,
        source_tag=TAG_RECESS,
        source_key="recess",
        origin=np.array([X_RECESS, yw_recess, z_recess]),
        axis=np.array([0.0, 1.0, 0.0]),
        radius=A_RECESS,
        length=D_RECESS,
        n_ang=36,
        cell_prefix="recess",
        config=cfg,
    )
    branch_spec = _build_cup(
        builder,
        source_tag=TAG_BRANCH,
        source_key="branch",
        origin=np.array([X_BRANCH, yw_branch, z_branch]),
        axis=np.array([0.0, -1.0, 0.0]),
        radius=A_BRANCH,
        length=L_BRANCH,
        n_ang=36,
        cell_prefix="branch",
        config=cfg,
    )
    rock_spec = _build_rock(builder)
    _build_satellite(builder, center=(10.6, -1.7, 0.0), radius=0.34, tag=TAG_SATELLITE, prefix="sat_a")
    _build_satellite(builder, center=(21.4, 1.5, 0.0), radius=0.42, tag=TAG_SATELLITE, prefix="sat_b")

    vertices = np.asarray(builder.verts, dtype=np.float64)
    faces = np.asarray(builder.faces, dtype=np.int64)
    face_tags = np.asarray(builder.tags, dtype=np.int8)
    cell_map = builder.cells

    cameras = build_cameras(cfg)

    # ---- Analytic truth probes (pixels are the rounded projections) -------- #
    recess_probe_world = np.asarray(recess_spec["probe_point"], dtype=np.float64)
    branch_probe_world = np.asarray(branch_spec["probe_point"], dtype=np.float64)
    rock_probe_world = np.asarray(ROCK_PROBE, dtype=np.float64)
    rock_d = float(np.linalg.norm(rock_probe_world[:2] - np.asarray(ROCK_CENTER)))

    ao_recess, rec_extra = cup_cone_ao(A_RECESS, D_RECESS, cfg.radius)
    ao_branch, br_extra = cup_cone_ao(A_BRANCH, L_BRANCH, cfg.radius)
    ao_rock, rock_contact, rock_extra = cylinder_floor_ao(
        rock_d, A_ROCK, H_ROCK, cfg.radius, cfg.contact_radius
    )

    probe_defs = [
        {
            "id": "CU_RECESS",
            "session": "st03_closeup",
            "world": recess_probe_world.tolist(),
            "normal": [0.0, -1.0, 0.0],
            "kind": "cup_cone",
            "expected_ao": ao_recess,
            "expected_contact": False,
            "params": {"radius": A_RECESS, "length": D_RECESS, **rec_extra},
        },
        {
            "id": "OB_BRANCH",
            "session": "st04_branch_closeup",
            "world": branch_probe_world.tolist(),
            "normal": [0.0, 1.0, 0.0],
            "kind": "cup_cone",
            "expected_ao": ao_branch,
            "expected_contact": False,  # cap centre is > contact radius from walls
            "params": {"radius": A_BRANCH, "length": L_BRANCH, **br_extra},
        },
        {
            "id": "CU_ROCK",
            "session": "st05_rock_closeup",
            "world": rock_probe_world.tolist(),
            "normal": [0.0, 0.0, 1.0],
            "kind": "cylinder_floor",
            "expected_ao": ao_rock,
            "expected_contact": rock_contact,
            "params": {"distance": rock_d, "radius": A_ROCK, "height": H_ROCK, **rock_extra},
        },
        {
            "id": "OB_OPEN_FLOOR",
            "session": "st01_oblique",
            "world": list(OPEN_PROBE_ST01),
            "normal": [0.0, 0.0, 1.0],
            "kind": "open_negative_control",
            "expected_ao": 0.0,
            "expected_contact": False,
            "params": {"note": "no constructed occluder within sampling radius"},
        },
        {
            "id": "OB_OPEN_ST02",
            "session": "st02_oblique",
            "world": list(OPEN_PROBE_ST02),
            "normal": [0.0, 0.0, 1.0],
            "kind": "open_negative_control",
            "expected_ao": 0.0,
            "expected_contact": False,
            "params": {"note": "no constructed occluder within sampling radius"},
        },
    ]
    for probe in probe_defs:
        cam = cameras[probe["session"]]
        proj, depth = cam.project(np.asarray(probe["world"], dtype=np.float64)[None, :])
        px, py = float(proj[0, 0]), float(proj[0, 1])
        probe["projected"] = [round(px, 6), round(py, 6)]
        probe["pixel"] = [int(round(px)), int(round(py))]
        probe["camera_depth"] = round(float(depth[0]), 6)
        probe["tolerance"] = cfg.truth_tol

    anchors = {
        "recess": {"source_code": 1, **recess_spec["anchor_loops"]},
        "rock": {"source_code": 2, **rock_spec["anchor_loops"],
                 "cylinder": {"center": rock_spec["center"], "radius": A_ROCK, "height": H_ROCK}},
        "branch": {"source_code": 3, **branch_spec["anchor_loops"]},
    }

    # ---- Deterministic laser point cloud sampled from the reconstructed mesh -- #
    rng_pts = deterministic_rng(cfg.seed, salt=202)
    areas = _face_areas(vertices, faces)
    prob = areas / areas.sum()
    pick = rng_pts.choice(len(faces), size=cfg.n_points, p=prob)
    u = rng_pts.random(cfg.n_points)
    v = rng_pts.random(cfg.n_points)
    sqrt_u = np.sqrt(u)
    w0 = 1.0 - sqrt_u
    w1 = sqrt_u * (1.0 - v)
    w2 = sqrt_u * v
    pts = (
        w0[:, None] * vertices[faces[pick, 0]]
        + w1[:, None] * vertices[faces[pick, 1]]
        + w2[:, None] * vertices[faces[pick, 2]]
    )
    pts += rng_pts.normal(0.0, 0.006, size=pts.shape)
    intensity = rng_pts.uniform(0.15, 1.0, size=cfg.n_points)
    station_order = (
        "st01_oblique",
        "st02_oblique",
        "st03_closeup",
        "st04_branch_closeup",
        "st05_rock_closeup",
    )
    station_positions = np.stack([cameras[s].position for s in station_order])
    dists = np.linalg.norm(pts[:, None, :] - station_positions[None, :, :], axis=2)
    point_station = np.argmin(dists, axis=1).astype(np.int8)

    profile = {
        "seed": cfg.seed,
        "harmonic_phase": [float(v) for v in phase],
        "harmonic_amplitude": [float(v) for v in amp],
        "ring_x": ring_x,
        "ry_at_recess": float(yw_recess),
        "z_at_recess": float(z_recess),
        "ry_at_branch": float(yw_branch),
        "z_at_branch": float(z_branch),
    }
    structure_specs = {
        "recess": {"x": X_RECESS, "y_wall": float(yw_recess), "z": float(z_recess),
                   "radius": A_RECESS, "depth": D_RECESS, **recess_spec},
        "rock": {"x": ROCK_CENTER[0], "y": ROCK_CENTER[1], "radius": A_ROCK, "height": H_ROCK},
        "branch": {"x": X_BRANCH, "y_wall": float(yw_branch), "z": float(z_branch),
                   "radius": A_BRANCH, "length": L_BRANCH, **branch_spec},
    }

    return Dataset(
        cfg=cfg,
        vertices=vertices,
        faces=faces,
        face_tags=face_tags,
        cell_map=cell_map,
        cameras=cameras,
        truth=probe_defs,
        anchors=anchors,
        points=pts,
        point_station=point_station,
        intensity=intensity,
        profile=profile,
        structure_specs=structure_specs,
    )


def _face_areas(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    return 0.5 * np.linalg.norm(np.cross(v1 - v0, v2 - v0), axis=1)


def write_dataset(ds: Dataset, out_dir: str) -> dict[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "vertices": os.path.join(out_dir, "vertices.npy"),
        "faces": os.path.join(out_dir, "faces.npy"),
        "face_tags": os.path.join(out_dir, "face_tags.npy"),
        "points": os.path.join(out_dir, "cave_points.npy"),
        "point_station": os.path.join(out_dir, "point_station.npy"),
        "intensity": os.path.join(out_dir, "intensity.npy"),
    }
    save_npy(paths["vertices"], ds.vertices)
    save_npy(paths["faces"], ds.faces)
    save_npy(paths["face_tags"], ds.face_tags)
    save_npy(paths["points"], ds.points)
    save_npy(paths["point_station"], ds.point_station)
    save_npy(paths["intensity"], ds.intensity)

    cameras_spec = {sid: cam.to_spec() for sid, cam in ds.cameras.items()}
    save_json(os.path.join(out_dir, "cameras.json"), cameras_spec)
    save_json(os.path.join(out_dir, "truth.json"), {"probes": ds.truth, "tolerance": ds.cfg.truth_tol})
    save_json(os.path.join(out_dir, "anchors.json"), ds.anchors)
    save_json(os.path.join(out_dir, "cell_map.json"), {"cells": ds.cell_map, "count": len(ds.cell_map)})
    save_json(os.path.join(out_dir, "meta.json"), {
        "generator": "cave_survey.generator",
        "version": "1.0.0",
        "config": ds.cfg.to_dict(),
        "profile": ds.profile,
        "structure_specs": ds.structure_specs,
        "counts": {
            "vertices": int(len(ds.vertices)),
            "faces": int(len(ds.faces)),
            "cells": int(len(ds.cell_map)),
            "points": int(len(ds.points)),
            "truth_probes": len(ds.truth),
        },
    })

    csv_path = os.path.join(out_dir, "grid_cell_map.csv")
    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["cell_id", "kind", "structure", "removed", "face_ids", "params_json"])
        for cell in ds.cell_map:
            writer.writerow([
                cell.get("cell_id", ""),
                cell.get("kind", ""),
                cell.get("structure", ""),
                cell.get("removed", False),
                ";".join(str(f) for f in cell.get("face_ids", [])),
                json_dumps_safe(cell.get("generation_params", {})),
            ])
    paths["cell_csv"] = csv_path
    return paths


def json_dumps_safe(obj: Any) -> str:
    import json

    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def load_dataset_from_dir(data_dir: str, cfg: Config | None = None) -> Dataset:
    """Reload a generated dataset from disk (cameras/truth/anchors from JSON)."""
    from .geometry import load_json

    cfg = cfg or DEFAULT_CONFIG
    vertices = np.load(os.path.join(data_dir, "vertices.npy"))
    faces = np.load(os.path.join(data_dir, "faces.npy"))
    face_tags = np.load(os.path.join(data_dir, "face_tags.npy"))
    points = np.load(os.path.join(data_dir, "cave_points.npy"))
    point_station = np.load(os.path.join(data_dir, "point_station.npy"))
    intensity = np.load(os.path.join(data_dir, "intensity.npy"))
    cameras_spec = load_json(os.path.join(data_dir, "cameras.json"))
    truth = load_json(os.path.join(data_dir, "truth.json"))["probes"]
    anchors = load_json(os.path.join(data_dir, "anchors.json"))
    cell_map = load_json(os.path.join(data_dir, "cell_map.json"))["cells"]
    meta = load_json(os.path.join(data_dir, "meta.json"))
    cameras = {sid: Camera.from_spec(spec) for sid, spec in cameras_spec.items()}
    return Dataset(
        cfg=cfg, vertices=vertices, faces=faces, face_tags=face_tags, cell_map=cell_map,
        cameras=cameras, truth=truth, anchors=anchors, points=points,
        point_station=point_station, intensity=intensity,
        profile=meta.get("profile", {}), structure_specs=meta.get("structure_specs", {}),
    )
