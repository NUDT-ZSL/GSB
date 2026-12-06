from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .acceptance import evaluate_acceptance
from .checks import checklist_summary, run_consistency_checks
from .config import PipelineConfig
from .events import infer_events
from .generator import generate_sample
from .models import PipelineResult
from .reconciliation import reconcile_division_splits
from .segmentation import segment_all_frames
from .storage import BatchRepository
from .summaries import build_all_summaries, reconcile_summary_counts
from .tracking import track_frames
from .visualization import write_frame_overlays


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def _write_track_summary_csv(path: Path, summaries: list[dict[str, Any]]) -> None:
    fields = [
        "track_id",
        "class_label",
        "origin",
        "parent_track_id",
        "first_frame",
        "last_frame",
        "survived_frames",
        "observed_frame_count",
        "missing_frame_count",
        "division_count",
        "occlusion_count",
        "total_path_length",
        "mean_displacement",
        "event_codes",
        "event_type_counts",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for summary in summaries:
            writer.writerow(
                {
                    **{field: summary.get(field) for field in fields if field not in {
                        "event_codes", "event_type_counts"
                    }},
                    "event_codes": "|".join(summary.get("event_codes", [])),
                    "event_type_counts": json.dumps(
                        summary.get("event_counts", {}), ensure_ascii=False
                    ),
                }
            )


def _write_events_csv(path: Path, events: list[Any]) -> None:
    fields = [
        "event_code",
        "event_type",
        "frame_index",
        "transition_frame",
        "track_id",
        "parent_track_id",
        "child_track_ids",
        "key_frames",
        "confidence",
        "evidence_json",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for event in events:
            payload = event.to_dict()
            writer.writerow(
                {
                    **{key: payload.get(key) for key in fields if key not in {
                        "child_track_ids", "key_frames", "evidence_json"
                    }},
                    "child_track_ids": "|".join(payload["child_track_ids"]),
                    "key_frames": "|".join(map(str, payload["key_frames"])),
                    "evidence_json": json.dumps(payload["evidence"], ensure_ascii=False),
                }
            )


def _write_checklist_csv(path: Path, issues: list[Any]) -> None:
    fields = [
        "check_code",
        "severity",
        "frame_index",
        "track_id",
        "instance_index",
        "message",
        "suggested_action",
        "details_json",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for issue in issues:
            payload = issue.to_dict()
            writer.writerow(
                {
                    **{key: payload.get(key) for key in fields if key != "details_json"},
                    "details_json": json.dumps(payload["details"], ensure_ascii=False),
                }
            )


def run_pipeline(config: PipelineConfig, write_overlays: bool = True) -> PipelineResult:
    started_at = datetime.now(timezone.utc).isoformat()
    batch_output_dir = Path(config.output_dir) / config.batch_version
    batch_output_dir.mkdir(parents=True, exist_ok=True)
    sample_dir = Path(config.sample_dir) / config.batch_version

    sample = generate_sample(config.generator, sample_dir)
    instances_by_frame = segment_all_frames(
        sample.bright_frames, sample.fluor_frames, config.segmentation
    )
    tracks, assignments = track_frames(instances_by_frame, config.tracking)
    division_reconciliations = reconcile_division_splits(
        tracks, assignments, instances_by_frame, config.tracking
    )
    events = infer_events(
        tracks,
        instances_by_frame,
        config.tracking,
        config.generator.width,
        config.generator.height,
    )
    issues = run_consistency_checks(
        tracks,
        assignments,
        instances_by_frame,
        events,
        config.tracking,
        config.generator.width,
        config.generator.height,
    )
    summary_counts = checklist_summary(issues)
    summaries = build_all_summaries(tracks, events, config.generator.frames)
    reconciliation = reconcile_summary_counts(summaries, events)
    acceptance = evaluate_acceptance(
        {"track_ids": sample.track_ids, "events": sample.events},
        sample.truth_masks,
        tracks,
        events,
    )

    ground_truth = {
        "track_ids": sample.track_ids,
        "events": sample.events,
        "cell_records": sample.cell_records,
        "output_dir": str(sample.output_dir),
    }
    result = PipelineResult(
        config=config,
        bright_frames=sample.bright_frames,
        fluor_frames=sample.fluor_frames,
        instances_by_frame=instances_by_frame,
        tracks=tracks,
        events=events,
        issues=issues,
        ground_truth=ground_truth,
        acceptance=acceptance,
    )

    instance_payload = []
    track_lookup = {
        (frame, observation.instance.index): track_id
        for track_id, track in tracks.items()
        for frame, observation in track.observations.items()
    }
    for frame in sorted(instances_by_frame):
        for instance in instances_by_frame[frame]:
            payload = instance.to_feature_dict()
            payload["assigned_track_id"] = track_lookup.get((frame, instance.index))
            instance_payload.append(payload)

    _write_json(batch_output_dir / "pipeline_config.json", config.to_dict())
    _write_json(batch_output_dir / "instances.json", instance_payload)
    _write_json(batch_output_dir / "track_summaries.json", summaries)
    _write_track_summary_csv(batch_output_dir / "track_summaries.csv", summaries)
    _write_json(batch_output_dir / "events.json", [event.to_dict() for event in events])
    _write_events_csv(batch_output_dir / "events.csv", events)
    _write_json(batch_output_dir / "division_reconciliations.json", division_reconciliations)
    _write_json(
        batch_output_dir / "consistency_checklist.json",
        {
            "summary": summary_counts,
            "reconciliation": reconciliation,
            "division_reconciliations": division_reconciliations,
            "issues": [issue.to_dict() for issue in issues],
        },
    )
    _write_json(batch_output_dir / "acceptance_report.json", acceptance)
    _write_json(batch_output_dir / "run_metadata.json", {"started_at_utc": started_at})
    _write_checklist_csv(batch_output_dir / "consistency_checklist.csv", result.issues)

    if write_overlays:
        write_frame_overlays(result, batch_output_dir)

    with BatchRepository(config.db_path) as repository:
        repository.save_pipeline(
            result,
            summaries,
            summary_counts,
            sample_dir,
            started_at,
        )
        latest_report = repository.get_acceptance_report(config.batch_version)
        if latest_report is not None:
            result.acceptance = latest_report
    return result
