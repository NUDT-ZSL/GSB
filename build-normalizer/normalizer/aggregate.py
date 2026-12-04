"""整形结果对比视图的数据准备：按工作负载聚合，支持增量重算。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .parser import NormalizedWorkload
from .units import RESOURCE_ORDER

STATE_VERSION = 1


def _canonical(payload: object) -> bytes:
    """规范化序列化：键排序、无空白差异，供指纹与状态文件使用。"""
    return json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def workload_fingerprint(workload: NormalizedWorkload) -> str:
    """以整形后的内部模型计算工作负载指纹，输入不变则指纹不变。"""
    payload = {
        "workload_id": workload.workload_id,
        "apiVersion": workload.api_version,
        "kind": workload.kind,
        "containers": [
            {
                "container_name": container.container_name,
                "requests": {
                    resource: {
                        "requested": container.fields[resource].requested,
                        "effective": container.fields[resource].effective,
                    }
                    for resource in RESOURCE_ORDER
                },
            }
            for container in workload.containers
        ],
    }
    return hashlib.sha256(_canonical(payload)).hexdigest()


def _aggregate_one(workload: NormalizedWorkload) -> dict:
    before_total = {resource: 0 for resource in RESOURCE_ORDER}
    after_total = {resource: 0 for resource in RESOURCE_ORDER}
    overage_items = 0
    for container in workload.containers:
        overage_items += container.overage_count
        for resource in RESOURCE_ORDER:
            field = container.fields[resource]
            before_total[resource] += field.requested
            after_total[resource] += field.effective

    total_change = {
        resource: after_total[resource] - before_total[resource]
        for resource in RESOURCE_ORDER
    }
    return {
        "workload_id": workload.workload_id,
        "apiVersion": workload.api_version,
        "before_total": before_total,
        "after_total": after_total,
        "total_change": total_change,
        "overage_item_count": overage_items,
    }


def build_aggregate_view(
    workloads: list[NormalizedWorkload], state_path: str | Path
) -> dict:
    """构建对比视图；指纹未变化的工作负载直接复用历史聚合值。"""
    state_file = Path(state_path)
    previous: dict = {"version": STATE_VERSION, "entries": {}}
    if state_file.exists():
        previous = json.loads(state_file.read_text(encoding="utf-8"))

    previous_entries: dict = previous.get("entries", {})
    entries: list[dict] = []
    new_entries: dict = {}
    recomputed: list[str] = []
    reused: list[str] = []
    added: list[str] = []
    removed = sorted(set(previous_entries) - {item.workload_id for item in workloads})

    for workload in workloads:
        fingerprint = workload_fingerprint(workload)
        old = previous_entries.get(workload.workload_id)
        if old is not None and old.get("fingerprint") == fingerprint:
            entry = old["aggregate"]
            reused.append(workload.workload_id)
        else:
            entry = _aggregate_one(workload)
            recomputed.append(workload.workload_id)
            if old is None:
                added.append(workload.workload_id)
        entries.append(entry)
        new_entries[workload.workload_id] = {
            "fingerprint": fingerprint,
            "aggregate": entry,
        }

    new_state = {"version": STATE_VERSION, "entries": new_entries}
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(
        json.dumps(new_state, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )

    summary = {
        "workload_count": len(entries),
        "total_overage_items": sum(entry["overage_item_count"] for entry in entries),
    }
    view = {
        "summary": summary,
        "workloads": entries,
    }
    ledger = {
        "summary": {
            "recomputed_count": len(recomputed),
            "reused_count": len(reused),
            "added_count": len(added),
            "removed_count": len(removed),
        },
        "recomputed_workloads": recomputed,
        "reused_workloads": reused,
        "added_workloads": added,
        "removed_workloads": removed,
    }
    return view, ledger
