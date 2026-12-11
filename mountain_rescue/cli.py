from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .demo import write_demo_batch
from .pipeline import generate_batch
from .storage import direction_record, review_rows
from .verify import verify_batch


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _generate(args: argparse.Namespace) -> int:
    progress = None if args.quiet else (lambda message: print(message, file=sys.stderr))
    manifest = generate_batch(
        args.input,
        args.out,
        db_path=args.db,
        progress=progress,
    )
    if not args.quiet:
        _print_json(
            {
                "run_id": manifest["run_id"],
                "task_count": manifest["task_count"],
                "direction_count": manifest["direction_count"],
                "alternative_count": manifest["alternative_count"],
                "regenerated_count": manifest["regenerated_count"],
                "resources": manifest["resources"],
                "manifest": str(Path(args.out) / "manifest.json"),
                "database": manifest["review_database"],
            }
        )
    return 0


def _review(args: argparse.Namespace) -> int:
    rows = review_rows(
        args.db,
        task_id=args.task,
        direction_id=args.direction,
        run_id=args.run_id,
    )
    _print_json(rows)
    return 0 if rows else 2


def _direction(args: argparse.Namespace) -> int:
    record = direction_record(args.db, args.task, args.direction, run_id=args.run_id)
    if record is None:
        print("direction not found", file=sys.stderr)
        return 2
    _print_json(record)
    return 0


def _verify(args: argparse.Namespace) -> int:
    report = verify_batch(args.input, args.out, report_path=args.report)
    if args.json:
        _print_json(report)
    else:
        for check in report["checks"]:
            marker = "PASS" if check["ok"] else "FAIL"
            print(
                f"[{marker}] {check['check_id']}: value={check['value']} "
                f"limit={check['limit']}"
            )
            for detail in check["details"][:5]:
                print(f"       {detail}")
        print(f"overall: {'PASS' if report['ok'] else 'FAIL'}")
    return 0 if report["ok"] else 1


def _demo(args: argparse.Namespace) -> int:
    write_demo_batch(
        args.path,
        task_count=args.tasks,
        directions_per_task=args.directions,
        inject_anomalies=args.anomalies,
        width=args.width,
        height=args.height,
    )
    print(str(Path(args.path).resolve()))
    return 0


def _benchmark(args: argparse.Namespace) -> int:
    output_root = Path(args.out)
    output_root.mkdir(parents=True, exist_ok=True)
    input_path = output_root / "input.json"
    write_demo_batch(
        input_path,
        task_count=args.tasks,
        directions_per_task=args.directions,
        inject_anomalies=args.anomalies,
        width=args.width,
        height=args.height,
    )
    manifest = generate_batch(
        input_path,
        output_root,
        db_path=output_root / "review.sqlite",
        progress=None if args.quiet else (lambda message: print(message, file=sys.stderr)),
    )
    report = verify_batch(input_path, output_root, report_path=output_root / "verify.json")
    payload = {
        "manifest": str(output_root / "manifest.json"),
        "verify_report": str(output_root / "verify.json"),
        "direction_count": manifest["direction_count"],
        "elapsed_sec": manifest["resources"]["elapsed_sec"],
        "peak_rss_mib": manifest["resources"]["peak_rss_mib"],
        "resource_ok": manifest["resources"]["ok"],
        "verify_ok": report["ok"],
        "failed_checks": [
            check["check_id"] for check in report["checks"] if not check["ok"]
        ],
    }
    _print_json(payload)
    return 0 if manifest["resources"]["ok"] and report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mountain-rescue",
        description="Offline mountain-rescue reference-frame batch generator",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="process a batch input file or directory")
    generate.add_argument("--input", required=True)
    generate.add_argument("--out", required=True)
    generate.add_argument("--db", default=None)
    generate.add_argument("--quiet", action="store_true")
    generate.set_defaults(handler=_generate)

    review = subparsers.add_parser("review", help="query review items from SQLite")
    review.add_argument("--db", required=True)
    review.add_argument("--task", default=None)
    review.add_argument("--direction", default=None)
    review.add_argument("--run-id", default=None)
    review.set_defaults(handler=_review)

    direction = subparsers.add_parser(
        "direction", help="show one direction's environment text, versions and review data"
    )
    direction.add_argument("--db", required=True)
    direction.add_argument("--task", required=True)
    direction.add_argument("--direction", required=True)
    direction.add_argument("--run-id", default=None)
    direction.set_defaults(handler=_direction)

    verify = subparsers.add_parser("verify", help="measure acceptance metrics")
    verify.add_argument("--input", required=True)
    verify.add_argument("--out", required=True)
    verify.add_argument("--report", default=None)
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(handler=_verify)

    demo = subparsers.add_parser("demo", help="write a deterministic synthetic input batch")
    demo.add_argument("--path", required=True)
    demo.add_argument("--tasks", type=int, default=3)
    demo.add_argument("--directions", type=int, default=8)
    demo.add_argument("--width", type=int, default=1600)
    demo.add_argument("--height", type=int, default=900)
    demo.add_argument("--anomalies", action="store_true")
    demo.set_defaults(handler=_demo)

    benchmark = subparsers.add_parser(
        "benchmark", help="generate a synthetic batch, verify it, and report resources"
    )
    benchmark.add_argument("--out", required=True)
    benchmark.add_argument("--tasks", type=int, default=12)
    benchmark.add_argument("--directions", type=int, default=36)
    benchmark.add_argument("--width", type=int, default=1600)
    benchmark.add_argument("--height", type=int, default=900)
    benchmark.add_argument("--anomalies", action="store_true")
    benchmark.add_argument("--quiet", action="store_true")
    benchmark.set_defaults(handler=_benchmark)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))
