"""Command-line entry for generation, batch processing and incremental proof."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import apply_cli_sets, load_config
from .generator import generate_dataset
from .io_utils import read_json, write_json
from .pipeline import process_dataset, verify_outputs


def _add_config_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional JSON configuration with default/samples sections.",
    )
    parser.add_argument(
        "--set",
        dest="assignments",
        action="append",
        default=[],
        help=(
            "Dotted override, e.g. deconvolution.iterations_extra=2 or "
            "sample_0001.vignetting.max_gain=2.6. May be repeated."
        ),
    )


def _print_summary(result: dict[str, Any]) -> None:
    checklist = result["checklist"]
    incremental = result["incremental"]
    payload = {
        "status": checklist["status"],
        "sample_count": checklist["sample_count"],
        "review_ready_count": checklist["review_ready_count"],
        "error_count": checklist["error_count"],
        "quality_failure_count": checklist["quality_failure_count"],
        "processed": incremental["processed"],
        "reused": incremental["reused"],
        "reused_samples_byte_identical": incremental[
            "reused_samples_byte_identical"
        ],
        "samples": [
            {
                "id": sample["sample_id"],
                "status": sample["status"],
                "review_ready": sample.get("review_ready", False),
                "failed_checks": [
                    check["id"]
                    for check in sample.get("checks", [])
                    if not check["pass"]
                ],
            }
            for sample in checklist["samples"]
        ],
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def command_generate(args: argparse.Namespace) -> int:
    manifest = generate_dataset(
        args.out,
        seed=args.seed,
        sample_count=args.samples,
        width=args.width,
        height=args.height,
    )
    print(
        json.dumps(
            {
                "status": "generated",
                "path": str(args.out),
                "seed": manifest["seed"],
                "sample_count": len(manifest["samples"]),
                "canvas": manifest["canvas"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def command_process(args: argparse.Namespace) -> int:
    config = apply_cli_sets(load_config(args.config), args.assignments)
    result = process_dataset(
        args.data,
        args.out,
        config,
        selected_samples=args.sample,
        force=args.force,
    )
    _print_summary(result)
    return int(result["exit_code"])


def command_verify(args: argparse.Namespace) -> int:
    checklist = verify_outputs(args.out)
    print(
        json.dumps(
            {
                "status": checklist["status"],
                "review_ready_count": checklist["review_ready_count"],
                "sample_count": checklist["sample_count"],
                "error_count": checklist["error_count"],
                "quality_failure_count": checklist["quality_failure_count"],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    if checklist["status"] == "pass":
        return 0
    if checklist["error_count"]:
        return 3
    return 2


def command_incremental_demo(args: argparse.Namespace) -> int:
    base_config = apply_cli_sets(load_config(args.config), args.assignments)
    first = process_dataset(args.data, args.out, base_config)
    ids = [
        sample["sample_id"]
        for sample in first["checklist"]["samples"]
        if sample["status"] != "error"
    ]
    if len(ids) < 2:
        print(
            json.dumps(
                {"status": "error", "detail": "At least two usable samples are required."},
                ensure_ascii=False,
            )
        )
        return 4
    target_deconv = ids[0]
    target_vignette = ids[1]
    deconv_config = apply_cli_sets(
        base_config,
        [f"{target_deconv}.deconvolution.iterations_extra=2.0"],
    )
    second = process_dataset(args.data, args.out, deconv_config)
    vignette_config = apply_cli_sets(
        deconv_config,
        [f"{target_vignette}.vignetting.max_gain=1.85"],
    )
    third = process_dataset(args.data, args.out, vignette_config)
    restored = process_dataset(args.data, args.out, base_config)
    phase_deconv = {
        "target": target_deconv,
        "parameter_change": "deconvolution.iterations_extra +2",
        "processed": second["incremental"]["processed"],
        "reused": second["incremental"]["reused"],
        "reused_samples_byte_identical": second["incremental"][
            "reused_samples_byte_identical"
        ],
        "byte_changes": second["incremental"]["byte_changes"],
    }
    phase_vignette = {
        "target": target_vignette,
        "parameter_change": "vignetting.max_gain=1.85",
        "processed": third["incremental"]["processed"],
        "reused": third["incremental"]["reused"],
        "reused_samples_byte_identical": third["incremental"][
            "reused_samples_byte_identical"
        ],
        "byte_changes": third["incremental"]["byte_changes"],
    }
    deconv_ok = (
        phase_deconv["processed"] == [target_deconv]
        and target_deconv not in phase_deconv["reused"]
        and all(
            not phase_deconv["byte_changes"].get(sample_id)
            for sample_id in phase_deconv["reused"]
        )
    )
    vignette_ok = (
        phase_vignette["processed"] == [target_vignette]
        and target_vignette not in phase_vignette["reused"]
        and all(
            not phase_vignette["byte_changes"].get(sample_id)
            for sample_id in phase_vignette["reused"]
        )
    )
    initial_hashes = first["run_manifest"]["per_sample_image_hashes"]
    restored_hashes = restored["run_manifest"]["per_sample_image_hashes"]
    restore_ok = initial_hashes == restored_hashes
    demo = {
        "schema_version": 1,
        "status": "pass" if deconv_ok and vignette_ok and restore_ok else "fail",
        "phases": [phase_deconv, phase_vignette],
        "other_images_byte_identical": bool(deconv_ok and vignette_ok),
        "restore_to_baseline_processed": restored["incremental"]["processed"],
        "restore_to_baseline_byte_identical": restore_ok,
        "note": (
            "Each phase refreshes only its targeted sample; all reused samples "
            "retain byte-identical per-image outputs. Re-running the baseline "
            "restores the original per-image bytes exactly."
        ),
    }
    write_json(Path(args.out) / "incremental_demo.json", demo)
    print(json.dumps(demo, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if demo["status"] == "pass" else 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chip-inspector",
        description="Package cross-section restoration and circuit-layout fusion bench",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="Generate a fixed-seed synthetic dataset."
    )
    generate_parser.add_argument("--out", type=Path, default=Path("data"))
    generate_parser.add_argument("--seed", type=int, default=20261130)
    generate_parser.add_argument("--samples", type=int, default=5)
    generate_parser.add_argument("--width", type=int, default=512)
    generate_parser.add_argument("--height", type=int, default=512)
    generate_parser.set_defaults(handler=command_generate)

    process_parser = subparsers.add_parser(
        "process", help="Process all or selected samples."
    )
    process_parser.add_argument("--data", type=Path, default=Path("data"))
    process_parser.add_argument("--out", type=Path, default=Path("outputs"))
    process_parser.add_argument("--sample", action="append", default=[])
    process_parser.add_argument("--force", action="store_true")
    _add_config_arguments(process_parser)
    process_parser.set_defaults(handler=command_process)

    verify_parser = subparsers.add_parser(
        "verify", help="Read and summarize an existing checklist."
    )
    verify_parser.add_argument("--out", type=Path, default=Path("outputs"))
    verify_parser.set_defaults(handler=command_verify)

    demo_parser = subparsers.add_parser(
        "incremental-demo",
        help="Prove that per-sample parameter changes only refresh the target sample.",
    )
    demo_parser.add_argument("--data", type=Path, default=Path("data"))
    demo_parser.add_argument("--out", type=Path, default=Path("outputs"))
    _add_config_arguments(demo_parser)
    demo_parser.set_defaults(handler=command_incremental_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    sys.exit(main())

