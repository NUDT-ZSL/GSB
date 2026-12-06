"""古籍批次页级覆盖、归属、调度核验与故障迁移裁决。

本模块只做纯计算，不访问 SQLite，也不解析命令行。所有输入均由
:mod:`archive_audit.cli` 或测试先通过 :func:`load_json` 读取，再经
``normalize_*`` 函数转换成稳定的字典结构。
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


OWNER_SINGLE_FULL = "SINGLE_CLUSTER_FULL"
OWNER_CROSS_ASSEMBLY = "CROSS_CLUSTER_ASSEMBLY"
OWNER_NO_COPY = "NO_AVAILABLE_COPY"

VERDICT_CONTINUE = "CONTINUE"
VERDICT_REDISPATCH = "REDISPATCH"
VERDICT_PAUSE = "PAUSE"

ACTION_ROLLBACK = "ROLLBACK_COMPLETE_COPY"
ACTION_MIGRATE = "MIGRATE_HEALTHY_CLUSTER"
ACTION_WAIT_RECOVERY = "WAIT_FOR_RECOVERY"


def load_json(path: str | Path) -> Any:
    """读取 UTF-8 JSON 文件。"""
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(value: Any, path: str | Path | None = None, indent: int = 2) -> str:
    """序列化 JSON；给定路径时同时写入文件。"""
    text = json.dumps(value, ensure_ascii=False, indent=indent, sort_keys=False)
    if path is not None:
        Path(path).write_text(text + "\n", encoding="utf-8")
    return text


def normalize_page(value: Any) -> int | str:
    """把 JSON 页号规范为整数；无法数字化时保留字符串。"""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return value
    text = str(value).strip()
    if re.fullmatch(r"[+-]?\d+", text):
        return int(text)
    return text


def page_sort_key(page: int | str) -> tuple[int, int | str]:
    """整数页号按数值排序，字符串页号排在后面并按字典序排序。"""
    if isinstance(page, int):
        return (0, page)
    return (1, str(page))


def sorted_pages(pages: Iterable[Any]) -> list[int | str]:
    return sorted((normalize_page(page) for page in pages), key=page_sort_key)


def parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _extract_list(raw: Any, keys: tuple[str, ...]) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        for key in keys:
            value = raw.get(key)
            if isinstance(value, list):
                return value
    return []


def _page_list(value: Any) -> list[int | str]:
    if value is None:
        return []
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        if isinstance(value, str):
            parts = [part for part in re.split(r"[,\s]+", value.strip()) if part]
            return [normalize_page(part) for part in parts]
        return [normalize_page(value)]
    if isinstance(value, list):
        return [normalize_page(item) for item in value if item not in (None, "")]
    return []


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, dict):
        value = value.get("pages", value.get("count", value.get("value", default)))
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_batches(raw: Any) -> list[dict[str, Any]]:
    """规范化扫描批次清单。

    支持顶层数组、``{"batches": [...]}`` 以及单个批次对象。批次可使用
    ``declared_page_count``（默认页号为 1..N）或显式 ``page_numbers``。
    """
    items = _extract_list(raw, ("batches", "batch_list", "items", "records", "data"))
    if not items and isinstance(raw, dict) and (raw.get("batch_id") or raw.get("id")):
        items = [raw]

    batches: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        batch_id = item.get("batch_id") or item.get("id")
        if batch_id is None:
            continue
        explicit_raw = item.get(
            "expected_pages", item.get("page_numbers", item.get("pages"))
        )
        explicit_pages = _page_list(explicit_raw) if explicit_raw is not None else []
        declared_raw = item.get(
            "declared_page_count",
            item.get("page_count", item.get("pages_count", item.get("declared_pages"))),
        )
        if declared_raw is None and explicit_pages:
            declared_raw = len(explicit_pages)
        declared_count = _as_int(declared_raw, 0)
        expected_pages = explicit_pages if explicit_pages else list(range(1, declared_count + 1))
        batches.append(
            {
                "batch_id": str(batch_id),
                "title": str(item.get("title") or item.get("name") or ""),
                "declared_page_count": declared_count,
                "expected_pages": expected_pages,
                "change_event_id": str(
                    item.get("change_event_id")
                    or item.get("trigger_event_id")
                    or item.get("change_id")
                    or ""
                )
                or None,
                "source_index": index,
            }
        )
    return sorted(batches, key=lambda batch: str(batch["batch_id"]))


def normalize_replicas(raw: Any) -> list[dict[str, Any]]:
    """规范化集群节点副本分布，兼容扁平记录和集群/节点嵌套结构。"""
    records: list[dict[str, Any]] = []

    def add_record(record: Any, context: dict[str, Any] | None = None) -> None:
        if not isinstance(record, dict):
            return
        context = context or {}
        batch_id = record.get("batch_id") or record.get("batch") or context.get("batch_id")
        cluster_id = record.get("cluster_id") or record.get("cluster") or context.get("cluster_id")
        node_id = record.get("node_id") or record.get("node") or context.get("node_id")
        pages_raw = record.get(
            "pages", record.get("page_numbers", record.get("page_list", record.get("page_ids")))
        )
        pages = _page_list(pages_raw)
        if batch_id is None or cluster_id is None or not pages:
            return
        trigger = (
            record.get("change_event_id")
            or record.get("copy_change_id")
            or record.get("change_id")
            or record.get("change_trigger_id")
        )
        if isinstance(trigger, dict):
            trigger = trigger.get("event_id") or trigger.get("id")
        records.append(
            {
                "replica_id": str(
                    record.get("replica_id")
                    or record.get("copy_id")
                    or f"{batch_id}:{cluster_id}:{node_id or 'unknown'}:{len(records)}"
                ),
                "batch_id": str(batch_id),
                "cluster_id": str(cluster_id),
                "node_id": str(node_id or "UNKNOWN-NODE"),
                "pages": pages,
                "change_event_id": str(trigger) if trigger else None,
                "updated_at": record.get("updated_at") or record.get("changed_at"),
            }
        )

    top_items = _extract_list(
        raw, ("replicas", "distributions", "records", "copies", "replica_distributions")
    )
    for record in top_items:
        add_record(record)
        if isinstance(record, dict):
            for node in record.get("nodes") or []:
                add_record(node, {"batch_id": record.get("batch_id"), "cluster_id": record.get("cluster_id")})

    if isinstance(raw, dict):
        for cluster in raw.get("clusters") or []:
            if not isinstance(cluster, dict):
                continue
            cluster_id = cluster.get("cluster_id") or cluster.get("id")
            for node in cluster.get("nodes") or []:
                if not isinstance(node, dict):
                    continue
                node_context = {"cluster_id": cluster_id, "node_id": node.get("node_id") or node.get("id")}
                for replica in (
                    node.get("replicas")
                    or node.get("copies")
                    or node.get("batch_copies")
                    or node.get("batches")
                    or []
                ):
                    add_record(replica, node_context)
                if node.get("batch_id") and (node.get("pages") or node.get("page_numbers")):
                    add_record(node, node_context)

        for node in raw.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            node_context = {
                "cluster_id": node.get("cluster_id") or node.get("cluster"),
                "node_id": node.get("node_id") or node.get("id"),
            }
            for replica in node.get("replicas") or node.get("copies") or node.get("batches") or []:
                add_record(replica, node_context)
            if node.get("batch_id") and (node.get("pages") or node.get("page_numbers")):
                add_record(node, node_context)

    return records


def normalize_tasks(raw: Any) -> list[dict[str, Any]]:
    items = _extract_list(raw, ("tasks", "task_records", "schedules", "records", "data"))
    tasks: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        task_id = item.get("task_id") or item.get("id")
        batch_id = item.get("batch_id") or item.get("batch")
        cluster_id = item.get("cluster_id") or item.get("cluster") or item.get("execution_cluster_id")
        if task_id is None or batch_id is None or cluster_id is None:
            continue
        progress = item.get(
            "progress_pages",
            item.get("processed_pages", item.get("processed_page_count", item.get("progress", 0))),
        )
        tasks.append(
            {
                "task_id": str(task_id),
                "batch_id": str(batch_id),
                "cluster_id": str(cluster_id),
                "node_id": str(item.get("node_id") or item.get("execution_node_id") or "") or None,
                "status": str(item.get("status") or item.get("state") or "unknown").lower(),
                "progress_pages": _as_int(progress, 0),
                "updated_at": item.get("updated_at") or item.get("finished_at") or item.get("started_at"),
            }
        )
    return sorted(tasks, key=lambda task: task["task_id"])


def normalize_events(raw: Any) -> list[dict[str, Any]]:
    items = _extract_list(
        raw, ("events", "fault_events", "node_events", "incidents", "records", "data")
    )
    events: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        event_id = item.get("event_id") or item.get("id")
        if event_id is None:
            continue
        batch_ids = item.get("batch_ids")
        if not isinstance(batch_ids, list):
            batch_ids = [item["batch_id"]] if item.get("batch_id") else []
        events.append(
            {
                "event_id": str(event_id),
                "event_type": str(item.get("event_type") or item.get("type") or "").lower(),
                "status": str(item.get("status") or item.get("state") or "").lower(),
                "node_id": str(item.get("node_id") or item.get("node") or "") or None,
                "cluster_id": str(item.get("cluster_id") or item.get("cluster") or "") or None,
                "occurred_at": item.get("occurred_at") or item.get("event_time") or item.get("timestamp"),
                "batch_ids": [str(batch_id) for batch_id in batch_ids if batch_id is not None],
                "description": str(item.get("description") or ""),
            }
        )
    return events


FAILURE_TYPES = {
    "node_failure", "node_offline", "node_down", "node_fault", "storage_fault",
    "failure", "fault", "offline", "down", "failed", "node_crash",
}
RECOVERY_TYPES = {
    "node_recovery", "node_online", "node_restored", "recovery", "recovered",
    "online", "restored", "resolved", "node_recovered",
}
ACTIVE_STATUSES = {"active", "open", "failed", "down", "offline", "unresolved", "triggered"}
RECOVERED_STATUSES = {"recovered", "resolved", "closed", "online", "restored", "completed"}


def classify_event(event: dict[str, Any]) -> str:
    event_type = event["event_type"]
    status = event["status"]
    if event_type in RECOVERY_TYPES or status in RECOVERED_STATUSES:
        return "recovery"
    if event_type in FAILURE_TYPES or status in ACTIVE_STATUSES:
        return "failure"
    return "failure"


def rank_cluster_metrics(metrics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按业务规则排序：完整优先，覆盖页数、副本总量降序，集群 ID 升序。"""
    return sorted(
        metrics,
        key=lambda metric: (
            0 if metric["is_full"] else 1,
            -int(metric["covered_page_count"]),
            -int(metric["replica_total"]),
            str(metric["cluster_id"]),
        ),
    )


