from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

from .adjustments import (
    apply_adjustments,
    parse_adjustment_spec,
)
from .compositor import composite_premultiplied
from .generator import generate_chapter
from .pipeline import execute_run, summarize_run
from .snapshot import verify_snapshot_checksums
from .utils import file_digest, jsonable, rgba_to_uint8


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", type=Path, default=Path("output"))
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--chapter", type=int, default=3)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=360)
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Only emit the final summary JSON.",
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chapter-studio",
        description=(
            "Deterministic layered chapter compositor with truth-based "
            "halo, edge-spill, readability, order-sensitivity and local "
            "recomposition checks."
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser(
        "run", help="Build baseline and adjusted immutable snapshots."
    )
    _add_common(run_parser)
    run_parser.add_argument(
        "--adjust",
        action="append",
        default=None,
        metavar="LAYER.FIELD=VALUE",
        help="Apply one or more adjustments; defaults demo one mode change.",
    )
    run_parser.add_argument(
        "--no-adjust",
        action="store_true",
        help="Only build the baseline snapshot.",
    )

    build_parser = subparsers.add_parser(
        "build", help="Build only the baseline snapshot."
    )
    _add_common(build_parser)

    adjust_parser = subparsers.add_parser(
        "adjust", help="Build baseline and one or more adjustment snapshots."
    )
    _add_common(adjust_parser)
    adjust_parser.add_argument(
        "--adjust",
        action="append",
        required=True,
        metavar="LAYER.FIELD=VALUE",
    )

    verify_parser = subparsers.add_parser(
        "verify", help="Replay a snapshot and verify its checksums and pixels."
    )
    verify_parser.add_argument("--out", type=Path, default=Path("output"))
    verify_parser.add_argument(
        "--snapshot",
        type=Path,
        default=None,
        help="Snapshot directory; defaults to output/latest.json.",
    )
    verify_parser.add_argument("--quiet", action="store_true")
    return parser


def _specs_from_args(values: list[str] | None):
    return [parse_adjustment_spec(value) for value in (values or [])]


def _print_summary(value: dict[str, Any], quiet: bool) -> None:
    if quiet:
        print(json.dumps(jsonable(value), ensure_ascii=False))
        return
    print(
        json.dumps(jsonable(value), ensure_ascii=False, indent=2, sort_keys=True)
    )


def _resolve_snapshot(out_dir: Path, explicit: Path | None) -> Path:
    if explicit is not None:
        return explicit.resolve()
    latest_path = out_dir.resolve() / "latest.json"
    if not latest_path.exists():
        raise FileNotFoundError(
            f"No latest snapshot pointer at {latest_path}; run `run` first."
        )
    latest = json.loads(latest_path.read_text(encoding="utf-8"))
    return (out_dir.resolve() / latest["path"]).resolve()


def _verify_snapshot(snapshot_path: Path) -> dict[str, Any]:
    manifest = json.loads(
        (snapshot_path / "manifest.json").read_text(encoding="utf-8")
    )
    project_info = manifest["project"]
    project = generate_chapter(
        seed=int(project_info["seed"]),
        chapter=int(project_info["chapter"]),
        width=int(project_info["width"]),
        height=int(project_info["height"]),
    )
    adjustments = manifest.get("adjustments", [])
    specs = [
        parse_adjustment_spec(
            f"{record['layer_id']}."
            f"{'blend_mode' if record['field'] == 'blend_mode' else 'opacity'}"
            f"={record['new_value']}"
        )
        for record in adjustments
    ]
    if specs:
        change = apply_adjustments(project, specs)
        project = change.project
    result = composite_premultiplied(project, capture_ledger=False)
    from PIL import Image

    snapshot_composite = np.asarray(
        Image.open(snapshot_path / "composite.png").convert("RGBA"),
        dtype=np.uint8,
    )
    replayed = rgba_to_uint8(result.rgba)
    pixel_equal = np.array_equal(snapshot_composite, replayed)
    first_difference = None
    if not pixel_equal:
        difference = np.any(snapshot_composite != replayed, axis=2)
        first = np.argwhere(difference)[0]
        first_difference = {"x": int(first[1]), "y": int(first[0])}
    checksum_report = verify_snapshot_checksums(snapshot_path)
    return {
        "passed": bool(pixel_equal and checksum_report["passed"]),
        "snapshot": str(snapshot_path),
        "snapshot_id": manifest["snapshot_id"],
        "fingerprint": manifest["fingerprint"],
        "pixel_replay_equal": pixel_equal,
        "first_pixel_difference": first_difference,
        "checksums": checksum_report,
        "manifest_sha256": file_digest(snapshot_path / "manifest.json"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    if argv is None:
        argv = sys.argv[1:]
    if not argv or (
        argv[0] not in {"run", "build", "adjust", "verify", "-h", "--help"}
    ):
        argv = ["run"] + list(argv)
    args = parser.parse_args(argv)
    if args.command == "run":
        specs = _specs_from_args(args.adjust)
        if args.no_adjust:
            specs = []
        elif not specs:
            specs = None
        run = execute_run(
            out_dir=args.out,
            seed=args.seed,
            chapter=args.chapter,
            width=args.width,
            height=args.height,
            adjustment_specs=specs,
            apply_default_adjustment=not args.no_adjust,
        )
        summary = summarize_run(run, args.out)
        _print_summary(summary, args.quiet)
        return 0 if run.passed else 1
    if args.command == "build":
        run = execute_run(
            out_dir=args.out,
            seed=args.seed,
            chapter=args.chapter,
            width=args.width,
            height=args.height,
            apply_default_adjustment=False,
        )
        summary = summarize_run(run, args.out)
        _print_summary(summary, args.quiet)
        return 0 if run.passed else 1
    if args.command == "adjust":
        specs = _specs_from_args(args.adjust)
        run = execute_run(
            out_dir=args.out,
            seed=args.seed,
            chapter=args.chapter,
            width=args.width,
            height=args.height,
            adjustment_specs=specs,
            apply_default_adjustment=False,
        )
        summary = summarize_run(run, args.out)
        _print_summary(summary, args.quiet)
        return 0 if run.passed else 1
    if args.command == "verify":
        try:
            snapshot_path = _resolve_snapshot(args.out, args.snapshot)
            report = _verify_snapshot(snapshot_path)
        except (FileNotFoundError, KeyError, ValueError) as error:
            report = {"passed": False, "error": str(error)}
        _print_summary(report, args.quiet)
        return 0 if report.get("passed") else 1
    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())

