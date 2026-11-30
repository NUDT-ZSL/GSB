#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Optional

from duty_scheduler.db import (
    export_result,
    fetch_result,
    initialize_database,
    list_runs,
    query_view,
    save_result,
)
from duty_scheduler.incremental import (
    affected_scope,
    apply_changes,
    compare_plans,
    load_changes,
)
from duty_scheduler.models import Problem, load_json, load_problem
from duty_scheduler.reports import build_result
from duty_scheduler.solver import (
    Assignments,
    Scheduler,
    SearchTrace,
    SolverLimitError,
    brute_force_solve,
)


def _write_json(data: Any, output: Optional[str] = None) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if output:
        path = Path(output)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            handle.write(text)
            handle.write("\n")
    else:
        print(text)


def _add_problem_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--staff", required=True, help="人员清单 JSON")
    parser.add_argument("--shifts", required=True, help="班次需求 JSON")
    parser.add_argument("--availability", required=True, help="可用时段 JSON")
    parser.add_argument("--config", required=True, help="休息与夜班配置 JSON")


def _load_problem_from_args(args: argparse.Namespace) -> Problem:
    return load_problem(
        args.staff,
        args.shifts,
        args.availability,
        args.config,
    )


def _assignments_from_previous(result: dict[str, Any]) -> Assignments:
    schedule = result.get("schedule")
    if isinstance(schedule, list):
        assignments: Assignments = {}
        for shift in schedule:
            shift_id = str(shift.get("shift_id"))
            assigned = shift.get("assigned", [])
            staff_ids = []
            for item in assigned:
                if isinstance(item, str):
                    staff_ids.append(item)
                elif isinstance(item, dict):
                    staff_ids.append(str(item.get("staff_id")))
            assignments[shift_id] = [item for item in staff_ids if item]
        return assignments
    assignments_value = result.get("assignments")
    if isinstance(assignments_value, dict):
        return {
            str(shift_id): [str(staff_id) for staff_id in staff_ids]
            for shift_id, staff_ids in assignments_value.items()
        }
    raise ValueError("上期方案缺少 schedule 或 assignments，无法增量重排")


