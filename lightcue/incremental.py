"""修订后的依赖闭包筛选与局部重解析，以及局部/全量一致性比对。

依赖图节点：``cue:<id>``、``fixture:<id>``、``gobo:<index>``、``material:<index>``。
边来自 cue 的原始引用、gobo -> material 声明，以及“同一灯具被多 cue 引用”的
隐式共占关系（通过 cue-fixture 边的双向遍历自然覆盖）。

闭包内 cue 全部重新解析；闭包触及的灯具上的冲突用闭包内（已含全部共占 cue）
占用描述重算；闭包外的行、清单与姿态样本沿用上一快照结果，最后与全量重解析
逐 cue 对照并定位首个差异 cue。
"""
from __future__ import annotations

import json
import os
import shutil
from collections import deque
from typing import Any, Dict, List, Optional, Set, Tuple

from .analyzer import (
    DEFAULT_SAMPLE_STEP_CS,
    apply_conflict_counts,
    build_cue_row,
    compute_stats,
    sample_poses_for_rows,
    sample_schedule_from_docs,
)
from .conflicts import detect_conflicts, sort_conflicts
from .registry import Registry
from .util import canonical_json, load_json


# ---------------------------------------------------------------------------
# 修订应用
# ---------------------------------------------------------------------------

def apply_revision_bundle(data_dir: str, revised_dir: str,
                         revision_doc: Dict[str, Any]) -> str:
    """把 revision.json 的修订应用到 data_dir 的副本，写入 revised_dir。"""
    if os.path.exists(revised_dir):
        shutil.rmtree(revised_dir)
    os.makedirs(revised_dir, exist_ok=True)
    for name in ("cues.json", "fixtures.json", "assets.json"):
        src = os.path.join(data_dir, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(revised_dir, name))

    for op in revision_doc.get("revisions", []):
        kind = op.get("op")
        target = op.get("target_file")
        path = os.path.join(revised_dir, target)
        doc = load_json(path)
        if kind == "cue_update":
            cue = _find_by(doc["cues"], "cue_id", op["cue_id"])
            if cue is None:
                raise KeyError(f"修订目标 cue 不存在: {op['cue_id']}")
            cue.update(op.get("set", {}))
        elif kind in ("asset_upsert", "asset_update", "asset_retire"):
            entries = doc["assets"]
            if kind == "asset_upsert":
                entry = op["entry"]
                replaced = False
                for idx, existing in enumerate(entries):
                    if (existing.get("type") == entry.get("type")
                            and str(existing.get("index")) == str(entry.get("index"))
                            and str(existing.get("version")) == str(entry.get("version"))):
                        entries[idx] = entry
                        replaced = True
                        break
                if not replaced:
                    entries.append(entry)
            else:
                matches = [e for e in entries
                           if str(e.get("index")) == str(op["index"])
                           and (not op.get("type") or e.get("type") == op["type"])]
                for entry in matches:
                    if kind == "asset_update":
                        entry.update(op.get("set", {}))
                    else:
                        entry["status"] = op.get("status", "retired")
        elif kind == "fixture_update":
            fixture = _find_by(doc["fixtures"], "fixture_id", op["fixture_id"])
            if fixture is None:
                raise KeyError(f"修订目标灯具不存在: {op['fixture_id']}")
            fixture.update(op.get("set", {}))
        else:
            raise ValueError(f"未知修订操作: {kind}")
        _dump_json(path, doc)
    return revised_dir


def _find_by(items: List[Dict[str, Any]], key: str, value: Any) -> Optional[Dict[str, Any]]:
    for item in items:
        if str(item.get(key)) == str(value):
            return item
    return None


