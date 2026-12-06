from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .errors import LoadError
from .generator import DEFAULT_SEED, generate_bundle
from .loader import load_bundle
from .pipeline import run_pipeline
from .verifier import render_verification, verify_manual_root, verify_output_dir


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="h3_resume",
        description="HTTP/3 连接迁移、分片续传裁决与产物账目分析工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="按固定种子生成确定性样本数据集")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED, help="随机种子，默认 20261207")
    generate.add_argument("--out", type=Path, default=None, help="输出目录，默认 samples/deterministic-seed-<seed>")
    generate.add_argument("--shuffle-events", action="store_true", help="以确定性洗牌顺序写 events.jsonl")

    validate = subparsers.add_parser("validate", help="装载并校验样本目录")
    validate.add_argument("--input", type=Path, required=True, help="样本目录")
    validate.add_argument("--format", choices=("text", "json"), default="text")

    analyze = subparsers.add_parser("analyze", help="推进状态机、持久化结果并运行参考核对")
    analyze.add_argument("--input", type=Path, required=True)
    analyze.add_argument("--output", type=Path, default=None)
    analyze.add_argument("--state-dir", type=Path, default=None)
    analyze.add_argument("--no-resume", action="store_true", help="忽略已完成连接检查点并重算")
    analyze.add_argument("--no-store", action="store_true", help="不使用 SQLite 持久化")
    analyze.add_argument("--no-verify", action="store_true", help="分析后不运行参考验收")
    analyze.add_argument("--fault-after-migration", type=str, default=None, help=argparse.SUPPRESS)
    analyze.add_argument("--fault-after-connection", type=str, default=None, help=argparse.SUPPRESS)

    verify = subparsers.add_parser("verify", help="独立参考状态机与内嵌真值验收")
    verify.add_argument("--input", type=Path, required=True)
    verify.add_argument("--output", type=Path, default=None)

    manual_check = subparsers.add_parser("manual-check", help="检查三类人工样本")
    manual_check.add_argument("--root", type=Path, required=True, help="manual_cases 目录")

    store_stats = subparsers.add_parser("store-stats", help="查看 SQLite 持久化提交统计")
    store_stats.add_argument("--state-dir", type=Path, required=True, help="状态目录（包含 h3_resume.sqlite3）")

    return parser


def default_output(input_dir: Path) -> Path:
    return Path("output") / input_dir.name


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "generate":
            output = args.out or Path("samples") / f"deterministic-seed-{args.seed}"
            result = generate_bundle(output, seed=args.seed, shuffle_events=args.shuffle_events)
            print(f"已生成确定性数据集: {result['output_dir']}")
            print(f"种子: {result['seed']}；事件洗牌: {result['shuffle_events']}")
            for case_dir in result["manual_case_dirs"]:
                print(f"人工样本: {case_dir}")
            return 0

        if args.command == "validate":
            bundle = load_bundle(args.input)
            if args.format == "json":
                print(
                    json.dumps(
                        {
                            "ok": True,
                            "input": str(args.input),
                            "fingerprint": bundle.fingerprint,
                            "artifacts": len(bundle.artifacts),
                            "connections": len(bundle.connections),
                            "events": len(bundle.events),
                            "streams": len(bundle.streams),
                            "validations": len(bundle.validations),
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            else:
                print(f"装载校验通过: {args.input}")
                print(
                    f"产物 {len(bundle.artifacts)}，连接 {len(bundle.connections)}，"
                    f"事件 {len(bundle.events)}，流 {len(bundle.streams)}，验证样本 {len(bundle.validations)}"
                )
                print(f"指纹: {bundle.fingerprint}")
            return 0

        if args.command == "analyze":
            output = args.output or default_output(args.input)
            _, analysis, store = run_pipeline(
                args.input,
                output,
                state_dir=args.state_dir,
                resume=not args.no_resume,
                use_store=not args.no_store,
                fault_after_migration=args.fault_after_migration,
                fault_after_connection=args.fault_after_connection,
            )
            if store is not None:
                store.close()
            totals = analysis["accounts"]["totals"]
            print(f"分析完成: {output}")
            print(
                f"连接 {analysis['trajectory']['connection_count']}，迁移 {analysis['trajectory']['migration_total']}，"
                f"流 {analysis['decisions']['stream_count']}"
            )
            if analysis["skipped_completed_connections"]:
                print("恢复时跳过已完成连接: " + ", ".join(analysis["skipped_completed_connections"]))
            print(
                "账目: 可续传分片 {resumable_shard_count}，完成 {completed_shard_count}，"
                "待定 {pending_shard_count}，需重发起 {restart_task_count}，"
                "已确认字节 {confirmed_bytes_total}".format(**totals)
            )
            print(f"运维提示: {analysis['accounts']['operational_recommendation']['decision_hint']}")
            if not args.no_verify:
                report = verify_output_dir(args.input, output)
                print(render_verification(report))
                return 0 if report["ok"] else 1
            return 0

        if args.command == "verify":
            output = args.output or default_output(args.input)
            report = verify_output_dir(args.input, output)
            print(render_verification(report))
            return 0 if report["ok"] else 1

        if args.command == "manual-check":
            report = verify_manual_root(args.root)
            print(f"人工样本检查: {'PASS' if report['ok'] else 'FAIL'}（{report['case_count']} 组）")
            for case in report["cases"]:
                classification = case["manual_classification"]
                labels = []
                for check in classification["stream_checks"]:
                    labels.append(f"{check['stream_id']}={check['actual']['decision']}/{check['actual']['reason_code']}")
                print(f"- {classification['case_id']} [{classification['category']}]: {'; '.join(labels)}")
            print(f"报告: {args.root / 'manual_verification.json'}")
            return 0 if report["ok"] else 1

        if args.command == "store-stats":
            from .store import StateStore

            database_path = args.state_dir / "h3_resume.sqlite3"
            if not database_path.exists():
                print(f"未找到状态库: {database_path}", file=sys.stderr)
                return 2
            store = StateStore(database_path)
            try:
                runs = store.connection.execute(
                    "SELECT run_id, status, fingerprint FROM runs ORDER BY created_at"
                ).fetchall()
                for run in runs:
                    run_id = run["run_id"]
                    print(
                        f"run={run_id} status={run['status']} "
                        f"completed_connections={len(store.completed_connection_ids(run_id))} "
                        f"migrations={store.migration_count(run_id)} "
                        f"stream_verdicts={store.stream_verdict_count(run_id)}"
                    )
            finally:
                store.close()
            return 0

    except LoadError as exc:
        if hasattr(args, "format") and args.format == "json":
            print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2), file=sys.stderr)
        else:
            print(exc.render(), file=sys.stderr)
        return 2

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
