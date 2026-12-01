"""端到端流水线：读取 -> 抽取 -> 输入表/隔离 -> 候选 -> 倾向权重
-> 优化求解 -> 校验/违背清单 -> 处置/复核 -> 落盘与 SQLite 持久化。
"""
from __future__ import annotations

import os
from dataclasses import asdict
from datetime import datetime
from typing import Any, Optional

from .disposition import build_review_list, decide_for_excluded, decide_for_scheduled
from .ingest import build_wheel_inputs, load_dataset
from .model import ResourceModel, build_candidates, risk_score
from .optimizer import exhaustive_solve, solve_schedule
from .report import evaluate_extraction, render_markdown, write_csv, write_json
from .store import init_db, persist_run
from .tendency import apply_tendency_to_jobs, compute_tendencies
from .validate import Violation, recompute_objective, validate_plan
from .timeutil import iso_at


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _resource_gap_violations(
    row, job, candidates: dict[str, list[str]], res: ResourceModel
) -> list[Violation]:
    """对没有候选方案的就绪轮对生成资源不可行违背记录。"""
    violations: list[Violation] = []
    accepting = [
        st for st in res.stations.values()
        if all(t in st.accepts for t in job.defect_types)
    ]
    if not accepting:
        violations.append(
            Violation(
                key=f"station_capability:{job.wheel_id}:{job.primary_type}",
                category="station_capability",
                severity="blocker",
                wheel_id=job.wheel_id,
                station_id="ALL",
                time_range=f"窗口 {iso_at(res.window_start, 0)[11:16]}-{iso_at(res.window_start, res.window_len)[11:16]}",
                detail=(
                    f"缺陷类型 {job.primary_type}（{res.catalog.get(job.primary_type, {}).get('label', job.primary_type)}）"
                    f"要求类型集 {job.defect_types}，没有任何工位承接全部类型"
                ),
                suggestion=(
                    f"新增可承接 {job.primary_type} 的检修工位，或扩展现有工位承接目录后重新求解"
                ),
                source="resource_analysis",
            )
        )
        return violations

    # 有承接工位但无资质/时段匹配人员。
    detail_stations = []
    for station in accepting:
        qualified = [
            p for p in res.persons
            if station.station_id in p.station_ids
            and all(t in p.qualifies for t in job.defect_types)
        ]
        if not qualified:
            detail_stations.append(
                f"{station.station_id}({station.name})：无具备 {job.defect_types} 资质的人员"
            )
        else:
            fit = [
                p.person_id for p in qualified
                if any(e - s >= job.duration_min for s, e in p.intervals)
            ]
            if not fit:
                windows = "; ".join(
                    f"{p.person_id}{p.intervals}" for p in qualified
                )
                detail_stations.append(
                    f"{station.station_id}({station.name})：资质人员可用时段均短于 {job.duration_min} 分钟（{windows}）"
                )
    violations.append(
        Violation(
            key=f"personnel_qualification:{job.wheel_id}",
            category="personnel_qualification",
            severity="blocker",
            wheel_id=job.wheel_id,
            station_id=";".join(s.station_id for s in accepting),
            time_range=f"窗口长度 {res.window_len} 分钟",
            detail="；".join(detail_stations) or "候选工位上无匹配人员",
            suggestion=(
                f"为承接工位增配具备 {job.defect_types} 资质且值班时段覆盖作业时长的人员，"
                "或调整人员可用时段/作业工时后重新求解"
            ),
            source="resource_analysis",
        )
    )
    return violations


def _capacity_violation(
    wid: str,
    job,
    rows_by_wheel: dict,
    res: ResourceModel,
    candidates: dict[str, list[str]],
) -> Violation:
    loads: dict[str, int] = {}
    for row in rows_by_wheel.values():
        loads[row.station_id] = loads.get(row.station_id, 0) + (row.end_min - row.start_min)
    station_desc = ", ".join(
        f"{sid}(已排 {loads.get(sid, 0)}min)" for sid in candidates.keys()
    )
    return Violation(
        key=f"window_capacity:{wid}",
        category="window_capacity",
        severity="blocker",
        wheel_id=wid,
        station_id=";".join(candidates.get(wid, [])),
        time_range=f"窗口 [0, {res.window_len}] 分钟",
        detail=(
            f"轮对 {wid}（{job.primary_type}，严重等级 {job.severity}，需 {job.duration_min} 分钟）"
            f"在现有工位时段与人员资质下无法全部排入窗口；候选工位负载：{station_desc}"
        ),
        suggestion=(
            f"最小修正方向：为候选工位增加至少 {job.duration_min} 分钟可用时段"
            "（同步开放合格人员值班），或增开同类工位/增派资质人员；"
            "也可将该轮对调整至下一窗口并按限速跟踪处置"
        ),
        source="solver",
    )


