"""Physical planning, predicate sharing analysis and stage parallelism."""

from __future__ import annotations
import hashlib
import math
import statistics
from typing import Any

from .predicate import (
    clause_kind,
    clause_signature,
    canonical_clause,
    intervals_overlap,
    iter_clauses,
    merge_or,
    parse_datetime,
)
from .storage import SOURCE_SPECS, discover_partitions, read_json

TICKS_PER_LOGICAL_ROW = 200
DEFAULT_SCAN_TARGET_ROWS = 800
DEFAULT_AGG_TARGET_ROWS = 500
MAX_AGG_BUCKETS = 12


def load_batch(root: str) -> dict[str, Any]:
    batch = read_json(f"{root}/queries.json")
    if "queries" not in batch or not isinstance(batch["queries"], list):
        raise ValueError("queries.json must contain a queries list")
    return batch


def _annotate_source(plans: list[dict[str, Any]], source: str, predicate_key: str) -> None:
    membership: dict[str, set[str]] = {}
    signatures: dict[str, str] = {}
    for plan in plans:
        for clause in iter_clauses(plan[predicate_key]):
            signature = clause_signature(clause)
            signatures[signature] = clause.get("field", "")
            membership.setdefault(signature, set()).add(plan["query_id"])

    for plan in plans:
        annotations: list[dict[str, Any]] = []
        shared_ids: list[str] = []
        unique_count = 0
        for clause in iter_clauses(plan[predicate_key]):
            signature = clause_signature(clause)
            sharing_query_ids = sorted(membership[signature])
            shared = len(sharing_query_ids) >= 2
            kind = clause_kind(clause, {SOURCE_SPECS[source]["time_field"]})
            item = {
                "clause_id": f"C-{signature}",
                "signature": signature,
                "kind": kind,
                "clause": clause,
                "shared": shared,
                "sharing_query_ids": sharing_query_ids,
            }
            annotations.append(item)
            if shared:
                shared_ids.append(f"C-{signature}")
            else:
                unique_count += 1
        plan[f"{source}_clause_annotations"] = annotations
        plan[f"{source}_shared_clause_ids"] = sorted(set(shared_ids))
        plan[f"{source}_unique_clause_count"] = unique_count


def build_plan_bundle(batch: dict[str, Any]) -> dict[str, Any]:
    plans = [dict(query) for query in batch["queries"]]
    _annotate_source(plans, "telemetry", "telemetry_predicate")
    _annotate_source(plans, "opening", "opening_predicate")

    shared_plans: dict[str, Any] = {}
    for source in ("telemetry", "opening"):
        predicate_key = f"{source}_predicate"
        projected_union: list[str] = []
        for column in SOURCE_SPECS[source]["columns"]:
            if any(column in query.get(f"{source}_projection", []) for query in plans):
                projected_union.append(column)
        extra_columns = sorted(
            {
                column
                for query in plans
                for column in query.get(f"{source}_projection", [])
                if column not in SOURCE_SPECS[source]["columns"]
            }
        )
        projected_union.extend(extra_columns)

        shared_signatures = sorted(
            {
                annotation["signature"]
                for plan in plans
                for annotation in plan[f"{source}_clause_annotations"]
                if annotation["shared"]
            }
        )
        shared_plans[source] = {
            "operator_id": f"SharedScan{source.capitalize()}",
            "source": source,
            "read_once": True,
            "merge_strategy": "disjunction_of_each_query_complete_predicate",
            "merged_predicate": merge_or([plan[predicate_key] for plan in plans]),
            "projection_columns": projected_union,
            "query_count": len(plans),
            "shared_clause_signatures": shared_signatures,
            "shared_clause_count": len(shared_signatures),
            "safety_boundary": (
                "The merged predicate is only a candidate superset. Every output row is "
                "routed again through each query's complete original predicate."
            ),
        }

    sharing_report = build_sharing_report(plans)
    return {
        "batch_id": batch.get("batch_id"),
        "query_count": len(plans),
        "plans": plans,
        "shared_plans": shared_plans,
        "sharing_report": sharing_report,
    }


def _overlap_evidence(left: dict[str, Any], right: dict[str, Any], kind: str) -> dict[str, Any] | None:
    lc = left["clause"]
    rc = right["clause"]
    if kind == "time_window":
        from .predicate import clause_interval

        li = clause_interval(lc)
        ri = clause_interval(rc)
        if li and ri and intervals_overlap(li, ri):
            return {"dimension": kind, "left": lc.get("value"), "right": rc.get("value"), "overlap": "interval"}
        return None
    if kind in {"station_group", "alarm_code"}:
        from .predicate import clause_value_set

        ls = clause_value_set(lc)
        rs = clause_value_set(rc)
        if ls is not None and rs is not None and ls & rs:
            return {
                "dimension": kind,
                "shared_values": sorted(ls & rs),
                "left_values": sorted(ls),
                "right_values": sorted(rs),
            }
    return None


