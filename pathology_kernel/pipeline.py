"""Main deterministic processing chain for the four local input files."""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from fractions import Fraction
from typing import Any

from .model import Dataset
from .policy import (
    ATTRIBUTED,
    CACHE_ADMISSION_BYTES,
    CLASS_NODE_UNREACHABLE,
    CLASS_ORIGIN_TIMEOUT,
    FAILURE_ADJACENCY_SECONDS,
    HOT_TOP_N,
    LARGE_SHARD_BYTES,
    LOAD_WINDOW_SECONDS,
    MIN_OUTAGE_CLUSTER_SIZE,
    ORIGIN_TIMEOUT_DURATION_MS,
    ROUTE_HIT,
    ROUTE_ORIGIN,
    UNATTRIBUTED,
    WINDOW_SECONDS,
    derive_route,
    format_timestamp,
    merge_ranges,
    normalize_route,
    parse_timestamp,
    ratio_view,
)

ISSUE_PRIORITY = [
    "duplicate_event_registration",
    "shard_id_missing",
    "shard_catalog_missing",
    "job_id_missing",
    "job_record_missing",
    "job_node_assignment_missing",
    "node_ledger_missing",
    "timestamp_parse_error",
]


def primary_issue_code(codes: list[str]) -> str:
    for code in ISSUE_PRIORITY:
        if code in codes:
            return code
    return codes[0] if codes else "unknown_attribution_error"


def normalize_records(
    records: list[dict],
    shards: dict[str, dict],
    jobs: dict[str, dict],
    nodes: dict[str, dict],
) -> tuple[list[dict], list[dict]]:
    """Normalize every source record and collect attribution issues.

    Every input record receives one normalized record. Records with a blocking
    attribution defect are marked UNATTRIBUTED and produce exactly one issue
    entry, so issue count and unassigned record count stay equal.
    """
    normalized: list[dict] = []
    issues: list[dict] = []
    seen_event_ids: dict[str, int] = {}

    for record in records:
        source_seq = int(record["source_seq"])
        source_line = int(record.get("source_line", source_seq))
        source_file = str(record.get("source_file", "events.jsonl"))
        raw = record["event"]

        event_id = str(raw.get("event_id") or f"UNKNOWN-EVENT-{source_seq}")
        shard_id = raw.get("shard_id")
        job_id = raw.get("job_id")

        issue_codes: list[str] = []
        duplicate_of: int | None = None
        if event_id in seen_event_ids:
            issue_codes.append("duplicate_event_registration")
            duplicate_of = seen_event_ids[event_id]
        else:
            seen_event_ids[event_id] = source_seq

        shard = shards.get(str(shard_id)) if shard_id is not None else None
        if shard_id is None or str(shard_id) == "":
            issue_codes.append("shard_id_missing")
        elif shard is None:
            issue_codes.append("shard_catalog_missing")

        job = jobs.get(str(job_id)) if job_id is not None else None
        if job_id is None or str(job_id) == "":
            issue_codes.append("job_id_missing")
        elif job is None:
            issue_codes.append("job_record_missing")

        candidate_node_id = job.get("cache_node_id") if job is not None else None
        node = nodes.get(str(candidate_node_id)) if candidate_node_id is not None else None
        if job is not None:
            if candidate_node_id is None or str(candidate_node_id) == "":
                issue_codes.append("job_node_assignment_missing")
            elif node is None:
                issue_codes.append("node_ledger_missing")

        timestamp_epoch = parse_timestamp(raw.get("timestamp"))
        if raw.get("timestamp") is not None and timestamp_epoch is None:
            issue_codes.append("timestamp_parse_error")

        failure_epoch = parse_timestamp(raw.get("failure_time"))
        if failure_epoch is None and str(raw.get("outcome", "SUCCESS")).upper() == "FAILED":
            failure_epoch = timestamp_epoch

        derived_route = derive_route(shard) if shard is not None else None
        reported_route = normalize_route(raw.get("reported_route"))
        marker_conflict = bool(
            derived_route is not None
            and reported_route is not None
            and reported_route != derived_route
        )

        attributed = not issue_codes
        normalized_event = {
            "event_id": event_id,
            "source_seq": source_seq,
            "source_line": source_line,
            "source_file": source_file,
            "timestamp": raw.get("timestamp"),
            "event_time_epoch": timestamp_epoch,
            "shard_id": str(shard_id) if shard_id is not None else None,
            "job_id": str(job_id) if job_id is not None else None,
            "node_id": str(candidate_node_id) if candidate_node_id is not None else None,
            "node_ledger_exists": node is not None,
            "reported_route": reported_route,
            "reported_route_raw": raw.get("reported_route"),
            "derived_route": derived_route,
            "marker_conflict": marker_conflict,
            "outcome": str(raw.get("outcome", "SUCCESS")).upper(),
            "failure_time": raw.get("failure_time"),
            "failure_time_epoch": failure_epoch,
            "duration_ms": raw.get("duration_ms"),
            "shard_size_bytes": int(shard["size_bytes"]) if shard is not None else None,
            "storage_layer": shard.get("storage_layer") if shard is not None else None,
            "attribution_status": ATTRIBUTED if attributed else UNATTRIBUTED,
            "issue_codes": issue_codes,
        }
        normalized.append(normalized_event)

        if issue_codes:
            primary = primary_issue_code(issue_codes)
            issue = {
                "issue_id": "",
                "issue_type": primary,
                "issue_codes": issue_codes,
                "severity": "conflict" if "duplicate_event_registration" in issue_codes else "missing",
                "source_seq": source_seq,
                "source_line": source_line,
                "source_file": source_file,
                "event_id": event_id,
                "shard_id": normalized_event["shard_id"],
                "job_id": normalized_event["job_id"],
                "resolved_node_id": normalized_event["node_id"],
                "duplicate_of_source_seq": duplicate_of,
                "message": build_issue_message(primary, source_seq, normalized_event),
            }
            issues.append(issue)

    for index, issue in enumerate(issues, start=1):
        issue["issue_id"] = f"ISSUE-{index:05d}"
    return normalized, issues


