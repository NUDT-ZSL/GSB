from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

from .config import GeneratorConfig, PipelineConfig
from .generator import generate_sample
from .storage import BatchExistsError, BatchRepository
from .visualization import export_track_sequence


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _generator_config(args: argparse.Namespace) -> GeneratorConfig:
    return GeneratorConfig(
        seed=args.seed,
        width=args.width,
        height=args.height,
        frames=args.frames,
        bit_depth=args.bit_depth,
    )


def command_generate(args: argparse.Namespace) -> int:
    config = _generator_config(args)
    output = Path(args.output) / args.batch_version
    bundle = generate_sample(config, output)
    print(f"Generated {config.frames} frames at {config.width}x{config.height} "
          f"{config.bit_depth}-bit seed={config.seed}")
    print(f"Sample directory: {bundle.output_dir}")
    print(f"Ground truth: {bundle.output_dir / 'ground_truth.json'}")
    return 0


def command_run_all(args: argparse.Namespace) -> int:
    config = PipelineConfig(
        batch_version=args.batch_version,
        db_path=args.db,
        output_dir=args.output_dir,
        sample_dir=args.sample_dir,
        generator=_generator_config(args),
    )
    from .pipeline import run_pipeline

    try:
        result = run_pipeline(config, write_overlays=not args.no_overlays)
    except BatchExistsError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 3
    report = result.acceptance
    output_dir = Path(args.output_dir) / args.batch_version
    print("Pipeline complete")
    print(f"Batch version: {config.batch_version}")
    print(f"Database: {Path(config.db_path).resolve()}")
    print(f"Reports: {output_dir.resolve()}")
    print(f"Events: {len(result.events)}")
    for event in result.events:
        print(f"  {event.event_code} {event.event_type:18s} frame={event.frame_index:02d} "
              f"track={event.track_id} children={event.child_track_ids}")
    print(f"Consistency issues: {len(result.issues)} "
          f"(critical={sum(i.severity == 'critical' for i in result.issues)}, "
          f"warning={sum(i.severity == 'warning' for i in result.issues)}, "
          f"info={sum(i.severity == 'info' for i in result.issues)})")
    print(f"Acceptance passed: {report['passed']}")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    if not report["passed"]:
        return 2
    return 0


def command_list_batches(args: argparse.Namespace) -> int:
    with BatchRepository(args.db) as repo:
        batches = repo.list_batches()
    _print_json(batches)
    return 0


def command_query_track(args: argparse.Namespace) -> int:
    with BatchRepository(args.db) as repo:
        sequence = repo.query_track_sequence(args.batch_version, args.track_id)
        if args.export_dir:
            batch = repo.get_batch(args.batch_version)
            written = export_track_sequence(
                sequence, Path(batch["sample_dir"]), args.export_dir
            )
            print(f"Exported {len(written)} files to {Path(args.export_dir).resolve()}")
        else:
            preview = {
                "track": sequence["track"],
                "observations": [
                    {
                        key: value
                        for key, value in observation.items()
                        if key not in ("mask_full", "mask_png")
                    }
                    for observation in sequence["observations"]
                ],
            }
            _print_json(preview)
    return 0


def command_query_events(args: argparse.Namespace) -> int:
    with BatchRepository(args.db) as repo:
        events = repo.query_events(args.batch_version, args.event_type)
    _print_json(events)
    return 0


def command_checklist(args: argparse.Namespace) -> int:
    with BatchRepository(args.db) as repo:
        issues = repo.query_checklist(args.batch_version)
    _print_json(issues)
    return 0


def command_verify_determinism(args: argparse.Namespace) -> int:
    config = _generator_config(args)
    with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
        bundle_a = generate_sample(config, Path(first) / "batch")
        bundle_b = generate_sample(config, Path(second) / "batch")
        arrays_equal = (
            len(bundle_a.bright_frames) == len(bundle_b.bright_frames)
            and all(
                np.array_equal(left, right)
                for left, right in zip(bundle_a.bright_frames, bundle_b.bright_frames)
            )
            and all(
                np.array_equal(left, right)
                for left, right in zip(bundle_a.fluor_frames, bundle_b.fluor_frames)
            )
            and np.array_equal(bundle_a.truth_masks, bundle_b.truth_masks)
        )
        manifest_equal = (
            (Path(first) / "batch" / "ground_truth.json").read_bytes()
            == (Path(second) / "batch" / "ground_truth.json").read_bytes()
        )
    print(json.dumps({"pixel_reproducible": arrays_equal, "manifest_reproducible": manifest_equal}, indent=2))
    return 0 if arrays_equal and manifest_equal else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cellflow",
        description="Deterministic microscopy generation, segmentation, tracking and audit pipeline.",
    )
    parser.add_argument("--db", default="data/cell_tracking.sqlite3", help="SQLite database path")
    subparsers = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--seed", type=int, default=20261207)
    common.add_argument("--width", type=int, default=400)
    common.add_argument("--height", type=int, default=260)
    common.add_argument("--frames", type=int, default=24)
    common.add_argument("--bit-depth", type=int, choices=(8, 16), default=8)

    generate_parser = subparsers.add_parser("generate", parents=[common], help="Generate a synthetic sample")
    generate_parser.add_argument("--output", default="data/samples")
    generate_parser.add_argument("--batch-version", default="deterministic-sample")
    generate_parser.set_defaults(func=command_generate)

    run_parser = subparsers.add_parser("run-all", parents=[common], help="Run full pipeline and write SQLite")
    run_parser.add_argument("--batch-version", default="demo-v1")
    run_parser.add_argument("--output-dir", default="outputs/runs")
    run_parser.add_argument("--sample-dir", default="data/samples")
    run_parser.add_argument("--no-overlays", action="store_true")
    run_parser.set_defaults(func=command_run_all)

    batches_parser = subparsers.add_parser("list-batches", help="List immutable batch versions")
    batches_parser.set_defaults(func=command_list_batches)

    track_parser = subparsers.add_parser("query-track", help="Query one track across frames")
    track_parser.add_argument("--batch-version", required=True)
    track_parser.add_argument("--track-id", required=True)
    track_parser.add_argument("--export-dir", default=None)
    track_parser.set_defaults(func=command_query_track)

    events_parser = subparsers.add_parser("query-events", help="Query events for a batch")
    events_parser.add_argument("--batch-version", required=True)
    events_parser.add_argument("--event-type", default=None)
    events_parser.set_defaults(func=command_query_events)

    checklist_parser = subparsers.add_parser("checklist", help="Print consistency checklist")
    checklist_parser.add_argument("--batch-version", required=True)
    checklist_parser.set_defaults(func=command_checklist)

    verify_parser = subparsers.add_parser(
        "verify-determinism", parents=[common], help="Generate twice and compare pixels"
    )
    verify_parser.set_defaults(func=command_verify_determinism)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
