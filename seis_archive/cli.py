"""命令行入口：样本生成 / 装载 / 归档 / 区间回取 / 全量基准 / 验收 / 账目回看 / 一键流水线。

用法示例：
    python -m seis_archive.cli run-all
    python -m seis_archive.cli gen-sample
    python -m seis_archive.cli archive
    python -m seis_archive.cli benchmark
    python -m seis_archive.cli query --all
    python -m seis_archive.cli verify
    python -m seis_archive.cli ledger show q05_sta02_overlap
"""
from __future__ import annotations
import argparse
import sys
from pathlib import Path

from . import paths
from .archive import archive_sample
from .benchmark import run_baseline
from .ledger import Ledger
from .loader import load_report_dict, load_sample
from .model import dump_json
from .report import write_run_report
from .retrieve import run_query_all
from .sample_gen import DEFAULT_SEED, generate_sample
from .verify import run_verification


def _add_sample_run_args(parser: argparse.ArgumentParser, *, with_run: bool = True) -> None:
    parser.add_argument("--sample-dir", type=Path, default=paths.DEFAULT_SAMPLE_DIR,
                        help=f"样本目录（默认 {paths.DEFAULT_SAMPLE_DIR}）")
    if with_run:
        parser.add_argument("--run-dir", type=Path, default=paths.DEFAULT_RUN_DIR,
                            help=f"运行目录（默认 {paths.DEFAULT_RUN_DIR}）")


def _cmd_gen_sample(args: argparse.Namespace) -> int:
    manifest = generate_sample(args.sample_dir, seed=args.seed)
    print(f"[gen-sample] 固定种子 {args.seed} 样本已写入 {args.sample_dir}")
    print(f"[gen-sample] 数据集 {len(manifest['datasets'])} 个，"
          f"查询 {manifest['files'][paths.QUERIES_NAME]['queries']} 条，"
          f"损坏注入 {manifest['files'][paths.INJECTIONS_NAME]['corrupt_payload']} 处，"
          f"删块注入 {manifest['files'][paths.INJECTIONS_NAME]['remove_block_file']} 处")
    print(f"[gen-sample] 真值波形: {args.sample_dir / paths.INPUT_DIRNAME / paths.WAVEFORMS_NPZ_NAME}")
    return 0


def _cmd_load(args: argparse.Namespace) -> int:
    bundle = load_sample(args.sample_dir)
    report = load_report_dict(bundle)
    out_path = paths.reports_dir(args.run_dir) / paths.LOAD_REPORT_NAME
    out_path.parent.mkdir(parents=True, exist_ok=True)
    dump_json(out_path, report)
    print(f"[load] 记录 {report['total_records']} 条，有效 {report['valid_records']}，"
          f"装载错误 {report['load_error_count']} 条 -> {out_path}")
    for err in report["errors"]:
        print(f"  - [{err['record_id']}] {err['field_path']} {err['code']}: {err['message']}")
    print(f"[load] 块序号索引预览: {out_path}（block_index_preview 字段）")
    return 0


def _cmd_archive(args: argparse.Namespace) -> int:
    result = archive_sample(
        args.sample_dir, args.run_dir, apply_injections=not args.no_injections
    )
    comp = result["compression"]["overall"]
    load = result["load_report"]
    actions = result["injection_log"].get("actions", [])
    print(f"[archive] 有效记录 {load['valid_records']}，装载错误 {load['load_error_count']} 条")
    print(f"[archive] 块 {comp['block_count']} 个；原始 {comp['raw_bytes']}B -> "
          f"载荷 {comp['encoded_payload_bytes']}B；压缩比 {comp['compression_ratio']:.3f}x，"
          f"节省 {comp['space_saved_pct']:.2f}%；编码 {comp['codec_counts']}")
    print(f"[archive] 清单: {args.run_dir / paths.ARCHIVE_MANIFEST_NAME}")
    print(f"[archive] 压缩账目: {paths.reports_dir(args.run_dir) / paths.COMPRESSION_REPORT_NAME}")
    if actions:
        print(f"[archive] 已应用故障注入 {len(actions)} 项 -> "
              f"{args.run_dir / paths.INJECTION_LOG_NAME}")
        for action in actions:
            print(f"  - {action['action']} {action['block_id']}")
    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    account = run_baseline(args.run_dir)
    overall = account["overall"]
    print(f"[benchmark] 全量顺序解码 {overall['total_blocks']} 块"
          f"（ok={overall['ok_blocks']}, bad={overall['bad_blocks']}）")
    print(f"[benchmark] 载荷总字节 {overall['total_compressed_bytes']}，"
          f"原始总字节 {overall['total_raw_bytes']}，压缩比 {overall['compression_ratio']:.3f}x，"
          f"耗时 {account['wall_seconds']}s")
    print(f"[benchmark] 账目: {paths.baseline_dir(args.run_dir) / paths.BASELINE_ACCOUNT_NAME}")
    return 0


