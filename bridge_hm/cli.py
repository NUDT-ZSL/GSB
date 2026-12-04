"""Command-line entry point for the offline bridge monitoring pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .config import DEFAULT_SEED, resolve_params
from .generator import generate_dataset, load_dataset, write_dataset
from .pipeline import analyze_dataset
from .reporting import write_all_outputs, write_json
from .revision import run_bias_revision
from .verification import check_determinism, run_standalone_verification, verify_results


def _param_overrides(path: str | None) -> dict[str, Any]:
    if not path:
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _apply_revision_args(params: dict[str, Any], args: argparse.Namespace) -> None:
    revision = dict(params.get("revision", {}))
    if getattr(args, "skip_revision", False):
        revision["enabled"] = False
    if getattr(args, "revision_device", None):
        revision["device_id"] = args.revision_device
        revision["enabled"] = True
    if getattr(args, "revision_bias", None) is not None:
        revision["bias_ms"] = int(args.revision_bias)
        revision["enabled"] = True
    if getattr(args, "revision_label", None):
        revision["label"] = args.revision_label
    params["revision"] = revision


def _run_revision_if_enabled(
    dataset: dict[str, Any], analysis: dict[str, Any]
) -> dict[str, Any] | None:
    revision_config = dataset["params"].get("revision", {})
    if not revision_config.get("enabled", True):
        return None
    return run_bias_revision(
        dataset,
        analysis,
        revision_config["device_id"],
        int(revision_config["bias_ms"]),
        revision_config.get("label"),
    )


def _print_summary(output_dir: Path, analysis: dict[str, Any], revision: dict[str, Any] | None, verification: dict[str, Any]) -> None:
    summary = analysis["summary"]
    print(f"输出目录: {output_dir}")
    print(
        "事件/异常/窗口/决策: "
        f"{summary['event_count']} 事件, {summary['anomaly_count']} 异常, "
        f"{summary['window_count']} 窗口, {summary['decision_count']} 决策"
    )
    print(f"裁决分布: {summary['ruling_counts']}")
    print(f"未覆盖原因: {summary['uncovered_reason_counts']}")
    if revision:
        comparison = revision["baseline_vs_revised"]
        print(
            "修订重算: "
            f"窗口 {revision['recomputed_window_ids']}; "
            f"决策 {revision['affected_decision_ids']}; "
            f"局部=全量 {revision['local_vs_full']['consistent']}; "
            f"首个分歧 {comparison['first_divergent_window']} "
            f"({comparison['first_covered_count_baseline']}->"
            f"{comparison['first_covered_count_revised']}, "
            f"Δ{comparison['first_covered_count_delta']:+d})"
        )
    print(
        f"验收检查: {verification['passed_check_count']}/{verification['check_count']} 通过; "
        f"确定性复现: {verification.get('determinism', {}).get('passed', 'n/a')}"
    )
    if not verification["passed"]:
        print("验收未通过，详见 verification_report.json", file=sys.stderr)


def cmd_run(args: argparse.Namespace) -> int:
    params = resolve_params(args.seed, _param_overrides(getattr(args, "params_file", None)))
    _apply_revision_args(params, args)
    dataset = generate_dataset(seed=args.seed, params=params)
    data_dir = write_dataset(dataset, args.data_dir)

    analysis = analyze_dataset(dataset)
    revision = _run_revision_if_enabled(dataset, analysis)
    output_dir = Path(args.output_dir)
    write_all_outputs(dataset, analysis, output_dir, revision)

    verification = verify_results(dataset, analysis, revision)
    determinism = check_determinism(args.seed, params)
    verification["determinism"] = determinism
    verification["passed"] = bool(verification["passed"] and determinism["passed"])
    write_json(output_dir / "verification_report.json", verification)

    print(f"已生成确定性样本: {data_dir}")
    _print_summary(output_dir.resolve(), analysis, revision, verification)
    return 0 if verification["passed"] else 1


def cmd_generate(args: argparse.Namespace) -> int:
    params = resolve_params(args.seed, _param_overrides(getattr(args, "params_file", None)))
    dataset = generate_dataset(seed=args.seed, params=params)
    data_dir = write_dataset(dataset, args.data_dir)
    print(f"确定性样本已写入: {data_dir.resolve()}")
    print(f"事件 {len(dataset['events'])}; 锚点 {len(dataset['anchors'])}; 决策 {len(dataset['decisions'])}")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    dataset = load_dataset(args.data_dir)
    _apply_revision_args(dataset["params"], args)
    analysis = analyze_dataset(dataset)
    revision = _run_revision_if_enabled(dataset, analysis)
    output_dir = Path(args.output_dir)
    write_all_outputs(dataset, analysis, output_dir, revision)

    verification = verify_results(dataset, analysis, revision)
    determinism = check_determinism(int(dataset["seed"]), dataset["params"])
    verification["determinism"] = determinism
    verification["passed"] = bool(verification["passed"] and determinism["passed"])
    write_json(output_dir / "verification_report.json", verification)
    _print_summary(output_dir.resolve(), analysis, revision, verification)
    return 0 if verification["passed"] else 1


def cmd_verify(args: argparse.Namespace) -> int:
    params = resolve_params(args.seed, _param_overrides(getattr(args, "params_file", None)))
    report = run_standalone_verification(args.seed, params)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    write_json(output_dir / "verification_report.json", report)
    print(f"验收报告: {(output_dir / 'verification_report.json').resolve()}")
    print(f"通过 {report['passed_check_count']}/{report['check_count']} 项检查")
    for check in report["checks"]:
        status = "PASS" if check["passed"] else "FAIL"
        print(f"[{status}] {check['name']}: {check['detail']}")
    print(f"[{'PASS' if report['determinism']['passed'] else 'FAIL'}] deterministic_byte_reproducibility")
    return 0 if report["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bridge_monitor",
        description="桥梁健康监测多源时钟对齐、稳定窗口覆盖裁决与修订重算工具（Python 标准库）。",
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser("run", help="生成样本并完成全部分析、修订和验收")
    run_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run_parser.add_argument("--data-dir", default="data/generated")
    run_parser.add_argument("--output-dir", default="output")
    run_parser.add_argument("--params-file", help="可选 JSON 参数覆盖文件")
    run_parser.add_argument("--revision-device")
    run_parser.add_argument("--revision-bias", type=int)
    run_parser.add_argument("--revision-label")
    run_parser.add_argument("--skip-revision", action="store_true")
    run_parser.set_defaults(func=cmd_run)

    generate_parser = subparsers.add_parser("generate", help="只生成固定种子样本")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--data-dir", default="data/generated")
    generate_parser.add_argument("--params-file", help="可选 JSON 参数覆盖文件")
    generate_parser.set_defaults(func=cmd_generate)

    analyze_parser = subparsers.add_parser("analyze", help="分析已有样本目录并输出账目")
    analyze_parser.add_argument("--data-dir", default="data/generated")
    analyze_parser.add_argument("--output-dir", default="output")
    analyze_parser.add_argument("--revision-device")
    analyze_parser.add_argument("--revision-bias", type=int)
    analyze_parser.add_argument("--revision-label")
    analyze_parser.add_argument("--skip-revision", action="store_true")
    analyze_parser.set_defaults(func=cmd_analyze)

    verify_parser = subparsers.add_parser("verify", help="运行内嵌真值和一致性验收")
    verify_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify_parser.add_argument("--output-dir", default="output")
    verify_parser.add_argument("--params-file", help="可选 JSON 参数覆盖文件")
    verify_parser.set_defaults(func=cmd_verify)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] not in {
        "run",
        "generate",
        "analyze",
        "verify",
        "--help",
        "-h",
    }:
        arguments = ["run", *arguments]
    parser = build_parser()
    args = parser.parse_args(arguments)
    return int(args.func(args))
