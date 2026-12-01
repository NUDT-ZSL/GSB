#!/usr/bin/env python3
"""端到端验收脚本（仅标准库）。

覆盖任务验收三项要求与关键约束：
1. 缺陷抽取准确率：对照 data/extraction_ground_truth.json 做事件级/记录级核对；
2. 小规模实例穷举最优 vs 启发式目标值一致，且计划通过独立约束校验，
   并注入重叠变异验证 overlap_conflict 检测；
3. SQLite 持久化与资源变更差异：新增/消失违背、轮对等待时分变化、旧方案可读。

运行：python3 tests/acceptance.py
退出码 0 表示全部通过。
"""
from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import replace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from wheel_sched.ingest import build_wheel_inputs, load_dataset  # noqa: E402
from wheel_sched.model import build_candidates  # noqa: E402
from wheel_sched.optimizer import exhaustive_solve, solve_schedule  # noqa: E402
from wheel_sched.pipeline import run_pipeline  # noqa: E402
from wheel_sched.report import evaluate_extraction  # noqa: E402
from wheel_sched.store import diff_runs, init_db, load_run_plan  # noqa: E402
from wheel_sched.tendency import apply_tendency_to_jobs, compute_tendencies  # noqa: E402
from wheel_sched.validate import recompute_objective, validate_plan  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def load_generator():
    path = os.path.join(ROOT, "tools", "generate_data.py")
    spec = importlib.util.spec_from_file_location("generate_data_accept", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def part_extraction() -> None:
    print("\n== 1. 缺陷抽取准确率 ==")
    for dataset_name, rel in (("主实例", "data"), ("小规模实例", os.path.join("data", "small"))):
        dataset = load_dataset(os.path.join(ROOT, rel))
        acc = evaluate_extraction(dataset["events"], dataset["ground_truth"])
        print(f"  {dataset_name}: P={acc['precision']:.4f} R={acc['recall']:.4f} "
              f"F1={acc['f1']:.4f} 记录级 {acc['record_exact_count']}/{acc['record_count']}")
        check(f"{dataset_name} 事件级精确率=1", acc["precision"] == 1.0, str(acc["missing_events"]))
        check(f"{dataset_name} 事件级召回率=1", acc["recall"] == 1.0, str(acc["extra_events"]))
        check(f"{dataset_name} 记录级完全一致", acc["record_exact_count"] == acc["record_count"])

    data = load_dataset(os.path.join(ROOT, "data"))
    _rows, quarantine, jobs = build_wheel_inputs(
        data["records"], data["events"], data["profiles"], data["curve"], data["res"]
    )
    codes = {(q.wheel_id, q.reason_code) for q in quarantine}
    check("W13 缺失严重程度进入隔离表", ("W13", "missing_severity") in codes, str(codes))
    check("W14 里程矛盾进入隔离表", ("W14", "mileage_contradiction") in codes, str(codes))
    check("隔离表非空且作业集合排除异常轮对", len(quarantine) >= 2 and "W13" not in jobs and "W14" not in jobs)


def _build_small_jobs():
    dataset = load_dataset(os.path.join(ROOT, "data", "small"))
    res = dataset["res"]
    _rows, _q, jobs_initial = build_wheel_inputs(
        dataset["records"], dataset["events"], dataset["profiles"], dataset["curve"], res
    )
    tendencies = compute_tendencies(list(jobs_initial.values()), dataset["events"], res)
    jobs = {j.wheel_id: j for j in apply_tendency_to_jobs(list(jobs_initial.values()), tendencies, res)}
    candidates = {wid: build_candidates(job, res) for wid, job in jobs.items()}
    solver_jobs = {wid: job for wid, job in jobs.items() if candidates[wid]}
    return res, jobs, solver_jobs, candidates


def part_exhaustive() -> None:
    print("\n== 2. 小规模穷举最优核对与约束满足 ==")
    res, _jobs, solver_jobs, candidates = _build_small_jobs()
    ex = exhaustive_solve(solver_jobs, res, candidates)
    check("穷举枚举了全部候选方案", ex.schedules_evaluated > 0 and ex.optimum_objective is not None,
          f"evaluated={ex.schedules_evaluated}")
    print(f"  穷举：枚举 {ex.schedules_evaluated}，可行 {ex.feasible_schedules}，"
          f"最优目标 {ex.optimum_objective:.6f}")

    heuristic = solve_schedule(solver_jobs, res, candidates, time_budget_sec=2.0, seed=20261202)
    h_obj = heuristic.best.objective
    print(f"  启发式：目标 {h_obj:.6f}，用时 {heuristic.elapsed_sec}s，迭代 {heuristic.iterations}")
    check("启发式目标值 == 穷举最优", abs(h_obj - ex.optimum_objective) <= 1e-6,
          f"h={h_obj} ex={ex.optimum_objective}")

    plan_violations = validate_plan(heuristic.best.rows, solver_jobs, res)
    check("启发式方案通过独立约束校验（无重叠/超窗/资质问题）", plan_violations == [],
          json.dumps([v.to_dict() for v in plan_violations], ensure_ascii=False))
    ex_violations = validate_plan(ex.best.rows, solver_jobs, res)
    check("穷举最优方案通过独立约束校验", ex_violations == [])

    total, wait_c, switch_c = recompute_objective(heuristic.best.rows, solver_jobs, res)
    check("目标可由计划行独立重算", abs(total - h_obj) <= 1e-6
          and abs((wait_c + switch_c) - h_obj) <= 1e-6, f"recompute={total}")

    # 重叠变异检测：把第一条作业人为拉长到与同工位下一条重叠。
    rows = heuristic.best.rows
    by_station = {}
    for row in rows:
        by_station.setdefault(row.station_id, []).append(row)
    mutated = list(rows)
    for station_id, station_rows in by_station.items():
        ordered = sorted(station_rows, key=lambda r: r.order_index)
        if len(ordered) >= 2:
            first = ordered[0]
            mutated = [replace(first, end_min=ordered[1].start_min + 5) if r is first else r for r in rows]
            break
    mutation_violations = validate_plan(mutated, solver_jobs, res)
    check("重叠变异能被 overlap_conflict 检出",
          any(v.category == "overlap_conflict" for v in mutation_violations),
          str([v.category for v in mutation_violations]))

    # CLI 子进程冒烟：exhaustive 命令返回一致结论。
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "run_schedule.py"), "exhaustive",
         "--data", os.path.join(ROOT, "data", "small"), "--budget", "1"],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    check("CLI exhaustive 退出码 0 且报告一致",
          proc.returncode == 0 and "一致 ✓" in proc.stdout, proc.stdout[-500:] + proc.stderr[-500:])


