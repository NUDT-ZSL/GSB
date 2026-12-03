"""Read design curves/font metrics and compare detected characters to design."""
from __future__ import annotations

import numpy as np

from .geometry import Curve
from .report import make_anomaly
from .typography import layout_chars, nominal_char_quad, nominal_center_distance


def curve_from_path(path_doc):
    kind = path_doc.get("type", "quadratic")
    if kind == "multi_quadratic":
        segments = [np.asarray(seg, dtype=float).reshape(3, 2)
                    for seg in path_doc["segments"]]
    else:
        segments = [np.asarray([path_doc["p0"], path_doc["p1"], path_doc["p2"]],
                               dtype=float).reshape(3, 2)]
    return Curve(segments)


def predict_design(design):
    """Build nominal per-character geometry for every design line."""
    font = design.get("font", {})
    adv_table = font.get("advance_table", {})
    ink_bounds = font.get("ink_bounds", {})
    stroke_units = float(font.get("stroke_units", 11))
    stroke_lengths = font.get("stroke_length_units", {})
    glyph_boxes = font.get("glyph_box_units", {})
    default_size = float(font.get("size", 48))
    default_track = float(font.get("tracking_units", 8))
    predictions = []
    for line_doc in design.get("lines", []):
        curve = curve_from_path(line_doc["path"])
        font_size = float(line_doc.get("font_size", default_size))
        tracking = float(line_doc.get("tracking_units", default_track))
        start_arc = float(line_doc.get("start_arc", 0.0))
        placed, _ = layout_chars(curve, line_doc["text"], font_size, tracking,
                                 adv_table, start_arc=start_arc)
        chars = []
        for pos, item in enumerate(placed):
            quad = nominal_char_quad(curve, item, ink_bounds, font_size)
            bounds = ink_bounds.get(item["char"]) or [10, 10, 90, 82]
            scale = font_size / 100.0
            box = glyph_boxes.get(item["char"])
            if box:
                ink_w = (float(box[2]) - float(box[0])) * scale
                ink_h = (float(box[3]) - float(box[1])) * scale
            else:
                ink_w = (float(bounds[2]) - float(bounds[0])) * scale
                ink_h = (float(bounds[3]) - float(bounds[1])) * scale
            stroke_len_units = float(stroke_lengths.get(item["char"], 0.0))
            expected_ink_area = stroke_len_units * stroke_units * scale ** 2
            spacing_next = None
            if pos + 1 < len(placed):
                spacing_next = nominal_center_distance(item, placed[pos + 1])
            chars.append({
                "design_index": item["design_index"],
                "char": item["char"],
                "center": [float(quad.mean(axis=0)[0]), float(quad.mean(axis=0)[1])],
                "quad": [[float(v[0]), float(v[1])] for v in quad],
                "width_px": float(ink_w),
                "height_px": float(ink_h),
                "expected_ink_area_px2": float(expected_ink_area),
                "s_center": item["s_center"],
                "spacing_to_next_px": spacing_next,
            })
        predictions.append({
            "line_id": line_doc["line_id"],
            "text": line_doc["text"],
            "plate": line_doc.get("plate"),
            "font_size": font_size,
            "curve": curve,
            "chars": chars,
        })
    return predictions


