"""醒发判级工作台主流程编排。"""

import os

import numpy as np

from . import config as cfg
from .attribution import attribute_disagreements_with_reference
from .clustering import evaluate_consistency
from .fusion import fuse_channels
from .generator import generate_dataset
from .grading import build_stage_templates, grade_batches
from .io_utils import ensure_dir, write_bundle, write_json
from .reference import cross_check
from .texture_features import extract_texture_channel
from .thermal_features import align_timestamps, extract_thermal_channel


def run_pipeline(seed=cfg.DEFAULT_SEED, n_per_stage=6,
                 n_contradiction=4, n_missing=2, n_misaligned=2,
                 image_size=cfg.DEFAULT_IMAGE_SIZE,
                 minutes=cfg.DEFAULT_MINUTES,
                 timestamp_tol=cfg.DEFAULT_TIMESTAMP_TOL,
                 consistency_threshold=cfg.DEFAULT_CONSISTENCY_THRESHOLD,
                 out_dir=None):
    """生成样本并执行完整判级流程，返回全部中间结果与报告。"""
    if out_dir is not None:
        ensure_dir(out_dir)

    batches, manifest = generate_dataset(
        seed=seed,
        n_per_stage=n_per_stage,
        n_contradiction=n_contradiction,
        n_missing=n_missing,
        n_misaligned=n_misaligned,
        image_size=image_size,
        minutes=minutes,
        out_dir=out_dir,
    )

    channel_records = []
    alignment_records = []
    for batch in batches:
        arrays = batch["arrays"]
        meta = batch["meta"]
        texture_result = extract_texture_channel(
            arrays["texture_frames"] if meta["texture_present"] else None
        )
        thermal_result = extract_thermal_channel(
            arrays["thermal_frames"] if meta["thermal_present"] else None,
            arrays["ts_thermal"] if meta["thermal_present"] else None,
        )
        alignment = align_timestamps(
            arrays["ts_texture"] if meta["texture_present"] else None,
            arrays["ts_thermal"] if meta["thermal_present"] else None,
            timestamp_tol,
        )
        channel_records.append({
            "batch_id": meta["batch_id"],
            "texture": texture_result,
            "thermal": thermal_result,
        })
        alignment_records.append(alignment)

    fusion = fuse_channels(channel_records, alignment_records)
    stage_names = [batch["meta"]["true_stage"] for batch in batches]
    eligible_mask = np.array([
        entry["texture_present"]
        and entry["thermal_present"]
        and entry["alignable"]
        and not batches[index]["meta"]["contradiction"]
        for index, entry in enumerate(fusion["ledger"])
    ])
    reference_rows = [
        index for index, eligible in enumerate(eligible_mask) if eligible
    ]
    reference_stages = [
        cfg.STAGE_INDEX[stage_names[index]] for index in reference_rows
    ]
    consistency = evaluate_consistency(
        fusion,
        seed=seed,
        threshold=consistency_threshold,
        stage_reference=(reference_rows, reference_stages),
    )
    templates = build_stage_templates(
        fusion["fused"], stage_names, eligible_mask
    )
    texture_summaries = [
        record["texture"]["summary"] for record in channel_records
    ]
    grading_results, distances, outlier_scores = grade_batches(
        fusion["fused"], templates, consistency["scores"],
        consistency["disagreement"], texture_summaries, fusion["ledger"],
    )
    review_entries = attribute_disagreements_with_reference(
        fusion, grading_results, templates, consistency,
        fusion["ledger"], channel_records,
        reference_rows, reference_stages,
    )

    main_result_for_reference = {
        "template_distances": distances,
        "consistency_scores": consistency["scores"],
        "disagreement": consistency["disagreement"],
        "assignment_table": consistency["assignment_table"],
        "review_entries": review_entries,
        "batch_ids": [batch["meta"]["batch_id"] for batch in batches],
    }
    reference_report = cross_check(
        fusion, stage_names, eligible_mask,
        main_result_for_reference,
    )

    report = _build_report(
        batches, manifest, channel_records, alignment_records,
        fusion, consistency, templates, grading_results,
        distances, outlier_scores, review_entries, reference_report,
    )

    if out_dir is not None:
        _persist(
            out_dir, batches, fusion, consistency, templates,
            distances, outlier_scores, report,
        )
    return report


