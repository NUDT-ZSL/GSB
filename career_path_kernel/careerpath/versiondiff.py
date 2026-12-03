"""版本对比：快照整体替换后的推荐差异与边变化因果归因。

识别原则：版本变化以两条完整快照（``version_snapshots.payload_json`` 或两个样本
目录）整体为单位进行集合对比；先得到依赖边/需求边的原子变化，再分别对两版执行
同一学员、同一职位、同一阈值的分析，得到推荐技能增/退/顺序变动。

归因方法（可复核）：对每条原子边变化做“单变量反事实回放”——只把该变化施加到
旧快照上重算路径，观察它单独能否产生观测到的推荐变动；结合结构性判定
（需求边增删、阻塞转化、前置闭包变化）给出每处推荐变化对应的边变化。
"""

from __future__ import annotations

import json
from dataclasses import replace

from .engine import analyze_snapshot
from .model import SnapshotData, Student


def _dep_map(data: SnapshotData) -> dict[str, object]:
    return {e.id: e for e in data.dep_edges}


def _demand_key_map(data: SnapshotData) -> dict[tuple[str, str], object]:
    return {(e.job, e.skill): e for e in data.demand_edges}


def _req_key_map(data: SnapshotData) -> dict[tuple[str, str], object]:
    return {(r.job, r.skill): r for r in data.requirements}


def _change_references_skill(change: dict, skill_id: str) -> bool:
    blob = json.dumps(change, ensure_ascii=False, default=str)
    return skill_id in blob


def diff_edge_changes(old: SnapshotData, new: SnapshotData) -> tuple[list[dict], list[dict]]:
    """返回 (结构性边变化, 仅备注等元数据变化)。"""
    changes: list[dict] = []
    metadata_changes: list[dict] = []

    old_dep = _dep_map(old)
    new_dep = _dep_map(new)
    for eid in sorted(set(new_dep) - set(old_dep)):
        e = new_dep[eid]
        changes.append({
            "change_id": f"EC-{len(changes) + 1:02d}",
            "kind": "dependency_edge_added",
            "edge_type": "dependency",
            "edge_id": e.id,
            "summary": f"新增依赖边 {e.id}：{e.prerequisite} → {e.successor}（来源 {e.source}）",
            "after": e.__dict__,
        })
    for eid in sorted(set(old_dep) - set(new_dep)):
        e = old_dep[eid]
        changes.append({
            "change_id": f"EC-{len(changes) + 1:02d}",
            "kind": "dependency_edge_removed",
            "edge_type": "dependency",
            "edge_id": e.id,
            "summary": f"移除依赖边 {e.id}：{e.prerequisite} → {e.successor}（来源 {e.source}）",
            "before": e.__dict__,
        })
    for eid in sorted(set(old_dep) & set(new_dep)):
        before, after = old_dep[eid], new_dep[eid]
        fields = {}
        for field_name in ("prerequisite", "successor", "source", "locked"):
            bv, av = getattr(before, field_name), getattr(after, field_name)
            if bv != av:
                fields[field_name] = {"before": bv, "after": av}
        note_changed = before.note != after.note
        if fields:
            changes.append({
                "change_id": f"EC-{len(changes) + 1:02d}",
                "kind": "dependency_edge_changed",
                "edge_type": "dependency",
                "edge_id": eid,
                "summary": f"依赖边 {eid} 字段变化：{', '.join(fields)}",
                "changed_fields": fields,
                "before": before.__dict__,
                "after": after.__dict__,
            })
        elif note_changed:
            metadata_changes.append({
                "change_id": f"MD-{len(metadata_changes) + 1:02d}",
                "kind": "dependency_edge_note_changed",
                "edge_type": "dependency",
                "edge_id": eid,
                "summary": f"依赖边 {eid} 的说明文本变化（不影响图计算）",
                "before": {"note": before.note},
                "after": {"note": after.note},
            })

    old_dem = _demand_key_map(old)
    new_dem = _demand_key_map(new)
    old_req = _req_key_map(old)
    new_req = _req_key_map(new)
    for key in sorted(set(new_dem) - set(old_dem)):
        e = new_dem[key]
        req = new_req.get(key)
        changes.append({
            "change_id": f"EC-{len(changes) + 1:02d}",
            "kind": "demand_edge_added",
            "edge_type": "demand",
            "edge_id": e.id,
            "job": e.job,
            "skill": e.skill,
            "summary": f"新增需求边 {e.id}：职位 {e.job} 要求技能 {e.skill}，原始计数 {e.raw_count}",
            "after": e.__dict__,
            "requirement_after": req.__dict__ if req else None,
        })
    for key in sorted(set(old_dem) - set(new_dem)):
        e = old_dem[key]
        req = old_req.get(key)
        changes.append({
            "change_id": f"EC-{len(changes) + 1:02d}",
            "kind": "demand_edge_removed",
            "edge_type": "demand",
            "edge_id": e.id,
            "job": e.job,
            "skill": e.skill,
            "summary": f"移除需求边 {e.id}：职位 {e.job} 不再要求技能 {e.skill}"
                       f"（原原始计数 {e.raw_count}）",
            "before": e.__dict__,
            "requirement_before": req.__dict__ if req else None,
        })
    for key in sorted(set(old_dem) & set(new_dem)):
        before, after = old_dem[key], new_dem[key]
        if before.raw_count != after.raw_count or before.source != after.source or before.id != after.id:
            changes.append({
                "change_id": f"EC-{len(changes) + 1:02d}",
                "kind": "demand_edge_changed",
                "edge_type": "demand",
                "edge_id": after.id,
                "job": key[0],
                "skill": key[1],
                "summary": f"需求边 {after.id}（{key[0]}/{key[1]}）原始计数 "
                          f"{before.raw_count} → {after.raw_count}",
                "changed_fields": {
                    "raw_count": {"before": before.raw_count, "after": after.raw_count},
                } if before.raw_count != after.raw_count else {},
                "before": before.__dict__,
                "after": after.__dict__,
            })
    return changes, metadata_changes