def _save_if_requested(
    result: dict[str, Any],
    db_path: Optional[str],
    base_run_id: Optional[int] = None,
    label: Optional[str] = None,
) -> Optional[int]:
    if not db_path:
        return None
    initialize_database(db_path)
    connection = sqlite3.connect(db_path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        if base_run_id is not None:
            exists = connection.execute(
                "SELECT 1 FROM schedule_runs WHERE id = ?", (base_run_id,)
            ).fetchone()
            if exists is None:
                base_run_id = None
        run_id = save_result(connection, result, base_run_id=base_run_id, label=label)
    finally:
        connection.close()
    return run_id


def command_solve(args: argparse.Namespace) -> dict[str, Any]:
    problem = _load_problem_from_args(args)
    scheduler = Scheduler(problem)
    assignments, trace = scheduler.solve(
        max_local_iterations=args.max_local_iterations
    )
    objective = scheduler.objective(assignments)
    result = build_result(problem, assignments, objective, trace, "solve")
    result["inputs"] = {
        "staff": str(args.staff),
        "shifts": str(args.shifts),
        "availability": str(args.availability),
        "config": str(args.config),
    }
    run_id = _save_if_requested(result, args.db, label=args.label)
    if run_id is not None:
        result["persisted_run_id"] = run_id
    _write_json(result, args.out)
    return result


def _load_previous(args: argparse.Namespace) -> tuple[dict[str, Any], Optional[int]]:
    if args.previous_plan:
        return load_json(args.previous_plan), None
    result = fetch_result(
        args.previous_db,
        int(args.previous_run_id) if args.previous_run_id is not None else None,
    )
    return result, int(result["database_record"]["run_id"])


def command_replan(args: argparse.Namespace) -> dict[str, Any]:
    original_problem = _load_problem_from_args(args)
    previous_result, base_run_id = _load_previous(args)
    previous_assignments = Scheduler(original_problem).normalize_assignments(
        _assignments_from_previous(previous_result)
    )
    before_scheduler = Scheduler(original_problem)
    before_objective = before_scheduler.objective(previous_assignments)

    changes = load_changes(args.changes)
    updated_problem, changed = apply_changes(original_problem, changes)
    updated_scheduler = Scheduler(updated_problem)
    direct_scope, affected, reasons = affected_scope(
        updated_scheduler, previous_assignments, changed
    )
    assignments, trace = updated_scheduler.solve(
        initial_assignments=previous_assignments,
        shift_ids=affected,
        max_local_iterations=args.max_local_iterations,
    )
    after_objective = updated_scheduler.objective(assignments)
    result = build_result(
        updated_problem,
        assignments,
        after_objective,
        trace,
        "replan",
        replanned_shift_ids=affected,
    )
    result["replan"] = compare_plans(
        original_problem,
        updated_problem,
        previous_assignments,
        assignments,
        before_objective,
        after_objective,
        direct_scope,
        affected,
        changed,
        reasons,
    )
    result["replan"]["label"] = str(changes.get("label", args.label or "增量重排"))
    result["inputs"] = {
        "staff": str(args.staff),
        "shifts": str(args.shifts),
        "availability": str(args.availability),
        "config": str(args.config),
        "changes": str(args.changes),
    }
    run_id = _save_if_requested(
        result,
        args.db,
        base_run_id=base_run_id,
        label=result["replan"]["label"],
    )
    if run_id is not None:
        result["persisted_run_id"] = run_id
    _write_json(result, args.out)
    return result


def command_brute_force(args: argparse.Namespace) -> dict[str, Any]:
    problem = _load_problem_from_args(args)
    scheduler = Scheduler(problem)
    solver_assignments, trace = scheduler.solve(
        max_local_iterations=args.max_local_iterations
    )
    brute = brute_force_solve(problem, max_states=args.max_states)
    solver_objective = scheduler.objective(solver_assignments)
    output = {
        "mode": "brute_force_check",
        "solver_objective": solver_objective.to_dict(),
        "brute_force_objective": brute.objective.to_dict(),
        "coverage_gap_matches_optimum": (
            solver_objective.skill_gap == brute.objective.skill_gap
        ),
        "solver_rank_no_worse_than_brute_force": (
            solver_objective.rank() <= brute.objective.rank()
        ),
        "gap_lower_bound": brute.objective.skill_gap,
        "states_explored": brute.states_explored,
        "solver": {
            "local_search_iterations": trace.iterations,
            "neighbours_examined": trace.neighbours_examined,
        },
        "solver_assignments": solver_assignments,
        "brute_force_assignments": brute.assignments,
    }
    _write_json(output, args.out)
    return output


def command_audit(args: argparse.Namespace) -> dict[str, Any]:
    problem = _load_problem_from_args(args)
    scheduler = Scheduler(problem)
    plan_result = load_json(args.plan)
    assignments = scheduler.normalize_assignments(
        _assignments_from_previous(plan_result)
    )
    objective = scheduler.objective(assignments)
    trace = SearchTrace(
        iterations=0,
        initial_objective=objective,
        final_objective=objective,
    )
    result = build_result(problem, assignments, objective, trace, "audit")
    result["audit_input"] = str(args.plan)
    run_id = _save_if_requested(result, args.db, label=args.label or "人工方案核对")
    if run_id is not None:
        result["persisted_run_id"] = run_id
    _write_json(result, args.out)
    return result


def command_query(args: argparse.Namespace) -> dict[str, Any]:
    result = query_view(args.db, args.view, args.run_id)
    _write_json(result, args.out)
    return result


def command_export(args: argparse.Namespace) -> dict[str, Any]:
    result = export_result(args.db, args.out, args.run_id)
    _write_json(result)
    return result


def command_list_runs(args: argparse.Namespace) -> dict[str, Any]:
    result = {"runs": list_runs(args.db)}
    _write_json(result, args.out)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="车辆调度平台周值班排班工具（仅使用 Python 标准库）"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    solve = subparsers.add_parser("solve", help="生成周排班、覆盖与疲劳报告")
    _add_problem_arguments(solve)
    solve.add_argument("--db", help="写入的 SQLite 数据库路径")
    solve.add_argument("--out", help="将完整结果另存为 JSON")
    solve.add_argument("--label", help="本次运行标签")
    solve.add_argument(
        "--max-local-iterations",
        type=int,
        default=500,
        help="局部搜索最大轮数",
    )
    solve.set_defaults(func=command_solve)

    replan = subparsers.add_parser(
        "replan", help="基于上期方案做受影响的增量重排"
    )
    _add_problem_arguments(replan)
    previous = replan.add_mutually_exclusive_group(required=True)
    previous.add_argument("--previous-plan", help="上期 solve/replan 输出的 JSON")
    previous.add_argument("--previous-db", help="包含上期方案的 SQLite 数据库")
    replan.add_argument(
        "--previous-run-id",
        type=int,
        help="上期数据库运行 ID；省略时使用最新运行",
    )
    replan.add_argument("--changes", required=True, help="请假/需求调整 JSON")
    replan.add_argument("--db", help="写入新方案的 SQLite 数据库路径")
    replan.add_argument("--out", help="将完整结果另存为 JSON")
    replan.add_argument("--label", help="本次重排标签")
    replan.add_argument(
        "--max-local-iterations",
        type=int,
        default=500,
        help="局部搜索最大轮数",
    )
    replan.set_defaults(func=command_replan)

    brute = subparsers.add_parser(
        "brute-force", help="小规模穷举并与启发式求解器对照"
    )
    _add_problem_arguments(brute)
    brute.add_argument("--max-states", type=int, default=2_000_000)
    brute.add_argument(
        "--max-local-iterations",
        type=int,
        default=500,
        help="启发式局部搜索最大轮数",
    )
    brute.add_argument("--out", help="将对照结果另存为 JSON")
    brute.set_defaults(func=command_brute_force)

    audit = subparsers.add_parser(
        "audit-plan", help="核对已有的周排班 JSON，不重新求解"
    )
    _add_problem_arguments(audit)
    audit.add_argument("--plan", required=True, help="待核对的排班方案 JSON")
    audit.add_argument("--db", help="将核对结果写入的 SQLite 数据库路径")
    audit.add_argument("--out", help="将核对结果另存为 JSON")
    audit.add_argument("--label", help="本次核对标签")
    audit.set_defaults(func=command_audit)

    query = subparsers.add_parser("query", help="查询指定数据库中的排班结果")
    query.add_argument("--db", required=True)
    query.add_argument("--run-id", type=int, help="运行 ID；省略时读取最新运行")
    query.add_argument(
        "--view",
        default="all",
        choices=[
            "all",
            "plan",
            "schedule",
            "coverage",
            "gap",
            "fatigue",
            "contacts",
            "escalation",
            "load",
            "replan",
            "replans",
        ],
    )
    query.add_argument("--out", help="查询结果输出 JSON 路径")
    query.set_defaults(func=command_query)

    export = subparsers.add_parser("export", help="导出指定运行记录为 JSON")
    export.add_argument("--db", required=True)
    export.add_argument("--run-id", type=int, help="运行 ID；省略时读取最新运行")
    export.add_argument("--out", required=True, help="导出 JSON 文件路径")
    export.set_defaults(func=command_export)

    run_list = subparsers.add_parser("list-runs", help="列出数据库运行记录")
    run_list.add_argument("--db", required=True)
    run_list.add_argument("--out", help="输出 JSON 路径")
    run_list.set_defaults(func=command_list_runs)
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.func(args)
    except (
        ValueError,
        KeyError,
        OSError,
        sqlite3.Error,
        json.JSONDecodeError,
        SolverLimitError,
    ) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        raise SystemExit(2)


if __name__ == "__main__":
    main()
