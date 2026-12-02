"""Source-frame contribution ranking for distortion regions."""

from __future__ import annotations

from typing import Any

import numpy as np

from .imageops import gradient_magnitude, highfreq_energy
from .validation import Dataset, column_to_mileage


def _residual_evidence(dataset: Dataset, frame_id: str, x0: int, x1: int,
                       y0: int, y1: int) -> dict[str, Any] | None:
    meta = dataset.frame_meta.get(frame_id)
    if meta is None:
        return None
    fx0 = int(meta["x0"])
    fx1 = min(fx0 + int(meta["width"]), dataset.panorama.shape[1])
    sx0, sx1 = max(x0, fx0), min(x1, fx1)
    if sx1 <= sx0:
        return None
    y0 = max(0, y0)
    y1 = min(dataset.panorama.shape[0], y1)
    if y1 <= y0:
        return None
    pano = np.asarray(dataset.panorama[y0:y1, sx0:sx1], dtype=np.float64)
    src = np.asarray(dataset.frames[frame_id][y0:y1, sx0 - fx0:sx1 - fx0], dtype=np.float64)
    diff = pano - src
    mae = float(np.mean(np.abs(diff)))
    mean_delta = float(np.mean(diff))
    grad = float(np.mean(np.abs(gradient_magnitude(pano) - gradient_magnitude(src))))
    hf_p = highfreq_energy(pano)
    hf_s = highfreq_energy(src)
    hf_ratio = float(np.sqrt((hf_p + 1e-12) / (hf_s + 1e-12)))
    hf_loss = float(max(0.0, 1.0 - min(hf_ratio, 1.5)))
    score = mae + 0.75 * grad + 0.50 * abs(mean_delta) + 25.0 * hf_loss
    return {
        "mae": mae,
        "mean_delta": mean_delta,
        "gradient_residual": grad,
        "hf_ratio": hf_ratio,
        "hf_loss": hf_loss,
        "score": float(score),
        "area_px": int((sx1 - sx0) * (y1 - y0)),
        "columns": [sx0, sx1],
    }


