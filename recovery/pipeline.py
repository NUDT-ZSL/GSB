"""恢复流水线编排（业务要求 1-7）。

解析 -> 故障推导 -> 依赖图 -> 容量模拟 -> 裁决 -> 时间线 -> SQLite 持久化。
支持中断续作：从最近已完成步骤继续，续作前核对节点状态版本与快照。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .adjudicate import adjudicate
from .dag import build_and_sort
from .failures import analyze_events, classify
from .parser import normalized_bytes, parse_storage_view
from .simulate import simulate
from .store import Store
from .timeline import schedule


def _load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def run(sample_dir, db_path, resume=False, stop_after=None):
    """执行恢复复算流水线，返回报告字典。"""
    sample = Path(sample_dir)
    view, issues = parse_storage_view(sample / "shards.json", sample / "nodes.json")
    events = _load_json(sample / "events.json")["events"]
    manual = _load_json(sample / "manual.json")
    config = _load_json(sample / "thresholds.json")

    report = {
        "sample": sample.name,
        "inconsistencies": issues,
        "storage_view_sha256": hashlib.sha256(normalized_bytes(view)).hexdigest(),
    }

    ev_results, online = analyze_events(view, events)
    report["events"] = ev_results
    report["final_classification"] = classify(view, online)

    store = Store(db_path)
    if not resume:
        store.reset()

    resume_info = {}
    if resume:
        # 续作前重新读取节点状态并核对与保存快照的版本变化
        saved_version = store.get_meta("nodes_version")
        if saved_version is not None and int(saved_version) != int(view["version"]):
            resume_info["version_warning"] = (
                f"节点状态版本变化: 快照 {saved_version} -> 当前 {view['version']}"
            )
        saved_ids = store.get_meta("node_ids")
        current_ids = sorted(n["node_id"] for n in view["nodes"])
        if saved_ids is not None and json.loads(saved_ids) != current_ids:
            store.close()
            raise RuntimeError("节点集合与保存快照不一致，拒绝续作")

    order, dag_errors = build_and_sort(manual["steps"])
    report["dag_errors"] = dag_errors
    if dag_errors:
        # 存在环或非法依赖：拒绝进入容量模拟
        report["refused"] = True
        store.set_meta("status", "refused")
        store.close()
        return report
    report["topo_order"] = order

    steps_by_id = {s["step_id"]: s for s in manual["steps"]}
    shards_by_id = {s["shard_id"]: s for s in view["shards"]}

    rows, _ = simulate(order, steps_by_id, view["nodes"],
                       int(config["safety_watermark_percent"]))
    report["estimate_table"] = rows
    decisions = adjudicate(rows, steps_by_id, shards_by_id, config)
    report["adjudications"] = decisions
    timeline, adjustments, rejected = schedule(
        order, steps_by_id, shards_by_id, config, decisions, view["nodes"]
    )
    report["timeline"] = timeline
    report["adjustments"] = adjustments
    report["rejected_steps"] = rejected

    notes = []
    if report["final_classification"]["unrecoverable"]:
        notes.append("存在不可恢复分片，需等待节点恢复或人工介入")
    if rejected:
        notes.append("节点容量不足，部分恢复步骤被拒绝，算法适用边界受限")
    report["applicability"] = notes

    store.set_meta("nodes_version", view["version"])
    store.set_meta("node_ids", json.dumps(sorted(n["node_id"] for n in view["nodes"])))
    store.set_meta("topo_order", json.dumps(order))

    completed = store.completed_steps() if resume else set()
    if resume:
        # 快照一致性核对：重放已完成步骤的写入并与保存快照比对
        occupancy = {n["node_id"]: int(n["used_bytes"]) for n in view["nodes"]}
        for entry in timeline:
            if entry["step_id"] in completed:
                occupancy[entry["target_node"]] = entry["used_after"]
        snapshot = store.load_node_snapshot()
        resume_info["snapshot_consistent"] = all(
            snapshot.get(nid, occupancy[nid]) == occupancy[nid] for nid in occupancy
        )
        resume_info["skipped_completed"] = len(completed)
    if resume_info:
        report["resume_info"] = resume_info

    gap_by_step = {r["step_id"]: r["gap_bytes"] for r in rows}
    dec_by_step = {d["step_id"]: d for d in decisions}
    executed = 0
    for entry in timeline:
        sid = entry["step_id"]
        if sid in completed:
            continue  # 已写入副本的步骤不得重复执行
        store.mark_done(entry, gap_by_step[sid], dec_by_step.get(sid))
        executed += 1
        if stop_after is not None and executed >= stop_after:
            report["interrupted"] = True
            store.set_meta("status", "interrupted")
            store.close()
            return report
    store.set_meta("status", "done")
    store.close()
    return report