def build_coverage(batch: dict[str, Any], replicas: list[dict[str, Any]]) -> dict[str, Any]:
    """建立页号到集群集合的映射，并计算每个集群的页级覆盖。"""
    expected_pages = list(batch["expected_pages"])
    expected_set = set(expected_pages)
    batch_replicas = [record for record in replicas if record["batch_id"] == batch["batch_id"]]

    page_clusters: dict[Any, set[str]] = {page: set() for page in expected_pages}
    cluster_pages: dict[str, set[Any]] = defaultdict(set)
    cluster_totals: dict[str, int] = defaultdict(int)
    cluster_nodes: dict[str, set[str]] = defaultdict(set)
    observed_pages: set[Any] = set()

    for record in batch_replicas:
        cluster_id = record["cluster_id"]
        cluster_nodes[cluster_id].add(record["node_id"])
        cluster_totals[cluster_id] += len(record["pages"])
        for page in record["pages"]:
            observed_pages.add(page)
            page_clusters.setdefault(page, set()).add(cluster_id)
            cluster_pages[cluster_id].add(page)

    declared_count = int(batch["declared_page_count"] or len(expected_pages))
    defect_reasons: list[str] = []
    if batch["declared_page_count"] and batch["declared_page_count"] != len(expected_pages):
        defect_reasons.append(
            f"MANIFEST_COUNT_MISMATCH: 声明页数 {batch['declared_page_count']} "
            f"与清单显式页号数量 {len(expected_pages)} 不一致"
        )
    out_of_range = sorted(observed_pages - expected_set, key=page_sort_key)
    if out_of_range:
        range_text = f"1..{declared_count}" if all(isinstance(p, int) for p in expected_pages) else "清单页号集合"
        defect_reasons.append(
            f"UNKNOWN_PAGE_NUMBERS: 实际副本页号 {out_of_range} 超出声明页号范围 {range_text}"
        )

    cluster_metrics: list[dict[str, Any]] = []
    for cluster_id in sorted(cluster_pages, key=str):
        pages_set = cluster_pages[cluster_id]
        valid_pages = sorted(pages_set & expected_set, key=page_sort_key)
        extra_pages = sorted(pages_set - expected_set, key=page_sort_key)
        missing_pages = sorted(expected_set - pages_set, key=page_sort_key)
        covered_count = len(valid_pages)
        observed_count = len(pages_set)
        cluster_metrics.append(
            {
                "cluster_id": cluster_id,
                "covered_page_count": covered_count,
                "declared_page_count": declared_count,
                "completeness": (covered_count / declared_count) if declared_count else 0.0,
                "observed_page_count": observed_count,
                "actual_completeness": (
                    observed_count / len(observed_pages) if observed_pages else 0.0
                ),
                "replica_total": int(cluster_totals[cluster_id]),
                "is_full": declared_count > 0 and covered_count >= declared_count,
                "pages": valid_pages,
                "missing_pages": missing_pages,
                "extra_pages": extra_pages,
                "node_ids": sorted(cluster_nodes[cluster_id], key=str),
            }
        )

    page_map = [
        {
            "page": page,
            "clusters": sorted(page_clusters[page], key=str),
            "declared": page in expected_set,
        }
        for page in sorted(set(expected_pages) | observed_pages, key=page_sort_key)
    ]

    return {
        "batch_id": batch["batch_id"],
        "declared_page_count": declared_count,
        "expected_pages": expected_pages,
        "observed_pages": sorted(observed_pages, key=page_sort_key),
        "page_map": page_map,
        "cluster_metrics": cluster_metrics,
        "cluster_metric_by_id": {metric["cluster_id"]: metric for metric in cluster_metrics},
        "data_defect": bool(defect_reasons),
        "defect_reasons": defect_reasons,
        "union_expected_covered": expected_set.issubset(observed_pages),
    }


