"""Command-line entry point for the local dictionary adjudication audit."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from . import SEED, SCHEMA_VERSION
from .attribution import build_all_comparisons
from .catalog import Catalog
from .engine import AdjudicationEngine
from .generator import generate_all, write_json
from .reference import run_reference
from .trajectory import TRAJECTORY_DB_NAME, TrajectoryStore
from .verification import verify_all

DEFAULT_STORAGE = "storage"


def run_adjudication(storage: str | Path = DEFAULT_STORAGE) -> dict[str, Any]:
    storage_path = Path(storage)
    output_dir = storage_path / "adjudication"
    output_dir.mkdir(parents=True, exist_ok=True)

    catalog = Catalog(storage_path)
    catalog_index = {
        "seed": catalog.seed,
        "column_index_by_version": {
            str(version_number): catalog.column_index[version_number]
            for version_number in sorted(catalog.column_index)
        },
        "partition_version_index": [
            {
                "partition_id": partition["partition_id"],
                "partition_name": partition["partition_name"],
                "dictionary_version": partition["dictionary_version"],
                "effective_at": partition["effective_at"],
                "retired_at": partition.get("retired_at"),
                "coverage": partition.get("coverage", {}),
                "reorganization": partition.get("reorganization"),
            }
            for partition in catalog.partitions
        ],
        "event_timeline": [
            {
                "event_id": event["event_id"],
                "event_type": event["event_type"],
                "occurred_at": event["occurred_at"],
                "before_version": event.get("before_version"),
                "after_version": event.get("after_version"),
            }
            for event in catalog.events
        ],
    }
    write_json(output_dir / "catalog_index.json", catalog_index)
    engine = AdjudicationEngine(catalog)
    cases = engine.run_all_cases()
    comparisons = build_all_comparisons(cases, catalog)

    error_cases = [case for case in cases if case["status"] == "ERROR"]
    category_counts: dict[str, int] = {}
    for comparison in comparisons:
        for item in comparison.get("attribution_items", []):
            category_counts[item["reason_category"]] = (
                category_counts.get(item["reason_category"], 0) + 1
            )

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "seed": catalog.seed,
        "storage_root": str(storage_path),
        "generated_inputs": [
            "dictionary_versions.json",
            "partitions.json",
            "events.json",
            "sessions.json",
            "queries.json",
            "partition_samples/",
        ],
        "summary": {
            "case_count": len(cases),
            "ok_count": len(cases) - len(error_cases),
            "error_count": len(error_cases),
            "error_codes": sorted({
                (case.get("error") or {}).get("code")
                for case in error_cases
                if (case.get("error") or {}).get("code")
            }),
            "comparison_count": len(comparisons),
            "attribution_count": sum(len(item.get("attribution_items", [])) for item in comparisons),
            "attribution_category_counts": category_counts,
        },
        "cases": cases,
        "comparisons": comparisons,
    }

    store = TrajectoryStore(storage_path, reset=True)
    try:
        store.record_report(
            report,
            seed=catalog.seed,
            report_path=str((output_dir / "adjudication_report.json").as_posix()),
        )
        report["persistence"] = {
            "database": TRAJECTORY_DB_NAME,
            "sqlite_tables": store.table_counts(),
            "replay_supported": True,
        }
    finally:
        store.close()

    write_json(output_dir / "adjudication_report.json", report)
    return report


def run_reference_report(storage: str | Path = DEFAULT_STORAGE) -> dict[str, Any]:
    reference_report = run_reference(storage)
    output_path = Path(storage) / "adjudication" / "reference_report.json"
    write_json(output_path, reference_report)
    return reference_report


def _print_summary(report: dict[str, Any]) -> None:
    summary = report["summary"]
    print(f"cases: {summary['case_count']} ok={summary['ok_count']} error={summary['error_count']}")
    print(f"error codes: {', '.join(summary['error_codes']) or 'none'}")
    print(f"comparisons: {summary['comparison_count']}; attribution items: {summary['attribution_count']}")
    for category, count in sorted(summary["attribution_category_counts"].items()):
        print(f"  {category}: {count}")


def cmd_generate(args: argparse.Namespace) -> int:
    manifest = generate_all(args.storage, seed=args.seed)
    print(f"generated {manifest['file_count']} deterministic files under {args.storage} "
          f"(seed={manifest['seed']})")
    print(f"manifest: {Path(args.storage) / 'generation_manifest.json'}")
    return 0


def cmd_adjudicate(args: argparse.Namespace) -> int:
    report = run_adjudication(args.storage)
    _print_summary(report)
    print(f"report: {Path(args.storage) / 'adjudication' / 'adjudication_report.json'}")
    print(f"trajectory: {Path(args.storage) / TRAJECTORY_DB_NAME}")
    return 0


def cmd_reference(args: argparse.Namespace) -> int:
    reference_report = run_reference_report(args.storage)
    print(f"reference cases: {len(reference_report['cases'])}; "
          f"comparisons: {len(reference_report['comparisons'])}")
    print(f"reference report: {Path(args.storage) / 'adjudication' / 'reference_report.json'}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    report = run_adjudication(args.storage)
    reference_report = run_reference_report(args.storage)
    verification = verify_all(
        args.storage,
        main_report=report,
        reference_report=reference_report,
        check_determinism=not args.skip_determinism,
    )
    print(f"verification ok={verification['ok']} mismatches={verification['mismatch_count']}")
    for check in verification["checks"]:
        print(f"  [{'PASS' if check['ok'] else 'FAIL'}] {check['name']}")
    if not verification["ok"]:
        for mismatch in verification["mismatches"][:20]:
            print(f"  MISMATCH {mismatch['check']} @ {mismatch['location']}: "
                  f"expected={mismatch['expected']!r} actual={mismatch['actual']!r}")
        return 1
    print(f"verification report: {Path(args.storage) / 'adjudication' / 'verification_report.json'}")
    return 0


def cmd_all(args: argparse.Namespace) -> int:
    generate_all(args.storage, seed=args.seed)
    report = run_adjudication(args.storage)
    reference_report = run_reference_report(args.storage)
    verification = verify_all(
        args.storage,
        main_report=report,
        reference_report=reference_report,
        check_determinism=not args.skip_determinism,
    )
    _print_summary(report)
    print(f"verification ok={verification['ok']} mismatches={verification['mismatch_count']}")
    for check in verification["checks"]:
        print(f"  [{'PASS' if check['ok'] else 'FAIL'}] {check['name']}")
    if not verification["ok"]:
        for mismatch in verification["mismatches"][:30]:
            print(f"  MISMATCH {mismatch['check']} @ {mismatch['location']}: "
                  f"expected={mismatch['expected']!r} actual={mismatch['actual']!r}")
        return 1
    print("all acceptance checks passed")
    print(f"reports under: {Path(args.storage) / 'adjudication'}")
    return 0


def cmd_replay(args: argparse.Namespace) -> int:
    store = TrajectoryStore(args.storage, reset=False)
    try:
        if args.session and args.version is not None:
            replay = store.replay_session(args.session, args.version)
            output_name = f"replay_{args.session}_v{args.version}.json"
            scope = f"session:{args.session}:v{args.version}"
        else:
            replay = store.replay_all()
            output_name = "replay_report.json"
            scope = "ALL"
        output_path = Path(args.storage) / "adjudication" / output_name
        write_json(output_path, replay)
        store.record_replay(scope, replay, match=True, session_id=args.session,
                            bound_version=args.version)
        print(f"replayed {len(replay.get('cases', []))} cases and "
              f"{len(replay.get('comparisons', []))} comparisons from {scope}")
        print(f"replay output: {output_path}")
        return 0
    finally:
        store.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_audit.py",
        description="本地字典版本绑定、分区可见性裁决与差异归因轨迹系统",
    )
    parser.add_argument("--storage", default=DEFAULT_STORAGE, help="工作区 storage 目录")
    parser.add_argument("--seed", type=int, default=SEED, help="确定性样本整数种子")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="生成确定性样本与真值")
    generate_parser.set_defaults(func=cmd_generate)

    adjudicate_parser = subparsers.add_parser("adjudicate", help="执行主裁决并写 SQLite 轨迹")
    adjudicate_parser.set_defaults(func=cmd_adjudicate)

    reference_parser = subparsers.add_parser("reference", help="运行独立参考判定器")
    reference_parser.set_defaults(func=cmd_reference)

    verify_parser = subparsers.add_parser("verify", help="生成真值/参考/回放全量验收")
    verify_parser.add_argument("--skip-determinism", action="store_true")
    verify_parser.set_defaults(func=cmd_verify)

    all_parser = subparsers.add_parser("all", help="生成、裁决、参考比对与回放验收")
    all_parser.add_argument("--skip-determinism", action="store_true")
    all_parser.set_defaults(func=cmd_all)

    replay_parser = subparsers.add_parser("replay", help="按会话标识和字典版本回放轨迹")
    replay_parser.add_argument("--session", help="会话标识，例如 S_Q1_V1")
    replay_parser.add_argument("--version", type=int, help="绑定字典版本号，例如 1")
    replay_parser.set_defaults(func=cmd_replay)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
