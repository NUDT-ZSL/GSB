from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .engine import evaluate_project, load_project
from .generator import build_project, dump_project
from .storage import query_database, verify_database, write_database


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _print_json(value: Any, *, compact: bool = False) -> None:
    if compact:
        print(
            json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    else:
        print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _generate(args: argparse.Namespace) -> int:
    output = Path(
        args.output or f"samples/berth_project_seed_{args.seed}.json"
    )
    project = build_project(args.seed)
    text = dump_project(project)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(output)
    _print_json(
        {
            "action": "generate",
            "seed": args.seed,
            "output": str(output.resolve()),
            "project_id": project["project_id"],
            "fingerprint": project["fingerprint"],
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "bytes": len(text.encode("utf-8")),
            "request_count": len(project["requests"]),
            "event_count": len(project["events"]),
            "scenario_tags": project["scenario_tags"],
        },
        compact=args.compact,
    )
    return 0


def _recompute(args: argparse.Namespace) -> int:
    project = load_project(args.project)
    report = evaluate_project(project)
    database_info = write_database(args.db, report)
    readback = verify_database(args.db, report)
    report["database"] = {
        **database_info,
        "readback": readback,
    }
    report["database_consistency"] = readback
    report_path = Path(args.report)
    _write_json(report_path, report)
    summary = {
        "action": "recompute",
        "project": report["project"],
        "summary": report["summary"],
        "report": str(report_path.resolve()),
        "database": database_info,
        "database_consistency": {
            "ok": readback["ok"],
            "request_rows_consistent": readback["request_rows_consistent"],
            "segment_rows_consistent": readback["segment_rows_consistent"],
            "aggregate_consistent": readback["aggregate_consistent"],
            "match_consistent": readback["match_consistent"],
            "attribution_consistent": readback["attribution_consistent"],
            "terminal_assignment_consistent": readback[
                "terminal_assignment_consistent"
            ],
            "terminal_error_consistent": readback[
                "terminal_error_consistent"
            ],
        },
        "incremental_consistency": {
            "consistent": report["incremental_consistency"]["consistent"],
            "difference_count": report["incremental_consistency"][
                "difference_count"
            ],
            "full_segment_detail_count": report["incremental_consistency"][
                "full_segment_detail_count"
            ],
            "incremental_segment_detail_count": report[
                "incremental_consistency"
            ]["incremental_segment_detail_count"],
        },
        "reconciliation": {
            "ok": report["reconciliation"]["ok"],
            "check_count": len(report["reconciliation"]["checks"]),
        },
    }
    _print_json(summary, compact=args.compact)
    checks = (
        report["incremental_consistency"]["consistent"]
        and report["reconciliation"]["ok"]
        and readback["ok"]
    )
    return 0 if checks else 1


def _query(args: argparse.Namespace) -> int:
    result = query_database(
        args.db,
        terminal_id=args.terminal,
        area_id=args.area,
        from_ms=args.from_ms,
        to_ms=args.to_ms,
        request_id=args.request_id,
    )
    _print_json(result, compact=args.compact)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m harbor_ops",
        description="离线泊位作业子网复算、超时归因与 SQLite 查询",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="用固定种子生成边界工程样本"
    )
    generate.add_argument("--seed", type=int, default=20261130)
    generate.add_argument(
        "--output",
        default=None,
    )
    generate.add_argument("--compact", action="store_true")
    generate.set_defaults(handler=_generate)

    recompute = subparsers.add_parser(
        "recompute", help="全量复算、增量核对并写入 SQLite"
    )
    recompute.add_argument(
        "--project",
        default="samples/berth_project_seed_20261130.json",
    )
    recompute.add_argument(
        "--db", default="artifacts/harbor_ops.sqlite3"
    )
    recompute.add_argument(
        "--report", default="artifacts/recompute_report.json"
    )
    recompute.add_argument("--compact", action="store_true")
    recompute.set_defaults(handler=_recompute)

    query = subparsers.add_parser(
        "query", help="以只读方式查询请求、匹配依据、链段明细与归因"
    )
    query.add_argument("--db", default="artifacts/harbor_ops.sqlite3")
    query.add_argument("--terminal")
    query.add_argument("--area")
    query.add_argument("--from-ms", type=int)
    query.add_argument("--to-ms", type=int)
    query.add_argument("--request-id")
    query.add_argument("--compact", action="store_true")
    query.set_defaults(handler=_query)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (
        FileNotFoundError,
        ValueError,
        json.JSONDecodeError,
        sqlite3.Error,
    ) as exc:
        print(
            json.dumps(
                {"error": type(exc).__name__, "message": str(exc)},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2
