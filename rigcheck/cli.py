"""Command line entry point for rigcheck.

Examples
--------
``python -m rigcheck generate --out samples``
``python -m rigcheck validate --data samples``
``python -m rigcheck run --data samples --out output/full``
``python -m rigcheck make-correction --data samples --segment seg_marker_bad``
``python -m rigcheck recompute-segment --data samples --out output/full \
    --segment seg_marker_bad --markers samples/markers/corrected/seg_marker_bad.csv``
``python -m rigcheck verify --report output/acceptance_report.json``
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Sequence

from . import DEFAULT_SEED, __version__
from .errors import RigCheckError
from .generator import generate_dataset, write_corrected_markers
from .ingest import load_dataset
from .pipeline import recompute_segment, run_full, write_input_manifest
from .store import write_json


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rigcheck",
        description="Marker IK + skinning defect diagnosis for retargeted character clips.",
    )
    parser.add_argument("--version", action="version", version=f"rigcheck {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Generate a deterministic sample dataset.")
    generate.add_argument("--out", default="samples", help="Output dataset directory (default: samples).")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Fixed RNG seed.")

    validate = subparsers.add_parser("validate", help="Parse and strictly validate a dataset.")
    validate.add_argument("--data", default="samples", help="Dataset directory.")
    validate.add_argument("--out", default="output/validate", help="Where to write input_manifest.json.")

    run = subparsers.add_parser("run", help="Run the full pipeline over every segment.")
    run.add_argument("--data", default="samples", help="Dataset directory.")
    run.add_argument("--out", default="output/full", help="Run output directory.")
    run.add_argument("--window", type=int, default=None, help="Smoothing window length (odd).")

    correction = subparsers.add_parser("make-correction",
                                        help="Materialize a clean re-captured marker file for a segment.")
    correction.add_argument("--data", default="samples")
    correction.add_argument("--segment", required=True)
    correction.add_argument("--out", default=None, help="Output CSV path.")

    recompute = subparsers.add_parser("recompute-segment",
                                       help="Recompute one segment only and rebuild the aggregate report.")
    recompute.add_argument("--data", default="samples")
    recompute.add_argument("--out", default="output/full")
    recompute.add_argument("--segment", required=True)
    recompute.add_argument("--markers", default=None, help="Corrected marker CSV (same schema).")
    recompute.add_argument("--window", type=int, default=None)

    verify = subparsers.add_parser("verify", help="Run the full acceptance suite.")
    verify.add_argument("--report", default="output/acceptance_report.json",
                        help="JSON report path (pass empty string to skip writing).")
    verify.add_argument("--workdir", default=None, help="Working dir for temp datasets (default: temp).")

    return parser


def _cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_dataset(args.out, seed=args.seed)
    print(f"Generated dataset at {args.out}")
    print(f"  seed={args.seed} files={manifest['file_count']} "
          f"joints={manifest['joint_count']} markers={manifest['marker_count']} "
          f"mesh={manifest['mesh']}")
    print(f"  segments: {', '.join(manifest['segments'])}")
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    dataset = load_dataset(args.data)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = write_input_manifest(dataset, out_dir)
    print(f"Validated dataset {args.data}: {len(dataset.segments)} segments, "
          f"{len(dataset.skeleton.order)} joints, {len(dataset.marker_map.markers)} markers, "
          f"{dataset.mesh.vertices.shape[0]} vertices, max {dataset.mesh.max_bones_per_vertex} bones/vertex.")
    print(f"Units: {dataset.units.to_dict()['canonical']} @ {dataset.units.fps} fps "
          f"({dataset.units.coordinate_system})")
    print(f"Input manifest written to {manifest_path}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    report = run_full(args.data, args.out, window=args.window)
    diagnosis = report["diagnosis_report"]["summary"]
    print(f"Full run complete -> {args.out}")
    print(f"  recapture markers: {diagnosis['recapture_marker_segments']}")
    print(f"  rework weights:    {diagnosis['rework_weight_segments']}")
    print(f"  mixed:             {diagnosis['mixed_segments']}")
    print(f"  ok:                {diagnosis['ok_segments']}")
    print(f"  report: {Path(args.out) / 'report.json'}")
    return 0


def _cmd_correction(args: argparse.Namespace) -> int:
    path = write_corrected_markers(args.data, args.segment, args.out)
    print(f"Corrected marker track for {args.segment} written to {path}")
    return 0


def _cmd_recompute(args: argparse.Namespace) -> int:
    report = recompute_segment(args.data, args.out, args.segment,
                              marker_file=args.markers, window=args.window)
    entry = next(item for item in report["segments"] if item["segment_id"] == args.segment)
    print(f"Recomputed segment {args.segment} -> {args.out}/segments/{args.segment}")
    print(f"  verdict={entry['verdict']} actions={entry['actions']}")
    print(f"  report rebuilt: {Path(args.out) / 'report.json'}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from .verify import run_acceptance_suite

    result = run_acceptance_suite(workdir=args.workdir)
    report_path = args.report
    if report_path:
        write_json(Path(report_path), result)
        print(f"Acceptance report written to {report_path}")
    for check in result["checks"]:
        status = "PASS" if check["ok"] else "FAIL"
        print(f"[{status}] {check['name']}: {check.get('detail', '')}")
    print(f"ACCEPTANCE {'PASSED' if result['ok'] else 'FAILED'} "
          f"({sum(1 for c in result['checks'] if c['ok'])}/{len(result['checks'])})")
    return 0 if result["ok"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        handler = {
            "generate": _cmd_generate,
            "validate": _cmd_validate,
            "run": _cmd_run,
            "make-correction": _cmd_correction,
            "recompute-segment": _cmd_recompute,
            "verify": _cmd_verify,
        }[args.command]
        return handler(args)
    except RigCheckError as exc:
        print(f"ERROR {exc.code}: {exc.message}", file=sys.stderr)
        if exc.details:
            print(f"  details: {json.dumps(exc.details, ensure_ascii=False, sort_keys=True)[:2000]}",
                  file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - top-level CLI boundary
        traceback.print_exc()
        print(f"ERROR E_INTERNAL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
