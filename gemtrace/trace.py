"""GemTrace path-tracing kernel.

The Monte Carlo estimator samples the fixed-angle collimated beam aperture
with a seeded polar-stratified sampler (SplitMix64 jitter).  Every sampled ray
is then propagated along its deterministic bilateral Snell chain:

* entry air -> gem: Fresnel transmission weight into the stone;
* internal hit: Beer absorption over the segment, critical-angle TIR test;
  TIR -> specular reflection with unit weight; otherwise a transmission exit
  is accumulated on the hit facet with Fresnel ``T`` and the reflected chain
  continues with weight ``R``.

The kernel never uses mutable/global random state; per-sample streams are
pure functions of ``(seed, sample_id, draw_tag)``.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .gap import analyze_main_gap, run_fixture_kernel
from .diagnosis import build_diagnosis
from .geom import Mesh, validate_or_raise
from .optics import (
    beer_transmittance,
    fresnel_unpolarized,
    normalize,
    refract_glsl,
    reflect_direction,
)
from .reports import dump_json, write_csv, write_text
from .rng import seeded_uniform
from .sampleio import load_inputs
from .views import render_views

EPS_OFFSET = 1e-6
EVENT_ENTRY = 0
EVENT_TIR = 1
EVENT_EXIT = 2


def basis_from_direction(direction: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    d = normalize(np.asarray(direction, dtype=np.float64))
    helper = np.array([0.0, 0.0, 1.0]) if abs(float(d[2])) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = normalize(np.cross(helper, d))
    e2 = normalize(np.cross(d, e1))
    return e1, e2


def sample_beam_states(light: dict[str, Any], entry_point: np.ndarray, seed: int,
                       strata_side: int = 128) -> dict[str, np.ndarray]:
    """Seeded polar-stratified MC samples of the beam aperture.

    Returns origins/dirs/sample ids and the sampling metadata.  Each stratum
    has equal area ``pi R^2 / side^2`` and therefore equal initial power.
    """
    direction = normalize(np.asarray(light["direction"], dtype=np.float64))
    radius = float(light["beam_radius_mm"])
    side = int(strata_side)
    n_samples = side * side
    e1, e2 = basis_from_direction(direction)
    ids = np.arange(n_samples, dtype=np.int64)
    ir = ids // side
    ja = ids % side
    u_r = seeded_uniform(int(seed), ids, tag=11)
    u_a = seeded_uniform(int(seed), ids, tag=23)
    r = radius * np.sqrt((ir + u_r) / side)
    theta = 2.0 * math.pi * (ja + u_a) / side
    offset = e1[None, :] * (r[:, None] * np.cos(theta)[:, None]) \
        + e2[None, :] * (r[:, None] * np.sin(theta)[:, None])
    entry = np.asarray(entry_point, dtype=np.float64)
    origins = entry[None, :] + offset - direction[None, :] * 12.0
    dirs = np.repeat(direction[None, :], n_samples, axis=0)
    return {"origins": origins, "dirs": dirs, "sample_ids": ids,
            "n_samples": n_samples, "strata_side": side, "beam_radius_mm": radius}


def trace_canonical_chain(gem: Mesh, materials: dict[str, Any],
                          origin: np.ndarray, direction: np.ndarray,
                          max_bounces: int = 16) -> list[dict[str, Any]]:
    """Scalar ordered chain for one canonical ray (full event records)."""
    n_air = float(materials["air"]["ior"])
    n_gem = float(materials["gem"]["ior"])
    kappa = float(materials["gem"]["absorption_kappa"])
    from .geom import intersect_rays

    o = np.asarray(origin, dtype=np.float64).copy()
    d = normalize(np.asarray(direction, dtype=np.float64))
    events: list[dict[str, Any]] = []
    inside = False
    for level in range(max_bounces + 1):
        hit = intersect_rays(o[None, :], d[None, :], gem.tri_verts)
        if not bool(hit["hit"][0]):
            events.append({"order": len(events), "event": "miss", "facet_id": None,
                           "facet_index": None, "detail": "no intersection"})
            break
        fi = int(hit["face"][0])
        fid = gem.facet_ids[fi]
        p = hit["point"][0]
        t_len = float(hit["t"][0])
        n_stored = gem.geom_normals[fi]
        if level == 0 or not inside:
            ref = refract_glsl(d, n_stored, n_air, n_gem)
            if ref["tir"]:
                events.append({"order": len(events), "event": "entry_tir_error",
                               "facet_id": fid, "facet_index": fi,
                               "theta_i_deg": ref["theta_i_deg"], "theta_c_deg": ref["theta_c_deg"]})
                break
            _, t_f = fresnel_unpolarized(ref["cos_i"], ref["cos_t"], n_air, n_gem)
            events.append({
                "order": len(events), "event": "entry_refract", "facet_id": fid,
                "facet_index": fi, "group": gem.groups[fi],
                "hit_point_mm": [round(float(x), 9) for x in p],
                "segment_length_mm": round(t_len, 9),
                "incoming_dir": [round(float(x), 12) for x in d],
                "outgoing_dir": [round(float(x), 12) for x in ref["out_dir"]],
                "theta_i_deg": round(ref["theta_i_deg"], 9),
                "theta_t_deg": round(ref["theta_t_deg"], 9),
                "theta_c_deg": ref["theta_c_deg"], "tir": False,
                "fresnel_R": round(float(fresnel_unpolarized(ref["cos_i"], ref["cos_t"], n_air, n_gem)[0]), 12),
                "fresnel_T": round(float(t_f), 12),
            })
            d = ref["out_dir"]
            o = p + d * EPS_OFFSET
            inside = True
            continue
        trans = beer_transmittance(kappa, t_len)
        ref = refract_glsl(d, n_stored, n_gem, n_air)
        theta_c = ref["theta_c_deg"]
        if ref["tir"]:
            r_dir = reflect_direction(d, ref["normal_used"])
            events.append({
                "order": len(events), "event": "tir_reflect", "facet_id": fid,
                "facet_index": fi, "group": gem.groups[fi],
                "hit_point_mm": [round(float(x), 9) for x in p],
                "segment_length_mm": round(t_len, 9),
                "absorption_transmittance": round(trans, 12),
                "incoming_dir": [round(float(x), 12) for x in d],
                "outgoing_dir": [round(float(x), 12) for x in r_dir],
                "reflected_dir": [round(float(x), 12) for x in r_dir],
                "theta_i_deg": round(ref["theta_i_deg"], 9),
                "theta_c_deg": round(theta_c, 9) if theta_c is not None else None,
                "tir": True, "fresnel_R": 1.0, "fresnel_T": 0.0,
                "criterion_basis": f"theta_i {ref['theta_i_deg']:.6f} > theta_c {theta_c:.6f}",
            })
            d = r_dir
            o = p + d * EPS_OFFSET
            continue
        r_f, t_f = fresnel_unpolarized(ref["cos_i"], ref["cos_t"], n_gem, n_air)
        events.append({
            "order": len(events), "event": "exit_transmit", "facet_id": fid,
            "facet_index": fi, "group": gem.groups[fi],
            "hit_point_mm": [round(float(x), 9) for x in p],
            "segment_length_mm": round(t_len, 9),
            "absorption_transmittance": round(trans, 12),
            "incoming_dir": [round(float(x), 12) for x in d],
            "outgoing_dir": [round(float(x), 12) for x in ref["out_dir"]],
            "theta_i_deg": round(ref["theta_i_deg"], 9),
            "theta_t_deg": round(ref["theta_t_deg"], 9),
            "theta_c_deg": round(theta_c, 9) if theta_c is not None else None,
            "tir": False, "fresnel_R": round(float(r_f), 12),
            "fresnel_T": round(float(t_f), 12),
            "criterion_basis": f"theta_i {ref['theta_i_deg']:.6f} <= theta_c {theta_c:.6f}",
        })
        r_dir = reflect_direction(d, ref["normal_used"])
        d = r_dir
        o = p + d * EPS_OFFSET
    return events


def trace_mc_chains(gem: Mesh, materials: dict[str, Any], states: dict[str, np.ndarray],
                    max_bounces: int = 16,
                    initial_power: np.ndarray | float | None = None) -> dict[str, Any]:
    """Vectorized-batch MC chain transport; per-sample facet power rows."""
    from .geom import intersect_rays

    origins = states["origins"]
    dirs = states["dirs"]
    sample_ids = states["sample_ids"]
    n_rays = origins.shape[0]
    n_f = gem.n_faces
    if initial_power is None:
        initial_power = np.full(n_rays, 1.0 / n_rays, dtype=np.float64)
    else:
        initial_power = np.asarray(initial_power, dtype=np.float64)
    n_air = float(materials["air"]["ior"])
    n_gem = float(materials["gem"]["ior"])
    kappa = float(materials["gem"]["absorption_kappa"])

    power_rows = np.zeros((n_rays, n_f), dtype=np.float64)
    hot_weight = np.zeros(n_f, dtype=np.float64)
    hot_position = np.zeros((n_f, 3), dtype=np.float64)
    path_codes: list[list[list[Any]]] = [[] for _ in range(n_rays)]

    o = origins.copy()
    d = dirs.copy()
    weight = np.ones(n_rays, dtype=np.float64)
    inside = np.zeros(n_rays, dtype=bool)
    alive = np.ones(n_rays, dtype=bool)
    exit_events: list[tuple[int, int, float, np.ndarray]] = []

    for level in range(max_bounces + 1):
        active_idx = np.where(alive)[0]
        if active_idx.size == 0:
            break
        hit = intersect_rays(o[active_idx], d[active_idx], gem.tri_verts)
        hit_local = np.where(hit["hit"])[0]
        for li in hit_local:
            i = int(active_idx[li])
            fi = int(hit["face"][li])
            p = hit["point"][li]
            t_len = float(hit["t"][li])
            n_stored = gem.geom_normals[fi]
            if not bool(inside[i]):
                ref = refract_glsl(d[i], n_stored, n_air, n_gem)
                if ref["tir"]:
                    alive[i] = False
                    continue
                _, t_f = fresnel_unpolarized(ref["cos_i"], ref["cos_t"], n_air, n_gem)
                weight[i] *= t_f
                path_codes[i].append([gem.facet_ids[fi], EVENT_ENTRY])
                d[i] = ref["out_dir"]
                o[i] = p + d[i] * EPS_OFFSET
                inside[i] = True
                continue
            weight[i] *= beer_transmittance(kappa, t_len)
            ref = refract_glsl(d[i], n_stored, n_gem, n_air)
            if ref["tir"]:
                r_dir = reflect_direction(d[i], ref["normal_used"])
                path_codes[i].append([gem.facet_ids[fi], EVENT_TIR])
                d[i] = r_dir
                o[i] = p + d[i] * EPS_OFFSET
                continue
            _, t_f = fresnel_unpolarized(ref["cos_i"], ref["cos_t"], n_gem, n_air)
            contrib = float(initial_power[i] * weight[i] * t_f)
            power_rows[i, fi] += contrib
            hot_weight[fi] += contrib
            hot_position[fi] += contrib * p
            exit_events.append((i, fi, contrib, p.copy()))
            path_codes[i].append([gem.facet_ids[fi], EVENT_EXIT])
            r_dir = reflect_direction(d[i], ref["normal_used"])
            weight[i] *= float(fresnel_unpolarized(ref["cos_i"], ref["cos_t"], n_gem, n_air)[0])
            d[i] = r_dir
            o[i] = p + d[i] * EPS_OFFSET
        missed = np.where(~hit["hit"])[0]
        for li in missed:
            alive[int(active_idx[li])] = False

    hotspot_pos = np.zeros((n_f, 3), dtype=np.float64)
    for fi in range(n_f):
        if hot_weight[fi] > 0.0:
            hotspot_pos[fi] = hot_position[fi] / hot_weight[fi]
    return {"power_rows": power_rows, "hotspot_pos": hotspot_pos,
            "hot_weight": hot_weight, "path_codes": path_codes,
            "exit_events": exit_events, "sample_ids": sample_ids}


@dataclass
class TraceBundle:
    inputs: dict[str, Any]
    out_dir: Path
    canonical_paths: list[dict[str, Any]]
    escape_faces: list[str]
    escape_by_ray: dict[str, list[str]]
    mc: dict[str, Any]
    irradiance: dict[str, Any]
    hotspots: list[dict[str, Any]]
    gap_report: dict[str, Any]
    fixture_results: dict[str, Any]


def build_irradiance_report(gem: Mesh, mc_result: dict[str, Any], seed: int,
                            n_samples: int, tol: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    power = mc_result["power_rows"].sum(axis=0)
    areas = gem.areas
    irradiance = power / np.maximum(areas, 1e-300)
    total_power = float(power.sum())
    facet_rows = []
    for fi, fid in enumerate(gem.facet_ids):
        facet_rows.append({
            "facet_id": fid, "facet_index": fi, "group": gem.groups[fi],
            "centroid_mm": [round(float(x), 6) for x in gem.centroids[fi]],
            "normal": [round(float(x), 9) for x in gem.geom_normals[fi]],
            "area_mm2": round(float(areas[fi]), 9),
            "exit_power": float(power[fi]),
            "irradiance": float(irradiance[fi]),
            "power_share": float(power[fi] / total_power) if total_power > 0 else 0.0,
        })
    order = np.argsort(-irradiance)
    hotspots = []
    for rank, fi in enumerate(order[: int(tol.get("hotspot_top_k", 8))]):
        if irradiance[fi] <= 0:
            continue
        hotspots.append({
            "id": f"H{rank + 1:02d}", "facet_id": gem.facet_ids[fi],
            "facet_index": fi, "group": gem.groups[fi],
            "position_mm": [round(float(x), 6) for x in mc_result["hotspot_pos"][fi]],
            "facet_centroid_mm": [round(float(x), 6) for x in gem.centroids[fi]],
            "intensity": float(irradiance[fi]),
            "exit_power": float(power[fi]),
            "power_share": float(power[fi] / total_power) if total_power > 0 else 0.0,
        })
    sorted_shares = sorted((r["power_share"] for r in facet_rows), reverse=True)
    report = {
        "schema": "gemtrace.irradiance/v1",
        "seed": int(seed),
        "prng": "SplitMix64 (per-sample streams, no global random source)",
        "n_mc_samples": int(n_samples),
        "estimator": "seeded polar-stratified beam aperture MC; deterministic weighted Snell chain per sample",
        "source_irradiance_scale": 1.0,
        "total_exit_power": total_power,
        "n_facets": gem.n_faces,
        "concentration": {
            "top1_share": sorted_shares[0] if sorted_shares else 0.0,
            "top3_share": sum(sorted_shares[:3]),
            "top5_share": sum(sorted_shares[:5]),
            "nonzero_facets": sum(1 for r in facet_rows if r["exit_power"] > 1e-12),
            "dark_facets": sum(1 for r in facet_rows if r["exit_power"] <= 1e-12),
        },
        "facets": facet_rows,
    }
    return report, hotspots


def run_evaluation(data_dir: str | Path, out_dir: str | Path, with_views: bool = True,
                   inputs: dict[str, Any] | None = None) -> TraceBundle:
    out_dir = Path(out_dir)
    reports_dir = out_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    bundle_in = inputs or load_inputs(data_dir)
    params = bundle_in["params"]
    gem = bundle_in["gem"]
    setting = bundle_in["setting"]
    materials = bundle_in["materials"]
    scene = bundle_in["scene"]
    seed = int(params["seed"])
    mc_cfg = params["mc"]
    tol = params["tolerance"]

    validate_or_raise(gem)
    from .geom import mesh_from_dict
    metal = mesh_from_dict(setting["metal_mesh"])
    validate_or_raise(metal)

    # ---- requirement 2/3: canonical ordered paths + escape list -------------
    canonical_paths = []
    escape_set: set[str] = set()
    escape_by_ray: dict[str, list[str]] = {}
    for ray in scene["canonical_rays"]:
        events = trace_canonical_chain(
            gem, materials, np.asarray(ray["origin"]), np.asarray(ray["direction"]),
            max_bounces=int(mc_cfg.get("max_bounces", 16)))
        ray_esc = [e["facet_id"] for e in events if e.get("event") == "exit_transmit"]
        escape_by_ray[ray["id"]] = ray_esc
        escape_set.update(ray_esc)
        canonical_paths.append({"ray_id": ray["id"], "role": ray.get("role", ""),
                                "origin": ray["origin"], "direction": ray["direction"],
                                "facet_sequence": [e["facet_id"] for e in events if e.get("facet_id")],
                                "events": events})
    escape_report = {
        "schema": "gemtrace.escape/v1", "seed": seed,
        "criterion": "critical angle theta_c=asin(n_air/n_gem) at internal gem->air hits",
        "tir_escape_faces": sorted(escape_set),
        "escape_by_ray": escape_by_ray,
        "tir_events": [
            {"ray_id": p["ray_id"], "order": e["order"], "facet_id": e["facet_id"],
             "theta_i_deg": e.get("theta_i_deg"), "theta_c_deg": e.get("theta_c_deg"),
             "basis": e.get("criterion_basis")}
            for p in canonical_paths for e in p["events"] if e.get("event") == "tir_reflect"
        ],
        "exit_events": [
            {"ray_id": p["ray_id"], "order": e["order"], "facet_id": e["facet_id"],
             "theta_i_deg": e.get("theta_i_deg"), "theta_c_deg": e.get("theta_c_deg"),
             "basis": e.get("criterion_basis")}
            for p in canonical_paths for e in p["events"] if e.get("event") == "exit_transmit"
        ],
    }
    dump_json(reports_dir / "ray_paths.json", {"schema": "gemtrace.raypaths/v1",
                                               "seed": seed, "paths": canonical_paths})
    dump_json(reports_dir / "escape_faces.json", escape_report)
    write_csv(reports_dir / "ray_intersections.csv",
              ["ray_id", "order", "event", "facet_id", "facet_index", "theta_i_deg",
               "theta_c_deg", "tir", "out_dir_x", "out_dir_y", "out_dir_z"],
              [[p["ray_id"], e["order"], e["event"], e.get("facet_id"), e.get("facet_index"),
                e.get("theta_i_deg"), e.get("theta_c_deg"), e.get("tir"),
                *(e.get("outgoing_dir", [None, None, None]))]
               for p in canonical_paths for e in p["events"]])

    # ---- requirement 4: seeded MC irradiance + hotspots ---------------------
    primary_entry = np.asarray(scene["primary_entry_point_mm"], dtype=np.float64)
    states = sample_beam_states(scene["light"], primary_entry, seed,
                                strata_side=int(mc_cfg.get("strata_side", 128)))
    mc_result = trace_mc_chains(gem, materials, states,
                                 max_bounces=int(mc_cfg.get("max_bounces", 16)))
    irradiance_report, hotspots = build_irradiance_report(
        gem, mc_result, seed, states["n_samples"], tol)
    dump_json(reports_dir / "irradiance.json", irradiance_report)
    write_csv(reports_dir / "irradiance.csv",
              ["facet_id", "facet_index", "group", "area_mm2", "exit_power",
               "irradiance", "power_share", "centroid_x", "centroid_y", "centroid_z"],
              [[r["facet_id"], r["facet_index"], r["group"], r["area_mm2"],
                r["exit_power"], r["irradiance"], r["power_share"], *r["centroid_mm"]]
               for r in irradiance_report["facets"]])
    dump_json(reports_dir / "hotspots.json",
              {"schema": "gemtrace.hotspots/v1", "seed": seed,
               "n_hotspots": len(hotspots), "hotspots": hotspots})
    write_csv(reports_dir / "hotspots.csv",
              ["hotspot_id", "facet_id", "group", "x_mm", "y_mm", "z_mm",
               "intensity", "exit_power", "power_share"],
              [[h["id"], h["facet_id"], h["group"], *h["position_mm"],
                h["intensity"], h["exit_power"], h["power_share"]] for h in hotspots])
    np.savez_compressed(reports_dir / "mc_contrib.npz",
                        sample_ids=mc_result["sample_ids"],
                        power_rows=mc_result["power_rows"])
    with (reports_dir / "mc_paths.jsonl").open("w", encoding="utf-8", newline="\n") as fh:
        for sid, codes in zip(mc_result["sample_ids"], mc_result["path_codes"]):
            fh.write(json.dumps({"sample_id": int(sid), "path": codes},
                                ensure_ascii=False, sort_keys=True) + "\n")

    # ---- requirement 5: gap leakage + fixtures ------------------------------
    gap_report = analyze_main_gap(params, setting, scene["camera"])
    dump_json(reports_dir / "gap_leak.json", gap_report)
    write_csv(reports_dir / "gap_width_curve.csv",
              ["width_mm", "mean_visibility", "mean_leak_intensity",
               "total_leak_power", "visible_cells", "grid_cells"],
              [[r["width_mm"], r["mean_visibility"], r["mean_leak_intensity"],
                r["total_leak_power"], r["visible_cells"], r["grid_cells"]]
               for r in gap_report["width_curve"]])
    write_csv(reports_dir / "gap_cells.csv",
              ["phi_bin", "z_bin", "phi_deg", "z_mm", "status", "visibility",
               "view_factor", "leak_intensity", "leak_power", "occluded_by"],
              [[c["phi_bin"], c["z_bin"], c["phi_deg"], c["z_mm"], c["status"],
                c["visibility"], c["view_factor"], c["leak_intensity"],
                c["leak_power"], c["occluded_by"]] for c in gap_report["cells"]])
    fixture_results = {}
    for fid, spec in bundle_in["fixtures"].items():
        res = run_fixture_kernel(spec)
        fixture_results[spec["id"]] = res
        dump_json(reports_dir / f"fixture_{spec['id']}_result.json", res)

    diagnosis = build_diagnosis(irradiance_report, gap_report, fixture_results)
    dump_json(reports_dir / "diagnosis.json", diagnosis)

    # ---- requirement 8: diagnostic views -----------------------------------
    view_paths = render_views(out_dir / "views", gem, irradiance_report, hotspots,
                               gap_report, scene["camera"], setting)
    dump_json(reports_dir / "view_manifest.json",
              {"schema": "gemtrace.views/v1", "files": [str(p.relative_to(out_dir)) for p in view_paths],
               "facet_count": gem.n_faces, "hotspot_ids": [h["id"] for h in hotspots],
               "gap_cells": len(gap_report["cells"])})

    summary = _summary_text(bundle_in, irradiance_report, hotspots, escape_report,
                            gap_report, fixture_results, view_paths)
    write_text(reports_dir / "summary.txt", summary)
    return TraceBundle(inputs=bundle_in, out_dir=out_dir, canonical_paths=canonical_paths,
                       escape_faces=sorted(escape_set), escape_by_ray=escape_by_ray,
                       mc=mc_result, irradiance=irradiance_report, hotspots=hotspots,
                       gap_report=gap_report, fixture_results=fixture_results)


def _summary_text(inp, irr, hotspots, esc, gap, fixtures, view_paths) -> str:
    p = inp["params"]
    lines = [
        "GemTrace evaluation summary",
        f"sample={p['sample_id']} seed={p['seed']} units=mm",
        f"facets={irr['n_facets']} MC samples={irr['n_mc_samples']} prng=SplitMix64",
        "",
        "Per-facet exit irradiance (top 8):",
    ]
    for r in sorted(irr["facets"], key=lambda r: -r["irradiance"])[:8]:
        lines.append(f"  {r['facet_id']} [{r['group']:<16}] E={r['irradiance']:.6e} "
                     f"share={r['power_share']*100:6.2f}% centroid=({r['centroid_mm'][0]:.2f},"
                     f"{r['centroid_mm'][1]:.2f},{r['centroid_mm'][2]:.2f})")
    lines += ["", f"concentration: top1={irr['concentration']['top1_share']*100:.1f}% "
              f"top3={irr['concentration']['top3_share']*100:.1f}% "
              f"nonzero={irr['concentration']['nonzero_facets']} "
              f"dark={irr['concentration']['dark_facets']}", "",
              "Caustic hotspots:"]
    for h in hotspots:
        lines.append(f"  {h['id']} {h['facet_id']} pos=({h['position_mm'][0]:.3f},"
                     f"{h['position_mm'][1]:.3f},{h['position_mm'][2]:.3f}) I={h['intensity']:.6e}")
    lines += ["", "TIR escape faces (canonical rays): " + ", ".join(esc["tir_escape_faces"]),
              f"TIR events: {len(esc['tir_events'])}", "",
              f"Gap nominal width={gap['nominal_width_mm']} mm "
              f"visible cells={gap['summary']['visible_cells']}/{gap['summary']['grid_cells']} "
              f"max leak I={gap['summary']['max_cell_leak_intensity']:.6e}",
              "Width -> total leak power:"]
    for row in gap["width_curve"]:
        lines.append(f"  g={row['width_mm']:>5.2f} mm  meanVis={row['mean_visibility']:.4f} "
                     f"leakP={row['total_leak_power']:.6e} visible={row['visible_cells']}")
    lines.append("")
    for fid, res in fixtures.items():
        lines.append(f"Fixture {fid} (g={res['width_mm']}): kernel visible cells="
                     f"{res['n_visible_kernel']} hand={res['n_visible_hand']} "
                     f"match_hand={res['matches_hand']}")
    lines += ["", "Diagnostic views:"] + [f"  views/{Path(p).name}" for p in view_paths]
    return "\n".join(lines)