def build_sharing_report(plans: list[dict[str, Any]]) -> dict[str, Any]:
    exact_groups: list[dict[str, Any]] = []
    overlap_edges: list[dict[str, Any]] = []
    intersection_groups: list[dict[str, Any]] = []

    for source in ("telemetry", "opening"):
        signature_map: dict[str, dict[str, Any]] = {}
        for plan in plans:
            for annotation in plan[f"{source}_clause_annotations"]:
                signature = annotation["signature"]
                entry = signature_map.setdefault(
                    signature,
                    {
                        "source": source,
                        "kind": annotation["kind"],
                        "clause": annotation["clause"],
                        "query_ids": [],
                    },
                )
                if plan["query_id"] not in entry["query_ids"]:
                    entry["query_ids"].append(plan["query_id"])
        for entry in sorted(
            signature_map.values(),
            key=lambda item: (item["source"], item["kind"], canonical_clause(item["clause"])),
        ):
            if len(entry["query_ids"]) >= 2:
                exact_groups.append(entry)

        for kind in ("time_window", "station_group", "alarm_code", "confirmation_status"):
            occurrences = [
                (plan["query_id"], annotation)
                for plan in plans
                for annotation in plan[f"{source}_clause_annotations"]
                if annotation["kind"] == kind
            ]
            parent = {query_id: query_id for query_id, _ in occurrences}

            def find(item: str) -> str:
                while parent[item] != item:
                    parent[item] = parent[parent[item]]
                    item = parent[item]
                return item

            def union(left: str, right: str) -> None:
                left_root = find(left)
                right_root = find(right)
                if left_root != right_root:
                    parent[right_root] = left_root

            for index, (left_qid, left_ann) in enumerate(occurrences):
                for right_qid, right_ann in occurrences[index + 1 :]:
                    evidence = _overlap_evidence(left_ann, right_ann, kind)
                    if evidence:
                        overlap_edges.append(
                            {
                                "source": source,
                                "left_query_id": left_qid,
                                "right_query_id": right_qid,
                                **evidence,
                            }
                        )
                        union(left_qid, right_qid)

            components: dict[str, list[str]] = {}
            for query_id, _ in occurrences:
                root = find(query_id)
                components.setdefault(root, []).append(query_id)
            for query_ids in components.values():
                unique_qids = sorted(set(query_ids))
                if len(unique_qids) >= 2:
                    group_edges = [
                        edge
                        for edge in overlap_edges
                        if edge["source"] == source
                        and edge["dimension"] == kind
                        and edge["left_query_id"] in unique_qids
                        and edge["right_query_id"] in unique_qids
                    ]
                    intersection_groups.append(
                        {
                            "source": source,
                            "dimension": kind,
                            "query_ids": unique_qids,
                            "edge_count": len(group_edges),
                            "evidence": group_edges[:20],
                        }
                    )

    total_occurrences = sum(
        len(plan[f"{source}_clause_annotations"])
        for plan in plans
        for source in ("telemetry", "opening")
    )
    shared_occurrences = sum(
        1
        for plan in plans
        for source in ("telemetry", "opening")
        for annotation in plan[f"{source}_clause_annotations"]
        if annotation["shared"]
    )
    distinct_signatures = len(
        {
            annotation["signature"]
            for plan in plans
            for source in ("telemetry", "opening")
            for annotation in plan[f"{source}_clause_annotations"]
        }
    )
    return {
        "exact_shared_clause_groups": exact_groups,
        "overlap_edges": overlap_edges,
        "intersection_groups": intersection_groups,
        "clause_occurrences": total_occurrences,
        "shared_clause_occurrences": shared_occurrences,
        "distinct_clause_signatures": distinct_signatures,
        "predicate_fragment_reuse_ratio": round(shared_occurrences / total_occurrences, 4)
        if total_occurrences
        else 0.0,
    }


def load_catalog(root: str) -> dict[str, Any]:
    index_path = f"{root}/partition_index.json"
    try:
        catalog = read_json(index_path)
        if "sources" in catalog:
            return catalog
    except FileNotFoundError:
        pass
    catalog = {"batch_id": "ad-hoc", "seed": None, "corrupt": False, "sources": {}}
    for source in ("telemetry", "opening"):
        partitions = [partition.to_dict() for partition in discover_partitions(root, source)]
        catalog["sources"][source] = {
            "partition_count": len(partitions),
            "total_rows": sum(item["row_count"] for item in partitions),
            "partitions": partitions,
        }
    return catalog