def adjudicate_ownership(coverage: dict[str, Any]) -> dict[str, Any]:
    metrics = coverage["cluster_metrics"]
    if not metrics:
        return {
            "owner_cluster_id": None,
            "ownership_basis": OWNER_NO_COPY,
            "ownership_basis_label": "无任何副本",
            "assembly_complete": False,
            "ranked_clusters": [],
        }
    ranked = rank_cluster_metrics(metrics)
    winner = ranked[0]
    if winner["is_full"]:
        basis = OWNER_SINGLE_FULL
        label = "被单一集群完整持有"
    else:
        basis = OWNER_CROSS_ASSEMBLY
        label = "跨集群拼合"
    return {
        "owner_cluster_id": winner["cluster_id"],
        "ownership_basis": basis,
        "ownership_basis_label": label,
        "assembly_complete": bool(coverage["union_expected_covered"]),
        "ranked_clusters": [
            {
                "cluster_id": metric["cluster_id"],
                "covered_page_count": metric["covered_page_count"],
                "replica_total": metric["replica_total"],
                "is_full": metric["is_full"],
            }
            for metric in ranked
        ],
    }


def build_fault_state(events: list[dict[str, Any]], replicas: list[dict[str, Any]]) -> dict[str, Any]:
    """按事件时间顺序计算当前掉线节点和故障集群。"""
    node_cluster: dict[str, str] = {}
    for record in replicas:
        if record["node_id"] and record["node_id"] != "UNKNOWN-NODE":
            node_cluster.setdefault(record["node_id"], record["cluster_id"])

    ordered = sorted(
        enumerate(events),
        key=lambda item: (
            parse_datetime(item[1].get("occurred_at")) or datetime.max.replace(tzinfo=timezone.utc),
            item[0],
        ),
    )

    offline_nodes: dict[str, str] = {}
    node_failure_event: dict[str, str] = {}
    cluster_wide_down: dict[str, str] = {}
    cluster_event_ids: dict[str, set[str]] = defaultdict(set)
    events_by_id = {event["event_id"]: event for event in events}

    for _, event in ordered:
        kind = classify_event(event)
        event_id = event["event_id"]
        node_id = event.get("node_id")
        cluster_id = event.get("cluster_id") or (node_cluster.get(node_id) if node_id else None)
        if kind == "recovery":
            if node_id:
                offline_nodes.pop(node_id, None)
                node_failure_event.pop(node_id, None)
            if not node_id and cluster_id:
                cluster_wide_down.pop(cluster_id, None)
            continue

        if node_id:
            offline_nodes[node_id] = event_id
            node_failure_event[node_id] = event_id
            if cluster_id:
                cluster_event_ids[cluster_id].add(event_id)
        elif cluster_id:
            cluster_wide_down[cluster_id] = event_id
            cluster_event_ids[cluster_id].add(event_id)

    faulty_clusters = set(cluster_wide_down)
    node_event_by_id: dict[str, str] = {}
    for node_id, event_id in node_failure_event.items():
        node_event_by_id[node_id] = event_id
        cluster_id = events_by_id.get(event_id, {}).get("cluster_id") or node_cluster.get(node_id)
        if cluster_id:
            faulty_clusters.add(cluster_id)
            cluster_event_ids[cluster_id].add(event_id)

    active_event_ids = set(node_failure_event.values()) | set(cluster_wide_down.values())
    return {
        "offline_nodes": offline_nodes,
        "node_failure_event": node_event_by_id,
        "cluster_wide_down": cluster_wide_down,
        "faulty_clusters": sorted(faulty_clusters),
        "cluster_event_ids": {cid: sorted(ids) for cid, ids in cluster_event_ids.items()},
        "active_event_ids": sorted(active_event_ids),
        "events_by_id": events_by_id,
    }


