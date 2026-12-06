"""End-to-end orchestration and stable JSON output writing."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .config import PipelineConfig
from .dataio import DetectionBatch, load_batch
from .decision import build_recheck_decision
from .reduction import (
    build_error_report,
    build_invalid_segment_report,
    compact_reduce,
    compare_reductions,
    reference_reduce,
)


OUTPUT_FILES = (
    "segment_reductions.json",
    "all_masked_segments.json",
    "empty_segments.json",
    "error_report.json",
    "consistency_report.json",
    "recheck_decision.json",
    "report.json",
)


def write_json(path: str | Path, payload: dict[str, Any]) -> None:
    """Write deterministic JSON atomically."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.tmp")
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        indent=2,
    )
    temporary.write_text(serialized + "\n", encoding="utf-8")
    os.replace(temporary, destination)


def _segment_document(
    batch: DetectionBatch, reductions: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "batch_id": batch.batch_id,
        "input_sha256": batch.source_sha256,
        "segment_count": len(reductions),
        "segments": reductions,
    }


def run_pipeline(config: PipelineConfig) -> dict[str, Any]:
    batch = load_batch(config.input_path)
    reductions = [compact_reduce(segment, config.markers) for segment in batch.segments]
    references = [reference_reduce(segment, config.markers) for segment in batch.segments]
    invalid_report = build_invalid_segment_report(reductions)
    error_report = build_error_report(
        batch, reductions, config.relative_error_threshold
    )
    decision = build_recheck_decision(reductions, config)

    comparisons = [
        compare_reductions(compact, reference, config.consistency_tolerance)
        for compact, reference in zip(reductions, references, strict=True)
    ]
    inconsistent_ids = [
        comparison["segment_id"]
        for comparison in comparisons
        if not comparison["consistent"]
    ]
    consistency_report = {
        "schema_version": "1.0",
        "comparison_tolerance": config.consistency_tolerance,
        "reference_method": "independent elementwise loop with math.fsum",
        "all_segments_consistent": not inconsistent_ids,
        "summary": {
            "compared_segment_count": len(comparisons),
            "consistent_segment_count": len(comparisons) - len(inconsistent_ids),
            "inconsistent_segment_ids": inconsistent_ids,
        },
        "segments": comparisons,
    }

    segment_document = _segment_document(batch, reductions)
    all_masked_document = {
        "schema_version": "1.0",
        "batch_id": batch.batch_id,
        "marker": config.markers.all_masked,
        "count": len(invalid_report["all_masked_segments"]),
        "segments": invalid_report["all_masked_segments"],
    }
    empty_document = {
        "schema_version": "1.0",
        "batch_id": batch.batch_id,
        "marker": config.markers.empty_segment,
        "count": len(invalid_report["empty_segments"]),
        "segments": invalid_report["empty_segments"],
    }

    output_dir = config.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "segment_reductions.json", segment_document)
    write_json(output_dir / "all_masked_segments.json", all_masked_document)
    write_json(output_dir / "empty_segments.json", empty_document)
    write_json(output_dir / "error_report.json", error_report)
    write_json(output_dir / "consistency_report.json", consistency_report)
    write_json(output_dir / "recheck_decision.json", decision)

    report = {
        "schema_version": "1.0",
        "batch": {
            "batch_id": batch.batch_id,
            "seed": batch.seed,
            "input_sha256": batch.source_sha256,
        },
        "configuration": {
            "anomaly_threshold": config.anomaly_threshold,
            "relative_error_threshold": config.relative_error_threshold,
            "consistency_tolerance": config.consistency_tolerance,
            "markers": config.markers.to_dict(),
            "recheck_on_empty_segment": config.recheck_on_empty_segment,
            "recheck_on_all_masked": config.recheck_on_all_masked,
        },
        "segment_reductions": reductions,
        "invalid_segments": invalid_report,
        "error_report": error_report,
        "consistency_report": consistency_report,
        "recheck_decision": decision,
        "acceptance": {
            "all_masked_marker_not_zero": all(
                reduction["marker"] == config.markers.all_masked
                and reduction["mean"] is None
                and reduction["max"] is None
                and reduction["min"] is None
                for reduction in reductions
                if reduction["status"] == "all_masked"
            ),
            "empty_segment_marker_not_zero": all(
                reduction["marker"] == config.markers.empty_segment
                for reduction in reductions
                if reduction["status"] == "empty_segment"
            ),
            "compensated_error_within_threshold": error_report[
                "all_evaluated_segments_within_threshold"
            ],
            "compact_matches_reference": consistency_report["all_segments_consistent"],
            "recheck_reasons_traceable": all(
                item["requires_recheck"] == bool(item["reasons"])
                for item in decision["segment_decisions"]
            ),
        },
    }
    write_json(output_dir / "report.json", report)

    return {
        "batch_id": batch.batch_id,
        "segment_count": len(reductions),
        "all_masked_segment_count": invalid_report["counts"]["all_masked"],
        "empty_segment_count": invalid_report["counts"]["empty_segments"],
        "max_relative_error": error_report["max_relative_error"],
        "all_segments_consistent": consistency_report["all_segments_consistent"],
        "requires_recheck": decision["requires_recheck"],
        "triggering_segment_ids": decision["basis"]["triggering_segment_ids"],
        "output_dir": str(output_dir),
        "output_files": list(OUTPUT_FILES),
    }


__all__ = ["OUTPUT_FILES", "run_pipeline", "write_json"]
