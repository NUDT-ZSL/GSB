"""薄弱技能点归因、覆盖缺口数值与优先补练顺序。"""

from __future__ import annotations

from collections import Counter
from typing import Any


ATTRIBUTION_FIELDS = [
    "student_id", "skill_id", "skill_name", "segment", "track",
    "attempts", "omission_records", "critical_omission_records",
    "critical_omission_rate", "step_omission_density", "weakness_score",
    "omission_step_freq", "priority_order_in_student",
    "legacy_hot_topk_ids", "legacy_hot_gap_count", "legacy_hot_gap_steps",
    "workbench_topk_ids", "workbench_gap_count", "workbench_gap_steps",
    "attribution_reason",
]


PRIORITY_QUEUE_FIELDS = [
    "global_rank", "student_id", "skill_id", "skill_name", "segment",
    "weakness_score", "critical_omission_records", "legacy_hot_gap_count",
    "priority_reason",
]


def _resource_cover_union(data: dict[str, Any], resource_ids: list[str], skill_id: str) -> set[str]:
    skill_step_ids = {step["step_id"] for step in
                      next(s for s in data["skills"] if s["skill_id"] == skill_id)["steps"]}
    union: set[str] = set()
    for rid in resource_ids:
        resource = data["resource_by_id"].get(rid)
        if resource is not None:
            union.update(step for step in resource["covers_steps"] if step in skill_step_ids)
    return union


