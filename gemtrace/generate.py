"""Fixed-integer-seed sample generator.

Running ``python -m gemtrace.cli generate`` (or ``./run.sh``) writes a complete
evaluation bundle into ``data/``:

* ``params.json``        — seed, units, MC/tolerance/gap/local-update config;
* ``gem_mesh.json``      — 120-facet multifacet cut (triangle soup, stable ids);
* ``setting.json``       — annular seat + 6 metal claws (mesh + box specs);
* ``materials.json``     — dimensionless IOR and normalized absorption;
* ``scene.json``         — light direction, camera, canonical rays;
* ``gap_fixture_w{1,2}.json`` — two hand-constructed gap-width occlusion samples;
* ``gap_fixture_truth.json``  — hand-derived slab-interval leak regions;
* ``truth.json``         — independent refraction / critical-angle / irradiance oracle.

Generation is a pure function of the fixed seed: re-running it rewrites
byte-identical files.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from .gap import (
    build_seat_mesh_dict,
    combine_mesh_dicts,
    hand_derive_fixture,
    prong_box_spec,
    prong_mesh_dict,
)
from .geom import mesh_from_dict, validate_or_raise
from .reports import dump_json
from .rng import splitmix64_scalar
from .truth import reference_canonical_paths, reference_irradiance, ref_intersect

SEED = 20261206
N_SECTORS = 12


def _seed_unit(seed: int, key: int) -> float:
    return splitmix64_scalar(seed * 1_000_003 + key) / float(1 << 64)


def _ring(n: int, radius: float, z: float, phase: float, seed: int, key0: int,
          jitter_r: float = 0.0, jitter_z: float = 0.0) -> np.ndarray:
    pts = []
    for i in range(n):
        u1 = _seed_unit(seed, key0 + i * 2)
        u2 = _seed_unit(seed, key0 + i * 2 + 1)
        r = radius + (u1 - 0.5) * 2.0 * jitter_r
        zz = z + (u2 - 0.5) * 2.0 * jitter_z
        a = 2.0 * math.pi * i / n + phase
        pts.append([r * math.cos(a), r * math.sin(a), zz])
    return np.asarray(pts, dtype=np.float64)


def _oriented_triangle(points: np.ndarray, hint_center: np.ndarray) -> tuple[list[list[float]], list[float]]:
    n = np.cross(points[1] - points[0], points[2] - points[0])
    n = n / max(np.linalg.norm(n), 1e-300)
    centroid = points.mean(axis=0)
    if float(np.dot(n, centroid - hint_center)) < 0:
        points = points[[0, 2, 1]]
        n = -n
    return points.tolist(), n.tolist()


def build_gem_dict(seed: int) -> dict[str, Any]:
    n = N_SECTORS
    ref_center = np.array([0.0, 0.0, -0.2])
    table = _ring(n, 2.10, 2.90, 0.0, seed, 100, jitter_r=0.05, jitter_z=0.0)
    crown_mid = _ring(n, 3.55, 1.55, math.pi / n, seed, 200, jitter_r=0.07, jitter_z=0.03)
    girdle_top = _ring(n, 5.00, 0.55, 0.0, seed, 300, jitter_r=0.04, jitter_z=0.02)
    girdle_bot = _ring(n, 5.00, -0.25, 0.0, seed, 400, jitter_r=0.04, jitter_z=0.02)
    pavilion = _ring(n, 2.70, -2.30, math.pi / n, seed, 500, jitter_r=0.06, jitter_z=0.03)
    table_center = np.array([0.0, 0.0, 2.90])
    culet = np.array([0.0, 0.0, -3.30])

    vertices: list[list[float]] = []
    faces: list[list[int]] = []
    facet_ids: list[str] = []
    groups: list[str] = []
    normals: list[list[float]] = []
    fid = 0

    def add_tri(points: np.ndarray, group: str) -> None:
        nonlocal fid
        oriented, normal = _oriented_triangle(points, ref_center)
        base = len(vertices)
        vertices.extend(oriented)
        faces.append([base, base + 1, base + 2])
        fid += 1
        facet_ids.append(f"F{fid:04d}")
        groups.append(group)
        normals.append(normal)

    def strip(r0: np.ndarray, r1: np.ndarray, group: str) -> None:
        for i in range(n):
            j = (i + 1) % n
            add_tri(np.array([r0[i], r0[j], r1[i]]), group)
            add_tri(np.array([r0[j], r1[j], r1[i]]), group)

    for i in range(n):  # table fan
        j = (i + 1) % n
        add_tri(np.array([table_center, table[i], table[j]]), "table")
    strip(table, crown_mid, "crown_star")
    strip(crown_mid, girdle_top, "crown_bezel")
    strip(girdle_top, girdle_bot, "girdle")
    strip(girdle_bot, pavilion, "pavilion_main")
    for i in range(n):  # pavilion to culet
        j = (i + 1) % n
        add_tri(np.array([pavilion[i], pavilion[j], culet]), "pavilion_tip")

    return {
        "schema": "gemtrace.mesh/v1", "name": "multifacet_gem", "unit": "mm",
        "length_scale_to_mm": 1.0, "seed": seed, "n_sectors": n,
        "vertices": vertices, "faces": faces, "facet_ids": facet_ids,
        "groups": groups, "normals": normals,
        "geometry_spec": {
            "rings": {
                "table": {"radius_mm": 2.10, "z_mm": 2.90, "phase_rad": 0.0},
                "crown_mid": {"radius_mm": 3.55, "z_mm": 1.55, "phase_rad": "pi/N"},
                "girdle_top": {"radius_mm": 5.00, "z_mm": 0.55, "phase_rad": 0.0},
                "girdle_bot": {"radius_mm": 5.00, "z_mm": -0.25, "phase_rad": 0.0},
                "pavilion": {"radius_mm": 2.70, "z_mm": -2.30, "phase_rad": "pi/N"},
                "culet_z_mm": -3.30,
            },
            "girdle_radius_mm": 5.0,
        },
    }


def build_fixture_specs() -> list[dict[str, Any]]:
    common_grid = {"z_min": -0.24, "z_max": 0.40, "n_z": 8, "phi_deg": 0.0}
    view = [0.8, 0.0, 0.6]
    specs = []
    for fid, g in (("gap_fixture_w1", 0.12), ("gap_fixture_w2", 0.40)):
        seat = {"id": "seat",
                "x_min": round(5.0 + g, 4), "x_max": round(5.0 + g + 0.80, 4),
                "y_min": -0.50, "y_max": 0.50,
                "z_min": -1.20, "z_max": 0.22}
        claw = {"id": "claw", "x_min": 4.20, "x_max": 5.50,
                "y_min": -0.32, "y_max": 0.32,
                "z_min": 0.57, "z_max": 1.80}
        specs.append({
            "schema": "gemtrace.gap_fixture/v1", "id": fid, "width_mm": g,
            "r_gem": 5.0, "cell_radial_fraction": 0.5,
            "grid": common_grid, "view_dir": view,
            "construction_note": "Hand-constructed 2D cross-section at claw azimuth; "
                                 "parallel visibility rays V=(0.8,0,0.6); boxes are axis-aligned.",
            "boxes": [seat, claw],
        })
    return specs


def generate_all(data_dir: str | Path, seed: int = SEED) -> dict[str, Any]:
    data = Path(data_dir)
    data.mkdir(parents=True, exist_ok=True)

    params = {
        "schema": "gemtrace.params/v1",
        "sample_id": "multifacet_round_seed_%d" % seed,
        "seed": int(seed),
        "generator": {"name": "gemtrace.fixed_seed_generator", "version": "1.0.0",
                      "rng": "SplitMix64", "note": "all jitter is a pure function of seed"},
        "units": {"length": "mm", "length_scale_to_mm": 1.0, "angle": "degree",
                  "absorption": "dimensionless kappa = alpha[1/mm] * L_ref[1 mm]"},
        "geometry": {"n_sectors": N_SECTORS, "girdle_radius_mm": 5.0,
                     "gem_center_reference_mm": [0.0, 0.0, -0.2]},
        "mc": {"n_samples": 36864, "strata_side": 192, "max_bounces": 16,
               "sampler": "seeded polar-stratified aperture with SplitMix64 jitter"},
        "tolerance": {"direction_abs": 1e-7, "direction_independent": 1e-9,
                      "irradiance_rel_strong": 0.05, "irradiance_rel": 0.08,
                      "irradiance_strong_floor": 1e-2,
                      "irradiance_significant_floor": 1e-4,
                      "irradiance_abs": 5e-5, "hotspot_pos_mm": 0.25,
                      "hotspot_intensity_rel": 0.08, "gap_cell_exact": 0.0,
                      "local_compare_abs": 2e-3, "hotspot_top_k": 8},
        "gap": {"nominal_width_mm": 0.22,
                "width_sweep_mm": [0.05, 0.10, 0.15, 0.22, 0.30, 0.45, 0.60],
                "phi_bins": 72, "z_bins": 28, "z_min_mm": -0.30, "z_max_mm": 0.80,
                "visibility_rays": 16, "source_leak_irradiance": 0.8,
                "prong_phis_deg": [0, 60, 120, 180, 240, 300]},
        "local_update": {"facet": "auto_tir_max",
                         "translate_mm": [0.06, 0.02, 0.0],
                         "rotate_axis": [0.0, 1.0, 0.0], "rotate_deg": 1.5},
        "fixtures": ["gap_fixture_w1", "gap_fixture_w2"],
    }

    gem_dict = build_gem_dict(seed)
    gem = mesh_from_dict(gem_dict)
    validate_or_raise(gem)
    dump_json(data / "params.json", params)
    dump_json(data / "gem_mesh.json", gem_dict)

    materials = {
        "air": {"name": "air", "kind": "dielectric", "ior": 1.000293,
                "absorption_coeff_per_mm": 0.0, "absorption_kappa": 0.0,
                "reference_length_mm": 1.0},
        "gem": {"name": "designer_corundum", "kind": "dielectric", "ior": 1.762,
                "absorption_coeff_per_mm": 0.016, "absorption_kappa": 0.016,
                "reference_length_mm": 1.0},
        "metal": {"name": "18k_gold", "kind": "opaque_metal",
                  "ior_complex": [0.47, 2.13], "ior": 0.47,
                  "reflectance": 0.93, "opaque": True,
                  "absorption_coeff_per_mm": 8.0, "absorption_kappa": 8.0,
                  "reference_length_mm": 1.0},
    }
    dump_json(data / "materials.json", materials)

    gap_cfg = params["gap"]
    seat_dict = build_seat_mesh_dict(5.0, gap_cfg["nominal_width_mm"])
    prong_boxes = [prong_box_spec(phi) for phi in gap_cfg["prong_phis_deg"]]
    prong_dicts = [prong_mesh_dict(b) for b in prong_boxes]
    metal_mesh_dict = combine_mesh_dicts([seat_dict] + prong_dicts, name="metal_setting")
    setting = {
        "schema": "gemtrace.setting/v1", "r_girdle_mm": 5.0,
        "nominal_gap_mm": gap_cfg["nominal_width_mm"],
        "seat_spec": seat_dict["seat_spec"], "prong_boxes": prong_boxes,
        "metal_mesh": metal_mesh_dict,
    }
    from .geom import mesh_from_dict as _mfd
    validate_or_raise(_mfd(metal_mesh_dict))
    dump_json(data / "setting.json", setting)

    # ---- light / camera / canonical rays ------------------------------------
    light_dir = np.asarray([0.55, 0.15, -0.82], dtype=np.float64)
    light_dir = light_dir / np.linalg.norm(light_dir)
    crown_bezel = [fi for fi, g in enumerate(gem.groups) if g == "crown_bezel"]
    best_fi = max(crown_bezel, key=lambda fi: float(np.dot(gem.geom_normals[fi], -light_dir)))
    target_center = gem.centroids[best_fi]
    primary_origin = target_center - light_dir * 10.0
    probe = ref_intersect(primary_origin[None, :], light_dir[None, :], gem.tri_verts)
    if not bool(probe["hit"][0]):
        raise RuntimeError("primary ray did not hit gem")
    entry_fi = int(probe["face"][0])
    entry_point = probe["point"][0]
    e1, e2 = _beam_basis(light_dir)
    offsets = [(0.0, 0.0), (0.75, 0.25), (-0.65, 0.55), (0.35, -0.75), (-0.45, -0.35)]
    canonical_rays = []
    ray_id = 0
    for dx, dy in offsets:
        ray_id += 1
        origin = primary_origin + e1 * dx + e2 * dy
        chk = ref_intersect(origin[None, :], light_dir[None, :], gem.tri_verts)
        if not bool(chk["hit"][0]):
            continue
        rid = "ray_primary" if ray_id == 1 and dx == 0.0 and dy == 0.0 else f"ray_aux_{ray_id}"
        canonical_rays.append({"id": rid, "role": "primary_fixed_incidence" if rid == "ray_primary" else "canonical_sampled",
                               "origin": [round(float(x), 9) for x in origin],
                               "direction": [round(float(x), 12) for x in light_dir],
                               "lateral_offset_mm": [dx, dy]})
    scene = {
        "schema": "gemtrace.scene/v1",
        "light": {"type": "directional_beam", "direction": [round(float(x), 12) for x in light_dir],
                  "propagation": "direction vector points from source toward gem",
                  "source_irradiance_scale": 1.0, "beam_radius_mm": 0.45,
                  "source_position_hint_mm": [float(-light_dir[0] * 20), float(-light_dir[1] * 20),
                                              float(20 - light_dir[2] * 20)]},
        "camera": {"position": [13.5, -9.5, 8.5], "target": [0.0, 0.0, -0.3],
                   "up": [0.0, 0.0, 1.0], "fov_deg": 40, "lens_radius_mm": 0.35},
        "primary_entry_facet_id": gem.facet_ids[entry_fi],
        "primary_entry_facet_index": entry_fi,
        "primary_entry_point_mm": [round(float(x), 9) for x in entry_point],
        "canonical_rays": canonical_rays,
    }
    dump_json(data / "scene.json", scene)

    # ---- hand-constructed gap fixtures + hand truth ------------------------
    fixture_truth: dict[str, Any] = {"schema": "gemtrace.gap_fixture_truth/v1", "fixtures": {}}
    for spec in build_fixture_specs():
        dump_json(data / f"{spec['id']}.json", spec)
        fixture_truth["fixtures"][spec["id"]] = hand_derive_fixture(spec)
    dump_json(data / "gap_fixture_truth.json", fixture_truth)

    # ---- independent analytical/reference truth -----------------------------
    canon_truth = reference_canonical_paths(gem, materials, canonical_rays,
                                             max_bounces=int(params["mc"]["max_bounces"]))
    irr_truth = reference_irradiance(gem, materials, scene["light"], entry_point, seed,
                                     n_radial=160, n_angular=160,
                                     top_k=int(params["tolerance"]["hotspot_top_k"]))
    designated = max(irr_truth["hotspots"], key=lambda h: h["intensity"]) if irr_truth["hotspots"] else None
    truth = {
        "schema": "gemtrace.truth/v1", "seed": int(seed),
        "generator_seed": seed,
        "refraction_designated_facet": scene["primary_entry_facet_id"],
        "refraction_checks": canon_truth["refraction_checks"],
        "critical_verdicts": canon_truth["verdicts"],
        "tir_escape_faces": canon_truth["escape_faces"],
        "reference_paths": canon_truth["paths"],
        "irradiance_reference": irr_truth,
        "designated_irradiance_facet": designated["facet_id"] if designated else None,
        "designated_irradiance_value": designated["intensity"] if designated else None,
        "tolerances": params["tolerance"],
    }
    dump_json(data / "truth.json", truth)

    return {"data_dir": str(data), "n_facets": gem.n_faces,
            "primary_entry_facet": scene["primary_entry_facet_id"],
            "canonical_rays": [r["id"] for r in canonical_rays],
            "truth_escape_faces": truth["tir_escape_faces"],
            "designated_irradiance_facet": truth["designated_irradiance_facet"]}


def _beam_basis(d: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    d = d / np.linalg.norm(d)
    helper = np.array([0.0, 0.0, 1.0]) if abs(float(d[2])) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = np.cross(helper, d); e1 /= np.linalg.norm(e1)
    e2 = np.cross(d, e1); e2 /= np.linalg.norm(e2)
    return e1, e2
