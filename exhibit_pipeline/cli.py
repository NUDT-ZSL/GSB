"""Command-line interface for generation and processing."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .errors import PipelineError
from .generator import generate_dataset
from .pipeline import process_dataset


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False))


def _add_process_arguments(
    parser: argparse.ArgumentParser, *, item_required: bool = False
) -> None:
    parser.add_argument("--input", required=True, type=Path, help="Synthetic dataset root")
    parser.add_argument(
        "--config", required=True, type=Path, help="Exhibition threshold configuration"
    )
    parser.add_argument("--output", required=True, type=Path, help="Output run directory")
    parser.add_argument(
        "--item",
        required=item_required,
        default=None,
        help="Process only this item id; omit for a full batch",
    )
    parser.add_argument(
        "--force", action="store_true", help="Atomically replace an existing output directory"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="exhibit-pipeline",
        description="Deterministic exhibit image correction and exhibition-grade verification.",
    )
    parser.add_argument("--version", action="version", version="%(prog)s 1.0.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="Generate a deterministic synthetic conservation dataset"
    )
    generate.add_argument("--output", required=True, type=Path)
    generate.add_argument("--seed", type=int, default=20261130)
    generate.add_argument("--count", type=int, default=4)
    generate.add_argument("--width", type=int, default=480)
    generate.add_argument("--height", type=int, default=360)
    generate.add_argument("--force", action="store_true")

    process = subparsers.add_parser(
        "process", help="Run batch processing or reprocess one item"
    )
    _add_process_arguments(process)

    reprocess = subparsers.add_parser(
        "reprocess", help="Reprocess exactly one item after data or config revisions"
    )
    _add_process_arguments(reprocess, item_required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            manifest = generate_dataset(
                args.output,
                seed=args.seed,
                count=args.count,
                width=args.width,
                height=args.height,
                force=args.force,
            )
            _print_json(
                {
                    "ok": True,
                    "command": "generate",
                    "output": str(args.output.resolve()),
                    "item_count": len(manifest["items"]),
                    "items": [item["id"] for item in manifest["items"]],
                }
            )
            return 0

        report = process_dataset(
            args.input,
            args.config,
            args.output,
            item_id=args.item,
            force=args.force,
        )
        _print_json(
            {
                "ok": True,
                "command": args.command,
                "mode": report["mode"],
                "output": str(args.output.resolve()),
                "report": str((args.output / "report.json").resolve()),
                "items": [item["item_id"] for item in report["items"]],
                "summary": report["summary"],
            }
        )
        return 0
    except PipelineError as exc:
        _print_json(exc.as_dict())
        return 2
    except ValueError as exc:
        payload = PipelineError(
            "E_CONFIG_INVALID",
            "The command arguments are invalid",
            {"reason": f"{type(exc).__name__}: {exc}"},
        )
        _print_json(payload.as_dict())
        return 2
    except OSError as exc:
        payload = PipelineError(
            "E_PROCESSING",
            "The command could not complete",
            {"reason": f"{type(exc).__name__}: {exc}"},
        )
        _print_json(payload.as_dict())
        return 2


if __name__ == "__main__":
    sys.exit(main())