def run_pipeline(
    data_dir: str = "data",
    output_dir: Optional[str] = "output",
    db_path: Optional[str] = "output/wheel_schedule.db",
    budget_sec: float = 10.0,
    seed: int = 20261202,
    label: Optional[str] = None,
    write_files: bool = True,
    verify_exhaustive: bool = False,
    conn=None,
) -> dict[str, Any]:
    """执行完整调度准备流程，返回可序列化结果字典。"""
    dataset = load_dataset(data_dir)
    records = dataset["records"]
    events = dataset["events"]
    res: ResourceModel = dataset["res"]

    input_rows, quarantine_rows, jobs_initial = build_wheel_inputs(
        records, events, dataset["profiles"], dataset["curve"], res
    )

    # 演化倾向权重，然后刷新综合优先级权重。
    tendencies = compute_tendencies(list(jobs_initial.values()), events, res)
    jobs = {
        job.wheel_id: job
        for job in apply_tendency_to_jobs(list(jobs_initial.values()), tendencies, res)
    }

    # 候选工位/人员（对所有就绪作业）。
    candidates_all: dict[str, dict[str, list[str]]] = {
        wid: build_candidates(job, res) for wid, job in jobs.items()
    }

    violations: list[Violation] = []

    # 1) 数据隔离 -> 数据异常违背。
    for q in quarantine_rows:
        violations.append(
            Violation(
                key=f"data_anomaly:{q.record_id}:{q.reason_code}",
                category="data_anomaly",
                severity="blocker",
                wheel_id=q.wheel_id,
                station_id=None,
                detail=q.reason_detail,
                suggestion="核对原始检修描述与运行里程曲线，补全严重程度/修正里程矛盾后重新导入",
                source="ingest_quarantine",
            )
        )

    # 2) 资源不可行轮对 -> 工位承接/人员资质违背，不进入求解器。
    solver_jobs: dict[str, Any] = {}
    for wid, job in jobs.items():
        if candidates_all[wid]:
            solver_jobs[wid] = job
        else:
            violations.extend(_resource_gap_violations(wid, job, candidates_all[wid], res))

    # 3) 求解。
    solve_result = solve_schedule(
        solver_jobs, res, candidates_all,
        time_budget_sec=budget_sec, seed=seed,
    )
    decode = solve_result.best
    rows = decode.rows
    rows_by_wheel = decode.row_by_wheel

    # 4) 独立校验最终计划（重叠/窗口/资质/人员占用）。
    plan_violations = validate_plan(rows, solver_jobs, res)
    violations.extend(plan_violations)

    # 5) 未排轮对 -> 窗口容量违背。
    for wid in decode.unassigned:
        if wid in solver_jobs:
            violations.append(
                _capacity_violation(
                    wid, solver_jobs[wid], rows_by_wheel, res, candidates_all[wid]
                )
            )

    # 目标独立重算核对。
    recomputed_total, recomputed_wait, recomputed_switch = recompute_objective(
        rows, solver_jobs, res
    )
    objective = {
        "total": round(recomputed_total, 6),
        "wait_component": round(recomputed_wait, 6),
        "switch_component": round(recomputed_switch, 6),
        "decoder_total": round(decode.objective, 6),
    }

    # 6) 计划序列化与风险分。
    plan_dicts: list[dict[str, Any]] = []
    weights: dict[str, float] = {}
    jobs_meta: dict[str, dict[str, Any]] = {}
    for row in sorted(rows, key=lambda r: (r.station_id, r.order_index)):
        job = solver_jobs[row.wheel_id]
        risk = risk_score(job, row.wait_min)
        weights[job.wheel_id] = job.priority_weight
        jobs_meta[job.wheel_id] = {
            "severity_coef": job.severity_coef,
            "evolution_rate": job.evolution_rate,
            "evolution_weight": job.evolution_weight,
            "confidence": job.confidence,
            "primary_type": job.primary_type,
            "severity": job.severity,
            "duration_min": job.duration_min,
        }
        plan_dict = row.to_dict(res)
        plan_dict.update(
            {
                "primary_type": job.primary_type,
                "severity": job.severity,
                "severity_coef": job.severity_coef,
                "evolution_rate": job.evolution_rate,
                "evolution_weight": job.evolution_weight,
                "priority_weight": job.priority_weight,
                "risk_score": risk,
                "objective_wait_contrib": round(job.priority_weight * row.wait_min, 6),
            }
        )
        plan_dicts.append(plan_dict)

    # 未排/排除轮对也记录权重元数据，便于输入表完整。
    for wid, job in jobs.items():
        weights.setdefault(wid, job.priority_weight)
        jobs_meta.setdefault(
            wid,
            {
                "severity_coef": job.severity_coef,
                "evolution_rate": job.evolution_rate,
                "evolution_weight": job.evolution_weight,
                "confidence": job.confidence,
                "primary_type": job.primary_type,
                "severity": job.severity,
                "duration_min": job.duration_min,
            },
        )

    # 7) 处置建议与优先复核。
    dispositions: list[dict[str, Any]] = []
    input_by_wheel = {r.wheel_id: r for r in input_rows}
    violation_detail_by_wheel: dict[str, str] = {}
    for violation in violations:
        if violation.wheel_id:
            violation_detail_by_wheel.setdefault(violation.wheel_id, violation.detail)
    for row_input in input_rows:
        wid = row_input.wheel_id
        if wid in rows_by_wheel and wid in solver_jobs:
            disp = decide_for_scheduled(solver_jobs[wid], rows_by_wheel[wid], res)
        else:
            if row_input.status == "quarantined":
                reasons = "；".join(row_input.anomaly_detail)
            elif wid in decode.unassigned:
                reasons = violation_detail_by_wheel.get(wid, "窗口容量不足，优化器未能排入")
            else:
                reasons = violation_detail_by_wheel.get(
                    wid, "候选工位/人员资源不可行或窗口容量不足"
                )
            disp = decide_for_excluded(
                wid, row_input.status, row_input.severity, reasons
            )
        dispositions.append(disp.to_dict())

    review_list = build_review_list(solver_jobs, rows, res)

    # 8) 抽取准确率（若有人工标注）。
    extraction_accuracy = None
    if dataset["ground_truth"] is not None:
        extraction_accuracy = evaluate_extraction(events, dataset["ground_truth"])

    # 9) 可选穷举核对（小规模）。
    exhaustive_info: Optional[dict[str, Any]] = None
    reached_optimum = False
    exhaustive_verified = False
    if verify_exhaustive and solver_jobs and len(solver_jobs) <= 7:
        ex = exhaustive_solve(solver_jobs, res, candidates_all)
        if ex.best is not None and ex.optimum_objective is not None:
            matches = abs(ex.optimum_objective - objective["total"]) <= 1e-6
            exhaustive_info = {
                "schedules_evaluated": ex.schedules_evaluated,
                "feasible_schedules": ex.feasible_schedules,
                "optimum_objective": round(ex.optimum_objective, 6),
                "heuristic_objective": objective["total"],
                "matches": bool(matches),
            }
            exhaustive_verified = True
            reached_optimum = bool(matches)
    elif verify_exhaustive:
        exhaustive_info = {
            "skipped": True,
            "reason": f"作业数 {len(solver_jobs)} > 7，穷举组合规模过大；请使用 data/small 核对",
        }

    solver_status = (
        "exhaustive_verified_optimum"
        if reached_optimum
        else ("heuristic_budget_exhausted" if solve_result.timed_out else "heuristic_completed")
    )

    created_at = _now()
    run_label = label or f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    result: dict[str, Any] = {
        "meta": {
            "label": run_label,
            "created_at": created_at,
            "data_dir": os.path.abspath(data_dir),
            "window_start_iso": res.window_start.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "window_end_iso": res.window_end.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "window_len_min": res.window_len,
            "budget_sec": budget_sec,
            "elapsed_sec": solve_result.elapsed_sec,
            "seed": seed,
            "solver_status": solver_status,
            "reached_optimum": reached_optimum,
            "exhaustive_verified": exhaustive_verified,
            "run_id": None,
            "solve_iterations": solve_result.iterations,
            "solve_descents": solve_result.descents,
            "timed_out": solve_result.timed_out,
            "output_dir": os.path.abspath(output_dir) if output_dir else None,
        },
        "config": {
            "switch_cost_same_type": res.switch_same,
            "switch_cost_diff_type": res.switch_diff,
            "severity_weights": {str(k): v for k, v in res.severity_weights.items()},
            "tendency_gain": res.tendency_gain,
            "default_evolution_rate_per_10k": res.default_rate,
            "review_top_n": res.review_top_n,
            "risk_speed_limit": res.risk_speed_limit,
            "long_wait_min": res.long_wait_min,
            "stations": [asdict(s) for s in res.stations.values()],
            "personnel": [
                {
                    "person_id": p.person_id,
                    "name": p.name,
                    "station_ids": list(p.station_ids),
                    "qualifies_types": list(p.qualifies),
                    "available_min": p.intervals,
                }
                for p in res.persons
            ],
        },
        "objective": objective,
        "plan": plan_dicts,
        "unassigned": decode.unassigned,
        "violations": [v.to_dict() for v in violations],
        "quarantine": [q.to_dict() for q in quarantine_rows],
        "wheel_inputs": [r.to_input_dict(res) for r in input_rows],
        "events": [e.to_dict() for e in events],
        "tendencies": {wid: asdict(t) for wid, t in tendencies.items()},
        "weights": weights,
        "jobs_meta": jobs_meta,
        "candidate_summary": {
            wid: list(cands.keys()) for wid, cands in candidates_all.items()
        },
        "candidate_rows": _build_candidate_rows(input_rows, jobs, candidates_all, res),
        "dispositions": dispositions,
        "review_list": review_list,
        "extraction_accuracy": extraction_accuracy,
        "exhaustive": exhaustive_info,
        "solve_stats": {
            "iterations": solve_result.iterations,
            "descents": solve_result.descents,
            "elapsed_sec": solve_result.elapsed_sec,
            "timed_out": solve_result.timed_out,
            "seed": seed,
        },
    }

    # 10) 持久化 SQLite。
    if db_path:
        own_conn = conn is None
        db_conn = conn or init_db(db_path)
        try:
            run_id = persist_run(db_conn, result)
            result["meta"]["run_id"] = run_id
            result["run_id"] = run_id
        finally:
            if own_conn:
                db_conn.close()

    # 11) 落盘报告文件。
    if write_files and output_dir:
        _write_outputs(result, output_dir)

    return result


