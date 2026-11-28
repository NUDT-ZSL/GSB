"""Command-line interface for pipeline-parallel training accounting."""

from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import sys
from pathlib import Path
from typing import Any

from .analysis import analyze_combination, compare_combinations, recommend_combination
from .errors import (
    EXIT_INVALID,
    EXIT_MEMORY,
    EXIT_OK,
    EXIT_USAGE,
    PipelineError,
)
from .generator import (
    balanced_ranges,
    canonical_json_bytes,
    generate_project,
    write_project,
)
from .memory import account_memory
from .model import (
    derive_balanced_plan,
    get_plan,
    load_project,
    make_custom_plan,
    parse_node_ids,
    parse_ranges,
    validate_plan,
)
from .scheduler import build_schedule


DEFAULT_PROJECT = "artifacts/training_project.json"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise PipelineError("CLI_USAGE", message, EXIT_USAGE)


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def _add_json(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")


def _add_plan_override(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--project", default=DEFAULT_PROJECT, help="training project JSON")
    parser.add_argument("--plan", help="stage-plan id (defaults to project default)")
    parser.add_argument(
        "--ranges",
        help="override continuous layer ranges, e.g. '0-3,4-7,8-11'",
    )
    parser.add_argument(
        "--stage-count",
        type=_positive_int,
        help="build an evenly balanced plan with this many stages",
    )
    parser.add_argument(
        "--nodes",
        help="override stage node assignment, e.g. 'gpu-0,gpu-1,gpu-2'",
    )


def _add_microbatch(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--micro-batch-count",
        "--microbatches",
        "--micro-batches",
        "--mb",
        dest="micro_batch_count",
        type=_positive_int,
        help="micro-batch count for a single selected combination",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="train_pipeline.py",
        description=(
            "Deterministic pipeline-parallel memory, schedule, bubble, and throughput accounting."
        ),
    )
    parser.add_argument("--version", action="version", version="pipeline-accounting 1.0")
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")

    generate = subparsers.add_parser("generate", help="generate a seeded training project")
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--layers", type=_positive_int, default=12)
    generate.add_argument("--nodes", type=_positive_int, default=4)
    generate.add_argument("--rounds", type=_positive_int, default=3)
    generate.add_argument("--output", default=DEFAULT_PROJECT)
    _add_json(generate)

    show = subparsers.add_parser("show", help="summarize a generated project")
    show.add_argument("--project", default=DEFAULT_PROJECT)
    _add_json(show)

    memory = subparsers.add_parser("memory", help="show per-stage memory accounting")
    _add_plan_override(memory)
    _add_microbatch(memory)
    _add_json(memory)

    schedule = subparsers.add_parser("schedule", help="show the micro-batch timetable")
    _add_plan_override(schedule)
    _add_microbatch(schedule)
    _add_json(schedule)

    metrics = subparsers.add_parser("metrics", help="show bubble rate and stage utilization")
    _add_plan_override(metrics)
    _add_microbatch(metrics)
    _add_json(metrics)

    analyze = subparsers.add_parser(
        "analyze", aliases=["report"], help="show memory, timetable, metrics, and training"
    )
    _add_plan_override(analyze)
    _add_microbatch(analyze)
    _add_json(analyze)

    train = subparsers.add_parser("train", help="show training-round timing and throughput")
    _add_plan_override(train)
    _add_microbatch(train)
    _add_json(train)

    compare = subparsers.add_parser("compare", help="compare plans and micro-batch counts")
    _add_plan_override(compare)
    compare.add_argument(
        "--micro-batch-counts",
        "--microbatches",
        "--micro-batches",
        "--micro-batches-count",
        dest="micro_batch_counts",
        help="comma-separated micro-batch counts; defaults to every project value",
    )
    _add_json(compare)

    recommend = subparsers.add_parser("recommend", help="rank feasible combinations")
    _add_plan_override(recommend)
    recommend.add_argument(
        "--micro-batch-counts",
        "--microbatches",
        dest="micro_batch_counts",
        help="comma-separated micro-batch counts; defaults to every project value",
    )
    _add_json(recommend)

    validate = subparsers.add_parser(
        "validate", help="replay all combinations and verify accounting invariants"
    )
    validate.add_argument("--project", default=DEFAULT_PROJECT)
    _add_json(validate)

    interactive = subparsers.add_parser("interactive", help="open the interactive console")
    interactive.add_argument("--project", default=DEFAULT_PROJECT)

    demo = subparsers.add_parser(
        "demo", help="generate in memory and show the recommended combination"
    )
    demo.add_argument("--seed", type=int, default=42)
    _add_json(demo)
    return parser


def _selected_plan(project: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    base = get_plan(project, getattr(args, "plan", None))
    ranges = [list(item) for item in base["layer_ranges"]]
    nodes = list(base["node_ids"])
    plan_id = base["id"]
    changed = False

    if getattr(args, "ranges", None) and getattr(args, "stage_count", None):
        raise PipelineError(
            "CLI_PLAN_OPTIONS",
            "Use either --ranges or --stage-count, not both.",
            EXIT_USAGE,
        )
    if getattr(args, "ranges", None):
        ranges = parse_ranges(args.ranges)
        changed = True
        plan_id = "cli-ranges"
        if getattr(args, "nodes", None) is None:
            if len(ranges) == len(nodes):
                pass
            else:
                nodes = [node["id"] for node in project["nodes"][: len(ranges)]]
    elif getattr(args, "stage_count", None):
        stage_count = args.stage_count
        ranges = balanced_ranges(len(project["layers"]), stage_count)
        changed = True
        plan_id = f"cli-balanced-{stage_count}"
        if getattr(args, "nodes", None) is None:
            nodes = [node["id"] for node in project["nodes"][:stage_count]]
    if getattr(args, "nodes", None):
        nodes = parse_node_ids(args.nodes)
        changed = True
        if not getattr(args, "ranges", None) and not getattr(args, "stage_count", None):
            plan_id = f"{base['id']}-cli-nodes"

    if not changed:
        return base
    return make_custom_plan(project, plan_id, ranges, nodes)


def _selected_microbatch(project: dict[str, Any], args: argparse.Namespace) -> int:
    return args.micro_batch_count or project["default_micro_batch_count"]


def _require_valid_plan(project: dict[str, Any], plan: dict[str, Any]) -> None:
    issues = validate_plan(project, plan)
    if issues:
        raise PipelineError(
            "INVALID_PLAN",
            "The selected stage plan is invalid.",
            EXIT_INVALID,
            {"plan_id": plan.get("id"), "issues": issues},
        )


def _parse_microbatch_counts(
    project: dict[str, Any], raw: str | None
) -> list[int]:
    if raw is None:
        return list(project["micro_batch_counts"])
    values: list[int] = []
    try:
        for token in raw.split(","):
            value = int(token.strip())
            if value <= 0:
                raise ValueError("values must be positive")
            if value not in values:
                values.append(value)
    except ValueError as exc:
        raise PipelineError(
            "CLI_MICRO_BATCH_SYNTAX",
            "--micro-batch-counts must be a comma-separated list of positive integers.",
            EXIT_USAGE,
            {"value": raw, "reason": str(exc)},
        ) from exc
    if not values:
        raise PipelineError(
            "CLI_MICRO_BATCH_SYNTAX",
            "At least one micro-batch count is required.",
            EXIT_USAGE,
        )
    return values


def _plans_for_compare(
    project: dict[str, Any], args: argparse.Namespace
) -> list[dict[str, Any]]:
    has_override = any(
        getattr(args, name, None) is not None
        for name in ("plan", "ranges", "stage_count", "nodes")
    )
    if has_override:
        return [_selected_plan(project, args)]
    return list(project["stage_plans"])


def _fmt_pct(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value * 100:.2f}%"


def _fmt_intervals(intervals: list[dict[str, int]]) -> str:
    if not intervals:
        return "none"
    return ", ".join(f"[{item['start_unit']},{item['end_unit']})" for item in intervals)


def _print_memory(memory: dict[str, Any]) -> None:
    print(
        f"Memory plan={memory['plan_id']} micro_batches={memory['micro_batch_count']} "
        f"feasible={'yes' if memory['feasible'] else 'no'}"
    )
    print(memory["formula"])
    print(
        f"{'stage':<8} {'node':<8} {'layers':<10} {'param':>12} "
        f"{'activation':>12} {'boundary':>11} {'total':>12} {'limit':>12} {'use':>8} status"
    )
    for stage in memory["stages"]:
        layer_range = f"{stage['layer_range'][0]}-{stage['layer_range'][1]}"
        status = "OVER" if stage["over_limit"] else "OK"
        print(
            f"{stage['stage_id']:<8} {stage['node_id']:<8} {layer_range:<10} "
            f"{stage['parameter_bytes']:>12} {stage['activation_bytes']:>12} "
            f"{stage['boundary_cache_bytes']:>11} {stage['total_bytes']:>12} "
            f"{stage['memory_limit_bytes']:>12} {_fmt_pct(stage['usage_ratio']):>8} {status}"
        )
    for problem in memory["issues"]:
        print(
            f"ISSUE {problem['code']} {problem.get('stage_id')} "
            f"overflow={problem.get('overflow_bytes')} "
            f"ratio={_fmt_pct(problem.get('overflow_ratio'))}"
        )
    for suggestion in memory["suggestions"]:
        print(f"SUGGESTION {suggestion['action']}: {suggestion['description']}")


def _print_schedule(schedule: dict[str, Any]) -> None:
    print(
        f"Schedule plan={schedule['plan_id']} micro_batches={schedule['micro_batch_count']} "
        f"total_duration={schedule['total_duration_units']} units "
        f"tasks={schedule['scheduled_task_count']}"
    )
    print(schedule["duration_formula"])
    print(f"{'stage':<8} {'node':<8} {'compute':>9} {'weight':>8} {'duration':>10}")
    for stage in schedule["stage_durations"]:
        print(
            f"{stage['stage_id']:<8} {stage['node_id']:<8} {stage['compute_units']:>9} "
            f"{stage['compute_weight']:>8} {stage['duration_units']:>10}"
        )
    print(
        f"\n{'start':>7} {'end':>7} {'dur':>5} {'dir':<8} {'mb':>3} "
        f"{'stage':<8} {'task':<14} dependencies"
    )
    for task in schedule["tasks"]:
        print(
            f"{task['start_unit']:>7} {task['end_unit']:>7} {task['duration_units']:>5} "
            f"{task['direction']:<8} {task['micro_batch_index']:>3} "
            f"{task['stage_id']:<8} {task['task_id']:<14} "
            f"{','.join(task['depends_on']) or '-'}"
        )
    verification = schedule["verification"]
    print(f"verification={'ok' if verification['ok'] else 'FAILED'}")


def _print_metrics(metrics: dict[str, Any]) -> None:
    print(
        f"Metrics plan={metrics['plan_id']} micro_batches={metrics['micro_batch_count']} "
        f"total_duration={metrics['total_duration_units']} units"
    )
    print(
        f"bubble_rate={_fmt_pct(metrics['bubble_rate'])} "
        f"bubble_units={metrics['bubble_units']}/{metrics['capacity_units']} "
        f"all_stage_idle_rate={_fmt_pct(metrics['all_stage_idle_rate'])}"
    )
    print(metrics["definitions"]["bubble_rate"])
    print(
        f"{'stage':<8} {'busy':>6} {'idle':>6} {'utilization':>12} bubble_intervals"
    )
    for stage in metrics["stage_metrics"]:
        print(
            f"{stage['stage_id']:<8} {stage['busy_units']:>6} {stage['idle_units']:>6} "
            f"{_fmt_pct(stage['utilization']):>12} "
            f"{_fmt_intervals(stage['bubble_intervals'])}"
        )
    print(f"all_stage_idle_intervals={_fmt_intervals(metrics['all_stage_idle_intervals'])}")
    print(f"verification={'ok' if metrics['ok'] else 'FAILED'}")


def _print_training(training: dict[str, Any]) -> None:
    print(
        f"Training rounds={training['train_rounds']} "
        f"single_round_pipeline={training['single_round_pipeline_units']} units "
        f"sync_overhead={training['sync_overhead_units']} units/round"
    )
    print(
        f"{'round':>5} {'samples':>8} {'pipeline':>16} {'sync':>12} "
        f"{'total_units':>11} {'seconds':>10} {'samples/s':>14}"
    )
    for item in training["rounds"]:
        print(
            f"{item['round_index']:>5} {item['samples']:>8} "
            f"{item['pipeline_start_unit']:>6}-{item['pipeline_end_unit']:<8} "
            f"{item['sync_start_unit']:>4}-{item['sync_end_unit']:<6} "
            f"{item['round_total_units']:>11} {item['round_total_seconds']:>10.3f} "
            f"{item['throughput_samples_per_second']:>14.3f}"
        )
    print(
        f"total_samples={training['total_samples']} "
        f"total_time={training['total_time_units']} units/"
        f"{training['total_time_seconds']:.3f}s "
        f"throughput={training['throughput_samples_per_second']:.3f} samples/s"
    )
    print(f"verification={'ok' if training['ok'] else 'FAILED'}")


def _print_analysis(analysis: dict[str, Any]) -> None:
    _print_memory(analysis["memory"])
    print()
    _print_schedule(analysis["schedule"])
    print()
    _print_metrics(analysis["metrics"])
    print()
    _print_training(analysis["training"])
    print(f"\noverall feasibility={'yes' if analysis['feasible'] else 'no'}")
    for reason in analysis["reasons"]:
        print(f"REASON {reason['code']}: {reason['message']}")


def _reason_codes(summary: dict[str, Any]) -> str:
    return ",".join(reason["code"] for reason in summary["reasons"]) or "-"


def _print_compare(comparison: dict[str, Any]) -> None:
    print(
        f"Compared {comparison['combination_count']} combinations: "
        f"{comparison['feasible_count']} feasible, {comparison['infeasible_count']} infeasible."
    )
    print(comparison["ranking_order"])
    if comparison["ranked_feasible"]:
        print(
            f"\n{'rank':>4} {'plan':<24} {'mb':>3} {'bubble':>9} "
            f"{'duration':>9} {'samples/s':>13} {'peak_bytes':>12}"
        )
        for item in comparison["ranked_feasible"]:
            print(
                f"{item['rank']:>4} {item['plan_id']:<24} {item['micro_batch_count']:>3} "
                f"{_fmt_pct(item['bubble_rate']):>9} {item['total_duration_units']:>9} "
                f"{item['throughput_samples_per_second']:>13.3f} "
                f"{item['peak_stage_bytes']:>12}"
            )
    if comparison["infeasible"]:
        print(f"\n{'plan':<24} {'mb':>3} {'reason codes':<56} overflow stages")
        for item in comparison["infeasible"]:
            print(
                f"{item['plan_id']:<24} {item['micro_batch_count']:>3} "
                f"{_reason_codes(item):<56} {','.join(item['overflow_stage_ids']) or '-'}"
            )
    recommended = comparison["recommended"]
    if recommended:
        print(
            f"\nRECOMMENDED plan={recommended['plan_id']} "
            f"micro_batches={recommended['micro_batch_count']} "
            f"bubble_rate={_fmt_pct(recommended['bubble_rate'])} "
            f"throughput={recommended['throughput_samples_per_second']:.3f} samples/s"
        )
    else:
        print("\nRECOMMENDED none: no feasible combination.")


def _payload_plan(plan: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": plan["id"],
        "stage_count": plan["stage_count"],
        "layer_ranges": plan["layer_ranges"],
        "node_ids": plan["node_ids"],
    }


def command_generate(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    try:
        project = generate_project(
            seed=args.seed,
            layer_count=args.layers,
            node_count=args.nodes,
            train_rounds=args.rounds,
        )
    except ValueError as exc:
        raise PipelineError(
            "GENERATE_ARGUMENT",
            str(exc),
            EXIT_USAGE,
        ) from exc
    path = write_project(project, args.output)
    data = canonical_json_bytes(project)
    payload = {
        "output": str(path),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "seed": args.seed,
        "layer_count": len(project["layers"]),
        "node_count": len(project["nodes"]),
        "plan_ids": [plan["id"] for plan in project["stage_plans"]],
        "micro_batch_counts": project["micro_batch_counts"],
    }
    if not args.json:
        print(
            f"Generated {path} ({len(data)} bytes) "
            f"sha256={payload['sha256']}"
        )
        print(
            f"layers={payload['layer_count']} nodes={payload['node_count']} "
            f"plans={len(payload['plan_ids'])} micro_batches={payload['micro_batch_counts']}"
        )
    return payload, EXIT_OK


def command_show(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    plans = []
    for plan in project["stage_plans"]:
        issues = validate_plan(project, plan)
        plans.append(
            {
                **_payload_plan(plan),
                "valid": not issues,
                "issues": issues,
            }
        )
    payload = {
        "schema_version": project["schema_version"],
        "seed": project.get("generator", {}).get("seed"),
        "layer_count": len(project["layers"]),
        "node_count": len(project["nodes"]),
        "plan_count": len(project["stage_plans"]),
        "default_plan_id": project["default_plan_id"],
        "micro_batch_counts": project["micro_batch_counts"],
        "default_micro_batch_count": project["default_micro_batch_count"],
        "train_rounds": project["train_rounds"],
        "sample_batch_count": len(project["sample_batches"]),
        "sync_overhead_units": project["sync_overhead_units"],
        "seconds_per_time_unit": project["seconds_per_time_unit"],
        "plans": plans,
    }
    if not args.json:
        print(
            f"Project {args.project}: layers={payload['layer_count']} "
            f"nodes={payload['node_count']} plans={payload['plan_count']} "
            f"rounds={payload['train_rounds']} seed={payload['seed']}"
        )
        print(
            f"default_plan={payload['default_plan_id']} "
            f"default_micro_batches={payload['default_micro_batch_count']} "
            f"micro_batch_counts={payload['micro_batch_counts']}"
        )
        print(f"{'plan':<26} {'stages':>6} {'node assignment':<30} layer ranges")
        for plan in plans:
            print(
                f"{plan['id']:<26} {plan['stage_count']:>6} "
                f"{','.join(plan['node_ids']):<30} "
                f"{' '.join(f'{a}-{b}' for a, b in plan['layer_ranges'])}"
            )
            for problem in plan["issues"]:
                print(f"  INVALID {problem['code']}: {problem['message']}")
    return payload, EXIT_OK


def command_memory(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    plan = _selected_plan(project, args)
    microbatch_count = _selected_microbatch(project, args)
    memory = account_memory(project, plan, microbatch_count)
    payload = {
        "plan": _payload_plan(plan),
        "micro_batch_count": microbatch_count,
        "feasible": memory["feasible"],
        "memory": memory,
        "suggestions": memory["suggestions"],
    }
    if not args.json:
        _print_memory(memory)
    return payload, EXIT_OK if memory["feasible"] else EXIT_MEMORY


def command_schedule(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    plan = _selected_plan(project, args)
    microbatch_count = _selected_microbatch(project, args)
    memory = account_memory(project, plan, microbatch_count)
    schedule = build_schedule(project, plan, microbatch_count)
    payload = {
        "plan": _payload_plan(plan),
        "micro_batch_count": microbatch_count,
        "feasible": memory["feasible"],
        "memory_feasible": memory["feasible"],
        "reasons": memory["issues"],
        "schedule": schedule,
    }
    if not args.json:
        _print_schedule(schedule)
        if not memory["feasible"]:
            print("Memory feasibility=no")
            for problem in memory["issues"]:
                print(
                    f"REASON {problem['code']} {problem.get('stage_id')} "
                    f"overflow={problem.get('overflow_bytes')}"
                )
    return payload, EXIT_OK if memory["feasible"] else EXIT_MEMORY


def command_metrics(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    plan = _selected_plan(project, args)
    _require_valid_plan(project, plan)
    microbatch_count = _selected_microbatch(project, args)
    analysis = analyze_combination(project, plan, microbatch_count)
    payload = {
        "plan": _payload_plan(plan),
        "micro_batch_count": microbatch_count,
        "feasible": analysis["feasible"],
        "reasons": analysis["reasons"],
        "metrics": analysis["metrics"],
        "schedule_summary": analysis["schedule"]
        if analysis["schedule"] is None
        else {
            key: analysis["schedule"][key]
            for key in (
                "plan_id",
                "micro_batch_count",
                "stage_count",
                "total_duration_units",
                "scheduled_task_count",
                "stage_durations",
                "verification",
            )
        },
    }
    if not args.json and analysis["metrics"] is not None:
        _print_metrics(analysis["metrics"])
        if not analysis["feasible"]:
            print("Memory feasibility=no")
    return payload, EXIT_OK if analysis["feasible"] else EXIT_MEMORY


def command_analyze(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    plan = _selected_plan(project, args)
    _require_valid_plan(project, plan)
    microbatch_count = _selected_microbatch(project, args)
    analysis = analyze_combination(project, plan, microbatch_count)
    payload = {
        "plan": _payload_plan(plan),
        "micro_batch_count": microbatch_count,
        **analysis,
    }
    if not args.json:
        _print_analysis(analysis)
    return payload, EXIT_OK if analysis["feasible"] else EXIT_MEMORY


def command_train(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    plan = _selected_plan(project, args)
    _require_valid_plan(project, plan)
    microbatch_count = _selected_microbatch(project, args)
    analysis = analyze_combination(project, plan, microbatch_count)
    payload = {
        "plan": _payload_plan(plan),
        "micro_batch_count": microbatch_count,
        "feasible": analysis["feasible"],
        "reasons": analysis["reasons"],
        "training": analysis["training"],
    }
    if not args.json:
        _print_training(analysis["training"])
        if not analysis["feasible"]:
            print("Memory feasibility=no")
    return payload, EXIT_OK if analysis["feasible"] else EXIT_MEMORY


def command_compare(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    plans = _plans_for_compare(project, args)
    counts = _parse_microbatch_counts(project, args.micro_batch_counts)
    comparison = compare_combinations(project, plans, counts)
    if not args.json:
        _print_compare(comparison)
    return comparison, EXIT_OK if comparison["feasible_count"] else EXIT_MEMORY


def command_recommend(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    plans = _plans_for_compare(project, args)
    counts = _parse_microbatch_counts(project, args.micro_batch_counts)
    recommendation = recommend_combination(project, plans, counts)
    if not args.json:
        if recommendation["recommended"] is None:
            print("RECOMMENDED none: no feasible combination.")
        else:
            item = recommendation["recommended"]
            print(
                f"RECOMMENDED plan={item['plan_id']} "
                f"stages={item['stage_count']} micro_batches={item['micro_batch_count']} "
                f"nodes={','.join(item['node_ids'])}"
            )
            print(
                f"layer_ranges={' '.join(f'{a}-{b}' for a, b in item['layer_ranges'])} "
                f"bubble_rate={_fmt_pct(item['bubble_rate'])} "
                f"throughput={item['throughput_samples_per_second']:.3f} samples/s "
                f"duration={item['total_duration_units']} units "
                f"peak_stage_bytes={item['peak_stage_bytes']}"
            )
    return (
        recommendation,
        EXIT_OK if recommendation["recommended"] is not None else EXIT_MEMORY,
    )


def command_validate(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    results: list[dict[str, Any]] = []
    all_ok = True
    for plan in project["stage_plans"]:
        for microbatch_count in project["micro_batch_counts"]:
            analysis = analyze_combination(project, plan, microbatch_count)
            errors: list[dict[str, Any]] = []
            if analysis["schedule"] is not None:
                if not analysis["schedule"]["verification"]["ok"]:
                    errors.extend(analysis["schedule"]["verification"]["errors"])
                if not analysis["metrics"]["ok"]:
                    errors.append(
                        {
                            "code": "METRICS_CHECK",
                            "message": "Metrics checks did not all pass.",
                        }
                    )
                if not analysis["training"]["ok"]:
                    errors.append(
                        {
                            "code": "TRAINING_CHECK",
                            "message": "Training checks did not all pass.",
                        }
                    )
                for stage in analysis["memory"]["stages"]:
                    expected = (
                        stage["parameter_bytes"]
                        + stage["activation_bytes"]
                        + stage["boundary_cache_bytes"]
                    )
                    if expected != stage["total_bytes"]:
                        errors.append(
                            {
                                "code": "MEMORY_SUM",
                                "message": "Memory sum does not match total_bytes.",
                                "stage_id": stage["stage_id"],
                            }
                        )
            else:
                errors.extend(analysis["reasons"])
            if errors:
                all_ok = False
            results.append(
                {
                    "plan_id": plan["id"],
                    "micro_batch_count": microbatch_count,
                    "feasible": analysis["feasible"],
                    "internal_checks_ok": not errors,
                    "errors": errors,
                }
            )
    payload = {
        "checked_combinations": len(results),
        "internal_checks_ok": all_ok,
        "feasible_combinations": sum(item["feasible"] for item in results),
        "infeasible_combinations": sum(not item["feasible"] for item in results),
        "results": results,
    }
    if not args.json:
        print(
            f"Validated {len(results)} combinations: "
            f"internal_checks={'ok' if all_ok else 'FAILED'} "
            f"feasible={payload['feasible_combinations']} "
            f"infeasible={payload['infeasible_combinations']}"
        )
        for item in results:
            if item["errors"]:
                print(
                    f"  FAILED {item['plan_id']} mb={item['micro_batch_count']} "
                    f"errors={len(item['errors'])}"
                )
    return payload, EXIT_OK if all_ok else EXIT_INVALID


def command_demo(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = generate_project(seed=args.seed)
    comparison = compare_combinations(
        project, project["stage_plans"], project["micro_batch_counts"]
    )
    payload = {
        "seed": args.seed,
        "generated_in_memory": True,
        "feasible_count": comparison["feasible_count"],
        "infeasible_count": comparison["infeasible_count"],
        "recommended": comparison["recommended"],
    }
    if not args.json:
        print(
            f"Seed {args.seed}: {comparison['feasible_count']} feasible / "
            f"{comparison['combination_count']} combinations"
        )
        _print_compare(comparison)
    return payload, EXIT_OK if comparison["feasible_count"] else EXIT_MEMORY


def _interactive_memory(
    project: dict[str, Any], plan: dict[str, Any], microbatch_count: int
) -> None:
    _print_memory(account_memory(project, plan, microbatch_count))


def _interactive_plan(
    project: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    if state.get("custom_plan") is not None:
        return state["custom_plan"]
    return get_plan(project, state["plan_id"])


def _interactive_compare(
    project: dict[str, Any], state: dict[str, Any]
) -> None:
    custom = state.get("custom_plan")
    plans = list(project["stage_plans"])
    if custom is not None and all(plan["id"] != custom["id"] for plan in plans):
        plans.append(custom)
    comparison = compare_combinations(project, plans, project["micro_batch_counts"])
    _print_compare(comparison)


def _interactive_recommend(
    project: dict[str, Any], state: dict[str, Any]
) -> None:
    custom = state.get("custom_plan")
    plans = list(project["stage_plans"])
    if custom is not None and all(plan["id"] != custom["id"] for plan in plans):
        plans.append(custom)
    recommendation = recommend_combination(
        project, plans, project["micro_batch_counts"]
    )
    item = recommendation["recommended"]
    if item is None:
        print("RECOMMENDED none: no feasible combination.")
        return
    print(
        f"RECOMMENDED plan={item['plan_id']} micro_batches={item['micro_batch_count']} "
        f"bubble_rate={_fmt_pct(item['bubble_rate'])} "
        f"throughput={item['throughput_samples_per_second']:.3f} samples/s"
    )


def _interactive_help() -> None:
    print(
        "Commands:\n"
        "  show                         project summary\n"
        "  plans                        list stage plans\n"
        "  plan <id>                    select a stage plan\n"
        "  microbatches <n> | mb <n>    select micro-batch count\n"
        "  use <plan-id> [n]            select plan and micro-batches together\n"
        "  stage-count <n>              build and select a balanced custom plan\n"
        "  ranges <a-b,c-d,...>         build a custom plan over contiguous layers\n"
        "  nodes <id,id,...>            change the custom plan's node assignment\n"
        "  reset                        return to project defaults\n"
        "  memory                       show stage memory accounting\n"
        "  schedule                     show the micro-batch timetable\n"
        "  metrics                      show bubble intervals and utilization\n"
        "  train                        show round timing and throughput\n"
        "  analyze | report             show the full selected report\n"
        "  compare                      compare all plans and micro-batch counts\n"
        "  recommend                    rank feasible combinations\n"
        "  status                       show current selection\n"
        "  help                         show this help\n"
        "  quit | exit                  leave interactive mode"
    )


def command_interactive(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    project = load_project(args.project)
    state: dict[str, Any] = {
        "plan_id": project["default_plan_id"],
        "micro_batch_count": project["default_micro_batch_count"],
        "custom_plan": None,
    }
    print(
        f"Loaded {args.project}. Type 'help' for commands. "
        f"Selected plan={state['plan_id']} micro_batches={state['micro_batch_count']}."
    )
    while True:
        try:
            line = input("pipeline> ").strip()
        except EOFError:
            print()
            break
        except KeyboardInterrupt:
            print()
            continue
        if not line:
            continue
        try:
            parts = shlex.split(line)
        except ValueError as exc:
            print(f"error[CLI_USAGE]: {exc}")
            continue
        command = parts[0].lower()
        if command in ("quit", "exit"):
            break
        try:
            if command == "help":
                _interactive_help()
            elif command == "status":
                plan = _interactive_plan(project, state)
                print(
                    f"plan={plan['id']} stages={plan['stage_count']} "
                    f"micro_batches={state['micro_batch_count']} "
                    f"ranges={' '.join(f'{a}-{b}' for a, b in plan['layer_ranges'])} "
                    f"nodes={','.join(plan['node_ids'])}"
                )
            elif command == "show":
                args_copy = argparse.Namespace(project=args.project, json=False)
                command_show(args_copy)
            elif command == "plans":
                for plan in project["stage_plans"]:
                    print(
                        f"{plan['id']:<26} stages={plan['stage_count']} "
                        f"nodes={','.join(plan['node_ids'])}"
                    )
                custom = state.get("custom_plan")
                if custom is not None:
                    print(
                        f"{custom['id']:<26} stages={custom['stage_count']} "
                        f"nodes={','.join(custom['node_ids'])} (custom)"
                    )
            elif command == "plan":
                if len(parts) != 2:
                    raise PipelineError("CLI_USAGE", "Usage: plan <plan-id>", EXIT_USAGE)
                candidate = get_plan(project, parts[1])
                state["plan_id"] = candidate["id"]
                state["custom_plan"] = None
                print(f"Selected plan={candidate['id']}.")
            elif command in ("microbatches", "mb"):
                if len(parts) != 2:
                    raise PipelineError(
                        "CLI_USAGE", "Usage: microbatches <positive-integer>", EXIT_USAGE
                    )
                value = int(parts[1])
                if value <= 0:
                    raise ValueError("micro-batch count must be positive")
                state["micro_batch_count"] = value
                print(f"Selected micro_batches={value}.")
            elif command == "use":
                if len(parts) not in (2, 3):
                    raise PipelineError(
                        "CLI_USAGE", "Usage: use <plan-id> [micro-batch-count]", EXIT_USAGE
                    )
                candidate = get_plan(project, parts[1])
                state["plan_id"] = candidate["id"]
                state["custom_plan"] = None
                if len(parts) == 3:
                    value = int(parts[2])
                    if value <= 0:
                        raise ValueError("micro-batch count must be positive")
                    state["micro_batch_count"] = value
                print(
                    f"Selected plan={state['plan_id']} "
                    f"micro_batches={state['micro_batch_count']}."
                )
            elif command == "stage-count":
                if len(parts) != 2:
                    raise PipelineError(
                        "CLI_USAGE", "Usage: stage-count <positive-integer>", EXIT_USAGE
                    )
                stage_count = int(parts[1])
                if stage_count <= 0:
                    raise ValueError("stage count must be positive")
                custom = derive_balanced_plan(project, stage_count)
                state["custom_plan"] = custom
                state["plan_id"] = custom["id"]
                print(
                    f"Selected custom plan={custom['id']} "
                    f"ranges={' '.join(f'{a}-{b}' for a, b in custom['layer_ranges'])}."
                )
            elif command == "ranges":
                if len(parts) != 2:
                    raise PipelineError(
                        "CLI_USAGE", "Usage: ranges <a-b,c-d,...>", EXIT_USAGE
                    )
                ranges = parse_ranges(parts[1])
                current = _interactive_plan(project, state)
                if len(current["node_ids"]) == len(ranges):
                    nodes = list(current["node_ids"])
                else:
                    nodes = [node["id"] for node in project["nodes"][: len(ranges)]]
                custom = make_custom_plan(project, "interactive-custom", ranges, nodes)
                state["custom_plan"] = custom
                state["plan_id"] = custom["id"]
                print(
                    f"Selected custom plan={custom['id']} "
                    f"nodes={','.join(custom['node_ids'])}."
                )
            elif command == "nodes":
                if len(parts) != 2:
                    raise PipelineError(
                        "CLI_USAGE", "Usage: nodes <id,id,...>", EXIT_USAGE
                    )
                current = _interactive_plan(project, state)
                nodes = parse_node_ids(parts[1])
                custom = make_custom_plan(
                    project,
                    "interactive-custom",
                    [list(item) for item in current["layer_ranges"]],
                    nodes,
                )
                state["custom_plan"] = custom
                state["plan_id"] = custom["id"]
                print(f"Selected custom plan={custom['id']} nodes={','.join(nodes)}.")
            elif command == "reset":
                state["plan_id"] = project["default_plan_id"]
                state["micro_batch_count"] = project["default_micro_batch_count"]
                state["custom_plan"] = None
                print(
                    f"Reset to plan={state['plan_id']} "
                    f"micro_batches={state['micro_batch_count']}."
                )
            elif command == "memory":
                plan = _interactive_plan(project, state)
                _interactive_memory(project, plan, state["micro_batch_count"])
            elif command == "schedule":
                plan = _interactive_plan(project, state)
                _print_schedule(build_schedule(project, plan, state["micro_batch_count"]))
            elif command == "metrics":
                plan = _interactive_plan(project, state)
                analysis = analyze_combination(project, plan, state["micro_batch_count"])
                if analysis["metrics"] is not None:
                    _print_metrics(analysis["metrics"])
            elif command == "train":
                plan = _interactive_plan(project, state)
                analysis = analyze_combination(project, plan, state["micro_batch_count"])
                if analysis["training"] is not None:
                    _print_training(analysis["training"])
            elif command in ("analyze", "report"):
                plan = _interactive_plan(project, state)
                _print_analysis(
                    analyze_combination(project, plan, state["micro_batch_count"])
                )
            elif command == "compare":
                _interactive_compare(project, state)
            elif command == "recommend":
                _interactive_recommend(project, state)
            else:
                print(f"Unknown command: {command}. Type 'help'.")
        except PipelineError as exc:
            print(f"error[{exc.code}]: {exc.message}")
        except ValueError as exc:
            print(f"error[CLI_VALUE]: {exc}")
    payload = {
        "interactive_session": "ended",
        "final_plan_id": state["plan_id"],
        "final_micro_batch_count": state["micro_batch_count"],
    }
    return payload, EXIT_OK


def _dispatch(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    handlers = {
        "generate": command_generate,
        "show": command_show,
        "memory": command_memory,
        "schedule": command_schedule,
        "metrics": command_metrics,
        "analyze": command_analyze,
        "report": command_analyze,
        "train": command_train,
        "compare": command_compare,
        "recommend": command_recommend,
        "validate": command_validate,
        "interactive": command_interactive,
        "demo": command_demo,
    }
    return handlers[args.command](args)


def _emit_json(command: str, payload: dict[str, Any], exit_code: int) -> None:
    output = {
        "ok": exit_code in (EXIT_OK, EXIT_MEMORY),
        "command": command,
        "exit_code": exit_code,
    }
    for key, value in payload.items():
        if key not in output:
            output[key] = value
    print(json.dumps(output, ensure_ascii=False, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    json_requested = "--json" in raw_args
    parser = build_parser()
    if not raw_args:
        parser.print_help()
        return EXIT_OK
    try:
        args = parser.parse_args(raw_args)
        if args.command is None:
            parser.print_help()
            return EXIT_OK
        payload, exit_code = _dispatch(args)
        if getattr(args, "json", False):
            _emit_json(args.command, payload, exit_code)
        return exit_code
    except PipelineError as exc:
        if json_requested:
            print(json.dumps(exc.to_dict(), ensure_ascii=False, sort_keys=True))
        else:
            print(f"error[{exc.code}] exit={exc.exit_code}: {exc.message}", file=sys.stderr)
            if exc.details:
                print(
                    json.dumps(exc.details, ensure_ascii=False, indent=2, sort_keys=True),
                    file=sys.stderr,
                )
        return exc.exit_code
    except BrokenPipeError:
        return EXIT_OK