def align_sequences(det_chars, design_chars, gap_penalty=12.0):
    """Monotone Needleman-Wunsch alignment by center distance.

    Returns ``pairs`` list of ``(det_pos or None, design_pos or None)`` and the
    mean matched distance.
    """
    n, m = len(det_chars), len(design_chars)
    cost = np.full((n + 1, m + 1), np.inf)
    back = np.zeros((n + 1, m + 1), dtype=np.int8)
    cost[0, 0] = 0.0
    for i in range(1, n + 1):
        cost[i, 0] = i * gap_penalty
        back[i, 0] = 1
    for j in range(1, m + 1):
        cost[0, j] = j * gap_penalty
        back[0, j] = 2
    for i in range(1, n + 1):
        dc = np.asarray(det_chars[i - 1]["center"], dtype=float)
        for j in range(1, m + 1):
            gc = np.asarray(design_chars[j - 1]["center"], dtype=float)
            match_cost = float(np.linalg.norm(dc - gc))
            options = [
                (cost[i - 1, j - 1] + match_cost, 0),
                (cost[i - 1, j] + gap_penalty, 1),
                (cost[i, j - 1] + gap_penalty, 2),
            ]
            best_cost, direction = min(options, key=lambda t: t[0])
            cost[i, j] = best_cost
            back[i, j] = direction
    pairs = []
    i, j = n, m
    while i > 0 or j > 0:
        direction = back[i, j]
        if direction == 0:
            pairs.append((i - 1, j - 1))
            i -= 1
            j -= 1
        elif direction == 1:
            pairs.append((i - 1, None))
            i -= 1
        else:
            pairs.append((None, j - 1))
            j -= 1
    pairs.reverse()
    matched = [p for p in pairs if p[0] is not None and p[1] is not None]
    mean_dist = float(np.mean([
        np.linalg.norm(np.asarray(det_chars[p[0]]["center"])
                       - np.asarray(design_chars[p[1]]["center"]))
        for p in matched
    ])) if matched else float("inf")
    return pairs, mean_dist


def match_lines(lines, predictions, cfg):
    """Greedy 1:1 line matching with sequence alignment scoring."""
    max_dist = float(cfg.get("line_match_max_dist", 26.0))
    candidates = []
    alignments = {}
    for line in lines:
        det_chars = line.chars
        for pred in predictions:
            if not det_chars or not pred["chars"]:
                continue
            pairs, mean_dist = align_sequences(det_chars, pred["chars"])
            count_penalty = 0.0
            if len(det_chars) != len(pred["chars"]):
                count_penalty = 4.0 * abs(len(det_chars) - len(pred["chars"]))
            score = mean_dist + count_penalty
            candidates.append((score, line.line_index, pred["line_id"], pairs))
            alignments[(line.line_index, pred["line_id"])] = pairs
    candidates.sort(key=lambda t: t[0])
    used_lines = set()
    used_design = set()
    matches = {}
    for score, line_index, design_id, pairs in candidates:
        if line_index in used_lines or design_id in used_design:
            continue
        if score > max_dist:
            continue
        used_lines.add(line_index)
        used_design.add(design_id)
        matches[line_index] = (design_id, pairs, score)
    for line in lines:
        if line.line_index in matches:
            design_id, pairs, score = matches[line.line_index]
            line.design_line_id = design_id
            mapping = []
            for det_pos, design_pos in pairs:
                if det_pos is not None and design_pos is not None:
                    design_pred = next(p for p in predictions
                                        if p["line_id"] == design_id)
                    det_center = np.asarray(line.chars[det_pos]["center"])
                    design_center = np.asarray(
                        design_pred["chars"][design_pos]["center"])
                    align_dist = round(float(np.linalg.norm(det_center - design_center)), 3)
                    mapping.append({
                        "detected_index_in_line": det_pos,
                        "design_char_index": design_pos,
                        "alignment_distance_px": align_dist,
                    })
                elif det_pos is not None:
                    mapping.append({"detected_index_in_line": det_pos,
                                    "design_char_index": None})
                else:
                    mapping.append({"detected_index_in_line": None,
                                    "design_char_index": design_pos})
            line.alignment = mapping
    return matches


