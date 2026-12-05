"""Independent analytical/reference oracle for a generated sample.

This module is intentionally written as a separate reference implementation:

* refraction directions use the angle/tangent-basis Snell form
  (:func:`optics.refract_angle_form`), cross-checked against the kernel's
  vector form by ``verify``;
* ray/triangle intersection loops over faces with vectorized rays (a different
  batching strategy from the kernel's ray-chunk broadcast MT);
* the per-facet exit irradiance reference is a deterministic polar-stratified
  quadrature of the same transport integral (dense cell centres, fixed seed
  independent because it uses no randomness);
* TIR/escape verdicts are produced from the critical-angle criterion
  ``theta_i > asin(n_air / n_gem)`` along the reference paths.

The output is the ``truth.json`` shipped with every generated sample.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

from .optics import (
    beer_transmittance,
    critical_angle_deg,
    fresnel_unpolarized,
    normalize,
    refract_angle_form,
    refract_glsl,
    reflect_direction,
)

EPS_OFFSET = 1e-6


def orthonormal_basis(direction: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    d = normalize(np.asarray(direction, dtype=np.float64))
    helper = np.array([0.0, 0.0, 1.0]) if abs(float(d[2])) < 0.9 else np.array([1.0, 0.0, 0.0])
    e1 = normalize(np.cross(helper, d))
    e2 = normalize(np.cross(d, e1))
    return e1, e2


def ref_intersect(origins: np.ndarray, dirs: np.ndarray, tri_verts: np.ndarray,
                  t_min: float = 1e-9) -> dict[str, np.ndarray]:
    """Reference ray/triangle intersection: loop over faces, vectorize rays."""
    origins = np.asarray(origins, dtype=np.float64)
    dirs = np.asarray(dirs, dtype=np.float64)
    r_count = origins.shape[0]
    t_best = np.full(r_count, np.inf)
    face_best = np.full(r_count, -1, dtype=np.int64)
    eps = 1e-12
    for fi in range(tri_verts.shape[0]):
        v0, v1, v2 = tri_verts[fi]
        e1 = v1 - v0
        e2 = v2 - v0
        pvec = np.cross(dirs, e2)
        det = float(np.dot(e1, pvec[0])) if r_count == 1 else np.einsum("rk,k->r", pvec, e1)
        det = np.asarray(det, dtype=np.float64)
        valid = np.abs(det) > eps
        inv = np.zeros_like(det)
        inv[valid] = 1.0 / det[valid]
        tvec = origins - v0
        u = np.einsum("rk,rk->r", tvec, pvec) * inv
        qvec = np.cross(tvec, e1)
        v = np.einsum("rk,rk->r", qvec, dirs) * inv
        t = np.einsum("rk,k->r", qvec, e2) * inv
        ok = valid & (u >= -1e-9) & (v >= -1e-9) & ((u + v) <= 1.0 + 1e-9) & (t >= t_min)
        improve = ok & (t < t_best)
        t_best[improve] = t[improve]
        face_best[improve] = fi
    hit = np.isfinite(t_best)
    points = origins + dirs * np.where(hit, t_best, 0.0)[:, None]
    return {"hit": hit, "t": t_best, "face": face_best, "point": points}


def _material_pair(materials: dict[str, Any], name_a: str, name_b: str) -> tuple[float, float]:
    ma = materials[name_a]
    mb = materials[name_b]
    return float(ma["ior"]), float(mb["ior"])


def reference_canonical_paths(gem: Any, materials: dict[str, Any],
                              canonical_rays: list[dict[str, Any]],
                              max_bounces: int = 16) -> dict[str, Any]:
    """Independent deterministic trace of the small canonical ray set."""
    n_air = float(materials["air"]["ior"])
    n_gem = float(materials["gem"]["ior"])
    kappa_gem = float(materials["gem"]["absorption_kappa"])
    all_paths: list[dict[str, Any]] = []
    escape_faces: set[str] = set()
    verdicts: list[dict[str, Any]] = []
    refraction_checks: dict[str, Any] = {}

    for ray in canonical_rays:
        rid = ray["id"]
        o = np.asarray(ray["origin"], dtype=np.float64).copy()
        d = normalize(np.asarray(ray["direction"], dtype=np.float64))
        events: list[dict[str, Any]] = []
        inside = False
        for level in range(max_bounces + 1):
            hit = ref_intersect(o[None, :], d[None, :], gem.tri_verts)
            if not bool(hit["hit"][0]):
                events.append({"order": len(events), "event": "miss",
                               "facet_id": None, "detail": "ray left mesh without hit"})
                break
            fi = int(hit["face"][0])
            fid = gem.facet_ids[fi]
            p = hit["point"][0]
            t_len = float(hit["t"][0])
            n_stored = gem.geom_normals[fi]
            if level == 0:
                ref = refract_glsl(d, n_stored, n_air, n_gem)
                ref_angle = refract_angle_form(d, n_stored, n_air, n_gem)
                if ref["tir"]:
                    raise RuntimeError("entry refraction must not TIR for canonical ray")
                cos_i, cos_t = ref["cos_i"], ref["cos_t"]
                r_f, t_f = fresnel_unpolarized(cos_i, cos_t, n_air, n_gem)
                events.append({
                    "order": len(events), "event": "entry_refract", "facet_index": fi,
                    "facet_id": fid, "hit_point": p.tolist(), "segment_length_mm": t_len,
                    "incoming_dir": d.tolist(), "outgoing_dir": ref["out_dir"].tolist(),
                    "truth_angle_form_dir": ref_angle.tolist(),
                    "theta_i_deg": ref["theta_i_deg"], "theta_t_deg": ref["theta_t_deg"],
                    "theta_c_deg": ref["theta_c_deg"], "tir": False,
                    "fresnel_R": r_f, "fresnel_T": t_f,
                })
                verdicts.append({
                    "ray_id": rid, "order": len(events) - 1, "facet_id": fid,
                    "stage": "entry_air_to_gem", "n_incident": n_air, "n_transmit": n_gem,
                    "theta_i_deg": ref["theta_i_deg"], "theta_c_deg": None,
                    "tir": False,
                    "basis": f"entry {n_air:.6f}->{n_gem:.6f}: n_incident<=n_transmit, critical angle undefined; Snell transmits",
                })
                if rid == "ray_primary":
                    refraction_checks[rid] = {
                        "facet_id": fid, "facet_index": fi,
                        "incident_direction": d.tolist(), "normal": n_stored.tolist(),
                        "n1": n_air, "n2": n_gem,
                        "refracted_direction": ref_angle.tolist(),
                        "kernel_form_dir": ref["out_dir"].tolist(),
                        "theta_i_deg": ref["theta_i_deg"], "theta_t_deg": ref["theta_t_deg"],
                        "method": "angle/tangent Snell in truth.reference_canonical_paths",
                    }
                d = ref["out_dir"]
                o = p + d * EPS_OFFSET
                inside = True
                continue

            trans = beer_transmittance(kappa_gem, t_len)
            ref = refract_glsl(d, n_stored, n_gem, n_air)
            theta_c = critical_angle_deg(n_gem, n_air)
            basis = (
                f"internal {n_gem:.6f}->{n_air:.6f}: theta_i={ref['theta_i_deg']:.6f} deg "
                f"vs critical theta_c={theta_c:.6f} deg"
            )
            if ref["tir"]:
                r_dir = reflect_direction(d, ref["normal_used"])
                events.append({
                    "order": len(events), "event": "tir_reflect", "facet_index": fi,
                    "facet_id": fid, "hit_point": p.tolist(), "segment_length_mm": t_len,
                    "absorption_transmittance": trans,
                    "incoming_dir": d.tolist(), "reflected_dir": r_dir.tolist(),
                    "outgoing_dir": r_dir.tolist(),
                    "theta_i_deg": ref["theta_i_deg"], "theta_c_deg": theta_c,
                    "tir": True, "fresnel_R": 1.0, "fresnel_T": 0.0,
                })
                verdicts.append({
                    "ray_id": rid, "order": len(events) - 1, "facet_id": fid,
                    "stage": "internal_gem_to_air", "n_incident": n_gem, "n_transmit": n_air,
                    "theta_i_deg": ref["theta_i_deg"], "theta_c_deg": theta_c, "tir": True,
                    "basis": basis + " -> theta_i > theta_c, total internal reflection",
                })
                d = r_dir
                o = p + d * EPS_OFFSET
                continue
            cos_i, cos_t = ref["cos_i"], ref["cos_t"]
            r_f, t_f = fresnel_unpolarized(cos_i, cos_t, n_gem, n_air)
            ref_angle = refract_angle_form(d, n_stored, n_gem, n_air)
            events.append({
                "order": len(events), "event": "exit_transmit", "facet_index": fi,
                "facet_id": fid, "hit_point": p.tolist(), "segment_length_mm": t_len,
                "absorption_transmittance": trans,
                "incoming_dir": d.tolist(), "outgoing_dir": ref["out_dir"].tolist(),
                "truth_angle_form_dir": ref_angle.tolist(),
                "theta_i_deg": ref["theta_i_deg"], "theta_t_deg": ref["theta_t_deg"],
                "theta_c_deg": theta_c, "tir": False,
                "fresnel_R": r_f, "fresnel_T": t_f,
            })
            verdicts.append({
                "ray_id": rid, "order": len(events) - 1, "facet_id": fid,
                "stage": "internal_gem_to_air", "n_incident": n_gem, "n_transmit": n_air,
                "theta_i_deg": ref["theta_i_deg"], "theta_c_deg": theta_c, "tir": False,
                "basis": basis + " -> theta_i <= theta_c, transmission/escape",
            })
            escape_faces.add(fid)
            r_dir = reflect_direction(d, ref["normal_used"])
            d = r_dir
            o = p + d * EPS_OFFSET
        all_paths.append({"ray_id": rid, "events": events})
    return {"paths": all_paths, "escape_faces": sorted(escape_faces),
            "verdicts": verdicts, "refraction_checks": refraction_checks}


def reference_irradiance(gem: Any, materials: dict[str, Any], light: dict[str, Any],
                         primary_entry_point: np.ndarray, seed: int,
                         n_radial: int = 64, n_angular: int = 64,
                         top_k: int = 8) -> dict[str, Any]:
    """Deterministic dense polar-quadrature reference for per-facet exit E."""
    n_air = float(materials["air"]["ior"])
    n_gem = float(materials["gem"]["ior"])
    kappa_gem = float(materials["gem"]["absorption_kappa"])
    direction = normalize(np.asarray(light["direction"], dtype=np.float64))
    radius = float(light["beam_radius_mm"])
    e1, e2 = orthonormal_basis(direction)
    nr, na = n_radial, n_angular
    states = []
    for ir in range(nr):
        r = radius * math.sqrt((ir + 0.5) / nr)
        for ja in range(na):
            theta = 2.0 * math.pi * (ja + 0.5) / na
            offset = e1 * (r * math.cos(theta)) + e2 * (r * math.sin(theta))
            states.append(np.asarray(primary_entry_point, dtype=np.float64) + offset - direction * 12.0)
    origins = np.asarray(states, dtype=np.float64)
    dirs = np.repeat(direction[None, :], origins.shape[0], axis=0)
    n_q = origins.shape[0]
    p0 = 1.0 / n_q
    n_f = gem.n_faces
    power_rows = np.zeros((n_q, n_f), dtype=np.float64)
    hot_w = np.zeros(n_f, dtype=np.float64)
    hot_pos = np.zeros((n_f, 3), dtype=np.float64)

    o = origins.copy()
    d = dirs.copy()
    weight = np.ones(n_q, dtype=np.float64)
    inside = np.zeros(n_q, dtype=bool)
    active = np.ones(n_q, dtype=bool)
    for level in range(17):
        hit = ref_intersect(o, d, gem.tri_verts)
        hit_mask = hit["hit"] & active
        if not np.any(hit_mask):
            break
        fi_all = hit["face"]
        p_all = hit["point"]
        t_all = hit["t"]
        for i in np.where(hit_mask)[0]:
            fi = int(fi_all[i])
            p = p_all[i]
            n_stored = gem.geom_normals[fi]
            if not bool(inside[i]):
                ref = refract_glsl(d[i], n_stored, n_air, n_gem)
                if ref["tir"]:
                    active[i] = False
                    continue
                _, t_f = fresnel_unpolarized(ref["cos_i"], ref["cos_t"], n_air, n_gem)
                weight[i] *= t_f
                d[i] = ref["out_dir"]
                o[i] = p + d[i] * EPS_OFFSET
                inside[i] = True
                continue
            seg = beer_transmittance(kappa_gem, float(t_all[i]))
            weight[i] *= seg
            ref = refract_glsl(d[i], n_stored, n_gem, n_air)
            if ref["tir"]:
                r_dir = reflect_direction(d[i], ref["normal_used"])
                d[i] = r_dir
                o[i] = p + d[i] * EPS_OFFSET
                continue
            r_f, t_f = fresnel_unpolarized(ref["cos_i"], ref["cos_t"], n_gem, n_air)
            contrib = p0 * weight[i] * t_f
            power_rows[i, fi] += contrib
            hot_w[fi] += contrib
            hot_pos[fi] += contrib * p
            r_dir = reflect_direction(d[i], ref["normal_used"])
            weight[i] *= r_f
            d[i] = r_dir
            o[i] = p + d[i] * EPS_OFFSET

    exit_power = power_rows.sum(axis=0)
    irradiance = exit_power / np.maximum(gem.areas, 1e-300)
    hotspot_pos = np.zeros((n_f, 3))
    for fi in range(n_f):
        if hot_w[fi] > 0:
            hotspot_pos[fi] = hot_pos[fi] / hot_w[fi]
    order = np.argsort(-irradiance)
    hotspots = []
    for rank, fi in enumerate(order[:top_k]):
        if irradiance[fi] <= 0:
            continue
        hotspots.append({
            "id": f"H{rank + 1:02d}",
            "facet_id": gem.facet_ids[fi],
            "facet_index": fi,
            "position": hotspot_pos[fi].tolist(),
            "intensity": float(irradiance[fi]),
            "exit_power": float(exit_power[fi]),
        })
    return {
        "method": "deterministic polar-stratified midpoint quadrature (no random draws)",
        "seed": seed,
        "n_quadrature_rays": int(n_q),
        "radial_strata": nr,
        "angular_strata": na,
        "beam_radius_mm": radius,
        "initial_power_per_ray": p0,
        "per_facet_exit_power": {gem.facet_ids[fi]: float(exit_power[fi]) for fi in range(n_f)},
        "per_facet_irradiance": {gem.facet_ids[fi]: float(irradiance[fi]) for fi in range(n_f)},
        "hotspots": hotspots,
    }