def _build_candidate_rows(
    input_rows, jobs: dict[str, Any], candidates_all, res: ResourceModel
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row_input in input_rows:
        wid = row_input.wheel_id
        job = jobs.get(wid)
        if job is None:
            continue
        for station in res.stations.values():
            if not all(t in station.accepts for t in job.defect_types):
                continue
            for person in res.persons:
                if station.station_id not in person.station_ids:
                    continue
                qualified = all(t in person.qualifies for t in job.defect_types)
                for ws, we in person.intervals:
                    rows.append(
                        {
                            "wheel_id": wid,
                            "station_id": station.station_id,
                            "station_name": station.name,
                            "person_id": person.person_id,
                            "person_name": person.name,
                            "qualification_match": int(qualified),
                            "window_start_iso": iso_at(res.window_start, ws),
                            "window_end_iso": iso_at(res.window_start, we),
                            "interval_minutes": we - ws,
                            "duration_min": job.duration_min,
                            "window_fits_duration": int(qualified and we - ws >= job.duration_min),
                            "candidate_selected": int(person.person_id in candidates_all.get(wid, {}).get(station.station_id, [])),
                        }
                    )
    return rows


def _write_outputs(result: dict[str, Any], output_dir: str) -> None:
    os.makedirs(output_dir, exist_ok=True)
    write_csv(
        os.path.join(output_dir, "optimization_input.csv"),
        _enrich_input_rows(result),
    )
    write_csv(
        os.path.join(output_dir, "defect_events.csv"),
        result["events"],
        fieldnames=[
            "wheel_id", "record_id", "phase", "date", "defect_type",
            "type_label", "severity", "mileage_km", "snippet",
        ],
    )
    write_csv(
        os.path.join(output_dir, "quarantine.csv"),
        result["quarantine"],
        fieldnames=[
            "record_id", "wheel_id", "reason_code", "reason_detail",
            "raw_text", "extracted_json",
        ],
    )
    plan_fields = [
        "wheel_id", "station_id", "station_name", "person_id", "person_name",
        "order_index", "start_min", "end_min", "start_iso", "end_iso",
        "wait_min", "primary_type", "severity", "severity_coef",
        "evolution_rate", "evolution_weight", "priority_weight",
        "risk_score", "risk_check", "switch_edge_cost", "objective_wait_contrib",
    ]
    plan_csv_rows = []
    for plan in result["plan"]:
        item = dict(plan)
        item["risk_check"] = round(plan["wait_min"] * plan["priority_weight"], 4)
        plan_csv_rows.append(item)
    write_csv(os.path.join(output_dir, "plan.csv"), plan_csv_rows, fieldnames=plan_fields)
    write_csv(
        os.path.join(output_dir, "violations.csv"),
        result["violations"],
        fieldnames=[
            "violation_key", "category", "severity", "source", "wheel_id",
            "station_id", "person_id", "start_iso", "end_iso", "time_range",
            "detail", "suggestion",
        ],
    )
    write_csv(
        os.path.join(output_dir, "dispositions.csv"),
        result["dispositions"],
        fieldnames=["wheel_id", "action", "reason", "risk_score", "wait_min"],
    )
    write_csv(
        os.path.join(output_dir, "review_list.csv"),
        result["review_list"],
        fieldnames=[
            "rank", "wheel_id", "primary_type", "severity", "wait_min",
            "severity_coef", "evolution_rate", "evolution_weight",
            "priority_weight", "risk_score", "risk_check", "station_id",
            "start_iso", "priority_review",
        ],
    )
    write_csv(
        os.path.join(output_dir, "candidate_windows.csv"),
        result["candidate_rows"],
    )
    write_json(os.path.join(output_dir, "plan.json"), result)
    if result.get("extraction_accuracy"):
        write_json(
            os.path.join(output_dir, "extraction_report.json"),
            result["extraction_accuracy"],
        )
    with open(os.path.join(output_dir, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(render_markdown(result))


def _enrich_input_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    tendency = result["tendencies"]
    weights = result["weights"]
    candidates = result["candidate_summary"]
    planned = {p["wheel_id"]: p for p in result["plan"]}
    enriched: list[dict[str, Any]] = []
    for row in result["wheel_inputs"]:
        wid = row["wheel_id"]
        item = dict(row)
        ten = tendency.get(wid, {})
        item["evolution_rate_per_10k"] = ten.get("rate_per_10k", "")
        item["evolution_weight"] = ten.get("evolution_weight", "")
        item["confidence"] = ten.get("confidence", "")
        item["rate_source"] = ten.get("rate_source", "")
        item["priority_weight"] = weights.get(wid, "")
        item["candidate_stations"] = ";".join(candidates.get(wid, []))
        if wid in planned:
            item["schedule_status"] = "scheduled"
            item["plan_station"] = planned[wid]["station_id"]
            item["plan_start_iso"] = planned[wid]["start_iso"]
            item["plan_end_iso"] = planned[wid]["end_iso"]
            item["wait_min"] = planned[wid]["wait_min"]
            item["risk_score"] = planned[wid]["risk_score"]
        elif row["status"] == "quarantined":
            item["schedule_status"] = "quarantined"
            item["plan_station"] = ""
            item["plan_start_iso"] = ""
            item["plan_end_iso"] = ""
            item["wait_min"] = ""
            item["risk_score"] = ""
        else:
            item["schedule_status"] = "not_scheduled"
            item["plan_station"] = ""
            item["plan_start_iso"] = ""
            item["plan_end_iso"] = ""
            item["wait_min"] = ""
            item["risk_score"] = ""
        enriched.append(item)
    return enriched