def duration_for_rows(rows: int, ticks_per_row: int = TICKS_PER_LOGICAL_ROW) -> int:
    return max(1, math.ceil(max(0, rows) / ticks_per_row))


def _skew_analysis(
    partitions: list[dict[str, Any]], target_rows: int, slots: int, source: str
) -> list[dict[str, Any]]:
    counts = [partition["row_count"] for partition in partitions if partition["row_count"] > 0]
    if not counts:
        return []
    median = statistics.median(counts)
    result = []
    for partition in sorted(partitions, key=lambda item: item["row_count"], reverse=True):
        ratio = partition["row_count"] / median if median else 0
        if partition["row_count"] >= max(500, target_rows) or ratio >= 3:
            recommended = max(1, math.ceil(partition["row_count"] / target_rows))
            max_station = max(partition["station_counts"].values(), default=0)
            max_station_id = max(
                partition["station_counts"], key=lambda key: partition["station_counts"][key], default=None
            )
            result.append(
                {
                    "source": source,
                    "partition_id": partition["partition_id"],
                    "partition_ref": partition["partition_ref"],
                    "row_count": partition["row_count"],
                    "median_partition_rows": median,
                    "skew_ratio_vs_median": round(ratio, 2),
                    "station_cardinality": partition["station_cardinality"],
                    "largest_station_id": max_station_id,
                    "largest_station_rows": max_station,
                    "target_rows_per_task": target_rows,
                    "recommended_scan_split_count": recommended,
                    "physical_split_count": len(partition["splits"]),
                    "effective_slot_parallelism": min(slots, recommended),
                    "rationale": (
                        f"该分区 {partition['row_count']} 行，约为中位数 {median:.0f} 行的 {ratio:.1f} 倍；"
                        f"按每任务约 {target_rows} 行拆为 {recommended} 个扫描任务，"
                        f"使单个任务负载与槽位耗时可控；闸站基数为 {partition['station_cardinality']}，"
                        "shuffle 仍按查询/闸站/时间窗分组键哈希，避免单闸站分组直接绑定到一个任务。"
                    ),
                }
            )
    return result


def build_scan_tasks(catalog: dict[str, Any], slots: int, target_rows: int) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tasks: list[dict[str, Any]] = []
    stage_summaries: list[dict[str, Any]] = []
    skew_reports: list[dict[str, Any]] = []

    for source in ("telemetry", "opening"):
        source_catalog = catalog["sources"][source]
        partitions = source_catalog["partitions"]
        stage_id = f"STAGE_SCAN_{source.upper()}"
        source_tasks: list[dict[str, Any]] = []
        for partition in partitions:
            for split in partition["splits"]:
                split_rows = int(split["row_count"])
                if split_rows <= target_rows:
                    ranges = [(0, split_rows)]
                else:
                    split_count = math.ceil(split_rows / target_rows)
                    step = math.ceil(split_rows / split_count)
                    ranges = [
                        (start, min(split_rows, start + step))
                        for start in range(0, split_rows, step)
                    ]
                for range_index, (row_start, row_end) in enumerate(ranges):
                    suffix = split["split_id"] if len(ranges) == 1 else f"{split['split_id']}-r{range_index:02d}"
                    load_rows = row_end - row_start
                    task_id = f"SCAN_{source.upper()}:{partition['partition_id']}:{suffix}"
                    source_tasks.append(
                        {
                            "task_id": task_id,
                            "stage_id": stage_id,
                            "stage_name": f"共享扫描-{SOURCE_SPECS[source]['label']}",
                            "kind": f"scan_{source}",
                            "source": source,
                            "partition_id": partition["partition_id"],
                            "partition_ref": partition["partition_ref"],
                            "split_id": suffix,
                            "file_path": split["path"],
                            "row_start": row_start,
                            "row_end": row_end,
                            "load_rows": load_rows,
                            "duration_units": duration_for_rows(load_rows),
                            "slots_required": 1,
                            "query_ids": [],
                        }
                    )
        tasks.extend(source_tasks)
        skew_reports.extend(_skew_analysis(partitions, target_rows, slots, source))
        total_load = sum(task["load_rows"] for task in source_tasks)
        stage_summaries.append(
            {
                "stage_id": stage_id,
                "stage_name": f"共享扫描-{SOURCE_SPECS[source]['label']}",
                "stage_kind": "scan",
                "source": source,
                "depends_on": [],
                "shuffle_boundary_after": False,
                "task_count": len(source_tasks),
                "load_rows": total_load,
                "planned_parallelism": len(source_tasks),
                "effective_slot_parallelism": min(slots, len(source_tasks)),
                "duration_estimate_units": max(task["duration_units"] for task in source_tasks) if source_tasks else 0,
                "parallelism_basis": (
                    f"每个 CSV split/行段一个扫描任务；目标 {target_rows} 行/任务，"
                    f"执行器 {slots} 槽位限制实际并发。"
                ),
                "skew_partitions": [item for item in skew_reports if item["source"] == source],
            }
        )

    return tasks, stage_summaries


