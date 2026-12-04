"""argparse 命令行入口：generate / partition / run / report / partitions / crosscheck / all。"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__
from .accounting import (
    connect,
    finished_query_ids,
    init_schema,
    load_templates,
    persist_evaluation,
    replace_generated_data,
)
from .config import GeneratorConfig, load_config
from .engine import evaluate_query
from .generator import build_templates, generate_records, write_records_jsonl, write_templates_json
from .partitions import build_partitions, load_registry, registry_totals
from .report import (
    render_crosscheck,
    render_diagnostic,
    render_partitions,
    crosscheck_accounts,
)


def _setup_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        except Exception:
            pass


def _load_cfg(args: argparse.Namespace) -> GeneratorConfig:
    return load_config(getattr(args, "config", None))


def cmd_generate(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    cfg.save(cfg.config_path)
    print(f"[generate] 配置文件: {cfg.config_path}")
    print(f"[generate] 固定种子 seed={cfg.seed}，记录目标规模={cfg.record_count}，"
          f"月份跨度={cfg.month_start}..{cfg.month_end}，省份数={len(cfg.provinces)}")

    records = generate_records(cfg)
    templates = build_templates(cfg)
    write_records_jsonl(records, cfg.records_file)
    templates_path = write_templates_json(templates, cfg)
    print(f"[generate] 登记记录 {len(records)} 行 -> {cfg.records_file}")
    print(f"[generate] 查询模板 {len(templates)} 条 -> {templates_path}")

    db_path = cfg.db_file
    for suffix in ("", "-wal", "-shm"):
        stale = Path(str(db_path) + suffix) if suffix else db_path
        if stale.exists():
            stale.unlink()
    conn = connect(db_path)
    try:
        init_schema(conn)
        replace_generated_data(conn, cfg, records, templates)
    finally:
        conn.close()
    print(f"[generate] 本地数据库已重建: {db_path}")
    print("[generate] 下一步: python -m flowkernel partition")
    return 0


def cmd_partition(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    conn = connect(cfg.db_file)
    try:
        init_schema(conn)
        try:
            report = build_partitions(conn, cfg)
        except RuntimeError as exc:
            print(f"[partition] 错误: {exc}", file=sys.stderr)
            print("[partition] 请先执行 `python3 main.py generate`（或 `python3 main.py all`）",
                  file=sys.stderr)
            return 1
        totals = registry_totals(conn)
        print(f"[partition] 两级分区建立完成: {report['partition_count']} 个叶子分区 "
              f"(一级=流入省份, 二级=统计月份 YYYYMM)")
        print(f"[partition] 分区摘要持久化: 行数合计={totals['total_rows']}，"
              f"人数合计={totals['total_people']}")
        print("[partition] 分区键示例（partition_id | 省份 | 月份 | 行数 | 人数）:")
        for item in report["summaries"][:min(8, len(report["summaries"]))]:
            print(
                f"  {item['partition_id']:<14} | {item['province_code']} {item['province_name']:<12} "
                f"| {item['stat_month']} | rows={item['row_count']:<4} | people={item['person_total']}"
            )
        print("[partition] 完整摘要可用 `python -m flowkernel partitions` 查看")
        return 0
    finally:
        conn.close()


@dataclass
class RunOutcome:
    processed: int = 0
    skipped: int = 0
    matched: int = 0
    mismatched: int = 0
    errors: int = 0
    fallback: int = 0


def run_queries(
    cfg: GeneratorConfig,
    *,
    query_id: str | None = None,
    force: bool = False,
    limit: int | None = None,
    verbose: bool = True,
) -> RunOutcome:
    conn = connect(cfg.db_file)
    outcome = RunOutcome()
    try:
        init_schema(conn)
        templates = load_templates(conn)
        registry = load_registry(conn)
        if not registry:
            raise RuntimeError("分区描述表为空，请先执行 `python -m flowkernel partition`")

        if query_id:
            targets = [t for t in templates if t["query_id"] == query_id]
            if not targets:
                raise RuntimeError(f"查询标识 {query_id} 不存在于查询模板表")
        else:
            finished = finished_query_ids(conn) if not force else set()
            targets = [t for t in templates if t["query_id"] not in finished]
            outcome.skipped = len(templates) - len(targets)
            if limit is not None:
                targets = targets[:limit]

        if verbose:
            print(f"[run] 待求值查询 {len(targets)} 条；已完成跳过 {outcome.skipped} 条"
                  f"{'（--force 强制重算）' if force else ''}")

        for template in targets:
            qid = template["query_id"]
            try:
                payload = evaluate_query(conn, cfg, template, registry)
                persist_evaluation(conn, payload)
                outcome.processed += 1
                if payload["verdict"] == "MATCH":
                    outcome.matched += 1
                else:
                    outcome.mismatched += 1
                outcome.fallback += payload["fallback_count"]
                if verbose:
                    code = payload["fallback_code"] or "-"
                    print(
                        f"  [{qid}] {payload['verdict']:<8} "
                        f"hits={len(payload['hit_partitions']):>2}/{len(registry)}  "
                        f"scanned={payload['scanned_rows']:>5}  "
                        f"base={payload['baseline_scanned_rows']:>5} "
                        f"people={payload['pruned_people_total']}/{payload['baseline_people_total']} "
                        f"fallback={code}"
                    )
                    if payload["verdict"] == "MISMATCH":
                        for item in payload["mismatches"][:5]:
                            print(
                                f"      ✗ 定位 {item['partition_id']} 年龄段={item['age_band']} "
                                f"裁剪={item['pruned_people']} 基准={item['baseline_people']}"
                            )
                        print(f"      该次裁剪结果已拒绝输出（result_released=0）")
            except Exception as exc:  # 单条失败不影响其他查询；不留 completed 账目，续跑自动重试
                outcome.errors += 1
                if verbose:
                    print(f"  [{qid}] ERROR {exc}")
                    traceback.print_exc()
        if verbose:
            print(
                f"[run] 完成：求值 {outcome.processed}，跳过已完成 {outcome.skipped}，"
                f"基准一致 {outcome.matched}，不一致 {outcome.mismatched}，"
                f"异常 {outcome.errors}，回退触发 {outcome.fallback} 次"
            )
            if outcome.skipped:
                print("[run] 已完成查询账目保留，未重复计费；`run --force` 可全部重算")
        return outcome
    finally:
        conn.close()


def cmd_run(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    try:
        outcome = run_queries(
            cfg,
            query_id=args.query_id,
            force=args.force,
            limit=args.limit,
        )
    except RuntimeError as exc:
        print(f"[run] 错误: {exc}", file=sys.stderr)
        print("[run] 请先依次执行 `python3 main.py generate` 与 `python3 main.py partition`",
              file=sys.stderr)
        return 1
    if outcome.errors or outcome.mismatched:
        return 2 if outcome.mismatched else 1
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    conn = connect(cfg.db_file)
    try:
        init_schema(conn)
        output = render_diagnostic(
            conn,
            query_id=args.query_id,
            as_json=args.json,
            show_decisions=args.decisions,
            compact=args.table,
        )
        if not output:
            print("尚无查询账目，请先执行 `python -m flowkernel run`")
            return 1
        print(output)
        return 0
    finally:
        conn.close()


def cmd_partitions(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    conn = connect(cfg.db_file)
    try:
        init_schema(conn)
        print(render_partitions(
            conn, as_json=args.json, province=args.province, month=args.month,
        ))
        return 0
    finally:
        conn.close()


def cmd_crosscheck(args: argparse.Namespace) -> int:
    cfg = _load_cfg(args)
    conn = connect(cfg.db_file)
    try:
        init_schema(conn)
        results = crosscheck_accounts(conn, cfg, args.query_id)
        if not results:
            print("尚无查询账目，请先执行 `python -m flowkernel run`")
            return 1
        print(render_crosscheck(results))
        return 0 if all(item["ok"] for item in results) else 2
    finally:
        conn.close()


def cmd_all(args: argparse.Namespace) -> int:
    gen_args = argparse.Namespace(config=args.config)
    code = cmd_generate(gen_args)
    if code != 0:
        return code
    part_args = argparse.Namespace(config=args.config)
    code = cmd_partition(part_args)
    if code != 0:
        return code
    run_args = argparse.Namespace(config=args.config, query_id=None, force=False, limit=None)
    outcome = run_queries(_load_cfg(run_args))
    cc_args = argparse.Namespace(config=args.config, query_id=None)
    code = cmd_crosscheck(cc_args)
    report_args = argparse.Namespace(
        config=args.config, query_id=None, json=False, decisions=False, table=True,
    )
    cmd_report(report_args)
    if outcome.mismatched or outcome.errors or code != 0:
        return 2
    print("\n[all] 全流程完成：生成 -> 分区 -> 求值核对 -> 摘要交叉核对 -> 诊断表")
    print("[all] 详细逐查询诊断: python -m flowkernel report")
    print("[all] 逐分区判定依据: python -m flowkernel report --decisions")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m flowkernel",
        description="跨省流动分区裁剪核验内核：固定种子生成、两级分区、参数归一、"
                    "裁剪求值、全量基准核对与账目续跑（仅依赖 Python 标准库 + sqlite3）",
    )
    parser.add_argument("--version", action="version", version=f"flowkernel {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--config", default=None,
        help="生成器配置 JSON 路径（默认 config/generator_config.json）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser(
        "generate", parents=[common],
        help="固定种子生成记录与模板，重建本地数据库与原始记录表",
    )
    p_gen.set_defaults(func=cmd_generate)

    p_part = sub.add_parser(
        "partition", parents=[common],
        help="按流入省份×统计月份建立两级分区并持久化摘要",
    )
    p_part.set_defaults(func=cmd_partition)

    p_run = sub.add_parser(
        "run", parents=[common],
        help="逐查询归一/裁剪/求值/基准核对并写入账目（支持中断续跑）",
    )
    p_run.add_argument("--query-id", default=None, help="只重算指定查询标识（如 Q001）")
    p_run.add_argument("--force", action="store_true", help="忽略已完成账目，全部重算")
    p_run.add_argument("--limit", type=int, default=None, help="本轮最多处理的待办查询数")
    p_run.set_defaults(func=cmd_run)

    p_rep = sub.add_parser(
        "report", parents=[common], help="逐查询诊断视图（读取持久化账目）",
    )
    p_rep.add_argument("--query-id", default=None, help="只显示指定查询")
    p_rep.add_argument("--json", action="store_true", help="以 JSON 输出账目")
    p_rep.add_argument("--decisions", action="store_true", help="附带每个分区的裁剪判定依据")
    p_rep.add_argument("--table", action="store_true", help="紧凑汇总表")
    p_rep.set_defaults(func=cmd_report)

    p_parts = sub.add_parser(
        "partitions", parents=[common], help="输出分区键/行数/人数合计/年龄段分布摘要",
    )
    p_parts.add_argument("--json", action="store_true")
    p_parts.add_argument("--province", default=None, help="按两位编码或名称过滤省份")
    p_parts.add_argument("--month", type=int, default=None, help="按 YYYYMM 过滤月份")
    p_parts.set_defaults(func=cmd_partitions)

    p_cc = sub.add_parser(
        "crosscheck", parents=[common],
        help="用分区摘要重新推算命中分区与扫描行数并核对账目",
    )
    p_cc.add_argument("--query-id", default=None)
    p_cc.set_defaults(func=cmd_crosscheck)

    p_all = sub.add_parser(
        "all", parents=[common],
        help="依次执行 generate、partition、run、crosscheck 与汇总报告",
    )
    p_all.set_defaults(func=cmd_all)

    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    if hasattr(args, "func"):
        return int(args.func(args) or 0)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