def build_issue_message(code: str, source_seq: int, event: dict) -> str:
    location = f"原始事件序号 {source_seq}，分片 {event.get('shard_id')}"
    messages = {
        "duplicate_event_registration": f"{location}：事件 {event.get('event_id')} 被重复登记。",
        "shard_id_missing": f"{location}：事件缺少分片标识。",
        "shard_catalog_missing": f"{location}：分片清单元数据中不存在该分片。",
        "job_id_missing": f"{location}：事件缺少作业标识。",
        "job_record_missing": f"{location}：作业运行记录中不存在 {event.get('job_id')}。",
        "job_node_assignment_missing": f"{location}：作业 {event.get('job_id')} 未分配缓存节点。",
        "node_ledger_missing": f"{location}：作业分配节点 {event.get('node_id')} 不在节点台账中。",
        "timestamp_parse_error": f"{location}：事件时间无法解析。",
    }
    return messages.get(code, f"{location}：归属异常 {code}。")


def new_shard_metric(shard_id: str, shard: dict | None = None) -> dict[str, Any]:
    shard = shard or {}
    return {
        "shard_id": shard_id,
        "slice_id": shard.get("slice_id"),
        "storage_layer": shard.get("storage_layer"),
        "size_bytes": shard.get("size_bytes"),
        "access_count": 0,
        "attributed_access_count": 0,
        "hit_count": 0,
        "origin_count": 0,
        "unknown_route_count": 0,
        "marker_conflict_count": 0,
        "origin_ratio": 0.0,
        "origin_ratio_exact": "0/0",
        "rank": None,
        "hot_tier": "INACTIVE",
        "window_evidence": [],
        "_buckets": {},
    }


