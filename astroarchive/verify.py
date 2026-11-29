"""合并前后命中一致性、分区裁剪等价性与统计摘要复核。"""

import os

from .archive import compute_stats
from .io_utils import write_csv, write_json


def compare_query_stages(before_payload, after_payload):
    """同一检索请求在合并前后逐条比对，顺序无关且逐条字段一致。"""
    before_map = {item["query_id"]: item for item in before_payload["results"]}
    rows = []
    details = []
    for after in after_payload["results"]:
        before = before_map[after["query_id"]]
        before_records = {row["record_id"]: row for row in before["hit_records"]}
        after_records = {row["record_id"]: row for row in after["hit_records"]}
        before_ids = set(before_records)
        after_ids = set(after_records)
        field_mismatches = []
        for record_id in sorted(before_ids & after_ids):
            if before_records[record_id] != after_records[record_id]:
                field_mismatches.append(record_id)
        diff = {
            "query_id": after["query_id"],
            "missing_after_merge": sorted(before_ids - after_ids),
            "extra_after_merge": sorted(after_ids - before_ids),
            "field_mismatched_records": field_mismatches,
            "before_scanned_partitions": before["scan_partitions"],
            "after_scanned_partitions": after["scan_partitions"],
        }
        identical = not diff["missing_after_merge"] and not diff["extra_after_merge"] and not field_mismatches
        diff["identical"] = identical
        details.append(diff)
        rows.append(
            {
                "query_id": after["query_id"],
                "before_hits": len(before_ids),
                "after_hits": len(after_ids),
                "identical": identical,
                "missing_after_merge": ";".join(diff["missing_after_merge"]),
                "extra_after_merge": ";".join(diff["extra_after_merge"]),
                "field_mismatched_records": ";".join(field_mismatches),
            }
        )
    return rows, details


def verify_partition_stats(conn, out_dir):
    """以逐记录重算为独立基准，核对 partition_stats 摘要。"""
    active_ids = [
        row["partition_id"]
        for row in conn.execute(
            "SELECT partition_id FROM partitions WHERE status = 'active' ORDER BY partition_id"
        ).fetchall()
    ]
    recomputed = compute_stats(conn, active_ids)
    stored_rows = conn.execute("SELECT * FROM partition_stats ORDER BY partition_id").fetchall()
    stored = {row["partition_id"]: dict(row) for row in stored_rows}
    check_rows = []
    deviations = []
    for part_id in active_ids:
        expected = recomputed[part_id]
        actual = stored.get(part_id)
        metric_mismatches = []
        if actual is None:
            metric_mismatches.append("missing_stats_row")
        else:
            for metric in (
                "record_count",
                "exposure_min",
                "exposure_max",
                "distinct_filters",
                "distinct_detectors",
                "distinct_seasons",
            ):
                if actual[metric] != expected[metric]:
                    metric_mismatches.append(metric)
        matches = not metric_mismatches
        if not matches:
            deviations.append({"partition_id": part_id, "mismatched_metrics": metric_mismatches})
        check_rows.append(
            {
                "partition_id": part_id,
                "matches_row_level_recompute": matches,
                "record_count": expected["record_count"],
                "exposure_min": expected["exposure_min"],
                "exposure_max": expected["exposure_max"],
                "distinct_filters": expected["distinct_filters"],
                "distinct_detectors": expected["distinct_detectors"],
                "distinct_seasons": expected["distinct_seasons"],
                "mismatched_metrics": ";".join(metric_mismatches),
            }
        )
    write_csv(
        os.path.join(out_dir, "stats_verification.csv"),
        [
            "partition_id",
            "matches_row_level_recompute",
            "record_count",
            "exposure_min",
            "exposure_max",
            "distinct_filters",
            "distinct_detectors",
            "distinct_seasons",
            "mismatched_metrics",
        ],
        check_rows,
    )
    payload = {
        "partition_count": len(active_ids),
        "all_stats_match": not deviations,
        "deviations": deviations,
        "stats": {part_id: recomputed[part_id] for part_id in active_ids},
    }
    write_json(os.path.join(out_dir, "stats_verification.json"), payload)
    return check_rows, payload


def write_verification_summary(out_dir, equivalence_rows, merge_compare_rows, stats_payload):
    payload = {
        "prune_vs_full_scan": equivalence_rows,
        "pre_vs_post_merge": merge_compare_rows,
        "stats_check": {
            "all_stats_match": stats_payload["all_stats_match"],
            "partition_count": stats_payload["partition_count"],
            "deviation_count": len(stats_payload["deviations"]),
        },
        "overall_acceptance": (
            all(row["equivalent"] for row in equivalence_rows)
            and all(row["identical"] for row in merge_compare_rows)
            and stats_payload["all_stats_match"]
        ),
    }
    write_json(os.path.join(out_dir, "verification_summary.json"), payload)
    return payload

