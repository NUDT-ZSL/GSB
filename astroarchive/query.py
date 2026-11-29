"""分区裁剪谓词求值、全表扫描基准与顺序无关等价性比对。"""

import json
import os

from .io_utils import write_json

PRUNE_REASON_TEXT = {
    "season_not_requested": "观测季不在请求季列表内",
    "spatial_disjoint": "分区赤经/赤纬边界框与请求天区不相交",
    "filter_not_available": "分区区域图不含任何请求滤光片",
    "exposure_disjoint": "分区曝光极值区间与请求曝光区间不相交",
    "no_retained_records": "分区没有参与检索的保留记录",
}


def ra_intersects(lo, hi, q_lo, q_hi):
    if q_lo <= q_hi:
        return not (hi <= q_lo or lo >= q_hi)
    # 请求天区跨越 0/360 度接缝，拆成两段。
    return ra_intersects(lo, hi, q_lo, 360.0) or ra_intersects(lo, hi, 0.0, q_hi)


def build_where(query, parameters):
    clauses = [
        "o.is_retained = 1",
        "o.dec BETWEEN ? AND ?",
        f"o.filter IN ({','.join('?' for _ in query['filters'])})",
        "o.exposure BETWEEN ? AND ?",
    ]
    if query["ra_min"] <= query["ra_max"]:
        clauses.append("o.ra BETWEEN ? AND ?")
        ra_parameters = [query["ra_min"], query["ra_max"]]
    else:
        clauses.append("(o.ra BETWEEN ? AND 360.0 OR o.ra BETWEEN 0.0 AND ?)")
        ra_parameters = [query["ra_min"], query["ra_max"]]
    parameters.extend(
        [
            query["dec_min"],
            query["dec_max"],
            *query["filters"],
            query["exposure_min"],
            query["exposure_max"],
        ]
    )
    parameters.extend(ra_parameters)
    if query.get("seasons"):
        clauses.append(f"o.season IN ({','.join('?' for _ in query['seasons'])})")
        parameters.extend(query["seasons"])
    return " AND ".join(clauses)


def full_scan(conn, query):
    """逐条全表扫描独立基准。"""
    parameters = []
    where = build_where(query, parameters)
    rows = conn.execute(
        f"""
        SELECT o.record_id AS record_id, o.season AS season, o.ra AS ra, o.dec AS dec,
               o.filter AS filter, o.exposure AS exposure,
               o.detector_config AS detector_config, o.obs_ts AS obs_ts
        FROM observations o
        WHERE {where}
        ORDER BY o.record_id
        """,
        parameters,
    ).fetchall()
    return [dict(row) for row in rows]


def evaluate_partition(conn, part, query):
    if query.get("seasons"):
        seasons = [int(item) for item in str(part["merged_seasons"] or part["season"]).split(",") if item]
        if not any(season in query["seasons"] for season in seasons):
            return False, "season_not_requested"
    if not ra_intersects(part["ra_lo"], part["ra_hi"], query["ra_min"], query["ra_max"]):
        return False, "spatial_disjoint"
    if not (part["dec_hi"] > query["dec_min"] and part["dec_lo"] < query["dec_max"]):
        return False, "spatial_disjoint"
    available_filters = set((part["filters"] or "").split(","))
    if not any(item in available_filters for item in query["filters"]):
        return False, "filter_not_available"
    retained_row = conn.execute(
        """
        SELECT COUNT(*) AS n
        FROM observation_partitions op
        JOIN observations o ON o.record_id = op.record_id
        WHERE op.partition_id = ? AND op.is_primary = 1 AND o.is_retained = 1
        """,
        (part["partition_id"],),
    ).fetchone()
    if retained_row["n"] == 0:
        return False, "no_retained_records"
    if part["exposure_max"] < query["exposure_min"] or part["exposure_min"] > query["exposure_max"]:
        return False, "exposure_disjoint"
    return True, "selected"


