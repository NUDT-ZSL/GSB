"""Local command line entry point."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, Optional

from .compare import compare_executions
from .compiler import (
    compile_plan,
    load_compiled_source,
    write_compiled_source,
)
from .errors import DataError, EngineError, ExecutionError, PlanError
from .executor import execute_compiled, execute_interpreted
from .fusion import build_fusion_mapping, build_fusion_stages, collect_node_ids
from .loader import load_dataset, load_json_file, load_plan


def _write_json(path: str, value: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def _artifact_paths(out_dir: str) -> Dict[str, str]:
    return {
        "compiled_source": os.path.join(out_dir, "compiled_plan.py"),
        "compiled_result": os.path.join(out_dir, "compiled_result.json"),
        "interpreted_result": os.path.join(out_dir, "interpreted_result.json"),
        "comparison_report": os.path.join(out_dir, "comparison_report.json"),
        "reload_report": os.path.join(out_dir, "compiled_reload_report.json"),
        "fusion_mapping": os.path.join(out_dir, "fusion_mapping.json"),
        "ledger": os.path.join(out_dir, "ledger.json"),
        "interpreted_ledger": os.path.join(out_dir, "interpreted_ledger.json"),
    }


def _load_inputs(args) -> tuple:
    plan_raw = load_json_file(args.plan)
    data_raw = load_json_file(args.data)
    dataset = load_dataset(data_raw)
    plan = load_plan(
        plan_raw,
        schema={name: spec for name, spec in dataset.schema.items()},
        batch_size=args.batch_size,
    )
    return plan, dataset


def command_validate(args) -> int:
    if args.data:
        plan, dataset = _load_inputs(args)
        source_rows = dataset.row_count
        dataset_id = dataset.dataset_id
    else:
        plan_raw = load_json_file(args.plan)
        plan = load_plan(plan_raw, batch_size=args.batch_size)
        source_rows = None
        dataset_id = None
    result = {
        "ok": True,
        "code": "OK",
        "plan_id": plan.plan_id,
        "dataset_id": dataset_id,
        "batch_size": plan.batch_size,
        "source_rows": source_rows,
        "operators": [operator.operator_id for operator in plan.operators],
        "node_ids": collect_node_ids(plan),
        "fusion_stages": [
            {
                "stage_id": stage.stage_id,
                "kind": stage.kind,
                "operator_ids": list(stage.operator_ids),
                "covered_node_ids": list(stage.covered_node_ids),
            }
            for stage in build_fusion_stages(plan)
        ],
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def command_run(args) -> int:
    plan, dataset = _load_inputs(args)
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    artifacts = _artifact_paths(out_dir)

    stages = build_fusion_stages(plan)
    memory_program = compile_plan(plan, stages=stages)
    memory_execution = execute_compiled(
        plan,
        dataset,
        memory_program,
        batch_size=plan.batch_size,
        trace=True,
        path="compiled_memory",
    )
    write_compiled_source(memory_program, artifacts["compiled_source"])
    file_program = load_compiled_source(
        artifacts["compiled_source"], plan, stages=stages
    )
    file_execution = execute_compiled(
        plan,
        dataset,
        file_program,
        batch_size=plan.batch_size,
        trace=True,
        path="compiled_source",
    )
    interpreted_execution = execute_interpreted(
        plan, dataset, batch_size=plan.batch_size, trace=True
    )

    reload_report = compare_executions(
        memory_execution,
        file_execution,
        left_label="compiled_memory",
        right_label="compiled_source_reload",
    )
    comparison_report = compare_executions(
        memory_execution,
        interpreted_execution,
        left_label="compiled",
        right_label="interpreted",
    )
    fusion_mapping = build_fusion_mapping(
        plan,
        stages,
        memory_execution.payload["node_evaluations"],
        memory_execution.batch_counts,
    )
    fusion_mapping["source_reload_ok"] = reload_report["ok"]

    memory_execution.write_json(artifacts["compiled_result"])
    interpreted_execution.write_json(artifacts["interpreted_result"])
    _write_json(artifacts["comparison_report"], comparison_report)
    _write_json(artifacts["reload_report"], reload_report)
    _write_json(artifacts["fusion_mapping"], fusion_mapping)
    _write_json(artifacts["ledger"], memory_execution.payload["ledger"])
    _write_json(
        artifacts["interpreted_ledger"], interpreted_execution.payload["ledger"]
    )

    ok = bool(comparison_report["ok"] and reload_report["ok"])
    summary = {
        "ok": ok,
        "code": "OK" if ok else "E_MISMATCH",
        "plan_id": plan.plan_id,
        "dataset_id": dataset.dataset_id,
        "batch_size": plan.batch_size,
        "source_rows": dataset.row_count,
        "batch_count": memory_execution.payload["batch_count"],
        "group_count": memory_execution.payload["result_group_count"],
        "nodes_covered": comparison_report["nodes_compared"],
        "fused_products": len(fusion_mapping["fused_products"]),
        "comparison_ok": comparison_report["ok"],
        "source_reload_ok": reload_report["ok"],
        "differences": len(comparison_report["differences"]),
        "artifacts": artifacts,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def command_demo(args) -> int:
    root = os.path.abspath(args.root)
    args.plan = os.path.join(root, "samples", "fire_patrol_plan.json")
    args.data = os.path.join(root, "samples", "fire_patrol_data.json")
    if args.out_dir is None:
        args.out_dir = os.path.join(root, "artifacts", "demo-run")
    return command_run(args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="forest-engine",
        description="林区巡护表达式树编译执行、解释基准与融合账目工具",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="校验计划与列式数据")
    validate.add_argument("--plan", required=True)
    validate.add_argument("--data")
    validate.add_argument("--batch-size", type=int)
    validate.set_defaults(func=command_validate)

    run = subparsers.add_parser("run", help="执行编译/解释路径并生成报告")
    run.add_argument("--plan", required=True)
    run.add_argument("--data", required=True)
    run.add_argument("--batch-size", type=int)
    run.add_argument("--out-dir", default=os.path.join("artifacts", "run"))
    run.set_defaults(func=command_run)

    demo = subparsers.add_parser("demo", help="运行仓库内置样本")
    demo.add_argument("--root", default=os.getcwd())
    demo.add_argument("--batch-size", type=int)
    demo.add_argument("--out-dir")
    demo.set_defaults(func=command_demo)
    return parser


def main(argv: Optional[list] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except EngineError as exc:
        payload = {"ok": False, **exc.to_dict()}
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        if isinstance(exc, PlanError):
            return 2
        if isinstance(exc, DataError):
            return 2
        return 3
    except Exception as exc:
        payload = {
            "ok": False,
            "code": "E_EXEC",
            "message": f"unexpected failure: {exc}",
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return 3
