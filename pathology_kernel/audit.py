"""Independent attribution and aggregation audit.

This module deliberately reads the raw files and recomputes the chain with
plain loops instead of importing or calling the main pipeline.
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .policy import CACHE_ADMISSION_BYTES, normalize_route


def _read_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _read_raw_events(path: Path) -> list[dict]:
    events: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                events.append(json.loads(line))
    return events


def _independent_route(shard: dict | None) -> str | None:
    if shard is None:
        return None
    layer = str(shard.get("storage_layer", "")).strip().upper()
    size_bytes = int(shard.get("size_bytes", 0) or 0)
    if layer == "EDGE_CACHE" and size_bytes <= CACHE_ADMISSION_BYTES:
        return "HIT"
    return "ORIGIN"


def audit_directory(data_dir: str | Path, main_result: dict | None = None) -> dict:
    data_path = Path(data_dir)
    input_dir = data_path / "input"

    shards_document = _read_json(input_dir / "shards.json")
    jobs_document = _read_json(input_dir / "jobs.json")
    nodes_document = _read_json(input_dir / "nodes.json")
    raw_events = _read_raw_events(input_dir / "events.jsonl")

    shards = {str(item["shard_id"]): item for item in shards_document.get("shards", [])}
    jobs = {str(item["job_id"]): item for item in jobs_document.get("jobs", [])}
    nodes = {str(item["node_id"]): item for item in nodes_document.get("nodes", [])}

    shard_counts: dict[str, dict] = {
        shard_id: {
            "shard_id": shard_id,
            "access_count": 0,
            "attributed_access_count": 0,
            "hit_count": 0,
            "origin_count": 0,
            "marker_conflict_count": 0,
        }
        for shard_id in shards
    }
    chain_counts: dict[tuple[str, str, str], int] = defaultdict(int)
    node_counts: dict[str, int] = defaultdict(int)
    audit_issues: list[dict] = []
    seen_event_ids: set[str] = set()
    attributed_event_count = 0

    for source_seq, event in enumerate(raw_events, start=1):
        shard_id = event.get("shard_id")
        job_id = event.get("job_id")
        event_id = str(event.get("event_id") or f"UNKNOWN-EVENT-{source_seq}")
        shard_id_text = str(shard_id) if shard_id is not None else None
        job_id_text = str(job_id) if job_id is not None else None

        if shard_id_text is not None:
            row = shard_counts.setdefault(
                shard_id_text,
                {
                    "shard_id": shard_id_text,
                    "access_count": 0,
                    "attributed_access_count": 0,
                    "hit_count": 0,
                    "origin_count": 0,
                    "marker_conflict_count": 0,
                },
            )
            row["access_count"] += 1
            derived_route = _independent_route(shards.get(shard_id_text))
            if derived_route == "HIT":
                row["hit_count"] += 1
            elif derived_route == "ORIGIN":
                row["origin_count"] += 1
            reported_route = normalize_route(event.get("reported_route"))
            if derived_route and reported_route and reported_route != derived_route:
                row["marker_conflict_count"] += 1
        else:
            derived_route = None

        issue_codes: list[str] = []
        duplicate_of = None
        if event_id in seen_event_ids:
            issue_codes.append("duplicate_event_registration")
            duplicate_of = source_seq
        else:
            seen_event_ids.add(event_id)

        shard = shards.get(shard_id_text) if shard_id_text else None
        if shard_id_text is None:
            issue_codes.append("shard_id_missing")
        elif shard is None:
            issue_codes.append("shard_catalog_missing")

        job = jobs.get(job_id_text) if job_id_text else None
        if job_id_text is None:
            issue_codes.append("job_id_missing")
        elif job is None:
            issue_codes.append("job_record_missing")

        node_id = job.get("cache_node_id") if job is not None else None
        node_id_text = str(node_id) if node_id is not None else None
        if job is not None:
            if not node_id_text:
                issue_codes.append("job_node_assignment_missing")
            elif node_id_text not in nodes:
                issue_codes.append("node_ledger_missing")

        if not issue_codes:
            attributed_event_count += 1
            if shard_id_text is not None:
                shard_counts[shard_id_text]["attributed_access_count"] += 1
            chain_counts[(shard_id_text or "UNKNOWN_SHARD", job_id_text or "UNKNOWN_JOB", node_id_text or "UNKNOWN_NODE")] += 1
            node_counts[node_id_text or "UNKNOWN_NODE"] += 1
        else:
            audit_issues.append(
                {
                    "source_seq": source_seq,
                    "event_id": event_id,
                    "shard_id": shard_id_text,
                    "job_id": job_id_text,
                    "resolved_node_id": node_id_text,
                    "issue_codes": issue_codes,
                    "duplicate_of_source_seq": duplicate_of,
                }
            )

    shard_rows = sorted(shard_counts.values(), key=lambda row: row["shard_id"])
    chain_rows = [
        {
            "shard_id": key[0],
            "job_id": key[1],
            "node_id": key[2],
            "event_count": count,
        }
        for key, count in sorted(chain_counts.items())
    ]
    node_rows = [
        {"node_id": node_id, "access_count": count}
        for node_id, count in sorted(node_counts.items())
    ]

    total_events = len(raw_events)
    total_access = sum(row["access_count"] for row in shard_rows)
    total_origin = sum(row["origin_count"] for row in shard_rows)
    origin_violations = [
        row["shard_id"]
        for row in shard_rows
        if row["origin_count"] > row["access_count"]
    ]
    chain_total = sum(chain_counts.values())

    shard_comparisons: list[dict] = []
    chain_differences: list[dict] = []
    node_differences: list[dict] = []
    main_metrics: dict[str, dict] = {}
    main_chain_map: dict[tuple[str, str, str], int] = {}
    main_node_map: dict[str, int] = {}
    main_issue_count: int | None = None

    if main_result is not None:
        main_metrics = {item["shard_id"]: item for item in main_result.get("shard_metrics", [])}
        main_chain_map = {
            (item["shard_id"], item["job_id"], item["node_id"]): item["event_count"]
            for item in main_result.get("attribution_chain", [])
        }
        main_node_map = {
            item["node_id"]: int(item["total_access_count"])
            for item in main_result.get("node_accounts", [])
        }
        main_issue_count = len(main_result.get("attribution_issues", []))

        for row in shard_rows:
            main_metric = main_metrics.get(row["shard_id"])
            differences = []
            if main_metric is None:
                differences.append({"field": "shard_metric", "audit": row, "main": None})
            else:
                for field in (
                    "access_count",
                    "attributed_access_count",
                    "hit_count",
                    "origin_count",
                    "marker_conflict_count",
                ):
                    if row[field] != main_metric.get(field):
                        differences.append(
                            {
                                "field": field,
                                "audit_value": row[field],
                                "main_value": main_metric.get(field),
                            }
                        )
            shard_comparisons.append(
                {
                    "shard_id": row["shard_id"],
                    "passed": not differences,
                    "differences": differences,
                }
            )

        for key, audit_count in chain_counts.items():
            if main_chain_map.get(key) != audit_count:
                chain_differences.append(
                    {
                        "shard_id": key[0],
                        "job_id": key[1],
                        "node_id": key[2],
                        "audit_count": audit_count,
                        "main_count": main_chain_map.get(key),
                    }
                )
        for key, main_count in main_chain_map.items():
            if key not in chain_counts:
                chain_differences.append(
                    {
                        "shard_id": key[0],
                        "job_id": key[1],
                        "node_id": key[2],
                        "audit_count": 0,
                        "main_count": main_count,
                    }
                )

        for node_id, audit_count in node_counts.items():
            if main_node_map.get(node_id) != audit_count:
                node_differences.append(
                    {
                        "node_id": node_id,
                        "audit_count": audit_count,
                        "main_count": main_node_map.get(node_id),
                    }
                )
        for node_id, main_count in main_node_map.items():
            if node_id not in node_counts and main_count != 0:
                node_differences.append(
                    {
                        "node_id": node_id,
                        "audit_count": 0,
                        "main_count": main_count,
                    }
                )

    shard_counts_match = all(item["passed"] for item in shard_comparisons) if main_result else None
    chain_matches = not chain_differences if main_result else None
    node_matches = not node_differences if main_result else None
    issue_count_matches = (
        main_issue_count == len(audit_issues) if main_issue_count is not None else None
    )

    conservation_checks = [
        {
            "check_id": "access_total_equals_event_total",
            "name": "访问次数合计等于事件总数",
            "expected": total_events,
            "actual": total_access,
            "passed": total_events == total_access,
        },
        {
            "check_id": "origin_count_not_exceed_access",
            "name": "回源次数不超过访问次数",
            "expected": 0,
            "actual": len(origin_violations),
            "passed": not origin_violations,
            "violating_shard_ids": origin_violations,
        },
        {
            "check_id": "attributed_total_equals_chain_total",
            "name": "成功归属事件数等于独立归属链计数合计",
            "expected": attributed_event_count,
            "actual": chain_total,
            "passed": attributed_event_count == chain_total,
        },
        {
            "check_id": "audit_issue_count_matches_main",
            "name": "独立审计问题条数与主流程一致",
            "expected": main_issue_count if main_issue_count is not None else len(audit_issues),
            "actual": len(audit_issues),
            "passed": issue_count_matches if issue_count_matches is not None else True,
        },
    ]
    audit_passed = all(check["passed"] for check in conservation_checks)
    if main_result is not None:
        audit_passed = audit_passed and bool(
            shard_counts_match and chain_matches and node_matches and issue_count_matches
        )

    conclusion = (
        f"守恒检查{'通过' if audit_passed else '未通过'}："
        f"访问次数合计 {total_access} == 事件总数 {total_events}；"
        f"回源次数合计 {total_origin} <= 访问次数合计 {total_access}；"
        f"独立归属链合计 {chain_total} == 成功归属事件 {attributed_event_count}。"
    )

    return {
        "audit_method": "independent_stdlib_recompute_from_raw_files",
        "passed": audit_passed,
        "conclusion": conclusion,
        "event_total": total_events,
        "shard_access_total": total_access,
        "origin_total": total_origin,
        "attributed_event_count": attributed_event_count,
        "audit_issue_count": len(audit_issues),
        "shard_counts": shard_rows,
        "attribution_chain": chain_rows,
        "node_totals": node_rows,
        "audit_issues": audit_issues,
        "conservation_checks": conservation_checks,
        "comparison_to_main": {
            "shard_counts_match": shard_counts_match,
            "chain_matches": chain_matches,
            "node_accounts_match": node_matches,
            "issue_count_matches": issue_count_matches,
            "shard_comparisons": shard_comparisons,
            "chain_differences": chain_differences,
            "node_differences": node_differences,
        },
    }
