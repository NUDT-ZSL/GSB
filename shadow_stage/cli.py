"""Command-line interface for generation, recording and the demo."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from .demo import DemoSession, format_path, repl, run_command
from .generator import canonical_json, generate_and_write, generate_sample, sample_digest
from .runner import run_sample


def _json_print(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2))


def _cmd_generate(args: argparse.Namespace) -> int:
    if args.all:
        pairs = [
            (20261206, "sample_a"),
            (20261207, "sample_b"),
        ]
    else:
        name = args.name or f"sample_{args.seed}"
        pairs = [(args.seed, name)]

    generated: list[dict[str, Any]] = []
    for index, (seed, name) in enumerate(pairs):
        if args.all:
            output = Path(args.output_dir) / f"{name}.json"
        elif args.output is not None:
            output = Path(args.output)
        else:
            output = Path("samples") / f"{name}.json"
        sample = generate_and_write(seed, output, name=name)
        generated.append(
            {
                "path": str(output),
                "name": sample["name"],
                "seed": sample["seed"],
                "digest": sample_digest(sample),
                "tasks": [task["id"] for task in sample["tasks"]],
            }
        )
    _json_print({"generated": generated})
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    if args.sample:
        sample_path = Path(args.sample)
        sample = json.loads(sample_path.read_text(encoding="utf-8"))
    else:
        sample = generate_sample(args.seed, args.name)
        if args.write_sample:
            generate_and_write(args.seed, args.write_sample, name=args.name)
            sample_path = Path(args.write_sample)
        else:
            sample_path = None
    output = args.output
    if output is None:
        stem = args.name or (sample_path.stem if sample_path else f"seed-{args.seed}")
        output = Path(args.output_dir) / f"{stem}.record.json"
    record = run_sample(sample, output_path=output)
    _json_print(
        {
            "record": str(output),
            "sample": record["sample"],
            "summary": record["summary"],
        }
    )
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    records = []
    for label, path in (("sample_a", args.sample_a), ("sample_b", args.sample_b)):
        record = run_sample(json.loads(Path(path).read_text(encoding="utf-8")))
        records.append(
            {
                "label": label,
                "path": str(path),
                "sample": record["sample"],
                "summary": record["summary"],
                "tasks": [
                    {
                        "task_id": task["task_id"],
                        "status": task["initial_path"]["status"],
                        "classification": task["initial_path"]["classification"],
                        "points": task["initial_path"]["point_count"],
                        "attribution_sources": [
                            item["source_id"]
                            for item in task["initial_path"]["attributions"]
                        ],
                    }
                    for task in record["tasks"]
                ],
            }
        )
    comparison = {
        "samples": records,
        "same_digest": records[0]["sample"]["digest"] == records[1]["sample"]["digest"],
    }
    if args.output:
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(canonical_json(comparison), encoding="utf-8")
    _json_print(comparison)
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    if args.sample:
        session = DemoSession.from_file(args.sample)
    else:
        sample = generate_sample(args.seed, "interactive")
        session = DemoSession(sample)
    if args.time is not None:
        session.advance_to(args.time)

    if args.script:
        for command in args.script.replace("\n", ";").split(";"):
            command = command.strip()
            if not command:
                continue
            keep_going, value = run_command(session, command)
            if not keep_going:
                break
            if isinstance(value, str):
                if value:
                    print(value)
            else:
                _json_print(value)
        return 0

    if args.once:
        _json_print(session.summary())
        print(format_path(session.plan(args.task)))
        if args.json:
            _json_print(session.plan(args.task).as_dict())
        return 0

    repl(session)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shadow-stage",
        description="Deterministic, time-aware stage rehearsal path kernel.",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="create deterministic samples")
    generate.add_argument("--seed", type=int, default=20261206)
    generate.add_argument("--name")
    generate.add_argument("--output")
    generate.add_argument("--output-dir", default="samples")
    generate.add_argument(
        "--all",
        action="store_true",
        help="generate samples/sample_a.json and samples/sample_b.json",
    )
    generate.set_defaults(handler=_cmd_generate)

    run = subparsers.add_parser("run", help="plan all tasks and write a local record")
    run.add_argument("--sample")
    run.add_argument("--seed", type=int, default=20261206)
    run.add_argument("--name")
    run.add_argument("--write-sample")
    run.add_argument("--output")
    run.add_argument("--output-dir", default="records")
    run.set_defaults(handler=_cmd_run)

    compare = subparsers.add_parser("compare", help="run two samples and compare summaries")
    compare.add_argument("--sample-a", required=True)
    compare.add_argument("--sample-b", required=True)
    compare.add_argument("--output", help="optional record path for sample B")
    compare.set_defaults(handler=_cmd_compare)

    demo = subparsers.add_parser("demo", help="interactive rehearsal and time playback")
    demo.add_argument("--sample")
    demo.add_argument("--seed", type=int, default=20261206)
    demo.add_argument("--time", type=int)
    demo.add_argument("--task")
    demo.add_argument("--script", help="semicolon/newline separated demo commands")
    demo.add_argument("--once", action="store_true", help="print one snapshot and exit")
    demo.add_argument("--json", action="store_true", help="include machine-readable path in --once mode")
    demo.set_defaults(handler=_cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        return int(args.handler(args))
    except (FileNotFoundError, KeyError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}")
        return 2

