from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .models import format_date, parse_date
from .store import SnapshotStore


def _coverage_gaps(
    coverage_start: date,
    coverage_end: date,
    query_start: date,
    query_end: date,
) -> list[dict[str, str]]:
    gaps: list[dict[str, str]] = []
    if coverage_start > query_start:
        first_end = min(query_end, coverage_start - timedelta(days=1))
        if query_start <= first_end:
            gaps.append({"start": format_date(query_start), "end": format_date(first_end)})
    if coverage_end < query_end:
        last_start = max(query_start, coverage_end + timedelta(days=1))
        if last_start <= query_end:
            gaps.append({"start": format_date(last_start), "end": format_date(query_end)})
    gaps.sort(key=lambda item: item["start"])
    return gaps


def _candidate_view(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "org_id": entry["org_id"],
        "instance_id": entry["source_instance_id"],
        "version": entry["source_version"],
        "coverage": entry.get("source_coverage"),
        "route_kind": entry["route_kind"],
        "judged_at": entry.get("judged_at"),
        "fallback": entry.get("fallback"),
        "routing_basis": entry.get("routing_basis"),
    }


def query_catalog(
    db_path: str | Path,
    query_start: date | str,
    query_end: date | str,
    directory_version: int,
    *,
    org_id: str | None = None,
) -> dict[str, Any]:
    start = parse_date(query_start)
    end = parse_date(query_end)
    if start > end:
        raise ValueError("查询时间段起点不得晚于终点")

    with SnapshotStore(db_path) as store:
        snapshot = store.snapshot_at(directory_version, org_id=org_id)
        if snapshot is None:
            return {
                "status": "invalid_directory_version",
                "hit": False,
                "query": {"start": format_date(start), "end": format_date(end)},
                "directory_version": directory_version,
                "message": "请求的目录版本不存在；不会回退到更新或更旧的快照",
                "candidates": [],
                "missing_coverage": [],
            }

        entries = list(snapshot["entries"].values())
        if org_id is not None and not entries:
            # The version exists, but this institution has no row. Treat it as
            # an explicit no-available-entry result at that exact version.
            return {
                "status": "no_available_entry",
                "hit": False,
                "query": {"start": format_date(start), "end": format_date(end)},
                "directory_version": directory_version,
                "logical_time": snapshot["logical_time"],
                "message": "该机构在此目录版本中没有快照入口",
                "candidates": [],
                "missing_coverage": [],
            }

        candidates = []
        for entry in entries:
            if not entry.get("available") or entry.get("source_coverage") is None:
                continue
            coverage = entry["source_coverage"]
            cov_start = parse_date(coverage["start"])
            cov_end = parse_date(coverage["end"])
            covers = cov_start <= start and cov_end >= end
            candidate = _candidate_view(entry)
            candidate["covers_query"] = covers
            candidate["gaps"] = [] if covers else _coverage_gaps(cov_start, cov_end, start, end)
            candidates.append(candidate)

        covering = [item for item in candidates if item["covers_query"]]
        covering.sort(key=lambda item: (-int(item["version"]), str(item["instance_id"])))
        candidates.sort(key=lambda item: (-int(item["version"]), str(item["instance_id"])))
        missing = [
            {
                "org_id": item["org_id"],
                "instance_id": item["instance_id"],
                "version": item["version"],
                "coverage": item["coverage"],
                "gaps": item["gaps"],
            }
            for item in candidates
            if not item["covers_query"]
        ]
        routed = covering[0] if covering else None
        return {
            "status": "hit" if routed is not None else "miss",
            "hit": routed is not None,
            "query": {"start": format_date(start), "end": format_date(end)},
            "directory_version": directory_version,
            "logical_time": snapshot["logical_time"],
            "routed_entry": routed,
            "candidates": candidates,
            "missing_coverage": missing,
            "message": (
                "已按目录版本选择覆盖完整查询段且版本最高的入口"
                if routed is not None
                else (
                    "没有可见入口完整覆盖查询时间段"
                    if candidates
                    else "该目录版本没有可用入口"
                )
            ),
        }
