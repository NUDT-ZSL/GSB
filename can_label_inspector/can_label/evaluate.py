"""Ground-truth evaluation: line recall, char error and failure attribution."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .design import align_sequences
from .imaging import quad_mask, read_gray


def _greedy_char_match(det_chars, gt_chars, max_dist):
    pairs = []
    for di, det in enumerate(det_chars):
        for gi, gt in enumerate(gt_chars):
            dist = float(np.linalg.norm(np.asarray(det["center"])
                                         - np.asarray(gt["center"])))
            if dist <= max_dist:
                pairs.append((dist, di, gi))
    pairs.sort(key=lambda t: t[0])
    used_d, used_g = set(), set()
    matches = []
    for dist, di, gi in pairs:
        if di in used_d or gi in used_g:
            continue
        used_d.add(di)
        used_g.add(gi)
        matches.append({"det_index": di, "gt_index": gi, "distance_px": dist})
    return matches, used_d, used_g


def _load_truth_mask(gt_path):
    if not gt_path:
        return None
    path = Path(gt_path).resolve().parent / "truth_text_mask.png"
    if path.is_file():
        return read_gray(path) < 128
    return None


def evaluate_case(ground_truth, loc_doc, cfg, extraction=None, gt_path=None):
    max_line_dist = float(cfg.get("line_match_max_dist", 26.0))
    max_char_dist = float(cfg.get("char_match_max_dist", 15.0))
    truth_mask = _load_truth_mask(gt_path)
    candidate_mask = getattr(extraction, "candidate_mask", None)
    comp_by_id = extraction.by_id() if extraction is not None else {}

    det_lines = loc_doc["lines"]
    det_chars_flat = loc_doc["characters"]
    det_by_line = {}
    for char in det_chars_flat:
        det_by_line.setdefault(char["line_index"], []).append(char)
    for chars in det_by_line.values():
        chars.sort(key=lambda c: c["index_in_line"])

    gt_lines = ground_truth["lines"]

    # ---- Line matching via sequence alignment scores ----------------------
    line_candidates = []
    line_align = {}
    for dline in det_lines:
        dchars = det_by_line.get(dline["line_index"], [])
        for gline in gt_lines:
            gchars = gline["chars"]
            if not dchars or not gchars:
                continue
            pairs, mean_dist = align_sequences(dchars, gchars)
            penalty = 4.0 * abs(len(dchars) - len(gchars))
            score = mean_dist + penalty
            line_candidates.append((score, dline["line_index"], gline["line_id"]))
            line_align[(dline["line_index"], gline["line_id"])] = pairs
    line_candidates.sort(key=lambda t: t[0])
    used_det_lines, used_gt_lines = set(), set()
    line_matches = {}
    for score, dindex, gid in line_candidates:
        if dindex in used_det_lines or gid in used_gt_lines:
            continue
        if score > max_line_dist:
            continue
        used_det_lines.add(dindex)
        used_gt_lines.add(gid)
        line_matches[dindex] = gid

    char_errors = []
    missed_chars = []
    false_chars = []
    line_attributions = []
    matched_line_pairs = []

    for gline in gt_lines:
        gid = gline["line_id"]
        dindex = next((di for di, matched_gid in line_matches.items()
                        if matched_gid == gid), None)
        gchars = gline["chars"]
        if dindex is None:
            attribution = _attribute_missed_line(
                gline, ground_truth, cfg, extraction, candidate_mask,
                truth_mask, comp_by_id)
            line_attributions.append({
                "ground_truth_line_id": gid,
                "status": "missed_line",
                "attribution_stage": attribution["stage"],
                "reason": attribution["reason"],
                "evidence": attribution["evidence"],
            })
            for gchar in gchars:
                missed_chars.append({
                    "ground_truth_line_id": gid,
                    "design_char_index": gchar["design_index"],
                    "char": gchar["char"],
                    "center": gchar["center"],
                    "attribution_stage": attribution["stage"],
                })
            continue

        dchars = det_by_line.get(dindex, [])
        matches, used_d, used_g = _greedy_char_match(
            dchars, gchars, max_char_dist)
        for match in matches:
            char_errors.append(match["distance_px"])
        matched_line_pairs.append({"detected_line_index": dindex,
                                   "ground_truth_line_id": gid,
                                   "char_matches": len(matches),
                                   "detected_chars": len(dchars),
                                   "gt_chars": len(gchars)})
        for gi, gchar in enumerate(gchars):
            if gi not in used_g:
                stage = _attribute_missed_char(gchar, dchars, candidate_mask)
                missed_chars.append({
                    "ground_truth_line_id": gid,
                    "design_char_index": gchar["design_index"],
                    "char": gchar["char"],
                    "center": gchar["center"],
                    "attribution_stage": stage,
                })
        for di, dchar in enumerate(dchars):
            if di not in used_d:
                false_chars.append({
                    "detected_line_index": dindex,
                    "char_id": dchar.get("char_id"),
                    "center": dchar["center"],
                    "quad": dchar["quad"],
                    "attribution_stage": "char_segmentation",
                    "reason": "检测字符在真值中无匹配（过切或误切）",
                })

    for dline in det_lines:
        if dline["line_index"] in used_det_lines:
            continue
        attribution = _attribute_false_line(dline, loc_doc, extraction)
        line_attributions.append({
            "detected_line_index": dline["line_index"],
            "detected_line_id": dline["line_id"],
            "status": "false_line",
            "attribution_stage": attribution["stage"],
            "reason": attribution["reason"],
            "evidence": attribution["evidence"],
        })

    metrics = {
        "ground_truth_line_count": len(gt_lines),
        "detected_line_count": len(det_lines),
        "matched_line_count": len(line_matches),
        "line_recall": round(len(line_matches) / max(1, len(gt_lines)), 4),
        "line_precision": round(len(line_matches) / max(1, len(det_lines)), 4),
        "ground_truth_char_count": sum(len(g["chars"]) for g in gt_lines),
        "detected_char_count": len(det_chars_flat),
        "matched_char_count": len(char_errors),
        "char_recall": round(len(char_errors) / max(
            1, sum(len(g["chars"]) for g in gt_lines)), 4),
        "char_mean_error_px": round(float(np.mean(char_errors)), 3)
        if char_errors else None,
        "char_median_error_px": round(float(np.median(char_errors)), 3)
        if char_errors else None,
        "char_p95_error_px": round(float(np.percentile(char_errors, 95)), 3)
        if char_errors else None,
        "char_max_error_px": round(float(np.max(char_errors)), 3)
        if char_errors else None,
    }

    checks = _acceptance_checks(ground_truth, loc_doc, metrics, line_attributions)
    return {
        "schema": "can-label-evaluation/v1",
        "case": ground_truth.get("case"),
        "seed": ground_truth.get("seed"),
        "metrics": metrics,
        "matched_line_pairs": matched_line_pairs,
        "missed_chars": missed_chars,
        "false_chars": false_chars,
        "line_attributions": line_attributions,
        "acceptance_checks": checks,
        "all_checks_passed": all(c["passed"] for c in checks),
    }


def _line_region_mask(shape, gline):
    mask = np.zeros(shape, dtype=bool)
    for gchar in gline["chars"]:
        mask |= quad_mask(shape, gchar["quad"])
    return mask


def _attribute_missed_line(gline, gt, cfg, extraction, candidate_mask,
                           truth_mask, comp_by_id):
    shape = (gt["canvas"][1], gt["canvas"][0])
    region = _line_region_mask(shape, gline)
    recall = None
    if truth_mask is not None and candidate_mask is not None:
        truth_region = truth_mask & region
        denom = int(truth_region.sum())
        if denom > 0:
            recall = float((candidate_mask & truth_region).sum()) / denom
    nearby_text = 0
    if extraction is not None:
        gt_centers = np.array([c["center"] for c in gline["chars"]])
        for comp in extraction.components:
            if comp.classification != "text":
                continue
            if np.min(np.linalg.norm(gt_centers - np.asarray(comp.centroid), axis=1)) <= 22:
                nearby_text += 1
    if recall is not None and recall < float(cfg.get("truth_candidate_recall_min", 0.85)):
        return {"stage": "stroke_extraction",
                "reason": f"真值笔画在候选掩膜中覆盖率仅 {recall:.3f}，"
                          "阈值/网点分类把该行笔画剔除或削弱",
                "evidence": {"candidate_recall_in_line": round(recall, 3)}}
    expected_chars = len(gline["chars"])
    if nearby_text >= max(2, int(0.5 * expected_chars)):
        return {"stage": "line_clustering",
                "reason": f"附近存在 {nearby_text} 个文字候选连通体但未聚成匹配行",
                "evidence": {"nearby_text_components": nearby_text}}
    return {"stage": "stroke_extraction",
            "reason": "行区域内缺少足够文字候选连通体",
            "evidence": {"nearby_text_components": nearby_text,
                         "candidate_recall_in_line":
                         round(recall, 3) if recall is not None else None}}


def _attribute_missed_char(gchar, det_chars, candidate_mask):
    center = np.asarray(gchar["center"])
    if candidate_mask is not None:
        h, w = candidate_mask.shape
        x, y = int(round(center[0])), int(round(center[1]))
        radius = 16
        patch = candidate_mask[max(0, y - radius):y + radius + 1,
                               max(0, x - radius):x + radius + 1]
        if patch.size and patch.mean() < 0.05:
            return "stroke_extraction"
    nearest = min((float(np.linalg.norm(
        np.asarray(d["center"]) - center)) for d in det_chars), default=999)
    if nearest <= 20:
        return "char_segmentation"
    return "char_segmentation"


def _attribute_false_line(dline, loc_doc, extraction):
    if extraction is None:
        return {"stage": "line_clustering", "reason": "无提取产物可归因",
                "evidence": {}}
    zones = loc_doc.get("extraction", {}).get("halftone_zones", [])
    member_ids = set(dline["component_ids"])
    comps = [c for c in extraction.components if c.cid in member_ids]
    in_zone = 0
    for comp in comps:
        cx, cy = comp.centroid
        for x0, y0, x1, y1 in zones:
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                in_zone += 1
                break
    if comps and in_zone / max(1, len(comps)) >= 0.5:
        return {"stage": "stroke_extraction",
                "reason": "误检行由半色调网点区域的残留候选构成",
                "evidence": {"components_in_halftone_zone": in_zone,
                             "member_components": len(comps)}}
    return {"stage": "line_clustering",
            "reason": "候选连通体被错误聚成一行（可能来自装饰/标记/噪点）",
            "evidence": {"member_components": len(comps)}}


def _acceptance_checks(gt, loc, metrics, attributions):
    case = gt.get("case")
    checks = []

    def add(name, passed, detail):
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    add("line_recall_full", metrics["line_recall"] >= 1.0,
        f"line_recall={metrics['line_recall']} "
        f"({metrics['matched_line_count']}/{metrics['ground_truth_line_count']})")
    mean_err = metrics["char_mean_error_px"]
    add("char_localization_error", mean_err is not None and mean_err <= 6.0,
        f"mean_center_error={mean_err}px, p95={metrics['char_p95_error_px']}")
    add("no_missed_chars", metrics["matched_char_count"]
        == metrics["ground_truth_char_count"],
        f"matched={metrics['matched_char_count']}/"
        f"{metrics['ground_truth_char_count']}")
    add("no_unattributed_failures",
        all(a["attribution_stage"] in {"stroke_extraction", "line_clustering",
                                       "char_segmentation"}
            for a in attributions),
        f"attributions={len(attributions)}")

    decisions = loc.get("line_decisions", [])
    decision_types = {d["decision"] for d in decisions}
    if case == "tight_spacing":
        add("tight_lines_not_merged",
            metrics["detected_line_count"] == metrics["ground_truth_line_count"]
            and metrics["line_recall"] == 1.0,
            f"detected_lines={metrics['detected_line_count']} vs "
            f"gt={metrics['ground_truth_line_count']}")
        add("tight_separation_logged",
            "tight_lines_kept_separate" in decision_types,
            f"decision_types={sorted(decision_types)}")
    if case == "curvature_jump":
        add("curvature_jump_not_broken",
            metrics["detected_line_count"] == metrics["ground_truth_line_count"]
            and metrics["line_recall"] == 1.0,
            f"detected_lines={metrics['detected_line_count']} vs "
            f"gt={metrics['ground_truth_line_count']}")
        add("curvature_mutation_kept_logged",
            "curvature_mutation_kept_single_line" in decision_types,
            f"decision_types={sorted(decision_types)}")
    if case == "halftone":
        ht_count = loc.get("extraction", {}).get("halftone_component_count", 0)
        add("halftone_dots_excluded", ht_count >= 400,
            f"halftone_components_excluded={ht_count}")
        add("halftone_no_false_lines", metrics["line_precision"] == 1.0,
            f"line_precision={metrics['line_precision']}")
    if case == "registration":
        add("registration_variant_present",
            bool(gt.get("plate_offsets")),
            f"plate_offsets={gt.get('plate_offsets')}")
    return checks
