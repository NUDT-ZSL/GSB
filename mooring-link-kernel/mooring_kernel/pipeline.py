"""End-to-end offline processing pipeline."""

from __future__ import annotations
from pathlib import Path
from typing import Any

from .alignment import align_probes, cycles_by_link
from .attribution import aggregate_degradation_intervals
from .database import write_database
from .maintenance import build_maintenance_decisions
from .report_markdown import write_handoff_markdown
from .reportio import read_jsonl, write_json
from .segments import build_all_segments
from .validation import validate_series_records, validate_probe_records
from .windows import build_windows


def _public_validation(validation: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in validation.items() if key != "valid_records"}


def run_pipeline(
    config: dict[str, Any],
    input_dir: str | Path,
    output_dir: str | Path,
    db_filename: str | None = None,
) -> dict[str, Any]:
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    probe_records, probe_parse_errors = read_jsonl(input_path / "probes.jsonl")
    tide_records, tide_parse_errors = read_jsonl(input_path / "tide.jsonl")
    event_records, event_parse_errors = read_jsonl(input_path / "rope_events.jsonl")

    probe_validation = validate_probe_records(probe_records, probe_parse_errors)
    tide_validation = validate_series_records(
        tide_records, kind="tide", parse_errors=tide_parse_errors
    )
    event_validation = validate_series_records(
        event_records,
        kind="rope_events",
        allowed_event_types=("release", "tighten"),
        parse_errors=event_parse_errors,
    )

    alignment = align_probes(probe_validation["valid_records"])
    all_rejections = (
        list(probe_validation["rejections"])
        + list(alignment["unpaired_rejections"])
        + list(tide_validation["rejections"])
        + list(event_validation["rejections"])
    )

    validation_report = {
        "summary": {
            "probe_received_total": probe_validation["received_total"],
            "probe_structurally_valid_total": probe_validation["structurally_valid_total"],
            "probe_structural_rejected_total": len(probe_validation["rejections"]),
            "unpaired_cycle_rejected_total": len(alignment["unpaired_rejections"]),
            "all_rejected_total": len(all_rejections),
            "tide_received_total": tide_validation["received_total"],
            "tide_valid_total": tide_validation["valid_total"],
            "rope_event_received_total": event_validation["received_total"],
            "rope_event_valid_total": event_validation["valid_total"],
        },
        "received_distribution": probe_validation["received_distribution"],
        "accepted_distribution": probe_validation["accepted_distribution"],
        "probe_validation": _public_validation(probe_validation),
        "tide_validation": _public_validation(tide_validation),
        "rope_event_validation": _public_validation(event_validation),
        "alignment_rejections": alignment["unpaired_rejections"],
        "rejections": all_rejections,
    }
    write_json(output_path / "validation_report.json", validation_report)
    write_json(output_path / "alignment_report.json", alignment)

    link_cycles = cycles_by_link(alignment)
    segments_by_link = build_all_segments(
        link_cycles, tide_validation, event_validation, config
    )
    write_json(output_path / "segments.json", {"segments_by_link": segments_by_link})

    windows = build_windows(link_cycles, segments_by_link, config)
    write_json(output_path / "windows.json", {"window_count": len(windows), "windows": windows})

    intervals = aggregate_degradation_intervals(windows, alignment, config)
    write_json(
        output_path / "degradation_intervals.json",
        {"interval_count": len(intervals), "intervals": intervals},
    )

    maintenance = build_maintenance_decisions(intervals, windows, config)
    write_json(output_path / "maintenance_decisions.json", maintenance)

    db_name = db_filename or config.get("database", {}).get(
        "filename", "mooring_link_kernel.sqlite3"
    )
    db_path = output_path / db_name

    result = {
        "config": config,
        "input_dir": str(input_path.resolve()),
        "output_dir": str(output_path.resolve()),
        "validation": validation_report,
        "alignment": alignment,
        "segments": segments_by_link,
        "windows": windows,
        "intervals": intervals,
        "maintenance": maintenance,
    }
    write_database(db_path, result)

    degraded_windows = [window for window in windows if window["grade"] != "normal"]
    summary = {
        "seed": config.get("seed"),
        "input_dir": str(input_path.resolve()),
        "output_dir": str(output_path.resolve()),
        "database": str(db_path.resolve()),
        "counts": {
            "probe_received": probe_validation["received_total"],
            "probe_accepted_structural": probe_validation["structurally_valid_total"],
            "rejections": len(all_rejections),
            "cycles": alignment["stats"]["cycle_total"],
            "paired_cycles": alignment["stats"]["paired_cycles"],
            "unpaired_cycles": alignment["stats"]["unpaired_cycles"],
            "replaced_samples": alignment["stats"]["replaced_sample_count"],
            "segments": sum(len(items) for items in segments_by_link.values()),
            "windows": len(windows),
            "degraded_windows": len(degraded_windows),
            "intervals": len(intervals),
            "maintenance_actions": len(maintenance["actions"]),
        },
        "interval_attribution": [
            {
                "interval_id": interval["interval_id"],
                "link_id": interval["link_id"],
                "attribution_type": interval["attribution_type"],
                "start_cycle_id": interval["start_cycle_id"],
                "end_cycle_id": interval["end_cycle_id"],
                "confidence": interval["confidence"],
            }
            for interval in intervals
        ],
        "maintenance_ranking": [
            {
                "rank": action["rank"],
                "action_id": action["action_id"],
                "link_id": action["link_id"],
                "priority": action["priority"],
                "priority_score": action["priority_score"],
            }
            for action in maintenance["actions"]
        ],
    }
    write_json(output_path / "run_summary.json", summary)
    result["summary"] = summary
    write_handoff_markdown(output_path / "handoff_report.md", result)
    return result