def _dump_json(path: str, payload: Dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


# ---------------------------------------------------------------------------
# 依赖图与闭包
# ---------------------------------------------------------------------------

def build_dependency_graph(cues_doc: Dict[str, Any], fixtures_doc: Dict[str, Any],
                           assets_doc: Dict[str, Any]) -> Dict[str, Set[str]]:
    adjacency: Dict[str, Set[str]] = {}

    def link(a: str, b: str) -> None:
        adjacency.setdefault(a, set()).add(b)
        adjacency.setdefault(b, set()).add(a)

    for cue in cues_doc.get("cues", []):
        cnode = f"cue:{cue['cue_id']}"
        for ref in cue.get("fixture_refs", []) or []:
            link(cnode, f"fixture:{ref}")
        if cue.get("gobo_ref") is not None:
            link(cnode, f"gobo:{cue['gobo_ref']}")

    for asset in assets_doc.get("assets", []):
        if asset.get("type") == "gobo" and asset.get("material_ref") is not None:
            link(f"gobo:{asset['index']}", f"material:{asset['material_ref']}")

    for fixture in fixtures_doc.get("fixtures", []):
        adjacency.setdefault(f"fixture:{fixture['fixture_id']}", set())
    return adjacency


def revision_seed_nodes(revision_doc: Dict[str, Any]) -> List[str]:
    seeds: List[str] = []
    for op in revision_doc.get("revisions", []):
        kind = op.get("op")
        if kind == "cue_update":
            seeds.append(f"cue:{op['cue_id']}")
        elif kind in ("asset_upsert", "asset_update", "asset_retire"):
            entry = op.get("entry") or {}
            asset_type = op.get("type") or entry.get("type")
            index = op.get("index") or entry.get("index")
            prefix = "gobo" if asset_type == "gobo" else "material"
            seeds.append(f"{prefix}:{index}")
        elif kind == "fixture_update":
            seeds.append(f"fixture:{op['fixture_id']}")
    return seeds


def compute_closure(cues_doc: Dict[str, Any], fixtures_doc: Dict[str, Any],
                   assets_doc: Dict[str, Any],
                   revision_doc: Dict[str, Any]) -> Dict[str, Any]:
    """计算修订条目的影响闭包。

    依赖方向为 依赖方 -> 被依赖方（cue -> fixture/gobo，gobo -> material）。
    修订某节点时，受影响的是“反向依赖它”的节点（如修订材质 -> 引用该材质的
    图案片 -> 引用这些图案片的 cue）。此外，为保证灯具级冲突成对重算正确，
    再按“同一灯具被多 cue 引用”做共占扩展，把受影响 cue 所用灯具上的
    全部 cue 纳入闭包。
    """
    cues = cues_doc.get("cues", [])
    reverse: Dict[str, Set[str]] = {}

    def rev_link(depended_on: str, dependent: str) -> None:
        reverse.setdefault(depended_on, set()).add(dependent)

    cue_fixture_refs: Dict[str, List[str]] = {}
    fixture_to_cues: Dict[str, Set[str]] = {}
    for cue in cues:
        cnode = f"cue:{cue['cue_id']}"
        refs = [str(ref) for ref in cue.get("fixture_refs", []) or []]
        cue_fixture_refs[cue["cue_id"]] = refs
        for ref in refs:
            rev_link(f"fixture:{ref}", cnode)
            fixture_to_cues.setdefault(ref, set()).add(cue["cue_id"])
        if cue.get("gobo_ref") is not None:
            rev_link(f"gobo:{cue['gobo_ref']}", cnode)

    for asset in assets_doc.get("assets", []):
        if asset.get("type") == "gobo" and asset.get("material_ref") is not None:
            rev_link(f"material:{asset['material_ref']}", f"gobo:{asset['index']}")

    seeds = revision_seed_nodes(revision_doc)
    seen: Set[str] = set()
    queue: deque[str] = deque()
    for seed in seeds:
        seen.add(seed)
        queue.append(seed)
    while queue:
        node = queue.popleft()
        for dependent in reverse.get(node, ()):
            if dependent not in seen:
                seen.add(dependent)
                queue.append(dependent)

    closure_cues: Set[str] = {
        n.split(":", 1)[1] for n in seen if n.startswith("cue:")
    }
    # 共占扩展：受影响 cue 所占用灯具上的全部 cue 都需参与冲突重算
    changed = True
    while changed:
        changed = False
        for cid in list(closure_cues):
            for ref in cue_fixture_refs.get(cid, []):
                for other in fixture_to_cues.get(ref, set()):
                    if other not in closure_cues:
                        closure_cues.add(other)
                        changed = True

    fixture_ids: Set[str] = set()
    for cid in closure_cues:
        fixture_ids.update(cue_fixture_refs.get(cid, []))
    asset_nodes = sorted(n for n in seen if n.startswith(("gobo:", "material:")))
    all_nodes = seen | {f"cue:{cid}" for cid in closure_cues} \
        | {f"fixture:{fid}" for fid in fixture_ids}
    return {
        "seed_nodes": seeds,
        "nodes": sorted(all_nodes),
        "cue_ids": sorted(closure_cues),
        "fixture_ids": sorted(fixture_ids),
        "asset_nodes": asset_nodes,
        "closure_rule": "reverse dependency closure of revised entries plus "
                        "shared-fixture co-occupancy expansion",
    }


# ---------------------------------------------------------------------------
# 局部重解析并合并到修订前快照
# ---------------------------------------------------------------------------

def reparse_closure(baseline: Dict[str, Any], revised_docs: Dict[str, Dict[str, Any]],
                    closure: Dict[str, Any],
                    sample_step_cs: int = DEFAULT_SAMPLE_STEP_CS) -> Dict[str, Any]:
    """只重解析闭包 cue，返回合并后的完整结果（结构与全量结果一致）。"""
    cues_doc = revised_docs["cues"]
    fixtures_doc = revised_docs["fixtures"]
    assets_doc = revised_docs["assets"]
    registry = Registry(fixtures_doc, assets_doc)
    default_bpm = float(cues_doc.get("default_bpm", 120.0))
    cues_by_id = {c["cue_id"]: c for c in cues_doc.get("cues", [])}
    order_by_id = {c["cue_id"]: i for i, c in enumerate(cues_doc.get("cues", []))}

    closure_cue_set = set(closure["cue_ids"])
    touched_fixture_set = {
        fid for fid in closure["fixture_ids"] if fid in registry.fixtures_by_id
    }

    new_rows: Dict[str, Dict[str, Any]] = {}
    new_occupancies: List[Dict[str, Any]] = []
    new_missing: List[Dict[str, Any]] = []
    new_ambiguous: List[Dict[str, Any]] = []
    new_param: List[Dict[str, Any]] = []
    for cue_id in closure["cue_ids"]:
        cue = cues_by_id.get(cue_id)
        if cue is None:
            continue
        built = build_cue_row(cue, order_by_id[cue_id], registry, default_bpm)
        new_rows[cue_id] = built["row"]
        new_occupancies.append(built["occupancy"])
        new_missing.extend(built["missing_refs"])
        new_ambiguous.extend(built["ambiguous_refs"])
        new_param.extend(built["param_issues"])

    merged = json.loads(canonical_json(baseline))  # 深拷贝（结果全为 JSON 类型）

    merged_timetable: List[Dict[str, Any]] = []
    for old_row in merged["timetable"]:
        cid = old_row["cue_id"]
        merged_timetable.append(new_rows.get(cid, old_row))
    # 闭包中若出现基线没有的新 cue（一般不会），按顺序追加
    existing_ids = {r["cue_id"] for r in merged_timetable}
    for cid, row in new_rows.items():
        if cid not in existing_ids:
            merged_timetable.append(row)
    merged["timetable"] = merged_timetable

    def keep_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [r for r in records if r.get("cue_id") not in closure_cue_set]

    merged["missing_refs"] = keep_records(merged.get("missing_refs", [])) + new_missing
    merged["ambiguous_refs"] = keep_records(merged.get("ambiguous_refs", [])) + new_ambiguous
    merged["param_issues"] = keep_records(merged.get("param_issues", [])) + new_param

    # 冲突：剔除涉及闭包 cue 或触及灯具的旧记录，用闭包占用描述重算
    kept_conflicts = [
        c for c in merged.get("conflicts", [])
        if not (set(c["cue_ids"]) & closure_cue_set)
        and c.get("fixture_id") not in touched_fixture_set
    ]
    recomputed = detect_conflicts(new_occupancies, registry.fixtures_by_id)
    merged["conflicts"] = sort_conflicts(kept_conflicts + recomputed)
    apply_conflict_counts(merged["timetable"], merged["conflicts"])

    # 姿态样本：替换闭包 cue 的样本，采样网格用修订后全部 cue 时间重算
    new_schedule = sample_schedule_from_docs(cues_doc, sample_step_cs)
    merged["sample_times"] = new_schedule
    cue_subset = [new_rows[cid] for cid in new_rows]
    new_pose = sample_poses_for_rows(cue_subset, new_schedule, registry, cues_by_id)
    kept_poses = [
        s for s in merged.get("pose_samples", []) if s["cue_id"] not in closure_cue_set
    ]
    # 修订可能移动闭包 cue 的起点，使旧网格中的某些采样时刻失效；
    # 闭包外 cue 的姿态输入未变，但其保留样本必须落在新采样时刻表上。
    schedule_set = set(new_schedule)
    kept_poses = [s for s in kept_poses if s["sample_cs"] in schedule_set]
    merged["pose_samples"] = sorted(
        kept_poses + new_pose,
        key=lambda s: (s["sample_cs"], s["cue_id"], s["fixture_id"]),
    )

    merged["sample_step_cs"] = int(sample_step_cs)
    merged["stats"] = compute_stats(
        merged["timetable"], merged["missing_refs"], merged["ambiguous_refs"],
        merged["param_issues"], merged["conflicts"], merged["pose_samples"],
        sample_step_cs,
    )
    merged["incremental"] = {
        "closure_cue_ids": closure["cue_ids"],
        "closure_fixture_ids": closure["fixture_ids"],
        "reparsed_cue_count": len(new_rows),
        "mode": "closure-only merge into pre-revision snapshot",
    }
    return merged


# ---------------------------------------------------------------------------
# 结果比对
# ---------------------------------------------------------------------------

def _row_key(row: Dict[str, Any]) -> str:
    return canonical_json(row)


def compare_results(local: Dict[str, Any], full: Dict[str, Any]) -> Dict[str, Any]:
    """逐 cue 比对时刻表行，并比对清单/冲突/姿态集合；定位首个差异 cue。"""
    local_rows = {r["cue_id"]: r for r in local["timetable"]}
    cue_diffs: List[Dict[str, Any]] = []
    first_diff_cue: Optional[str] = None
    for row in full["timetable"]:  # 按节目单文件顺序
        cid = row["cue_id"]
        local_row = local_rows.get(cid)
        if local_row is None:
            cue_diffs.append({"cue_id": cid, "changed_keys": ["<missing-in-local>"]})
            if first_diff_cue is None:
                first_diff_cue = cid
            continue
        if _row_key(local_row) != _row_key(row):
            changed = sorted(
                key for key in set(local_row) | set(row)
                if canonical_json(local_row.get(key)) != canonical_json(row.get(key))
            )
            cue_diffs.append({"cue_id": cid, "changed_keys": changed})
            if first_diff_cue is None:
                first_diff_cue = cid

    def list_signature(result: Dict[str, Any], key: str) -> List[str]:
        return sorted(canonical_json(item) for item in result.get(key, []))

    checks = {
        "missing_refs_equal": list_signature(local, "missing_refs") == list_signature(full, "missing_refs"),
        "ambiguous_refs_equal": list_signature(local, "ambiguous_refs") == list_signature(full, "ambiguous_refs"),
        "param_issues_equal": list_signature(local, "param_issues") == list_signature(full, "param_issues"),
        "conflicts_equal": list_signature(local, "conflicts") == list_signature(full, "conflicts"),
        "pose_samples_equal": list_signature(local, "pose_samples") == list_signature(full, "pose_samples"),
        "cue_row_count_equal": len(local["timetable"]) == len(full["timetable"]),
        "stats_equal": local.get("stats") == full.get("stats"),
    }
    consistent = first_diff_cue is None and all(checks.values())
    return {
        "consistent": consistent,
        "first_diff_cue_id": first_diff_cue,
        "cue_diff_count": len(cue_diffs),
        "cue_diffs": cue_diffs[:20],
        "list_checks": checks,
        "local_stats": local.get("stats"),
        "full_stats": full.get("stats"),
    }


def changed_cues_between(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    """修订前快照 vs 修订后局部结果：输出发生变化的 cue 与冲突签名差异。"""
    before_rows = {r["cue_id"]: r for r in before["timetable"]}
    after_rows = {r["cue_id"]: r for r in after["timetable"]}
    changed_cues: List[str] = []
    for cid in sorted(set(before_rows) | set(after_rows)):
        if canonical_json(before_rows.get(cid)) != canonical_json(after_rows.get(cid)):
            changed_cues.append(cid)

    def conflict_sig(result: Dict[str, Any]) -> Set[str]:
        return {
            f"{c['conflict_type']}|{c['fixture_id']}|{','.join(c['cue_ids'])}|"
            f"{canonical_json({k: v for k, v in c.items() if k in ('at_cs','interval_cs','required_min_cs','overlap_cs','window_a','window_b')})}"
            for c in result.get("conflicts", [])
        }

    before_conf = conflict_sig(before)
    after_conf = conflict_sig(after)
    return {
        "changed_cue_ids": changed_cues,
        "conflicts_removed": sorted(before_conf - after_conf),
        "conflicts_added": sorted(after_conf - before_conf),
    }
