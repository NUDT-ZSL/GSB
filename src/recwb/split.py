"""时间切分、事件屏蔽台账与按技能点留一评价样本构造。"""

from __future__ import annotations

from typing import Any

from .timeutil import iso


def build_student_splits(data: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """以每位学员最后一次有效练习时刻为切分点；无练习的冷启动学员用窗口末端。"""
    practices = data["practices"]
    exposures = data["exposures"]
    window_end = data["window_end"]

    student_ids = sorted(
        {p["student_id"] for p in practices} | {e["student_id"] for e in exposures}
    )
    splits: dict[str, dict[str, Any]] = {}
    for student_id in student_ids:
        student_practices = [p for p in practices if p["student_id"] == student_id]
        if student_practices:
            cut_ts = max(p["ts"] for p in student_practices)
            basis = "last_practice"
            has_practice = True
        else:
            cut_ts = window_end
            basis = "no_practice_window_end"
            has_practice = False
        splits[student_id] = {
            "student_id": student_id,
            "has_practice": has_practice,
            "split_ts": iso(cut_ts),
            "_cut_ts": cut_ts,
            "split_basis": basis,
            "practice_count": len(student_practices),
            "masked_practice_count": 0,
            "masked_exposure_count": 0,
            "masked_total": 0,
            "masked_event_ids": "",
        }

    masked_events: list[dict[str, Any]] = []
    for practice in practices:
        info = splits[practice["student_id"]]
        if practice["ts"] > info["_cut_ts"]:
            masked_events.append({
                "event_kind": "practice",
                "event_id": practice["record_id"],
                "student_id": practice["student_id"],
                "skill_id": practice["skill_id"],
                "timestamp": practice["timestamp"],
                "split_ts": info["split_ts"],
            })
    for event in exposures:
        info = splits[event["student_id"]]
        if event["ts"] > info["_cut_ts"]:
            masked_events.append({
                "event_kind": "exposure",
                "event_id": event["event_id"],
                "student_id": event["student_id"],
                "skill_id": "",
                "timestamp": event["timestamp"],
                "split_ts": info["split_ts"],
            })

    masked_events.sort(key=lambda m: (m["student_id"], m["timestamp"], m["event_id"]))
    for info in splits.values():
        ids = [m["event_id"] for m in masked_events if m["student_id"] == info["student_id"]]
        info["masked_practice_count"] = sum(
            1 for m in masked_events
            if m["student_id"] == info["student_id"] and m["event_kind"] == "practice")
        info["masked_exposure_count"] = sum(
            1 for m in masked_events
            if m["student_id"] == info["student_id"] and m["event_kind"] == "exposure")
        info["masked_total"] = len(ids)
        info["masked_event_ids"] = ";".join(ids)
    return splits, masked_events


def _sort_steps(step_ids: list[str], skill: dict[str, Any]) -> list[str]:
    order = {step["step_id"]: index for index, step in enumerate(skill["steps"])}
    return sorted(set(step_ids), key=lambda sid: order.get(sid, 1 << 30))


def build_evaluation_samples(
    data: dict[str, Any],
    splits: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """构造评价样本。

    活跃学员：对每个存在遗漏记录的技能点做按技能点留一——取该技能最近一次
    含遗漏的练习作为留出查询（其遗漏步骤即评价目标），特征计算剔除该记录；
    所有特征事件均不晚于该学员切分点。
    冷启动学员（切分点前无练习）：按基地关键步骤（扭矩复紧）所在技能点生成
    默认补练样本，熟练度取中性先验。
    """
    practices = data["practices"]
    exposures = data["exposures"]
    skills_by_id = {skill["skill_id"]: skill for skill in data["skills"]}
    samples: list[dict[str, Any]] = []

    for student_id in sorted(splits):
        info = splits[student_id]
        cut_ts = info["_cut_ts"]
        student_practices = [p for p in practices if p["student_id"] == student_id]
        exposure_pre = [e for e in exposures
                        if e["student_id"] == student_id and e["ts"] <= cut_ts]

        if info["has_practice"]:
            by_skill: dict[str, list[dict[str, Any]]] = {}
            for practice in student_practices:
                by_skill.setdefault(practice["skill_id"], []).append(practice)
            for skill_id in sorted(by_skill):
                records = sorted(by_skill[skill_id], key=lambda p: (p["ts"], p["record_id"]))
                omission_records = [p for p in records if p["missing_steps"]]
                if not omission_records:
                    continue
                holdout = omission_records[-1]
                skill = skills_by_id[skill_id]
                target_steps = _sort_steps(holdout["missing_steps"], skill)
                skill_attempts = len(records)
                samples.append({
                    "sample_id": f"SMP-{student_id}-{skill_id}",
                    "student_id": student_id,
                    "skill_id": skill_id,
                    "track": "loo_skill",
                    "segment": "active",
                    "split_ts": info["split_ts"],
                    "split_basis": info["split_basis"],
                    "holdout_record_id": holdout["record_id"],
                    "holdout_timestamp": holdout["timestamp"],
                    "target_steps": target_steps,
                    "target_steps_text": ";".join(target_steps),
                    "skill_attempts": skill_attempts,
                    "train_practice_count_on_skill": max(0, skill_attempts - 1),
                    "exposure_pre_count": len(exposure_pre),
                    "masked_practice_count": info["masked_practice_count"],
                    "masked_exposure_count": info["masked_exposure_count"],
                    "masked_total": info["masked_total"],
                    "loo_skill_cold": skill_attempts == 1,
                })
        else:
            for skill in data["skills"]:
                critical_steps = [step["step_id"] for step in skill["steps"] if step.get("critical")]
                if not critical_steps:
                    continue
                skill_id = skill["skill_id"]
                samples.append({
                    "sample_id": f"SMP-{student_id}-{skill_id}",
                    "student_id": student_id,
                    "skill_id": skill_id,
                    "track": "cold_default",
                    "segment": "cold_start",
                    "split_ts": info["split_ts"],
                    "split_basis": info["split_basis"],
                    "holdout_record_id": "",
                    "holdout_timestamp": "",
                    "target_steps": list(critical_steps),
                    "target_steps_text": ";".join(critical_steps),
                    "skill_attempts": 0,
                    "train_practice_count_on_skill": 0,
                    "exposure_pre_count": len(exposure_pre),
                    "masked_practice_count": info["masked_practice_count"],
                    "masked_exposure_count": info["masked_exposure_count"],
                    "masked_total": info["masked_total"],
                    "loo_skill_cold": True,
                })

    samples.sort(key=lambda s: (s["student_id"], s["skill_id"]))
    return samples
