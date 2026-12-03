"""命令行入口：``python -m cache_freshness.cli --config <cfg> <command>``。

也可使用仓库根目录的 ``python3 main.py --config config/kernel.json <command>``。
``--config`` 放在子命令前后均可（入口处统一预扫描）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__
from .compare import compare_files, format_console_summary, write_report
from .config import DEFAULT_CONFIG_PATH, ensure_dirs, load_config, path_of
from .generator import ensure_sample_bundle, generate_bundle
from .kernel import CacheKernel, now_iso
from .runner import execute, load_event_file


def _extract_config(argv: List[str]) -> tuple[List[str], str]:
    """从任意位置提取 ``--config``/``--config=...``，其余参数原样保留。"""
    config_value: Optional[str] = None
    remaining: List[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--config":
            if i + 1 >= len(argv):
                raise SystemExit("错误：--config 需要一个配置文件路径")
            config_value = argv[i + 1]
            i += 2
            continue
        if arg.startswith("--config="):
            config_value = arg.split("=", 1)[1]
            i += 1
            continue
        remaining.append(arg)
        i += 1
    return remaining, config_value or str(DEFAULT_CONFIG_PATH)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _print_query_line(record: Dict[str, Any]) -> None:
    candidates = record.get("candidates", [])
    top = candidates[0]["doc_id"] if candidates else "-"
    extra = f" hit={record['hit_count_after']}" if record.get("decision") == "hit" else ""
    print(
        f"[{record.get('query_id')}] {record.get('pair')} "
        f"norm={record.get('norm_query')!r} "
        f"key={record.get('cache_key')} "
        f"idx={record.get('index_version')} "
        f"-> {record.get('decision')}"
        f"({record.get('source_reason')}) candidates={len(candidates)} top={top}{extra}"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cache-freshness-kernel",
        description="跨语言检索缓存新鲜度裁决内核（标准库 + sqlite3）",
    )
    parser.add_argument("--version", action="version", version=f"cache-freshness {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("generate", help="按固定种子生成/重建样本目录")

    p_baseline = sub.add_parser("baseline", help="关闭缓存的全回源基准运行")
    p_baseline.add_argument("--timeline", action="store_true", help="按时间线交错回放事件")
    p_baseline.add_argument("--events", nargs="*", default=None, help="事件文件（可多个）")
    p_baseline.add_argument("--queries", default=None, help="查询流路径（默认配置）")
    p_baseline.add_argument("--output", default=None, help="结果 JSON 输出路径")

    p_run = sub.add_parser("run", help="带缓存的内核运行（命中/回源/失效/淘汰）")
    p_run.add_argument("--timeline", action="store_true", help="按时间线交错回放事件")
    p_run.add_argument("--events", nargs="*", default=None, help="事件文件（可多个）")
    p_run.add_argument("--queries", default=None, help="查询流路径（默认配置）")
    p_run.add_argument("--output", default=None, help="结果 JSON 输出路径")
    p_run.add_argument("--reset-db", action="store_true", help="运行前删除并重建 SQLite")

    p_events = sub.add_parser("apply-events", help="对持久化库应用一个或多个事件文件")
    p_events.add_argument("--events", nargs="+", required=True, help="事件 JSON 文件")
    p_events.add_argument("--output", default=None, help="应用摘要 JSON 输出路径")

    p_recon = sub.add_parser("reconcile", help="校验缓存与依赖索引/文献版本一致性")
    p_recon.add_argument("--output", default=None, help="校验报告 JSON 输出路径")

    p_deps = sub.add_parser("deps", help="按文献号/索引版本/缓存键反查依赖")
    group = p_deps.add_mutually_exclusive_group(required=True)
    group.add_argument("--doc", help="文献号，如 DOC-ZH-CLIMATE-01")
    group.add_argument("--index-version", help="索引版本，如 idx-v1-20260101")
    group.add_argument("--key", help="完整缓存键")
    p_deps.add_argument("--output", default=None, help="反查结果 JSON 输出路径")

    p_cmp = sub.add_parser("compare", help="将运行结果与全回源基准逐篇比对")
    p_cmp.add_argument("--baseline", required=True, help="基准结果 JSON")
    p_cmp.add_argument("--actual", required=True, help="待核对运行结果 JSON")
    p_cmp.add_argument("--output", default=None, help="比对报告 JSON")
    p_cmp.add_argument("--strict", action="store_true", help="存在不一致时以退出码 1 结束")

    p_report = sub.add_parser("report", help="汇总 SQLite 账本中的命中/回源/失效/淘汰")
    p_report.add_argument("--output", default=None, help="汇总 JSON 输出路径")
    return parser


def _default_output(config: Dict[str, Any], name: str) -> Path:
    return path_of(config, "output_dir") / name


def cmd_generate(config: Dict[str, Any], args: argparse.Namespace) -> int:
    ensure_dirs(config)
    manifest = generate_bundle(config)
    print("样本工程已生成（固定种子 %s）：" % config.get("seed"))
    for key, value in manifest["counts"].items():
        print(f"  - {key}: {value}")
    print(f"清单: {path_of(config, 'sample_dir') / 'manifest.json'}")
    return 0


def _run_mode(config: Dict[str, Any], args: argparse.Namespace, mode: str) -> int:
    ensure_dirs(config)
    ensure_sample_bundle(config)
    output = args.output or str(_default_output(
        config, "baseline_timeline.json" if mode == "baseline" and args.timeline
        else ("baseline.json" if mode == "baseline" else "run_result.json")
    ))
    result = execute(
        config,
        mode=mode,
        timeline=bool(getattr(args, "timeline", False)),
        query_path=getattr(args, "queries", None),
        event_paths=getattr(args, "events", None),
        reset_db=bool(getattr(args, "reset_db", False)),
        output_path=output,
    )
    for record in result["records"]:
        _print_query_line(record)
    counts = result["counts"]
    print(
        f"[{mode}] 共 {result['total_queries']} 条：命中 {counts['hit']}，"
        f"回源 {counts['source']}；回源原因分布 {counts['by_source_reason']}"
    )
    if result.get("reconcile"):
        recon = result["reconcile"]
        print(
            f"[reconcile] 校验缓存 {recon['cache_entries_checked']} 条，"
            f"不一致 {recon['inconsistent_key_count']} 个，"
            f"passed={recon['passed']}"
        )
        for name, bucket in recon["categories"].items():
            if bucket["count"]:
                print(f"  - {name}: {bucket['count']} 条，首个键 {bucket['first_key']}")
    if result.get("events_applied"):
        if mode == "baseline":
            print(f"[events] 基准时间线推进世界状态 {len(result['events_applied'])} 个事件（无缓存）：")
            for event in result["events_applied"]:
                if event["event_type"] == "document_ingest":
                    print(
                        f"  - {event['event_id']} (document_ingest) "
                        f"upsert 文献 {event.get('upserted_doc_ids', [])}"
                    )
                else:
                    print(
                        f"  - {event['event_id']} (index_rebuild) "
                        f"{event.get('index_from')} -> {event.get('index_to')}"
                    )
        else:
            print(f"[events] 应用事件 {len(result['events_applied'])} 个：")
            for event in result["events_applied"]:
                print(
                    f"  - {event['event_id']} ({event['event_type']}) "
                    f"失效键 {len(event.get('invalidated_keys', []))} 个，"
                    f"语种对 {event.get('pairs', [])}"
                )
    if result.get("evictions"):
        print(f"[eviction] 容量淘汰 {len(result['evictions'])} 个键")
    print(f"结果已写入: {output}")
    return 0


def cmd_apply_events(config: Dict[str, Any], args: argparse.Namespace) -> int:
    ensure_dirs(config)
    ensure_sample_bundle(config)
    summaries: List[Dict[str, Any]] = []
    with CacheKernel(config) as kernel:
        recon = kernel.reconcile()
        print(
            f"[reconcile] 载入校验：缓存 {recon['cache_entries_checked']} 条，"
            f"不一致 {recon['inconsistent_key_count']} 个，passed={recon['passed']}"
        )
        for event_path in args.events:
            events = load_event_file(event_path)
            print(f"[apply-events] {event_path}：{len(events)} 个事件")
            for event in events:
                summary = kernel.apply_event(event, run_id="apply-events")
                summaries.append(summary)
                print(
                    f"  - {summary['event_id']} ({summary['event_type']})："
                    f"失效 {len(summary['invalidated_keys'])} 个缓存键，"
                    f"受影响语种对 {summary['pairs']}"
                )
                for item in summary["invalidated"]:
                    print(f"      x {item['cache_key']} [{item['pair']}]")
    payload = {
        "applied_at": now_iso(),
        "event_files": list(args.events),
        "summaries": summaries,
        "total_invalidated_keys": sum(len(s["invalidated_keys"]) for s in summaries),
    }
    output = Path(args.output) if args.output else _default_output(config, "manual_apply.json")
    _write_json(output, payload)
    print(f"失效清单与事件摘要已写入: {output}")
    return 0


def cmd_reconcile(config: Dict[str, Any], args: argparse.Namespace) -> int:
    ensure_dirs(config)
    with CacheKernel(config) as kernel:
        report = kernel.reconcile()
    output = Path(args.output) if args.output else _default_output(config, "reconcile_report.json")
    _write_json(output, report)
    print(json.dumps({
        "passed": report["passed"],
        "cache_entries_checked": report["cache_entries_checked"],
        "inconsistent_key_count": report["inconsistent_key_count"],
        "categories": {
            name: {"count": bucket["count"], "first_key": bucket["first_key"]}
            for name, bucket in report["categories"].items()
        },
    }, ensure_ascii=False, indent=2))
    print(f"校验报告已写入: {output}")
    return 0


def cmd_deps(config: Dict[str, Any], args: argparse.Namespace) -> int:
    ensure_dirs(config)
    with CacheKernel(config) as kernel:
        result = kernel.reverse_lookup(
            doc_id=args.doc, index_version=args.index_version, cache_key=args.key
        )
    output = Path(args.output) if args.output else _default_output(config, "deps_lookup.json")
    _write_json(output, result)
    if result["mode"] == "key":
        entry = result["result"]["entry"]
        print(json.dumps(result["result"], ensure_ascii=False, indent=2))
        if entry is None:
            print("该缓存键不存在（可能已失效/淘汰）。")
    else:
        keys = result["keys"]
        print(f"反查 {result['mode']}={result['lookup']}：命中 {len(keys)} 个缓存键")
        for item in keys:
            print(f"  - {item['cache_key']} [{item['pair']}] idx={item['index_version']}")
    print(f"反查结果已写入: {output}")
    return 0


def cmd_compare(config: Dict[str, Any], args: argparse.Namespace) -> int:
    report = compare_files(args.baseline, args.actual)
    output = Path(args.output) if args.output else _default_output(config, "comparison_report.json")
    write_report(report, output)
    print(format_console_summary(report))
    print(f"比对报告已写入: {output}")
    if args.strict and not report["passed"]:
        return 1
    return 0


def cmd_report(config: Dict[str, Any], args: argparse.Namespace) -> int:
    ensure_dirs(config)
    with CacheKernel(config) as kernel:
        stats = kernel.stats()
    output = Path(args.output) if args.output else _default_output(config, "ledger_summary.json")
    _write_json(output, stats)
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"账本汇总已写入: {output}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    remaining, config_path = _extract_config(raw_argv)
    if not remaining:
        # 仅指定配置启动内核时，默认按查询流执行一次带缓存运行。
        remaining = ["run"]
    config = load_config(config_path)
    parser = _build_parser()
    args = parser.parse_args(remaining)

    if args.command == "generate":
        return cmd_generate(config, args)
    if args.command == "baseline":
        return _run_mode(config, args, "baseline")
    if args.command == "run":
        return _run_mode(config, args, "cached")
    if args.command == "apply-events":
        return cmd_apply_events(config, args)
    if args.command == "reconcile":
        return cmd_reconcile(config, args)
    if args.command == "deps":
        return cmd_deps(config, args)
    if args.command == "compare":
        return cmd_compare(config, args)
    if args.command == "report":
        return cmd_report(config, args)
    parser.error(f"未知命令: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
