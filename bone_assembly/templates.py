"""Bone-part reference templates and template-based part assignment.

A template is a canonical closed outline polygon (JSON).  Each fragment is
scored against a template by combining:

* whole-contour shape-context distance (silhouette);
* partial-curvature subsequence matching of the fragment's **exterior**
  contour runs (contour indices not covered by fracture annotations) against
  the template outline.  This lets a broken piece match the bone region it
  came from even though its full outline contains fracture cuts.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .geometry import (
    cyclic_profile_distance,
    resample_closed,
    resample_open,
    curvature_profile,
    shape_context,
    shape_context_distance,
    trace_outer_contour,
)
from .util import load_json


class Template:
    def __init__(self, data: dict, sc_cfg: dict, contour_points: int = 128,
                 curv_points: int = 256):
        self.data = data
        self.template_id = str(data["template_id"])
        self.part_name = str(data.get("part_name", self.template_id))
        self.part_name_zh = str(data.get("part_name_zh", self.part_name))
        self.description = data.get("description", "")
        poly = np.asarray(data["canonical_polygon"], dtype=float)
        self.polygon = poly
        self.sc_pts, self.perimeter = resample_closed(poly, contour_points)
        self.sc = shape_context(
            self.sc_pts,
            radial_bins=int(sc_cfg.get("radial_bins", 5)),
            angular_bins=int(sc_cfg.get("angular_bins", 12)),
            radial_min=float(sc_cfg.get("radial_min", 0.06)),
            radial_max=float(sc_cfg.get("radial_max", 2.2)),
        )
        self.curv_pts, _ = resample_closed(poly, curv_points)
        self.curvature, _ = curvature_profile(self.curv_pts, closed=True, smooth_sigma=2.0)
        self.curvature_128, _ = curvature_profile(self.sc_pts, closed=True, smooth_sigma=2.2)


def load_templates(templates_dir: str | Path, cfg: dict) -> list[Template]:
    d = Path(templates_dir)
    templates = []
    if not d.exists():
        return templates
    for path in sorted(d.glob("*.json")):
        data = load_json(path)
        if "canonical_polygon" not in data:
            continue
        templates.append(Template(data, cfg.get("shape_context", {}),
                                  contour_points=int(cfg.get("contour_resample_points", 128))))
    return templates


def exterior_runs_from_annotation(annotation: dict) -> list[np.ndarray]:
    """Split the raw contour polygon into runs not covered by fracture edges.

    Uses ``contour_index_range=[start, end]`` annotations when present;
    otherwise treats the whole contour as one closed exterior run.
    """
    contour = np.asarray(annotation["contour"], dtype=float)
    n = len(contour)
    covered = np.zeros(n, dtype=bool)
    has_ranges = False
    for edge in annotation.get("fracture_edges", []) or []:
        rng = edge.get("contour_index_range")
        if isinstance(rng, (list, tuple)) and len(rng) == 2:
            has_ranges = True
            start, end = int(rng[0]), int(rng[1])
            if end >= start:
                covered[start:end + 1] = True
            else:  # wrap-around range
                covered[start:] = True
                covered[:end + 1] = True
    if not has_ranges:
        return [contour]

    runs = []
    i = 0
    while i < n:
        if covered[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and not covered[j + 1]:
            j += 1
        runs.append(contour[i:j + 1])
        i = j + 1
    # Wrap-around merge: first and last runs may be contiguous across index 0.
    if len(runs) >= 2 and not covered[0] and not covered[-1]:
        merged = np.vstack([runs[-1], runs[0]])
        runs = [merged] + runs[1:-1]
    return [r for r in runs if len(r) >= 4]


def _subsequence_curvature_distance(run_curv: np.ndarray, tpl_curv: np.ndarray,
                                   n_windows: int = 12) -> float:
    """Best correlation distance of an open run profile inside a template arc."""
    mr = len(run_curv)
    nt = len(tpl_curv)
    run_z = (run_curv - run_curv.mean()) / (run_curv.std() + 1e-9)
    best_corr = -2.0
    window_fracs = np.linspace(0.16, 0.95, n_windows)
    for wf in window_fracs:
        width = max(mr + 2, int(round(wf * nt)))
        for off in range(0, nt, 2):
            arc_idx = (off + np.arange(width)) % nt
            arc = tpl_curv[arc_idx]
            mapped = np.interp(np.linspace(0.0, width - 1.0, mr),
                                np.arange(width), arc)
            mapped_z = (mapped - mapped.mean()) / (mapped.std() + 1e-9)
            corr = float(np.mean(run_z * mapped_z))
            if corr > best_corr:
                best_corr = corr
    return float(np.clip((1.0 - best_corr) / 2.0, 0.0, 1.0))


def fragment_template_distance(rep: dict, annotation: dict | None, template: Template) -> dict:
    """Distance from one fragment to a template, with component breakdown."""
    sc_a = np.asarray(rep["contour"]["shape_context"], dtype=float)
    d_sc, shift = shape_context_distance(sc_a, template.sc)

    d_ext = 1.0
    ext_detail = None
    if annotation is not None:
        runs = exterior_runs_from_annotation(annotation)
        run_distances = []
        for run in runs:
            if len(run) >= 8:
                pts, length = resample_open(run, 64)
                curv, _ = curvature_profile(pts, closed=False, smooth_sigma=1.8)
                d_run = _subsequence_curvature_distance(curv, template.curvature)
                run_distances.append(d_run)
            else:
                # Very short exterior run: compare as closed-ish curvature.
                pts, _ = resample_closed(run, 64) if len(run) >= 3 else (run, 0.0)
                if len(pts) >= 3:
                    curv, _ = curvature_profile(pts, closed=True, smooth_sigma=1.8)
                    d_cyc, _, _, _ = cyclic_profile_distance(curv, template.curvature[:64]
                                                            if len(template.curvature) >= 64
                                                            else template.curvature)
                    run_distances.append(d_cyc)
        if run_distances:
            d_ext = float(min(run_distances))
            ext_detail = [round(float(d), 4) for d in run_distances]
    else:
        # Fallback: whole contour cyclic curvature distance.
        k_a = np.asarray(rep["contour"]["curvature"], dtype=float)
        k_t = np.asarray(template.curvature[:len(k_a)], dtype=float)
        d_ext, _, _, _ = cyclic_profile_distance(k_a, k_t)

    d_total = float(np.clip(0.45 * d_sc + 0.55 * d_ext, 0.0, 1.0))
    return {
        "template_id": template.template_id,
        "part_name": template.part_name,
        "part_name_zh": template.part_name_zh,
        "distance": round(d_total, 6),
        "sc_distance": round(d_sc, 6),
        "exterior_curv_distance": round(d_ext, 6),
        "exterior_run_distances": ext_detail,
        "sc_shift": shift,
    }


def rank_templates_for_fragment(rep: dict, annotation: dict | None,
                                templates: list[Template]) -> list[dict]:
    scored = [fragment_template_distance(rep, annotation, t) for t in templates]
    scored.sort(key=lambda x: x["distance"])
    for i, item in enumerate(scored):
        item["rank"] = i + 1
    if len(scored) >= 2:
        scored[0]["margin_to_second"] = round(scored[1]["distance"] - scored[0]["distance"], 6)
    else:
        scored[0]["margin_to_second"] = 1.0 if scored else 0.0
    return scored


def assign_group_part(member_reps: list[dict], member_annotations: dict,
                      templates: list[Template], gcfg: dict) -> dict:
    """Aggregate per-fragment template scores into a group-level part call."""
    per_fragment = {}
    aggregate = {t.template_id: [] for t in templates}
    for rep in member_reps:
        fid = rep["fragment_id"]
        ranking = rank_templates_for_fragment(
            rep, member_annotations.get(fid), templates
        )
        per_fragment[fid] = ranking
        for item in ranking:
            aggregate[item["template_id"]].append(item["distance"])

    group_scores = []
    for t in templates:
        vals = aggregate[t.template_id]
        group_scores.append({
            "template_id": t.template_id,
            "part_name": t.part_name,
            "part_name_zh": t.part_name_zh,
            "mean_distance": round(float(np.mean(vals)), 6) if vals else 1.0,
            "max_distance": round(float(np.max(vals)), 6) if vals else 1.0,
            "member_distances": [round(float(v), 4) for v in vals],
        })
    group_scores.sort(key=lambda x: x["mean_distance"])
    best = group_scores[0] if group_scores else None
    second = group_scores[1] if len(group_scores) > 1 else None
    margin = (second["mean_distance"] - best["mean_distance"]) if best and second else 1.0

    max_dist = float(gcfg.get("template_match_max_dist", 0.62))
    min_margin = float(gcfg.get("template_margin_min", 0.08))
    confident = bool(best and best["mean_distance"] <= max_dist and margin >= min_margin)

    # Member-level disagreement with the group call.
    disagreeing = []
    pair_margin = float(gcfg.get("part_pair_margin", 0.10))
    for fid, ranking in per_fragment.items():
        top = ranking[0]
        if top["template_id"] != best["template_id"]:
            margin_f = top.get("margin_to_second", 0.0)
            if margin_f >= pair_margin and top["distance"] <= max_dist:
                disagreeing.append({
                    "fragment_id": fid,
                    "personal_best": top["template_id"],
                    "distance": top["distance"],
                    "margin": margin_f,
                })

    return {
        "part_template_id": best["template_id"] if best else None,
        "part_name": best["part_name"] if best else None,
        "part_name_zh": best["part_name_zh"] if best else None,
        "mean_distance": best["mean_distance"] if best else None,
        "margin": round(float(margin), 6),
        "confident": confident,
        "scores": group_scores,
        "per_fragment": per_fragment,
        "disagreeing_members": disagreeing,
    }


def _assemble_group_mask(members, reps, annotations, to_root, canvas=1024, margin=90):
    """Rasterize registered member contours into one union mask."""
    transformed = {}
    all_points = []
    for fid in members:
        poly = np.asarray(annotations[fid]["contour"], dtype=float)
        matrix = to_root.get(fid, np.eye(3))
        hom = np.column_stack([poly, np.ones(len(poly))])
        mapped = (matrix @ hom.T).T[:, :2]
        transformed[fid] = mapped
        all_points.append(mapped)
    all_points = np.vstack(all_points)
    mn = all_points.min(axis=0)
    mx = all_points.max(axis=0)
    extent = np.maximum(mx - mn, 1e-6)
    scale = (canvas - 2 * margin) / max(float(extent.max()), 1e-6)

    mask_img = Image.new("L", (canvas, canvas), 0)
    draw = ImageDraw.Draw(mask_img)
    for mapped in transformed.values():
        canvas_pts = (mapped - mn) * scale + margin
        draw.polygon([(float(x), float(y)) for x, y in canvas_pts], fill=255)
    return np.asarray(mask_img) > 0


def classify_assembled_group(*, members: list[str], reps: dict, annotations: dict,
                             edge_by_pair: dict, templates: list[Template],
                             cfg: dict) -> dict:
    """Register validated pieces into one frame, reconstruct the assembled
    outline and classify the whole bone against reference templates.

    The per-fragment template rankings are still computed for conflict
    detection, but the group part call is driven by the assembled contour.
    """
    from .fracture import estimate_pair_transform

    gcfg = cfg.get("grouping", {})
    sc_cfg = cfg.get("shape_context", {})
    fcfg = cfg.get("fracture", {})

    adj: dict[str, list] = {fid: [] for fid in members}
    for key, (a, b, rec) in edge_by_pair.items():
        if a not in adj or b not in adj:
            continue
        matrix_b_to_a = estimate_pair_transform(reps[a], reps[b], rec)
        if matrix_b_to_a is None:
            continue
        adj[a].append((b, matrix_b_to_a))
        adj[b].append((a, np.linalg.inv(matrix_b_to_a)))

    root = members[0]
    to_root: dict[str, np.ndarray] = {root: np.eye(3)}
    stack = [root]
    while stack:
        current = stack.pop()
        for neighbor, matrix_neighbor_to_current in adj.get(current, []):
            if neighbor in to_root:
                continue
            to_root[neighbor] = to_root[current] @ matrix_neighbor_to_current
            stack.append(neighbor)

    part_call = assign_group_part(
        [reps[f] for f in members], annotations, templates, gcfg
    )

    assembled_info = {"method": "registered_union_contour", "traced_points": 0,
                      "registered_members": sorted(to_root), "canvas": 1024}
    scores = None
    try:
        mask = _assemble_group_mask(members, reps, annotations, to_root)
        traced = trace_outer_contour(mask)
        assembled_info["traced_points"] = int(len(traced))
        if len(traced) >= 32:
            n_contour = int(cfg.get("contour_resample_points", 128))
            pts, _ = resample_closed(traced, n_contour)
            curv, _ = curvature_profile(pts, closed=True, smooth_sigma=2.2)
            hist = shape_context(
                pts,
                radial_bins=int(sc_cfg.get("radial_bins", 5)),
                angular_bins=int(sc_cfg.get("angular_bins", 12)),
                radial_min=float(sc_cfg.get("radial_min", 0.06)),
                radial_max=float(sc_cfg.get("radial_max", 2.2)),
            )
            scores = []
            for tpl in templates:
                d_sc, _ = shape_context_distance(hist, tpl.sc)
                d_curv, corr, _, _ = cyclic_profile_distance(curv, tpl.curvature_128)
                distance = float(np.clip(0.6 * d_sc + 0.4 * d_curv, 0.0, 1.0))
                scores.append({
                    "template_id": tpl.template_id,
                    "part_name": tpl.part_name,
                    "part_name_zh": tpl.part_name_zh,
                    "mean_distance": round(distance, 6),
                    "distance": round(distance, 6),
                    "sc_distance": round(d_sc, 6),
                    "curvature_distance": round(d_curv, 6),
                    "curvature_corr": round(corr, 4),
                })
            scores.sort(key=lambda x: x["mean_distance"])
    except Exception as exc:  # assembly is best-effort; fall back to per-frag
        assembled_info["error"] = f"{type(exc).__name__}: {exc}"
        scores = None

    if scores:
        best = scores[0]
        second = scores[1] if len(scores) > 1 else None
        margin = (second["mean_distance"] - best["mean_distance"]) if second else 1.0
        max_dist = float(gcfg.get("assembled_match_max_dist", 0.15))
        min_margin = float(gcfg.get("assembled_margin_min", 0.03))
        confident = bool(best["mean_distance"] <= max_dist and margin >= min_margin)
        part_call["scores"] = scores
        part_call["part_template_id"] = best["template_id"]
        part_call["part_name"] = best["part_name"]
        part_call["part_name_zh"] = best["part_name_zh"]
        part_call["mean_distance"] = best["mean_distance"]
        part_call["margin"] = round(float(margin), 6)
        part_call["confident"] = confident
        part_call["assembled"] = assembled_info
    else:
        part_call["assembled"] = assembled_info
    return part_call
