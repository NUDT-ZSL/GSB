"""Command line interface for the recycled exhibit stand planner."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .acceptance import run_acceptance
from .compare import build_parameter_comparison, replay_same_input
from .engine import run_scenario
from .errors import InputFileError, PlannerError, SchemaValidationError
from .jsonio import dump_json, load_json
from .sample import DEFAULT_SEED, generate_sample
from .schema import validate_scenario


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def _write_or_print(path: str | None, value: Any) -> None:
    if path is None or path == "-":
        _print_json(value)
    else:
        dump_json(path, value)
        print(f"已写入 {path}", file=sys.stderr)


def _load_inputs(args: argparse.Namespace, components_path: str | None = None) -> tuple[Any, Any, Any, Any]:
    components = load_json(components_path or args.components)
    supports = load_json(args.base_supports)
    assembly = load_json(args.assembly)
    commands = load_json(args.commands)
    return components, supports, assembly, commands


def _cmd_generate_sample(args: argparse.Namespace) -> int:
    paths = generate_sample(args.out_dir, args.seed)
    _print_json({"ok": True, "seed": args.seed, "generated_files": {key: str(path) for key, path in paths.items()}})
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    components, supports, assembly, commands = _load_inputs(args)
    scenario = validate_scenario(components, supports, assembly, commands)
    report = run_scenario(scenario)
    report["input_paths"] = {
        "components": str(args.components),
        "base_supports": str(args.base_supports),
        "initial_assembly": str(args.assembly),
        "commands": str(args.commands),
    }
    _write_or_print(args.output, report)
    if args.ledger_out:
        dump_json(args.ledger_out, report["ledger"])
        print(f"回合账本已写入 {args.ledger_out}", file=sys.stderr)
    if args.diagnostics_out:
        dump_json(args.diagnostics_out, report["diagnostics"])
        print(f"诊断视图已写入 {args.diagnostics_out}", file=sys.stderr)
    if args.output and args.output != "-":
        print(
            json.dumps(
                {"ok": True, "turn_count": report["summary"]["turn_count"], "summary": report["summary"]},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
    return 0


def _cmd_diagnose(args: argparse.Namespace) -> int:
    report = load_json(args.report)
    diagnostics = report.get("diagnostics", [])
    if args.turn is None:
        selected: Any = diagnostics
    else:
        matches = [
            item
            for item in diagnostics
            if item.get("turn_index") == args.turn or item.get("turn") == args.turn
        ]
        if not matches:
            raise PlannerError(f"报告中不存在回合 turn_index/turn={args.turn}")
        selected = matches[0]
    _write_or_print(args.output, selected)
    return 0


def _cmd_replay(args: argparse.Namespace) -> int:
    components, supports, assembly, commands = _load_inputs(args)
    scenario = validate_scenario(components, supports, assembly, commands)
    result = replay_same_input(scenario)
    _write_or_print(args.output, result)
    if args.output and args.output != "-":
        print(
            json.dumps(
                {"ok": result["match"], "difference_count": result["difference_count"], "hash_1": result["canonical_hash_run_1"]},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
    return 0 if result["match"] else 4


def _parse_parameter_change(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    if text.startswith("@"):
        text = Path(text[1:]).read_text(encoding="utf-8")
    value = json.loads(text)
    if not isinstance(value, dict):
        raise PlannerError("--parameter-change 必须是 JSON 对象")
    return value


def _cmd_compare(args: argparse.Namespace) -> int:
    _, supports, assembly, commands = _load_inputs(args, components_path=args.baseline_components)
    baseline_components = load_json(args.baseline_components)
    adjusted_components = load_json(args.adjusted_components)
    baseline_scenario = validate_scenario(baseline_components, supports, assembly, commands)
    adjusted_scenario = validate_scenario(adjusted_components, supports, assembly, commands)
    baseline_report = run_scenario(baseline_scenario)
    adjusted_report = run_scenario(adjusted_scenario)
    comparison = build_parameter_comparison(
        baseline_report,
        adjusted_report,
        parameter_change=_parse_parameter_change(args.parameter_change),
    )
    _write_or_print(args.output, comparison)
    if args.output and args.output != "-":
        print(json.dumps({"ok": True, "summary": comparison["summary"], "conclusion": comparison["conclusion"]}, ensure_ascii=False), file=sys.stderr)
    return 0


def _cmd_verify_sample(args: argparse.Namespace) -> int:
    acceptance = run_acceptance(args.sample_dir, args.output, seed=args.seed, regenerate=not args.no_generate)
    summary = {
        "ok": acceptance["ok"],
        "sample_dir": acceptance["sample_dir"],
        "check_count": acceptance["check_count"],
        "passed_check_count": acceptance["passed_check_count"],
        "failed_checks": acceptance["failed_checks"],
        "acceptance_report": str(Path(args.output).resolve()) if args.output else None,
    }
    _print_json(summary)
    return 0 if acceptance["ok"] else 5


def _cmd_demo(args: argparse.Namespace) -> int:
    project_dir = Path(args.project_dir)
    sample_dir = project_dir / "sample_data"
    output_path = project_dir / "output" / "acceptance_report.json"
    acceptance = run_acceptance(sample_dir, output_path, seed=args.seed, regenerate=True)
    _print_json(
        {
            "ok": acceptance["ok"],
            "sample_dir": str(sample_dir),
            "output_dir": str(project_dir / "output"),
            "passed_check_count": acceptance["passed_check_count"],
            "check_count": acceptance["check_count"],
            "failed_checks": acceptance["failed_checks"],
        }
    )
    return 0 if acceptance["ok"] else 5


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stand-planner",
        description="回收木构展台逐回合拼装、载荷分配、倒塌诊断与参数对照工具（仅标准库）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    gen = subparsers.add_parser("generate-sample", help="用固定种子生成内置样本输入")
    gen.add_argument("--out-dir", default="sample_data", help="样本输出目录")
    gen.add_argument("--seed", type=int, default=DEFAULT_SEED, help="固定随机种子")
    gen.set_defaults(func=_cmd_generate_sample)

    run = subparsers.add_parser("run", help="运行一组四文件输入并输出完整 JSON 报告")
    run.add_argument("--components", required=True, help="构件清单 JSON 路径")
    run.add_argument("--base-supports", required=True, help="底座支撑点 JSON 路径")
    run.add_argument("--assembly", required=True, help="初始装配图 JSON 路径")
    run.add_argument("--commands", required=True, help="逐回合指令 JSON 路径")
    run.add_argument("--output", help="完整报告输出路径；使用 - 输出到 stdout")
    run.add_argument("--ledger-out", help="可选：仅写回合账本 JSON")
    run.add_argument("--diagnostics-out", help="可选：仅写诊断视图 JSON")
    run.set_defaults(func=_cmd_run)

    diagnose = subparsers.add_parser("diagnose", help="从 run 报告提取指定回合诊断视图")
    diagnose.add_argument("--report", required=True, help="run 生成的完整报告 JSON")
    diagnose.add_argument("--turn", type=int, help="turn_index；0 表示初始视图，缺省输出全部")
    diagnose.add_argument("--output", help="诊断输出路径；使用 - 或省略输出到 stdout")
    diagnose.set_defaults(func=_cmd_diagnose)

    replay = subparsers.add_parser("replay", help="同一输入在两个全新引擎中回放并逐项比对")
    replay.add_argument("--components", required=True)
    replay.add_argument("--base-supports", required=True)
    replay.add_argument("--assembly", required=True)
    replay.add_argument("--commands", required=True)
    replay.add_argument("--output", help="回放对照结果路径；使用 - 输出到 stdout")
    replay.set_defaults(func=_cmd_replay)

    compare = subparsers.add_parser("compare", help="比较基线构件文件与调整后构件文件的回合差异")
    compare.add_argument("--baseline-components", required=True)
    compare.add_argument("--adjusted-components", required=True)
    compare.add_argument("--base-supports", required=True)
    compare.add_argument("--assembly", required=True)
    compare.add_argument("--commands", required=True)
    compare.add_argument("--parameter-change", help="可选参数变更说明 JSON 字符串或 @file.json")
    compare.add_argument("--output", help="差异表输出路径；使用 - 输出到 stdout")
    compare.set_defaults(func=_cmd_compare)

    verify = subparsers.add_parser("verify-sample", help="生成/读取样本并执行全部验收核对")
    verify.add_argument("--sample-dir", default="sample_data", help="样本目录")
    verify.add_argument("--output", default="output/acceptance_report.json", help="验收报告输出路径")
    verify.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify.add_argument("--no-generate", action="store_true", help="不重新生成样本，直接读取已有文件")
    verify.set_defaults(func=_cmd_verify_sample)

    demo = subparsers.add_parser("demo", help="一键生成样本、运行回放/参数对照并写出全部产物")
    demo.add_argument("--project-dir", default=".", help="项目根目录，默认当前目录")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.set_defaults(func=_cmd_demo)

    return parser


def build_direct_parser() -> argparse.ArgumentParser:
    """Allow ``main.py components supports assembly commands [output]``."""
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="直接接受四个输入文件路径并输出完整 JSON 报告",
    )
    parser.add_argument("components", help="构件清单 JSON 路径")
    parser.add_argument("base_supports", help="底座支撑点 JSON 路径")
    parser.add_argument("assembly", help="初始装配图 JSON 路径")
    parser.add_argument("commands", help="逐回合指令 JSON 路径")
    parser.add_argument("output", nargs="?", help="可选完整报告输出路径；省略则输出到 stdout")
    parser.add_argument("--ledger-out", help="可选：仅写回合账本 JSON")
    parser.add_argument("--diagnostics-out", help="可选：仅写诊断视图 JSON")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    subcommands = {
        "generate-sample",
        "run",
        "diagnose",
        "replay",
        "compare",
        "verify-sample",
        "demo",
        "-h",
        "--help",
    }
    if raw_argv and raw_argv[0] not in subcommands:
        args = build_direct_parser().parse_args(raw_argv)
        action = _cmd_run
    else:
        parser = build_parser()
        args = parser.parse_args(argv)
        action = args.func
    try:
        return int(action(args))
    except SchemaValidationError as exc:
        _print_json({"ok": False, "error_code": "E_SCHEMA", "errors": exc.errors})
        return 2
    except (InputFileError, PlannerError, json.JSONDecodeError, OSError) as exc:
        _print_json({"ok": False, "error_code": "E_PLANNER", "message": str(exc)})
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
