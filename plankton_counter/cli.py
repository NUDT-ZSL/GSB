"""命令行入口：generate / run / evaluate / demo。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import Config
from .evaluate import evaluate_run
from .generator import generate_dataset
from .pipeline import run_pipeline
from . import report as report_mod

DEFAULT_DATA_DIR = "data/plankton_demo"
DEFAULT_OUT_DIR = "outputs/demo"


def _add_common(sub: argparse.ArgumentParser) -> None:
    sub.add_argument("--data-dir", default=DEFAULT_DATA_DIR, help="样本数据集目录（含 manifest.csv）")
    sub.add_argument("--out-dir", default=None, help="产物输出目录")
    sub.add_argument("--seed", type=int, default=Config.seed, help="确定性生成种子")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="plankton_counter",
        description="离线浮游生物显微视野定位/分类/计数与密度统计组件",
    )
    subparsers = parser.add_subparsers(dest="command")

    gen = subparsers.add_parser("generate", help="生成确定性样本数据集与视野记录")
    _add_common(gen)
    gen.set_defaults(handler=cmd_generate)

    run = subparsers.add_parser("run", help="运行检测-统计流水线")
    _add_common(run)
    run.set_defaults(handler=cmd_run)

    eva = subparsers.add_parser("evaluate", help="用 ground_truth.json 核对结果")
    _add_common(eva)
    eva.set_defaults(handler=cmd_evaluate)

    demo = subparsers.add_parser("demo", help="生成样本 -> 流水线 -> 真值评估 一键运行")
    _add_common(demo)
    demo.add_argument("--strict", action="store_true", help="验收门槛未全部通过时以非零码退出")
    demo.set_defaults(handler=cmd_demo)

    return parser


def cmd_generate(args: argparse.Namespace) -> int:
    config = Config(seed=args.seed)
    meta = generate_dataset(args.data_dir, config)
    print(f"[generate] 已生成 {meta['num_fields']} 个视野、{meta['num_objects']} 个真值个体")
    print(f"[generate] 数据目录: {Path(args.data_dir).resolve()}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    config = Config(seed=args.seed)
    out_dir = args.out_dir or DEFAULT_OUT_DIR
    result = run_pipeline(args.data_dir, out_dir, config)
    _print_summary(result)
    print(f"[run] 报告: {Path(result.paths['report_md']).resolve()}")
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    out_dir = args.out_dir or DEFAULT_OUT_DIR
    evaluation = evaluate_run(args.data_dir, out_dir, Config(seed=args.seed))
    _print_evaluation(evaluation)
    return 0 if evaluation["acceptance_passed"] else 2


def cmd_demo(args: argparse.Namespace) -> int:
    config = Config(seed=args.seed)
    out_dir = args.out_dir or DEFAULT_OUT_DIR
    print("=" * 72)
    print("步骤 1/3：内置确定性生成器合成样本（不依赖网络/外部数据）")
    meta = generate_dataset(args.data_dir, config)
    print(f"  -> {meta['num_fields']} 个视野 / {meta['num_objects']} 个真值个体 / seed={args.seed}")

    print("=" * 72)
    print("步骤 2/3：运行定位-切分-分类-去重-密度-栅格流水线")
    result = run_pipeline(args.data_dir, out_dir, config)
    _print_summary(result)

    print("=" * 72)
    print("步骤 3/3：对照已知真值核对验收指标")
    evaluation = evaluate_run(args.data_dir, out_dir, config)
    report_text = report_mod.render_markdown_report(result, evaluation)
    result.paths["report_md"].write_text(report_text, encoding="utf-8")
    _print_evaluation(evaluation)
    print("=" * 72)
    print(f"完整报告: {Path(result.paths['report_md']).resolve()}")
    print(f"评估报告: {Path(out_dir) / 'evaluation.md'}")
    if args.strict and not evaluation["acceptance_passed"]:
        print("[demo] 验收门槛未全部通过（--strict）")
        return 3
    return 0


def _print_summary(result) -> None:
    print(f"  记录 {len(result.records)} | 采纳 {len(result.fields)} | "
          f"拒收 {len(result.rejections)} | 检测框 {sum(len(f.detections) for f in result.fields)}")
    for rejection in result.rejections:
        print(f"  [拒收] {rejection.details.get('field_id')} "
              f"{rejection.code}: {rejection.message}")
    for group in result.groups:
        print(f"  [去重] {group.group_id}: 保留 {group.keeper}，合并 {', '.join(group.merged)}")
    review_total = sum(1 for f in result.fields for d in f.detections if d.review)
    print(f"  待复核项 {review_total}；产物目录: {Path(result.out_dir).resolve()}")


def _print_evaluation(evaluation: dict) -> None:
    det = evaluation["detection"]
    density = evaluation["density"]
    dedup = evaluation["dedup_check"]
    review = evaluation["review_check"]
    rejection = evaluation["rejection_check"]
    print(f"  检测 Precision={det['precision']:.4f} Recall={det['recall']:.4f} "
          f"F1={det['f1']:.4f} 类别准确率={det['class_accuracy']:.4f}")
    print(f"  分层密度平均相对误差={density['mean_abs_relative_error']*100:.2f}% "
          f"总计数误差={density['total_relative_error']*100:.2f}%")
    print(f"  去重匹配={dedup['exact_match']} ({dedup['predicted_groups_count']}/{dedup['expected_groups_count']} 组) "
          f"拒收匹配={rejection['match']} 复核召回={review['expected_recall']:.4f}")
    failed = [name for name, ok in evaluation["acceptance_checks"].items() if not ok]
    if failed:
        print(f"  未通过门槛: {', '.join(failed)}")
    else:
        print("  全部验收门槛通过 ✔")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    if argv is None:
        argv = sys.argv[1:]
    known_commands = {"generate", "run", "evaluate", "demo", "-h", "--help"}
    if not argv or argv[0] not in known_commands:
        argv = ["demo", *argv]
    args = parser.parse_args(argv)
    handler = args.handler
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