def pruned_scan(conn, query):
    parts = conn.execute(
        "SELECT * FROM partitions WHERE status = 'active' ORDER BY partition_id"
    ).fetchall()
    selected = []
    pruned = []
    for part in parts:
        keep, code = evaluate_partition(conn, part, query)
        item = {
            "partition_id": part["partition_id"],
            "season": part["season"],
            "merged_seasons": part["merged_seasons"],
            "ra_range": [part["ra_lo"], part["ra_hi"]],
            "dec_range": [part["dec_lo"], part["dec_hi"]],
            "filters": part["filters"],
            "exposure_range": [part["exposure_min"], part["exposure_max"]],
        }
        if keep:
            selected.append(part["partition_id"])
        else:
            item["prune_code"] = code
            item["prune_reason"] = PRUNE_REASON_TEXT[code]
            pruned.append(item)

    if not selected:
        return [], selected, pruned
    placeholders = ",".join("?" for _ in selected)
    parameters = []
    where = build_where(query, parameters)
    rows = conn.execute(
        f"""
        SELECT DISTINCT o.record_id AS record_id, o.season AS season, o.ra AS ra,
               o.dec AS dec, o.filter AS filter, o.exposure AS exposure,
               o.detector_config AS detector_config, o.obs_ts AS obs_ts
        FROM observation_partitions op
        JOIN observations o ON o.record_id = op.record_id
        WHERE op.partition_id IN ({placeholders}) AND op.is_primary = 1 AND {where}
        ORDER BY o.record_id
        """,
        [*selected, *parameters],
    ).fetchall()
    return [dict(row) for row in rows], selected, pruned


def compare_result_sets(baseline, pruned_rows, scanned_partitions, record_partitions):
    baseline_ids = [row["record_id"] for row in baseline]
    pruned_ids = [row["record_id"] for row in pruned_rows]
    baseline_set = set(baseline_ids)
    pruned_set = set(pruned_ids)
    involved = {
        record_id: record_partitions.get(record_id, [])
        for record_id in sorted((baseline_set | pruned_set) - (baseline_set & pruned_set))
    }
    return {
        "baseline_count": len(baseline_ids),
        "pruned_count": len(pruned_ids),
        "baseline_order": baseline_ids,
        "pruned_order": pruned_ids,
        "missing_in_pruned": sorted(baseline_set - pruned_set),
        "extra_in_pruned": sorted(pruned_set - baseline_set),
        "order_independent_equivalent": baseline_set == pruned_set,
        "scanned_partitions": scanned_partitions,
        "involved_partitions_of_mismatches": involved,
    }


def run_queries(conn, queries, out_dir, tag):
    results = []
    record_partitions = {}
    for row in conn.execute(
        """
        SELECT record_id, partition_id FROM observation_partitions
        WHERE is_primary = 1 ORDER BY record_id
        """
    ).fetchall():
        record_partitions[row["record_id"]] = [row["partition_id"]]
    for query in queries:
        baseline = full_scan(conn, query)
        pruned_rows, scanned, pruned = pruned_scan(conn, query)
        comparison = compare_result_sets(baseline, pruned_rows, scanned, record_partitions)
        result = {
            "query_id": query["query_id"],
            "description": query["description"],
            "request": query,
            "scan_partitions": scanned,
            "scanned_partition_count": len(scanned),
            "pruned_partitions": pruned,
            "pruned_partition_count": len(pruned),
            "hit_records": pruned_rows,
            "full_scan_records": baseline,
            "equivalence_check": comparison,
        }
        results.append(result)
    payload = {"stage": tag, "results": results}
    write_json(os.path.join(out_dir, f"query_results_{tag}.json"), payload)
    return payload


def summarize_equivalence(query_payload):
    rows = []
    for result in query_payload["results"]:
        check = result["equivalence_check"]
        rows.append(
            {
                "query_id": result["query_id"],
                "baseline_count": check["baseline_count"],
                "pruned_count": check["pruned_count"],
                "scanned_partition_count": result["scanned_partition_count"],
                "pruned_partition_count": result["pruned_partition_count"],
                "equivalent": check["order_independent_equivalent"],
                "missing_in_pruned": ";".join(check["missing_in_pruned"]),
                "extra_in_pruned": ";".join(check["extra_in_pruned"]),
            }
        )
    return rows


def load_query_payload(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)

