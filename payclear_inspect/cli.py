"""巡检修复主入口命令行。

子命令：
  generate  生成确定性备份集（含校验清单与损坏注入描述）
  run       逐文件巡检、修复、复检并按批次持久化（支持断点续跑）
  report    由块级记录生成完整性审计报告（JSON + 中文文本）
  demo      一键串联 generate -> run -> report，并打印文本报告
"""

import argparse
import sys

from . import generator, manifest, report, store


def _print(message):
    print(message, flush=True)


def cmd_generate(args):
    manifest_doc, plan_doc, paths = generator.generate(
        seed=args.seed,
        root=args.root,
        batch_id=args.batch_id,
        block_size=args.block_size,
        clean=not args.no_clean,
    )
    _print("已生成备份批次: %s" % manifest_doc["batch_id"])
    _print("  文件数: %d" % len(manifest_doc["files"]))
    _print("  清单:   %s" % paths["manifest"])
    _print("  损坏注入描述: %s" % paths["corruption_plan"])
    _print("  记录目录: %s" % paths["records_dir"])
    return 0


def cmd_run(args):
    manifest_doc = manifest.load_json(
        manifest.manifest_path(args.root, args.batch_id)
    )
    records, skipped, processed = store.run_batch(
        manifest_doc,
        args.root,
        args.batch_id,
        max_files=args.max_files,
        crash_after=args.crash_after,
    )
    _print("批次 %s 本次处理 %d 个文件，跳过已完成 %d 个"
           % (args.batch_id, len(processed), len(skipped)))
    for record in records:
        inspection = record["inspection"]
        repair = record["repair"]
        _print(
            "  %s: 巡检=%s 损坏块=%d 修复成功=%d 修复失败=%d 结论=%s"
            % (
                record["file_name"],
                inspection["status"],
                len(inspection["corrupted_blocks"]),
                repair["repaired_block_count"],
                repair["failed_block_count"],
                repair["outcome"],
            )
        )
    return 0


def cmd_report(args):
    doc, text_path = report.write_report(args.root, args.batch_id)
    _print("审计报告已写出:")
    _print("  JSON: %s" % manifest.report_json_path(args.root, args.batch_id))
    _print("  文本: %s" % text_path)
    if not doc["recompute_check"]["all_consistent"]:
        _print("警告: 块级记录复算不一致！")
        return 2
    if doc["pending_files"]:
        _print("提示: 仍有 %d 个文件未完成巡检修复" % len(doc["pending_files"]))
    return 0


def cmd_demo(args):
    cmd_generate(args)
    run_args = argparse.Namespace(
        root=args.root, batch_id=args.batch_id,
        max_files=None, crash_after=None,
    )
    cmd_run(run_args)
    code = cmd_report(args)
    text_path = manifest.report_text_path(args.root, args.batch_id)
    with open(text_path, "r", encoding="utf-8") as handle:
        _print("\n" + handle.read())
    return code


def build_parser():
    parser = argparse.ArgumentParser(
        prog="payclear-inspect",
        description="支付清算备份集块级 CRC32C 巡检与纠删码修复内核（纯标准库）",
    )
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default="localdata", help="本地数据根目录")
    common.add_argument(
        "--batch-id", default=None, help="批次号，默认 batch_seed<seed>"
    )
    common.add_argument("--seed", type=int, default=generator.DEFAULT_SEED)
    common.add_argument(
        "--block-size", type=int, default=manifest.DEFAULT_BLOCK_SIZE
    )

    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser(
        "generate", parents=[common], help="生成确定性备份集"
    )
    gen.add_argument("--no-clean", action="store_true",
                     help="不清理已有批次目录（默认清理以保证可重复）")
    gen.set_defaults(func=cmd_generate)

    run = sub.add_parser(
        "run", parents=[common], help="巡检并修复（可断点续跑）"
    )
    run.add_argument("--max-files", type=int, default=None,
                     help="本次最多处理的新文件数，用于分批/模拟中断")
    run.add_argument("--crash-after", type=int, default=None,
                     help="测试钩子：处理指定数量文件后模拟进程中断")
    run.set_defaults(func=cmd_run)

    rep = sub.add_parser("report", parents=[common], help="生成审计报告")
    rep.set_defaults(func=cmd_report)

    demo = sub.add_parser(
        "demo", parents=[common],
        help="一键生成、巡检修复并出报告",
    )
    demo.add_argument("--no-clean", action="store_true")
    demo.set_defaults(func=cmd_demo)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.batch_id is None:
        args.batch_id = "batch_seed%d" % args.seed
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
