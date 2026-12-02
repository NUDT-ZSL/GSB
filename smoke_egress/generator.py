"""Fixed-seed generator for the evacuation-corridor scenario.

Produces, in one run:

* ``scene.json``        — corridor spec, complete patch subdivision (frames,
  materials, emissions), light sources, viewpoint sequence, analytic
  form-factor check pairs and versions;
* ``smoke_field.npz``   — node-grid extinction coefficient field (fixed seed,
  non-uniform along the corridor depth) + ``smoke_field_grid.csv``;
* ``reference_irradiance.json`` — analytic point-source cosine-law reference
  irradiance at route sample points;
* ``scene_manifest.json`` — file hashes and version ids.

The geometry is an L-shaped (one 90-degree bend) extruded corridor with the
emergency lights at the near end and at the corner.  All patch rectangles are
axis-aligned so the closed-form view-factor references apply.
"""

from __future__ import annotations
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import (
    BETA_MAX,
    MASTER_SEED,
    POWER_MAX_LM,
    POWER_MIN_LM,
    SCENE_SCHEMA,
)
from .geometry import (
    Patch,
    make_patch,
    vf_parallel_opposed,
    vf_perpendicular_shared_edge,
)
from .smoke_field import SmokeField


@dataclass
class CorridorSpec:
    lx: float = 14.0                 # near-leg centerline length to corner
    ly: float = 12.0                  # far-leg centerline length
    width: float = 2.4                # corridor clear width
    height: float = 3.0
    near_cell: float = 1.6            # target floor/ceiling strip length (near leg)
    corner_split: int = 2             # corner pad grid subdivisions per axis
    far_cell: float = 1.8             # target strip length (far leg)
    wall_cell: float = 1.6            # target wall strip length
    vertical_bands: int = 2          # vertical wall bands
    vp_spacing: float = 1.6
    vp_start: float = 1.0
    view_z: float = 0.15              # horizontal measurement sensor height
    fixture_long: float = 0.60
    fixture_short: float = 0.24
    fixture_z_offset: float = 0.03
    power_near_lm: float = 1800.0
    power_corner_lm: float = 2600.0
    rho_floor: float = 0.35
    rho_ceiling: float = 0.70
    rho_wall: float = 0.55
    smoke_grid_dx: float = 0.5
    smoke_strength: float = 1.0       # global multiplier for generated beta
    seed: int = MASTER_SEED

    @property
    def half_width(self) -> float:
        return self.width / 2.0

    @property
    def total_length(self) -> float:
        return self.lx + self.ly

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Scene:
    spec: CorridorSpec
    patches: list[Patch]
    lights: list[dict[str, Any]]
    viewpoints: list[dict[str, Any]]
    reference_points: list[dict[str, Any]]
    form_factor_checks: list[dict[str, Any]]
    field: SmokeField
    versions: dict[str, str] = field(default_factory=dict)
    seed: int = MASTER_SEED

    def patch_by_id(self) -> dict[str, Patch]:
        return {p.patch_id: p for p in self.patches}

    def light_config_version(self) -> str:
        payload = json.dumps(
            [{k: light[k] for k in ("light_id", "power_lm", "position", "normal", "size")}
             for light in self.lights],
            sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        import hashlib
        return "lights-v1-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:10]

    def to_scene_dict(self) -> dict[str, Any]:
        return {
            "schema": SCENE_SCHEMA,
            "seed": int(self.seed),
            "corridor": self.spec.to_dict(),
            "units": {"length": "m", "power": "lm", "illuminance": "lux",
                      "extinction": "1/m"},
            "legal_ranges": {
                "beta": [0.0, BETA_MAX],
                "power_lm": [POWER_MIN_LM, POWER_MAX_LM],
            },
            "patches": [p.to_dict() for p in self.patches],
            "lights": self.lights,
            "viewpoints": self.viewpoints,
            "reference_points": self.reference_points,
            "form_factor_checks": self.form_factor_checks,
            "smoke_field": self.field.metadata(),
            "versions": self.versions,
        }


# ---------------------------------------------------------------------------
# Route geometry
# ---------------------------------------------------------------------------


def route_xy(s: float, spec: CorridorSpec) -> tuple[float, float, tuple[float, float]]:
    """Arc-length position and unit tangent on the L centreline."""
    if s <= spec.lx:
        return float(s), 0.0, (1.0, 0.0)
    y = s - spec.lx
    return float(spec.lx), float(y), (0.0, 1.0)


def _subdivide_length(length: float, target: float) -> int:
    return max(1, int(np.ceil(length / target - 1e-12)))


# ---------------------------------------------------------------------------
# Patch construction
# ---------------------------------------------------------------------------


def _build_floor_ceiling(spec: CorridorSpec, patches: list[Patch],
                         checks: list[dict[str, Any]]) -> None:
    h = spec.half_width
    H = spec.height
    cells: list[tuple[str, str, int, float, float, float, float, str]] = []
    # (zone_id, axis, index, x0, x1, y0, y1)
    # T1 near-leg straight: [0, lx-h] x [-h, h], long axis x
    n1 = _subdivide_length(spec.lx - h, spec.near_cell)
    for k in range(n1):
        x0 = (spec.lx - h) * k / n1
        x1 = (spec.lx - h) * (k + 1) / n1
        cells.append(("T1", "x", k, x0, x1, -h, h))
    # T2 corner pad: [lx-h, lx+h] x [-h, h], split corner_split x corner_split
    cs = max(1, spec.corner_split)
    for ix in range(cs):
        for iy in range(cs):
            x0 = spec.lx - h + 2 * h * ix / cs
            x1 = spec.lx - h + 2 * h * (ix + 1) / cs
            y0 = -h + 2 * h * iy / cs
            y1 = -h + 2 * h * (iy + 1) / cs
            cells.append(("T2", "x", ix * cs + iy, x0, x1, y0, y1))
    # T3 far-leg straight: [lx-h, lx+h] x [h, ly], long axis y
    n3 = _subdivide_length(spec.ly - h, spec.far_cell)
    for k in range(n3):
        y0 = h + (spec.ly - h) * k / n3
        y1 = h + (spec.ly - h) * (k + 1) / n3
        cells.append(("T3", "y", k, spec.lx - h, spec.lx + h, y0, y1))

    for zone, axis, idx, x0, x1, y0, y1 in cells:
        cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        dx, dy = x1 - x0, y1 - y0
        if axis == "x":
            u_axis = (1.0, 0.0, 0.0)
            half_u, half_v = dx / 2.0, dy / 2.0
            side_u, side_v = dx, dy
        else:
            u_axis = (0.0, 1.0, 0.0)
            half_u, half_v = dy / 2.0, dx / 2.0
            side_u, side_v = dy, dx
        fid = f"F-{zone}-{idx:02d}"
        cid = f"C-{zone}-{idx:02d}"
        patches.append(make_patch(
            fid, "floor", (cx, cy, 0.0), (0, 0, 1), u_axis, half_u, half_v,
            reflectance=spec.rho_floor, zone=f"floor-{zone}"))
        patches.append(make_patch(
            cid, "ceiling", (cx, cy, H), (0, 0, -1), u_axis, half_u, half_v,
            reflectance=spec.rho_ceiling, zone=f"ceiling-{zone}"))
        checks.append({
            "check_id": f"FF-PAR-IN-{zone}-{idx:02d}",
            "family": "parallel_opposed",
            "kind": "in_scene",
            "source_patch_id": fid,
            "target_patch_id": cid,
            "params": {"a": float(side_u), "b": float(side_v), "c": float(H)},
            "f_analytic": float(vf_parallel_opposed(side_u, side_v, H)),
        })


def _build_walls(spec: CorridorSpec, patches: list[Patch],
                 checks: list[dict[str, Any]]) -> dict[str, list[str]]:
    h = spec.half_width
    H = spec.height
    bands = max(1, spec.vertical_bands)
    band_h = H / bands
    # code -> (start (x,y), end (x,y), inward normal (nx,ny))
    edges = {
        "S": ((0.0, -h), (spec.lx + h, -h), (0.0, 1.0)),
        "E": ((spec.lx + h, -h), (spec.lx + h, spec.ly), (-1.0, 0.0)),
        "W": ((spec.lx - h, spec.ly), (spec.lx - h, h), (1.0, 0.0)),
        "N": ((spec.lx - h, h), (0.0, h), (0.0, -1.0)),
    }
    strip_ids: dict[str, list[list[str]]] = {code: [] for code in edges}
    strip_lengths: dict[str, list[float]] = {}
    for code, (a2, b2, n2) in edges.items():
        ax, ay = a2
        bx, by = b2
        length = float(np.hypot(bx - ax, by - ay))
        ex, ey = (bx - ax) / length, (by - ay) / length
        n_strips = _subdivide_length(length, spec.wall_cell)
        strip_len = length / n_strips
        strip_lengths[code] = [strip_len] * n_strips
        for k in range(n_strips):
            mid_t = (k + 0.5) / n_strips
            mx = ax + (bx - ax) * mid_t
            my = ay + (by - ay) * mid_t
            band_ids: list[str] = []
            for band in range(bands):
                zc = (band + 0.5) * band_h
                pid = f"W-{code}-{k:02d}-B{band}"
                patches.append(make_patch(
                    pid, "wall", (mx, my, zc), (n2[0], n2[1], 0.0),
                    (ex, ey, 0.0), strip_len / 2.0, band_h / 2.0,
                    reflectance=spec.rho_wall, zone=f"wall-{code}"))
                band_ids.append(pid)
            strip_ids[code].append(band_ids)

    # Outer convex corner B = (lx+h, -h): south last strip x east first strip,
    # one perpendicular shared-edge check per vertical band.
    for band in range(bands):
        src = strip_ids["S"][-1][band]
        tgt = strip_ids["E"][0][band]
        a_len = strip_lengths["S"][-1]
        b_len = strip_lengths["E"][0]
        c_len = band_h
        checks.append({
            "check_id": f"FF-PERP-IN-CORNER-B{band}",
            "family": "perp_shared_edge",
            "kind": "in_scene",
            "source_patch_id": src,
            "target_patch_id": tgt,
            "params": {"a": float(a_len), "b": float(b_len), "c": float(c_len)},
            "f_analytic": float(vf_perpendicular_shared_edge(a_len, b_len, c_len)),
        })
    return strip_ids


def _build_openings(spec: CorridorSpec, patches: list[Patch]) -> None:
    h = spec.half_width
    H = spec.height
    patches.append(make_patch(
        "O-NEAR", "opening", (0.0, 0.0, H / 2.0), (1.0, 0.0, 0.0),
        (0.0, 1.0, 0.0), h, H / 2.0, reflectance=0.0, zone="opening-near"))
    patches.append(make_patch(
        "O-FAR", "opening", (spec.lx, spec.ly, H / 2.0), (0.0, -1.0, 0.0),
        (1.0, 0.0, 0.0), h, H / 2.0, reflectance=0.0, zone="opening-far"))


def _build_lights(spec: CorridorSpec, patches: list[Patch]) -> list[dict[str, Any]]:
    h = spec.half_width
    H = spec.height
    fy = spec.fixture_short / 2.0
    fx = spec.fixture_long / 2.0
    z = H - spec.fixture_z_offset
    definitions = [
        ("L_NEAR", "P-L-NEAR", "近端应急灯", "near_end",
         (2.0, 0.0, z), spec.power_near_lm),
        ("L_CORNER", "P-L-CORNER", "转角应急灯", "corner",
         (spec.lx, 0.0, z), spec.power_corner_lm),
    ]
    lights: list[dict[str, Any]] = []
    for light_id, patch_id, name, role, pos, power in definitions:
        area = spec.fixture_long * spec.fixture_short
        patches.append(make_patch(
            patch_id, "light", pos, (0.0, 0.0, -1.0), (1.0, 0.0, 0.0),
            fx, fy, reflectance=0.0, emission=float(power / area),
            zone=f"light-{light_id}", light_id=light_id))
        lights.append({
            "light_id": light_id,
            "name": name,
            "location_role": role,
            "power_lm": float(power),
            "position": [float(pos[0]), float(pos[1]), float(pos[2])],
            "normal": [0.0, 0.0, -1.0],
            "size": [float(spec.fixture_long), float(spec.fixture_short)],
            "fixture_patch_id": patch_id,
            "fixture_area": float(area),
            "power_range_lm": [POWER_MIN_LM, POWER_MAX_LM],
        })
    return lights


def _build_viewpoints(spec: CorridorSpec) -> list[dict[str, Any]]:
    viewpoints: list[dict[str, Any]] = []
    s = spec.vp_start
    idx = 0
    while s <= spec.total_length - 0.2:
        x, y, tangent = route_xy(s, spec)
        viewpoints.append({
            "vp_id": f"V{idx:02d}",
            "index": idx,
            "s": float(s),
            "position": [float(x), float(y), float(spec.view_z)],
            "sensor_normal": [0.0, 0.0, 1.0],
            "tangent": [float(tangent[0]), float(tangent[1]), 0.0],
            "leg": "near" if s <= spec.lx else "far",
        })
        idx += 1
        s += spec.vp_spacing
    return viewpoints


def _analytic_direct_at(point: tuple[float, float, float],
                        normal: tuple[float, float, float],
                        lights: list[dict[str, Any]]) -> dict[str, Any]:
    """Independent closed-form direct illuminance: cosine-law Lambertian
    point sources ``E = sum P cos_alpha cos_beta / (pi d^2)``."""
    p = np.asarray(point, dtype=float)
    n = np.asarray(normal, dtype=float)
    total = 0.0
    per_light = []
    for light in lights:
        c = np.asarray(light["position"], dtype=float)
        nl = np.asarray(light["normal"], dtype=float)
        delta = p - c
        dist = float(np.linalg.norm(delta))
        ray = delta / dist                      # light -> point
        cos_emitter = max(0.0, float(nl @ ray))
        to_light = -ray
        cos_receiver = max(0.0, float(n @ to_light))
        contribution = float(light["power_lm"]) * cos_emitter * cos_receiver / (
            math.pi * dist * dist)
        total += contribution
        per_light.append({
            "light_id": light["light_id"],
            "distance_m": dist,
            "cos_emitter": cos_emitter,
            "cos_receiver": cos_receiver,
            "contribution_lux": contribution,
        })
    return {"analytic_direct_lux": float(total), "per_light": per_light}

def _build_reference_points(spec: CorridorSpec,
                            lights: list[dict[str, Any]]) -> list[dict[str, Any]]:
    fractions = [0.06, 0.17, 0.31, 0.44, 0.52, 0.63, 0.78, 0.92]
    ref_s = [float(f * spec.total_length) for f in fractions]
    points = []
    for i, s in enumerate(ref_s):
        x, y, _ = route_xy(s, spec)
        point = (x, y, 0.0)
        ref = _analytic_direct_at(point, (0.0, 0.0, 1.0), lights)
        points.append({
            "ref_id": f"R{i:02d}",
            "s": float(s),
            "position": [float(x), float(y), 0.0],
            "sensor_normal": [0.0, 0.0, 1.0],
            "model": "Lambertian point-source cosine law (smoke-free, direct only)",
            **ref,
        })
    return points


def _build_canonical_checks() -> list[dict[str, Any]]:
    """Standalone canonical rectangle pairs with published closed-form F."""
    checks: list[dict[str, Any]] = []
    # parallel opposed 2x2 at separation 1
    a = make_patch("CAN-PAR-A", "reference", (0, 0, 0), (0, 0, 1),
                   (1, 0, 0), 1.0, 1.0)
    b = make_patch("CAN-PAR-B", "reference", (0, 0, 1), (0, 0, -1),
                   (1, 0, 0), 1.0, 1.0)
    checks.append({
        "check_id": "FF-CAN-PAR-2x2-c1",
        "family": "parallel_opposed",
        "kind": "canonical",
        "source_patch": a.to_dict(),
        "target_patch": b.to_dict(),
        "params": {"a": 2.0, "b": 2.0, "c": 1.0},
        "f_analytic": float(vf_parallel_opposed(2.0, 2.0, 1.0)),
    })
    # parallel opposed 1.6 x 2.4 at separation 3
    a2 = make_patch("CAN-PAR2-A", "reference", (7, 0, 0), (0, 0, 1),
                    (1, 0, 0), 0.8, 1.2)
    b2 = make_patch("CAN-PAR2-B", "reference", (7, 0, 3), (0, 0, -1),
                    (1, 0, 0), 0.8, 1.2)
    checks.append({
        "check_id": "FF-CAN-PAR-16x24-c3",
        "family": "parallel_opposed",
        "kind": "canonical",
        "source_patch": a2.to_dict(),
        "target_patch": b2.to_dict(),
        "params": {"a": 1.6, "b": 2.4, "c": 3.0},
        "f_analytic": float(vf_parallel_opposed(1.6, 2.4, 3.0)),
    })
    # perpendicular shared edge 1 x 1 x 1
    p1 = make_patch("CAN-PERP-A", "reference", (0.5, 0, 0.5), (0, 1, 0),
                    (1, 0, 0), 0.5, 0.5)
    p2 = make_patch("CAN-PERP-B", "reference", (0, 0.5, 0.5), (1, 0, 0),
                    (0, 1, 0), 0.5, 0.5)
    checks.append({
        "check_id": "FF-CAN-PERP-1x1x1",
        "family": "perp_shared_edge",
        "kind": "canonical",
        "source_patch": p1.to_dict(),
        "target_patch": p2.to_dict(),
        "params": {"a": 1.0, "b": 1.0, "c": 1.0},
        "f_analytic": float(vf_perpendicular_shared_edge(1.0, 1.0, 1.0)),
    })
    # perpendicular shared edge with the real corner-strip dimensions
    aa, bb, cc = 1.52, 1.4666666667, 1.5
    q1 = make_patch("CAN-PERP2-A", "reference", (aa / 2, 0, cc / 2), (0, 1, 0),
                     (1, 0, 0), aa / 2, cc / 2)
    q2 = make_patch("CAN-PERP2-B", "reference", (0, bb / 2, cc / 2), (1, 0, 0),
                     (0, 1, 0), bb / 2, cc / 2)
    checks.append({
        "check_id": "FF-CAN-PERP-CORNER",
        "family": "perp_shared_edge",
        "kind": "canonical",
        "source_patch": q1.to_dict(),
        "target_patch": q2.to_dict(),
        "params": {"a": aa, "b": bb, "c": cc},
        "f_analytic": float(vf_perpendicular_shared_edge(aa, bb, cc)),
    })
    return checks


def generate_smoke_field(spec: CorridorSpec) -> SmokeField:
    """Fixed-seed non-uniform extinction field with deep-concentration plumes."""
    rng = np.random.default_rng(spec.seed + 101)
    dx = spec.smoke_grid_dx
    x_min, x_max = -1.0, spec.lx + spec.half_width + 1.0
    y_min, y_max = -2.0, spec.ly + 1.0
    xs = np.arange(x_min, x_max + 0.5 * dx, dx)
    ys = np.arange(y_min, y_max + 0.5 * dx, dx)
    xg, yg = np.meshgrid(xs, ys)
    strength = spec.smoke_strength

    def gauss(cx: float, cy: float, sx: float, sy: float, amp: float) -> np.ndarray:
        return amp * np.exp(-((xg - cx) ** 2 / (2 * sx * sx)
                              + (yg - cy) ** 2 / (2 * sy * sy)))

    beta = np.full_like(xg, 0.06, dtype=float)
    # main dense plume in the deep far leg (the eventual blind section)
    beta += strength * gauss(spec.lx, 6.2, 1.15, 2.10, 0.95)
    # secondary plume around the corner
    beta += strength * gauss(spec.lx, 1.6, 1.35, 1.15, 0.45)
    # light haze near the near end
    beta += strength * gauss(2.6, 0.0, 1.70, 1.05, 0.16)
    # fixed-seed irregular blobs
    for _ in range(5):
        cx = float(rng.uniform(0.0, spec.lx + spec.half_width))
        cy = float(rng.uniform(-spec.half_width, spec.ly))
        sx = float(rng.uniform(0.6, 1.6))
        sy = float(rng.uniform(0.6, 1.8))
        amp = float(rng.uniform(0.05, 0.20)) * strength
        beta += gauss(cx, cy, sx, sy, amp)
    # mild depth trend inside the far leg
    far_mask = ((xg >= spec.lx - spec.half_width)
                & (xg <= spec.lx + spec.half_width)
                & (yg >= spec.half_width))
    beta += strength * 0.10 * np.clip((yg - spec.half_width) / (spec.ly - spec.half_width),
                                      0.0, 1.0) * far_mask
    beta = np.clip(beta, 0.0, BETA_MAX - 0.1)

    params = {
        "generator": "smoke_egress.generator.generate_smoke_field",
        "seed": spec.seed + 101,
        "background_beta": 0.06,
        "plumes": [
            {"center": [spec.lx, 6.2], "sigma": [1.15, 2.10], "amplitude": 0.95},
            {"center": [spec.lx, 1.6], "sigma": [1.35, 1.15], "amplitude": 0.45},
            {"center": [2.6, 0.0], "sigma": [1.70, 1.05], "amplitude": 0.16},
        ],
        "random_blob_count": 5,
        "strength": strength,
        "grid_spacing": [dx, dx],
    }
    field = SmokeField(version="", seed=spec.seed + 101, xs=xs, ys=ys, beta=beta,
                       generator_params=params)
    field.version = field.version_id(revision=1)
    return field


def build_scene(seed: int = MASTER_SEED, spec: CorridorSpec | None = None) -> Scene:
    spec = spec or CorridorSpec(seed=seed)
    if seed != MASTER_SEED and spec.seed == MASTER_SEED:
        spec.seed = seed
    patches: list[Patch] = []
    checks: list[dict[str, Any]] = []
    _build_floor_ceiling(spec, patches, checks)
    _build_walls(spec, patches, checks)
    _build_openings(spec, patches)
    lights = _build_lights(spec, patches)
    viewpoints = _build_viewpoints(spec)
    reference_points = _build_reference_points(spec, lights)
    checks.extend(_build_canonical_checks())
    field = generate_smoke_field(spec)
    scene = Scene(
        spec=spec, patches=patches, lights=lights, viewpoints=viewpoints,
        reference_points=reference_points, form_factor_checks=checks,
        field=field, seed=spec.seed,
    )
    scene.versions = {
        "scene_version": "scene-v1-" + field.content_hash()[:8],
        "smoke_version": field.version,
        "light_config_version": scene.light_config_version(),
        "seed": str(spec.seed),
    }
    return scene


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_scene(scene: Scene, scene_dir: str | Path) -> Path:
    out = Path(scene_dir)
    out.mkdir(parents=True, exist_ok=True)
    scene.field.version = scene.versions["smoke_version"]
    scene.field.save(out)
    scene_dict = scene.to_scene_dict()
    with (out / "scene.json").open("w", encoding="utf-8") as handle:
        json.dump(scene_dict, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    with (out / "reference_irradiance.json").open("w", encoding="utf-8") as handle:
        json.dump({
            "schema": "smoke-egress-reference-irradiance/v1",
            "seed": scene.seed,
            "model": "analytic Lambertian point-source cosine law, smoke-free direct",
            "points": scene.reference_points,
        }, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    manifest = {
        "schema": "smoke-egress-scene-manifest/v1",
        "seed": scene.seed,
        "versions": scene.versions,
        "files": {
            name: {"sha256": _sha256_file(out / name)}
            for name in ("scene.json", "smoke_field.npz", "smoke_field_grid.csv",
                         "reference_irradiance.json")
        },
        "counts": {
            "patches": len(scene.patches),
            "lights": len(scene.lights),
            "viewpoints": len(scene.viewpoints),
            "reference_points": len(scene.reference_points),
            "form_factor_checks": len(scene.form_factor_checks),
            "grid_nodes": int(scene.field.beta.size),
        },
    }
    with (out / "scene_manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return out


def generate_scene(scene_dir: str | Path, seed: int = MASTER_SEED) -> Scene:
    scene = build_scene(seed=seed)
    write_scene(scene, scene_dir)
    return scene