def build_design_anomalies(lines, predictions, cfg):
    """Requirement 4: width/height and adjacent-spacing deviations."""
    pred_by_id = {p["line_id"]: p for p in predictions}
    anomalies = []
    width_tol = float(cfg.get("width_tol_ratio", 0.18))
    height_tol = float(cfg.get("height_tol_ratio", 0.18))
    spacing_tol_px = float(cfg.get("spacing_tol_px", 8.0))
    spacing_tol_ratio = float(cfg.get("spacing_tol_ratio", 0.25))

    for line in lines:
        if not line.design_line_id:
            continue
        pred = pred_by_id[line.design_line_id]
        det_chars = line.chars
        map_det_to_design = {}
        for entry in line.alignment:
            if entry["detected_index_in_line"] is not None and \
                    entry["design_char_index"] is not None:
                map_det_to_design[entry["detected_index_in_line"]] = \
                    entry["design_char_index"]

        for det_pos, det_char in enumerate(det_chars):
            design_pos = map_det_to_design.get(det_pos)
            if design_pos is None:
                continue
            dchar = pred["chars"][design_pos]
            char_label = dchar["char"]
            w_exp, h_exp = dchar["width_px"], dchar["height_px"]
            w_meas, h_meas = det_char["width_px"], det_char["height_px"]
            w_ratio = (w_meas - w_exp) / max(w_exp, 1e-6)
            h_ratio = (h_meas - h_exp) / max(h_exp, 1e-6)
            common = dict(design_line_id=line.design_line_id,
                          design_char_index=design_pos, char=char_label,
                          plate=pred.get("plate"))
            if abs(w_ratio) > width_tol:
                anomalies.append(make_anomaly(
                    "width_anomaly", det_char,
                    severity="high" if abs(w_ratio) > 0.28 else "medium",
                    measurements={"measured_width_px": round(w_meas, 3),
                                  "design_width_px": round(w_exp, 3),
                                  "width_ratio": round(w_ratio, 4)},
                    deviation={"delta_width_px": round(w_meas - w_exp, 3),
                               "tolerance_ratio": width_tol},
                    evidence={"comparison": "detected quad width vs design ink "
                                            "bounds * font_size/100"},
                    **common))
            if abs(h_ratio) > height_tol:
                anomalies.append(make_anomaly(
                    "height_anomaly", det_char,
                    severity="high" if abs(h_ratio) > 0.28 else "medium",
                    measurements={"measured_height_px": round(h_meas, 3),
                                  "design_height_px": round(h_exp, 3),
                                  "height_ratio": round(h_ratio, 4)},
                    deviation={"delta_height_px": round(h_meas - h_exp, 3),
                               "tolerance_ratio": height_tol},
                    evidence={"comparison": "detected quad height vs design ink "
                                            "bounds * font_size/100"},
                    **common))

        for det_pos in range(len(det_chars) - 1):
            j0 = map_det_to_design.get(det_pos)
            j1 = map_det_to_design.get(det_pos + 1)
            if j0 is None or j1 is None or j1 != j0 + 1:
                continue
            # Center-to-center chord is robust to the local baseline model;
            # arc-normalized valley cutting already handled gap localization.
            measured_gap = float(np.linalg.norm(
                np.asarray(det_chars[det_pos + 1]["center"])
                - np.asarray(det_chars[det_pos]["center"])))
            expected_gap = pred["chars"][j0]["spacing_to_next_px"]
            if expected_gap is None:
                continue
            delta = measured_gap - expected_gap
            threshold = max(spacing_tol_px, spacing_tol_ratio * expected_gap)
            if abs(delta) > threshold:
                target_char = det_chars[det_pos + 1]
                anomalies.append(make_anomaly(
                    "spacing_jump", target_char,
                    severity="high" if abs(delta) > 2 * spacing_tol_px else "medium",
                    measurements={"measured_center_spacing_px": round(measured_gap, 3),
                                  "design_center_spacing_px": round(expected_gap, 3),
                                  "gap_ratio": round(measured_gap / max(expected_gap, 1e-6), 4)},
                    deviation={"delta_spacing_px": round(delta, 3),
                               "threshold_px": round(threshold, 3),
                               "design_char_index": j1},
                    evidence={"arc_length_normalized": True,
                              "between_detected_indices": [det_pos, det_pos + 1],
                              "between_design_indices": [j0, j1]},
                    design_line_id=line.design_line_id,
                    design_char_index=j1,
                    char=pred["chars"][j1]["char"],
                    plate=pred.get("plate")))
    return anomalies
