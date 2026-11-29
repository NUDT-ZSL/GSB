"""命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .evaluation import evaluate_seed
from .generator import generate_sample, save_generated_sample
from .io import InputValidationError, load_generated_workspace
from .models import SampleInput
from .reporting import build_report, load_report, save_region_csv, save_report
from .workbench import WorkbenchSession


def _session_from_workspace(root: str | Path) -> WorkbenchSession:
    workspace = load_generated_workspace(root)
    sample = SampleInput(
        sample_id=workspace.sample_id,
        images_srgb=workspace.images,
        object_mask=workspace.object_mask,
        region_mask=workspace.region_mask,
        recipes=workspace.recipes,
        region_names=workspace.region_names,
    )
    return WorkbenchSession(sample)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="陶瓷釉色多光源融合取色、反光抑制与配方归因工作台"
    )
    sub = parser.add_subparsers(dest="command")

    gen = sub.add_parser("generate", help="按固定种子生成测试样本")
    gen.add_argument("--seed", type=int, default=42)
    gen.add_argument("--width", type=int, default=640)
    gen.add_argument("--height", type=int, default=480)
    gen.add_argument("--output", type=Path, default=Path("samples/demo"))

    analyze = sub.add_parser("analyze", help="分析已生成工作区并输出报告")
    analyze.add_argument("workspace", type=Path)
    analyze.add_argument("--report", type=Path, default=Path("reports/report.json"))
    analyze.add_argument("--csv", type=Path, default=Path("reports/regions.csv"))

    evaluate = sub.add_parser("evaluate", help="对解析真值执行端到端验收")
    evaluate.add_argument("--seed", type=int, default=42)
    evaluate.add_argument("--json", action="store_true", help="输出 JSON 而非文本")

    report = sub.add_parser("report", help="回读并校验 JSON 报告")
    report.add_argument("path", type=Path)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        from .ui import launch

        launch()
        return 0

    if args.command == "generate":
        sample = generate_sample(args.seed, args.width, args.height)
        root = save_generated_sample(sample, args.output)
        print(f"已生成：{root}（{args.width}×{args.height}，seed={args.seed}）")
        for spec in sample.region_specs:
            print(
                f"  分区 {spec.id} {spec.name}: {spec.fault_type}, "
                f"参考 Lab={spec.design_lab}"
            )
        return 0

    if args.command == "analyze":
        try:
            session = _session_from_workspace(args.workspace)
        except InputValidationError as exc:
            print(f"输入错误：{exc}", file=sys.stderr)
            return 2
        report = build_report(session)
        save_report(report, args.report)
        save_region_csv(report, args.csv)
        print(f"报告：{args.report}")
        print(f"分区表：{args.csv}")
        print("超限排序：" + ", ".join(
            f"#{item['rank']} 分区{item['region_id']} ΔE={item['delta_e_00']:.2f}"
            for item in report["over_limit_ranking"]
        ))
        print("返工：" + (", ".join(str(item["region_id"]) for item in report["rework_list"]) or "无"))
        print("补拍：" + (", ".join(str(item["region_id"]) for item in report["reshoot_list"]) or "无"))
        return 0

    if args.command == "evaluate":
        result = evaluate_seed(args.seed)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"端到端验收 seed={args.seed}：{'通过' if result['passed'] else '未通过'}")
            for item in result["checks"]:
                print(f"  [{'PASS' if item['passed'] else 'FAIL'}] {item['name']}：{item['detail']}")
        return 0 if result["passed"] else 1

    if args.command == "report":
        try:
            report = load_report(args.path)
        except ValueError as exc:
            print(f"报告回读失败：{exc}", file=sys.stderr)
            return 2
        print(f"报告有效：{report['sample_id']}，{len(report['regions'])} 个分区")
        print("返工：" + (", ".join(str(item["region_id"]) for item in report["rework_list"]) or "无"))
        print("补拍：" + (", ".join(str(item["region_id"]) for item in report["reshoot_list"]) or "无"))
        return 0

    parser.error("未知命令")
    return 2

