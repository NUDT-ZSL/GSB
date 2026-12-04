"""命令行入口：

    python -m jewelry_review generate   # 仅生成合成图像/真值/预标注参考
    python -m jewelry_review run       # 生成 + 候选复检 + 配对 + 报告 + 一致性核对（默认）
    python -m jewelry_review repro     # 仅执行固定种子双跑一致性核对
    python -m jewelry_review fixture   # 运行人工构造矛盾组的择优配对验收
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .acceptance_fixture import run_fixture_demo
from .config import load_config
from .pipeline import run_all, run_pipeline
from .reproducibility import verify_reproducibility
from .synthesis import generate_dataset


def default_config_path() -> Path:
    return Path(__file__).resolve().parent.parent / "config" / "jewelry_review.json"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jewelry_review",
        description="珠宝镶嵌件缺陷候选复检、规则裁决与同组偏好配对组件（本机确定性运行）。",
    )
    parser.add_argument("--config", default=str(default_config_path()), help="配置文件路径（默认 config/jewelry_review.json）")
    parser.add_argument("--version", action="version", version=f"jewelry_review {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("generate", help="按固定种子生成合成图像、内嵌真值与预标注参考")
    run_parser = sub.add_parser("run", help="运行完整候选复检与配对流程并产出全部报告（默认命令）")
    run_parser.add_argument("--no-repro", action="store_true", help="跳过固定种子双跑一致性核对")
    run_parser.add_argument("--no-fixture", action="store_true", help="跳过人工构造夹具验收")
    run_parser.add_argument("--strict", action="store_true", help="一致性/夹具/GT 核对任一失败时以非零码退出")
    sub.add_parser("repro", help="重复执行两次全流程并输出一致性核对报告")
    sub.add_parser("fixture", help="运行人工构造类别矛盾组的择优配对检查")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    command = args.command or "run"
    cfg = load_config(args.config)
    print(f"[jewelry_review] 配置: {args.config}")
    print(f"[jewelry_review] 固定种子: {cfg['seed']}")

    if command == "generate":
        records = generate_dataset(cfg)
        print(f"[generate] 已生成 {len(records)} 张图像及真值/参考文件:")
        for record in records:
            print(f"  - {record['image_id']} ({record['scenario']}): {record['defect_count']} 个真值缺陷")
        return 0

    if command == "repro":
        report = verify_reproducibility(cfg)
        print(f"[repro] 一致性结论: {'完全一致' if report['identical'] else '存在差异'}")
        for dim in report["dimensions"]:
            print(f"  - {dim['dimension']}: {'一致' if dim['match'] else '不一致'} "
                  f"(A={dim['count_a']}, B={dim['count_b']})")
        for source in report["difference_sources"]:
            print(f"  * {source}")
        print(f"[repro] 报告: outputs/consistency/consistency_report.md")
        return 0 if report["identical"] else 1

    if command == "fixture":
        result = run_fixture_demo(cfg)
        for check in result["checks"]:
            print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['check']}")
            if not check["passed"]:
                print(f"         {check['detail']}")
        print(f"[fixture] 全部通过: {result['all_checks_passed']}；结果: outputs/acceptance_fixture/contradiction_pairing_result.json")
        return 0 if result["all_checks_passed"] else 1

    if command == "run":
        result = run_all(cfg, run_repro=not args.no_repro, run_fixture=not args.no_fixture)
        bundle = result["bundle"]
        stats = bundle["stats"]
        print("[run] 流水线完成：")
        print(f"  图像 {stats['totals']['images']}，候选 {stats['totals']['candidates']}，"
              f"组 {stats['totals']['candidate_groups']}")
        print(f"  接受 {stats['totals']['accepted_candidates']} / 拒绝 {stats['totals']['rejected_candidates']}，"
              f"偏好对 {stats['totals']['preference_pairs']}，不可配对组 {stats['totals']['unpaired_groups']}")
        print(f"  人工复检清单 {stats['totals']['manual_review_groups']} 组")
        gt = bundle["evaluation"]
        print(f"  GT 核对: 接受精确率={gt['accepted_precision_against_gt']}, "
              f"拒绝理由一致率={gt['rejection_reason_consistency_rate']}, overall={gt['checks']['overall_pass']}")
        if result["consistency"]:
            print(f"  重跑一致性: {'完全一致' if result['consistency']['identical'] else '存在差异'}")
        if result["fixture"]:
            print(f"  人工夹具验收: {'全部通过' if result['fixture']['all_checks_passed'] else '存在失败'}")
        print("[run] 报告目录: outputs/reports/quality_adjudication_report.md")

        if args.strict:
            failures = []
            if result["consistency"] and not result["consistency"]["identical"]:
                failures.append("reproducibility")
            if result["fixture"] and not result["fixture"]["all_checks_passed"]:
                failures.append("fixture")
            if not gt["checks"]["overall_pass"]:
                failures.append("gt_evaluation")
            if failures:
                print(f"[run] --strict 校验失败: {failures}", file=sys.stderr)
                return 2
        return 0

    parser.error(f"未知命令: {command}")
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