def _cmd_query(args: argparse.Namespace) -> int:
    query_ids = args.query_id or None
    outcomes = run_query_all(
        args.sample_dir, args.run_dir, query_ids=query_ids, use_ledger=not args.no_ledger
    )
    print(f"[query] 完成 {len(outcomes)} 次回取，账目已写入 "
          f"{paths.ledger_path(args.run_dir)}")
    for qid, outcome in outcomes.items():
        res = outcome.result
        acc = res["account"]
        cred = res["credibility"]
        bc = res.get("baseline_comparison", {})
        save = bc.get("savings_vs_archive_pct")
        save_text = f"，相对全量节省 {save}%" if save is not None else ""
        print(
            f"  - {qid} [{res['scenario']}] 命中 {acc['hit_blocks']} 块，"
            f"解码 {acc['total_decoded_compressed_bytes']}B，"
            f"片段 有效{res['fragment']['valid_count']}/"
            f"修复{res['fragment']['repaired_count']}/缺口{res['fragment']['gap_count']}，"
            f"可信度={cred['status']}{save_text}"
        )
        print(f"      片段: {args.run_dir / res['fragment']['npz']}")
        print(f"      账目: {paths.outputs_dir(args.run_dir) / f'retrieval_{qid}.json'}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    report = run_verification(args.sample_dir, args.run_dir)
    summary = report["summary"]
    print(f"[verify] 顶层检查 {summary['top_level_checks']} 项，"
          f"失败 {summary['top_level_failed']}")
    print(f"[verify] 查询 {summary['queries_passed']}/{summary['queries']} 通过；"
          f"细项 {summary['query_checks'] - summary['query_checks_failed']}/"
          f"{summary['query_checks']} 通过，失败 {summary['query_checks_failed']}")
    for qr in report["queries"]:
        if not qr.get("passed"):
            print(f"  [FAIL] {qr['query_id']}: {qr.get('error', '存在失败细项')}")
            for check in qr.get("checks", []):
                if not check["passed"]:
                    print(f"         - {check['id']} {check['title']}: {check.get('detail', '')}")
    for check in report["checks"]:
        if not check["passed"]:
            print(f"  [FAIL] {check['id']} {check['title']}: {check.get('detail', '')}")
    print(f"[verify] 报告: {paths.reports_dir(args.run_dir) / paths.VERIFY_REPORT_NAME}")
    print(f"[verify] 结论: {'PASS' if report['all_passed'] else 'FAIL'}")
    return 0 if report["all_passed"] else 1


def _cmd_report(args: argparse.Namespace) -> int:
    path = write_run_report(args.run_dir)
    print(f"[report] 已生成 {path}")
    return 0


def _cmd_run_all(args: argparse.Namespace) -> int:
    print("=== 1/5 生成固定种子样本 ===")
    generate_sample(args.sample_dir, seed=args.seed)
    print("=== 2/5 装载校验 + 归档 + 故障注入 ===")
    archive_sample(args.sample_dir, args.run_dir, apply_injections=True)
    print("=== 3/5 全量顺序解码基准 ===")
    run_baseline(args.run_dir)
    print("=== 4/5 区间回取并写入 SQLite 账目 ===")
    run_query_all(args.sample_dir, args.run_dir)
    print("=== 5/5 真值与基准验收 ===")
    report = run_verification(args.sample_dir, args.run_dir)
    report_path = write_run_report(args.run_dir, report)
    print(f"[run-all] 运行报告: {report_path}")
    print(f"[run-all] 验收报告: {paths.reports_dir(args.run_dir) / paths.VERIFY_REPORT_NAME}")
    if report["all_passed"]:
        print("[run-all] 全部验收通过 ✅")
        return 0
    print("[run-all] 验收存在失败 ❌，请查看 verify_report.json")
    return 1


def _cmd_ledger_list(args: argparse.Namespace) -> int:
    with Ledger(paths.ledger_path(args.run_dir)) as ledger:
        rows = ledger.list_queries()
    if not rows:
        print("SQLite 账目中暂无回取记录，请先运行 query。")
        return 0
    print(f"{'query_id':<38} {'场景':<32} {'命中':>4} {'解码B':>10} {'有效':>6} {'缺口':>5} {'可信度':<10} 次数")
    for row in rows:
        print(
            f"{row['query_id']:<38} {str(row['scenario']):<32} {row['blocks_hit']:>4} "
            f"{row['total_compressed_bytes']:>10} {row['valid_samples']:>6} "
            f"{row['gap_samples']:>5} {row['credibility_status']:<10} {row['execution_count']}"
        )
    print(f"\n数据库: {paths.ledger_path(args.run_dir)}")
    return 0


def _cmd_ledger_show(args: argparse.Namespace) -> int:
    with Ledger(paths.ledger_path(args.run_dir)) as ledger:
        snap = ledger.get_snapshot(args.query_id)
    if snap is None:
        print(f"未找到查询账目: {args.query_id}")
        return 1
    run = snap["run"]
    print(f"查询 {run['query_id']} ({run['scenario']}) {run['station']}/{run['channel']}")
    print(f"  时刻: {run['start_time']} -> {run['end_time']}")
    print(f"  序号: [{run['idx_start']},{run['idx_end']}) 片段 {run['fragment_samples']} 点 "
          f"(有效 {run['valid_samples']}, 修复 {run['repaired_samples']}, 缺口 {run['gap_samples']})")
    print(f"  可信度: {run['credibility_status']}；执行次数 {run['execution_count']}")
    print("\n命中块与块内偏移:")
    for hit in snap["block_hits"]:
        print(
            f"  #{hit['hit_order']} {hit['block_id']} [{hit['seq_start']},{hit['seq_end']}) "
            f"off={hit['offset_start']} n={hit['decode_count']} codec={hit['codec']} "
            f"status={hit['digest_status']}"
        )
    print("\n采样区间来源（provenance_intervals）:")
    for iv in snap["provenance_intervals"]:
        print(
            f"  {iv['interval_order']:>2} [{iv['seq_start']},{iv['seq_end']}) "
            f"{iv['kind']:<8} src={iv['source_block_id']} "
            f"off=[{iv['source_offset_start']},{iv['source_offset_end']}) "
            f"valid={bool(iv['valid'])} {iv['note']}"
        )
    print("\n裁决记录（adjudications）:")
    for adj in snap["adjudications"]:
        print(f"  {adj['adjudication_order']:>2} [{adj['seq_start']},{adj['seq_end']}) "
              f"{adj['kind']}: {adj['detail']}")
    acc = snap["decode_account"]
    if acc:
        print("\n解码账目:")
        for key in (
            "hit_blocks", "blocks_read", "blocks_missing", "hit_compressed_bytes",
            "hit_raw_bytes", "window_raw_bytes", "repair_assist_blocks",
            "repair_extra_blocks", "total_decoded_compressed_bytes",
            "baseline_archive_compressed_bytes", "savings_vs_archive_bytes",
            "savings_vs_archive_pct",
        ):
            print(f"  {key} = {acc[key]}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m seis_archive.cli",
        description="GSB 地震波形归档与区间回取内核（固定样本、本机反复运行、无需网络）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("gen-sample", help="按固定种子生成样本/配置/查询/注入")
    _add_sample_run_args(p_gen, with_run=False)
    p_gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_gen.set_defaults(func=_cmd_gen_sample)

    p_load = sub.add_parser("load", help="装载并校验记录与块配置，输出错误清单与索引预览")
    _add_sample_run_args(p_load)
    p_load.set_defaults(func=_cmd_load)

    p_archive = sub.add_parser("archive", help="分块、双编码择优、写清单并应用注入")
    _add_sample_run_args(p_archive)
    p_archive.add_argument("--no-injections", action="store_true", help="归档后不应用损坏/删块注入")
    p_archive.set_defaults(func=_cmd_archive)

    p_bench = sub.add_parser("benchmark", help="全量顺序解码基准与字节账目")
    p_bench.add_argument("--run-dir", type=Path, default=paths.DEFAULT_RUN_DIR)
    p_bench.set_defaults(func=_cmd_benchmark)

    p_query = sub.add_parser("query", help="执行区间回取并持久化账目")
    _add_sample_run_args(p_query)
    p_query.add_argument("--all", action="store_true",
                         help="执行样本中的全部查询（默认行为，显式写出便于脚本使用）")
    p_query.add_argument("--query-id", action="append", help="只执行指定 query_id（可多次）")
    p_query.add_argument("--no-ledger", action="store_true", help="不写 SQLite 账目")
    p_query.set_defaults(func=_cmd_query)

    p_verify = sub.add_parser("verify", help="以内嵌真值与全量基准验收")
    _add_sample_run_args(p_verify)
    p_verify.set_defaults(func=_cmd_verify)

    p_report = sub.add_parser("report", help="生成 Markdown 运行报告")
    p_report.add_argument("--run-dir", type=Path, default=paths.DEFAULT_RUN_DIR)
    p_report.set_defaults(func=_cmd_report)

    p_all = sub.add_parser("run-all", help="生成样本 -> 归档 -> 基准 -> 回取 -> 验收 一键流水线")
    _add_sample_run_args(p_all)
    p_all.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_all.set_defaults(func=_cmd_run_all)

    p_ledger = sub.add_parser("ledger", help="回看 SQLite 回取账目")
    ledger_sub = p_ledger.add_subparsers(dest="ledger_command", required=True)
    p_llist = ledger_sub.add_parser("list", help="列出全部查询账目")
    p_llist.add_argument("--run-dir", type=Path, default=paths.DEFAULT_RUN_DIR)
    p_llist.set_defaults(func=_cmd_ledger_list)
    p_lshow = ledger_sub.add_parser("show", help="查看某查询的来源区间与裁决")
    p_lshow.add_argument("query_id")
    p_lshow.add_argument("--run-dir", type=Path, default=paths.DEFAULT_RUN_DIR)
    p_lshow.set_defaults(func=_cmd_ledger_show)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (KeyError, ValueError, FileNotFoundError) as exc:
        print(f"[error] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