def available_replicas(replicas: list[dict[str, Any]], fault: dict[str, Any]) -> list[dict[str, Any]]:
    offline = set(fault["offline_nodes"])
    cluster_down = set(fault["cluster_wide_down"])
    return [
        record
        for record in replicas
        if record["node_id"] not in offline and record["cluster_id"] not in cluster_down
    ]


def derive_impact(
    batch: dict[str, Any],
    coverage: dict[str, Any],
    owner: dict[str, Any],
    fault: dict[str, Any],
    replicas: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
) -> dict[str, Any]:
    batch_id = batch["batch_id"]
    paths: list[dict[str, Any]] = []
    trigger_ids: set[str] = set()
    impacted_nodes: set[str] = set()
    impacted_clusters: set[str] = set()

    def add_path(path_type: str, event_id: str | None, **details: Any) -> None:
        path = {"type": path_type, "event_id": event_id, **details}
        if path not in paths:
            paths.append(path)
        if event_id:
            trigger_ids.add(event_id)

    for record in replicas:
        if record["batch_id"] != batch_id:
            continue
        if record["node_id"] in fault["offline_nodes"]:
            event_id = fault["offline_nodes"][record["node_id"]]
            impacted_nodes.add(record["node_id"])
            impacted_clusters.add(record["cluster_id"])
            add_path(
                "replica_on_offline_node",
                event_id,
                node_id=record["node_id"],
                cluster_id=record["cluster_id"],
                replica_id=record["replica_id"],
            )
        if record["cluster_id"] in fault["cluster_wide_down"]:
            add_path(
                "replica_in_fault_cluster",
                fault["cluster_wide_down"][record["cluster_id"]],
                cluster_id=record["cluster_id"],
                node_id=record["node_id"],
            )

    owner_id = owner.get("owner_cluster_id")
    if owner_id and owner_id in fault["faulty_clusters"]:
        for event_id in fault["cluster_event_ids"].get(owner_id, []):
            impacted_clusters.add(owner_id)
            add_path("owner_cluster_fault", event_id, cluster_id=owner_id)

    for task in tasks:
        if task["batch_id"] != batch_id:
            continue
        if task.get("node_id") and task["node_id"] in fault["offline_nodes"]:
            event_id = fault["offline_nodes"][task["node_id"]]
            impacted_nodes.add(task["node_id"])
            add_path(
                "task_on_offline_node",
                event_id,
                task_id=task["task_id"],
                node_id=task["node_id"],
                cluster_id=task["cluster_id"],
            )
        if task["cluster_id"] in fault["faulty_clusters"]:
            event_ids = fault["cluster_event_ids"].get(task["cluster_id"], [])
            for event_id in event_ids or [None]:
                impacted_clusters.add(task["cluster_id"])
                add_path(
                    "task_in_fault_cluster",
                    event_id,
                    task_id=task["task_id"],
                    cluster_id=task["cluster_id"],
                )

    for event_id, event in fault["events_by_id"].items():
        if batch_id in event.get("batch_ids", []):
            add_path("event_explicit_batch", event_id, event_type=event["event_type"])

    return {
        "batch_id": batch_id,
        "affected": bool(paths),
        "paths": paths,
        "trigger_event_ids": sorted(trigger_ids),
        "offline_nodes": sorted(impacted_nodes),
        "faulty_clusters": sorted(impacted_clusters),
    }


