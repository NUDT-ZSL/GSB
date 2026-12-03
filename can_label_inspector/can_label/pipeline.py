"""End-to-end inspection pipeline and file output."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from .chars import segment_all
from .defects import detect_broken_strokes
from .design import build_design_anomalies, match_lines, predict_design
from .evaluate import evaluate_case
from .extract import build_exclude_mask, extract_candidates, save_binary_mask
from .jsonio import load_json, write_json
from .lines import cluster_and_resolve
from .plates import (detect_missing_ink, load_plate_arrays,
                     measure_registration, registration_anomalies)
from .report import build_anomaly_document, build_localization_document

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INSPECT_CONFIG = PACKAGE_ROOT / "configs" / "inspect.json"


def load_inspect_config(config_path=None):
    cfg = {}
    if DEFAULT_INSPECT_CONFIG.is_file():
        cfg = load_json(DEFAULT_INSPECT_CONFIG)
    if config_path:
        user_cfg = load_json(config_path)
        if isinstance(user_cfg, dict):
            cfg.update(user_cfg)
    return cfg


def run_inspection(image_path, design_path, plates_config_path,
                   config_path=None, ground_truth_path=None, out_dir=None):
    cfg = load_inspect_config(config_path)
    image_path = str(image_path)
    design_path = str(design_path)
    plates_config_path = str(plates_config_path)

    image = Image.open(image_path).convert("RGB")
    gray = np.asarray(image.convert("L"), dtype=np.uint8)
    design = load_json(design_path)
    plates_config = load_json(plates_config_path)

    mark_regions = plates_config.get("registration_marks", [])
    exclude_mask = build_exclude_mask(gray.shape, mark_regions)

    extraction = extract_candidates(gray, cfg, exclude_mask=exclude_mask)
    lines, decisions, line_meta = cluster_and_resolve(extraction, cfg)
    segment_all(lines, extraction.text_label, cfg)

    predictions = predict_design(design)
    match_lines(lines, predictions, cfg)

    design_anomalies = build_design_anomalies(lines, predictions, cfg)

    plate_arrays, plate_paths = load_plate_arrays(plates_config, plates_config_path)
    registration = measure_registration(plate_arrays, plates_config, cfg)
    missing_anomalies = detect_missing_ink(
        lines, predictions, plate_arrays, registration, cfg)
    broken_anomalies = detect_broken_strokes(
        lines, extraction, extraction.by_id(), cfg, predictions)
    registration_anomalies_list = registration_anomalies(
        lines, predictions, registration, cfg)

    anomalies = (design_anomalies + broken_anomalies
                 + missing_anomalies + registration_anomalies_list)
    # A broken stroke already explains a distorted box; avoid duplicate
    # width/height candidates on the same source character.
    broken_source_indices = {
        anomaly["source_char_index"]
        for anomaly in broken_anomalies
    }
    anomalies = [
        anomaly for anomaly in anomalies
        if not (anomaly["type"] in ("width_anomaly", "height_anomaly")
                and anomaly["source_char_index"] in broken_source_indices)
    ]

    run_meta = {
        "tool": "can-label-inspector",
        "schema": "can-label/v1",
        "image": image_path,
        "design": design_path,
        "plates_config": plates_config_path,
        "inspect_config": str(config_path) if config_path else str(DEFAULT_INSPECT_CONFIG),
        "threshold_used": int(extraction.threshold),
    }
    canvas_wh = (int(gray.shape[1]), int(gray.shape[0]))
    loc_doc = build_localization_document(
        run_meta, canvas_wh, extraction, lines, decisions, line_meta, cfg)
    ano_doc = build_anomaly_document(anomalies, run_meta=run_meta)

    report = None
    if ground_truth_path:
        ground_truth = load_json(ground_truth_path)
        report = evaluate_case(
            ground_truth, loc_doc, cfg, extraction=extraction,
            gt_path=str(ground_truth_path))

    written = {}
    if out_dir is not None:
        out_path = Path(out_dir)
        out_path.mkdir(parents=True, exist_ok=True)
        written["char_localization"] = write_json(
            out_path / "char_localization.json", loc_doc)
        written["print_anomalies"] = write_json(
            out_path / "print_anomalies.json", ano_doc)
        written["candidate_mask"] = save_binary_mask(
            out_path / "candidate_mask.png", extraction.candidate_mask)
        if ground_truth_path and report is not None:
            written["evaluation_report"] = write_json(
                out_path / "evaluation_report.json", report)

    return {
        "loc": loc_doc,
        "anomalies": ano_doc,
        "report": report,
        "extraction": extraction,
        "registration": registration,
        "config": cfg,
        "written": {k: str(v) for k, v in written.items()},
    }
