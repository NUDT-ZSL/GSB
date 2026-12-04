#!/usr/bin/env python3
"""Command-line entry point for the offline source-index adjudication kernel."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any

from adjudicator.engine import adjudicate
from adjudicator.generator import DEFAULT_SEED, generate_dataset
from adjudicator.parser import load_json, parse_documents
from adjudicator.query import query_catalog
from adjudicator.store import SnapshotStore, verify_snapshot_integrity, write_result
from adjudicator.verification import verify_reference


DEFAULT_DATA_DIR = Path("data")


def _emit(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _parse_from_args(args: argparse.Namespace):
    registrations = load_json(args.registrations)
    renewals = load_json(args.renewals)
    default_grace = args.grace_seconds
    if default_grace is None and isinstance(registrations, dict):
        raw = registrations.get("default_grace_seconds", registrations.get("grace_seconds"))
        if raw is not None:
            default_grace = int(raw)
    return parse_documents(
        registrations,
        renewals,
        default_grace_seconds=default_grace,
    )


def _adjudicate_args(args: argparse.Namespace) -> tuple[dict[str, Any], Any]:
    parsed = _parse_from_args(args)
    result = adjudicate(parsed)
    return result, parsed


def _write_json_file(path: str | Path, value: Any) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def command_generate(args: argparse.Namespace) -> int:
    summary = generate_dataset(args.out_dir, seed=args.seed)
    _emit(summary)
    return 0


def command_run(args: argparse.Namespace) -> int:
    result, _parsed = _adjudicate_args(args)
    if args.report:
        _write_json_file(args.report, result)
    if args.db:
        write_result(args.db, result, reset=True)
    snapshot_count = len(result["snapshots"])
    summary = {
        "ok": True,
        "clock": result["clock"],
        "latest_directory_version": result["latest_directory_version"],
        "snapshot_count": snapshot_count,
        "valid_instances": len(result["inputs"]["instances"]),
        "renewal_events": len(result["inputs"]["renewals"]),
        "validation_error_count": len(result["inputs"]["validation_errors"])
        + len(result["validation_errors"]),
        "report": str(args.report) if args.report else None,
        "database": str(args.db) if args.db else None,
    }
    if args.detail:
        summary["leases"] = {
            instance_id: {
                "final_lease_state": lease["final_lease_state"],
                "final_expires_at": lease["final_expires_at"],
                "final_version_lagging": lease["final_version_lagging"],
                "final_exclusion_reason": lease["final_exclusion_reason"],
            }
            for instance_id, lease in result["leases"].items()
        }
    _emit(summary)
    return 0


def command_verify(args: argparse.Namespace) -> int:
    result, parsed = _adjudicate_args(args)
    verification = verify_reference(parsed, main_result=result)
    if args.db:
        write_result(args.db, result, reset=True)
        with SnapshotStore(args.db) as store:
            integrity = verify_snapshot_integrity(store)
        verification["snapshot_integrity"] = {
            "ok": not integrity,
            "problems": integrity,
        }
        if integrity:
            verification["ok"] = False
            verification["difference_count"] += len(integrity)
    if args.report:
        _write_json_file(args.report, verification)
    _emit(verification)
    return 0 if verification["ok"] else 1


def command_query(args: argparse.Namespace) -> int:
    result = query_catalog(
        args.db,
        args.start,
        args.end,
        args.directory_version,
        org_id=args.org,
    )
    _emit(result)
    return 0 if result["hit"] else 3


def command_snapshot(args: argparse.Namespace) -> int:
    with SnapshotStore(args.db) as store:
        snapshot = store.snapshot_at(args.directory_version, org_id=args.org)
        if snapshot is None:
            _emit(
                {
                    "status": "invalid_directory_version",
                    "directory_version": args.directory_version,
                    "message": "请求的目录版本不存在",
                }
            )
            return 3
        if args.org:
            snapshot["isolation"] = store.isolation_rows(
                args.directory_version, args.org
            )
            snapshot["fallback_provenance"] = store.fallback_row(
                args.directory_version, args.org
            )
            snapshot["versions_for_org"] = store.versions_for_org(args.org)
        _emit(snapshot)
        return 0


def command_demo(args: argparse.Namespace) -> int:
    data_dir = Path(args.out_dir)
    generate_dataset(data_dir, seed=args.seed)
    run_args = argparse.Namespace(
        registrations=str(data_dir / "registrations.json"),
        renewals=str(data_dir / "renewals.json"),
        grace_seconds=None,
        db=str(data_dir / "directory.db"),
        report=str(data_dir / "adjudication.json"),
        keep_db=False,
        detail=True,
    )
    run_code = command_run(run_args)
    if run_code != 0:
        return run_code
    verify_args = argparse.Namespace(
        registrations=run_args.registrations,
        renewals=run_args.renewals,
        grace_seconds=None,
        db=None,
        report=str(data_dir / "verification.json"),
        detail=False,
    )
    verify_code = command_verify(verify_args)
    if verify_code != 0:
        return verify_code
    query_file = load_json(data_dir / "queries.json")
    with SnapshotStore(data_dir / "directory.db") as store:
        integrity_problems = verify_snapshot_integrity(store)
    query_results = []
    for query in query_file["queries"]:
        result = query_catalog(
            data_dir / "directory.db",
            query["query_start"],
            query["query_end"],
            query["directory_version"],
        )
        query_results.append(
            {
                "name": query["name"],
                "ok": result["hit"] == query["expected_hit"]
                and (
                    result.get("routed_entry") or {}
                ).get("instance_id")
                == query["expected_instance_id"],
                "result": {
                    "status": result["status"],
                    "directory_version": result["directory_version"],
                    "instance_id": (result.get("routed_entry") or {}).get("instance_id"),
                },
            }
        )
    all_queries_ok = all(item["ok"] for item in query_results) and not integrity_problems
    _emit(
        {
            "ok": all_queries_ok,
            "data_dir": str(data_dir),
            "database": str(data_dir / "directory.db"),
            "snapshot_integrity": {
                "ok": not integrity_problems,
                "problems": integrity_problems,
            },
            "queries": query_results,
        }
    )
    return 0 if all_queries_ok else 1


def _add_input_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--registrations",
        default=str(DEFAULT_DATA_DIR / "registrations.json"),
    )
    parser.add_argument(
        "--renewals",
        default=str(DEFAULT_DATA_DIR / "renewals.json"),
    )
    parser.add_argument("--grace-seconds", type=int, default=None)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="离线艺术品来源索引租约裁决内核",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate_parser = subparsers.add_parser("generate", help="生成固定种子样本与真值")
    generate_parser.add_argument("--out-dir", default=str(DEFAULT_DATA_DIR))
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.set_defaults(handler=command_generate)

    run_parser = subparsers.add_parser("run", help="运行主裁决流程并写入 SQLite")
    _add_input_arguments(run_parser)
    run_parser.add_argument("--db", default=str(DEFAULT_DATA_DIR / "directory.db"))
    run_parser.add_argument(
        "--report", default=str(DEFAULT_DATA_DIR / "adjudication.json")
    )
    run_parser.add_argument("--keep-db", action="store_true")
    run_parser.add_argument("--detail", action="store_true")
    run_parser.set_defaults(handler=command_run)

    verify_parser = subparsers.add_parser(
        "verify", help="用独立参考计算器逐入口比对，分歧时退出码为 1"
    )
    _add_input_arguments(verify_parser)
    verify_parser.add_argument(
        "--db", default=str(DEFAULT_DATA_DIR / "directory.db")
    )
    verify_parser.add_argument(
        "--report", default=str(DEFAULT_DATA_DIR / "verification.json")
    )
    verify_parser.add_argument("--detail", action="store_true")
    verify_parser.set_defaults(handler=command_verify)

    query_parser = subparsers.add_parser(
        "query", help="按目录版本查询覆盖查询时间段的最高版本入口"
    )
    query_parser.add_argument("--db", default=str(DEFAULT_DATA_DIR / "directory.db"))
    query_parser.add_argument("--start", required=True)
    query_parser.add_argument("--end", required=True)
    query_parser.add_argument("--directory-version", type=int, required=True)
    query_parser.add_argument("--org", default=None)
    query_parser.set_defaults(handler=command_query)

    snapshot_parser = subparsers.add_parser(
        "snapshot", help="按机构与目录版本精确回看入口来源、隔离归因与回退凭据"
    )
    snapshot_parser.add_argument("--db", default=str(DEFAULT_DATA_DIR / "directory.db"))
    snapshot_parser.add_argument("--directory-version", type=int, required=True)
    snapshot_parser.add_argument("--org", required=False)
    snapshot_parser.set_defaults(handler=command_snapshot)

    demo_parser = subparsers.add_parser("demo", help="生成、裁决、独立验证并核对查询")
    demo_parser.add_argument("--out-dir", default=str(DEFAULT_DATA_DIR))
    demo_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo_parser.set_defaults(handler=command_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args = argparse.Namespace(
            command="demo",
            out_dir=str(DEFAULT_DATA_DIR),
            seed=DEFAULT_SEED,
            handler=command_demo,
        )
    try:
        return int(args.handler(args))
    except FileNotFoundError as exc:
        _emit({"ok": False, "error": "file_not_found", "message": str(exc)})
        return 2
    except (ValueError, KeyError, sqlite3.Error) as exc:
        _emit({"ok": False, "error": type(exc).__name__, "message": str(exc)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
