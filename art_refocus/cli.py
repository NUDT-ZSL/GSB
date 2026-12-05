"""Command-line entry points for generation, processing and auditing."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .audit import (
    audit_pipeline_result,
    run_incremental_change_verification,
    run_resume_verification,
)
from .config import load_focus_config
from .io_utils import read_json, write_json
from .mutation import perturb_mask_frame, update_focus_candidate
from .pipeline import compare_with_full_recompute, execute_pipeline
from .synth import describe_generation, generate_sequence


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="art-refocus",
        description=(
            "Estimate per-depth-layer defocus radii from a fixed-seed inspection series, "
            "build switchable-focus exhibition frames, and audit cache consistency."
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a reproducible sample series")
    generate.add_argument("--out", required=True, help="output root directory")
    generate.add_argument("--seed", type=int, default=20261206)
    generate.add_argument("--frames", type=int, default=16)
    generate.add_argument("--width", type=int, default=240)
    generate.add_argument("--height", type=int, default=180)
    generate.add_argument(
        "--inject-mismatch",
        default="",
        help="comma-separated frame ids whose applied blur radius differs from analytic truth",
    )

    run = subparsers.add_parser("run", help="estimate, refocus and persist a sequence")
    _add_run_arguments(run)
    run.add_argument("--force-recompute", action="store_true")
    run.add_argument("--no-cache", action="store_true")
    run.add_argument("--verify-full", action="store_true")
    run.add_argument(
        "--changed-focus-id",
        default=None,
        help="focus candidate changed since the previous run (recompute-scope hint)",
    )
    run.add_argument(
        "--changed-mask-frame",
        type=int,
        action="append",
        default=[],
        help="frame whose mask changed since the previous run (repeatable hint)",
    )

    demo = subparsers.add_parser(
        "demo", help="generate a sample, run the pipeline, verify and audit it"
    )
    demo.add_argument("--out", required=True)
    demo.add_argument("--seed", type=int, default=20261206)
    demo.add_argument("--frames", type=int, default=16)
    demo.add_argument("--width", type=int, default=240)
    demo.add_argument("--height", type=int, default=180)
    demo.add_argument("--inject-mismatch", default="")
    demo.add_argument(
        "--deep-checks",
        action="store_true",
        help="also verify interrupted-cache resume and a local focus/mask change",
    )

    audit = subparsers.add_parser(
        "audit", help="re-open a run, compare with a full recompute and audit acceptance"
    )
    _add_run_arguments(audit)
    audit.add_argument("--deep-checks", action="store_true")

    resume = subparsers.add_parser(
        "verify-resume", help="delete cache records in a sandbox and verify resumed output"
    )
    _add_run_arguments(resume)

    incremental = subparsers.add_parser(
        "verify-incremental",
        help="change one focus candidate and one frame mask, then compare with full recompute",
    )
    _add_run_arguments(incremental)

    focus_mutation = subparsers.add_parser(
        "mutate-focus", help="change a focus candidate and update embedded frame metadata"
    )
    focus_mutation.add_argument("--sequence", required=True)
    focus_mutation.add_argument("--focus", required=True)
    focus_mutation.add_argument("--candidate-id", required=True)
    focus_mutation.add_argument("--depth", type=float, default=None)
    focus_mutation.add_argument("--target-layer", type=int, default=None)
    focus_mutation.add_argument(
        "--config-only",
        action="store_true",
        help="leave embedded frame candidate metadata unchanged; validation will warn",
    )

    mask_mutation = subparsers.add_parser(
        "mutate-mask", help="perturb one layer mask in one frame and update its version"
    )
    mask_mutation.add_argument("--sequence", required=True)
    mask_mutation.add_argument("--frame-id", type=int, required=True)
    mask_mutation.add_argument("--layer-index", type=int, required=True)
    mask_mutation.add_argument("--delta", type=float, default=0.035)
    return parser


def _add_run_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--sequence", required=True, help="directory containing manifest.json")
    parser.add_argument("--camera", required=True, help="camera intrinsics JSON")
    parser.add_argument("--focus", required=True, help="focus candidates JSON")
    parser.add_argument("--out", required=True, help="run output directory")
    parser.add_argument("--seed", type=int, default=20261206)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            manifest = generate_sequence(
                args.out,
                seed=args.seed,
                frame_count=args.frames,
                width=args.width,
                height=args.height,
                inject_mismatch=args.inject_mismatch,
            )
            print(describe_generation(manifest))
            print(f"camera={Path(args.out) / 'camera.json'}")
            print(f"focus={Path(args.out) / 'focus_candidates.json'}")
            print(f"sequence={Path(args.out) / 'sequence'}")
            return 0
        if args.command == "run":
            return _run(args)
        if args.command == "demo":
            return _demo(args)
        if args.command == "audit":
            return _audit(args)
        if args.command == "verify-resume":
            report = run_resume_verification(
                args.sequence, args.camera, args.focus, args.out, seed=args.seed
            )
            path = Path(args.out) / "resume_check_report.json"
            write_json(path, report)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["passed"] else 1
        if args.command == "verify-incremental":
            report = run_incremental_change_verification(
                args.sequence, args.camera, args.focus, args.out, seed=args.seed
            )
            path = Path(args.out) / "incremental_change_check.json"
            write_json(path, report)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["passed"] else 1
        if args.command == "mutate-focus":
            result = update_focus_candidate(
                args.focus,
                args.sequence,
                args.candidate_id,
                new_depth=args.depth,
                new_target_layer=args.target_layer,
                sync_embedded=not args.config_only,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "mutate-mask":
            result = perturb_mask_frame(
                args.sequence,
                args.frame_id,
                args.layer_index,
                delta=args.delta,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    parser.error("unknown command")
    return 2


def _run(args: argparse.Namespace) -> int:
    hints: dict[str, Any] | None = None
    if args.changed_focus_id is not None or args.changed_mask_frame:
        hints = {
            "focus_id": args.changed_focus_id,
            "mask_frames": args.changed_mask_frame,
        }
    result = execute_pipeline(
        args.sequence,
        args.camera,
        args.focus,
        args.out,
        seed=args.seed,
        use_cache=not args.no_cache,
        force_recompute=args.force_recompute,
        write_outputs=True,
        change_hints=hints,
    )
    focus = load_focus_config(args.focus)
    print(json.dumps(result.cache_stats, ensure_ascii=False, indent=2))
    print(f"output={Path(args.out).resolve()}")
    if args.verify_full:
        comparison = compare_with_full_recompute(result, focus)
        print(json.dumps(comparison, ensure_ascii=False, indent=2))
        return 0 if comparison["exact_pixel_equal"] else 1
    return 0


def _demo(args: argparse.Namespace) -> int:
    out = Path(args.out)
    inputs = out / "inputs"
    manifest = generate_sequence(
        inputs,
        seed=args.seed,
        frame_count=args.frames,
        width=args.width,
        height=args.height,
        inject_mismatch=args.inject_mismatch,
    )
    run_dir = out / "run"
    result = execute_pipeline(
        inputs / "sequence",
        inputs / "camera.json",
        inputs / "focus_candidates.json",
        run_dir,
        seed=args.seed,
        use_cache=True,
        write_outputs=True,
    )
    focus = load_focus_config(inputs / "focus_candidates.json")
    comparison = compare_with_full_recompute(result, focus)
    audit = audit_pipeline_result(
        result,
        focus,
        sequence_dir=inputs / "sequence",
        camera_path=inputs / "camera.json",
        focus_path=inputs / "focus_candidates.json",
        seed=args.seed,
        deep_checks=args.deep_checks,
        existing_full_comparison=comparison,
    )
    print(describe_generation(manifest))
    print(f"run={run_dir.resolve()}")
    print(f"audit_status={audit['status']}")
    print(f"audit_report={run_dir / 'audit_report.txt'}")
    print((run_dir / "audit_report.txt").read_text(encoding="utf-8"))
    return 0 if audit["status"] == "pass" else 1


def _audit(args: argparse.Namespace) -> int:
    result = execute_pipeline(
        args.sequence,
        args.camera,
        args.focus,
        args.out,
        seed=args.seed,
        use_cache=True,
        write_outputs=True,
    )
    focus = load_focus_config(args.focus)
    comparison = compare_with_full_recompute(result, focus)
    report = audit_pipeline_result(
        result,
        focus,
        sequence_dir=args.sequence,
        camera_path=args.camera,
        focus_path=args.focus,
        seed=args.seed,
        deep_checks=args.deep_checks,
        existing_full_comparison=comparison,
    )
    print((Path(args.out) / "audit_report.txt").read_text(encoding="utf-8"))
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())

