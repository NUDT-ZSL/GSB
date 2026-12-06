"""Independent per-query full-scan baseline execution."""

from __future__ import annotations
from typing import Any

from .aggregation import aggregate_routed_items, finalize_query_results, merge_source_accumulators
from .planner import attribute_partition, load_batch, load_catalog
from .predicate import evaluate
from .storage import PartitionParseError, read_csv_records


def _incident_station_ids(issues: list[dict[str, Any]], records: list[dict[str, str]]) -> list[str]:
    stations: list[str] = []
    for issue in issues:
        row_number = int(issue.get("row_number", 0))
        index = row_number - 2
        if 0 <= index < len(records):
            station_id = records[index].get("station_id")
            if station_id and station_id not in stations:
                stations.append(station_id)
    return stations


def _incident_key(source: str, path: str) -> str:
    return f"{source}:{path}"


def run_baseline(root: str, batch: dict[str, Any] | None = None) -> dict[str, Any]:
    batch = batch or load_batch(root)
    plans = batch["queries"]
    plans_by_id = {plan["query_id"]: plan for plan in plans}
    catalog = load_catalog(root)

    total_rows_by_source = {
        source: catalog["sources"][source]["total_rows"]
        for source in ("telemetry", "opening")
    }
    baseline_rows_per_query = sum(total_rows_by_source.values())

    all_results: dict[str, dict[str, Any]] = {}
    parse_incidents: list[dict[str, Any]] = []
    incident_by_key: dict[str, dict[str, Any]] = {}
    untrusted: dict[str, list[dict[str, Any]]] = {plan["query_id"]: [] for plan in plans}
    per_query_read_rows: dict[str, int] = {}

    for plan in plans:
        query_id = plan["query_id"]
        combined_accs: dict[tuple[str, str, str], Any] = {}
        query_incident_ids: list[str] = []
        rows_read = 0

        for source, predicate_key in (
            ("telemetry", "telemetry_predicate"),
            ("opening", "opening_predicate"),
        ):
            for partition in catalog["sources"][source]["partitions"]:
                for split in partition["splits"]:
                    path = split["path"]
                    rows_read += int(split["row_count"])
                    incident_key = _incident_key(source, path)
                    incident = incident_by_key.get(incident_key)
                    attributed: list[str] = []
                    quarantine = False

                    try:
                        records, issues, missing = read_csv_records(
                            path, source, partition["partition_id"], validate=True
                        )
                    except PartitionParseError as exc:
                        if incident is None:
                            attributed = attribute_partition(plans, source, partition, [])
                            incident = {
                                "incident_id": f"INC-BASE-{len(parse_incidents) + 1:03d}",
                                "source": source,
                                "partition_id": partition["partition_id"],
                                "partition_ref": partition["partition_ref"],
                                "split_id": split["split_id"],
                                "path": path,
                                "reason": "missing_required_column",
                                "missing_columns": exc.missing_columns,
                                "issues": exc.issues,
                                "affected_station_ids": [],
                                "affected_query_ids": attributed,
                                "detected_by": "independent_baseline",
                                "detected_query_ids": [query_id],
                            }
                            parse_incidents.append(incident)
                            incident_by_key[incident_key] = incident
                        else:
                            incident["detected_query_ids"].append(query_id)
                            attributed = incident["affected_query_ids"]
                        quarantine = True
                    else:
                        if issues:
                            station_ids = _incident_station_ids(issues, records)
                            if incident is None:
                                attributed = attribute_partition(plans, source, partition, station_ids)
                                incident = {
                                    "incident_id": f"INC-BASE-{len(parse_incidents) + 1:03d}",
                                    "source": source,
                                    "partition_id": partition["partition_id"],
                                    "partition_ref": partition["partition_ref"],
                                    "split_id": split["split_id"],
                                    "path": path,
                                    "reason": "row_parse_validation_failed",
                                    "missing_columns": [],
                                    "issues": issues,
                                    "affected_station_ids": station_ids,
                                    "affected_query_ids": attributed,
                                    "detected_by": "independent_baseline",
                                    "detected_query_ids": [query_id],
                                }
                                parse_incidents.append(incident)
                                incident_by_key[incident_key] = incident
                            else:
                                incident["detected_query_ids"].append(query_id)
                                attributed = incident["affected_query_ids"]
                            quarantine = True

                    if quarantine:
                        if query_id in attributed:
                            reason = (
                                "missing_required_column"
                                if incident["reason"] == "missing_required_column"
                                else "parse_anomaly"
                            )
                            reason_ref = {"incident_id": incident["incident_id"], "reason": reason}
                            if reason_ref not in untrusted[query_id]:
                                untrusted[query_id].append(reason_ref)
                            if incident["incident_id"] not in query_incident_ids:
                                query_incident_ids.append(incident["incident_id"])
                        continue

                    items: list[dict[str, Any]] = []
                    predicate = plan[predicate_key]
                    window_id = plan["window"]["window_id"]
                    for row in records:
                        if evaluate(predicate, row):
                            items.append(
                                {
                                    "query_id": query_id,
                                    "station_id": row["station_id"],
                                    "window_id": window_id,
                                    "row": row,
                                }
                            )
                    source_accs = aggregate_routed_items(items, source, plans_by_id)
                    merge_source_accumulators(combined_accs, source_accs)

        per_query_read_rows[query_id] = rows_read
        trusted_ids = {query_id} if not untrusted[query_id] else set()
        result = finalize_query_results(plans, combined_accs, trusted_ids)
        result[query_id]["parse_incident_ids"] = query_incident_ids
        result[query_id]["read_rows"] = rows_read
        all_results[query_id] = result[query_id]

    trusted_query_ids = [qid for qid, reasons in untrusted.items() if not reasons]
    untrusted_records = [
        {"query_id": qid, "reasons": reasons}
        for qid, reasons in untrusted.items()
        if reasons
    ]
    return {
        "mode": "independent_full_scan_baseline",
        "batch_id": batch.get("batch_id"),
        "root": root,
        "query_count": len(plans),
        "results": all_results,
        "per_query_scan_rows": per_query_read_rows,
        "baseline_scan_rows_total": baseline_rows_per_query * len(plans),
        "raw_rows_per_query": baseline_rows_per_query,
        "parse_incidents": parse_incidents,
        "trusted_query_ids": trusted_query_ids,
        "untrusted_queries": untrusted_records,
    }
