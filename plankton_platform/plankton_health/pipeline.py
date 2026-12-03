"""端到端流水线：生成样本 -> 窗口统计 -> 滞回分级 -> 预算 -> 调度 -> 验收 -> 落盘。"""

from __future__ import annotations

import json
import os

from . import config
from .acceptance import run_all_acceptance
from .classifier import classify_all
from .dispatcher import dispatch, dispatchable_node_set
from .generator import effective_params, generate_and_save, load_samples
from .ledger import build_ledger
from .persistence import load_snapshot, save_snapshot
from .reference import compare_with_implementation
from .windowing import build_all_windows


def _write_json(path: str, payload) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def probe_count_map(probes) -> dict[str, dict[int, int]]:
    counts: dict[str, dict[int, int]] = {}
    for record in probes:
        node_bucket = counts.setdefault(record.node_id, {})
        node_bucket[record.tick] = node_bucket.get(record.tick, 0) + (
            1 if record.probed else 0)
    return counts


def scheduled_count_map(nodes) -> dict[str, dict[int, int]]:
    """每个节点按生效周期本应在哪些时刻探测（不受探测预算截断）。"""
    counts: dict[str, dict[int, int]] = {}
    for node in nodes:
        bucket: dict[int, int] = {}
        for tick in range(1, config.T_TOTAL + 1):
            period, _budget = effective_params(node, tick)
            changed = bool(node.param_changes) and tick >= node.param_changes[0].effective_tick
            planned = True if changed else tick % period == 0
            if planned:
                bucket[tick] = 1
        counts[node.node_id] = bucket
    return counts


def run(base_dir: str) -> dict:
    data_dir = os.path.join(base_dir, "outputs", "data")
    snapshot_dir = os.path.join(base_dir, "outputs", "snapshots")
    report_dir = os.path.join(base_dir, "outputs", "reports")
    for directory in (data_dir, snapshot_dir, report_dir):
        os.makedirs(directory, exist_ok=True)

    # 1. 固定种子生成并落盘，再从磁盘重新装载（验证持久化样本可复现读取）
    manifest = generate_and_save(data_dir)
    nodes, probes, tasks, cases, truth, _loaded_manifest = load_samples(data_dir)
    probe_counts = probe_count_map(probes)
    scheduled_counts = scheduled_count_map(nodes)

    # 2. 滑动窗口与参数变更分段统计
    windows_by_node = build_all_windows(nodes, probes)
    _write_json(os.path.join(report_dir, "windows.json"),
                {node_id: [window.to_dict() for window in windows]
                 for node_id, windows in windows_by_node.items()})

    # 3/4. 不对称滞回分级 + 探测预算强制摘除
    classifications = classify_all(nodes, windows_by_node, probe_counts, scheduled_counts)
    _write_json(os.path.join(report_dir, "classifications.json"),
                {node_id: [item.to_dict() for item in series]
                 for node_id, series in classifications.items()})

    budget_report = {
        node.node_id: {
            "probe_budget": node.probe_budget,
            "consumed": node.probe_budget
                        - classifications[node.node_id][-1].budget_balance,
            "final_balance": classifications[node.node_id][-1].budget_balance,
            "forced_removed": any(item.forced_by_budget
                                  for item in classifications[node.node_id]),
            "forced_remove_tick": next(
                (item.tick for item in classifications[node.node_id]
                 if item.forced_by_budget and item.previous_state != config.REMOVED),
                None),
        }
        for node in nodes
    }
    _write_json(os.path.join(report_dir, "budget.json"), budget_report)

    # 6. 切换轨迹账目
    ledger = build_ledger(classifications)
    _write_json(os.path.join(report_dir, "ledger.json"),
                [entry.to_dict() for entry in ledger])

    # 5. 任务派发与拦截清单
    dispatch_entries = dispatch(nodes, tasks, classifications)
    dispatch_summary = dispatchable_node_set(classifications)
    _write_json(os.path.join(report_dir, "dispatch.json"),
                {"final_set": dispatch_summary,
                 "per_task": [entry.to_dict() for entry in dispatch_entries]})

    # 7. 独立参考实现逐时刻比对
    reference_report = compare_with_implementation(
        nodes, windows_by_node, classifications, probe_counts, scheduled_counts)

    # 8. 版本化快照（在若干逻辑时刻整体替换写入，最后写 T_TOTAL）
    for checkpoint in (10, 20, 30, config.T_TOTAL):
        cut_classifications = {
            node_id: [item for item in series if item.tick <= checkpoint]
            for node_id, series in classifications.items()
        }
        cut_ledger = [entry for entry in ledger if entry.tick <= checkpoint]
        save_snapshot(snapshot_dir, checkpoint, cut_classifications,
                      cut_ledger, dispatch_summary)
    reloaded = load_snapshot(snapshot_dir)

    # 验收
    acceptance_report = run_all_acceptance(
        nodes, classifications, truth, reference_report, cases,
        ledger, dispatch_summary, snapshot_dir)
    acceptance_report["snapshot_reload_version"] = reloaded[
        config.SNAPSHOT_VERSION_KEY]
    _write_json(os.path.join(report_dir, "acceptance.json"), acceptance_report)
    _write_json(os.path.join(report_dir, "manifest_echo.json"), manifest)
    return acceptance_report
