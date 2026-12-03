"""Pairwise similarity fusion and per-fragment candidate rankings.

The shape contribution is a transparent weighted blend of:

* whole-contour shape-context distance (silhouette);
* best fracture-edge curvature/geometry distance (edge locality);
* full-contour curvature cyclic distance.

The texture contribution comes from the texture signature when both
fragments have usable texture; otherwise the pair is scored shape-only and
``texture_used=False`` is recorded so the decision basis stays auditable.

Every candidate row records the separate shape and texture contributions.
"""

from __future__ import annotations

from itertools import combinations

import numpy as np

from .fracture import edge_curvature_distance
from .geometry import cyclic_profile_distance, shape_context_distance
from .texture import texture_distance


def pair_key(a: str, b: str) -> str:
    return "|".join(sorted((str(a), str(b))))


def parse_pair_key(key: str) -> tuple[str, str]:
    a, b = key.split("|", 1)
    return a, b


def compute_pair_score(rep_a: dict, rep_b: dict, cfg: dict) -> dict:
    mcfg = cfg["matching"]
    sc_cfg = cfg.get("shape_context", {})
    fcfg = cfg.get("fracture", {})

    sc_a = np.asarray(rep_a["contour"]["shape_context"], dtype=float)
    sc_b = np.asarray(rep_b["contour"]["shape_context"], dtype=float)
    sc_dist, sc_shift = shape_context_distance(sc_a, sc_b)

    curv_a = np.asarray(rep_a["contour"]["curvature"], dtype=float)
    curv_b = np.asarray(rep_b["contour"]["curvature"], dtype=float)
    curv_dist, curv_corr, curv_shift, _ = cyclic_profile_distance(
        curv_a, curv_b, allow_reverse=False
    )

    edge_dist = edge_curvature_distance(rep_a, rep_b, fcfg)

    w_sc = float(mcfg.get("w_sc", 0.50))
    w_ec = float(mcfg.get("w_edge_curv", 0.35))
    w_cv = float(mcfg.get("w_full_curv", 0.15))
    w_sum = w_sc + w_ec + w_cv
    shape_dist = (w_sc * sc_dist + w_ec * edge_dist + w_cv * curv_dist) / w_sum
    shape_similarity = float(np.clip(1.0 - shape_dist, 0.0, 1.0))

    tex_dist = texture_distance(rep_a["texture"], rep_b["texture"])
    texture_used = tex_dist is not None
    if texture_used:
        tex_similarity = float(np.clip(1.0 - tex_dist, 0.0, 1.0))
        w_shape = float(mcfg.get("w_shape", 0.70))
        w_texture = float(mcfg.get("w_texture", 0.30))
        fused = w_shape * shape_similarity + w_texture * tex_similarity
        shape_contrib = w_shape * shape_similarity
        texture_contrib = w_texture * tex_similarity
    else:
        tex_similarity = None
        fused = shape_similarity
        w_shape = 1.0
        w_texture = 0.0
        shape_contrib = shape_similarity
        texture_contrib = 0.0

    return {
        "pair_key": pair_key(rep_a["fragment_id"], rep_b["fragment_id"]),
        "fragment_a": rep_a["fragment_id"],
        "fragment_b": rep_b["fragment_id"],
        "fused_similarity": round(float(fused), 6),
        "shape_similarity": round(shape_similarity, 6),
        "texture_similarity": round(tex_similarity, 6) if tex_similarity is not None else None,
        "shape_contribution": round(float(shape_contrib), 6),
        "texture_contribution": round(float(texture_contrib), 6),
        "shape_distance": round(float(shape_dist), 6),
        "shape_sc_dist": round(float(sc_dist), 6),
        "shape_curv_dist": round(float(curv_dist), 6),
        "shape_edge_curv_dist": round(float(edge_dist), 6),
        "curvature_corr": round(float(curv_corr), 4),
        "sc_shift": int(sc_shift),
        "curv_shift": int(curv_shift),
        "texture_distance": round(float(tex_dist), 6) if tex_dist is not None else None,
        "texture_used": bool(texture_used),
        "fusion_weights": {"shape": w_shape, "texture": w_texture},
    }