def part_pipeline_and_persistence() -> tuple[str, str]:
    print("\n== 3. 主实例端到端与 SQLite 持久化 ==")
    tmp = tempfile.mkdtemp(prefix="accept_main_")
    db = os.path.join(tmp, "wheel_schedule.db")
    out = os.path.join(tmp, "output")
    result = run_pipeline(
        data_dir=os.path.join(ROOT, "data"), output_dir=out, db_path=db,
        budget_sec=3.0, seed=20261202, label="accept-main",
    )
    keys = {v["violation_key"] for v in result["violations"]}
    categories = {v["category"] for v in result["violations"]}
    check("W10 无承接工位 -> station_capability 违背",
          "station_capability:W10:brake_disc_crack" in keys)
    check("W11 人员资质不匹配 -> personnel_qualification 违背",
          "personnel_qualification:W11" in keys)
    check("异常隔离以 data_anomaly 进入违背清单",
          any(k.startswith("data_anomaly:D-CUR-13") for k in keys)
          and any(k.startswith("data_anomaly:D-CUR-14") for k in keys))
    check("产能紧张产生 window_capacity 违背且未排入可行方案",
          any(k.startswith("window_capacity:") for k in keys)
          and len(result["plan"]) + len(result["unassigned"]) == 11)
    check("最终计划无 plan_validation 类违背",
          all(v.get("source") != "plan_validation" for v in result["violations"]),
          str([v["violation_key"] for v in result["violations"] if v.get("source") == "plan_validation"]))
    check("每条违背均含修正建议", all(v.get("suggestion") for v in result["violations"]))

    # 风险分反推核对。
    risk_ok = all(
        abs(e["risk_score"] - e["wait_min"] * e["priority_weight"]) <= 1e-3
        and abs(e["risk_check"] - e["wait_min"] * e["priority_weight"]) <= 1e-3
        for e in result["review_list"]
    )
    check("优先复核风险分可由 wait_min * priority_weight 反推", risk_ok)
    sorted_ok = all(
        result["review_list"][i]["risk_score"] >= result["review_list"][i + 1]["risk_score"]
        for i in range(len(result["review_list"]) - 1)
    )
    check("复核清单按风险分降序", sorted_ok)
    actions = {d["action"] for d in result["dispositions"]}
    check("处置建议覆盖规定动作集合",
          {"立即更换", "限速跟踪", "下次窗口复查"} & actions == {"立即更换", "限速跟踪", "下次窗口复查"},
          str(actions))

    # 产物文件存在。
    for name in ("plan.json", "plan.csv", "violations.csv", "review_list.csv",
                  "dispositions.csv", "quarantine.csv", "optimization_input.csv",
                  "candidate_windows.csv", "report.md", "extraction_report.json"):
        check(f"产物文件 {name} 存在", os.path.exists(os.path.join(out, name)))

    # SQLite 可读回。
    run_id = result["meta"]["run_id"]
    loaded = load_run_plan(init_db(db), run_id)
    check("SQLite runs/plan/violations/quarantine/review 行数一致",
          loaded["run"]["run_id"] == run_id
          and len(loaded["plan"]) == len(result["plan"])
          and len(loaded["violations"]) == len(result["violations"])
          and len(loaded["quarantine"]) == len(result["quarantine"])
          and len(loaded["review"]) == len(result["review_list"]))
    conn = sqlite3.connect(db)
    input_count = conn.execute("SELECT COUNT(*) FROM wheels_input WHERE run_id=?", (run_id,)).fetchone()[0]
    event_count = conn.execute("SELECT COUNT(*) FROM defect_events WHERE run_id=?", (run_id,)).fetchone()[0]
    conn.close()
    check("wheels_input 持久化 15 只轮对", input_count == 15, f"count={input_count}")
    check("defect_events 持久化 33 条事件", event_count == 33, f"count={event_count}")
    return db, run_id