def attribute_region(dataset: Dataset, region: dict[str, Any],
                     cfg: dict[str, Any]) -> dict[str, Any]:
    """Rank source frames contributing to a defect region.

    The exclusive contribution of each frame is scored first.  If two frame
    scores are close, residual evidence measured only in their shared overlap
    band decides the primary/secondary order.
    """
    x0, x1 = int(region["x0"]), int(region["x1"])
    y0, y1 = int(region["y0"]), int(region["y1"])
    ordered_meta = sorted(dataset.frame_meta.values(), key=lambda m: int(m["x0"]))
    neighbor_of: dict[str, tuple[str | None, str | None]] = {}
    for idx, meta in enumerate(ordered_meta):
        left_id = str(ordered_meta[idx - 1]["frame_id"]) if idx > 0 else None
        right_id = str(ordered_meta[idx + 1]["frame_id"]) if idx + 1 < len(ordered_meta) else None
        neighbor_of[str(meta["frame_id"])] = (left_id, right_id)
    candidates: list[dict[str, Any]] = []
    for fid, meta in dataset.frame_meta.items():
        fx0 = int(meta["x0"])
        fx1 = min(fx0 + int(meta["width"]), dataset.panorama.shape[1])
        if fx1 <= x0 or fx0 >= x1:
            continue
        stitch_left = int(meta["stitch_left"])
        stitch_right = int(meta["stitch_right"])
        ex0, ex1 = max(x0, stitch_left), min(x1, stitch_right)
        if ex1 > ex0:
            evidence = _residual_evidence(dataset, fid, ex0, ex1, y0, y1)
            source = "exclusive_contribution"
            contribution_weight = 1.0
        else:
            evidence = _residual_evidence(dataset, fid, x0, x1, y0, y1)
            source = "overlap_only"
            contribution_weight = 0.72
        if evidence is None:
            continue

        overlap_scores: list[float] = []
        overlap_areas: list[int] = []
        nleft, nright = neighbor_of.get(fid, (None, None))
        for neighbor_id in (nleft, nright):
            nmeta = dataset.frame_meta.get(str(neighbor_id))
            if nmeta is None:
                continue
            ox0 = max(x0, fx0, int(nmeta["x0"]))
            ox1 = min(x1, fx1, int(nmeta["x0"]) + int(nmeta["width"]))
            if ox1 <= ox0:
                continue
            ov = _residual_evidence(dataset, fid, ox0, ox1, y0, y1)
            if ov is not None:
                overlap_scores.append(float(ov["score"]))
                overlap_areas.append(int(ov["area_px"]))
        overlap_evidence = float(sum(overlap_scores) / len(overlap_scores)) if overlap_scores else 0.0

        candidates.append({
            "frame_id": fid,
            "evidence_source": source,
            "raw_score": float(evidence["score"]),
            "score": float(evidence["score"] * contribution_weight),
            "contribution_weight": float(contribution_weight),
            "overlap_evidence": overlap_evidence,
            "overlap_area_px": int(sum(overlap_areas)),
            "mae": evidence["mae"],
            "mean_delta": evidence["mean_delta"],
            "gradient_residual": evidence["gradient_residual"],
            "hf_ratio": evidence["hf_ratio"],
            "evidence_area_px": int(evidence["area_px"]),
            "evidence_columns": evidence["columns"],
            "overlap_left_frame": nleft,
            "overlap_right_frame": nright,
            "coverage": [fx0, fx1],
            "contribution": [stitch_left, stitch_right],
        })

    if not candidates:
        return {
            "x0": x0, "x1": x1, "y0": y0, "y1": y1,
            "mileage_start_m": round(float(column_to_mileage(dataset, x0)), 3),
            "mileage_end_m": round(float(column_to_mileage(dataset, max(x0, x1 - 1))), 3),
            "ranking": [], "primary_frame": None, "secondary_frame": None,
            "overlap_tie_break_used": False,
        }

    max_score = max(c["score"] for c in candidates)
    tie_band = max(0.05 * max_score, 0.25)
    tied = [c for c in candidates if max_score - c["score"] <= tie_band]
    tie_break_used = len(tied) > 1
    if tie_break_used:
        ordered = sorted(tied, key=lambda c: (
            -c["overlap_evidence"], -c["score"], -c["evidence_area_px"], c["frame_id"]))
        rest = [c for c in candidates if c not in tied]
        rest.sort(key=lambda c: (-c["score"], -c["overlap_evidence"], c["frame_id"]))
        candidates = ordered + rest
    else:
        candidates.sort(key=lambda c: (-c["score"], -c["overlap_evidence"],
                                       -c["evidence_area_px"], c["frame_id"]))

    ranked: list[dict[str, Any]] = []
    for rank, cand in enumerate(candidates, start=1):
        role = "primary" if rank == 1 else ("secondary" if rank == 2 else "contributor")
        ranked.append({**cand, "rank": rank, "role": role})
    return {
        "x0": x0, "x1": x1, "y0": y0, "y1": y1,
        "mileage_start_m": round(float(column_to_mileage(dataset, x0)), 3),
        "mileage_end_m": round(float(column_to_mileage(dataset, max(x0, x1 - 1))), 3),
        "ranking": ranked,
        "primary_frame": ranked[0]["frame_id"] if ranked else None,
        "secondary_frame": ranked[1]["frame_id"] if len(ranked) > 1 else None,
        "overlap_tie_break_used": bool(tie_break_used),
    }


def attribute_components(dataset: Dataset, components: list[dict[str, Any]],
                         cfg: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for comp in components:
        attr = attribute_region(dataset, comp, cfg)
        out.append({
            "component_id": comp["component_id"],
            "class": comp["class"],
            "x0": comp["x0"], "x1": comp["x1"],
            "y0": comp["y0"], "y1": comp["y1"],
            "mileage_start_m": comp["mileage_start_m"],
            "mileage_end_m": comp["mileage_end_m"],
            **{k: attr[k] for k in ("ranking", "primary_frame", "secondary_frame",
                                   "overlap_tie_break_used")},
        })
    return out
