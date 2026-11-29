"""失效前后基准比对、依赖反向推导校验与缓存完整性检查。"""

from db import RESULT_COLUMNS, source_query
from query_cache import (
    brute_force_facility_keys,
    brute_force_ticket_keys,
    parse_cache_key,
)


def recompute_baseline(conn, cache_key):
    building, facility_type, start, end = parse_cache_key(cache_key)
    return source_query(conn, building, facility_type, start, end)


def first_difference(expected_rows, actual_rows, fields=None):
    fields = fields or RESULT_COLUMNS
    if len(expected_rows) != len(actual_rows):
        return {
            "field": "__row_count__",
            "expected": len(expected_rows),
            "actual": len(actual_rows),
            "ticket_id": None,
        }
    for index, (expected, actual) in enumerate(zip(expected_rows, actual_rows)):
        for field in fields:
            if expected.get(field) != actual.get(field):
                return {
                    "field": field,
                    "expected": expected.get(field),
                    "actual": actual.get(field),
                    "ticket_id": expected.get("ticket_id"),
                    "row_index": index,
                }
    return None


def assert_equal_results(cache_key, expected_rows, actual_rows, fields=None):
    difference = first_difference(expected_rows, actual_rows, fields)
    if difference is not None:
        raise AssertionError(f"查询键 {cache_key} 字段不一致: {difference}")


def check_ticket_invalidation_set(active_rows, event, affected_keys, indexed_keys):
    brute_force = brute_force_ticket_keys(active_rows, event["ticket_id"])
    actual = set(affected_keys)
    if brute_force != actual:
        raise AssertionError(
            f"状态事件 {event['event_id']} 失效集合不一致: "
            f"依赖索引 {sorted(actual)} vs 全量推导 {sorted(brute_force)}"
        )
    indexed = set(indexed_keys)
    if indexed != brute_force:
        raise AssertionError(
            f"状态事件 {event['event_id']} 反向索引不一致: "
            f"{sorted(indexed)} vs {sorted(brute_force)}"
        )
    return {"brute_force": sorted(brute_force), "index": sorted(actual)}


def check_facility_invalidation_set(
    active_rows, event, affected_keys, indexed_keys
):
    brute_force = brute_force_facility_keys(
        active_rows, event["facility_id"], event["old_version"]
    )
    actual = set(affected_keys)
    if brute_force != actual:
        raise AssertionError(
            f"台账事件 {event['event_id']} 失效集合不一致: "
            f"依赖索引 {sorted(actual)} vs 全量推导 {sorted(brute_force)}"
        )
    indexed = set(indexed_keys)
    if indexed != brute_force:
        raise AssertionError(
            f"台账事件 {event['event_id']} 反向索引不一致: "
            f"{sorted(indexed)} vs {sorted(brute_force)}"
        )
    return {"brute_force": sorted(brute_force), "index": sorted(actual)}


def check_cache_index_integrity(cache):
    entry_keys = set(cache.list_keys())
    dep_ticket_keys = {
        row["cache_key"]
        for row in cache.conn.execute(
            "SELECT DISTINCT cache_key FROM cache_dep_ticket"
        ).fetchall()
    }
    dep_facility_keys = {
        row["cache_key"]
        for row in cache.conn.execute(
            "SELECT DISTINCT cache_key FROM cache_dep_facility"
        ).fetchall()
    }
    orphan_ticket = dep_ticket_keys - entry_keys
    orphan_facility = dep_facility_keys - entry_keys
    if orphan_ticket or orphan_facility:
        raise AssertionError(
            f"依赖索引存在孤儿条目: 工单 {sorted(orphan_ticket)}, "
            f"设施 {sorted(orphan_facility)}"
        )
    for cache_key in entry_keys:
        entry = cache.get_entry(cache_key)
        ticket_ids, facility_versions = cache.dependencies_for(cache_key)
        expected_tickets = sorted({row["ticket_id"] for row in entry["rows"]})
        expected_facilities = sorted(
            {(row["facility_id"], row["ledger_version"]) for row in entry["rows"]}
        )
        if ticket_ids != expected_tickets:
            raise AssertionError(
                f"{cache_key} 工单依赖不一致: {ticket_ids} vs {expected_tickets}"
            )
        if facility_versions != expected_facilities:
            raise AssertionError(
                f"{cache_key} 设施版本依赖不一致: "
                f"{facility_versions} vs {expected_facilities}"
            )
    return {
        "entry_count": len(entry_keys),
        "ticket_dep_keys": len(dep_ticket_keys),
        "facility_dep_keys": len(dep_facility_keys),
    }


def check_capacity(cache):
    if cache.size() > cache.capacity:
        raise AssertionError(
            f"缓存容量超限: {cache.size()} > {cache.capacity}"
        )


def difference_report(expected_rows, actual_rows):
    difference = first_difference(expected_rows, actual_rows)
    if difference is None:
        return None
    return difference
