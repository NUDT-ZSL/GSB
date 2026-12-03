"""Incremental recomputation after camera or local mesh changes.

Only pixels whose depth/normal/triangle buffer changed, plus pixels whose AO
kernel query footprint can touch a changed buffer pixel (conservative
per-pixel footprint radius from the previous run + EDT halo), are recomputed.
All other AO/contact values are reused from the committed/previous result.
The denoise and boundary stages are cheap whole-map deterministic passes and
are re-derived from the assembled map, so the final products are exactly
comparable with a full recomputation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .ao import AOResult, ao_for_pixels, contact_for_pixels
from .boundaries import detect_boundaries
from .config import Config
from .denoise import denoise_and_report
from .pipeline import SessionResult
from .raster import RasterBuffers, rasterize
from .spatial import bbox_of_pixels, distance_to_mask

FOOTPRINT_MARGIN_PX = 2.0
DEPTH_CHANGE_EPS = 1e-7


@dataclass
class IncrementalResult:
    result: SessionResult
    report: dict[str, Any]
    affected_mask: np.ndarray


def _bbox(mask: np.ndarray) -> list[int] | None:
    ys, xs = np.nonzero(mask)
    if len(ys) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]


def analyze_buffer_change(old: RasterBuffers, new: RasterBuffers) -> dict[str, np.ndarray]:
    old_d = old.depth
    new_d = new.depth
    old_fin = np.isfinite(old_d)
    new_fin = np.isfinite(new_d)
    coverage_change = old_fin ^ new_fin
    both = old_fin & new_fin
    depth_changed = coverage_change.copy()
    if both.any():
        depth_changed[both] = np.abs(old_d[both] - new_d[both]) > DEPTH_CHANGE_EPS
    tri_changed = old.tri_id != new.tri_id
    normal_changed = np.zeros_like(tri_changed)
    if both.any():
        n_diff = np.linalg.norm(old.normal - new.normal, axis=-1)
        normal_changed = both & (n_diff > 1e-6)
    changed = depth_changed | tri_changed | normal_changed
    return {
        "changed": changed,
        "depth_changed": depth_changed,
        "tri_changed": tri_changed,
        "normal_changed": normal_changed,
        "newly_exposed": (~old.valid) & new.valid,
        "newly_occluded": old.valid & (~new.valid),
        "coverage_change": coverage_change,
    }


def incremental_update(
    old_res: SessionResult,
    cfg: Config,
    *,
    vertices: np.ndarray,
    faces: np.ndarray,
    face_tags: np.ndarray,
    camera: Any | None = None,
    anchors: dict[str, Any] | None = None,
) -> IncrementalResult:
    """Recompute only affected pixels and assemble a new SessionResult."""
    camera = camera or old_res.camera
    anchors = anchors if anchors is not None else {}
    h, w = old_res.buf.height, old_res.buf.width

    new_buf = rasterize(vertices, faces, face_tags, camera, cfg)
    change = analyze_buffer_change(old_res.buf, new_buf)
    changed_mask = change["changed"]

    # Dependency halo: AO pixel p reads buffer pixels within its recorded
    # query footprint radius.  p is affected if a changed buffer pixel lies
    # within that radius (EDT gives distance to the changed set).
    dist_to_change = distance_to_mask(changed_mask) if changed_mask.any() else np.full((h, w), 1e9)
    footprint = old_res.ao.footprint_radius
    halo_mask = (footprint > 0) & (dist_to_change <= footprint + FOOTPRINT_MARGIN_PX)
    affected_mask = changed_mask | halo_mask

    ys_all, xs_all = np.nonzero(affected_mask)
    valid_aff = new_buf.valid[ys_all, xs_all]
    ys_v = ys_all[valid_aff]
    xs_v = xs_all[valid_aff]
    invalid_aff = ~valid_aff
    ys_inv = ys_all[invalid_aff]
    xs_inv = xs_all[invalid_aff]

    # Assemble maps from the previous result (reuse untouched pixels).
    ao_map = old_res.ao.ao.copy()
    contact_map = old_res.ao.contact.copy()
    var_map = old_res.ao.variance.copy()
    noise_map = old_res.ao.noise_std.copy()
    count_map = old_res.ao.block_count.copy()
    foot_map = old_res.ao.footprint_radius.copy()

    if len(ys_inv):
        ao_map[ys_inv, xs_inv] = 0.0
        contact_map[ys_inv, xs_inv] = False
        var_map[ys_inv, xs_inv] = 0.0
        noise_map[ys_inv, xs_inv] = 0.0
        count_map[ys_inv, xs_inv] = 0
        foot_map[ys_inv, xs_inv] = 0.0

    if len(ys_v):
        values = ao_for_pixels(new_buf, cfg, ys_v, xs_v)
        ao_map[ys_v, xs_v] = values["ao"]
        contact_map[ys_v, xs_v] = contact_for_pixels(new_buf, cfg, ys_v, xs_v)
        var_map[ys_v, xs_v] = values["variance"]
        noise_map[ys_v, xs_v] = values["noise_std"]
        count_map[ys_v, xs_v] = values["block_count"]
        foot_map[ys_v, xs_v] = values["footprint_radius"]

    new_ao = AOResult(
        ao=ao_map, contact=contact_map, variance=var_map, noise_std=noise_map,
        block_count=count_map, footprint_radius=foot_map,
        samples=cfg.samples, radius=cfg.radius, ao_time_s=0.0,
    )
    denoise = denoise_and_report(ao_map, new_buf.valid, noise_map, cfg)
    boundaries = detect_boundaries(denoise.ao_denoised, new_buf, anchors, cfg)

    inc_res = SessionResult(
        sid=old_res.sid, cfg=cfg, buf=new_buf, ao=new_ao,
        denoise=denoise, boundaries=boundaries, truth_rows=[], reports={},
    )

    report = {
        "total_pixels": int(h * w),
        "old_camera": {"name": old_res.camera.name, "position": [float(v) for v in old_res.camera.position]},
        "new_camera": {"name": camera.name, "position": [float(v) for v in camera.position]},
        "buffer_changed_pixels": int(changed_mask.sum()),
        "depth_changed_pixels": int(change["depth_changed"].sum()),
        "visible_triangle_changed_pixels": int(change["tri_changed"].sum()),
        "normal_changed_pixels": int(change["normal_changed"].sum()),
        "newly_exposed_pixels": int(change["newly_exposed"].sum()),
        "newly_occluded_pixels": int(change["newly_occluded"].sum()),
        "changed_region_bbox_xyxy": _bbox(changed_mask),
        "halo_pixels_added": int((halo_mask & ~changed_mask).sum()),
        "footprint_margin_px": FOOTPRINT_MARGIN_PX,
        "affected_pixels": int(affected_mask.sum()),
        "recomputed_pixels": int(len(ys_v)),
        "invalidated_pixels": int(len(ys_inv)),
        "reused_pixels": int(h * w - affected_mask.sum()),
        "affected_fraction": round(float(affected_mask.sum()) / (h * w), 5),
        "affected_bbox_xyxy": _bbox(affected_mask),
        "recompute_strategy": "changed buffer pixels + AO query-footprint EDT halo; "
                              "denoise/boundary re-derived globally for exact parity",
    }
    return IncrementalResult(result=inc_res, report=report, affected_mask=affected_mask)


def compare_results(inc: SessionResult, full: SessionResult) -> dict[str, Any]:
    """Exact pixel-wise comparison of incremental vs full recomputation."""
    checks: dict[str, Any] = {}
    pairs = [
        ("ao_raw", inc.ao.ao, full.ao.ao),
        ("ao_denoised", inc.denoise.ao_denoised, full.denoise.ao_denoised),
        ("contact_mask", inc.ao.contact, full.ao.contact),
        ("boundary_label", inc.boundaries.label_map, full.boundaries.label_map),
        ("boundary_source", inc.boundaries.source_map, full.boundaries.source_map),
        ("noise_std", inc.ao.noise_std, full.ao.noise_std),
    ]
    all_exact = True
    for name, a, b in pairs:
        if a.shape != b.shape:
            checks[name] = {"exact": False, "shape_match": False}
            all_exact = False
            continue
        exact = bool(np.array_equal(a, b))
        max_diff = float(np.max(np.abs(a.astype(np.float64) - b.astype(np.float64)))) if a.dtype.kind == "f" else 0.0
        mismatch = int(np.count_nonzero(a != b))
        checks[name] = {"exact": exact, "mismatch_pixels": mismatch, "max_abs_diff": max_diff}
        all_exact = all_exact and exact
    checks["all_exact"] = bool(all_exact)
    return checks
