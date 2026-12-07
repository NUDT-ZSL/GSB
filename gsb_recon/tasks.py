"""观测任务裁决与承载余量账目（业务要求 5）。

每条观测任务 = 采样配置中一个合法的 终端:层级 任务。裁决依据：
- 原终端可观测状态（失联/断续时长、冲突）；
- 层级估计置信区间相对宽度与合成样本量；
- 该层级是否存在超出补传能力的不可恢复缺口。

裁决类别：
- retain  保留在原终端（状态可观测且估计充分、缺口可补传或无缺口）；
- migrate 迁移到拓扑邻居中同时满足 能力覆盖层级、无该层级不可恢复缺口、
          迁移后承载不超过 capacity_units / max_tasks 的最优可观测终端；
- defer  不存在可行候选时暂缓，并给出每个候选的逐项拒绝数值。

容量账目按任务确定性顺序做迁移记账：迁移即从原终端释放承载、向目标预留，
最终每终端占用可由逐任务累加复现，且任何终端不超能力上限。
"""
from __future__ import annotations

from typing import Any

from . import config as C
from .inputs import Dataset


def build_drivers(ds: Dataset, recon: dict[str, dict[str, Any]],
                  gap_result: dict[str, Any],
                  link_result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    gap_by_task: dict[str, list[dict[str, Any]]] = {}
    for g in gap_result["gap_records"]:
        gap_by_task.setdefault(g["task_id"], []).append(g)
    assessments = link_result["assessments"]
    drivers: dict[str, dict[str, Any]] = {}
    for task_id in ds.task_ids:
        rec = recon[task_id]
        tid, level = task_id.split(":", 1)
        gaps = gap_by_task.get(task_id, [])
        unrec = [g for g in gaps if g["unrecoverable_flag"]]
        ass = assessments.get(tid, {})
        ci_rel = float(rec["ci_rel_halfwidth"])
        k_total = int(rec["observed_total"])
        drivers[task_id] = {
            "task_id": task_id, "terminal_id": tid, "level": level,
            "load_units": int(rec["load_units"]),
            "estimate": rec["estimate"], "ci_low": rec["ci_low"], "ci_high": rec["ci_high"],
            "ci_rel_halfwidth": ci_rel, "observed_total": k_total,
            "exact_full_sampling": rec["exact_full_sampling"],
            "gap_records": gaps, "unrecoverable_records": unrec,
            "has_unrecoverable": bool(unrec),
            "unrecoverable_count": len(unrec),
            "ci_wide": ci_rel > C.CI_MAX_REL_WIDTH,
            "insufficient_samples": k_total < C.MIN_OBSERVED_SAMPLES,
            "home_overall_status": ass.get("overall_status", "unknown"),
            "home_overall_status_cn": ass.get("overall_status_cn", ""),
            "home_lost_minutes": ass.get("lost_minutes", 0),
            "home_intermittent_minutes": ass.get("intermittent_minutes", 0),
            "home_conflict_count": ass.get("conflict_count", 0),
            "home_last_state": ass.get("last_state", "unknown"),
        }
    return drivers


def _baseline_loads(ds: Dataset) -> tuple[dict[str, int], dict[str, int]]:
    units: dict[str, int] = {tid: 0 for tid in ds.terminals}
    tasks: dict[str, int] = {tid: 0 for tid in ds.terminals}
    seen: set[str] = set()
    for w in ds.config_windows:
        tid = w["terminal_id"]
        if w["task_id"] in seen:
            continue
        seen.add(w["task_id"])
        units[tid] += int(w["load_units"])
        tasks[tid] += 1
    return units, tasks


def adjudicate(ds: Dataset, drivers: dict[str, dict[str, Any]]) -> dict[str, Any]:
    baseline_units, baseline_tasks = _baseline_loads(ds)
    committed_units = dict(baseline_units)
    committed_tasks = dict(baseline_tasks)
    unrec_levels: dict[tuple[str, str], bool] = {
        (g["terminal_id"], g["level"]): g["unrecoverable_flag"]
        for g in [g for d in drivers.values() for g in d["gap_records"]]
    }

    action_ids = [tid for tid, d in drivers.items()
                  if d["has_unrecoverable"] or d["ci_wide"] or d["insufficient_samples"]]
    action_ids.sort()
    action_set = set(action_ids)

    decisions: dict[str, dict[str, Any]] = {}

    for task_id in action_ids:
        d = drivers[task_id]
        home, level, load = d["terminal_id"], d["level"], d["load_units"]
        reasons = []
        if d["has_unrecoverable"]:
            reasons.append("unrecoverable_gap")
        if d["ci_wide"]:
            reasons.append("ci_width_exceeded")
        if d["insufficient_samples"]:
            reasons.append("insufficient_samples")

        evaluations = []
        eligible = []
        for cand in ds.neighbors.get(home, []):
            term = ds.terminals[cand]
            eval_row: dict[str, Any] = {"candidate_terminal": cand,
                                        "candidate_name": term["terminal_name"],
                                        "level_supported": level in term["supported_levels"],
                                        "observable_ok": True,
                                        "capacity_ok": True,
                                        "used_units_before": committed_units[cand],
                                        "capacity_units": term["capacity_units"],
                                        "used_tasks_before": committed_tasks[cand],
                                        "max_tasks": term["max_tasks"],
                                        "margin_units_after": term["capacity_units"]
                                            - committed_units[cand] - load,
                                        "margin_tasks_after": term["max_tasks"]
                                            - committed_tasks[cand] - 1,
                                        "reject_reasons": []}
            if not eval_row["level_supported"]:
                eval_row["reject_reasons"].append("level_unsupported")
                eval_row["capacity_ok"] = False
            if unrec_levels.get((cand, level), False):
                eval_row["observable_ok"] = False
                eval_row["reject_reasons"].append("candidate_has_unrecoverable_gap")
            if committed_units[cand] + load > term["capacity_units"]:
                eval_row["capacity_ok"] = False
                eval_row["reject_reasons"].append("capacity_units_exceeded")
            if committed_tasks[cand] + 1 > term["max_tasks"]:
                eval_row["capacity_ok"] = False
                eval_row["reject_reasons"].append("max_tasks_exceeded")
            evaluations.append(eval_row)
            if (eval_row["level_supported"] and eval_row["observable_ok"]
                    and eval_row["capacity_ok"]):
                ass_status = None
                eligible.append((cand, eval_row))

        home_assess = d["home_overall_status_cn"]
        basis = {
            "home_observable_status": d["home_overall_status"],
            "home_observable_status_cn": home_assess,
            "home_lost_minutes": d["home_lost_minutes"],
            "home_intermittent_minutes": d["home_intermittent_minutes"],
            "home_conflict_count": d["home_conflict_count"],
            "ci_rel_halfwidth": d["ci_rel_halfwidth"],
            "ci_max_rel_width": C.CI_MAX_REL_WIDTH,
            "observed_samples": d["observed_total"],
            "min_samples": C.MIN_OBSERVED_SAMPLES,
            "unrecoverable_gaps": [{"gap_id": g["gap_id"], "interval": g["gap_start_ts"]
                                    + " ~ " + g["gap_end_ts"],
                                    "unrecoverable_point": g["unrecoverable_point"],
                                    "bounds": [g["unrecoverable_low"], g["unrecoverable_high"]]}
                                   for g in d["unrecoverable_records"]],
        }

        if eligible:
            def rank(item: tuple[str, dict[str, Any]]) -> tuple[Any, ...]:
                cand, ev = item
                cand_lost = _lost_minutes(ds, cand)
                healthy_bonus = 1 if cand_lost == 0 else 0
                return (healthy_bonus, ev["margin_units_after"], -committed_tasks[cand], cand)

            target, target_ev = max(eligible, key=rank)
            committed_units[home] -= load
            committed_tasks[home] -= 1
            committed_units[target] += load
            committed_tasks[target] += 1
            decision = C.DECISION_MIGRATE
            target_term = ds.terminals[target]
            reason_text = (f"原终端 {home} 存在驱动因素 {','.join(reasons)}；"
                           f"拓扑邻居 {target} 能力覆盖 {level}、无该层级不可恢复缺口，"
                           f"迁移后承载 {committed_units[target]}/"
                           f"{target_term['capacity_units']} 单位、"
                           f"{committed_tasks[target]}/{target_term['max_tasks']} 任务")
            decisions[task_id] = {
                "task_id": task_id, "terminal_id": home, "level": level,
                "load_units": load, "decision": decision,
                "decision_cn": C.DECISION_CN[decision], "target_terminal": target,
                "target_name": target_term["terminal_name"],
                "reason_codes": reasons + ["feasible_neighbor_selected"],
                "reason_text": reason_text, "basis": basis,
                "candidate_evaluations": evaluations,
                "target_state": {"overall_status": _overall(ds, target),
                                 "lost_minutes": _lost_minutes(ds, target),
                                 "intermittent_minutes": _interm_minutes(ds, target)},
                "target_capacity": {"capacity_units": target_term["capacity_units"],
                                    "used_units_after": committed_units[target],
                                    "margin_units_after": target_term["capacity_units"]
                                        - committed_units[target],
                                    "max_tasks": target_term["max_tasks"],
                                    "task_count_after": committed_tasks[target],
                                    "margin_tasks_after": target_term["max_tasks"]
                                        - committed_tasks[target]},
            }
        else:
            decision = C.DECISION_DEFER
            reject_summary = {}
            for ev in evaluations:
                for r in ev["reject_reasons"]:
                    reject_summary[r] = reject_summary.get(r, 0) + 1
            decisions[task_id] = {
                "task_id": task_id, "terminal_id": home, "level": level,
                "load_units": load, "decision": decision,
                "decision_cn": C.DECISION_CN[decision], "target_terminal": "",
                "target_name": "",
                "reason_codes": reasons + ["no_feasible_candidate"],
                "reason_text": (f"原终端 {home} 存在 {','.join(reasons)}；"
                                f"拓扑邻居均不满足约束，拒绝统计 {reject_summary}；"
                                f"暂缓执行并等待链路恢复或容量扩容"),
                "basis": basis,
                "candidate_evaluations": evaluations,
                "target_state": None, "target_capacity": None,
                "reject_summary": reject_summary,
            }

    for task_id, d in drivers.items():
        if task_id in action_set:
            continue
        home = d["terminal_id"]
        reasons = []
        if d["gap_records"]:
            reasons.append("gaps_backfilled_within_capacity")
        if d["ci_wide"]:
            reasons.append("ci_width_exceeded")
        if d["insufficient_samples"]:
            reasons.append("insufficient_samples")
        if not reasons:
            reasons.append("home_observable_and_estimate_adequate")
        decisions[task_id] = {
            "task_id": task_id, "terminal_id": home, "level": d["level"],
            "load_units": d["load_units"], "decision": C.DECISION_RETAIN,
            "decision_cn": C.DECISION_CN[C.DECISION_RETAIN], "target_terminal": "",
            "target_name": "", "reason_codes": reasons,
            "reason_text": f"原终端 {home} 可观测状态为 {d['home_overall_status_cn']}，"
                           f"置信区间相对半宽 {d['ci_rel_halfwidth']}（阈值 "
                           f"{C.CI_MAX_REL_WIDTH}），样本量 {d['observed_total']}，"
                           f"无不可恢复缺口，任务保留",
            "basis": {"home_observable_status": d["home_overall_status"],
                      "home_observable_status_cn": d["home_overall_status_cn"],
                      "home_lost_minutes": d["home_lost_minutes"],
                      "home_intermittent_minutes": d["home_intermittent_minutes"],
                      "home_conflict_count": d["home_conflict_count"],
                      "ci_rel_halfwidth": d["ci_rel_halfwidth"],
                      "ci_max_rel_width": C.CI_MAX_REL_WIDTH,
                      "observed_samples": d["observed_total"],
                      "min_samples": C.MIN_OBSERVED_SAMPLES,
                      "unrecoverable_gaps": []},
            "candidate_evaluations": [], "target_state": None,
            "target_capacity": None,
        }

    ledger = _build_capacity_ledger(ds, decisions, baseline_units, baseline_tasks,
                                    committed_units, committed_tasks)
    counts = {"retain": 0, "migrate": 0, "defer": 0}
    for dec in decisions.values():
        counts[dec["decision"]] += 1
    return {"decisions": decisions, "capacity_ledger": ledger, "decision_counts": counts}


def _lost_minutes(ds: Dataset, tid: str) -> int:
    return getattr(ds, "_link_lost", {}).get(tid, 0)


def _interm_minutes(ds: Dataset, tid: str) -> int:
    return getattr(ds, "_link_interm", {}).get(tid, 0)


def _overall(ds: Dataset, tid: str) -> str:
    return getattr(ds, "_link_overall", {}).get(tid, "unknown")


def attach_link_summary(ds: Dataset, link_result: dict[str, Any]) -> None:
    """把链路画像挂到 Dataset 上供裁决排序使用（避免层层传参）。"""
    ds._link_lost = {tid: a["lost_minutes"] for tid, a in link_result["assessments"].items()}
    ds._link_interm = {tid: a["intermittent_minutes"] for tid, a in link_result["assessments"].items()}
    ds._link_overall = {tid: a["overall_status"] for tid, a in link_result["assessments"].items()}


def _build_capacity_ledger(ds: Dataset, decisions: dict[str, dict[str, Any]],
                           baseline_units: dict[str, int], baseline_tasks: dict[str, int],
                           committed_units: dict[str, int],
                           committed_tasks: dict[str, int]) -> list[dict[str, Any]]:
    migrated_out_units: dict[str, int] = {tid: 0 for tid in ds.terminals}
    migrated_out_tasks: dict[str, int] = {tid: 0 for tid in ds.terminals}
    migrated_in_units: dict[str, int] = {tid: 0 for tid in ds.terminals}
    migrated_in_tasks: dict[str, int] = {tid: 0 for tid in ds.terminals}
    hosted: dict[str, list[str]] = {tid: [] for tid in ds.terminals}
    for task_id, dec in sorted(decisions.items()):
        home = dec["terminal_id"]
        if dec["decision"] == C.DECISION_MIGRATE:
            target = dec["target_terminal"]
            migrated_out_units[home] += dec["load_units"]
            migrated_out_tasks[home] += 1
            migrated_in_units[target] += dec["load_units"]
            migrated_in_tasks[target] += 1
            hosted[target].append(task_id + "->" + target)
            hosted[home].append(task_id + "(迁出)")
        elif dec["decision"] == C.DECISION_DEFER:
            hosted[home].append(task_id + "(暂缓)")
        else:
            hosted[home].append(task_id)
    rows = []
    for tid in sorted(ds.terminals):
        term = ds.terminals[tid]
        final_units = baseline_units[tid] - migrated_out_units[tid] + migrated_in_units[tid]
        final_tasks = baseline_tasks[tid] - migrated_out_tasks[tid] + migrated_in_tasks[tid]
        rows.append({
            "terminal_id": tid,
            "terminal_name": term["terminal_name"],
            "capacity_units": term["capacity_units"],
            "max_tasks": term["max_tasks"],
            "baseline_units": baseline_units[tid],
            "baseline_tasks": baseline_tasks[tid],
            "migrated_out_units": migrated_out_units[tid],
            "migrated_out_tasks": migrated_out_tasks[tid],
            "migrated_in_units": migrated_in_units[tid],
            "migrated_in_tasks": migrated_in_tasks[tid],
            "final_used_units": final_units,
            "final_task_count": final_tasks,
            "margin_units": term["capacity_units"] - final_units,
            "margin_tasks": term["max_tasks"] - final_tasks,
            "committed_units_check": committed_units[tid],
            "committed_tasks_check": committed_tasks[tid],
            "hosted_tasks": ";".join(hosted[tid]),
            "within_capacity": final_units <= term["capacity_units"]
            and final_tasks <= term["max_tasks"],
        })
    return rows
