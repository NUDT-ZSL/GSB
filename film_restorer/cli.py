"""Command-line interface for generation, repair, diagnosis and verification."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import DEFAULT_CONFIG, DEFAULT_DATA_DIR, DEFAULT_OUTPUT_DIR, load_config
from .diagnostics import write_frame_query, write_timeline_svg
from .generator import generate_sample
from .incremental import run_incremental
from .io_utils import ensure_dir, read_json
from .pipeline import run_pipeline
from .reproducibility import check_reproducibility
from .verification import build_verification


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="restore.py",
        description=(
            "Deterministic film-flicker suppression, soundtrack gap repair, "
            "frame mapping and delivery verification."
        ),
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG),
        help="scenario JSON (default: %(default)s)",
    )
    parser.add_argument(
        "--data",
        default=str(DEFAULT_DATA_DIR),
        help="generated sample directory (default: %(default)s)",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help="report/artifact directory (default: %(default)s)",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate_parser = subparsers.add_parser("generate", help="write deterministic sample bytes")
    generate_parser.add_argument(
        "--keep-existing",
        action="store_true",
        help="do not clear the destination directory before writing",
    )

    subparsers.add_parser("run", help="run full flicker/audio/frame-map repair")

    incremental_parser = subparsers.add_parser(
        "incremental", help="adjust one gap and compare local vs full recomputation"
    )
    incremental_parser.add_argument("--gap-id", default="G01")
    incremental_parser.add_argument("--gain", type=float, default=0.82)
    incremental_parser.add_argument("--anchor-offset-samples", type=int, default=0)

    diagnose_parser = subparsers.add_parser(
        "diagnose", help="write the merged timeline and query one frame"
    )
    diagnose_parser.add_argument("--frame", type=int, default=72)

    subparsers.add_parser(
        "reproduce", help="generate twice and compare all files byte-for-byte"
    )
    subparsers.add_parser(
        "verify", help="run all stages and return acceptance exit status"
    )
    all_parser = subparsers.add_parser(
        "all", help="generate, repair, local recompute, reproduce and verify"
    )
    all_parser.add_argument("--frame", type=int, default=72)
    return parser


def _paths(args: argparse.Namespace) -> tuple[Path, Path, Path]:
    config = Path(args.config).resolve()
    data = Path(args.data).resolve()
    output = Path(args.output_dir).resolve()
    return config, data, output


def _ensure_sample(config: Path, data: Path) -> None:
    required = (
        data / "manifest.json",
        data / "truth" / "truth.json",
        data / "frames" / "brightness.npy",
        data / "audio" / "soundtrack.wav",
    )
    if not all(path.is_file() for path in required):
        generate_sample(config, data)


def _print_summary(verification: dict) -> None:
    print("")
    print(f"decision: {verification['decision']}")
    print(f"technical_acceptance_pass: {verification['technical_acceptance_pass']}")
    print(f"master_ready: {verification['master_ready']}")
    print(
        f"checks: {verification['check_summary']['passed']}/"
        f"{verification['check_summary']['total']} passed"
    )
    print(verification["delivery_statement"])
    for blocker in verification["blockers"]:
        print(
            f"blocker [{blocker['code']}]: {blocker['message']} "
            f"{blocker.get('gap_ids', '')}"
        )


def _run_all_stages(
    config: Path,
    data: Path,
    output: Path,
    *,
    query_frame: int,
    incremental_gap: str = "G01",
    incremental_gain: float = 0.82,
    incremental_anchor_offset: int = 0,
) -> tuple[dict, dict, dict, dict]:
    generate_sample(config, data)
    run_result = run_pipeline(data, output, config)
    write_timeline_svg(output / "diagnostic_timeline.svg", run_result)
    query = write_frame_query(output, query_frame, run_result)
    incremental = run_incremental(
        run_result,
        output,
        gap_id=incremental_gap,
        gain=incremental_gain,
        anchor_offset_samples=incremental_anchor_offset,
    )
    reproducibility = check_reproducibility(config, output)
    verification = build_verification(
        run_result,
        incremental,
        reproducibility,
        output,
        query_frame=query_frame,
    )
    print(query["frame"], "frame gaps:", query["gap_ids"], "pops:", query["pops"])
    return run_result, incremental, reproducibility, verification


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    command = args.command or "all"
    config, data, output = _paths(args)
    output = ensure_dir(output)

    if command == "generate":
        result = generate_sample(config, data, clean=not args.keep_existing)
        print(json.dumps(result["manifest"], ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    if command == "run":
        _ensure_sample(config, data)
        run_result = run_pipeline(data, output, config)
        write_timeline_svg(output / "diagnostic_timeline.svg", run_result)
        write_frame_query(output, 72, run_result)
        print(json.dumps(run_result["report"]["flicker"], ensure_ascii=False, indent=2, sort_keys=True))
        print("artifacts:", output)
        return 0

    if command == "incremental":
        _ensure_sample(config, data)
        run_result = run_pipeline(data, output, config)
        write_timeline_svg(output / "diagnostic_timeline.svg", run_result)
        incremental = run_incremental(
            run_result,
            output,
            gap_id=args.gap_id,
            gain=args.gain,
            anchor_offset_samples=args.anchor_offset_samples,
        )
        print(json.dumps(incremental, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if incremental["status"] == "PASS" else 1

    if command == "diagnose":
        _ensure_sample(config, data)
        run_result = run_pipeline(data, output, config)
        write_timeline_svg(output / "diagnostic_timeline.svg", run_result)
        query = write_frame_query(output, args.frame, run_result)
        print(json.dumps(query, ensure_ascii=False, indent=2, sort_keys=True))
        return 0

    if command == "reproduce":
        reproducibility = check_reproducibility(config, output)
        print(json.dumps(reproducibility, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if reproducibility["byte_identical"] else 1

    if command == "verify":
        _, _, _, verification = _run_all_stages(
            config,
            data,
            output,
            query_frame=72,
        )
        _print_summary(verification)
        return 0 if verification["technical_acceptance_pass"] else 1

    if command == "all":
        _, _, _, verification = _run_all_stages(
            config,
            data,
            output,
            query_frame=args.frame,
        )
        _print_summary(verification)
        return 0 if verification["technical_acceptance_pass"] else 1

    parser.error(f"unknown command {command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())