def _mutate_with_change(old: SnapshotData, new: SnapshotData, change: dict) -> SnapshotData:
    """把单条原子变化施加到旧快照的副本上（反事实回放用）。"""
    kind = change["kind"]
    data = replace(old)
    data.dep_edges = list(old.dep_edges)
    data.demand_edges = list(old.demand_edges)
    data.requirements = list(old.requirements)
    data.skills = list(old.skills)

    def ensure_skill(skill_id: str) -> None:
        if skill_id not in {s.id for s in data.skills}:
            skill = next((s for s in new.skills if s.id == skill_id), None)
            if skill is not None:
                data.skills.append(skill)

    if kind == "dependency_edge_added":
        edge = next(e for e in new.dep_edges if e.id == change["edge_id"])
        data.dep_edges.append(edge)
        ensure_skill(edge.prerequisite)
        ensure_skill(edge.successor)
    elif kind == "dependency_edge_removed":
        data.dep_edges = [e for e in data.dep_edges if e.id != change["edge_id"]]
    elif kind == "dependency_edge_changed":
        edge = next(e for e in new.dep_edges if e.id == change["edge_id"])
        data.dep_edges = [edge if e.id == change["edge_id"] else e for e in data.dep_edges]
    elif kind == "demand_edge_added":
        edge = next(e for e in new.demand_edges if e.id == change["edge_id"])
        data.demand_edges.append(edge)
        req = next((r for r in new.requirements
                    if r.job == edge.job and r.skill == edge.skill), None)
        if req is not None:
            data.requirements.append(req)
        ensure_skill(edge.skill)
    elif kind == "demand_edge_removed":
        edge = next(e for e in old.demand_edges if e.id == change["edge_id"])
        data.demand_edges = [e for e in data.demand_edges if e.id != change["edge_id"]]
        data.requirements = [r for r in data.requirements
                              if not (r.job == edge.job and r.skill == edge.skill)]
    elif kind == "demand_edge_changed":
        new_edge = next(e for e in new.demand_edges if e.id == change["edge_id"])
        data.demand_edges = [new_edge if e.id == change["edge_id"] else e
                             for e in data.demand_edges]
    return data