def build_recommendation(
    batch: dict[str, Any],
    coverage: dict[str, Any],
    effective_coverage: dict[str, Any],
    impact: dict[str, Any],
    tasks: list[dict[str, Any]],
    fault: dict[str, Any],
) -> dict[str, Any] | None:
    if not impact["affected"]:
        return None

    batch_tasks = [task for task in tasks if task["batch_id"] == batch["batch_id"]]
    batch_progress = max((task["progress_pages"] for task in batch_tasks), default=0)
    task_cluster_ids = {task["cluster_id"] for task in batch_tasks}
    nominal_metrics = coverage["cluster_metrics"]
    nominal_by_id = coverage["cluster_metric_by_id"]
    effective_by_id = effective_coverage["cluster_metric_by_id"]

    nominal_execution_coverage = max(
        (
            nominal_by_id.get(cid, {}).get("covered_page_count", 0)
            for cid in task_cluster_ids
        ),
        default=0,
    )
    effective_execution_coverage = max(
        (
            effective_by_id.get(cid, {}).get("covered_page_count", 0)
            for cid in task_cluster_ids
        ),
        default=0,
    )

    healthy_metrics = [
        metric
        for metric in effective_coverage["cluster_metrics"]
        if metric["cluster_id"] not in set(fault["faulty_clusters"])
    ]
    ranked_healthy = rank_cluster_metrics(healthy_metrics)
    healthy_full = [metric for metric in ranked_healthy if metric["is_full"]]
    expected_set = set(batch["expected_pages"])
    effective_union = set()
    for metric in effective_coverage["cluster_metrics"]:
        effective_union.update(metric["pages"])
    global_missing = sorted(expected_set - effective_union, key=page_sort_key)

    trigger_ids = impact["trigger_event_ids"]
    base = {
        "batch_id": batch["batch_id"],
        "batch_progress_pages": batch_progress,
        "current_coverage_pages": nominal_execution_coverage,
        "effective_current_coverage_pages": effective_execution_coverage,
        "missing_pages": global_missing,
        "trigger_event_ids": trigger_ids,
    }

    if healthy_full and batch_progress <= healthy_full[0]["covered_page_count"]:
        target = healthy_full[0]
        return {
            **base,
            "recommendation_id": f"REC-{batch['batch_id']}",
            "action": ACTION_ROLLBACK,
            "action_label": "回滚到完整副本",
            "target_cluster_id": target["cluster_id"],
            "rollback_cluster_id": target["cluster_id"],
            "complete_coverage_pages": target["covered_page_count"],
            "target_gap_pages": [],
            "gap_pages": [],
            "rationale": (
                f"故障影响批次 {batch['batch_id']}；健康集群 {target['cluster_id']} "
                f"持有全部 {target['covered_page_count']} 页，批次最高处理进度为 "
                f"{batch_progress} 页，未超过完整副本覆盖页数，建议回滚到该完整副本后继续。"
            ),
            "details": {
                "rule": "progress <= healthy_full_coverage",
                "healthy_full_clusters": [m["cluster_id"] for m in healthy_full],
            },
        }

    target = ranked_healthy[0] if ranked_healthy else None
    if target is None:
        return {
            **base,
            "recommendation_id": f"REC-{batch['batch_id']}",
            "action": ACTION_WAIT_RECOVERY,
            "action_label": "等待故障集群恢复并补齐副本",
            "target_cluster_id": None,
            "rollback_cluster_id": None,
            "complete_coverage_pages": None,
            "target_gap_pages": global_missing,
            "gap_pages": global_missing,
            "rationale": "当前没有可用的健康集群副本，不能安全迁移；需先恢复节点或补齐健康副本。",
            "details": {"rule": "no_healthy_candidate"},
        }

    target_gap = target["missing_pages"]
    over_nominal = batch_progress > nominal_execution_coverage
    over_effective = batch_progress > effective_execution_coverage
    return {
        **base,
        "recommendation_id": f"REC-{batch['batch_id']}",
        "action": ACTION_MIGRATE,
        "action_label": "迁往健康集群",
        "target_cluster_id": target["cluster_id"],
        "rollback_cluster_id": None,
        "complete_coverage_pages": None,
        "target_gap_pages": target_gap,
        "gap_pages": target_gap,
        "rationale": (
            f"故障影响批次 {batch['batch_id']}；处理进度 {batch_progress} 页，"
            f"超过执行集群名义覆盖 {nominal_execution_coverage} 页/"
            f"故障后可用覆盖 {effective_execution_coverage} 页；"
            f"最佳健康集群为 {target['cluster_id']}，其缺口页为 {target_gap}。"
        ),
        "details": {
            "rule": "no_healthy_full_and_progress_beyond_available_coverage",
            "progress_exceeds_nominal_coverage": over_nominal,
            "progress_exceeds_effective_coverage": over_effective,
            "ranked_healthy_clusters": [
                {"cluster_id": m["cluster_id"], "covered_page_count": m["covered_page_count"]}
                for m in ranked_healthy
            ],
        },
    }


