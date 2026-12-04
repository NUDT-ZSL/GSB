"""Folding pipeline: per-panel affine, deformation metrics and preview tiles."""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

import numpy as np
from PIL import Image

from . import geometry as geo
from .model import find_crease, find_panel, find_region
from .topology import build_registrations


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def evaluate_registration(spec: Dict[str, Any], row: Dict[str, Any],
                          cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Compute offset / stretch metrics for one ``(region, panel, crease)`` row."""
    region = find_region(spec, row["region_id"])
    panel = find_panel(spec, row["panel_id"])
    crease = find_crease(spec, row["crease_id"])
    bm = cfg["bend_model"]
    step = float(bm.get("sample_step_px", 4.0))

    frame = geo.crease_frame(crease, panel["bbox"])
    theta = float(crease.get("fold_angle_deg", 90.0))
    perp_scale = geo.fold_perp_scale(theta, float(bm.get("angle_sensitivity", 0.0)))

    anchor = region.get("anchor", region["shape"].get("cx", [0, 0]))
    nominal_anchor = region.get("nominal_anchor", anchor)
    anchor_u, anchor_v = frame.to_uv(anchor)
    nom_u, nom_v = frame.to_uv(nominal_anchor)

    bend_enabled = bool(row.get("crossed", False))
    bend = geo.BendField.for_registration(
        cfg, crease, region, center_u=float(anchor_u), enabled=bend_enabled
    )

    points = geo.sample_region_points(region, panel["bbox"], step=step)
    stretch_u_values: List[float] = []
    stretch_v_values: List[float] = []
    if len(points):
        uv = np.array([frame.to_uv(p) for p in points], dtype=float)
        for u, v in uv:
            # Stretch rates are the strain scale components of the fold model:
            # along-crease strain 1 + g(v) from the local bend field, and the
            # perpendicular fold-angle affine calibration k(theta).  The bend
            # drift is a positional deviation and is reported via offsets.
            local_along = 1.0 + bend.strain * bend.profile(float(v))
            stretch_u_values.append(local_along)
            stretch_v_values.append(perp_scale)

    if stretch_u_values:
        stretch_u = float(np.mean(stretch_u_values))
        stretch_v = float(np.mean(stretch_v_values))
        stretch_u_peak = float(np.max(np.abs(np.array(stretch_u_values) - 1.0)) + 1.0)
        stretch_v_peak = float(np.max(np.abs(np.array(stretch_v_values) - 1.0)) + 1.0)
        sample_count = int(len(points))
    else:
        stretch_u = stretch_v = perp_scale
        stretch_u_peak = stretch_v_peak = perp_scale
        sample_count = 0

    mapped_u, mapped_v = geo.map_xy_to_uv(anchor, frame, perp_scale, bend)
    offset_u = float(mapped_u - nom_u)
    offset_v = float(mapped_v - nom_v)

    matrix = geo.affine_matrix(frame, perp_scale)
    affine = geo.affine_params(matrix)
    affine.update({
        "crease_id": crease["id"],
        "fold_angle_deg": theta,
        "perp_scale": float(perp_scale),
        "frame_origin": [float(frame.origin[0]), float(frame.origin[1])],
        "eu": [float(frame.eu[0]), float(frame.eu[1])],
        "ev": [float(frame.ev[0]), float(frame.ev[1])],
        "crease_length_px": round(frame.crease_length, 3),
    })

    return {
        **row,
        "sample_count": sample_count,
        "offset_u_px": round(offset_u, 4),
        "offset_v_px": round(offset_v, 4),
        "offset_along_px": round(offset_u, 4),
        "offset_perp_px": round(offset_v, 4),
        "stretch_u": round(stretch_u, 5),
        "stretch_v": round(stretch_v, 5),
        "stretch_u_pct": round((stretch_u - 1.0) * 100.0, 3),
        "stretch_v_pct": round((stretch_v - 1.0) * 100.0, 3),
        "stretch_u_peak": round(stretch_u_peak, 5),
        "stretch_v_peak": round(stretch_v_peak, 5),
        "anchor_flat": [float(anchor[0]), float(anchor[1])],
        "nominal_anchor_flat": [float(nominal_anchor[0]), float(nominal_anchor[1])],
        "mapped_anchor_uv": [round(mapped_u, 3), round(mapped_v, 3)],
        "nominal_datum_uv": [round(nom_u, 3), round(nom_v, 3)],
        "affine": affine,
    }


def evaluate_mark(spec: Dict[str, Any], mark: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Map a registration mark through its owner panel base affine and compare
    against the generator-provided ground-truth folded coordinates."""
    panel = find_panel(spec, mark["panel_id"])
    base_cid = panel.get("base_crease_id")
    crease = find_crease(spec, base_cid) if base_cid else spec["creases"][0]
    frame = geo.crease_frame(crease, panel["bbox"])
    bm = cfg["bend_model"]
    perp_scale = geo.fold_perp_scale(
        float(crease.get("fold_angle_deg", 90.0)), float(bm.get("angle_sensitivity", 0.0))
    )
    comp_u, comp_v = geo.map_xy_to_uv(mark["xy"], frame, perp_scale, None)
    truth = mark.get("truth_uv", [comp_u, comp_v])
    du = float(comp_u - float(truth[0]))
    dv = float(comp_v - float(truth[1]))
    residual = float(np.hypot(du, dv))
    nom_u, nom_v = frame.to_uv(mark.get("nominal_xy", mark["xy"]))
    return {
        "mark_id": mark["id"],
        "panel_id": panel["id"],
        "panel_name": panel.get("name", panel["id"]),
        "crease_id": crease["id"],
        "xy": [float(mark["xy"][0]), float(mark["xy"][1])],
        "nominal_xy": [float(v) for v in mark.get("nominal_xy", mark["xy"])],
        "computed_uv": [round(comp_u, 4), round(comp_v, 4)],
        "truth_uv": [float(truth[0]), float(truth[1])],
        "delta_uv": [round(du, 4), round(dv, 4)],
        "residual_px": round(residual, 4),
        "expected_residual_px": float(mark.get("expected_residual_px", 0.0)),
        "nominal_datum_uv": [round(nom_u, 4), round(nom_v, 4)],
    }


def render_panel_preview(spec: Dict[str, Any], image_array: np.ndarray,
                        panel: Dict[str, Any], cfg: Dict[str, Any],
                        registrations: Optional[List[Dict[str, Any]]] = None) -> Image.Image:
    """Render the folded deformed tile for one panel using its base crease."""
    regs = registrations if registrations is not None else build_registrations(spec)
    base_cid = panel.get("base_crease_id")
    crease = find_crease(spec, base_cid)
    frame = geo.crease_frame(crease, panel["bbox"])
    bend_enabled = any(
        r["panel_id"] == panel["id"] and r["crease_id"] == base_cid and r.get("crossed")
        for r in regs
    )
    return geo.render_panel_tile(
        image_array, frame, panel["bbox"], crease, cfg, bend_enabled=bend_enabled
    )


def compute_panel(spec: Dict[str, Any], cfg: Dict[str, Any], panel: Dict[str, Any],
                  image_array: Optional[np.ndarray],
                  registrations: List[Dict[str, Any]]) -> Dict[str, Any]:
    pid = panel["id"]
    rows = [r for r in registrations if r["panel_id"] == pid]
    reg_metrics = [evaluate_registration(spec, row, cfg) for row in rows]
    marks = [evaluate_mark(spec, mark, cfg)
             for mark in spec.get("marks", []) if mark["panel_id"] == pid]

    preview_image: Optional[Image.Image] = None
    preview_png = b""
    preview_hash = ""
    tile_size = [0, 0]
    if image_array is not None:
        preview_image = render_panel_preview(spec, image_array, panel, cfg, registrations)
        tile_size = [preview_image.width, preview_image.height]
        import io
        buffer = io.BytesIO()
        preview_image.save(buffer, format="PNG")
        preview_png = buffer.getvalue()
        preview_hash = _sha256_bytes(preview_png)

    max_offset = 0.0
    max_stretch_dev = 0.0
    for metric in reg_metrics:
        max_offset = max(max_offset, abs(metric["offset_u_px"]), abs(metric["offset_v_px"]))
        max_stretch_dev = max(
            max_stretch_dev, abs(metric["stretch_u"] - 1.0), abs(metric["stretch_v"] - 1.0)
        )
    max_mark_residual = max((m["residual_px"] for m in marks), default=0.0)

    base_crease = find_crease(spec, panel.get("base_crease_id"))
    frame = geo.crease_frame(base_crease, panel["bbox"])
    perp_scale = geo.fold_perp_scale(
        float(base_crease.get("fold_angle_deg", 90.0)),
        float(cfg["bend_model"].get("angle_sensitivity", 0.0)),
    )
    affine = geo.affine_params(geo.affine_matrix(frame, perp_scale))

    return {
        "panel_id": pid,
        "panel_name": panel.get("name", pid),
        "role": panel.get("role"),
        "bbox": list(panel["bbox"]),
        "base_crease_id": panel.get("base_crease_id"),
        "affine": affine,
        "registrations": reg_metrics,
        "marks": marks,
        "preview_image": preview_image,
        "preview_png": preview_png,
        "preview_hash": preview_hash,
        "tile_size": tile_size,
        "summary": {
            "registration_count": len(reg_metrics),
            "mark_count": len(marks),
            "max_abs_offset_px": round(max_offset, 4),
            "max_stretch_deviation": round(max_stretch_dev, 5),
            "max_mark_residual_px": round(max_mark_residual, 4),
            "preview_hash": preview_hash,
        },
    }


def run_full_fold(spec: Dict[str, Any], cfg: Dict[str, Any],
                  image: Optional[Image.Image] = None) -> Dict[str, Any]:
    """Compute every panel from scratch (the full re-fold reference path)."""
    image_array = np.asarray(image.convert("RGBA"), dtype=np.uint8) if image is not None else None
    registrations = build_registrations(spec)
    panels: Dict[str, Dict[str, Any]] = {}
    for panel in spec.get("panels", []):
        panels[panel["id"]] = compute_panel(spec, cfg, panel, image_array, registrations)
    return {"panels": panels, "registrations": registrations}


def metrics_signature(panel_result: Dict[str, Any]) -> Dict[str, Any]:
    """JSON-safe numeric signature used for partial/full comparison."""
    return {
        "affine": panel_result["affine"],
        "summary": panel_result["summary"],
        "registrations": [
            {
                "reg_id": m["reg_id"],
                "offset_u_px": m["offset_u_px"],
                "offset_v_px": m["offset_v_px"],
                "stretch_u": m["stretch_u"],
                "stretch_v": m["stretch_v"],
                "mapped_anchor_uv": m["mapped_anchor_uv"],
            }
            for m in panel_result["registrations"]
        ],
        "marks": [
            {"mark_id": m["mark_id"], "computed_uv": m["computed_uv"],
             "residual_px": m["residual_px"]}
            for m in panel_result["marks"]
        ],
        "preview_hash": panel_result["preview_hash"],
    }


def compare_panel_results(a: Dict[str, Any], b: Dict[str, Any],
                          metric_tol: float = 1e-9) -> Dict[str, Any]:
    """Compare two panel results (e.g. incremental vs full)."""
    diffs: List[str] = []
    if a.get("preview_hash") != b.get("preview_hash"):
        diffs.append("preview_pixel_hash")
    sig_a = metrics_signature(a)
    sig_b = metrics_signature(b)
    if sig_a["affine"] != sig_b["affine"]:
        diffs.append("affine")
    for ma, mb in zip(sig_a["registrations"], sig_b["registrations"]):
        for key in ("offset_u_px", "offset_v_px", "stretch_u", "stretch_v"):
            if abs(float(ma[key]) - float(mb[key])) > metric_tol:
                diffs.append(f"reg:{ma['reg_id']}:{key}")
    for ma, mb in zip(sig_a["marks"], sig_b["marks"]):
        if abs(float(ma["residual_px"]) - float(mb["residual_px"])) > metric_tol:
            diffs.append(f"mark:{ma['mark_id']}:residual")
    return {
        "panel_id": a["panel_id"],
        "match": not diffs,
        "pixel_equal": a.get("preview_hash") == b.get("preview_hash"),
        "metric_equal": not any(d.startswith(("affine", "reg:", "mark:")) for d in diffs),
        "diffs": diffs,
    }
