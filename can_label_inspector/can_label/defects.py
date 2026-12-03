"""Broken-stroke detection inside character boxes.

Requirement 5 defines a broken stroke as an interruption of stroke coverage
inside a character box.  Our component representation makes this concrete:
the main glyph component plus a detached, stroke-like fragment separated by a
short empty gap along the stroke.  Legitimate dot components (e.g. ``i``) are
excluded by shape rules.
"""
from __future__ import annotations

import numpy as np

from .imaging import quad_mask
from .report import make_anomaly


def _min_pair_distance(coords_a, coords_b, chunk=2048):
    if len(coords_a) == 0 or len(coords_b) == 0:
        return float("inf"), None
    best = float("inf")
    best_pair = None
    for start in range(0, len(coords_a), chunk):
        block = coords_a[start : start + chunk]
        delta = block[:, None, :] - coords_b[None, :, :]
        dist2 = np.sum(delta * delta, axis=2)
        flat = int(np.argmin(dist2))
        ia, ib = np.unravel_index(flat, dist2.shape)
        value = float(np.sqrt(dist2[ia, ib]))
        if value < best:
            best = value
            best_pair = (block[ia], coords_b[ib])
    return best, best_pair


def detect_broken_for_char(line, char, extraction, comp_by_id, cfg,
                           pred_by_id=None):
    shape = extraction.text_label.shape
    mask = quad_mask(shape, char["quad"])
    labels_in = extraction.text_label[mask]
    ids, counts = np.unique(labels_in[labels_in > 0], return_counts=True)
    overlap = {int(cid): int(cnt) for cid, cnt in zip(ids, counts)}
    if not overlap:
        return None

    main_cid = max(overlap, key=overlap.get)
    main_yx = np.column_stack(np.nonzero(extraction.text_label == main_cid))
    main_coords = main_yx[:, ::-1].astype(float)

    min_fragment_area = int(cfg.get("broken_fragment_min_area", 18))
    gap_min = float(cfg.get("broken_gap_min_px", 2.5))
    gap_max = float(cfg.get("broken_gap_max_px", 22.0))

    candidates = []
    for cid, count in overlap.items():
        if cid == main_cid or count < min_fragment_area:
            continue
        comp = comp_by_id.get(cid)
        if comp is None or comp.classification != "text":
            continue
        # Legitimate dots / punctuation (e.g. the dot of 'i') are small round
        # components sitting in the upper band of the main glyph; a break
        # fragment lies along the stroke band and must be investigated.
        main_comp = comp_by_id.get(main_cid)
        main_bbox = main_comp.bbox if main_comp is not None else [0, 0, 0, 0]
        upper_band_y = main_bbox[1] + 0.35 * max(1, main_bbox[3] - main_bbox[1])
        dot_like = (comp.area < 95 and 0.5 <= comp.aspect <= 1.8
                    and comp.stroke_width < 9.0
                    and comp.centroid[1] < upper_band_y)
        if dot_like:
            continue
        frag_yx = np.column_stack(np.nonzero(extraction.text_label == cid))
        frag_coords = frag_yx[:, ::-1].astype(float)
        gap, pair = _min_pair_distance(frag_coords, main_coords)
        if gap < gap_min or gap > gap_max:
            continue
        stroke_like = comp.aspect >= 1.5 or comp.stroke_width >= 3.0 or comp.area >= 35
        if not stroke_like:
            continue
        ys, xs = np.nonzero(extraction.text_label == cid)
        gap_bbox = [int(xs.min()) - 2, int(ys.min()) - 2,
                    int(xs.max()) + 2, int(ys.max()) + 2]
        candidates.append({
            "fragment_component_id": cid,
            "main_component_id": main_cid,
            "fragment_area": comp.area,
            "fragment_aspect": round(comp.aspect, 3),
            "gap_px": round(gap, 3),
            "gap_bbox": [max(0, v) for v in gap_bbox],
            "closest_points": None if pair is None else [
                [round(float(pair[0][0]), 3), round(float(pair[0][1]), 3)],
                [round(float(pair[1][0]), 3), round(float(pair[1][1]), 3)]],
        })
    if not candidates:
        return None
    best = min(candidates, key=lambda c: c["gap_px"])
    design_pos = None
    char_label = None
    for entry in line.alignment:
        if entry["detected_index_in_line"] == char["index_in_line"]:
            design_pos = entry["design_char_index"]
            break
    if design_pos is not None and pred_by_id is not None:
        pred = pred_by_id.get(line.design_line_id)
        if pred is not None and design_pos < len(pred["chars"]):
            char_label = pred["chars"][design_pos]["char"]
    return make_anomaly(
        "broken_stroke", char,
        severity="high",
        design_line_id=line.design_line_id,
        design_char_index=design_pos,
        char=char_label,
        region_quad=char["quad"],
        measurements={"detached_fragment_area": best["fragment_area"],
                      "fragment_aspect_ratio": best["fragment_aspect"],
                      "stroke_gap_px": best["gap_px"]},
        deviation={"gap_px": best["gap_px"],
                   "gap_range_px": [gap_min, gap_max]},
        evidence={"rule": "stroke coverage interrupted inside character quad; "
                          "detached stroke-like component separated by a gap",
                  "detached_component_ids": [best["fragment_component_id"]],
                  "main_component_id": best["main_component_id"],
                  "gap_bbox": best["gap_bbox"],
                  "closest_points": best["closest_points"]},
    )


def detect_broken_strokes(lines, extraction, comp_by_id, cfg, predictions=None):
    pred_by_id = {p["line_id"]: p for p in (predictions or [])}
    anomalies = []
    for line in lines:
        for char in line.chars:
            anomaly = detect_broken_for_char(line, char, extraction,
                                             comp_by_id, cfg, pred_by_id)
            if anomaly is not None:
                anomalies.append(anomaly)
    return anomalies
