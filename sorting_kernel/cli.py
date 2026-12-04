"""Command-line interface for the deterministic sorting kernel."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from .acceptance import DEFAULT_SAMPLE_DIR, run_acceptance
from .generator import DEFAULT_SEED, generate_sample
from .model import json_dumps
from .recompute import apply_adjustment, recompute_adjustment
from .simulator import result_summary_text, simulate
from .validation import load_validation_report
from .view import render_adjustment_diff, render_svg, render_text_report


def _write_json(path: str | Path, payload: Any) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json_dumps(payload) + "\n", encoding="utf-8")
    return output


def _load_scenario(path: str | Path) -> Any | None:
    scenario, errors, warnings = load_validation_report(path)
    if errors:
        print(json_dumps({"ok": False, "errors": errors, "warnings": warnings}), file=sys.stderr)
        return None
    if warnings:
        print(json_dumps({"warnings": warnings}), file=sys.stderr)
    return scenario


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sorting-kernel",
        description="本机确定性分拨中心输送拥堵与分拣诊断内核（仅标准库）",
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="按固定种子生成已知瓶颈样本")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--out", default=str(DEFAULT_SAMPLE_DIR), help="样本输出目录")

    validate = subparsers.add_parser("validate", help="校验拓扑、包裹与事件并输出编号错误")
    validate.add_argument("--input", "-i", required=True)
    validate.add_argument("--output", "-o", default=None, help="可选：写出归一化场景 JSON")

    run = subparsers.add_parser("run", help="运行一次确定性推演")
    run.add_argument("--input", "-i", required=True)
    run.add_argument("--output", "-o", default="artifacts/simulation_result.json")
    run.add_argument("--report", default=None, help="可选：文本行程/拥堵报告路径")
    run.add_argument("--svg", default=None, help="可选：SVG 拓扑诊断视图路径")
    run.add_argument("--quiet", action="store_true", help="只输出结果路径")

    diagnose = subparsers.add_parser("diagnose", help="运行推演并写出 JSON、文本报告和 SVG 视图")
    diagnose.add_argument("--input", "-i", required=True)
    diagnose.add_argument("--outdir", "-d", default="artifacts/diagnosis")

    adjust = subparsers.add_parser("adjust", help="调整边容量或设备优先级并做局部重算核对")
    adjust.add_argument("--input", "-i", required=True)
    adjust.add_argument("--outdir", "-d", default="artifacts/adjustment")
    adjust.add_argument("--kind", required=True, choices=["edge_capacity", "device_priority"])
    adjust.add_argument("--target", required=True, help="边 id 或设备 id")
    adjust.add_argument("--value", required=True, help="容量正整数；设备优先级正整数（1 最高）")
    adjust.add_argument("--queue-mode", choices=["priority", "fifo", "aging"], default=None)
    adjust.add_argument("--effective-from", default="0")
    adjust.add_argument("--effective-to", default=None)

    verify = subparsers.add_parser("verify-sample", help="运行已知样本验收")
    verify.add_argument("--sample", "-s", default=str(DEFAULT_SAMPLE_DIR))
    verify.add_argument("--report", default="artifacts/acceptance_report.json")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "generate":
        scenario = generate_sample(args.seed, args.out)
        out_dir = Path(args.out)
        print(f"已生成确定性样本: {out_dir.resolve()}")
        print(f"种子={args.seed} 节点={len(scenario['nodes'])} 边={len(scenario['edges'])} 包裹={len(scenario['packages'])} 事件={len(scenario['events'])}")
        print(f"真值文件: {(out_dir / 'truth.json').resolve()}")
        return 0

    if args.command == "validate":
        scenario = _load_scenario(args.input)
        if scenario is None:
            return 2
        summary = {
            "ok": True,
            "name": scenario.name,
            "nodes": len(scenario.nodes),
            "edges": len(scenario.edges),
            "packages": len(scenario.packages),
            "events": len(scenario.events),
            "devices": [device.to_dict() for device in scenario.device_list()],
        }
        print(json_dumps(summary))
        if args.output:
            path = _write_json(args.output, scenario.to_dict(include_truth=False))
            print(f"归一化场景已写入: {path.resolve()}", file=sys.stderr)
        return 0

    if args.command == "run":
        scenario = _load_scenario(args.input)
        if scenario is None:
            return 2
        result = simulate(scenario)
        output_path = _write_json(args.output, result.to_dict())
        if args.report:
            report_path = _write_json(args.report, {"report": render_text_report(result)}) if args.report.endswith(".json") else Path(args.report)
            if not args.report.endswith(".json"):
                report_path = Path(args.report)
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(render_text_report(result) + "\n", encoding="utf-8")
            print(f"文本报告: {report_path.resolve()}", file=sys.stderr)
        if args.svg:
            svg_path = Path(args.svg)
            svg_path.parent.mkdir(parents=True, exist_ok=True)
            svg_path.write_text(render_svg(result), encoding="utf-8")
            print(f"SVG 视图: {svg_path.resolve()}", file=sys.stderr)
        if not args.quiet:
            print(result_summary_text(result))
        print(f"\n完整结果: {output_path.resolve()}")
        return 0

    if args.command == "diagnose":
        scenario = _load_scenario(args.input)
        if scenario is None:
            return 2
        outdir = Path(args.outdir)
        outdir.mkdir(parents=True, exist_ok=True)
        result = simulate(scenario)
        result_path = _write_json(outdir / "result.json", result.to_dict())
        diagnosis_path = _write_json(outdir / "diagnosis.json", result.diagnostics)
        report_path = outdir / "report.txt"
        report_path.write_text(render_text_report(result) + "\n", encoding="utf-8")
        svg_path = outdir / "network_view.svg"
        svg_path.write_text(render_svg(result), encoding="utf-8")
        print(render_text_report(result))
        print(f"\n结果 JSON: {result_path.resolve()}")
        print(f"诊断 JSON: {diagnosis_path.resolve()}")
        print(f"文本报告: {report_path.resolve()}")
        print(f"拓扑视图: {svg_path.resolve()}")
        return 0

    if args.command == "adjust":
        scenario = _load_scenario(args.input)
        if scenario is None:
            return 2
        adjustment: dict[str, Any] = {
            "kind": args.kind,
            "target_id": args.target,
            "effective_from": args.effective_from,
        }
        if args.effective_to is not None:
            adjustment["effective_to"] = args.effective_to
        if args.kind == "edge_capacity":
            adjustment["value"] = int(args.value)
        else:
            adjustment["value"] = int(args.value)
            if args.queue_mode:
                adjustment["queue_mode"] = args.queue_mode

        baseline = simulate(scenario)
        adjusted_scenario = apply_adjustment(scenario, adjustment)
        adjusted = simulate(adjusted_scenario)
        report = recompute_adjustment(
            scenario,
            adjustment,
            baseline_result=baseline,
            adjusted_result=adjusted,
        )

        outdir = Path(args.outdir)
        outdir.mkdir(parents=True, exist_ok=True)
        _write_json(outdir / "baseline_result.json", baseline.to_dict())
        _write_json(outdir / "adjusted_scenario.json", adjusted_scenario.to_dict(include_truth=False))
        _write_json(outdir / "adjusted_result.json", adjusted.to_dict())
        _write_json(outdir / "local_recompute_trajectories.json", {"packages": report["local_packages"]})
        compact_report = {
            "adjustment": report["adjustment"],
            "scope": report["scope"],
            "recomputed_package_ids": report["recomputed_package_ids"],
            "preserved_package_ids": report["preserved_package_ids"],
            "consistency": report["consistency"],
            "diagnosis_diff": report["diagnosis_diff"],
        }
        _write_json(outdir / "recompute_report.json", compact_report)
        _write_json(outdir / "diagnosis_diff.json", report["diagnosis_diff"])
        (outdir / "adjusted_report.txt").write_text(
            render_text_report(adjusted) + "\n" + render_adjustment_diff(report["diagnosis_diff"]) + "\n",
            encoding="utf-8",
        )
        (outdir / "adjusted_view.svg").write_text(render_svg(adjusted), encoding="utf-8")

        print(render_adjustment_diff(report["diagnosis_diff"]))
        consistency = report["consistency"]
        print("\n局部重算一致性:")
        print(json_dumps({
            "all_package_moments_equal": consistency["all_package_moments_equal"],
            "unchanged_packages_preserved": consistency["unchanged_packages_preserved"],
            "mismatch_count": len(consistency["mismatches"]),
            "unexpected_changed_package_ids": consistency["unexpected_changed_package_ids"],
            "affected_package_count": report["scope"]["affected_package_count"],
            "window": {
                "start": str(report["scope"]["window_start"]),
                "end": str(report["scope"]["window_end"]),
            },
        }))
        print(f"输出目录: {outdir.resolve()}")
        return 0 if consistency["all_package_moments_equal"] and consistency["unchanged_packages_preserved"] else 1

    if args.command == "verify-sample":
        report = run_acceptance(args.sample)
        report_path = _write_json(args.report, report)
        for check in report["checks"]:
            mark = "PASS" if check["ok"] else "FAIL"
            print(f"[{mark}] {check['name']}")
            if not check["ok"]:
                print(json_dumps(check["detail"], indent=2)[:4000])
        print(f"\n验收结论: {'全部通过' if report['ok'] else '存在失败'}")
        print(f"完整验收报告: {report_path.resolve()}")
        return 0 if report["ok"] else 1

    parser.error("未知命令")
    return 2
