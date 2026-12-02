"""Command-line entry points for the puppet synchronization component."""

from __future__ import annotations

import argparse
import json
import sys
import unittest
from pathlib import Path

from .acceptance import run_acceptance
from .generator import apply_beat_revision, apply_camera_revision, generate_sample_project
from .incremental import run_incremental, write_consistency_report
from .pipeline import load_truth_frames, process_directory, run_pipeline, write_reports
from .mapping import prepare_track
from .schema import load_project_bundle


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description="Deterministic puppet theater multi-camera 25 fps mapping and MC interpolation toolkit.",
    )
    subparsers = parser.add_subparsers(dest="command")

    all_parser = subparsers.add_parser("all", help="Generate sample project and run full acceptance workflow")
    all_parser.add_argument("--workdir", default="runtime", help="Working directory for generated data and reports")

    generate_parser = subparsers.add_parser("generate", help="Generate deterministic sample project and truth files")
    generate_parser.add_argument("--output", default="generated/project", help="Project output directory")

    process_parser = subparsers.add_parser("process", help="Load a project and write complete mapping/QC reports")
    process_parser.add_argument("--project", required=True, help="Project directory containing project.json")
    process_parser.add_argument("--output", required=True, help="Report output directory")

    revise_parser = subparsers.add_parser("revise-beat", help="Copy project and apply a deterministic beat revision")
    revise_parser.add_argument("--project", required=True)
    revise_parser.add_argument("--beat", default="B06")
    revise_parser.add_argument("--time", type=float, default=5.42)

    revise_camera_parser = subparsers.add_parser("revise-camera", help="Copy project and revise camera fps/start timestamp")
    revise_camera_parser.add_argument("--project", required=True)
    revise_camera_parser.add_argument("--camera", required=True)
    revise_camera_parser.add_argument("--field", choices=["fps", "start_timestamp_s"], required=True)
    revise_camera_parser.add_argument("--value", type=float, required=True)

    incremental_parser = subparsers.add_parser("incremental", help="Recompute only closure affected by a revision")
    incremental_parser.add_argument("--project", required=True, help="Revised project directory")
    incremental_parser.add_argument("--baseline", required=True, help="Original report directory with pipeline_report.json")
    incremental_parser.add_argument("--output", required=True, help="Incremental report directory")
    incremental_parser.add_argument("--revision", help="Optional revision JSON; defaults to project/revision.json")
    incremental_parser.add_argument("--compare-full", help="Optional full revised report directory for comparison")

    test_parser = subparsers.add_parser("test", help="Run repository unit/acceptance tests")
    test_parser.add_argument("--pattern", default="test_*.py")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command or "all"

    if command == "all":
        summary = run_acceptance(getattr(args, "workdir", "runtime"))
        _print_json(summary)
        if not summary["passed"]:
            print("ACCEPTANCE_FAILED", file=sys.stderr)
            return 1
        print("ACCEPTANCE_PASSED")
        return 0

    if command == "generate":
        path = generate_sample_project(args.output)
        print(f"Generated deterministic project: {path}")
        return 0

    if command == "process":
        result = process_directory(args.project, args.output)
        print(
            f"Processed {len(result.shot_table)} shots, {len(result.track_results)} camera tracks, "
            f"{len(result.assets)} inserted frames -> {Path(args.output).resolve()}"
        )
        if result.project.issues:
            print(f"Schema issues: {len(result.project.issues)}", file=sys.stderr)
            for issue in result.project.issues:
                print(f"  {issue.code} {issue.entity} {issue.field_path}: {issue.message}", file=sys.stderr)
        return 0

    if command == "revise-beat":
        path = apply_beat_revision(args.project, args.beat, args.time)
        print(f"Revised project: {path}")
        return 0

    if command == "revise-camera":
        path = apply_camera_revision(args.project, args.camera, args.field, args.value)
        print(f"Revised camera project: {path}")
        return 0

    if command == "incremental":
        project, clips = load_project_bundle(args.project)
        tracks = {camera_id: prepare_track(clip) for camera_id, clip in clips.items()}
        truth = load_truth_frames(project)
        revision = None
        if args.revision:
            revision = json.loads(Path(args.revision).read_text(encoding="utf-8"))
        result, meta = run_incremental(project, tracks, truth, args.baseline, revision)
        write_reports(result, args.output)
        print(f"Incremental reports written: {Path(args.output).resolve()}")
        print(json.dumps({
            "affected_shot_ids": meta["affected_shot_ids"],
            "recomputed_track_keys": meta["recomputed_track_keys"],
            "reused_baseline_track_keys": meta["reused_baseline_track_keys"],
        }, ensure_ascii=False, indent=2))
        if args.compare_full:
            full_result = process_directory(args.project, args.compare_full)
            from .incremental import compare_pipeline_results

            comparison = compare_pipeline_results(full_result, result, meta)
            consistency_path = Path(args.output) / "incremental_consistency.json"
            write_consistency_report(consistency_path, comparison)
            print(f"Comparison: {comparison['conclusion']} -> {consistency_path}")
            return 0 if comparison["conclusion"] == "CONSISTENT" else 1
        return 0

    if command == "test":
        root = Path(__file__).resolve().parent.parent
        loader = unittest.TestLoader()
        suite = loader.discover(str(root / "tests"), pattern=args.pattern)
        runner = unittest.TextTestRunner(verbosity=2)
        result = runner.run(suite)
        return 0 if result.wasSuccessful() else 1

    parser.error(f"unknown command: {command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