def build_attribution(
    data: dict[str, Any],
    samples: list[dict[str, Any]],
    evidence_list: list[dict[str, Any]],
    sample_metrics: list[dict[str, Any]],
    config: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 (每位学员每个技能点的归因行, 全局优先补练队列)。"""
    evidence_by_sample = {item["sample"]["sample_id"]: item for item in evidence_list}
    metrics_by_sample = {row["sample_id"]: row for row in sample_metrics}
    skill_names = {skill["skill_id"]: skill["name"] for skill in data["skills"]}
    step_names: dict[str, str] = {}
    critical_by_skill: dict[str, set[str]] = {}
    step_order_by_skill: dict[str, list[str]] = {}
    for skill in data["skills"]:
        step_names.update({step["step_id"]: step["name"] for step in skill["steps"]})
        critical_by_skill[skill["skill_id"]] = {
            step["step_id"] for step in skill["steps"] if step.get("critical")}
        step_order_by_skill[skill["skill_id"]] = [step["step_id"] for step in skill["steps"]]

    # 全量（切分点前即全部，因为切分点=最后一次练习）练习记录的遗漏频次统计
    stats: dict[tuple[str, str], dict[str, Any]] = {}
    for practice in data["practices"]:
        key = (practice["student_id"], practice["skill_id"])
        stat = stats.setdefault(key, {
            "attempts": 0, "omission_records": 0, "critical_records": 0,
            "step_freq": Counter(), "omission_instances": 0,
        })
        stat["attempts"] += 1
        missing = practice["missing_steps"]
        if missing:
            stat["omission_records"] += 1
            stat["omission_instances"] += len(missing)
            stat["step_freq"].update(missing)
            if set(missing) & critical_by_skill.get(practice["skill_id"], set()):
                stat["critical_records"] += 1

    rows: list[dict[str, Any]] = []
    for sample in samples:
        student_id = sample["student_id"]
        skill_id = sample["skill_id"]
        skill_name = skill_names.get(skill_id, skill_id)
        evidence = evidence_by_sample[sample["sample_id"]]
        metrics = metrics_by_sample[sample["sample_id"]]
        workbench_top = evidence["constraint"]["top_k_ids"]
        legacy_top = [rid for rid in metrics["baseline_topk_ids"].split(";") if rid]

        if sample["track"] == "loo_skill":
            stat = stats[(student_id, skill_id)]
            attempts = stat["attempts"]
            n_steps = len(step_order_by_skill[skill_id])
            critical_rate = stat["critical_records"] / attempts if attempts else 0.0
            density = stat["omission_instances"] / (attempts * n_steps) if attempts * n_steps else 0.0
            weakness_score = round(0.65 * critical_rate + 0.35 * density, 4)

            omitted_union = set(stat["step_freq"].keys())
            our_covered = _resource_cover_union(data, workbench_top, skill_id)
            legacy_covered = _resource_cover_union(data, legacy_top, skill_id)
            order = step_order_by_skill[skill_id]
            workbench_gap = sorted(omitted_union - our_covered, key=lambda s: order.index(s))
            legacy_gap = sorted(omitted_union - legacy_covered, key=lambda s: order.index(s))

            freq_text = "；".join(
                f"{step_id}({step_names.get(step_id, step_id)})×{count}"
                for step_id, count in sorted(
                    stat["step_freq"].items(),
                    key=lambda kv: (-kv[1], order.index(kv[0]) if kv[0] in order else 1 << 30),
                )
            )
            critical_name = "、".join(
                step_names.get(sid, sid) for sid in critical_by_skill.get(skill_id, set()))
            reason = (
                f"学员 {student_id} 在「{skill_name}」共练习 {attempts} 次，"
                f"{stat['omission_records']} 次存在步骤遗漏，其中 {stat['critical_records']} 次"
                f"遗漏关键步骤（{critical_name or '无'}），关键步骤遗漏率 "
                f"{critical_rate:.1%}，步骤遗漏频次：{freq_text}。"
                f"薄弱得分 {weakness_score:.3f}（关键遗漏率权重0.65+遗漏密度权重0.35）。"
                f"旧热门推荐 Top{config.k} 对累计遗漏步骤的覆盖缺口为 "
                f"{len(legacy_gap)} 个步骤"
                f"（{', '.join(legacy_gap) if legacy_gap else '无'}）；"
                f"本工作台覆盖约束 Top{config.recommend_size} 缺口为 "
                f"{len(workbench_gap)} 个步骤"
                f"（{', '.join(workbench_gap) if workbench_gap else '无'}）。"
            )
            rows.append({
                "student_id": student_id,
                "skill_id": skill_id,
                "skill_name": skill_name,
                "segment": "active",
                "track": "loo_skill",
                "attempts": attempts,
                "omission_records": stat["omission_records"],
                "critical_omission_records": stat["critical_records"],
                "critical_omission_rate": round(critical_rate, 4),
                "step_omission_density": round(density, 4),
                "weakness_score": weakness_score,
                "omission_step_freq": freq_text,
                "priority_order_in_student": 0,
                "legacy_hot_topk_ids": ";".join(legacy_top),
                "legacy_hot_gap_count": len(legacy_gap),
                "legacy_hot_gap_steps": ";".join(legacy_gap),
                "workbench_topk_ids": ";".join(workbench_top),
                "workbench_gap_count": len(workbench_gap),
                "workbench_gap_steps": ";".join(workbench_gap),
                "attribution_reason": reason,
            })
        else:
            target = set(sample["target_steps"])
            our_covered = _resource_cover_union(data, workbench_top, skill_id)
            legacy_covered = _resource_cover_union(data, legacy_top, skill_id)
            order = step_order_by_skill[skill_id]
            workbench_gap = sorted(target - our_covered, key=lambda s: order.index(s))
            legacy_gap = sorted(target - legacy_covered, key=lambda s: order.index(s))
            reason = (
                f"学员 {student_id} 在切分点前无有效练习记录（冷启动），"
                f"按基地反复遗漏的关键步骤（扭矩复紧）所属技能点「{skill_name}」"
                f"纳入默认补练顺序；本工作台 Top{config.recommend_size} 对目标步骤缺口 "
                f"{len(workbench_gap)} 个，旧热门 Top{config.k} 缺口 {len(legacy_gap)} 个。"
            )
            rows.append({
                "student_id": student_id,
                "skill_id": skill_id,
                "skill_name": skill_name,
                "segment": "cold_start",
                "track": "cold_default",
                "attempts": 0,
                "omission_records": 0,
                "critical_omission_records": 0,
                "critical_omission_rate": 0.0,
                "step_omission_density": 0.0,
                "weakness_score": 0.0,
                "omission_step_freq": "无练习记录",
                "priority_order_in_student": 0,
                "legacy_hot_topk_ids": ";".join(legacy_top),
                "legacy_hot_gap_count": len(legacy_gap),
                "legacy_hot_gap_steps": ";".join(legacy_gap),
                "workbench_topk_ids": ";".join(workbench_top),
                "workbench_gap_count": len(workbench_gap),
                "workbench_gap_steps": ";".join(workbench_gap),
                "attribution_reason": reason,
            })

    # 学员内优先补练顺序：薄弱得分 → 关键遗漏次数 → 技能点ID
    by_student: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_student.setdefault(row["student_id"], []).append(row)
    for student_id, student_rows in by_student.items():
        student_rows.sort(key=lambda r: (-r["weakness_score"],
                                          -r["critical_omission_records"], r["skill_id"]))
        for order_index, row in enumerate(student_rows, start=1):
            row["priority_order_in_student"] = order_index

    # 全局教员调整计划队列：越薄弱、旧推荐缺口越大越优先
    queue = sorted(
        rows,
        key=lambda r: (-r["weakness_score"], -r["legacy_hot_gap_count"],
                       r["student_id"], r["skill_id"]),
    )
    priority_queue: list[dict[str, Any]] = []
    for global_rank, row in enumerate(queue, start=1):
        priority_queue.append({
            "global_rank": global_rank,
            "student_id": row["student_id"],
            "skill_id": row["skill_id"],
            "skill_name": row["skill_name"],
            "segment": row["segment"],
            "weakness_score": row["weakness_score"],
            "critical_omission_records": row["critical_omission_records"],
            "legacy_hot_gap_count": row["legacy_hot_gap_count"],
            "priority_reason": (
                f"{row['student_id']} / {row['skill_name']}：薄弱得分 "
                f"{row['weakness_score']:.3f}，关键遗漏 "
                f"{row['critical_omission_records']} 次，旧热门推荐缺口 "
                f"{row['legacy_hot_gap_count']} 步；学员内优先序 "
                f"#{row['priority_order_in_student']}"
            ),
        })
    return rows, priority_queue
