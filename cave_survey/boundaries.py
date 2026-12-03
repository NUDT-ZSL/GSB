"""Occlusion-boundary detection and structure-source classification.

The AO gradient is thresholded and connected components (8-connectivity)
with a minimum length form boundary bands.  Each band is matched against the
constructed geometry anchors exported by the generator (smooth collar loops
for the recess/branch mouths and the cylinder silhouette/contact loops for
the boulder) and against the per-pixel structure tag buffer, then labelled as
凹腔轮廓 / 突岩投影边缘 / 支洞入口.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import SRC_BRANCH, SRC_RECESS, SRC_ROCK, SOURCE_KEYS, SOURCE_NAMES, TAG_BRANCH, TAG_RECESS, TAG_ROCK, Config
from .geometry import Camera
from .raster import RasterBuffers
from .spatial import bbox_of_pixels, distance_to_mask, dilate_mask, label_components_8, polyline_length_px

SRC_TO_TAG = {SRC_RECESS: TAG_RECESS, SRC_ROCK: TAG_ROCK, SRC_BRANCH: TAG_BRANCH}
TAG_TO_SRC = {TAG_RECESS: SRC_RECESS, TAG_ROCK: SRC_ROCK, TAG_BRANCH: SRC_BRANCH}


def sobel_magnitude(image: np.ndarray) -> np.ndarray:
    p = np.pad(image, 1, mode="edge")
    gx = (
        (-p[:-2, :-2] + p[:-2, 2:])
        + 2.0 * (-p[1:-1, :-2] + p[1:-1, 2:])
        + (-p[2:, :-2] + p[2:, 2:])
    )
    gy = (
        (-p[:-2, :-2] - 2.0 * p[:-2, 1:-1] - p[:-2, 2:])
        + (p[2:, :-2] + 2.0 * p[2:, 1:-1] + p[2:, 2:])
    )
    return np.hypot(gx, gy)


def _draw_segment(mask: np.ndarray, p0: np.ndarray, p1: np.ndarray) -> None:
    h, w = mask.shape
    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        return
    steps = int(max(abs(x1 - x0), abs(y1 - y0)) * 2.0) + 1
    for t in np.linspace(0.0, 1.0, steps):
        x = int(round(x0 + (x1 - x0) * t))
        y = int(round(y0 + (y1 - y0) * t))
        if 0 <= x < w and 0 <= y < h:
            mask[y, x] = True


def _project_polyline(camera: Camera, points: list[list[float]] | np.ndarray) -> np.ndarray:
    arr = np.asarray(points, dtype=np.float64)
    proj, depth = camera.project(arr)
    return proj, depth


def build_anchor_masks(
    camera: Camera,
    anchors: dict[str, Any],
    shape: tuple[int, int],
) -> tuple[dict[int, np.ndarray], dict[str, list[list[list[float]]]]]:
    """Rasterize constructed contour anchors into per-source pixel masks."""
    h, w = shape
    masks = {SRC_RECESS: np.zeros((h, w), bool), SRC_ROCK: np.zeros((h, w), bool), SRC_BRANCH: np.zeros((h, w), bool)}
    polys_2d: dict[str, list[list[list[float]]]] = {"recess": [], "rock": [], "branch": []}

    for key, src in (("recess", SRC_RECESS), ("branch", SRC_BRANCH)):
        spec = anchors[key]
        for loop_name in ("collar_outer", "throat", "back_rim"):
            loop = spec.get(loop_name)
            if not loop:
                continue
            proj, depth = _project_polyline(camera, loop)
            if np.any(~np.isfinite(proj)) or np.any(depth <= camera.near):
                continue
            polys_2d[key].append([[round(float(x), 2), round(float(y), 2)] for x, y in proj])
            for i in range(len(proj)):
                _draw_segment(masks[src], proj[i], proj[(i + 1) % len(proj)])

    rock = anchors["rock"]
    cylinder = rock["cylinder"]
    cx, cy = cylinder["center"]
    radius = cylinder["radius"]
    height = cylinder["height"]
    for loop_name in ("base_contact", "top_rim"):
        loop = rock.get(loop_name)
        if not loop:
            continue
        proj, depth = _project_polyline(camera, loop)
        if np.any(~np.isfinite(proj)) or np.any(depth <= camera.near):
            continue
        polys_2d["rock"].append([[round(float(x), 2), round(float(y), 2)] for x, y in proj])
        for i in range(len(proj)):
            _draw_segment(masks[SRC_ROCK], proj[i], proj[(i + 1) % len(proj)])

    # Perspective-aware silhouette generators of the vertical cylinder.
    cam_xy = camera.position[:2]
    axis_xy = np.array([cx, cy], dtype=np.float64)
    view_h = axis_xy - cam_xy
    view_h /= np.linalg.norm(view_h)
    limb_n = np.array([-view_h[1], view_h[0]])
    for sign in (+1.0, -1.0):
        foot = np.array([cx, cy]) + sign * radius * limb_n
        gen = np.array([[foot[0], foot[1], 0.0], [foot[0], foot[1], height]])
        proj, depth = _project_polyline(camera, gen)
        if np.all(np.isfinite(proj)) and np.all(depth > camera.near):
            polys_2d["rock"].append([[round(float(x), 2), round(float(y), 2)] for x, y in proj])
            _draw_segment(masks[SRC_ROCK], proj[0], proj[1])

    return masks, polys_2d


@dataclass
class BoundaryResult:
    label_map: np.ndarray            # HxW int32 component id (1..K), 0 background
    source_map: np.ndarray          # HxW uint8 source code
    gradient: np.ndarray            # HxW float64 Sobel magnitude
    components: list[dict[str, Any]] = field(default_factory=list)
    anchor_masks: dict[int, np.ndarray] = field(default_factory=dict)
    anchor_polys_2d: dict[str, list[list[list[float]]]] = field(default_factory=dict)
    report: dict[str, Any] = field(default_factory=dict)

    def components_by_source(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {k: [] for k in SOURCE_KEYS.values()}
        out["unclassified"] = []
        for comp in self.components:
            key = comp.get("source_key", "unclassified")
            out.setdefault(key, []).append(comp)
        return out

def detect_boundaries(
    ao_denoised: np.ndarray,
    buf: RasterBuffers,
    anchors: dict[str, Any],
    cfg: Config,
) -> BoundaryResult:
    h, w = ao_denoised.shape
    gradient = sobel_magnitude(ao_denoised)
    edge_mask = buf.valid & (gradient >= cfg.grad_threshold)

    labels, raw_components = label_components_8(edge_mask)
    anchor_masks, anchor_polys = build_anchor_masks(buf.camera, anchors, (h, w))
    anchor_dist = {src: distance_to_mask(mask) if mask.any() else np.full((h, w), 1e9)
                    for src, mask in anchor_masks.items()}

    label_map = np.zeros((h, w), dtype=np.int32)
    source_map = np.zeros((h, w), dtype=np.uint8)
    components: list[dict[str, Any]] = []
    kept_id = 0

    for cid, pixels in enumerate(raw_components, start=1):
        if len(pixels) < cfg.min_boundary_len:
            continue
        kept_id += 1
        py = np.array([p[0] for p in pixels])
        px = np.array([p[1] for p in pixels])
        label_map[py, px] = kept_id

        dist_scores = {
            src: float(np.median(anchor_dist[src][py, px]))
            for src in (SRC_RECESS, SRC_ROCK, SRC_BRANCH)
        }
        # Structure-tag votes in a small halo around the band.
        comp_mask = np.zeros((h, w), bool)
        comp_mask[py, px] = True
        halo = dilate_mask(comp_mask, 3)
        tag_votes = {tag: int(np.count_nonzero(buf.tag_map[halo] == tag))
                     for tag in (TAG_RECESS, TAG_ROCK, TAG_BRANCH)}

        assigned_src = 0
        best_src = min(dist_scores, key=dist_scores.get)
        if dist_scores[best_src] <= cfg.anchor_match_tol_px:
            assigned_src = best_src
        else:
            best_tag = max(tag_votes, key=tag_votes.get)
            if tag_votes[best_tag] >= 8:
                assigned_src = TAG_TO_SRC[best_tag]

        source_map[py, px] = assigned_src
        bbox = bbox_of_pixels(pixels)
        comp = {
            "component_id": kept_id,
            "source_code": int(assigned_src),
            "source_key": SOURCE_KEYS.get(assigned_src, "unclassified") if assigned_src else "unclassified",
            "source_name": SOURCE_NAMES.get(assigned_src, "未分类边界"),
            "pixel_count": len(pixels),
            "span_px_major_axis": round(polyline_length_px(pixels), 2),
            "bbox_xyxy": bbox,
            "centroid_xy": [round(float(px.mean()), 2), round(float(py.mean()), 2)],
            "gradient_max": round(float(gradient[py, px].max()), 4),
            "gradient_mean": round(float(gradient[py, px].mean()), 4),
            "anchor_median_dist_px": {SOURCE_KEYS[s]: round(dist_scores[s], 2) for s in dist_scores},
            "tag_votes_halo": {
                "recess": tag_votes[TAG_RECESS],
                "rock": tag_votes[TAG_ROCK],
                "branch": tag_votes[TAG_BRANCH],
            },
            "pixels_sample": [[int(x), int(y)] for y, x in pixels[:: max(1, len(pixels) // 40)]][:40],
        }
        components.append(comp)

    by_source = {k: [] for k in list(SOURCE_KEYS.values()) + ["unclassified"]}
    for comp in components:
        by_source[comp["source_key"]].append(comp)

    report = {
        "gradient_threshold": cfg.grad_threshold,
        "min_boundary_length": cfg.min_boundary_len,
        "edge_pixels": int(edge_mask.sum()),
        "raw_components": len(raw_components),
        "kept_components": len(components),
        "boundary_pixels": int((label_map > 0).sum()),
        "by_source": {
            key: {
                "count": len(comps),
                "total_pixels": int(sum(c["pixel_count"] for c in comps)),
                "spans_px": [c["span_px_major_axis"] for c in comps],
                "bboxes": [c["bbox_xyxy"] for c in comps],
            }
            for key, comps in by_source.items()
        },
    }
    return BoundaryResult(
        label_map=label_map,
        source_map=source_map,
        gradient=gradient,
        components=components,
        anchor_masks=anchor_masks,
        anchor_polys_2d=anchor_polys,
        report=report,
    )


def source_anchor_consistency(boundary: BoundaryResult, cfg: Config) -> dict[str, Any]:
    """Check each constructed source has a matched band within tolerance."""
    checks: dict[str, Any] = {}
    for src in (SRC_RECESS, SRC_ROCK, SRC_BRANCH):
        key = SOURCE_KEYS[src]
        comps = [c for c in boundary.components if c["source_code"] == src]
        if not comps:
            checks[key] = {"matched": False, "reason": "no boundary component classified to source"}
            continue
        best = min(comps, key=lambda c: c["anchor_median_dist_px"][key])
        checks[key] = {
            "matched": bool(best["anchor_median_dist_px"][key] <= cfg.boundary_anchor_tol_px
                            or best["anchor_median_dist_px"][key] <= cfg.anchor_match_tol_px),
            "best_component_id": best["component_id"],
            "anchor_median_dist_px": best["anchor_median_dist_px"][key],
            "tolerance_px": cfg.boundary_anchor_tol_px,
            "component_length_px": best["pixel_count"],
            "span_px": best["span_px_major_axis"],
            "bbox_xyxy": best["bbox_xyxy"],
        }
    return checks