def _path_index(result) -> tuple[list[str], dict[str, int]]:
    seq = list(result.plan.sequence)
    return seq, {item.skill_id: item.position for item in result.plan.items}


def _compact_path(result) -> list[dict]:
    return [
        {
            "position": item.position,
            "skill_id": item.skill_id,
            "skill_name": item.skill_name,
            "confidence_score": round(item.confidence.score, 4),
            "needs_manual_review": item.confidence.needs_review,
            "is_target_job_gap": item.is_target_gap,
        }
        for item in result.plan.items
    ]


def compare_versions(old_data: SnapshotData, new_data: SnapshotData, student: Student,
                     job_id: str, threshold: float | None = None) -> dict:
    old_result = analyze_snapshot(old_data, student, job_id, threshold)
    new_result = analyze_snapshot(new_data, student, job_id, threshold)
    old_seq, old_pos = _path_index(old_result)
    new_seq, new_pos = _path_index(new_result)
    old_set, new_set = set(old_seq), set(new_seq)

    edge_changes, metadata_changes = diff_edge_changes(old_data, new_data)

    added = [s for s in new_seq if s not in old_set]
    removed = [s for s in old_seq if s not in new_set]
    order_changed = [
        {"skill_id": s, "skill_name": new_data.skill_name(s),
         "old_position": old_pos[s], "new_position": new_pos[s],
         "position_delta": new_pos[s] - old_pos[s]}
        for s in old_seq if s in new_pos and old_pos[s] != new_pos[s]
    ]

    # 反事实单变量回放
    replays: list[dict] = []
    cf_effect_by_change: dict[str, dict] = {}
    for change in edge_changes:
        mutated = _mutate_with_change(old_data, new_data, change)
        try:
            cf_result = analyze_snapshot(mutated, student, job_id, threshold)
            cf_seq, cf_pos = _path_index(cf_result)
            effect = {
                "added": [s for s in cf_seq if s not in old_set],
                "removed": [s for s in old_seq if s not in set(cf_seq)],
                "order_changed": [
                    {"skill_id": s, "old_position": old_pos[s], "new_position": cf_pos[s]}
                    for s in old_seq if s in cf_pos and old_pos[s] != cf_pos[s]
                ],
            }
        except Exception as exc:  # 反事实回放不应阻断主对比
            effect = {"error": f"{type(exc).__name__}: {exc}"}
        cf_effect_by_change[change["change_id"]] = effect
        replays.append({
            "change_id": change["change_id"],
            "kind": change["kind"],
            "summary": change["summary"],
            "counterfactual_effect": effect,
        })

    new_blocked = {b.skill_id: b for b in new_result.plan.blocked_gaps}
    new_required = set(new_data.required_skills(job_id))

    old_gap_ids = {g.skill_id for g in old_result.gap_report.gaps}
    new_gap_ids = {g.skill_id for g in new_result.gap_report.gaps}

    def structural_cause_removed(skill_id: str) -> dict:
        if skill_id in new_blocked:
            b = new_blocked[skill_id]
            return {
                "cause_type": "gap_became_blocked",
                "description": f"{skill_id} 在新版本中变为阻塞缺口：{b.reason}",
            }
        if skill_id in old_gap_ids and skill_id not in new_gap_ids:
            dem = next((e for e in old_data.demand_edges
                         if e.job == job_id and e.skill == skill_id), None)
            return {
                "cause_type": "demand_edge_removed",
                "description": f"{skill_id} 旧版是目标职位缺口，但其需求边"
                               f"（{dem.id if dem else '(按 job/skill)'}）与要求清单条目"
                               f"在新版本被整体移除，不再是目标职位缺口。",
            }
        return {
            "cause_type": "prerequisite_chain_changed",
            "description": f"{skill_id} 旧版并非目标职位直接缺口，而是作为某缺口的前置进入路径；"
                           f"新版本依赖边变化使前置闭包收缩，它不再被任何可路径化缺口需要。",
        }

    def causal_changes_for(skill_id: str, movement: str, old_p: int | None,
                           new_p: int | None) -> list[dict]:
        refs = []
        for change in edge_changes:
            effect = cf_effect_by_change.get(change["change_id"], {})
            hit = False
            if movement == "added" and skill_id in effect.get("added", []):
                hit = True
            elif movement == "removed" and skill_id in effect.get("removed", []):
                hit = True
            elif movement == "order" and any(
                o["skill_id"] == skill_id for o in effect.get("order_changed", [])
            ):
                hit = True
            if hit:
                refs.append({"change_id": change["change_id"], "summary": change["summary"],
                             "kind": change["kind"]})
        return refs

    added_entries = []
    for s in added:
        item = new_result.plan.item_by_skill(s)
        referencing = [c for c in edge_changes if _change_references_skill(c, s)]
        cf_hits = causal_changes_for(s, "added", None, new_pos[s])
        cause_refs = []
        for ref in cf_hits + [{"change_id": c["change_id"], "summary": c["summary"], "kind": c["kind"]}
                              for c in referencing]:
            if ref["change_id"] not in {r["change_id"] for r in cause_refs}:
                cause_refs.append(ref)
        added_entries.append({
            "skill_id": s,
            "skill_name": new_data.skill_name(s),
            "new_position": new_pos[s],
            "confidence_score": round(item.confidence.score, 4) if item else None,
            "needs_manual_review": item.confidence.needs_review if item else None,
            "structural_cause": (
                f"新版本快照中 {s} 进入推荐路径（位置 {new_pos[s]}）；"
                + "；".join(c["summary"] for c in referencing)
            ),
            "causal_edge_changes": cause_refs,
        })

    removed_entries = []
    for s in removed:
        cause = structural_cause_removed(s)
        removed_entries.append({
            "skill_id": s,
            "skill_name": old_data.skill_name(s),
            "old_position": old_pos[s],
            "structural_cause": cause["description"],
            "cause_type": cause["cause_type"],
            "causal_edge_changes": causal_changes_for(s, "removed", old_pos[s], None),
        })

    order_entries = []
    for oc in order_changed:
        s = oc["skill_id"]
        order_entries.append({
            **oc,
            "causal_edge_changes": causal_changes_for(
                s, "order", oc["old_position"], oc["new_position"]),
        })

    return {
        "ok": True,
        "comparison": {
            "student_id": student.student_id,
            "job_id": job_id,
            "job_name": new_data.job_name(job_id),
            "confidence_threshold": old_result.threshold,
            "old_snapshot": {
                "snapshot_id": old_data.config.snapshot_id,
                "version_label": old_data.config.version_label,
            },
            "new_snapshot": {
                "snapshot_id": new_data.config.snapshot_id,
                "version_label": new_data.config.version_label,
            },
            "edge_changes": edge_changes,
            "metadata_changes": metadata_changes,
            "recommendation_diff": {
                "old_sequence": old_seq,
                "new_sequence": new_seq,
                "added_recommendations": added_entries,
                "removed_recommendations": removed_entries,
                "order_changes": order_entries,
            },
            "counterfactual_replays": replays,
            "old_path_summary": _compact_path(old_result),
            "new_path_summary": _compact_path(new_result),
            "old_blocked_gaps": [b.to_dict() for b in old_result.plan.blocked_gaps],
            "new_blocked_gaps": [b.to_dict() for b in new_result.plan.blocked_gaps],
        },
    }
