from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import jsonschema

from .engine import analyze, analyze_with_state, compare_with_full
from .snapshot import SnapshotStore
from .validation import SCHEMA_DIR


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m rental_selector",
        description="Select affected tests, schedule batches, and produce a release admission report.",
    )
    parser.add_argument("--diff", default="data/diff.json", help="normalized or raw commit diff JSON")
    parser.add_argument("--graph", default="data/graph.json", help="module and test dependency graph JSON")
    parser.add_argument("--pipeline", default="data/pipeline.json", help="local pipeline configuration JSON")
    parser.add_argument("--history", default="data/history.json", help="recent test failure history JSON")
    parser.add_argument(
        "--snapshot",
        default="artifacts/selector-snapshot.sqlite",
        help="SQLite file used for dependency snapshots and admission reports",
    )
    parser.add_argument(
        "--output",
        default="artifacts/admission-report.json",
        help="admission report JSON output path",
    )
    parser.add_argument(
        "--incremental",
        action="store_true",
        help="reuse the latest SQLite selection state and recompute only invalidated closures/tests",
    )
    parser.add_argument(
        "--verify-full",
        action="store_true",
        help="audit an incremental result against a from-scratch calculation",
    )
    parser.add_argument("--now", help="override the report clock with an ISO-8601 timestamp")
    parser.add_argument(
        "--fail-on-blocked",
        action="store_true",
        help="exit with status 2 when the admission conclusion is blocked",
    )
    parser.add_argument("--quiet", action="store_true", help="suppress the terminal summary")
    return parser


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    temporary.replace(path)


def _validate_report(report: dict[str, Any]) -> list[str]:
    with (SCHEMA_DIR / "report.schema.json").open("r", encoding="utf-8") as handle:
        schema = json.load(handle)
    validator = jsonschema.Draft202012Validator(schema)
    return [
        f"{'/'.join(str(part) for part in error.absolute_path) or '$'}: {error.message}"
        for error in sorted(
            validator.iter_errors(report),
            key=lambda error: tuple(str(part) for part in error.absolute_path),
        )
    ]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    store = SnapshotStore(args.snapshot)
    previous = store.latest() if args.incremental else None

    report, state = analyze_with_state(
        args.diff,
        args.graph,
        args.pipeline,
        args.history,
        now=args.now,
        previous_state=previous,
    )
    if previous is not None:
        report.setdefault("incremental", {})["previous_snapshot_id"] = previous["snapshot_id"]

    if args.verify_full and report.get("incremental", {}).get("mode") == "incremental":
        full_report = analyze(
            args.diff,
            args.graph,
            args.pipeline,
            args.history,
            now=args.now,
        )
        verification = compare_with_full(report, full_report)
        report["incremental"]["verification"] = verification
        if not verification["matches_full"]:
            report["decision"]["blocking_reasons"].append(
                {
                    "severity": "blocking",
                    "code": "incremental_full_mismatch",
                    "message": "incremental selection does not match a from-scratch calculation",
                    "source": "incremental",
                    "details": verification,
                }
            )
            report["decision"]["basis"].append(
                {
                    "code": "incremental_equivalence",
                    "result": "fail",
                    "blocking": True,
                    "summary": "incremental and full selection fingerprints differ",
                }
            )
            report["conclusion"] = "blocked"
            report["conclusion_label"] = "阻塞"
        else:
            report["decision"]["basis"].append(
                {
                    "code": "incremental_equivalence",
                    "result": "pass",
                    "blocking": False,
                    "summary": "incremental and full selection fingerprints match",
                }
            )

    report_errors = _validate_report(report)
    report["report_schema_validation"] = {
        "valid": not report_errors,
        "errors": report_errors,
    }

    snapshot_id = store.save(
        report,
        state,
        pipeline=state.get("pipeline", {}),
        history=state.get("history", {"failures": []}),
        incremental=report.get("incremental", {}).get("mode") == "incremental",
    )
    report["snapshot"] = {
        "sqlite_path": str(Path(args.snapshot)),
        "snapshot_id": snapshot_id,
    }
    if report_errors:
        report["report_schema_validation"]["errors"] = report_errors
    _write_json(Path(args.output), report)

    if not args.quiet:
        print(
            f"conclusion={report['conclusion']} ({report['conclusion_label']}); "
            f"affected_tests={len(report['selection']['affected_test_ids'])}; "
            f"regression_tests={len(report['selection']['regression_test_ids'])}; "
            f"batches={report['scheduling'].get('batch_count', 0)}; "
            f"snapshot_id={snapshot_id}; report={args.output}"
        )
        if report_errors:
            print("report schema validation failed:", file=sys.stderr)
            for error in report_errors:
                print(f"  {error}", file=sys.stderr)
    if report_errors:
        return 1
    if args.fail_on_blocked and report["conclusion"] == "blocked":
        return 2
    return 0
