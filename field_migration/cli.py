"""Command line entry points for generation, planning, execution and reports."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import execute_plan, load_state, resume_plan
from .errors import MigrationError
from .generator import generate_scenario, write_scenario_bundle
from .io import load_scenario, write_json
from .planner import build_plan
from .reporting import build_report
from .validation import validate_scenario


def _emit(value: Any) -> None:
    json.dump(value, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
    sys.stdout.write("\n")


def _add_input_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--scenario", help="包含全部数据的 scenario.json")
    parser.add_argument("--chunks", help="分片清单 JSON；与 --nodes 配合")
    parser.add_argument("--nodes", help="节点分布 JSON")
    parser.add_argument("--terminals", help="终端清单 JSON")
    parser.add_argument("--bandwidth", help="带宽配置或采样序列 JSON")
    parser.add_argument("--events", help="终端增删与上传占用事件 JSON")


def _load_from_args(args: argparse.Namespace) -> dict[str, Any]:
    return load_scenario(
        scenario_path=args.scenario,
        chunks_path=args.chunks,
        nodes_path=args.nodes,
        terminals_path=args.terminals,
        bandwidth_path=args.bandwidth,
        events_path=args.events,
    )


def _success_output(
    payload: dict[str, Any],
    output_path: str | None,
    *,
    compact: bool = False,
) -> dict[str, Any]:
    if not output_path:
        return payload
    write_json(output_path, payload)
    if compact:
        return {
            "ok": True,
            "output": str(output_path),
            "status": payload.get("status"),
            "summary": payload.get("summary"),
        }
    return {"ok": True, "output": str(output_path)}


def _cmd_generate(args: argparse.Namespace) -> int:
    scenario = generate_scenario(args.seed)
    paths = write_scenario_bundle(scenario, args.out_dir)
    _emit(
        {
            "ok": True,
            "seed": args.seed,
            "out_dir": str(Path(args.out_dir)),
            "files": paths,
            "summary": {
                "chunks": len(scenario["chunks"]),
                "nodes": len(scenario["nodes"]),
                "terminals": len(scenario["terminals"]),
                "events": len(scenario["events"]),
                "bandwidth_samples": len(
                    scenario["bandwidth"]["upload_usage_bps"]
                ),
            },
        }
    )
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    scenario = _load_from_args(args)
    normalized = validate_scenario(scenario)
    _emit(
        {
            "ok": True,
            "valid": True,
            "summary": {
                "chunks": len(normalized["chunks"]),
                "nodes": len(normalized["nodes"]),
                "terminals": len(normalized["terminals"]),
                "events": len(normalized["events"]),
            },
        }
    )
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    scenario = _load_from_args(args)
    plan = build_plan(scenario)
    payload = _success_output(plan, args.out, compact=True)
    if payload.get("status") is None:
        payload["status"] = "planned"
    _emit(payload)
    return 0


def _cmd_execute(args: argparse.Namespace, *, resume: bool) -> int:
    scenario = _load_from_args(args)
    plan = _load_json_object(args.plan, "迁移计划")
    runner = resume_plan if resume else execute_plan
    result = runner(
        scenario,
        plan,
        args.state,
        interrupt_after_bytes=args.interrupt_after_bytes,
        corrupt_chunk=args.corrupt_chunk,
    )
    payload = dict(result)
    payload["state_path"] = str(Path(args.state))
    emitted = _success_output(payload, args.out, compact=True)
    _emit(emitted)
    return _status_exit_code(result.get("status"))


def _cmd_report(args: argparse.Namespace) -> int:
    scenario = _load_from_args(args)
    plan = _load_json_object(args.plan, "迁移计划")
    state = load_state(args.state) if args.state else None
    report = build_report(scenario, plan, state)
    _emit(_success_output(report, args.out, compact=True))
    return 0


def _load_json_object(path: str, label: str) -> dict[str, Any]:
    from .io import read_json

    value = read_json(path)
    if not isinstance(value, dict):
        raise MigrationError("FM-1009", f"{label}顶层必须是对象: {path}")
    return value


def _status_exit_code(status: str | None) -> int:
    if status in {"complete", "incomplete"}:
        return 0
    if status == "interrupted":
        return 75
    if status == "checksum_failed":
        return 65
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.scenario or args.chunks or args.nodes:
        scenario = _load_from_args(args)
    else:
        scenario = generate_scenario(args.seed)
        write_scenario_bundle(scenario, out_dir)
    plan_path = out_dir / "plan.json"
    state_path = out_dir / "state.json"
    execution_path = out_dir / "execution.json"
    report_path = out_dir / "report.json"

    plan = build_plan(scenario)
    write_json(plan_path, plan)
    result = execute_plan(
        scenario,
        plan,
        str(state_path),
        interrupt_after_bytes=args.interrupt_after_bytes,
        corrupt_chunk=args.corrupt_chunk,
    )
    write_json(execution_path, result)
    interrupted_result = dict(result)
    if (
        args.interrupt_after_bytes is not None
        and result.get("status") == "interrupted"
        and not args.no_auto_resume
    ):
        result = resume_plan(scenario, plan, str(state_path))
        write_json(execution_path, result)
    state = load_state(state_path)
    report = build_report(scenario, plan, state)
    write_json(report_path, report)
    _emit(
        {
            "ok": True,
            "status": report["status"],
            "out_dir": str(out_dir),
            "files": {
                "plan": str(plan_path),
                "state": str(state_path),
                "execution": str(execution_path),
                "report": str(report_path),
            },
            "first_execution_status": interrupted_result.get("status"),
            "final_execution_status": result.get("status"),
            "summary": report["summary"],
            "resume_batches": report["resume_plan"]["batch_count"],
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="migrate",
        description="语言学田野调查分片再均衡迁移内核（仅标准库）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="用固定种子生成确定性输入")
    generate.add_argument("--seed", type=int, default=20261202)
    generate.add_argument("--out-dir", default="generated")
    generate.set_defaults(handler=_cmd_generate)

    validate = subparsers.add_parser("validate", help="整份校验输入，不生成计划")
    _add_input_options(validate)
    validate.set_defaults(handler=_cmd_validate)

    plan = subparsers.add_parser("plan", help="计算优先级并生成批次迁移计划")
    _add_input_options(plan)
    plan.add_argument("--out", help="计划 JSON 输出路径")
    plan.set_defaults(handler=_cmd_plan)

    execute = subparsers.add_parser("execute", help="执行或自动续传迁移计划")
    _add_input_options(execute)
    execute.add_argument("--plan", required=True)
    execute.add_argument("--state", default="state.json")
    execute.add_argument("--out")
    execute.add_argument(
        "--interrupt-after-bytes",
        type=int,
        help="本次运行新传指定字节后保存断点并退出",
    )
    execute.add_argument("--corrupt-chunk", help="首次尝试时模拟指定分片校验失败")
    execute.set_defaults(handler=lambda args: _cmd_execute(args, resume=False))

    resume = subparsers.add_parser("resume", help="从持久化断点续传")
    _add_input_options(resume)
    resume.add_argument("--plan", required=True)
    resume.add_argument("--state", default="state.json")
    resume.add_argument("--out")
    resume.add_argument("--interrupt-after-bytes", type=int)
    resume.add_argument("--corrupt-chunk")
    resume.set_defaults(handler=lambda args: _cmd_execute(args, resume=True))

    report = subparsers.add_parser("report", help="输出再均衡、带宽与续传报告")
    _add_input_options(report)
    report.add_argument("--plan", required=True)
    report.add_argument("--state")
    report.add_argument("--out")
    report.set_defaults(handler=_cmd_report)

    run = subparsers.add_parser("run", help="生成/读取场景后一次完成计划、执行与报告")
    _add_input_options(run)
    run.add_argument("--seed", type=int, default=20261202)
    run.add_argument("--out-dir", default="run")
    run.add_argument("--interrupt-after-bytes", type=int)
    run.add_argument("--corrupt-chunk")
    run.add_argument("--no-auto-resume", action="store_true")
    run.set_defaults(handler=_cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except MigrationError as exc:
        _emit(exc.to_dict())
        return exc.exit_code
    except OSError as exc:
        _emit(
            {
                "ok": False,
                "error": {
                    "code": "FM-1009",
                    "business_code": "INVALID_INPUT",
                    "message": str(exc),
                },
            }
        )
        return 3