def stable_bucket(key: str, bucket_count: int) -> int:
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % bucket_count


def build_agg_tasks(
    routed_rows: list[dict[str, Any]],
    source: str,
    slots: int,
    target_rows: int = DEFAULT_AGG_TARGET_ROWS,
) -> list[dict[str, Any]]:
    if not routed_rows:
        bucket_count = 1
        buckets: dict[int, list[dict[str, Any]]] = {0: []}
    else:
        bucket_count = max(1, min(MAX_AGG_BUCKETS, math.ceil(len(routed_rows) / target_rows)))
        buckets = {bucket: [] for bucket in range(bucket_count)}
        for item in routed_rows:
            group_key = f"{item['query_id']}|{item['station_id']}|{item['window_id']}"
            bucket = stable_bucket(group_key, bucket_count)
            item["shuffle_bucket"] = bucket
            buckets[bucket].append(item)

    stage_id = f"STAGE_AGG_{source.upper()}"
    tasks = []
    for bucket in range(bucket_count):
        rows = buckets[bucket]
        query_ids = sorted({item["query_id"] for item in rows})
        group_keys = sorted({(item["query_id"], item["station_id"], item["window_id"]) for item in rows})
        task_id = f"AGG_{source.upper()}:BUCKET-{bucket:02d}"
        tasks.append(
            {
                "task_id": task_id,
                "stage_id": stage_id,
                "stage_name": f"Shuffle聚合-{SOURCE_SPECS[source]['label']}",
                "kind": f"agg_{source}",
                "source": source,
                "bucket": bucket,
                "partition_id": None,
                "split_id": f"shuffle-bucket-{bucket:02d}",
                "load_rows": len(rows),
                "duration_units": duration_for_rows(min(len(rows), target_rows * 2) or 1),
                "slots_required": 1,
                "query_ids": query_ids,
                "group_key_count": len(group_keys),
                "routed_rows": rows,
            }
        )
    return tasks


def agg_stage_summary(source: str, tasks: list[dict[str, Any]], slots: int) -> dict[str, Any]:
    return {
        "stage_id": f"STAGE_AGG_{source.upper()}",
        "stage_name": f"Shuffle聚合-{SOURCE_SPECS[source]['label']}",
        "stage_kind": "aggregate",
        "source": source,
        "depends_on": [f"STAGE_SCAN_{source.upper()}"],
        "shuffle_boundary_after": True,
        "task_count": len(tasks),
        "load_rows": sum(task["load_rows"] for task in tasks),
        "planned_parallelism": len(tasks),
        "effective_slot_parallelism": min(slots, len(tasks)),
        "duration_estimate_units": max((task["duration_units"] for task in tasks), default=0),
        "parallelism_basis": (
            "共享扫描输出先按查询完整谓词分流，再按 (query_id, station_id, window_id) "
            "稳定哈希进入 shuffle bucket；bucket 数按分流行数/目标聚合行数估算，"
            "槽位上限决定同时运行的 bucket 数。"
        ),
    }


def query_touches_partition(query: dict[str, Any], source: str, partition: dict[str, Any]) -> bool:
    window = query["window"]
    try:
        partition_start = parse_datetime(partition["start_time"])
        partition_end = parse_datetime(partition["end_time"])
        window_start = parse_datetime(window["start"])
        window_end = parse_datetime(window["end"])
        # Hour partitions are half-open buckets [start, end). A query starting at the
        # next boundary must not be attributed to the preceding hour's bad split.
        time_hit = partition_start <= window_end and partition_end > window_start
    except Exception:
        time_hit = True
    station_hit = bool(set(query.get("station_ids", [])) & set(partition.get("station_ids", [])))
    return time_hit and station_hit


def attribute_partition(
    plans: list[dict[str, Any]],
    source: str,
    partition: dict[str, Any],
    incident_station_ids: list[str] | None = None,
) -> list[str]:
    attribution_partition = dict(partition)
    if incident_station_ids:
        attribution_partition["station_ids"] = sorted(set(incident_station_ids) & set(partition.get("station_ids", incident_station_ids)))
        if not attribution_partition["station_ids"]:
            attribution_partition["station_ids"] = sorted(set(incident_station_ids))
    return [
        plan["query_id"]
        for plan in plans
        if query_touches_partition(plan, source, attribution_partition)
    ]
