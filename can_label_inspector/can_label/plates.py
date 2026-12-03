"""Color-separation analysis: registration offsets and missing ink."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .imaging import quad_mask, read_gray
from .report import make_anomaly


def resolve_plate_paths(plates_config, config_path):
    base = Path(config_path).resolve().parent
    resolved = {}
    for name, rel in plates_config.get("plates", {}).items():
        path = Path(rel)
        resolved[name] = path if path.is_absolute() else base / path
    return resolved


def load_plate_arrays(plates_config, config_path):
    paths = resolve_plate_paths(plates_config, config_path)
    arrays = {}
    for name, path in paths.items():
        if not path.is_file():
            from .errors import InputNotFoundError

            raise InputNotFoundError(f"色版文件不存在: {path}")
        arrays[name] = read_gray(path)
    return arrays, paths


def _direction(dx, dy):
    ax, ay = abs(dx), abs(dy)
    if max(ax, ay) < 0.5:
        return "none"
    if ax >= ay * 1.6:
        return "right" if dx > 0 else "left"
    if ay >= ax * 1.6:
        return "down" if dy > 0 else "up"
    if dx > 0 and dy < 0:
        return "right_up"
    if dx > 0 and dy > 0:
        return "right_down"
    if dx < 0 and dy < 0:
        return "left_up"
    return "left_down"


def measure_registration(plate_arrays, plates_config, cfg):
    """Locate each registration mark in every plate and measure displacement."""
    marks = plates_config.get("registration_marks", [])
    search_half = int(cfg.get("registration_search_half", 26))
    ink_thr = int(cfg.get("plate_ink_threshold", 160))
    result = {"marks": [], "plates": {}}
    plate_displacement = {}
    for plate_name, array in plate_arrays.items():
        h, w = array.shape
        mark_records = []
        dxs, dys = [], []
        for mark in marks:
            mx, my = float(mark["x"]), float(mark["y"])
            half = int(mark.get("search", search_half))
            x0, x1 = max(0, int(mx - half)), min(w, int(mx + half + 1))
            y0, y1 = max(0, int(my - half)), min(h, int(my + half + 1))
            crop = array[y0:y1, x0:x1]
            dark = crop < ink_thr
            if not dark.any():
                mark_records.append({
                    "mark_id": mark.get("id"), "nominal": [mx, my],
                    "measured": None, "dx_px": None, "dy_px": None,
                    "magnitude_px": None, "direction": "not_found",
                })
                continue
            ys, xs = np.nonzero(dark)
            measured_x = float(xs.mean() + x0)
            measured_y = float(ys.mean() + y0)
            dx = measured_x - mx
            dy = measured_y - my
            magnitude = float(np.hypot(dx, dy))
            dxs.append(dx)
            dys.append(dy)
            mark_records.append({
                "mark_id": mark.get("id"),
                "nominal": [round(mx, 3), round(my, 3)],
                "measured": [round(measured_x, 3), round(measured_y, 3)],
                "dx_px": round(dx, 3), "dy_px": round(dy, 3),
                "magnitude_px": round(magnitude, 3),
                "direction": _direction(dx, dy),
            })
        if dxs:
            plate_displacement[plate_name] = (
                float(np.median(dxs)), float(np.median(dys)))
        result["plates"][plate_name] = {"marks": mark_records}
        result["marks"].extend(mark_records)

    reference = plates_config.get("reference_plate")
    ref_disp = plate_displacement.get(reference, (0.0, 0.0)) if reference else (0.0, 0.0)
    offset_tol = float(cfg.get("registration_offset_tol_px", 2.0))
    plate_summary = []
    for plate_name, (dx, dy) in plate_displacement.items():
        rel_dx = dx - ref_disp[0]
        rel_dy = dy - ref_disp[1]
        rel_mag = float(np.hypot(rel_dx, rel_dy))
        abs_mag = float(np.hypot(dx, dy))
        flagged = rel_mag >= offset_tol or (
            reference is None and abs_mag >= offset_tol)
        summary = {
            "plate": plate_name,
            "absolute_dx_px": round(dx, 3),
            "absolute_dy_px": round(dy, 3),
            "absolute_magnitude_px": round(abs_mag, 3),
            "relative_dx_px": round(rel_dx, 3),
            "relative_dy_px": round(rel_dy, 3),
            "relative_magnitude_px": round(rel_mag, 3),
            "direction": _direction(rel_dx, rel_dy),
            "flagged": bool(flagged),
            "reference_plate": reference,
        }
        plate_summary.append(summary)
    result["plate_summary"] = plate_summary
    result["offset_tolerance_px"] = offset_tol
    return result


def quad_plate_coverage(plate_array, quad):
    mask = quad_mask(plate_array.shape, quad)
    if not mask.any():
        return 0.0
    coverage = (255.0 - plate_array.astype(np.float64)) / 255.0
    return float(coverage[mask].mean())


def quad_plate_ink_mass(plate_array, quad):
    """Integrated antialiased ink coverage inside the quad."""
    mask = quad_mask(plate_array.shape, quad)
    if not mask.any():
        return 0.0
    coverage = (255.0 - plate_array.astype(np.float64)) / 255.0
    return float(coverage[mask].sum())


def detect_missing_ink(lines, predictions, plate_arrays, registration, cfg):
    """Requirement 5: per-channel coverage below same-line peers."""
    pred_by_id = {p["line_id"]: p for p in predictions}
    ratio_tol = float(cfg.get("missing_ink_ratio", 0.62))
    abs_norm_drop = float(cfg.get("missing_ink_abs_drop", 0.12))
    anomalies = []
    for line in lines:
        if not line.design_line_id:
            continue
        pred = pred_by_id.get(line.design_line_id)
        if pred is None or not pred.get("plate"):
            continue
        plate_name = pred["plate"]
        plate_array = plate_arrays.get(plate_name)
        if plate_array is None:
            continue
        masses = []
        mean_coverages = []
        for char in line.chars:
            masses.append(quad_plate_ink_mass(plate_array, char["quad"]))
            mean_coverages.append(quad_plate_coverage(plate_array, char["quad"]))
        if not masses:
            continue
        design_pos_by_det = {}
        for entry in line.alignment:
            if entry["detected_index_in_line"] is not None and \
                    entry["design_char_index"] is not None:
                design_pos_by_det[entry["detected_index_in_line"]] = \
                    entry["design_char_index"]

        normalized = []
        for char, mass in zip(line.chars, masses):
            design_pos = design_pos_by_det.get(char["index_in_line"])
            expected = 0.0
            if design_pos is not None:
                expected = float(
                    pred["chars"][design_pos].get("expected_ink_area_px2", 0.0))
            if expected > 1.0:
                normalized.append(mass / expected)
            else:
                quad_area = max(1.0, float(np.count_nonzero(
                    quad_mask(plate_array.shape, char["quad"]))))
                normalized.append(mass / quad_area)
        peer_median_norm = float(np.median(normalized))
        peer_median_cov = float(np.median(mean_coverages))

        for char, mass, coverage, norm_ratio in zip(
                line.chars, masses, mean_coverages, normalized):
            design_pos = design_pos_by_det.get(char["index_in_line"])
            char_label = pred["chars"][design_pos]["char"] \
                if design_pos is not None else None
            if design_pos is not None and \
                    pred["chars"][design_pos].get("expected_ink_area_px2", 0) > 1:
                is_deficit = (
                    norm_ratio <= ratio_tol * peer_median_norm
                    and (peer_median_norm - norm_ratio) >= abs_norm_drop)
            else:
                cov_ratio = coverage / max(peer_median_cov, 1e-6)
                is_deficit = cov_ratio <= ratio_tol and \
                    (peer_median_cov - coverage) >= 0.06
            if not is_deficit:
                continue
            anomalies.append(make_anomaly(
                "missing_ink", char, severity="high",
                plate=plate_name,
                design_line_id=line.design_line_id,
                design_char_index=design_pos,
                char=char_label,
                measurements={"plate_coverage_mean": round(coverage, 4),
                              "peer_median_coverage": round(peer_median_cov, 4),
                              "ink_mass_px2": round(mass, 2),
                              "normalized_ink_ratio": round(norm_ratio, 3),
                              "peer_median_normalized": round(peer_median_norm, 3)},
                deviation={"normalized_drop": round(peer_median_norm - norm_ratio, 3),
                           "ratio_threshold": ratio_tol},
                evidence={"rule": "plate ink mass normalized by design stroke "
                                  "geometry is below same-line peers"}))
    return anomalies


def registration_anomalies(lines, predictions, registration, cfg):
    """Attach registration offset findings to the affected line's chars."""
    pred_by_id = {p["line_id"]: p for p in predictions}
    anomalies = []
    for summary in registration.get("plate_summary", []):
        if not summary["flagged"]:
            continue
        plate_name = summary["plate"]
        affected_line = next(
            (line for line in lines
             if line.design_line_id and pred_by_id.get(line.design_line_id, {})
             .get("plate") == plate_name and line.chars),
            None,
        )
        if affected_line is None:
            continue
        first_char = affected_line.chars[0]
        last_char = affected_line.chars[-1]
        region_quad = [
            first_char["quad"][0],
            last_char["quad"][1],
            last_char["quad"][2],
            first_char["quad"][3],
        ]
        affected_indices = [c["char_index"] for c in affected_line.chars]
        anomalies.append(make_anomaly(
            "registration_offset", first_char,
            region_quad=region_quad,
            severity="high" if summary["relative_magnitude_px"] > 4 else "medium",
            plate=plate_name,
            design_line_id=affected_line.design_line_id,
            design_char_index=first_char.get("index_in_line"),
            char=None,
            measurements={
                "offset_dx_px": summary["relative_dx_px"],
                "offset_dy_px": summary["relative_dy_px"],
                "offset_magnitude_px": summary["relative_magnitude_px"],
                "absolute_dx_px": summary["absolute_dx_px"],
                "absolute_dy_px": summary["absolute_dy_px"],
                "direction": summary["direction"],
                "reference_plate": summary["reference_plate"],
            },
            deviation={"offset_magnitude_px": summary["relative_magnitude_px"],
                       "tolerance_px": registration.get("offset_tolerance_px", 2.0)},
            evidence={"source": "registration mark centroid displacement per plate",
                      "mark_details": [m for m in registration["marks"]
                                       if m.get("mark_id")]},
            extra={"affected_char_indices": affected_indices,
                   "affected_line_char_count": len(affected_indices)},
        ))
    return anomalies
