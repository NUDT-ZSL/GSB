from __future__ import annotations

import argparse
import json
from pathlib import Path

from .evaluator import run_evaluation
from .generator import DEFAULT_HEIGHT, DEFAULT_SEED, DEFAULT_WIDTH, generate_session
from .incremental import run_incremental
from .metrics import load_thresholds
from .verify import verify_pipeline


def _print_json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _generate_command(args: argparse.Namespace) -> int:
    path = generate_session(
        Path(args.out),
        seed=args.seed,
        width=args.width,
        height=args.height,
        overwrite=args.overwrite,
    )
    print(f"generated deterministic session: {path}")
    print(f"manifest: {path / 'manifest.json'}")
    return 0


def _evaluate_command(args: argparse.Namespace) -> int:
    config = load_thresholds(Path(args.config))
    state = run_evaluation(
        Path(args.session),
        config,
        Path(args.out),
        interrupt_after_regions=args.interrupt_after_regions,
        resume=args.resume,
    )
    print(
        json.dumps(
            {
                "status": state["status"],
                "progress": state["progress"],
                "output": args.out,
                "snapshot": str(Path(args.out) / "state" / "snapshot.json"),
                "report": str(Path(args.out) / "report.json"),
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _resume_command(args: argparse.Namespace) -> int:
    config = load_thresholds(Path(args.config))
    state = run_evaluation(
        Path(args.session),
        config,
        Path(args.out),
        interrupt_after_regions=args.interrupt_after_regions,
        resume=True,
    )
    print(
        json.dumps(
            {
                "status": state["status"],
                "progress": state["progress"],
                "output": args.out,
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _incremental_command(args: argparse.Namespace) -> int:
    replacements = [
        ("under", args.replace_under),
        ("normal", args.replace_normal),
        ("over", args.replace_over),
    ]
    selected = [(band, path) for band, path in replacements if path]
    if len(selected) > 1:
        raise SystemExit("only one exposure frame may be replaced per incremental run")
    replacement_band = selected[0][0] if selected else None
    replacement_path = Path(selected[0][1]) if selected else None
    config = load_thresholds(Path(args.config))
    report = run_incremental(
        Path(args.session),
        Path(args.baseline),
        Path(args.out),
        config,
        replacement_band=replacement_band,
        replacement_path=replacement_path,
        threshold_delta=args.threshold_delta,
    )
    summary = {
        key: report[key]
        for key in (
            "accepted",
            "rejected",
            "fallback_to_full",
            "fallback_hint",
            "full_compare",
            "recomputation",
            "replacement",
            "threshold_update",
        )
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _verify_command(args: argparse.Namespace) -> int:
    report = verify_pipeline(
        Path(args.workdir),
        Path(args.config),
        seed=args.seed,
    )
    print(
        json.dumps(
            {
                "all_checks_passed": report["all_checks_passed"],
                "check_count": report["check_count"],
                "failed_count": report["failed_count"],
                "verification_report": str(
                    Path(args.workdir) / "verification_report.json"
                ),
                "checks": report["checks"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0 if report["all_checks_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Deterministic multi-exposure artwork mask inspection: "
            "generation, scoring, incremental verification, and resume."
        )
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="generate the seeded sample")
    generate.add_argument("--out", default="samples/artwork")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    generate.add_argument("--height", type=int, default=DEFAULT_HEIGHT)
    generate.add_argument("--overwrite", action="store_true")
    generate.set_defaults(handler=_generate_command)

    evaluate = subparsers.add_parser(
        "evaluate", help="run a full region-by-region evaluation"
    )
    evaluate.add_argument("--session", default="samples/artwork")
    evaluate.add_argument("--config", default="thresholds.json")
    evaluate.add_argument("--out", default="runs/full")
    evaluate.add_argument(
        "--interrupt-after-regions",
        type=int,
        default=None,
        help="persist a snapshot and stop after this many regions",
    )
    evaluate.add_argument(
        "--resume",
        action="store_true",
        help="resume the output snapshot instead of starting over",
    )
    evaluate.set_defaults(handler=_evaluate_command)

    resume = subparsers.add_parser(
        "resume", help="resume an interrupted persisted evaluation"
    )
    resume.add_argument("--session", default="samples/artwork")
    resume.add_argument("--config", default="thresholds.json")
    resume.add_argument("--out", default="runs/full")
    resume.add_argument(
        "--interrupt-after-regions",
        type=int,
        default=None,
        help="optionally stop again after this many newly completed regions",
    )
    resume.set_defaults(handler=_resume_command)

    incremental = subparsers.add_parser(
        "incremental",
        help="replace one frame or lower the threshold, then verify incrementally",
    )
    incremental.add_argument("--session", default="samples/artwork")
    incremental.add_argument("--baseline", default="runs/full")
    incremental.add_argument("--out", default="runs/incremental")
    incremental.add_argument("--config", default="thresholds.json")
    incremental.add_argument("--replace-under", metavar="PNG")
    incremental.add_argument("--replace-normal", metavar="PNG")
    incremental.add_argument("--replace-over", metavar="PNG")
    incremental.add_argument(
        "--threshold-delta",
        type=float,
        default=None,
        help="signed adjustment applied to exposure_suitability_threshold",
    )
    incremental.set_defaults(handler=_incremental_command)

    verify = subparsers.add_parser(
        "verify",
        help="run reproducibility, resume, incremental, and truth-alignment checks",
    )
    verify.add_argument("--workdir", default="runs/verification")
    verify.add_argument("--config", default="thresholds.json")
    verify.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify.set_defaults(handler=_verify_command)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    effective_argv = list(argv) if argv is not None else None
    args = parser.parse_args(effective_argv)
    if not getattr(args, "command", None):
        print(
            "No subcommand supplied; running the complete verification workflow.",
            flush=True,
        )
        args = parser.parse_args(["verify"])
    return int(args.handler(args))
