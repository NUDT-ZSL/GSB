"""命令行入口：归档构建、裁剪检索、合并计划、一致性核对。"""

import argparse
import json
import os
import sys

from . import config
from .archive import build_archive
from .db import connect
from .io_utils import write_manifest
from .merge import build_merge_plan, execute_merge
from .query import run_queries, summarize_equivalence
from .report import build_report
from .sample import generate_sample
from .verify import compare_query_stages, verify_partition_stats, write_verification_summary


def _load_queries(out_dir):
    with open(os.path.join(out_dir, "sample", "queries.json"), encoding="utf-8") as handle:
        return json.load(handle)["queries"]


def cmd_sample(args):
    path = generate_sample(args.out)
    print(f"样本与检索请求已生成：{path}")


def cmd_build(args):
    if not os.path.exists(os.path.join(args.out, "sample")):
        generate_sample(args.out)
    result = build_archive(args.out)
    print(
        "归档构建完成：原始记录 {raw_record_count}，活跃分区 {partition_count}，重复淘汰 {duplicate_count}".format(
            **result
        )
    )


def cmd_query(args):
    conn = connect(os.path.join(args.out, "astro_archive.sqlite3"))
    payload = run_queries(conn, _load_queries(args.out), args.out, args.tag)
    conn.close()
    for row in summarize_equivalence(payload):
        print(
            f"{row['query_id']}: 基准 {row['baseline_count']} 条，裁剪 {row['pruned_count']} 条，"
            f"扫描 {row['scanned_partition_count']} 分区，等价={row['equivalent']}"
        )


def cmd_merge_plan(args):
    conn = connect(os.path.join(args.out, "astro_archive.sqlite3"))
    plan = build_merge_plan(conn, args.out)
    conn.close()
    print(
        f"合并计划：{plan['before_partition_count']} -> {plan['estimated_after_partition_count']} 分区，"
        f"估算回收 {plan['estimated_reclaimed_bytes']} 字节"
    )


def cmd_merge_execute(args):
    conn = connect(os.path.join(args.out, "astro_archive.sqlite3"))
    plan = build_merge_plan(conn, args.out)
    result = execute_merge(conn, plan, args.out)
    conn.close()
    print(
        f"合并完成：当前活跃分区 {result['active_partition_count_after']}，"
        f"实际文件回收 {result['actual_file_reclaimed_bytes']} 字节"
    )


def cmd_verify(args):
    conn = connect(os.path.join(args.out, "astro_archive.sqlite3"))
    before_path = os.path.join(args.out, "query_results_before_merge.json")
    after_path = os.path.join(args.out, "query_results_after_merge.json")
    if not (os.path.exists(before_path) and os.path.exists(after_path)):
        raise SystemExit("请先运行 all，或先产出合并前/后两次检索结果")
    with open(before_path, encoding="utf-8") as handle:
        before_payload = json.load(handle)
    with open(after_path, encoding="utf-8") as handle:
        after_payload = json.load(handle)
    merge_rows, _details = compare_query_stages(before_payload, after_payload)
    stats_rows, stats_payload = verify_partition_stats(conn, args.out)
    summary = write_verification_summary(
        args.out, summarize_equivalence(after_payload), merge_rows, stats_payload
    )
    conn.close()
    print(f"总体验收结论：{'通过' if summary['overall_acceptance'] else '不通过'}")


def cmd_report(args):
    path = build_report(args.out)
    print(f"复核报告已写入：{path}")


def cmd_all(args):
    generate_sample(args.out)
    build_result = build_archive(args.out)
    conn = connect(build_result["db_path"])
    before_payload = run_queries(conn, build_result["queries"], args.out, "before_merge")
    plan = build_merge_plan(conn, args.out)
    merge_result = execute_merge(conn, plan, args.out)
    after_payload = run_queries(conn, build_result["queries"], args.out, "after_merge")
    merge_rows, merge_details = compare_query_stages(before_payload, after_payload)
    stats_rows, stats_payload = verify_partition_stats(conn, args.out)
    summary = write_verification_summary(
        args.out,
        summarize_equivalence(after_payload),
        merge_rows,
        stats_payload,
    )
    conn.close()
    report_path = build_report(args.out)
    write_manifest(args.out, exclude=("manifest.sha256",))
    print("=== 归档链路运行完成 ===")
    print(f"输出目录：{args.out}")
    print(
        f"记录：原始 {build_result['raw_record_count']} / 重复淘汰 {build_result['duplicate_count']}；"
        f"分区：{plan['before_partition_count']} -> {merge_result['active_partition_count_after']}"
    )
    print(
        f"空间：估算回收 {plan['estimated_reclaimed_bytes']} B，实际回收 {merge_result['actual_file_reclaimed_bytes']} B"
    )
    print(f"总体验收：{'通过' if summary['overall_acceptance'] else '不通过'}")
    print(f"复核报告：{report_path}")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="astro-archive",
        description="天文台成像观测元数据本地分区归档、裁剪检索、冷季合并与一致性核对",
    )
    parser.add_argument(
        "--out",
        default=config.default_out_dir(),
        help="产物输出目录，默认 ./output",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("sample", help="生成固定种子样本与检索请求").set_defaults(func=cmd_sample)
    sub.add_parser("build", help="构建统一归档模型与初始分区").set_defaults(func=cmd_build)
    query_parser = sub.add_parser("query", help="执行分区裁剪检索并与全表扫描比对")
    query_parser.add_argument("--tag", default="ad_hoc", help="结果文件标签")
    query_parser.set_defaults(func=cmd_query)
    sub.add_parser("merge-plan", help="生成冷分区合并压缩计划").set_defaults(func=cmd_merge_plan)
    sub.add_parser("merge-execute", help="执行冷分区物理合并压缩").set_defaults(func=cmd_merge_execute)
    sub.add_parser("verify", help="执行合并一致性与统计摘要复核").set_defaults(func=cmd_verify)
    sub.add_parser("report", help="生成 Markdown 复核报告").set_defaults(func=cmd_report)
    sub.add_parser("all", help="顺序跑通样本、构建、检索、合并、核对、报告").set_defaults(func=cmd_all)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())

