"""Command line interface for the DNS rollout review toolkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .consistency import build_consistency
from .generator import DEFAULT_SEED, generate_sample
from .io_utils import InputFormatError
from .persistence import ReviewStore
from .pipeline import run_pipeline


def _add_common_analysis_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", default="data/sample", help="样本目录，默认 data/sample")
    parser.add_argument("--batch-events", help="批次事件 JSONL 路径（覆盖 --input）")
    parser.add_argument("--alerts", help="告警事件 JSONL 路径（覆盖 --input）")
    parser.add_argument("--mapping", help="实例归属映射 JSONL 路径（覆盖 --input）")
    parser.add_argument("--output", default="output/latest", help="分析结果输出目录")
    parser.add_argument("--store", default="review_store", help="版本化复盘存储目录")
    parser.add_argument("--service", default=None, help="服务标识，默认取 manifest.service_id")
    parser.add_argument("--grace-seconds", type=float, default=30.0, help="活跃区间后的关联余量")
    parser.add_argument("--causal-window-seconds", type=float, default=120.0, help="因果时间近因窗口")
    parser.add_argument("--release", action="append", default=[], help="只处理指定 release_id，可重复")
    parser.add_argument("--run-id", default=None, help="本次提交的稳定运行标识")
    parser.add_argument("--submitted-at", default=None, help="提交时间 ISO-8601，默认当前 UTC")
    parser.add_argument("--no-persist", action="store_true", help="只写输出目录，不写复盘存储")
    parser.add_argument("--no-truth-check", action="store_true", help="存在 truth.json 时也不执行真值核对")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 main.py",
        description="DNS 解析分批滚动发布：装载、归属、关联、因果判定、裁决与复盘持久化工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="按固定种子生成确定性样本")
    generate_parser.add_argument("--out", default="data/sample", help="输出目录")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="随机种子")
    generate_parser.add_argument("--releases", type=int, choices=(1, 2), default=2, help="生成发布轮次")
    generate_parser.add_argument("--grace-seconds", type=int, default=30, help="写入 manifest 的关联余量参数")

    analyze_parser = subparsers.add_parser("analyze", help="装载样本并执行完整分析与持久化")
    _add_common_analysis_args(analyze_parser)

    verify_parser = subparsers.add_parser("verify", help="运行分析并核对生成器内嵌真值")
    _add_common_analysis_args(verify_parser)

    replay_parser = subparsers.add_parser("replay", help="回看某个批次某次版本的裁决依据")
    replay_parser.add_argument("--store", default="review_store")
    replay_parser.add_argument("--service", default="dns-resolution")
    replay_parser.add_argument("--batch", required=True, help="批次号，例如 B01")
    replay_parser.add_argument("--release", default=None, help="发布轮次，例如 R1")
    replay_parser.add_argument("--version", default=None, help="版本标签或序号，例如 v001 或 1")
    replay_parser.add_argument("--list", action="store_true", help="只列出该批次的版本历史")
    replay_parser.add_argument("--json", action="store_true", help="输出裁决 JSON")

    history_parser = subparsers.add_parser("history", help="列出批次的所有持久化版本")
    history_parser.add_argument("--store", default="review_store")
    history_parser.add_argument("--service", default="dns-resolution")
    history_parser.add_argument("--batch", required=True)
    history_parser.add_argument("--release", default=None)

    consistency_parser = subparsers.add_parser("consistency", help="从复盘存储读取各次发布并做一致性核验")
    consistency_parser.add_argument("--store", default="review_store")
    consistency_parser.add_argument("--service", default="dns-resolution")

    return parser


def _print_generate(report: dict[str, Any]) -> None:
    dataset = report["dataset"]
    paths = report["paths"]
    print("确定性样本已生成：")
    for name, path in paths.items():
        print(f"  - {name}: {path}")
    counts = dataset["manifest"]["counts"]
    print(
        f"种子={dataset['manifest']['seed']} 发布轮次={dataset['manifest']['parameters']['releases']} "
        f"批次事件={counts['batch_events']} 告警={counts['alerts']} 映射={counts['instance_mappings']} "
        f"真值={counts['truths']}"
    )
    print("重复执行相同种子与参数会逐字节覆盖生成相同输入。")


def _print_run_report(report: dict[str, Any]) -> int:
    result = report["result"]
    summary = report["summary"]
    counts = result["counts"]
    print("分析完成")
    print(
        f"  有效批次事件={counts['valid_batch_events']} 有效告警={counts['valid_alerts']} "
        f"映射={counts['mappings']} 装载错误={counts['load_errors']}"
    )
    print(
        f"  批次={counts['batches']} 管辖实例={counts['governed_instances']} "
        f"归属冲突={counts['attribution_conflicts']} 关联对={counts['association_pairs']} "
        f"成立因果链={counts['established_causal_chains']} 不成立判定={counts['not_established_causal_assessments']}"
    )

    if result["load_errors"]:
        print(f"\n装载错误（{len(result['load_errors'])} 条，已写入 load_errors.jsonl）：")
        for error in result["load_errors"][:12]:
            location = f"{error.get('batch_id') or error.get('alert_id') or '-'} / {error.get('field_path')}"
            print(f"  - [{error['code']}] {location}: {error['message']}")
        if len(result["load_errors"]) > 12:
            print(f"  ... 其余 {len(result['load_errors']) - 12} 条见输出文件")

    print("\n批次裁决：")
    for row in summary["decision_table"]:
        alerts = ",".join(row["alert_ids"]) or "-"
        sequences = ",".join(map(str, row["probe_failure_sequences"])) or "-"
        print(
            f"  {row['release_id']} {row['batch_id']}#seq{row['batch_seq']} "
            f"{row['decision']}({row['decision_label_zh']}) gate={row['gate_status']} "
            f"alerts=[{alerts}] pf_seq=[{sequences}]"
        )

    consistency = result["consistency"]
    print(f"\n一致性核验：{consistency['summary']}")
    first_diff = consistency.get("first_gate_failure_alert_difference")
    if first_diff:
        print(
            f"  首个门控差异: {first_diff['batch_id']} "
            f"{first_diff['release_pair'][0]} -> {first_diff['release_pair'][1]} "
            f"来源={','.join(first_diff['difference_sources'])}"
        )

    truth_check = report.get("truth_check")
    if truth_check:
        status = "通过" if truth_check["passed"] else "未通过"
        print(f"\n内嵌真值核对：{status} {truth_check['passed_checks']}/{truth_check['total_checks']}")
        for check in truth_check["checks"]:
            if not check["passed"]:
                print(f"  - 失败 {check['truth_id']}: {'; '.join(check['failures'])}")

    print(f"\n结构化输出目录: {summary['output_dir']}")
    if report.get("persistence"):
        print(f"版本化复盘存储: {report['persistence']['store_root']}")
        print(f"本次运行快照: {report['persistence']['run_dir']}")
    return 0 if not truth_check or truth_check["passed"] else 1


def _cmd_generate(args: argparse.Namespace) -> int:
    report = generate_sample(
        args.out,
        seed=args.seed,
        releases=args.releases,
        grace_seconds=args.grace_seconds,
    )
    _print_generate(report)
    return 0


def _cmd_analyze(args: argparse.Namespace, *, verify: bool = False) -> int:
    report = run_pipeline(
        input_dir=args.input,
        output_dir=args.output,
        store_dir=None if args.no_persist else args.store,
        batch_events_path=args.batch_events,
        alerts_path=args.alerts,
        mapping_path=args.mapping,
        grace_seconds=args.grace_seconds,
        causal_window_seconds=args.causal_window_seconds,
        service_id=args.service,
        release_filter=tuple(args.release),
        run_id=args.run_id,
        submitted_at=args.submitted_at,
        persist=not args.no_persist,
        check_embedded_truth=not args.no_truth_check,
    )
    return _print_run_report(report)


def _print_history(records: list[dict[str, Any]]) -> None:
    if not records:
        print("未找到版本记录。请先运行 analyze 写入复盘存储。")
        return
    print("批次版本历史：")
    for record in records:
        print(
            f"  {record.get('release_id')} {record.get('batch_id')} "
            f"{record.get('version_label')} @ {record.get('submitted_at')} "
            f"run={record.get('run_id')} decision={record.get('decision')} "
            f"gate={record.get('gate_status')}"
        )
        print(f"    目录: {record.get('version_dir')}")


def _cmd_replay(args: argparse.Namespace) -> int:
    store = ReviewStore(args.store, args.service)
    if args.list:
        _print_history(store.list_history(args.batch, args.release))
        return 0

    records = store.list_history(args.batch, args.release)
    if not records:
        print(f"未找到 {args.service} 的批次 {args.batch} 记录。", file=sys.stderr)
        return 2

    target: dict[str, Any] | None = None
    if args.version:
        wanted = args.version.lstrip("vV")
        for record in records:
            if record.get("version_label") == args.version or str(record.get("version")) == wanted:
                target = record
                break
        if target is None:
            print(f"未找到版本 {args.version}；可用版本见 history 命令。", file=sys.stderr)
            return 2
    elif args.release:
        target = max(records, key=lambda item: item.get("version", 0))
    else:
        print("请使用 --release R1 指定发布轮次，或使用 --version v001 / --list。", file=sys.stderr)
        return 2

    bundle = store.load_bundle(target)
    decision = bundle["decision"]
    if args.json:
        print(json.dumps(decision, ensure_ascii=False, indent=2))
        return 0

    print("复盘记录")
    print(f"  服务: {args.service}")
    print(f"  批次: {decision.get('release_id')} {decision.get('batch_id')} #seq{decision.get('batch_seq')}")
    print(f"  版本: {target.get('version_label')} 提交时间: {target.get('submitted_at')} run: {target.get('run_id')}")
    print(f"  裁决: {decision.get('decision')}（{decision.get('decision_label_zh')}） code={decision.get('decision_code')}")
    print(f"  门控: {decision.get('gate_status')}")
    print("  裁决依据：")
    for reason in decision.get("reasons", []):
        print(f"    - {reason}")
    evidence = decision.get("evidence", {})
    print("  参与告警: " + (", ".join(evidence.get("alert_ids", [])) or "-"))
    print("  探测失败序号: " + (", ".join(map(str, evidence.get("probe_failure_sequences", []))) or "-"))
    print("  成立因果链: " + (", ".join(evidence.get("established_chain_ids", [])) or "-"))
    print("  持久化文件：")
    print(f"    裁决: {target.get('decision_path')}")
    print(f"    关联对: {target.get('associations_path')}")
    print(f"    因果链: {target.get('causal_chains_path')}")
    print(f"    版本清单: {target.get('manifest_path')}")
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    store = ReviewStore(args.store, args.service)
    _print_history(store.list_history(args.batch, args.release))
    return 0


def _cmd_consistency(args: argparse.Namespace) -> int:
    store = ReviewStore(args.store, args.service)
    loaded = store.load_all_latest()
    if not loaded["decisions"]:
        print("复盘存储中没有可用于一致性核验的批次记录。", file=sys.stderr)
        return 2
    report = build_consistency(
        loaded["decisions"], loaded["associations"], loaded["causal_chains"]
    )
    report_path = store.write_consistency_report(report)
    print(report["summary"])
    first = report.get("first_gate_failure_alert_difference") or report.get("first_difference")
    if first:
        print(
            f"首个差异批次: {first.get('batch_id')} #seq{first.get('batch_seq')} "
            f"{first.get('release_pair')}"
        )
        print(f"差异来源: {', '.join(first.get('difference_sources', []))}")
        if first.get("causal_flips"):
            for flip in first["causal_flips"]:
                print(
                    f"  因果翻转: {flip['match_key']} "
                    f"{flip['old']['causal_status']} -> {flip['new']['causal_status']}"
                )
        if first.get("decision_change"):
            change = first["decision_change"]
            print(f"  裁决变化: {change['old_decision']} -> {change['new_decision']}")
    print(f"一致性报告: {report_path}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            return _cmd_generate(args)
        if args.command == "analyze":
            return _cmd_analyze(args)
        if args.command == "verify":
            return _cmd_analyze(args, verify=True)
        if args.command == "replay":
            return _cmd_replay(args)
        if args.command == "history":
            return _cmd_history(args)
        if args.command == "consistency":
            return _cmd_consistency(args)
        parser.error(f"未知命令: {args.command}")
        return 2
    except (FileNotFoundError, InputFormatError) as exc:
        print(f"命令执行失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
