"""Command-line entry points for generation, analysis, validation, and serving."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .constants import DEFAULT_SEED
from .pipeline import analyze_project, validate_project, verify_remix
from .project import generate_project
from .service import DEFAULT_PROJECT_DIR, create_app


def _print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _add_project_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--project",
        default=str(DEFAULT_PROJECT_DIR),
        help="local project directory (default: projects/fixed_seed)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audiobook-mastering",
        description="Deterministic audiobook dialogue/music mastering diagnostics",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate a fixed-seed project")
    _add_project_argument(generate)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--chapters", type=int, default=5)
    generate.add_argument("--sample-rate", type=int, default=16_000)
    generate.add_argument("--force", action="store_true")
    generate.add_argument("--analyze", action="store_true")

    analyze = subparsers.add_parser("analyze", help="recompute gates, masks, gains, and master")
    _add_project_argument(analyze)

    verify = subparsers.add_parser(
        "verify-remix", help="edit a pause and compare local vs full remix"
    )
    _add_project_argument(verify)
    verify.add_argument("--chapter", default="ch05")
    verify.add_argument("--pause", default=None)
    verify.add_argument("--delta", type=float, default=0.08)

    demo = subparsers.add_parser(
        "demo", help="generate fresh, analyze, then verify an incremental remix"
    )
    _add_project_argument(demo)
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--chapters", type=int, default=5)
    demo.add_argument("--force", action="store_true")

    validate = subparsers.add_parser("validate", help="run acceptance checks")
    _add_project_argument(validate)

    serve = subparsers.add_parser("serve", help="start the local Flask diagnostics UI")
    _add_project_argument(serve)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=5000)
    serve.add_argument("--debug", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    project = Path(args.project)
    if args.command == "generate":
        manifest_path = generate_project(
            project,
            seed=args.seed,
            num_chapters=args.chapters,
            sample_rate=args.sample_rate,
            force=args.force,
        )
        result = {"manifest": str(manifest_path)}
        if args.analyze:
            analysis = analyze_project(project)
            result["analysis"] = {
                "all_passed": analysis["all_passed"],
                "failed_chapters": analysis["failed_chapters"],
                "master_path": analysis["master"]["path"],
            }
        _print_json(result)
        return 0

    if args.command == "analyze":
        analysis = analyze_project(project)
        _print_json(
            {
                "all_passed": analysis["all_passed"],
                "failed_chapters": analysis["failed_chapters"],
                "master": analysis["master"],
                "chapters": [
                    {
                        "id": chapter["id"],
                        "branch": chapter["branch"],
                        "passed": chapter["stats"]["passed"],
                        "dialogue_dbfs": chapter["stats"]["dialogue_loudness_dbfs"],
                        "accompaniment_dbfs": chapter["stats"][
                            "accompaniment_level_dbfs"
                        ],
                    }
                    for chapter in analysis["chapters"]
                ],
            }
        )
        return 0 if analysis["all_passed"] else 2

    if args.command == "verify-remix":
        report = verify_remix(
            project,
            chapter_id=args.chapter,
            pause_id=args.pause,
            delta_s=args.delta,
        )
        _print_json(report)
        return 0 if report["verified"] else 2

    if args.command == "demo":
        generate_project(
            project,
            seed=args.seed,
            num_chapters=args.chapters,
            force=args.force,
        )
        analysis = analyze_project(project)
        report = verify_remix(project)
        _print_json(
            {
                "project": str(project.resolve()),
                "all_passed": analysis["all_passed"],
                "failed_chapters": analysis["failed_chapters"],
                "remix_verified": report["verified"],
                "remix_conclusion": report["conclusion"],
                "ui": "python -m audiobook_mastering serve --project "
                + str(project),
            }
        )
        return 0 if analysis["all_passed"] and report["verified"] else 2

    if args.command == "validate":
        report = validate_project(project)
        _print_json(report)
        return 0 if report["checks"]["passed"] else 2

    if args.command == "serve":
        application = create_app(project)
        application.run(
            host=args.host,
            port=args.port,
            debug=bool(args.debug),
            use_reloader=False,
        )
        return 0

    return 1