def compute_shard_metrics(
    normalized: list[dict], shards: dict[str, dict]
) -> dict[str, dict]:
    """Aggregate normalized records by shard and logical time window."""
    metrics: dict[str, dict] = {
        shard_id: new_shard_metric(shard_id, shard) for shard_id, shard in shards.items()
    }

    for event in normalized:
        shard_id = event.get("shard_id") or "UNKNOWN_SHARD"
        if shard_id not in metrics:
            metrics[shard_id] = new_shard_metric(shard_id)
        metric = metrics[shard_id]
        metric["access_count"] += 1
        if event.get("attribution_status") == ATTRIBUTED:
            metric["attributed_access_count"] += 1

        route = event.get("derived_route")
        if route == ROUTE_HIT:
            metric["hit_count"] += 1
        elif route == ROUTE_ORIGIN:
            metric["origin_count"] += 1
        else:
            metric["unknown_route_count"] += 1

        if event.get("marker_conflict"):
            metric["marker_conflict_count"] += 1

        epoch = event.get("event_time_epoch")
        if epoch is not None:
            bucket_start = int(epoch // WINDOW_SECONDS) * WINDOW_SECONDS
            bucket = metric["_buckets"].setdefault(
                bucket_start,
                {
                    "window_start_epoch": bucket_start,
                    "access_count": 0,
                    "hit_count": 0,
                    "origin_count": 0,
                    "source_seqs": [],
                },
            )
            bucket["access_count"] += 1
            if route == ROUTE_HIT:
                bucket["hit_count"] += 1
            elif route == ROUTE_ORIGIN:
                bucket["origin_count"] += 1
            bucket["source_seqs"].append(int(event["source_seq"]))

    for metric in metrics.values():
        buckets = metric.pop("_buckets", {})
        window_evidence: list[dict] = []
        for bucket_start in sorted(buckets):
            bucket_data = buckets[bucket_start]
            source_seqs = sorted(bucket_data["source_seqs"])
            ratio = ratio_view(bucket_data["origin_count"], bucket_data["access_count"])
            window_evidence.append(
                {
                    "window_start": format_timestamp(bucket_start),
                    "window_end": format_timestamp(bucket_start + WINDOW_SECONDS),
                    "window_seconds": WINDOW_SECONDS,
                    "access_count": bucket_data["access_count"],
                    "hit_count": bucket_data["hit_count"],
                    "origin_count": bucket_data["origin_count"],
                    "origin_ratio": ratio["value"],
                    "origin_ratio_exact": ratio["exact"],
                    "source_seq_min": source_seqs[0],
                    "source_seq_max": source_seqs[-1],
                    "source_seq_ranges": merge_ranges(source_seqs),
                }
            )
        ratio = ratio_view(metric["origin_count"], metric["access_count"])
        metric["origin_ratio"] = ratio["value"]
        metric["origin_ratio_exact"] = ratio["exact"]
        metric["window_evidence"] = window_evidence

    return metrics


def build_hot_ranking(metrics: dict[str, dict]) -> list[dict]:
    """Sort active shards by origin ratio desc, access count desc, shard id."""
    active = [metric for metric in metrics.values() if metric["access_count"] > 0]
    active.sort(
        key=lambda metric: (
            -Fraction(metric["origin_count"], metric["access_count"]),
            -int(metric["access_count"]),
            str(metric["shard_id"]),
        )
    )
    for rank, metric in enumerate(active, start=1):
        metric["rank"] = rank
        metric["hot_tier"] = "HOT_TOP_N" if rank <= HOT_TOP_N else "ACTIVE"
    return active


def build_attribution_chain(normalized: list[dict]) -> list[dict]:
    """Build shard -> job -> node event-count ledger."""
    groups: dict[tuple[str, str, str], dict] = {}
    for event in normalized:
        if event.get("attribution_status") != ATTRIBUTED:
            continue
        key = (str(event["shard_id"]), str(event["job_id"]), str(event["node_id"]))
        group = groups.setdefault(
            key,
            {
                "shard_id": key[0],
                "job_id": key[1],
                "node_id": key[2],
                "event_count": 0,
                "source_seqs": [],
            },
        )
        group["event_count"] += 1
        group["source_seqs"].append(int(event["source_seq"]))

    chain: list[dict] = []
    for group in groups.values():
        source_seqs = sorted(group.pop("source_seqs"))
        chain.append(
            {
                "shard_id": group["shard_id"],
                "job_id": group["job_id"],
                "node_id": group["node_id"],
                "event_count": group["event_count"],
                "source_seq_min": source_seqs[0],
                "source_seq_max": source_seqs[-1],
                "source_seq_ranges": merge_ranges(source_seqs),
            }
        )
    chain.sort(key=lambda item: (item["shard_id"], item["job_id"], item["node_id"]))
    return chain


def build_node_accounts(
    normalized: list[dict],
    nodes: dict[str, dict],
    only_nodes: set[str] | None = None,
) -> list[dict]:
    """Build per-node and per-shard access accounts."""
    accounts: dict[str, dict] = {}
    for node_id, node in nodes.items():
        if only_nodes is not None and node_id not in only_nodes:
            continue
        capacity_mbps = int(node.get("capacity_mbps", 0) or 0)
        accounts[node_id] = {
            "node_id": node_id,
            "node_name": node.get("node_name"),
            "region": node.get("region"),
            "status": node.get("status"),
            "capacity_mbps": capacity_mbps,
            "max_concurrent_reads": node.get("max_concurrent_reads"),
            "cache_total_bytes": node.get("cache_total_bytes"),
            "capacity_bytes_per_load_window": capacity_mbps * 125_000 * LOAD_WINDOW_SECONDS,
            "total_access_count": 0,
            "hit_count": 0,
            "origin_count": 0,
            "distinct_shard_count": 0,
            "distinct_job_count": 0,
            "shard_accounts": {},
            "job_accounts": {},
        }

    for event in normalized:
        if event.get("attribution_status") != ATTRIBUTED:
            continue
        node_id = str(event["node_id"])
        account = accounts.get(node_id)
        if account is None:
            continue
        account["total_access_count"] += 1
        if event.get("derived_route") == ROUTE_HIT:
            account["hit_count"] += 1
        elif event.get("derived_route") == ROUTE_ORIGIN:
            account["origin_count"] += 1

        shard_id = str(event["shard_id"])
        shard_account = account["shard_accounts"].setdefault(
            shard_id,
            {"shard_id": shard_id, "access_count": 0, "hit_count": 0, "origin_count": 0},
        )
        shard_account["access_count"] += 1
        if event.get("derived_route") == ROUTE_HIT:
            shard_account["hit_count"] += 1
        elif event.get("derived_route") == ROUTE_ORIGIN:
            shard_account["origin_count"] += 1

        job_id = str(event["job_id"])
        job_account = account["job_accounts"].setdefault(
            job_id,
            {"job_id": job_id, "access_count": 0, "shard_count": set()},
        )
        job_account["access_count"] += 1
        job_account["shard_count"].add(shard_id)

    result: list[dict] = []
    for account in accounts.values():
        account["distinct_shard_count"] = len(account["shard_accounts"])
        account["distinct_job_count"] = len(account["job_accounts"])
        account["shard_accounts"] = sorted(
            account["shard_accounts"].values(),
            key=lambda item: (-item["access_count"], item["shard_id"]),
        )
        job_accounts = []
        for job_account in account["job_accounts"].values():
            job_accounts.append(
                {
                    "job_id": job_account["job_id"],
                    "access_count": job_account["access_count"],
                    "shard_count": len(job_account["shard_count"]),
                }
            )
        account["job_accounts"] = sorted(
            job_accounts, key=lambda item: (-item["access_count"], item["job_id"])
        )
        result.append(account)
    result.sort(key=lambda account: account["node_id"])
    return result


def classify_failures(normalized: list[dict], nodes: dict[str, dict]) -> list[dict]:
    """Classify origin failures as origin timeout or node unreachable.

    Node unreachable requires a same-node maximal failure chain whose adjacent
    failure gaps are within FAILURE_ADJACENCY_SECONDS and whose cluster has at
    least MIN_OUTAGE_CLUSTER_SIZE failures. Isolated origin failures are
    classified as origin timeout, with load/size/duration evidence attached.
    """
    candidates = [
        event
        for event in normalized
        if event.get("outcome") == "FAILED"
        and event.get("derived_route") == ROUTE_ORIGIN
        and event.get("attribution_status") == ATTRIBUTED
    ]
    by_node: dict[str, list[dict]] = defaultdict(list)
    for event in candidates:
        by_node[str(event["node_id"])].append(event)

    classifications: list[dict] = []
    for node_id, node_events in by_node.items():
        node_events.sort(
            key=lambda event: (
                event.get("failure_time_epoch")
                or event.get("event_time_epoch")
                or 0.0,
                int(event["source_seq"]),
            )
        )

        clusters: list[dict] = []
        current_cluster: dict | None = None
        for event in node_events:
            failure_epoch = float(
                event.get("failure_time_epoch")
                or event.get("event_time_epoch")
                or 0.0
            )
            if (
                current_cluster is None
                or failure_epoch - current_cluster["last_time"]
                > FAILURE_ADJACENCY_SECONDS
            ):
                current_cluster = {
                    "cluster_id": f"CLUSTER-{node_id}-{len(clusters) + 1:02d}",
                    "events": [],
                    "times": [],
                    "last_time": failure_epoch,
                }
                clusters.append(current_cluster)
            current_cluster["events"].append(event)
            current_cluster["times"].append(failure_epoch)
            current_cluster["last_time"] = failure_epoch

        cluster_position: dict[str, tuple[dict, int]] = {}
        for cluster in clusters:
            for position, event in enumerate(cluster["events"]):
                cluster_position[event["event_id"]] = (cluster, position)

        node_traffic = [
            (
                float(event["event_time_epoch"]),
                int(event.get("shard_size_bytes") or 0),
            )
            for event in normalized
            if event.get("attribution_status") == ATTRIBUTED
            and str(event.get("node_id")) == node_id
            and event.get("event_time_epoch") is not None
        ]
        node_traffic.sort(key=lambda item: item[0])
        traffic_times = [item[0] for item in node_traffic]
        prefix_bytes = [0]
        for _, size_bytes in node_traffic:
            prefix_bytes.append(prefix_bytes[-1] + size_bytes)

        node = nodes.get(node_id, {})
        capacity_mbps = int(node.get("capacity_mbps", 0) or 0)
        capacity_bytes = capacity_mbps * 125_000 * LOAD_WINDOW_SECONDS

        for event in node_events:
            failure_epoch = float(
                event.get("failure_time_epoch")
                or event.get("event_time_epoch")
                or 0.0
            )
            cluster, position = cluster_position[event["event_id"]]
            cluster_events = cluster["events"]
            cluster_times = cluster["times"]

            window_start = failure_epoch - LOAD_WINDOW_SECONDS
            left = bisect_left(traffic_times, window_start)
            right = bisect_right(traffic_times, failure_epoch)
            load_bytes = prefix_bytes[right] - prefix_bytes[left]
            load_ratio = round(load_bytes / capacity_bytes, 6) if capacity_bytes else None
            overload = capacity_bytes > 0 and load_bytes > capacity_bytes

            previous_gap = (
                round(failure_epoch - cluster_times[position - 1], 3)
                if position > 0
                else None
            )
            next_gap = (
                round(cluster_times[position + 1] - failure_epoch, 3)
                if position + 1 < len(cluster_times)
                else None
            )
            cluster_gaps = [
                round(cluster_times[index + 1] - cluster_times[index], 3)
                for index in range(len(cluster_times) - 1)
            ]
            shard_size = int(event.get("shard_size_bytes") or 0)
            large_shard = shard_size >= LARGE_SHARD_BYTES
            duration_ms = event.get("duration_ms")
            long_duration = (
                duration_ms is not None
                and int(duration_ms) >= ORIGIN_TIMEOUT_DURATION_MS
            )

            outage_supported = len(cluster_events) >= MIN_OUTAGE_CLUSTER_SIZE
            if outage_supported:
                classification = CLASS_NODE_UNREACHABLE
                decision_reason = (
                    f"同节点存在 {len(cluster_events)} 个连续失败，"
                    f"相邻时刻间隔均不超过 {FAILURE_ADJACENCY_SECONDS} 秒"
                )
            else:
                classification = CLASS_ORIGIN_TIMEOUT
                signals = []
                if overload:
                    signals.append("60秒窗口节点承载超过台账容量")
                if large_shard:
                    signals.append(f"分片大小 {shard_size} 字节达到大分片阈值")
                if long_duration:
                    signals.append(f"回源耗时 {duration_ms}ms 达到超时阈值")
                decision_reason = (
                    "无同节点连续失败邻接支撑，按孤立回源失败归为回源超时；"
                    + ("；".join(signals) if signals else "使用回源失败默认判定")
                )

            classifications.append(
                {
                    "event_id": event["event_id"],
                    "source_seq": event["source_seq"],
                    "source_file": event["source_file"],
                    "shard_id": event["shard_id"],
                    "job_id": event["job_id"],
                    "node_id": node_id,
                    "failure_time": format_timestamp(failure_epoch),
                    "failure_time_epoch": failure_epoch,
                    "derived_route": event.get("derived_route"),
                    "reported_route": event.get("reported_route"),
                    "marker_conflict": event.get("marker_conflict", False),
                    "shard_size_bytes": shard_size,
                    "duration_ms": duration_ms,
                    "classification": classification,
                    "classification_zh": (
                        "节点失联" if classification == CLASS_NODE_UNREACHABLE else "回源超时"
                    ),
                    "decision_reason": decision_reason,
                    "evidence": {
                        "failure_time": format_timestamp(failure_epoch),
                        "load_window_seconds": LOAD_WINDOW_SECONDS,
                        "load_interval_start": format_timestamp(window_start),
                        "load_interval_end": format_timestamp(failure_epoch),
                        "node_load_bytes": load_bytes,
                        "node_capacity_bytes": capacity_bytes,
                        "node_capacity_mbps": capacity_mbps,
                        "load_ratio": load_ratio,
                        "overload": overload,
                        "shard_size_bytes": shard_size,
                        "large_shard_threshold_bytes": LARGE_SHARD_BYTES,
                        "large_shard": large_shard,
                        "duration_ms": duration_ms,
                        "origin_timeout_duration_threshold_ms": ORIGIN_TIMEOUT_DURATION_MS,
                        "long_origin_duration_support": long_duration,
                        "failure_adjacency_threshold_seconds": FAILURE_ADJACENCY_SECONDS,
                        "cluster_id": cluster["cluster_id"],
                        "cluster_size": len(cluster_events),
                        "cluster_start_time": format_timestamp(cluster_times[0]),
                        "cluster_end_time": format_timestamp(cluster_times[-1]),
                        "cluster_gap_seconds": cluster_gaps,
                        "adjacent_failure_event_ids": [
                            item["event_id"] for item in cluster_events
                        ],
                        "previous_failure_gap_seconds": previous_gap,
                        "next_failure_gap_seconds": next_gap,
                        "consecutive_failure_support": outage_supported,
                    },
                }
            )

    classifications.sort(
        key=lambda item: (item["failure_time_epoch"], int(item["source_seq"]))
    )
    return classifications


def build_conservation(
    record_count: int,
    normalized: list[dict],
    issues: list[dict],
    metrics: dict[str, dict],
    node_accounts: list[dict],
) -> dict:
    attributed = sum(1 for event in normalized if event["attribution_status"] == ATTRIBUTED)
    unattributed = record_count - attributed
    shard_access_total = sum(int(metric["access_count"]) for metric in metrics.values())
    node_access_total = sum(int(account["total_access_count"]) for account in node_accounts)
    origin_total = sum(int(metric["origin_count"]) for metric in metrics.values())

    violated_origin_shards = [
        metric["shard_id"]
        for metric in metrics.values()
        if int(metric["origin_count"]) > int(metric["access_count"])
    ]
    attributed_without_node = [
        event["event_id"]
        for event in normalized
        if event["attribution_status"] == ATTRIBUTED and not event.get("node_id")
    ]

    checks = [
        {
            "check_id": "source_records_equal_normalized_records",
            "name": "源事件记录数等于归一记录数",
            "expected": record_count,
            "actual": len(normalized),
            "passed": record_count == len(normalized),
        },
        {
            "check_id": "shard_access_total_equals_event_total",
            "name": "逐分片访问次数合计等于事件总数",
            "expected": record_count,
            "actual": shard_access_total,
            "passed": record_count == shard_access_total,
        },
        {
            "check_id": "attributed_events_equal_node_account_total",
            "name": "成功归一事件数等于节点账目访问量合计",
            "expected": attributed,
            "actual": node_access_total,
            "passed": attributed == node_access_total,
        },
        {
            "check_id": "unattributed_equals_issue_count",
            "name": "未归属事件数量等于归属缺失/冲突清单条数",
            "expected": unattributed,
            "actual": len(issues),
            "passed": unattributed == len(issues),
        },
        {
            "check_id": "each_attributed_event_has_one_node",
            "name": "每条成功归一事件恰好携带一个缓存节点",
            "expected": 0,
            "actual": len(attributed_without_node),
            "passed": not attributed_without_node,
            "violating_event_ids": attributed_without_node,
        },
        {
            "check_id": "origin_count_not_exceed_access_count",
            "name": "每个分片回源次数不超过访问次数",
            "expected": 0,
            "actual": len(violated_origin_shards),
            "passed": not violated_origin_shards,
            "violating_shard_ids": violated_origin_shards,
        },
    ]
    return {
        "passed": all(check["passed"] for check in checks),
        "checks": checks,
        "totals": {
            "event_record_count": record_count,
            "normalized_event_count": len(normalized),
            "attributed_event_count": attributed,
            "unattributed_event_count": unattributed,
            "attribution_issue_count": len(issues),
            "shard_access_total": shard_access_total,
            "node_access_total": node_access_total,
            "origin_event_count": origin_total,
        },
    }


def analyze_dataset(dataset: Dataset) -> dict:
    """Run the complete main processing chain on a Dataset."""
    normalized, issues = normalize_records(
        dataset.events, dataset.shards, dataset.jobs, dataset.nodes
    )
    metrics = compute_shard_metrics(normalized, dataset.shards)
    hot_ranking = build_hot_ranking(metrics)
    chain = build_attribution_chain(normalized)
    node_accounts = build_node_accounts(normalized, dataset.nodes)
    failures = classify_failures(normalized, dataset.nodes)
    conservation = build_conservation(
        len(dataset.events), normalized, issues, metrics, node_accounts
    )

    issue_code_counts: dict[str, int] = defaultdict(int)
    for issue in issues:
        for code in issue["issue_codes"]:
            issue_code_counts[code] += 1

    classification_counts = {"ORIGIN_TIMEOUT": 0, "NODE_UNREACHABLE": 0}
    for failure in failures:
        classification_counts[failure["classification"]] += 1

    input_dir = dataset.data_dir / "input" if dataset.data_dir else None
    return {
        "schema_version": "1.0.0",
        "kernel": "pathology-cache-kernel",
        "seed": dataset.seed,
        "input_files": {
            "events": str(input_dir / "events.jsonl") if input_dir else "events.jsonl",
            "shards": str(input_dir / "shards.json") if input_dir else "shards.json",
            "jobs": str(input_dir / "jobs.json") if input_dir else "jobs.json",
            "nodes": str(input_dir / "nodes.json") if input_dir else "nodes.json",
        },
        "policy": {
            "window_seconds": WINDOW_SECONDS,
            "load_window_seconds": LOAD_WINDOW_SECONDS,
            "failure_adjacency_seconds": FAILURE_ADJACENCY_SECONDS,
            "min_outage_cluster_size": MIN_OUTAGE_CLUSTER_SIZE,
            "hot_top_n": HOT_TOP_N,
            "cache_admission_bytes": CACHE_ADMISSION_BYTES,
            "large_shard_bytes": LARGE_SHARD_BYTES,
            "origin_timeout_duration_ms": ORIGIN_TIMEOUT_DURATION_MS,
            "route_rule": "storage_layer=EDGE_CACHE and size_bytes<=32MiB => HIT; otherwise ORIGIN",
            "ranking_rule": "origin_ratio descending, access_count descending, shard_id ascending",
        },
        "summary": {
            **conservation["totals"],
            "marker_conflict_count": sum(1 for event in normalized if event["marker_conflict"]),
            "issue_code_counts": dict(sorted(issue_code_counts.items())),
            "failure_candidate_count": len(failures),
            "origin_timeout_count": classification_counts[CLASS_ORIGIN_TIMEOUT],
            "node_unreachable_count": classification_counts[CLASS_NODE_UNREACHABLE],
            "hot_shard_count_top_n": HOT_TOP_N,
            "ranked_shard_count": len(hot_ranking),
            "node_account_count": len(node_accounts),
            "attribution_chain_count": len(chain),
        },
        "attribution_issues": issues,
        "normalized_events": normalized,
        "shard_metrics": sorted(metrics.values(), key=lambda metric: metric["shard_id"]),
        "hot_ranking": hot_ranking,
        "attribution_chain": chain,
        "node_accounts": node_accounts,
        "failure_classifications": failures,
        "conservation": conservation,
    }
