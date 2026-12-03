"""Structured anomaly document construction with mandatory source char index."""
from __future__ import annotations

from collections import Counter


def make_anomaly(anomaly_type, source_char, region_quad=None, region_bbox=None,
                 severity="medium", measurements=None, deviation=None,
                 evidence=None, plate=None, design_line_id=None,
                 design_char_index=None, char=None, extra=None):
    """Create one anomaly record.

    ``source_char`` is the detected character dict; every anomaly carries the
    global ``source_char_index`` so reviewers can jump back to the localization
    file.  Line-level anomalies pass the line's first character.
    """
    if source_char is None:
        raise ValueError("anomaly requires a source character")
    quad = region_quad if region_quad is not None else source_char.get("quad")
    if region_bbox is None and quad is not None:
        xs = [p[0] for p in quad]
        ys = [p[1] for p in quad]
        region_bbox = [round(min(xs), 3), round(min(ys), 3),
                       round(max(xs), 3), round(max(ys), 3)]
    record = {
        "type": anomaly_type,
        "severity": severity,
        "source_char_index": int(source_char["char_index"]),
        "source_char_id": source_char.get("char_id"),
        "source_line_index": int(source_char["line_index"]),
        "source_line_id": source_char.get("line_id"),
        "char_index_in_line": int(source_char["index_in_line"]),
        "detected_char": char if char is not None else source_char.get("char"),
        "design_line_id": design_line_id,
        "design_char_index": design_char_index,
        "plate": plate,
        "region": {
            "bbox": [round(float(v), 3) for v in region_bbox] if region_bbox else None,
            "quad": [[round(float(x), 3), round(float(y), 3)] for x, y in quad]
                    if quad is not None else None,
        },
        "measurements": measurements or {},
        "deviation": deviation or {},
        "evidence": evidence or {},
    }
    if extra:
        for key, value in extra.items():
            if key not in record:
                record[key] = value
    return record


def build_anomaly_document(anomalies, run_meta=None):
    ordered = sorted(anomalies, key=lambda a: (a["source_char_index"], a["type"]))
    counters = Counter(a["type"] for a in ordered)
    records = []
    for index, anomaly in enumerate(ordered, start=1):
        anomaly["anomaly_id"] = f"ANO-{index:04d}"
        records.append(anomaly)
    return {
        "schema": "can-label-print-anomalies/v1",
        "run": run_meta or {},
        "summary": {
            "total_anomalies": len(records),
            "by_type": dict(sorted(counters.items())),
        },
        "anomalies": records,
    }


def build_localization_document(run_meta, canvas, extraction_result, lines,
                                decisions, line_meta, config):
    components = [comp.to_dict() for comp in extraction_result.components]
    line_records = []
    character_records = []
    for line in lines:
        line_record = {
            "line_index": line.line_index,
            "line_id": line.line_id,
            "matched_design_line_id": line.design_line_id,
            "baseline": {
                "model": "quadratic_y_equals_a_x2_plus_b_x_plus_c",
                "coeffs": [round(float(v), 6) for v in line.fit["coeffs"]],
                "x_range": [round(float(v), 3) for v in line.fit["x_range"]],
                "control_points": [[round(float(x), 3), round(float(y), 3)]
                                    for x, y in line.fit["control_points"]],
                "arc_length_px": round(line.fit["curve"].length, 3),
                "residual_rms_px": round(line.fit["residual_rms"], 3),
                "residual_max_px": round(line.fit["residual_max"], 3),
            },
            "region_bbox": [round(float(v), 3) for v in line.bbox],
            "component_ids": list(line.member_ids),
            "component_count": len(line.member_ids),
            "char_count": len(line.chars),
            "char_indices": [char["char_index"] for char in line.chars],
            "design_alignment": line.alignment,
        }
        line_records.append(line_record)
        for char in line.chars:
            character_records.append(char)
    return {
        "schema": "can-label-char-localization/v1",
        "run": run_meta,
        "canvas": {"width": int(canvas[0]), "height": int(canvas[1])},
        "extraction": {
            "threshold": int(extraction_result.threshold),
            "raw_component_count": extraction_result.raw_component_count,
            "text_component_count": sum(
                1 for c in extraction_result.components if c.classification == "text"),
            "noise_removed_count": extraction_result.noise_removed_count,
            "halftone_component_count": extraction_result.halftone_component_count,
            "excluded_mark_pixels": extraction_result.excluded_mark_pixels,
            "halftone_zones": extraction_result.halftone_zones,
            "line_fit_meta": line_meta,
            "config": config,
        },
        "line_decisions": decisions,
        "lines": line_records,
        "characters": character_records,
        "components": components,
    }
