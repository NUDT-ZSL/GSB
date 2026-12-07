"""学员-技能点-资源关联表构建与资源热度统计。

关联表粒度为 (student_id, skill_id, resource_id)，每行保留：
- sources：证据来源集合（catalog_annotation / exposure_log / practice_signal）
- catalog_freq / exposure_freq / practice_freq：三类原始证据频次
- frequency：证据频次合计
- catalog_strength、covers_steps、曝光首末时间等追溯字段
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from .timeutil import iso


SOURCE_ORDER = ["catalog_annotation", "exposure_log", "practice_signal"]


def resource_exposure_counts(
    exposures: list[dict[str, Any]],
    cut_ts: datetime | None = None,
) -> dict[str, int]:
    """统计资源曝光次数；cut_ts 给定时只计该时刻之前（含）的事件。"""
    counts: Counter[str] = Counter()
    for event in exposures:
        if cut_ts is not None and event["ts"] > cut_ts:
            continue
        counts[event["resource_id"]] += 1
    return dict(counts)


def build_association_table(data: dict[str, Any]) -> list[dict[str, Any]]:
    resources = data["resources"]
    practices = data["practices"]
    exposures = data["exposures"]
    skills = data["skills"]
    skill_order = {skill["skill_id"]: [s["step_id"] for s in skill["steps"]] for skill in skills}

    exp_agg: dict[tuple[str, str], dict[str, Any]] = {}
    for event in exposures:
        key = (event["student_id"], event["resource_id"])
        agg = exp_agg.get(key)
        if agg is None:
            agg = {"count": 0, "first": event["ts"], "last": event["ts"]}
            exp_agg[key] = agg
        agg["count"] += 1
        if event["ts"] < agg["first"]:
            agg["first"] = event["ts"]
        if event["ts"] > agg["last"]:
            agg["last"] = event["ts"]

    practice_skill_count: dict[tuple[str, str], int] = Counter()
    for practice in practices:
        practice_skill_count[(practice["student_id"], practice["skill_id"])] += 1

    triples: dict[tuple[str, str, str], dict[str, Any]] = {}

    def ensure(student_id: str, skill_id: str, resource_id: str) -> dict[str, Any]:
        key = (student_id, skill_id, resource_id)
        row = triples.get(key)
        if row is None:
            row = {
                "student_id": student_id,
                "skill_id": skill_id,
                "resource_id": resource_id,
                "_sources": set(),
                "catalog_freq": 0,
                "exposure_freq": 0,
                "practice_freq": 0,
                "catalog_strength": "",
                "covers_steps": "",
                "exposure_first_ts": "",
                "exposure_last_ts": "",
                "_first": None,
                "_last": None,
            }
            triples[key] = row
        return row

    # 路径一：曝光日志 × 资源技能标注 → 学员-技能-资源关联
    for (student_id, resource_id), agg in exp_agg.items():
        resource = data["resource_by_id"].get(resource_id)
        if resource is None:
            continue
        for skill_id, strength in resource["links"].items():
            row = ensure(student_id, skill_id, resource_id)
            row["_sources"].add("catalog_annotation")
            row["_sources"].add("exposure_log")
            row["catalog_freq"] = 1
            row["exposure_freq"] += agg["count"]
            row["catalog_strength"] = f"{float(strength):.2f}"
            row["_first"] = agg["first"] if row["_first"] is None else min(row["_first"], agg["first"])
            row["_last"] = agg["last"] if row["_last"] is None else max(row["_last"], agg["last"])

    # 路径二：练习记录（学员-技能）× 目录中标注该技能的资源 → 候选关联
    for (student_id, skill_id), attempts in practice_skill_count.items():
        for resource in resources:
            strength = resource["links"].get(skill_id)
            if strength is None:
                continue
            row = ensure(student_id, skill_id, resource["resource_id"])
            row["_sources"].add("catalog_annotation")
            row["_sources"].add("practice_signal")
            row["catalog_freq"] = max(row["catalog_freq"], 1)
            row["practice_freq"] = attempts
            row["catalog_strength"] = f"{float(strength):.2f}"
            owned = set(skill_order.get(skill_id, []))
            covers = [step for step in resource["covers_steps"] if step in owned]
            covers.sort(key=lambda step: skill_order[skill_id].index(step))
            row["covers_steps"] = ";".join(covers)

    # 曝光路径也补齐覆盖步骤与时间字段
    for row in triples.values():
        if row["exposure_freq"] and not row["covers_steps"]:
            resource = data["resource_by_id"].get(row["resource_id"])
            if resource is not None:
                owned = set(skill_order.get(row["skill_id"], []))
                covers = [step for step in resource["covers_steps"] if step in owned]
                covers.sort(key=lambda step: skill_order[row["skill_id"]].index(step))
                row["covers_steps"] = ";".join(covers)
        if row["_first"] is not None:
            row["exposure_first_ts"] = iso(row["_first"])
        if row["_last"] is not None:
            row["exposure_last_ts"] = iso(row["_last"])

    table: list[dict[str, Any]] = []
    for key in sorted(triples):
        row = triples[key]
        sources = [name for name in SOURCE_ORDER if name in row["_sources"]]
        table.append({
            "student_id": row["student_id"],
            "skill_id": row["skill_id"],
            "resource_id": row["resource_id"],
            "sources": ";".join(sources),
            "catalog_freq": row["catalog_freq"],
            "exposure_freq": row["exposure_freq"],
            "practice_freq": row["practice_freq"],
            "frequency": row["catalog_freq"] + row["exposure_freq"] + row["practice_freq"],
            "catalog_strength": row["catalog_strength"],
            "covers_steps": row["covers_steps"],
            "exposure_first_ts": row["exposure_first_ts"],
            "exposure_last_ts": row["exposure_last_ts"],
        })
    return table