def part_diff() -> None:
    print("\n== 4. 窗口/资源变更差异比较与重新求解 ==")
    gen = load_generator()
    tmp = tempfile.mkdtemp(prefix="accept_diff_")
    d1 = os.path.join(tmp, "data_v1")
    d2 = os.path.join(tmp, "data_v2")
    gen.write_main_dataset(d1, "v1")
    gen.write_main_dataset(d2, "v2")
    db = os.path.join(tmp, "diff.db")
    r1 = run_pipeline(d1, output_dir=os.path.join(tmp, "o1"), db_path=db,
                      budget_sec=5.0, seed=42, label="diff-v1")
    r2 = run_pipeline(d2, output_dir=os.path.join(tmp, "o2"), db_path=db,
                      budget_sec=5.0, seed=42, label="diff-v2")
    old_id, new_id = r1["meta"]["run_id"], r2["meta"]["run_id"]
    conn = init_db(db)
    report = diff_runs(conn, old_id, new_id)
    diff_rows = conn.execute("SELECT COUNT(*) FROM diff_reports").fetchone()[0]
    conn.close()

    new_keys = [v["violation_key"] for v in report["violations"]["new"]]
    resolved_keys = [v["violation_key"] for v in report["violations"]["resolved"]]
    print("  新增违背:", new_keys)
    print("  消失违背:", resolved_keys)
    print("  ", report["summary"])
    check("差异报告标出新增违背", len(new_keys) >= 1, str(report["violations"]))
    check("差异报告标出消失违背（W10 新增工位后 station_capability 消失）",
          "station_capability:W10:brake_disc_crack" in resolved_keys, str(resolved_keys))
    check("W11 工位承接范围变更产生新违背键",
          "station_capability:W11:axle_crack" in new_keys, str(new_keys))
    check("W11 旧的人员资质违背键在新方案中消失",
          "personnel_qualification:W11" in resolved_keys, str(resolved_keys))
    nonzero_wait = [c for c in report["wait_changes"]
                    if c["wait_delta_min"] is not None and c["wait_delta_min"] != 0]
    check("差异报告标出轮对等待时分变化（存在非零 delta）", len(nonzero_wait) >= 1,
          str(report["wait_changes"]))
    check("差异报告含新纳入计划轮对（W10 旧无方案->新 S4）",
          any(c["wheel_id"] == "W10" and c["new_station"] == "S4" for c in report["wait_changes"]))
    check("diff_reports 已持久化", diff_rows >= 1)

    # 旧方案可从数据库读取并与新方案对比。
    old_loaded = load_run_plan(init_db(db), old_id)
    check("旧方案可从 SQLite 读取", len(old_loaded["plan"]) == len(r1["plan"]))

    # CLI diff 子进程。
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "run_schedule.py"), "diff",
         "--db", db, "--old-run", str(old_id), "--new-run", str(new_id)],
        cwd=ROOT, capture_output=True, text=True, timeout=30,
    )
    check("CLI diff 退出码 0 并输出摘要", proc.returncode == 0 and "新增违背" in proc.stdout,
          proc.stdout[-400:] + proc.stderr[-400:])


def main() -> int:
    print(f"仓库根目录: {ROOT}")
    part_extraction()
    part_exhaustive()
    part_pipeline_and_persistence()
    part_diff()
    print(f"\n==== 验收结果：PASS={PASS} FAIL={FAIL} ====")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
