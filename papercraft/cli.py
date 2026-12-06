from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .acceptance import run_acceptance
from .generator import DEFAULT_SEED, generate_samples
from .io_utils import dump_json, load_json
from .pipeline import run_plan_file, run_sample_directory
from .storage import PapercraftDatabase
from .validation import validate_plan_data


def _print_validation_issues(issues: list) -> None:
    for index, issue in enumerate(issues, start=1):
        marker = "ERROR" if issue.severity == "error" else "WARN "
        element = issue.element_id or "—"
        print(f"E-{index:03d} {marker} {issue.code} | {issue.element_type} `{element}` | {issue.message}")


def _query_database(args: argparse.Namespace) -> int:
    db = PapercraftDatabase(args.db)
    try:
        if args.run_id:
            run = db.get_run(args.run_id)
            if run is None:
                print(f"未找到 run_id: {args.run_id}", file=sys.stderr)
                return 1
            if args.json:
                payload = {
                    "run": dict(run),
                    "issues": [dict(row) for row in db.list_issues(args.run_id)],
                    "relations": [dict(row) for row in db.list_relations(args.run_id)],
                }
                print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
                return 0
            print(f"Run {run['run_id']} | {run['plan_id']} v{run['plan_version']} | {run['status']} | passed={bool(run['verification_passed'])}")
            print(f"created_at: {run['created_at']}")
            print(f"output_dir: {run['output_dir']}")
            report = json.loads(run["report_json"] or "{}")
            if report:
                print("summary:", json.dumps(report.get("summary", {}), ensure_ascii=False))
            print("issues:")
            for issue in db.list_issues(args.run_id):
                print(f"- [{issue['issue_category']}] {issue['issue_no'] or issue['code']} {issue['element_id'] or ''}: {issue['message']}")
            return 0

        if args.plan_id:
            versions = db.list_versions(args.plan_id)
            runs = db.list_runs(args.plan_id)
            if args.json:
                print(
                    json.dumps(
                        {
                            "plan_id": args.plan_id,
                            "versions": [dict(row) for row in versions],
                            "runs": [dict(row) for row in runs],
                        },
                        ensure_ascii=False,
                        indent=2,
                        default=str,
                    )
                )
                return 0
            print(f"展开图 {args.plan_id} 的版本与运行历史：")
            print("版本:")
            for version in versions:
                print(
                    f"  v{version['version']} hash={version['content_hash'][:12]} "
                    f"created_at={version['created_at']} source={version['source_path'] or '-'}"
                )
            print("运行:")
            for run in runs:
                print(
                    f"  {run['run_id']} v{run['plan_version']} {run['created_at']} "
                    f"{run['status']} passed={bool(run['verification_passed'])} dir={run['output_dir']}"
                )
            if not versions:
                print("  （数据库中暂无该展开图记录）")
            return 0

        plans = db.list_plans()
        if args.json:
            print(json.dumps([dict(row) for row in plans], ensure_ascii=False, indent=2))
            return 0
        print("已记录展开图：")
        for row in plans:
            print(
                f"- {row['plan_id']}: versions={row['version_count']}, runs={row['run_count']}, "
                f"last_run={row['last_run_at']}"
            )
        return 0
    finally:
        db.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="papercraft",
        description="本地离线纸模展开图解析、三维折叠、纹理映射与连接边核验工具",
    )
    parser.add_argument("--version", action="version", version=f"papercraft-offline {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate-samples", help="用固定种子生成六类基准样本")
    generate.add_argument("--out", default="samples", help="样本输出目录（默认 samples）")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定随机种子")

    validate = subparsers.add_parser("validate", help="只校验展开图结构与编号/角度范围")
    validate.add_argument("plan", help="展开图 JSON 路径")
    validate.add_argument("--json", action="store_true", help="输出 JSON 错误清单")

    run = subparsers.add_parser("run", help="执行完整生成与核验流水线")
    run.add_argument("plan", help="展开图 JSON 路径")
    run.add_argument("--db", default="papercraft.sqlite", help="SQLite 数据库路径")
    run.add_argument("--output-root", default="output/runs", help="结果输出根目录")
    run.add_argument("--closure-tol", type=float, default=1e-4, help="闭合容差（mm）")
    run.add_argument("--texture-threshold", type=float, default=0.42, help="纹理断裂综合分数阈值")
    run.add_argument("--strict", action="store_true", help="核验发现问题时以退出码 3 结束")
    run.add_argument("--no-db", action="store_true", help="不写入 SQLite（主要用于调试）")

    batch = subparsers.add_parser("batch", help="批量运行目录中的 *.plan.json")
    batch.add_argument("directory", nargs="?", default="samples", help="样本目录（默认 samples）")
    batch.add_argument("--db", default="papercraft.sqlite", help="SQLite 数据库路径")
    batch.add_argument("--output-root", default="output/runs", help="结果输出根目录")
    batch.add_argument("--closure-tol", type=float, default=1e-4)
    batch.add_argument("--texture-threshold", type=float, default=0.42)
    batch.add_argument("--summary", default="output/batch_summary.json", help="批量摘要路径")

    query = subparsers.add_parser("query", help="查询 SQLite 中的历史版本与结果")
    query.add_argument("--plan-id", help="展开图编号")
    query.add_argument("--run-id", help="指定运行 ID 查看详情")
    query.add_argument("--db", default="papercraft.sqlite", help="SQLite 数据库路径")
    query.add_argument("--json", action="store_true", help="输出 JSON")

    acceptance = subparsers.add_parser("acceptance", help="运行内置验收：样本、真值、重跑一致性和版本历史")
    acceptance.add_argument("--workdir", default=".", help="工作目录（默认当前目录）")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate-samples":
        paths = generate_samples(args.out, seed=args.seed)
        print(f"已用种子 {args.seed} 生成 {len(paths)} 个样本到 {Path(args.out).resolve()}")
        for path in paths:
            print(f"- {path}")
        return 0

    if args.command == "validate":
        data = load_json(args.plan)
        issues = validate_plan_data(data)
        if args.json:
            print(json.dumps([issue.to_dict() for issue in issues], ensure_ascii=False, indent=2))
        else:
            _print_validation_issues(issues)
        error_count = sum(issue.severity == "error" for issue in issues)
        warning_count = sum(issue.severity != "error" for issue in issues)
        print(f"校验完成：{error_count} 个错误，{warning_count} 个警告。")
        return 2 if error_count else 0

    if args.command == "run":
        outcome = run_plan_file(
            args.plan,
            db_path=args.db,
            output_root=args.output_root,
            closure_tolerance_mm=args.closure_tol,
            texture_threshold=args.texture_threshold,
            persist_db=not args.no_db,
        )
        if not outcome.ok:
            print(f"展开图 {outcome.plan_id} 校验失败，已拒绝生成：")
            _print_validation_issues(outcome.validation_issues)
            print(f"错误清单：{outcome.paths['validation_markdown']}")
            if outcome.run_id:
                print(f"已记录 rejected 运行：{outcome.run_id} -> {args.db}")
            return 2
        report = outcome.report or {}
        summary = report.get("summary", {})
        print(f"运行完成：{outcome.plan_id} v{outcome.version} run={outcome.run_id}")
        print(
            "核验计数："
            f"闭合失败={summary.get('closure_failure_count')}，"
            f"角度超限={summary.get('angle_violation_count')}，"
            f"纹理断裂={summary.get('texture_break_count')}，"
            f"通过={summary.get('verification_passed')}"
        )
        print(f"报告：{outcome.paths['report_markdown']}")
        print(f"几何：{outcome.paths['geometry']}")
        print(f"关系表：{outcome.paths['relation_csv']}")
        print(f"纹理目录：{outcome.paths['contact_sheet'].parent}")
        if outcome.db_path:
            print(f"SQLite：{outcome.db_path}")
        if args.strict and not summary.get("verification_passed", False):
            return 3
        return 0

    if args.command == "batch":
        outcomes = run_sample_directory(
            args.directory,
            db_path=args.db,
            output_root=args.output_root,
            closure_tolerance_mm=args.closure_tol,
            texture_threshold=args.texture_threshold,
        )
        summary_rows = []
        for outcome in outcomes:
            if not outcome.ok:
                row = {
                    "plan_id": outcome.plan_id,
                    "status": outcome.status,
                    "version": outcome.version,
                    "run_id": outcome.run_id,
                    "error_count": sum(i.severity == "error" for i in outcome.validation_issues),
                    "report": str(outcome.paths.get("validation_markdown", "")),
                }
                print(f"[REJECTED] {outcome.plan_id}: {row['error_count']} 个校验错误")
            else:
                counts = outcome.report["summary"]
                row = {
                    "plan_id": outcome.plan_id,
                    "status": outcome.status,
                    "version": outcome.version,
                    "run_id": outcome.run_id,
                    "verification_passed": counts["verification_passed"],
                    "closure_failure_count": counts["closure_failure_count"],
                    "angle_violation_count": counts["angle_violation_count"],
                    "texture_break_count": counts["texture_break_count"],
                    "report": str(outcome.paths["report_markdown"]),
                    "output_dir": str(outcome.output_dir),
                }
                print(
                    f"[DONE] {outcome.plan_id}: closure={counts['closure_failure_count']} "
                    f"angle={counts['angle_violation_count']} texture={counts['texture_break_count']} "
                    f"passed={counts['verification_passed']}"
                )
            summary_rows.append(row)
        summary_path = dump_json(args.summary, {"sample_count": len(summary_rows), "runs": summary_rows})
        print(f"批量摘要：{summary_path}")
        print(f"SQLite：{Path(args.db).resolve()}")
        return 0

    if args.command == "query":
        return _query_database(args)

    if args.command == "acceptance":
        result = run_acceptance(Path(args.workdir))
        print(json.dumps(result.get("checks", []), ensure_ascii=False, indent=2))
        print(f"验收报告：{result.get('report_markdown')}")
        print("验收结果：", "PASS" if result.get("ok") else "FAIL")
        return 0 if result.get("ok") else 1

    parser.error(f"未知命令：{args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
