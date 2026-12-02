"""Command-line entry point."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .config import load_config
from .kernel import run_kernel
from .plotting import render_timeline
from .report import prepare_latest_dir, write_csv, write_json
from .scenario import generate_scenario, scenario_packets_csv_rows
from .snapshot import (
    SnapshotStore,
    build_snapshot_payload,
    compare_snapshots,
    comparison_csv_rows,
)
from .validation import validate_kernel


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministic jitter-buffer watermark and catch-up decision kernel "
            "for a remote meeting replay."
        )
    )
    parser.add_argument(
        "--config",
        default="config/default.json",
        help="path to the meeting configuration JSON",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="override the scenario seed from the configuration",
    )
    parser.add_argument(
        "--out",
        default="artifacts",
        help="artifact root; latest outputs go to <out>/latest",
    )
    parser.add_argument(
        "--snapshot-dir",
        default=None,
        help="snapshot directory (default: <out>/snapshots)",
    )
    parser.add_argument(
        "--no-snapshot",
        action="store_true",
        help="do not create a versioned snapshot",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress the final summary print",
    )
    return parser


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value


def execute(args: argparse.Namespace) -> int:
    config_path = Path(args.config)
    config = load_config(config_path, args.seed)
    scenario = generate_scenario(config)
    result = run_kernel(scenario, config)
    validation = validate_kernel(scenario, config, result)

    out_root = Path(args.out)
    latest_dir = prepare_latest_dir(out_root / "latest")
    snapshot_dir = (
        Path(args.snapshot_dir) if args.snapshot_dir else out_root / "snapshots"
    )
    store = SnapshotStore(snapshot_dir)
    previous = None if args.no_snapshot else store.load_previous()
    version = 1 if args.no_snapshot else store.next_version()
    snapshot = build_snapshot_payload(
        version=version,
        engine_version=__version__,
        config=config,
        scenario=scenario,
        result=result,
        validation=validation,
    )
    comparison = compare_snapshots(previous, snapshot)

    write_json(latest_dir / "scenario.json", scenario, pretty=False)
    write_json(
        latest_dir / "scenario_summary.json",
        {
            "seed": scenario["seed"],
            "fingerprint": scenario["fingerprint"],
            "event_signature": scenario["event_signature"],
            "summary": scenario["summary"],
            "network_summary": scenario["network_summary"],
            "event_timeline": scenario["event_timeline"],
        },
    )
    write_csv(latest_dir / "packets.csv", scenario_packets_csv_rows(scenario))
    write_csv(
        latest_dir / "speech_events.csv",
        scenario["event_timeline"]["speech_events"],
    )
    write_csv(
        latest_dir / "double_talk_events.csv",
        scenario["event_timeline"]["double_talk_events"],
    )
    write_json(latest_dir / "config.json", config.to_dict())
    write_csv(latest_dir / "network_stats.csv", result["network_stats"])
    write_csv(latest_dir / "decision_table.csv", result["slot_decisions"])
    write_csv(latest_dir / "rate_curve.csv", result["rate_curve"])
    write_csv(latest_dir / "latency_ledger.csv", result["latency_ledger"])
    write_csv(
        latest_dir / "underruns.csv",
        result["underruns"],
        fieldnames=[
            "id",
            "slot_index",
            "start_ms",
            "end_ms",
            "duration_ms",
            "cause",
            "loss_rate",
            "max_loss_run",
            "rate_at_trigger",
            "water_at_trigger_ms",
            "lower_buffer_ms",
            "double_talk_ids",
            "detail",
        ],
    )
    write_csv(latest_dir / "sync_checks.csv", result["sync_checks"])
    write_csv(
        latest_dir / "sync_warnings.csv",
        result["sync_warnings"],
        fieldnames=[
            "slot_index",
            "start_ms",
            "end_ms",
            "double_talk_id",
            "speakers",
            "rate_num",
            "rate_den",
            "rate",
            "rate_induced_offset_increment_ms",
            "recomputed_av_offset_ms",
            "av_sync_tolerance_ms",
            "aec_delay_ms",
            "aec_required_buffer_ms",
            "selected_lower_buffer_ms",
            "aec_buffer_ok",
            "av_sync_ok",
            "echo_reference_aligned",
            "warning",
            "warning_causes",
        ],
    )
    write_json(latest_dir / "validation.json", validation)
    write_json(latest_dir / "comparison.json", comparison)
    write_csv(
        latest_dir / "comparison.csv",
        comparison_csv_rows(comparison),
        fieldnames=[
            "double_talk_id",
            "event_unchanged",
            "start_ms",
            "end_ms",
            "previous_min_target_ms",
            "current_min_target_ms",
            "min_target_delta_ms",
            "previous_underruns",
            "current_underruns",
            "underrun_delta",
            "previous_delay_ms",
            "current_delay_ms",
            "delay_delta_ms",
            "previous_sync_warnings",
            "current_sync_warnings",
            "sync_warning_delta",
        ],
    )
    write_json(
        latest_dir / "decision_changes.json",
        comparison["changed_water_decisions_with_unchanged_events"],
    )
    write_csv(
        latest_dir / "decision_changes.csv",
        comparison["changed_water_decisions_with_unchanged_events"],
        fieldnames=[
            "slot_index",
            "start_ms",
            "end_ms",
            "event_signature",
            "double_talk_ids",
            "changed_fields",
        ],
    )

    render_timeline(latest_dir / "timeline.png", scenario, config, result)

    snapshot_path: Path | None = None
    if not args.no_snapshot:
        snapshot_path = store.write(snapshot)

    run_summary = {
        "engine_version": __version__,
        "config_path": str(config_path),
        "seed": config.seed,
        "scenario_fingerprint": scenario["fingerprint"],
        "event_signature": scenario["event_signature"],
        "snapshot_version": None if args.no_snapshot else version,
        "snapshot_path": None if snapshot_path is None else str(snapshot_path),
        "validation_ok": validation["ok"],
        "kernel_summary": result["summary"],
        "comparison_summary": comparison["summary"],
        "outputs": sorted(path.name for path in latest_dir.iterdir()),
    }
    write_json(latest_dir / "run_summary.json", _json_safe(run_summary))

    if not args.quiet:
        print(
            json.dumps(
                {
                    "validation_ok": validation["ok"],
                    "scenario_fingerprint": scenario["fingerprint"],
                    "snapshot_version": run_summary["snapshot_version"],
                    "underruns": result["summary"]["underrun_count"],
                    "sync_warnings": result["summary"]["sync_warning_count"],
                    "infeasible_slots": result["summary"]["infeasible_slot_count"],
                    "latest": str(latest_dir),
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
    return 0 if validation["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    return execute(args)


if __name__ == "__main__":
    sys.exit(main())
