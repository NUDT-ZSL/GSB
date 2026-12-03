"""Command-line entry point for the lecture revision merger."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from . import __version__
from .data import InputError, load_dataset
from .evaluate import evaluate_dataset
from .formula import analyze_formula
from .lineage import build_lineage
from .merge import merge_lecture
from .storage import (
    current_run_id,
    open_database,
    persist_run,
    query_assignment_history,
    query_conflicts,
    query_group,
    query_low_confidence,
    query_paragraph,
    query_stats,
)


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False))


def _write_json(path: str | Path, value: Any) -> None:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _analysis(args: argparse.Namespace) -> tuple[Any, list[Any], list[Any]]:
    dataset = load_dataset(args.input, getattr(args, "annotations", None))
    results = [
        merge_lecture(
            lecture,
            merge_threshold=args.merge_threshold,
            support_floor=args.support_floor,
        )
        for lecture in dataset.lectures
    ]
    lineages = [build_lineage(result.lecture, result) for result in results]
    return dataset, results, lineages


def command_build(args: argparse.Namespace) -> int:
    try:
        dataset, results, lineages = _analysis(args)
    except InputError as exc:
        print(f"输入错误: {exc}", file=sys.stderr)
        return 2
    connection = open_database(args.db, replace=args.replace)
    try:
        report = persist_run(
            connection,
            dataset=dataset,
            merge_results=results,
            lineages=lineages,
            merge_threshold=args.merge_threshold,
            support_floor=args.support_floor,
            input_path=str(args.input),
        )
    finally:
        connection.close()
    _write_json(args.report, report)
    stats = report["statistics"]
    print(f"run_id: {report['run_id']}")
    print(f"SQLite: {args.db}")
    print(f"报告: {args.report}")
    print(
        "分组: {groups}，差异(replacement/addition/conflict): "
        "{replacement}/{addition}/{conflict}，低置信组: {low}".format(
            groups=stats["group_count"],
            replacement=stats["difference_counts"]["replacement"],
            addition=stats["difference_counts"]["addition"],
            conflict=stats["difference_counts"]["conflict"],
            low=stats["low_confidence_group_count"],
        )
    )
    for check in stats["annotation_checks"]:
        grouping = check.get("grouping", {})
        variation = check.get("variation", {})
        print(
            "标注验收 {lecture}: pair-F1={f1:.3f}, exact={exact:.3f}, "
            "差异准确率={accuracy:.3f}".format(
                lecture=check["lecture_id"],
                f1=grouping.get("pair_f1", 0.0),
                exact=grouping.get("exact_group_accuracy", 0.0),
                accuracy=variation.get("accuracy", 0.0),
            )
        )
    for check in stats["signature_checks"]:
        print(
            "独立签名 {lecture}: agreement={rate:.3f} ({agreement}/{pairs})".format(
                lecture=check["lecture_id"],
                rate=check["agreement_rate"],
                agreement=check["agreement"],
                pairs=check["pair_count"],
            )
        )
    return 0


def command_query(args: argparse.Namespace) -> int:
    connection = open_database(args.db)
    try:
        if args.paragraph:
            result = query_paragraph(connection, args.paragraph)
        elif args.group:
            result = query_group(connection, args.group)
        elif args.history:
            result = query_assignment_history(connection, args.history)
        elif args.conflicts:
            result = query_conflicts(connection)
        elif args.low_confidence:
            result = query_low_confidence(connection)
        else:
            result = query_stats(connection)
    finally:
        connection.close()
    _print_json(result)
    return 0


def command_formula(args: argparse.Namespace) -> int:
    result = analyze_formula(args.latex)
    _print_json({
        "source": result.source,
        "normalized": result.normalized,
        "signature": result.signature,
        "shape_signature": result.shape_signature,
        "independent_signature": result.independent_signature,
        "signature_parts": result.signature_parts,
        "literal_values": result.literal_values,
        "parse_status": result.parse_status,
        "anomalies": result.anomalies,
        "ast": result.ast,
    })
    return 0


def command_evaluate(args: argparse.Namespace) -> int:
    try:
        dataset, results, _lineages = _analysis(args)
    except InputError as exc:
        print(f"输入错误: {exc}", file=sys.stderr)
        return 2
    evaluation = evaluate_dataset(dataset, results)
    _print_json(evaluation)
    return 0 if evaluation["passed"] else 1


def command_verify(args: argparse.Namespace) -> int:
    connection = open_database(args.db)
    try:
        run_id = current_run_id(connection)
        if run_id is None:
            _print_json({"passed": False, "error": "no current completed run"})
            return 1
        paragraph_count = connection.execute(
            "SELECT COUNT(*) AS count FROM paragraphs WHERE run_id = ?",
            (run_id,),
        ).fetchone()["count"]
        active_count = connection.execute(
            """
            SELECT COUNT(*) AS count FROM assignment_history
            WHERE run_id = ? AND is_active = 1
            """,
            (run_id,),
        ).fetchone()["count"]
        stale_active = connection.execute(
            """
            SELECT COUNT(*) AS count FROM assignment_history h
            JOIN runs r ON r.run_id = h.run_id
            WHERE h.is_active = 1 AND r.is_current = 0
            """
        ).fetchone()["count"]
        membership_count = connection.execute(
            """
            SELECT COUNT(*) AS count FROM group_members WHERE run_id = ?
            """,
            (run_id,),
        ).fetchone()["count"]
        evaluation_row = connection.execute(
            "SELECT * FROM evaluation_summary WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        evaluation = json.loads(evaluation_row["detail_json"])
        checks = {
            "every_paragraph_assigned_once": (
                paragraph_count == active_count == membership_count
            ),
            "no_stale_active_assignments": stale_active == 0,
            "annotations_passed": bool(evaluation["passed"]),
            "independent_signatures_agree": all(
                check["agreement_rate"] >= 0.99
                for check in evaluation["signature_checks"]
            ),
        }
        passed = all(checks.values())
        _print_json({
            "run_id": run_id,
            "passed": passed,
            "checks": checks,
            "paragraph_count": paragraph_count,
            "active_assignment_count": active_count,
            "group_membership_count": membership_count,
            "stale_active_assignment_count": stale_active,
            "evaluation": evaluation,
        })
        return 0 if passed else 1
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="讲义多版本段落归并、差异分类与 SQLite 回溯工具"
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    build = subparsers.add_parser("build", help="执行归并并写入 SQLite/报告")
    build.add_argument("--input", required=True, help="讲义 JSON 文件或目录")
    build.add_argument("--annotations", help="独立人工标注 JSON")
    build.add_argument("--db", default="out/lecture_merge.db")
    build.add_argument("--report", default="out/merge_report.json")
    build.add_argument(
        "--replace", action="store_true", help="删除既有数据库后重建"
    )
    build.add_argument("--merge-threshold", type=float, default=0.50)
    build.add_argument("--support-floor", type=float, default=0.28)
    build.set_defaults(handler=command_build)

    query = subparsers.add_parser("query", help="按当前运行查询回溯")
    query.add_argument("--db", default="out/lecture_merge.db")
    selection = query.add_mutually_exclusive_group()
    selection.add_argument("--paragraph", help="段落 ID")
    selection.add_argument("--group", help="分组 ID")
    selection.add_argument("--history", help="显示某段落跨运行归属历史")
    selection.add_argument("--conflicts", action="store_true", help="待审冲突清单")
    selection.add_argument(
        "--low-confidence", action="store_true", help="低置信归并清单"
    )
    selection.add_argument("--stats", action="store_true", help="差异与异常统计")
    query.set_defaults(handler=command_query)

    formula = subparsers.add_parser("formula", help="查看单个公式归一化与签名")
    formula.add_argument("latex")
    formula.set_defaults(handler=command_formula)

    evaluate = subparsers.add_parser("evaluate", help="仅按人工标注验收")
    evaluate.add_argument("--input", required=True)
    evaluate.add_argument("--annotations")
    evaluate.add_argument("--merge-threshold", type=float, default=0.50)
    evaluate.add_argument("--support-floor", type=float, default=0.28)
    evaluate.set_defaults(handler=command_evaluate)

    verify = subparsers.add_parser("verify", help="核验当前运行与查询隔离")
    verify.add_argument("--db", default="out/lecture_merge.db")
    verify.set_defaults(handler=command_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