def build_candidate_lists(reps: dict[str, dict], cfg: dict) -> dict:
    """Compute all pairwise scores, rankings and the validation-selected set.

    Returns ``{"pair_rows": [...], "candidates": {fid: [row,...]},
    "selected_pairs": [pair_key,...]}``.
    """
    ids = sorted(reps.keys())
    pair_rows: dict[str, dict] = {}
    for a, b in combinations(ids, 2):
        row = compute_pair_score(reps[a], reps[b], cfg)
        pair_rows[row["pair_key"]] = row
    return rank_pair_rows(list(pair_rows.values()), ids, cfg)


def rank_pair_rows(pair_rows: list[dict], ids: list[str], cfg: dict) -> dict:
    """Rank merged pair rows and choose the pairs sent to geometry validation."""
    mcfg = cfg["matching"]
    top_k = int(mcfg.get("top_k", 10))
    sc_threshold = float(mcfg.get("silhouette_sc_threshold", 0.22))
    edge_recall = float(mcfg.get("edge_recall_dist", 0.24))

    pair_index = {row["pair_key"]: row for row in pair_rows}

    # Per-fragment ranked lists (full ranking, deterministic tie break).
    candidates: dict[str, list[dict]] = {fid: [] for fid in ids}
    for row in pair_rows:
        candidates[row["fragment_a"]].append(row)
        candidates[row["fragment_b"]].append(row)
    for fid in ids:
        candidates[fid].sort(key=lambda r: (-r["fused_similarity"], r["pair_key"]))
        for rank, row in enumerate(candidates[fid], start=1):
            row.setdefault("_ranks", {})[fid] = rank

    selected: set[str] = set()
    # 1) top-K by fused similarity for every fragment
    for fid in ids:
        for row in candidates[fid][:top_k]:
            selected.add(row["pair_key"])
    # 2) high global silhouette similarity (look-alike decoys must be checked)
    for row in pair_rows:
        if row["shape_sc_dist"] <= sc_threshold:
            selected.add(row["pair_key"])
        # 3) strong fracture-edge shape agreement (recall safety net)
        if row["shape_edge_curv_dist"] <= edge_recall:
            selected.add(row["pair_key"])

    # Attach ranks into each row and a per-list rank field for the owner view.
    candidate_output: dict[str, list[dict]] = {}
    for fid in ids:
        view = []
        for rank, row in enumerate(candidates[fid], start=1):
            other = row["fragment_b"] if row["fragment_a"] == fid else row["fragment_a"]
            view.append({
                "rank": rank,
                "fragment_id": other,
                "pair_key": row["pair_key"],
                "fused_similarity": row["fused_similarity"],
                "shape_similarity": row["shape_similarity"],
                "texture_similarity": row["texture_similarity"],
                "shape_contribution": row["shape_contribution"],
                "texture_contribution": row["texture_contribution"],
                "shape_distance": row["shape_distance"],
                "shape_sc_dist": row["shape_sc_dist"],
                "shape_curv_dist": row["shape_curv_dist"],
                "shape_edge_curv_dist": row["shape_edge_curv_dist"],
                "texture_distance": row["texture_distance"],
                "texture_used": row["texture_used"],
                "selected_for_validation": row["pair_key"] in selected,
            })
        candidate_output[fid] = view

    for row in pair_rows:
        row["rank_a"] = row.get("_ranks", {}).get(row["fragment_a"])
        row["rank_b"] = row.get("_ranks", {}).get(row["fragment_b"])
        row["selected_for_validation"] = row["pair_key"] in selected
        row.pop("_ranks", None)

    return {
        "pair_rows": sorted(pair_rows, key=lambda r: r["pair_key"]),
        "pair_index": pair_index,
        "candidates": candidate_output,
        "selected_pairs": sorted(selected),
    }
