from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .app import create_app
from .generate import generate_sample
from .service import WorkbenchService


def _service(args: argparse.Namespace) -> WorkbenchService:
    return WorkbenchService(
        root=args.root,
        sample_dir=args.sample_dir,
        db_path=args.db,
        output_dir=args.output,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local vocal pitch correction and editing workbench"
    )
    parser.add_argument(
        "--root",
        default=str(Path(__file__).resolve().parent.parent),
    )
    parser.add_argument("--sample-dir", default=None)
    parser.add_argument("--db", default=None)
    parser.add_argument("--output", default=None)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser(
        "generate", help="generate the fixed-seed vocal sample"
    )
    generate_parser.add_argument(
        "--output-dir", default="data/demo"
    )

    subparsers.add_parser(
        "process", help="run the initial full analysis and synthesis"
    )

    update_parser = subparsers.add_parser(
        "update", help="modify a note and run incremental recomputation"
    )
    update_parser.add_argument("note_id")
    update_parser.add_argument("--ratio", type=float, default=None)
    update_parser.add_argument(
        "--ratio-semitones", type=float, default=None
    )
    update_parser.add_argument("--target-f0", type=float, default=None)
    update_parser.add_argument(
        "--tolerance", type=float, default=None
    )
    update_parser.add_argument(
        "--duration", type=float, default=None
    )
    update_parser.add_argument(
        "--disable", action="store_true"
    )
    update_parser.add_argument(
        "--reset", action="store_true"
    )

    serve_parser = subparsers.add_parser(
        "serve", help="start the local Flask HTTP service"
    )
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=5000)
    serve_parser.add_argument("--debug", action="store_true")

    all_parser = subparsers.add_parser(
        "all",
        help="generate the sample and run the complete initial pipeline",
    )
    all_parser.add_argument(
        "--sample-output", default="data/demo"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "generate":
        output_dir = Path(args.sample_output)
        if not output_dir.is_absolute():
            output_dir = Path(args.root) / output_dir
        annotations = generate_sample(output_dir)
        print(
            json.dumps(
                {
                    "ok": True,
                    "sample_dir": str(output_dir),
                    "sample_rate": annotations["sample_rate"],
                    "seed": annotations["seed"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.command == "all":
        sample_output = Path(args.sample_output)
        if not sample_output.is_absolute():
            sample_output = Path(args.root) / sample_output
        generate_sample(sample_output)
        args.sample_dir = str(sample_output)
    if args.command in {"process", "update"}:
        service = _service(args)
        service.ensure_ready()
        if args.command == "update":
            payload: dict[str, Any] = {}
            if args.ratio is not None:
                payload["correction_ratio"] = args.ratio
            if args.ratio_semitones is not None:
                payload["correction_semitones"] = args.ratio_semitones
            if args.target_f0 is not None:
                payload["target_f0_hz"] = args.target_f0
            if args.tolerance is not None:
                payload["pitch_tolerance_semitones"] = args.tolerance
            if args.duration is not None:
                payload["target_duration_seconds"] = args.duration
            if args.disable:
                payload["correction_enabled"] = False
            if args.reset:
                payload["reset_correction"] = True
            result = service.update_note(args.note_id, payload)
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(
                json.dumps(
                    service.result_summary(),
                    ensure_ascii=False,
                    indent=2,
                )
            )
        return 0
    if args.command == "serve":
        service = _service(args)
        application = create_app(service)
        application.run(
            host=args.host,
            port=args.port,
            debug=args.debug,
            use_reloader=False,
        )
        return 0
    return 2
