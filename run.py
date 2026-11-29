"""主流程：装载样本 -> 读缓存查询 -> 精确失效 -> 基准核对 -> 淘汰 -> 重启载入。"""

import json
import os

from db import (
    apply_facility_event,
    apply_status_event,
    building_counts,
    bulk_load,
    connect,
    init_schema,
    load_jsonl,
    reset_database,
)
from query_cache import (
    QueryCache,
    eviction_count,
    invalidation_summary,
    make_cache_key,
    record_stat,
    snapshot_active_rows,
    stats_by_dimension,
)
from verify import (
    assert_equal_results,
    check_cache_index_integrity,
    check_capacity,
    check_facility_invalidation_set,
    check_ticket_invalidation_set,
    difference_report,
    recompute_baseline,
)


def load_config(config_path="config.json"):
    with open(config_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def dispatch(cache, request, expected_source=None):
    result = cache.get_or_load(
        request["building"],
        request["facility_type"],
        request["time_start"],
        request["time_end"],
        request["request_time"],
    )
    if expected_source is not None and result["source"] != expected_source:
        raise AssertionError(
            f"请求 {request['request_id']} 期望 {expected_source} "
            f"实际 {result['source']}"
        )
    record_stat(
        cache.conn, request["building"], request["facility_type"], result["source"]
    )
    return result


def request_from_key(cache_key, request_time, request_id):
    building, facility_type, start, end = cache_key.split("|")
    return {
        "request_id": request_id,
        "building": building,
        "facility_type": facility_type,
        "time_start": int(start),
        "time_end": int(end),
        "request_time": request_time,
    }


def canonical_dump(conn):
    tables = [
        "facility",
        "ticket",
        "cache_entry",
        "cache_dep_ticket",
        "cache_dep_facility",
        "query_stat",
        "invalidation_log",
        "eviction_log",
    ]
    dump = {}
    for table in tables:
        cols = [
            row["name"]
            for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
        ]
        rows = conn.execute(
            f"SELECT * FROM {table} ORDER BY {', '.join(cols)}"
        ).fetchall()
        dump[table] = [dict(row) for row in rows]
    return dump


def run_pipeline(cfg, db_path):
    reset_database(db_path)
    conn = connect(db_path)
    init_schema(conn)

    data_dir = cfg["data_dir"]
    facilities = load_jsonl(os.path.join(data_dir, "facilities.jsonl"))
    tickets = load_jsonl(os.path.join(data_dir, "tickets.jsonl"))
    status_events = load_jsonl(os.path.join(data_dir, "events_status.jsonl"))
    facility_events = load_jsonl(os.path.join(data_dir, "events_facility.jsonl"))
    queries = load_jsonl(os.path.join(data_dir, "queries.jsonl"))

    bulk_load(conn, facilities, tickets)
    counts = building_counts(conn)
    print("== 1. 数据装载 ==")
    print(f"设施表装载 {len(facilities)} 条, 工单表装载 {len(tickets)} 条")
    print(f"按楼栋分组计数: {json.dumps(counts, ensure_ascii=False, sort_keys=True)}")

    cache = QueryCache(conn, cfg["cache_capacity"])

    print("== 2. 首轮查询（回源/命中/淘汰） ==")
    phase1 = {"hit": 0, "source": 0}
    for request in queries:
        cache_key = make_cache_key(
            request["building"],
            request["facility_type"],
            request["time_start"],
            request["time_end"],
        )
        expected = "hit" if cache.get_entry(cache_key) is not None else "source"
        result = dispatch(cache, request, expected_source=expected)
        baseline = recompute_baseline(conn, result["cache_key"])
        assert_equal_results(result["cache_key"], baseline, result["rows"])
        phase1[result["source"]] += 1
        check_capacity(cache)
    integrity = check_cache_index_integrity(cache)
    print(
        f"请求 {len(queries)} 次: 回源 {phase1['source']} 次, "
        f"命中 {phase1['hit']} 次; 当前缓存条目 {cache.size()} 条"
    )

    print("== 3. 失效事件与逐字段基准核对 ==")
    events = sorted(
        [("status", event) for event in status_events]
        + [("facility", event) for event in facility_events],
        key=lambda item: (item[1]["event_time"], item[1]["event_id"]),
    )
    event_reports = []
    clock = 400
    for event_kind, event in events:
        clock += 10
        before_snapshot = snapshot_active_rows(cache)
        before_keys = set(before_snapshot)
        if event_kind == "status":
            expected_affected = sorted(
                cache.ticket_index_keys(event["ticket_id"])
            )
            apply_status_event(conn, event)
            affected = cache.invalidate_by_ticket(event)
            check_ticket_invalidation_set(
                before_snapshot, event, affected, expected_affected
            )
            reason = "ticket_status"
        else:
            expected_affected = sorted(
                cache.facility_index_keys(
                    event["facility_id"], event["old_version"]
                )
            )
            apply_facility_event(conn, event)
            affected = cache.invalidate_by_facility(event)
            check_facility_invalidation_set(
                before_snapshot, event, affected, expected_affected
            )
            reason = "facility_ledger"
        if sorted(affected) != expected_affected:
            raise AssertionError(
                f"事件 {event['event_id']} 实际失效集合 {sorted(affected)} "
                f"与索引预判 {expected_affected} 不一致"
            )

        first_diff = None
        for cache_key in affected:
            old_rows = before_snapshot[cache_key]
            new_baseline = recompute_baseline(conn, cache_key)
            diff = difference_report(old_rows, new_baseline)
            if first_diff is None and diff is not None:
                first_diff = {"cache_key": cache_key, **diff}
            reload_request = request_from_key(cache_key, clock, event["event_id"])
            reloaded = dispatch(cache, reload_request, expected_source="source")
            assert_equal_results(cache_key, new_baseline, reloaded["rows"])
            again = dispatch(
                cache,
                request_from_key(cache_key, clock + 1, event["event_id"] + "R"),
                expected_source="hit",
            )
            assert_equal_results(cache_key, new_baseline, again["rows"])

        unaffected = sorted(before_keys - set(affected))
        for cache_key in unaffected:
            hit_result = dispatch(
                cache,
                request_from_key(cache_key, clock + 2, event["event_id"] + "U"),
                expected_source="hit",
            )
            assert_equal_results(
                cache_key,
                recompute_baseline(conn, cache_key),
                hit_result["rows"],
            )

        check_cache_index_integrity(cache)
        check_capacity(cache)
        event_reports.append(
            {
                "event_id": event["event_id"],
                "reason": reason,
                "affected_keys": affected,
                "unaffected_hit_keys": unaffected,
                "first_difference": first_diff,
            }
        )
        print(
            f"事件 {event['event_id']}({reason}) 失效 {len(affected)} 条, "
            f"未受影响保持命中 {len(unaffected)} 条; "
            f"首个不一致: {json.dumps(first_diff, ensure_ascii=False, sort_keys=True)}"
        )

    print("== 4. 淘汰条目回源验证 ==")
    evicted_rows = conn.execute(
        "SELECT DISTINCT cache_key FROM eviction_log ORDER BY cache_key"
    ).fetchall()
    evicted_keys = [row["cache_key"] for row in evicted_rows]
    clock += 10
    for cache_key in evicted_keys:
        if cache.get_entry(cache_key) is not None:
            continue
        result = dispatch(
            cache,
            request_from_key(cache_key, clock, "EVICT-RETRY"),
            expected_source="source",
        )
        assert_equal_results(
            cache_key, recompute_baseline(conn, cache_key), result["rows"]
        )
        clock += 1
    check_cache_index_integrity(cache)
    check_capacity(cache)
    print(f"历史淘汰键 {len(evicted_keys)} 个, 缺失键再次查询均正确回源")

    for cache_key in cache.list_keys():
        assert_equal_results(
            cache_key,
            recompute_baseline(conn, cache_key),
            cache.get_entry(cache_key)["rows"],
        )

    print("== 5. 重启后增量载入 ==")
    persisted_keys = set(cache.list_keys())
    stats_before_restart = stats_by_dimension(conn)
    conn.close()

    conn = connect(db_path)
    init_schema(conn)
    cache = QueryCache(conn, cfg["cache_capacity"])
    restart_keys = set(cache.list_keys())
    if restart_keys != persisted_keys:
        raise AssertionError("重启后缓存条目集合与重启前不一致")
    stats_after_restart = stats_by_dimension(conn)
    if stats_after_restart != stats_before_restart:
        raise AssertionError("重启后统计数据未正确持久化")
    clock += 10
    all_restart_hit = True
    for cache_key in sorted(restart_keys):
        result = dispatch(
            cache,
            request_from_key(cache_key, clock, "RESTART"),
            expected_source="hit",
        )
        all_restart_hit = all_restart_hit and result["source"] == "hit"
        assert_equal_results(
            cache_key,
            recompute_baseline(conn, cache_key),
            result["rows"],
        )
    check_cache_index_integrity(cache)
    print(f"重启载入缓存条目 {len(restart_keys)} 条, 全部命中并与回源基准一致")

    dimension_stats = stats_by_dimension(conn)
    totals = {"hit": 0, "source": 0}
    for row in dimension_stats:
        totals[row["source"]] += row["request_count"]
    inv_summary = invalidation_summary(conn)
    final_integrity = check_cache_index_integrity(cache)
    evictions = eviction_count(conn)
    dump = canonical_dump(conn)
    conn.close()

    print("== 6. 统计摘要 ==")
    print(f"按楼栋/设施类型/来源: {json.dumps(dimension_stats, ensure_ascii=False)}")
    print(f"总计: 命中 {totals['hit']} 次, 回源 {totals['source']} 次")
    print(f"失效条目分类: {json.dumps(inv_summary, ensure_ascii=False, sort_keys=True)}")
    print(f"淘汰条目数: {evictions}")

    return {
        "loaded": {
            "facility_count": len(facilities),
            "ticket_count": len(tickets),
            "building_counts": counts,
        },
        "phase1": phase1,
        "event_reports": event_reports,
        "invalidation_summary": inv_summary,
        "eviction_count": evictions,
        "eviction_keys": evicted_keys,
        "restart": {
            "entry_count": len(restart_keys),
            "all_hit": all_restart_hit,
            "stats_persisted": stats_after_restart == stats_before_restart,
        },
        "stats_dimension": dimension_stats,
        "totals": totals,
        "integrity": final_integrity,
        "canonical_dump": dump,
    }


def main():
    cfg = load_config()
    summary = run_pipeline(cfg, cfg["db_path"])

    repeat_path = "ticket_cache_repeat.db"
    repeat_summary = run_pipeline(cfg, repeat_path)
    if json.dumps(summary["canonical_dump"], sort_keys=True) != json.dumps(
        repeat_summary["canonical_dump"], sort_keys=True
    ):
        raise AssertionError("两次运行数据库内容不一致，样本不具备可重复性")
    comparable = {key: value for key, value in summary.items() if key != "canonical_dump"}
    repeat_comparable = {
        key: value
        for key, value in repeat_summary.items()
        if key != "canonical_dump"
    }
    if json.dumps(comparable, sort_keys=True, ensure_ascii=False) != json.dumps(
        repeat_comparable, sort_keys=True, ensure_ascii=False
    ):
        raise AssertionError("两次运行统计结果不一致")
    print("== 7. 可重复性 ==")
    print("两次独立运行的数据库内容与统计摘要完全一致")


if __name__ == "__main__":
    main()
