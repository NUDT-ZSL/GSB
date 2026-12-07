"""End-to-end deterministic annotation audit pipeline."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .clustering import cluster_unmatched_boxes
from .config import AnalysisConfig
from .io import dataset_digest, load_dataset
from .matching import analyze_photo_matching
from .metrics import aggregate_batch_metrics, build_consistency_metrics
from .models import Dataset, PairMatch
from .ranking import build_photo_rankings
from .reliability import build_annotator_summary


SNAPSHOT_FORMAT_VERSION = "1.0"
SNAPSHOT_FIELDS = (
    "snapshot_format_version",
    "run_key",
    "batch_id",
    "input_digest",
    "config_hash",
    "config",
    "class_catalog",
    "declared_annotators",
    "summary",
    "parse_summary",
    "parse_anomalies",
    "photo_baselines",
    "matches",
    "unmatched_boxes",
    "photo_metrics",
    "photo_class_metrics",
    "batch_metric",
    "class_metrics",
    "category_confusions",
    "category_confusion_summary",
    "clusters",
    "photo_rankings",
    "difficult_photos",
    "annotator_summary",
)


def _pair_sort_key(pair: PairMatch) -> tuple[str, str]:
    return (pair.photo_id, pair.peer_annotator)


def _run_key(dataset: Dataset, input_digest: str, config: AnalysisConfig) -> str:
    payload = (
        f"{SNAPSHOT_FORMAT_VERSION}|{dataset.batch_id}|"
        f"{input_digest}|{config.config_hash()}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def analyze_dataset(dataset: Dataset, config: AnalysisConfig) -> dict[str, Any]:
    """Run all analysis stages and return a canonical, JSON-safe snapshot."""

    config.validate()
    input_digest = dataset_digest(dataset)
    run_key = _run_key(dataset, input_digest, config)
    photo_results: list[dict[str, Any]] = []
    match_rows: list[dict[str, Any]] = []
    unmatched_nodes: list[dict[str, Any]] = []
    unmatched_rows: list[dict[str, Any]] = []
    all_confusions: list[dict[str, Any]] = []
    photo_metric_rows: list[dict[str, Any]] = []
    all_photo_class_rows: list[dict[str, Any]] = []
    single_annotator_photo_ids: list[str] = []

    for photo_id in dataset.loaded_photo_ids:
        photo = dataset.photos[photo_id]
        boxes = dataset.boxes_by_photo.get(photo_id, [])
        annotator_ids = sorted(
            set(dataset.valid_annotators_by_photo.get(photo_id, []))
            | {box.annotator_id for box in boxes}
        )
        groups: dict[str, list[Any]] = {}
        for box in boxes:
            groups.setdefault(box.annotator_id, []).append(box)
        for annotator_id in annotator_ids:
            groups.setdefault(annotator_id, [])
        for annotator_id in groups:
            groups[annotator_id].sort(key=lambda box: (box.label, box.box_id))
        baseline, pair_results = analyze_photo_matching(dataset, photo, config)
        pair_results.sort(key=_pair_sort_key)
        if len(annotator_ids) == 1:
            single_annotator_photo_ids.append(photo_id)

        photo_results.append(
            {
                "photo_id": photo_id,
                "annotator_ids": annotator_ids,
                "annotator_box_counts": {
                    annotator_id: len(groups[annotator_id])
                    for annotator_id in annotator_ids
                },
                "baseline_annotator": baseline,
                "peer_annotator_count": len(pair_results),
                "single_annotator_branch": len(annotator_ids) == 1,
                "_groups": groups,
                "_pair_results": pair_results,
            }
        )

        for pair in pair_results:
            for match in pair.matches:
                match_rows.append(
                    {
                        "pair_id": match.pair_id,
                        "photo_id": match.photo_id,
                        "baseline_annotator": match.baseline_annotator,
                        "peer_annotator": match.peer_annotator,
                        "baseline_box_id": match.baseline_box.box_id,
                        "peer_box_id": match.peer_box.box_id,
                        "baseline_label": match.baseline_box.label,
                        "peer_label": match.peer_box.label,
                        "label": match.label,
                        "iou": round(match.iou, 9),
                    }
                )
            for side, unmatched_boxes in (
                ("baseline", pair.baseline_unmatched),
                ("peer", pair.peer_unmatched),
            ):
                for box in unmatched_boxes:
                    node = {
                        "photo_id": box.photo_id,
                        "baseline_annotator": pair.baseline_annotator,
                        "peer_annotator": pair.peer_annotator,
                        "side": side,
                        "box": box.as_dict(),
                        "_box": box,
                    }
                    unmatched_nodes.append(node)
                    unmatched_rows.append(
                        {
                            "photo_id": box.photo_id,
                            "baseline_annotator": pair.baseline_annotator,
                            "peer_annotator": pair.peer_annotator,
                            "side": side,
                            "box_id": box.box_id,
                            "annotator_id": box.annotator_id,
                            "label": box.label,
                            "x1": box.x1,
                            "y1": box.y1,
                            "x2": box.x2,
                            "y2": box.y2,
                            "reason": (
                                "no_same_class_box_above_iou_threshold"
                                if side == "baseline"
                                else "no_baseline_same_class_box_above_iou_threshold"
                            ),
                        }
                    )
            all_confusions.extend(pair.confusion_candidates)

        metric_bundle = build_consistency_metrics(
            dataset, photo, baseline, pair_results, config.denominator_mode
        )
        photo_metric_rows.append(metric_bundle["photo_metric"])
        all_photo_class_rows.extend(metric_bundle["photo_class_metrics"])
        photo_results[-1]["metric"] = metric_bundle["photo_metric"]

    match_rows.sort(
        key=lambda item: (
            item["photo_id"],
            item["baseline_annotator"],
            item["peer_annotator"],
            item["baseline_box_id"],
            item["peer_box_id"],
        )
    )
    unmatched_rows.sort(
        key=lambda item: (
            item["photo_id"],
            item["baseline_annotator"],
            item["peer_annotator"],
            item["side"],
            item["box_id"],
        )
    )
    all_confusions.sort(
        key=lambda item: (
            item["photo_id"],
            item["baseline_annotator"],
            item["peer_annotator"],
            item["baseline_box_id"],
            item["peer_box_id"],
        )
    )
    photo_metric_rows.sort(key=lambda item: item["photo_id"])
    all_photo_class_rows.sort(
        key=lambda item: (item["photo_id"], item["class_label"], item["peer_annotator"])
    )

    batch_metric_bundle = aggregate_batch_metrics(
        dataset,
        photo_metric_rows,
        all_photo_class_rows,
        all_confusions,
        match_rows,
    )
    clusters = cluster_unmatched_boxes(
        dataset, unmatched_nodes, all_confusions, config
    )
    ranking_bundle = build_photo_rankings(
        dataset, photo_metric_rows, all_confusions, clusters, config
    )
    annotator_summary = build_annotator_summary(
        dataset, photo_results, clusters, config
    )

    unique_unmatched_box_ids = {
        item["_box"].box_id for item in unmatched_nodes
    }
    public_photo_results = [
        {key: value for key, value in result.items() if not key.startswith("_")}
        for result in photo_results
    ]
    unannotated_metadata_photo_ids = sorted(
        set(dataset.photos) - set(dataset.loaded_photo_ids)
    )
    systematic_clusters = [
        cluster
        for cluster in clusters
        if cluster["attribution"] == "systematic_caliber_disagreement"
    ]
    random_clusters = [
        cluster
        for cluster in clusters
        if cluster["attribution"] == "random_typo"
    ]
    action_counts = {
        action: sum(
            1 for row in ranking_bundle["photo_rankings"] if row["suggested_action"] == action
        )
        for action in ("expert_arbitration", "supplemental_labeling", "accept")
    }
    parse_summary = {
        "metadata_photo_count": len(dataset.photos),
        "loaded_photo_count": len(dataset.loaded_photo_ids),
        "unannotated_metadata_photo_count": len(unannotated_metadata_photo_ids),
        "unannotated_metadata_photo_ids": unannotated_metadata_photo_ids,
        "declared_annotator_count": len(dataset.declared_annotators),
        "loaded_annotator_count": len(dataset.loaded_annotators),
        "valid_box_count": len(dataset.boxes),
        "rejected_record_count": len(dataset.anomalies),
        "rejection_reason_counts": _count_by(dataset.anomalies, "code"),
    }
    summary = {
        "batch_id": dataset.batch_id,
        "photo_count": len(dataset.loaded_photo_ids),
        "annotator_count": len(dataset.loaded_annotators),
        "box_count": len(dataset.boxes),
        "comparison_pair_count": sum(
            result["peer_annotator_count"] for result in public_photo_results
        ),
        "matched_pair_count": len(match_rows),
        "unmatched_box_occurrence_count": len(unmatched_rows),
        "unique_unmatched_box_count": len(unique_unmatched_box_ids),
        "category_confusion_pair_count": len(all_confusions),
        "cluster_count": len(clusters),
        "systematic_cluster_count": len(systematic_clusters),
        "random_typo_cluster_count": len(random_clusters),
        "single_annotator_photo_count": len(single_annotator_photo_ids),
        "single_annotator_photo_ids": single_annotator_photo_ids,
        "action_counts": action_counts,
        "denominator_mode": config.denominator_mode,
        "parse_anomaly_count": len(dataset.anomalies),
    }

    return {
        "snapshot_format_version": SNAPSHOT_FORMAT_VERSION,
        "run_key": run_key,
        "batch_id": dataset.batch_id,
        "input_digest": input_digest,
        "config_hash": config.config_hash(),
        "config": config.canonical_dict(),
        "class_catalog": list(dataset.classes),
        "declared_annotators": list(dataset.declared_annotators),
        "summary": summary,
        "parse_summary": parse_summary,
        "parse_anomalies": dataset.anomalies,
        "photo_baselines": public_photo_results,
        "matches": match_rows,
        "unmatched_boxes": unmatched_rows,
        "photo_metrics": photo_metric_rows,
        "photo_class_metrics": all_photo_class_rows,
        "batch_metric": batch_metric_bundle["batch_metric"],
        "class_metrics": batch_metric_bundle["batch_class_metrics"],
        "category_confusions": all_confusions,
        "category_confusion_summary": batch_metric_bundle["confusion_summary"],
        "clusters": clusters,
        "photo_rankings": ranking_bundle["photo_rankings"],
        "difficult_photos": ranking_bundle["difficult_photos"],
        "annotator_summary": annotator_summary,
    }


def _count_by(rows: list[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        value = str(row.get(key))
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))


def build_report(
    input_dir: str | Path,
    config: AnalysisConfig | None = None,
    truth_path: str | Path | None = None,
) -> dict[str, Any]:
    """Load a dataset and produce the public report payload."""

    active_config = config or AnalysisConfig()
    dataset = load_dataset(input_dir)
    snapshot = analyze_dataset(dataset, active_config)
    report = {
        "run_key": snapshot["run_key"],
        "input_digest": snapshot["input_digest"],
        "config_hash": snapshot["config_hash"],
        **snapshot,
    }
    if truth_path is not None:
        from .truth import verify_truth

        report["truth_verification"] = verify_truth(dataset, snapshot, truth_path)
    return report


def snapshot_from_report(report: dict[str, Any]) -> dict[str, Any]:
    """Strip non-analysis metadata before persistence or rerun comparison."""

    missing = [field for field in SNAPSHOT_FIELDS if field not in report]
    if missing:
        raise ValueError(f"report is missing snapshot fields: {missing}")
    return {field: report[field] for field in SNAPSHOT_FIELDS}
