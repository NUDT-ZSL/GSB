"""端到端编排：基准、自适应、阈值增量复用与全量重跑核验。"""

from __future__ import annotations

import copy
import json
import os
import sqlite3

from . import config, generate
from .executor import Engine
from .parser import parse_job
from .planner import compile_plans, load_catalog
from .report import (compare_rows, cost_comparison, render_text_report,
                     run_summary)


def load_jobs(work_dir: str = config.WORK_DIR):
    path = os.path.join(work_dir, "jobs", "jobs.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def open_db(work_dir: str = config.WORK_DIR):
    return sqlite3.connect(os.path.join(work_dir, "map_tiles.db"))


def run_all(threshold: float = config.DEFAULT_SWITCH_THRESHOLD,
            work_dir: str = config.WORK_DIR, seed: int = config.SEED):
    """跑基准与自适应两套，并产出逐作业汇总与总览。"""
    db_path, jobs = generate.setup(work_dir, seed)
    conn = sqlite3.connect(db_path)
    engine = Engine(conn)
    catalog = load_catalog(conn)
    summaries = []
    comparisons = []

    try:
        for job in jobs:
            pred = parse_job(job)
            plans = compile_plans(pred, catalog, job["static_assumptions"])

            baseline = engine.run_job(
                pred, plans, job["static_assumptions"], catalog,
                mode="static", threshold=threshold,
                run_id=f"static:{job['job_id']}",
            )
            adaptive = engine.run_job(
                pred, plans, job["static_assumptions"], catalog,
                mode="adaptive", threshold=threshold,
                run_id=f"adaptive@{threshold}:{job['job_id']}",
            )
            direct = engine.direct_sql_result(pred)
            mismatch_base = compare_rows(direct, baseline.output_rows)
            mismatch_adapt = compare_rows(direct, adaptive.output_rows)
            mismatches = mismatch_base + mismatch_adapt

            persistence = engine.verify_persistence_roundtrip(
                f"adaptive@{threshold}:{job['job_id']}", adaptive)
            summaries.append(run_summary(job, plans, baseline, adaptive,
                                         mismatches, persistence))
            comparisons.append(cost_comparison(job, baseline, adaptive))
    finally:
        conn.commit()
        conn.close()

    under = [c for c in comparisons if c["bias"] == "under"]
    under_switched = [c for c in under if c["switched"]]
    under_lower = [c for c in under if c["adaptive_lower_cost"]]
    overview = {
        "threshold": threshold,
        "job_count": len(jobs),
        "switched_count": sum(1 for c in comparisons if c["switched"]),
        "consistency_all_identical": all(s["consistency"]["identical"]
                                         for s in summaries),
        "persistence_all_identical": all(
            all(c["row_identical"] for c in s["persistence_checks"])
            for s in summaries),
        "underestimated_jobs": len(under),
        "underestimated_switched": len(under_switched),
        "underestimated_lower_cost": len(under_lower),
        "underestimated_check_passed": (
            len(under) > 0 and len(under_lower) == len(under_switched)
            and len(under_switched) > 0
        ),
    }
    return {
        "db_path": db_path,
        "jobs": jobs,
        "summaries": summaries,
        "cost_comparison": comparisons,
        "overview": overview,
    }


def _decision_flips(old_result, new_threshold: float) -> bool:
    """判断阈值修改后该作业的切换判定是否可能改变。

    已切换作业：新阈值不小于切换点相对偏离时，可能不再切换。
    未切换作业：存在超旧阈值的判定点且新阈值更小，可能变为切换。
    """
    deviations = [abs(p["relative_deviation"]) for p in old_result.trace]
    if old_result.switched:
        return min(deviations) <= new_threshold
    return any(d > new_threshold for d in deviations)


def rerun_with_threshold(old_result_bundle: dict,
                         new_threshold: float,
                         work_dir: str = config.WORK_DIR):
    """阈值变更：仅重算判定可能翻转的作业，其余沿用旧结果，再与全量重跑比对。"""
    jobs = old_result_bundle["jobs"]
    old_threshold = old_result_bundle["overview"]["threshold"]

    full = run_all(new_threshold, work_dir)
    full_by_id = {s["job_id"]: s for s in full["summaries"]}

    conn = open_db(work_dir)
    engine = Engine(conn)
    catalog = load_catalog(conn)
    incremental = {}
    partition = {"recomputed": [], "reused": []}
    old_adaptive = {s["job_id"]: s for s in old_result_bundle["summaries"]}

    class _OldResult:
        def __init__(self, summary):
            self.trace = summary["switch_trace"]
            self.switched = summary["adaptive"]["switched"]
            self.threshold = old_threshold

    try:
        for job in jobs:
            jid = job["job_id"]
            old_summary = old_adaptive[jid]
            flips = _decision_flips(_OldResult(old_summary), new_threshold)
            if flips:
                pred = parse_job(job)
                plans = compile_plans(pred, catalog,
                                      job["static_assumptions"])
                adaptive = engine.run_job(
                    pred, plans, job["static_assumptions"], catalog,
                    mode="adaptive", threshold=new_threshold,
                    run_id=f"adaptive@{new_threshold}:{jid}",
                )
                baseline = engine.run_job(
                    pred, plans, job["static_assumptions"], catalog,
                    mode="static", threshold=new_threshold,
                    run_id=f"static:{jid}",
                )
                mismatches = compare_rows(
                    engine.direct_sql_result(pred), adaptive.output_rows)
                persistence = engine.verify_persistence_roundtrip(
                    f"adaptive@{new_threshold}:{jid}", adaptive)
                summary = run_summary(job, plans, baseline, adaptive,
                                      mismatches, persistence)
                partition["recomputed"].append(jid)
            else:
                summary = copy.deepcopy(old_summary)
                partition["reused"].append(jid)
            incremental[jid] = summary
    finally:
        conn.commit()
        conn.close()

    cross_checks = []
    for job in jobs:
        jid = job["job_id"]
        inc, full_sum = incremental[jid], full_by_id[jid]
        is_recomputed = jid in partition["recomputed"]
        same_output = (inc["adaptive"]["row_count"]
                       == full_sum["adaptive"]["row_count"])
        same_scan = (inc["adaptive"]["scan_rows"]
                     == full_sum["adaptive"]["scan_rows"])
        same_cost = (inc["adaptive"]["cost"]
                     == full_sum["adaptive"]["cost"])
        if is_recomputed:
            # 重算作业使用新阈值，完整轨迹（含阈值字段）必须逐点一致。
            same_trace = (inc["switch_trace"] == full_sum["switch_trace"])
        else:
            # 复用作业沿用旧结果：阈值字段保留旧值，但每个判定点的实际统计
            # 与判定结论必须与新阈值全量重跑一致。
            same_trace = (
                [p["decision"] for p in inc["switch_trace"]]
                == [p["decision"] for p in full_sum["switch_trace"]]
                and [p["actual_spatial_selectivity"]
                     for p in inc["switch_trace"]]
                == [p["actual_spatial_selectivity"]
                    for p in full_sum["switch_trace"]]
                and [p["cum_scan_rows"] for p in inc["switch_trace"]]
                == [p["cum_scan_rows"]
                    for p in full_sum["switch_trace"]]
            )
        cross_checks.append({
            "job_id": jid,
            "partition": "recomputed" if is_recomputed else "reused",
            "output_identical": same_output,
            "scan_rows_identical": same_scan,
            "cost_identical": same_cost,
            "trace_identical": same_trace,
            "all_identical": same_output and same_scan and same_cost
            and same_trace,
        })

    return {
        "old_threshold": old_threshold,
        "new_threshold": new_threshold,
        "partition": partition,
        "cross_checks": cross_checks,
        "all_partition_checks_passed": all(c["all_identical"]
                                           for c in cross_checks),
        "full_rerun_overview": full["overview"],
    }


def write_reports(bundle: dict, report_dir: str = config.REPORT_DIR):
    os.makedirs(report_dir, exist_ok=True)
    with open(os.path.join(report_dir, "full_report.json"), "w",
              encoding="utf-8") as fh:
        json.dump({
            "overview": bundle["overview"],
            "summaries": bundle["summaries"],
            "cost_comparison": bundle["cost_comparison"],
        }, fh, ensure_ascii=False, indent=2)
    text_path = os.path.join(report_dir, "report.txt")
    with open(text_path, "w", encoding="utf-8") as fh:
        for summary in bundle["summaries"]:
            fh.write(render_text_report(summary) + "\n\n")
        fh.write("代价对比总览:\n")
        for comp in bundle["cost_comparison"]:
            fh.write(json.dumps(comp, ensure_ascii=False) + "\n")
        fh.write("\n总览: " + json.dumps(bundle["overview"],
                                          ensure_ascii=False) + "\n")
    return text_path
