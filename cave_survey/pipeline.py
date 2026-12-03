"""End-to-end pipeline orchestration for one survey session (camera view)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .ao import AOResult, compute_ao_map
from .boundaries import BoundaryResult, detect_boundaries, source_anchor_consistency
from .config import DEFAULT_CONFIG, DEFAULT_RUN_DIR, Config
from .denoise import DenoiseResult, denoise_and_report, noise_report
from .generator import Dataset
from .geometry import Camera, save_json
from .raster import RasterBuffers, degen_report, rasterize

# Session registry: the two oblique station views plus three dedicated
# close-up inspection views (two view *types*: oblique / closeup).
SESSION_REGISTRY: dict[str, dict[str, str]] = {
    "st01_oblique": {"label": "测站 ST-01 · 斜视（主通道推进）", "station": "ST-01", "view_type": "oblique"},
    "st02_oblique": {"label": "测站 ST-02 · 斜视（靠近构造区）", "station": "ST-02", "view_type": "oblique"},
    "st03_closeup": {"label": "测站 ST-03 · 近景（凹腔 + 突岩）", "station": "ST-03", "view_type": "closeup"},
    "st04_branch_closeup": {"label": "测站 ST-04 · 近景（支洞入口）", "station": "ST-04", "view_type": "closeup"},
    "st05_rock_closeup": {"label": "测站 ST-05 · 近景俯视（突岩接触）", "station": "ST-05", "view_type": "closeup"},
}


@dataclass
class SessionResult:
    sid: str
    cfg: Config
    buf: RasterBuffers
    ao: AOResult
    denoise: DenoiseResult
    boundaries: BoundaryResult
    truth_rows: list[dict[str, Any]] = field(default_factory=list)
    reports: dict[str, Any] = field(default_factory=dict)

    @property
    def camera(self) -> Camera:
        return self.buf.camera

    def maps_for_storage(self) -> dict[str, np.ndarray]:
        return {
            "ao_raw": self.ao.ao,
            "ao_denoised": self.denoise.ao_denoised,
            "noise_std": self.ao.noise_std,
            "contact": self.ao.contact,
            "boundary_label": self.boundaries.label_map,
            "boundary_source": self.boundaries.source_map,
        }


def evaluate_truth(ds: Dataset, sid: str, res: SessionResult) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for probe in ds.truth:
        if probe["session"] != sid:
            continue
        x, y = probe["pixel"]
        h, w = res.buf.height, res.buf.width
        in_bounds = 0 <= x < w and 0 <= y < h
        raw = float(res.ao.ao[y, x]) if in_bounds else None
        den = float(res.denoise.ao_denoised[y, x]) if in_bounds else None
        expected = float(probe["expected_ao"])
        dev_raw = abs(raw - expected) if raw is not None else 999.0
        dev_den = abs(den - expected) if den is not None else 999.0
        rows.append({
            "id": probe["id"],
            "kind": probe["kind"],
            "pixel": [x, y],
            "world": probe["world"],
            "expected_ao": expected,
            "estimated_ao_raw": raw,
            "estimated_ao_denoised": den,
            "deviation_raw": round(dev_raw, 5),
            "deviation_denoised": round(dev_den, 5),
            "within_tolerance": bool(dev_raw <= res.cfg.truth_tol),
            "tolerance": res.cfg.truth_tol,
            "contact_estimated": bool(res.ao.contact[y, x]) if in_bounds else False,
            "contact_expected": probe.get("expected_contact"),
            "tag": int(res.buf.tag_map[y, x]) if in_bounds else -1,
            "degen": int(res.buf.degen[y, x]) if in_bounds else 255,
        })
    return rows


def run_session(ds: Dataset, sid: str, cfg: Config | None = None) -> SessionResult:
    if sid not in ds.cameras:
        raise KeyError(f"unknown session {sid}; available: {list(ds.cameras)}")
    cfg = cfg or DEFAULT_CONFIG
    camera = ds.cameras[sid]
    buf = rasterize(ds.vertices, ds.faces, ds.face_tags, camera, cfg)
    ao = compute_ao_map(buf, cfg)
    denoise = denoise_and_report(ao.ao, buf.valid, ao.noise_std, cfg)
    boundaries = detect_boundaries(denoise.ao_denoised, buf, ds.anchors, cfg)
    res = SessionResult(sid=sid, cfg=cfg, buf=buf, ao=ao, denoise=denoise, boundaries=boundaries)
    res.truth_rows = evaluate_truth(ds, sid, res)
    res.reports = build_reports(ds, res)
    return res


def build_reports(ds: Dataset, res: SessionResult) -> dict[str, Any]:
    bd = res.boundaries
    return {
        "session": res.sid,
        "session_label": SESSION_REGISTRY.get(res.sid, {}).get("label", res.sid),
        "camera": res.camera.to_spec(),
        "config": res.cfg.to_dict(),
        "raster": degen_report(res.buf),
        "ao": res.ao.as_report(),
        "noise": noise_report(res.ao.noise_std, res.ao.variance, res.buf.valid, res.cfg.samples),
        "denoise": {
            "max_abs_diff": round(res.denoise.max_abs_diff, 6),
            "filter_time_s": round(res.denoise.filter_time_s, 4),
            "top_diff_pixels": res.denoise.top_diff_pixels,
        },
        "boundaries": bd.report,
        "boundary_components": bd.components,
        "anchor_polys_2d": bd.anchor_polys_2d,
        "boundary_consistency": source_anchor_consistency(bd, res.cfg),
        "truth": res.truth_rows,
        "truth_all_pass": all(row["within_tolerance"] for row in res.truth_rows) if res.truth_rows else True,
    }


# --------------------------------------------------------------------------- #
# Run-cache (fast Flask reads without recomputing)
# --------------------------------------------------------------------------- #

CACHE_ARRAYS = {
    "ao_raw": ("ao", np.float64),
    "ao_denoised": ("denoise", None),
    "noise_std": ("ao", None),
    "variance": ("ao", None),
    "contact": ("ao", bool),
    "boundary_label": ("boundaries", np.int32),
    "boundary_source": ("boundaries", np.uint8),
    "gradient": ("boundaries", None),
    "depth": ("buf", None),
    "normal": ("buf", None),
    "position": ("buf", None),
    "valid": ("buf", bool),
    "degen": ("buf", np.uint8),
    "normal_from_face": ("buf", bool),
    "tri_id": ("buf", np.int64),
    "tag_map": ("buf", np.int8),
}


def save_run_cache(res: SessionResult, run_dir: str = DEFAULT_RUN_DIR) -> str:
    os.makedirs(run_dir, exist_ok=True)
    arrays: dict[str, np.ndarray] = {}
    arrays["ao_raw"] = res.ao.ao
    arrays["ao_denoised"] = res.denoise.ao_denoised
    arrays["noise_std"] = res.ao.noise_std
    arrays["variance"] = res.ao.variance
    arrays["contact"] = res.ao.contact
    arrays["boundary_label"] = res.boundaries.label_map
    arrays["boundary_source"] = res.boundaries.source_map
    arrays["gradient"] = res.boundaries.gradient
    arrays["depth"] = res.buf.depth
    arrays["normal"] = res.buf.normal
    arrays["position"] = res.buf.position
    arrays["valid"] = res.buf.valid
    arrays["degen"] = res.buf.degen
    arrays["normal_from_face"] = res.buf.normal_from_face
    arrays["tri_id"] = res.buf.tri_id
    arrays["tag_map"] = res.buf.tag_map
    np.savez(os.path.join(run_dir, f"{res.sid}.npz"), **arrays)
    save_json(os.path.join(run_dir, f"{res.sid}.json"), res.reports)
    return os.path.join(run_dir, f"{res.sid}.npz")


def load_run_cache(sid: str, run_dir: str = DEFAULT_RUN_DIR) -> dict[str, Any] | None:
    npz_path = os.path.join(run_dir, f"{sid}.npz")
    json_path = os.path.join(run_dir, f"{sid}.json")
    if not (os.path.exists(npz_path) and os.path.exists(json_path)):
        return None
    from .geometry import load_json

    data = np.load(npz_path)
    meta = load_json(json_path)
    camera = Camera.from_spec(meta["camera"])
    buf = RasterBuffers(
        camera=camera,
        depth=data["depth"],
        normal=data["normal"],
        valid=data["valid"].astype(bool),
        degen=data["degen"].astype(np.uint8),
        normal_from_face=data["normal_from_face"].astype(bool),
        tri_id=data["tri_id"].astype(np.int64),
        tag_map=data["tag_map"].astype(np.int8),
        position=data["position"],
    )
    return {"arrays": data, "meta": meta, "buf": buf}


def splice_plane_for_camera(camera: Camera) -> dict[str, Any]:
    """Splice boundary plane between stations: origin at station camera
    position, normal along the advance direction (+X for this survey)."""
    direction = np.array([1.0, 0.0, 0.0]) if camera.direction == "+X" else camera.forward
    direction = direction / np.linalg.norm(direction)
    return {
        "origin": [float(v) for v in camera.position],
        "normal": [float(v) for v in direction],
        "direction_label": camera.direction,
        "section_orientation": camera.section_orientation,
    }