def evaluate_tasks(
    batch: dict[str, Any],
    coverage: dict[str, Any],
    effective_coverage: dict[str, Any],
    owner: dict[str, Any],
    impact: dict[str, Any],
    tasks: list[dict[str, Any]],
    recommendation: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    owner_id = owner.get("owner_cluster_id")
    for task in tasks:
        if task["batch_id"] != batch["batch_id"]:
            continue
        cluster_id = task["cluster_id"]
        nominal = coverage["cluster_metric_by_id"].get(cluster_id)
        effective = effective_coverage["cluster_metric_by_id"].get(cluster_id)
        nominal_covered = nominal["covered_page_count"] if nominal else 0
        effective_covered = effective["covered_page_count"] if effective else 0

        flags: list[str] = []
        reason_codes: list[str] = []
        if nominal is None:
            flags.append("execution_cluster_without_replica")
            reason_codes.append("执行集群没有该批次的任何副本分布")
        elif not nominal["is_full"]:
            flags.append("execution_cluster_not_full")
            reason_codes.append(
                f"执行集群仅覆盖 {nominal_covered}/{coverage['declared_page_count']} 页"
            )
        if cluster_id != owner_id:
            flags.append("owner_cluster_mismatch")
            reason_codes.append(f"执行集群 {cluster_id} 与归属集群 {owner_id} 不一致")
        if task["progress_pages"] > nominal_covered:
            flags.append("progress_exceeds_nominal_coverage")
            reason_codes.append(
                f"任务进度 {task['progress_pages']} 超过执行集群名义覆盖 {nominal_covered} 页"
            )
        if task["progress_pages"] > effective_covered:
            flags.append("progress_exceeds_effective_coverage")
            reason_codes.append(
                f"任务进度 {task['progress_pages']} 超过故障后可用覆盖 {effective_covered} 页"
            )
        if task.get("node_id") and task["node_id"] in impact["offline_nodes"]:
            flags.append("task_node_offline")
            reason_codes.append(f"任务节点 {task['node_id']} 已掉线")
        if cluster_id in impact["faulty_clusters"]:
            flags.append("task_cluster_has_fault")
            reason_codes.append(f"执行集群 {cluster_id} 存在活跃节点故障")
        if coverage["data_defect"]:
            flags.append("manifest_data_defect")
            reason_codes.extend(coverage["defect_reasons"])

        if coverage["data_defect"]:
            verdict = VERDICT_PAUSE
            verdict_label = "必须暂停"
        elif (
            nominal is None
            or "progress_exceeds_effective_coverage" in flags
            or "progress_exceeds_nominal_coverage" in flags
            or "task_node_offline" in flags
        ):
            verdict = VERDICT_PAUSE
            verdict_label = "必须暂停"
        elif nominal is not None and nominal["is_full"] and effective is not None and effective["is_full"]:
            verdict = VERDICT_CONTINUE
            verdict_label = "可继续"
        else:
            verdict = VERDICT_REDISPATCH
            verdict_label = "需重派"

        if verdict == VERDICT_CONTINUE and not flags:
            reason = "执行集群持有完整且当前可用的页级副本，任务可继续。"
        elif verdict == VERDICT_CONTINUE:
            reason = "执行集群自身持有完整可用副本；记录调度差异但不阻断当前执行。"
        elif verdict == VERDICT_REDISPATCH:
            reason = "执行集群不能独立完整覆盖批次，应按归属或完整副本路线重派。"
        else:
            reason = "存在页号数据缺陷、进度越界或故障导致的可用副本不足，必须暂停核验处置。"

        recommended_cluster = None
        if recommendation and recommendation.get("target_cluster_id"):
            recommended_cluster = recommendation["target_cluster_id"]
        elif owner_id:
            recommended_cluster = owner_id
        elif coverage["cluster_metrics"]:
            recommended_cluster = rank_cluster_metrics(coverage["cluster_metrics"])[0]["cluster_id"]

        findings.append(
            {
                "task_id": task["task_id"],
                "batch_id": batch["batch_id"],
                "cluster_id": cluster_id,
                "node_id": task.get("node_id"),
                "task_status": task["status"],
                "progress_pages": task["progress_pages"],
                "exec_covered_page_count": nominal_covered,
                "exec_is_full": bool(nominal and nominal["is_full"]),
                "exec_effective_covered_page_count": effective_covered,
                "conflict_flags": flags,
                "reason_codes": reason_codes,
                "verdict": verdict,
                "verdict_label": verdict_label,
                "reason": reason,
                "recommended_cluster_id": recommended_cluster,
                "updated_at": task.get("updated_at"),
            }
        )
    return findings


def analyze(
    batches: list[dict[str, Any]],
    replicas: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
    events: list[dict[str, Any]],
    only_batch_ids: set[str] | None = None,
) -> dict[str, Any]:
    """执行完整或指定批次集合的核验。"""
    selected = [
        batch for batch in batches
        if only_batch_ids is None or batch["batch_id"] in only_batch_ids
    ]
    fault = build_fault_state(events, replicas)
    available = available_replicas(replicas, fault)

    batch_results: dict[str, dict[str, Any]] = {}
    for batch in selected:
        coverage = build_coverage(batch, replicas)
        effective_coverage = build_coverage(batch, available)
        owner = adjudicate_ownership(coverage)
        impact = derive_impact(batch, coverage, owner, fault, replicas, tasks)
        recommendation = build_recommendation(
            batch, coverage, effective_coverage, impact, tasks, fault
        )
        task_findings = evaluate_tasks(
            batch, coverage, effective_coverage, owner, impact, tasks, recommendation
        )
        trigger_ids = set(impact["trigger_event_ids"])
        if batch.get("change_event_id"):
            trigger_ids.add(batch["change_event_id"])
        for record in replicas:
            if record["batch_id"] == batch["batch_id"] and record.get("change_event_id"):
                trigger_ids.add(record["change_event_id"])

        batch_results[batch["batch_id"]] = {
            "batch_id": batch["batch_id"],
            "title": batch["title"],
            "declared_page_count": coverage["declared_page_count"],
            "expected_pages": coverage["expected_pages"],
            "observed_pages": coverage["observed_pages"],
            "page_map": coverage["page_map"],
            "cluster_coverage": coverage["cluster_metrics"],
            "effective_cluster_coverage": effective_coverage["cluster_metrics"],
            "data_defect": coverage["data_defect"],
            "defect_reasons": coverage["defect_reasons"],
            "owner": owner,
            "fault_impact": impact,
            "recommendation": recommendation,
            "task_findings": task_findings,
            "trigger_event_ids": sorted(trigger_ids),
        }

    ordered_results = [batch_results[batch["batch_id"]] for batch in selected]
    event_affected: dict[str, set[str]] = defaultdict(set)
    for result in ordered_results:
        for path in result["fault_impact"]["paths"]:
            if path.get("event_id"):
                event_affected[path["event_id"]].add(result["batch_id"])
    fault["event_affected_batches"] = {
        event_id: sorted(batch_ids) for event_id, batch_ids in event_affected.items()
    }

    all_task_findings = [
        finding for result in ordered_results for finding in result["task_findings"]
    ]
    recommendations = [
        result["recommendation"] for result in ordered_results if result["recommendation"]
    ]
    summary = {
        "batch_count": len(ordered_results),
        "data_defect_count": sum(1 for r in ordered_results if r["data_defect"]),
        "single_full_owner_count": sum(
            1 for r in ordered_results if r["owner"]["ownership_basis"] == OWNER_SINGLE_FULL
        ),
        "cross_assembly_owner_count": sum(
            1 for r in ordered_results if r["owner"]["ownership_basis"] == OWNER_CROSS_ASSEMBLY
        ),
        "task_count": len(all_task_findings),
        "conflict_task_count": sum(1 for t in all_task_findings if t["conflict_flags"]),
        "verdict_counts": {
            verdict: sum(1 for t in all_task_findings if t["verdict"] == verdict)
            for verdict in (VERDICT_CONTINUE, VERDICT_REDISPATCH, VERDICT_PAUSE)
        },
        "affected_batch_count": sum(1 for r in ordered_results if r["fault_impact"]["affected"]),
        "rollback_count": sum(
            1 for rec in recommendations if rec["action"] == ACTION_ROLLBACK
        ),
        "migrate_count": sum(
            1 for rec in recommendations if rec["action"] == ACTION_MIGRATE
        ),
        "wait_recovery_count": sum(
            1 for rec in recommendations if rec["action"] == ACTION_WAIT_RECOVERY
        ),
        "unaffected_batch_ids": [
            r["batch_id"] for r in ordered_results if not r["fault_impact"]["affected"]
        ],
    }
    return {
        "batches": ordered_results,
        "batch_results": batch_results,
        "fault_state": {
            key: value
            for key, value in fault.items()
            if key not in {"events_by_id"}
        },
        "summary": summary,
    }


def verification_signature(result: dict[str, Any]) -> dict[str, Any]:
    """提取需求 5/6 用于变更比对的核心字段。"""
    owner = result.get("owner") or {}
    recommendation = result.get("recommendation")
    return {
        "owner_cluster_id": owner.get("owner_cluster_id"),
        "ownership_basis": owner.get("ownership_basis"),
        "page_coverage_count": {
            metric["cluster_id"]: int(metric["covered_page_count"])
            for metric in result.get("cluster_coverage", [])
        },
        "task_conclusions": {
            task["task_id"]: task["verdict"]
            for task in result.get("task_findings", [])
        },
        "task_conflict_flags": {
            task["task_id"]: list(task["conflict_flags"])
            for task in result.get("task_findings", [])
        },
        "recommendation_action": recommendation["action"] if recommendation else None,
        "recommendation_target": recommendation.get("target_cluster_id") if recommendation else None,
        "recommendation_gap_pages": recommendation.get("gap_pages") if recommendation else None,
    }


def compare_analyses(
    full_analysis: dict[str, Any],
    incremental_analysis: dict[str, Any],
    affected_batch_ids: Iterable[str],
) -> dict[str, Any]:
    """逐批次比较增量重算与全量重算，返回首个不一致项。"""
    full_map = full_analysis["batch_results"]
    incremental_map = incremental_analysis["batch_results"]
    first_mismatch: dict[str, Any] | None = None
    compared: list[str] = []

    for batch_id in sorted(set(str(batch_id) for batch_id in affected_batch_ids)):
        compared.append(batch_id)
        full_result = full_map.get(batch_id)
        incremental_result = incremental_map.get(batch_id)
        if full_result is None or incremental_result is None:
            first_mismatch = {
                "batch_id": batch_id,
                "field_name": "batch_presence",
                "incremental_value": incremental_result is not None,
                "full_value": full_result is not None,
            }
            break

        full_sig = verification_signature(full_result)
        incremental_sig = verification_signature(incremental_result)

        if full_sig["owner_cluster_id"] != incremental_sig["owner_cluster_id"]:
            first_mismatch = {
                "batch_id": batch_id,
                "field_name": "owner_cluster_id",
                "incremental_value": incremental_sig["owner_cluster_id"],
                "full_value": full_sig["owner_cluster_id"],
            }
            break

        full_counts = full_sig["page_coverage_count"]
        incremental_counts = incremental_sig["page_coverage_count"]
        for cluster_id in sorted(set(full_counts) | set(incremental_counts), key=str):
            if full_counts.get(cluster_id) != incremental_counts.get(cluster_id):
                first_mismatch = {
                    "batch_id": batch_id,
                    "field_name": f"page_coverage_count:{cluster_id}",
                    "incremental_value": incremental_counts.get(cluster_id),
                    "full_value": full_counts.get(cluster_id),
                }
                break
        if first_mismatch:
            break

        full_tasks = full_sig["task_conclusions"]
        incremental_tasks = incremental_sig["task_conclusions"]
        for task_id in sorted(set(full_tasks) | set(incremental_tasks), key=str):
            if full_tasks.get(task_id) != incremental_tasks.get(task_id):
                first_mismatch = {
                    "batch_id": batch_id,
                    "field_name": f"task_conclusion:{task_id}",
                    "incremental_value": incremental_tasks.get(task_id),
                    "full_value": full_tasks.get(task_id),
                }
                break
        if first_mismatch:
            break

        if full_sig["recommendation_action"] != incremental_sig["recommendation_action"]:
            first_mismatch = {
                "batch_id": batch_id,
                "field_name": "recommendation_action",
                "incremental_value": incremental_sig["recommendation_action"],
                "full_value": full_sig["recommendation_action"],
            }
            break

    return {
        "status": "mismatch" if first_mismatch else "consistent",
        "compared_batch_ids": compared,
        "compared_count": len(compared),
        "first_mismatch": first_mismatch,
    }
