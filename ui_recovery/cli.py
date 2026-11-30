"""Command-line interface for screenshot control recovery."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from .class_dictionary import load_category_dictionary
from .config import load_config
from .errors import BusinessError, E_OUTPUT
from .evaluation import evaluate_predictions
from .pipeline import recover_directory


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Recover interactive controls, states, same-row groups and review items from screenshots.",
    )
    parser.add_argument(
        "image_directory_pos",
        nargs="?",
        help="screenshot directory (positional compatibility form)",
    )
    parser.add_argument(
        "class_dictionary_pos",
        nargs="?",
        help="class dictionary JSON (positional compatibility form)",
    )
    parser.add_argument(
        "output_pos",
        nargs="?",
        help="output JSON (positional compatibility form)",
    )
    parser.add_argument(
        "-i",
        "--images",
        "--image-dir",
        "--screenshots",
        "--screenshot-dir",
        dest="image_directory",
        help="directory containing screenshots (searched recursively)",
    )
    parser.add_argument(
        "-c",
        "--classes",
        "--class-dictionary",
        "--class-dict",
        "--dictionary",
        "--categories",
        "--label-config",
        dest="class_dictionary",
        help="category dictionary JSON",
    )
    parser.add_argument(
        "-o",
        "--output",
        "--result",
        dest="output",
        help="structured result JSON path (default: ui_recovery_result.json)",
    )
    parser.add_argument(
        "--review-output",
        dest="review_output",
        help="optional separate low-confidence review JSON path",
    )
    parser.add_argument("--config", "--settings", dest="config", help="configuration JSON")
    parser.add_argument(
        "--truth",
        "--annotations",
        "--ground-truth",
        "--gt",
        dest="truth",
        help="optional ground-truth JSON for independent evaluation",
    )
    parser.add_argument(
        "--image",
        action="append",
        dest="explicit_images",
        help="process only this relative image path (repeatable)",
    )
    parser.add_argument(
        "--confidence-threshold",
        type=float,
        help="review cutoff in [0,1], overriding the config",
    )
    parser.add_argument("--base-width", type=float, help="normalization reference width")
    parser.add_argument("--base-height", type=float, help="normalization reference height")
    parser.add_argument(
        "--write-thumbnails",
        action="store_true",
        help="write crops for review items beside the result file",
    )
    parser.add_argument(
        "--indent",
        type=int,
        default=2,
        help="JSON indentation (default: 2)",
    )
    return parser


def _apply_overrides(config: dict[str, Any], args: argparse.Namespace) -> None:
    if args.confidence_threshold is not None:
        if not 0.0 <= args.confidence_threshold <= 1.0:
            raise BusinessError(
                E_OUTPUT,
                "--confidence-threshold must be in [0, 1]",
                {"value": args.confidence_threshold},
            )
        config["review"]["confidence_threshold"] = args.confidence_threshold
    if args.base_width is not None:
        if args.base_width <= 0:
            raise BusinessError(E_OUTPUT, "--base-width must be positive", {"value": args.base_width})
        config["normalization"]["base_width"] = args.base_width
    if args.base_height is not None:
        if args.base_height <= 0:
            raise BusinessError(E_OUTPUT, "--base-height must be positive", {"value": args.base_height})
        config["normalization"]["base_height"] = args.base_height
    if args.write_thumbnails:
        config["review"]["write_thumbnails"] = True


def _atomic_json_write(path: Path, payload: Any, indent: int) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(
            prefix=path.name + ".",
            suffix=".tmp",
            dir=str(path.parent),
            text=True,
        )
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=max(0, indent), sort_keys=False)
                handle.write("\n")
            os.replace(temporary, path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise BusinessError(
            E_OUTPUT,
            f"cannot write result file: {path}",
            {"path": str(path), "reason": str(exc)},
            exit_code=6,
        ) from exc


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    image_directory = args.image_directory or args.image_directory_pos
    class_dictionary = args.class_dictionary or args.class_dictionary_pos
    output = args.output or args.output_pos or "ui_recovery_result.json"
    if not image_directory:
        parser.error("a screenshot directory is required (--images or positional)")
    if not class_dictionary:
        parser.error("a class dictionary is required (--classes or positional)")
    try:
        config = load_config(args.config)
        _apply_overrides(config, args)
        dictionary = load_category_dictionary(class_dictionary)
        output_path = Path(output)
        result = recover_directory(
            image_directory,
            dictionary,
            config,
            explicit_images=args.explicit_images,
            output_path=output_path,
        )
        if args.truth:
            result["evaluation"] = evaluate_predictions(result, args.truth)
        _atomic_json_write(output_path, result, args.indent)
        if args.review_output:
            review_path = Path(args.review_output)
            _atomic_json_write(
                review_path,
                {
                    "schema_version": result["schema_version"],
                    "threshold": result["review"]["threshold"],
                    "sort": result["review"]["sort"],
                    "count": result["review"]["count"],
                    "items": result["review"]["items"],
                },
                args.indent,
            )
        summary = result["summary"]
        print(
            json.dumps(
                {
                    "status": "ok",
                    "output": str(output_path),
                    "image_count": summary["image_count"],
                    "control_count": summary["control_count"],
                    "conflict_count": summary["conflict_count"],
                    "review_count": summary["review_count"],
                },
                ensure_ascii=False,
            )
        )
        return 0
    except BusinessError as exc:
        print(json.dumps(exc.as_dict(), ensure_ascii=False), file=sys.stderr)
        return exc.exit_code
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