def _build_report(batches, manifest, channel_records, alignment_records,
                  fusion, consistency, templates, grading_results,
                  distances, outlier_scores, review_entries,
                  reference_report):
    batch_ids = [batch["meta"]["batch_id"] for batch in batches]
    grading_by_id = {
        result["batch_id"]: result for result in grading_results
    }

    batch_reports = []
    for index, batch in enumerate(batches):
        meta = batch["meta"]
        result = grading_by_id[meta["batch_id"]]
        channels = channel_records[index]
        batch_reports.append({
            "batch_id": meta["batch_id"],
            "true_stage": meta["true_stage"],
            "true_surface": meta["true_surface"],
            "predicted_stage": result["predicted_stage"],
            "surface_state": result["surface_state"],
            "confidence": result["confidence"],
            "consistency_score": float(consistency["scores"][index]),
            "is_disagreement": bool(consistency["disagreement"][index]),
            "alignable": fusion["ledger"][index]["alignable"],
            "align_reason": fusion["ledger"][index]["align_reason"],
            "texture_channel_missing": channels["texture"]["channel_missing"],
            "thermal_channel_missing": channels["thermal"]["channel_missing"],
            "fusion_weights": {
                "texture": fusion["ledger"][index]["texture_weight"],
                "thermal": fusion["ledger"][index]["thermal_weight"],
            },
            "reliabilities": {
                "texture": fusion["ledger"][index]["texture_reliability"],
                "thermal": fusion["ledger"][index]["thermal_reliability"],
            },
            "evidence": result["evidence"],
            "contradiction": meta["contradiction"],
            "expected_conflict_view": meta["expected_conflict_view"],
        })

    confusion = {}
    for stage in cfg.STAGES:
        confusion[stage] = {other: 0 for other in cfg.STAGES}
    for batch_report, batch in zip(batch_reports, batches):
        confusion[batch_report["true_stage"]][batch_report["predicted_stage"]] += 1

    return {
        "batch_ids": batch_ids,
        "manifest": manifest,
        "batch_reports": batch_reports,
        "fusion_ledger": fusion["ledger"],
        "channel_summaries": [
            {
                "batch_id": record["batch_id"],
                "texture": (
                    None if record["texture"]["summary"] is None
                    else {
                        key: value
                        for key, value in record["texture"]["summary"].items()
                        if not isinstance(value, np.ndarray)
                    }
                ),
                "thermal": (
                    None if record["thermal"]["summary"] is None
                    else {
                        key: value
                        for key, value in record["thermal"]["summary"].items()
                        if not isinstance(value, np.ndarray)
                    }
                ),
                "alignment": alignment_records[index],
            }
            for index, record in enumerate(channel_records)
        ],
        "consistency": {
            "scores": consistency["scores"],
            "threshold": consistency["threshold"],
            "disagreement_ids": [
                batch_ids[index]
                for index, flag in enumerate(consistency["disagreement"])
                if flag
            ],
            "assignment_table": consistency["assignment_table"],
            "baseline_labels": consistency["baseline_labels"],
        },
        "grading": grading_results,
        "review_list": review_entries,
        "confusion_matrix": confusion,
        "reference_cross_check": reference_report,
    }


def _persist(out_dir, batches, fusion, consistency, templates,
             distances, outlier_scores, report):
    artifact_dir = ensure_dir(os.path.join(out_dir, "artifacts"))
    write_bundle(os.path.join(artifact_dir, "fusion.npk"), {
        "fused": fusion["fused"],
        "raw_matrix": fusion["raw_matrix"],
        "standardized": fusion["standardized"],
        "stage_templates": templates,
        "template_distances": distances,
        "local_outlier_scores": outlier_scores,
        "consistency_scores": consistency["scores"],
        "assignment_table": consistency["assignment_table"],
    }, {"note": "统一表示、模板、距离与一致性中间量"})
    write_json(os.path.join(artifact_dir, "report.json"), report)
