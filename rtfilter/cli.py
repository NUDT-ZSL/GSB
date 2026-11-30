"""Local command-line entry points."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import FilterConfig
from .engine import RuntimeFilterRunner
from .errors import RuntimeFilterError
from .plan import QueryPlan, audit_opportunities, load_dim_rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="run_query.py",
        description="SQLite 联查运行时布隆过滤器裁剪与账目核验",
    )
    sub = parser.add_subparsers(dest="command")

    run_parser = sub.add_parser("run", help="执行查询并生成结果与账目")
    _add_common_args(run_parser)
    run_parser.add_argument(
        "--out",
        default="artifacts/run",
        help="结果与账目输出目录（默认 artifacts/run）",
    )

    audit_parser = sub.add_parser("audit-plan", help="只审计运行时过滤器机会点")
    _add_common_args(audit_parser)
    audit_parser.add_argument("--out", help="可选机会点清单 JSON 输出路径")

    raw_argv = list(argv if argv is not None else sys.argv[1:])
    if not raw_argv or raw_argv[0].startswith("-"):
        raw_argv = ["run", *raw_argv]
    args = parser.parse_args(raw_argv)

    if args.command == "audit-plan":
        return _audit(args)
    return _run(args)


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--plan",
        default="plans/clearing_join_plan.json",
        help="查询计划 JSON 路径",
    )
    parser.add_argument(
        "--config",
        default="config/filter_config.json",
        help="过滤器配置 JSON 路径",
    )
    parser.add_argument(
        "--data-root",
        default="data",
        help="data 目录（维表库、分区清单和事实分区均相对该目录解析）",
    )


def _run(args: argparse.Namespace) -> int:
    try:
        config = FilterConfig.load(Path(args.config))
        plan = QueryPlan.load(Path(args.plan), Path(args.data_root))
        runner = RuntimeFilterRunner(plan, config, Path(args.out))
        report = runner.run()
    except RuntimeFilterError as exc:
        print(f"ERROR [{exc.code}] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI boundary must report a stable error
        print(f"ERROR [UNEXPECTED] {exc}", file=sys.stderr)
        return 2

    _print_report(report)
    return 0 if report["accepted"] else 1


def _audit(args: argparse.Namespace) -> int:
    try:
        plan = QueryPlan.load(Path(args.plan), Path(args.data_root))
        build_rows = load_dim_rows(plan)
        build_columns = plan.build_columns()
        probe_partitions = {
            str(probe["node_id"]): plan.partitions_for(str(probe["node_id"]))
            for probe in plan.probe_sides
        }
        probe_columns = {
            node: plan.probe_columns(node) for node in probe_partitions
        }
        opportunities = audit_opportunities(
            plan,
            build_rows,
            probe_partitions,
            build_columns=build_columns,
            probe_columns=probe_columns,
        )
        payload = {
            "plan_id": plan.plan_id,
            "opportunities": [opp.to_audit_dict() for opp in opportunities],
        }
        text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
        if args.out:
            Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(text)
        return 0
    except RuntimeFilterError as exc:
        print(f"ERROR [{exc.code}] {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR [UNEXPECTED] {exc}", file=sys.stderr)
        return 2


def _print_report(report: dict) -> None:
    partition = report["partition_summary"]
    result = report["result_summary"]
    print(
        f"run_id={report['run_id']} plan={report['plan_id']} "
        f"status={report['status']}"
    )
    for opp in report["opportunities"]:
        if opp["eligible"]:
            detail = f"eligible candidates={opp['candidate_key_count']}"
        else:
            detail = f"rejected code={opp['reason_code']}"
        print(
            f"  opportunity {opp['opportunity_id']}: "
            f"{opp['join_key_column']} -> {opp['probe_key_column']} "
            f"[{opp['build_key_type']}/{opp['probe_key_type']}] {detail}"
        )
    print(
        f"  partitions={partition['partitions']} "
        f"readable={partition['readable_partitions']} "
        f"pruned={partition['pruned_partitions']} "
        f"fallback={partition['fallback_partitions']}"
    )
    print(
        f"  rows: scanned={partition['total_rows']} "
        f"cut={partition['rows_cut']} retained={partition['rows_retained']}"
    )
    print(
        f"  result: summary={result['profit_summary_rows']} "
        f"errors={result['error_detail_rows']} "
        f"verify_checks={result['verification_checks']} "
        f"mismatches={result['verification_mismatches']}"
    )
    print(f"  artifacts: {report['artifacts']['database']}")
