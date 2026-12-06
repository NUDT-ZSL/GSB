"""Shared-scan execution engine with logical scheduling and local retry."""

from __future__ import annotations
from pathlib import Path
from typing import Any

from .aggregation import (
    aggregate_routed_items,
    finalize_query_results,
    merge_source_accumulators,
)
from .planner import (
    DEFAULT_AGG_TARGET_ROWS,
    DEFAULT_SCAN_TARGET_ROWS,
    build_agg_tasks,
    build_plan_bundle,
    build_scan_tasks,
    agg_stage_summary,
    attribute_partition,
    load_batch,
    load_catalog,
)
from .predicate import evaluate
from .storage import PartitionParseError, read_csv_records, write_json


class InjectedTaskError(RuntimeError):
    """Deterministic fault injected for retry verification."""


class FaultInjection:
    def __init__(self, specs: list[dict[str, Any]] | None = None) -> None:
        self.specs = specs or []

    @classmethod
    def from_json_list(cls, values: list[str] | None) -> "FaultInjection":
        import json

        specs = [json.loads(value) for value in (values or [])]
        return cls(specs)

    def matches(self, task: dict[str, Any], attempt: int) -> bool:
        for fault in self.specs:
            fail_attempts = int(fault.get("fail_attempts", 1))
            if attempt > fail_attempts:
                continue
            target = fault.get("target", "task_id")
            if target == "task_id" and fault.get("task_id") == task["task_id"]:
                return True
            if target == "stage_id" and fault.get("stage_id") == task["stage_id"]:
                return True
            if target == "stage_kind" and task.get("kind") == fault.get("kind"):
                return True
            if target == "partition" and task.get("partition_id") == fault.get("partition_id"):
                if not fault.get("source") or task.get("source") == fault["source"]:
                    return True
            if target == "partition_split" and task.get("partition_id") == fault.get("partition_id"):
                if task.get("split_id") == fault.get("split_id"):
                    return True
            if target == "agg_bucket" and task.get("source") == fault.get("source"):
                if int(task.get("bucket", -1)) == int(fault.get("bucket", -1)):
                    return True
        return False


class SharedScanEngine:
    def __init__(
        self,
        root: str,
        *,
        slots: int = 4,
        retry_limit: int = 2,
        scan_target_rows: int = DEFAULT_SCAN_TARGET_ROWS,
        agg_target_rows: int = DEFAULT_AGG_TARGET_ROWS,
        faults: FaultInjection | None = None,
        batch: dict[str, Any] | None = None,
        bundle: dict[str, Any] | None = None,
    ) -> None:
        self.root = root
        self.slots = max(1, int(slots))
        self.retry_limit = max(0, int(retry_limit))
        self.scan_target_rows = int(scan_target_rows)
        self.agg_target_rows = int(agg_target_rows)
        self.faults = faults or FaultInjection()
        self.batch = batch or load_batch(root)
        self.bundle = bundle or build_plan_bundle(self.batch)
        self.plans = self.bundle["plans"]
        self.plans_by_id = {plan["query_id"]: plan for plan in self.plans}
        self.catalog = load_catalog(root)

        self.schedule_sequence: list[dict[str, Any]] = []
        self.retry_records: list[dict[str, Any]] = []
        self.failures: list[dict[str, Any]] = []
        self.parse_incidents: list[dict[str, Any]] = []
        self.task_results: dict[str, dict[str, Any]] = {}
        self.runtime: dict[str, dict[str, Any]] = {}
        self.open_retry_records: dict[tuple[str, int], dict[str, Any]] = {}
        self.clock = 0

        self.scan_records_by_source: dict[str, list[dict[str, Any]]] = {"telemetry": [], "opening": []}
        self.route_counts: dict[str, dict[str, int]] = {
            "telemetry": {plan["query_id"]: 0 for plan in self.plans},
            "opening": {plan["query_id"]: 0 for plan in self.plans},
        }
        self.routed_items_by_source: dict[str, list[dict[str, Any]]] = {"telemetry": [], "opening": []}
        self.agg_accumulators: dict[str, dict[tuple[str, str, str], Any]] = {
            "telemetry": {},
            "opening": {},
        }
        self.untrusted: dict[str, list[dict[str, Any]]] = {plan["query_id"]: [] for plan in self.plans}
        self.final_results: dict[str, dict[str, Any]] = {}
        self.agg_tasks: list[dict[str, Any]] = []
        self.scan_tasks: list[dict[str, Any]] = []

    def _affected_query_ids(self, task: dict[str, Any]) -> list[str]:
        if task["kind"].startswith("agg_"):
            return list(task.get("query_ids", []))
        if task["kind"] == "merge":
            return [plan["query_id"] for plan in self.plans]
        source = task["source"]
        partition_id = task.get("partition_id")
        partition = next(
            (
                item
                for item in self.catalog["sources"][source]["partitions"]
                if item["partition_id"] == partition_id
            ),
            None,
        )
        if partition is None:
            return []
        return attribute_partition(self.plans, source, partition, None)

    def _downstream_stage_ids(self, task: dict[str, Any]) -> list[str]:
        if task["kind"].startswith("scan_"):
            source = task["source"]
            return [f"STAGE_AGG_{source.upper()}", "STAGE_MERGE_QUERY"]
        if task["kind"].startswith("agg_"):
            return ["STAGE_MERGE_QUERY"]
        return []

    def _execute_attempt(self, task: dict[str, Any], attempt: int, entry: dict[str, Any]) -> None:
        if self.faults.matches(task, attempt):
            raise InjectedTaskError(
                f"injected failure on {task['task_id']} attempt {attempt} "
                f"(fault specs={len(self.faults.specs)})"
            )
        if task["kind"].startswith("scan_"):
            result = self._execute_scan(task)
        elif task["kind"].startswith("agg_"):
            result = self._execute_agg(task)
        elif task["kind"] == "merge":
            result = self._execute_merge(task)
        else:
            raise ValueError(f"unknown task kind {task['kind']}")
        entry["rows_read"] = result.get("rows_read")
        entry["rows_emitted"] = result.get("rows_emitted")
        entry["input_rows"] = result.get("input_rows")
        entry["group_count"] = result.get("group_count")
        self.task_results[task["task_id"]] = result

    def _execute_scan(self, task: dict[str, Any]) -> dict[str, Any]:
        source = task["source"]
        path = Path(task["file_path"])
        records, issues, missing_columns = read_csv_records(
            path, source, task["partition_id"], validate=True
        )
        if missing_columns:
            error = PartitionParseError(source, task["partition_id"], str(path), [], missing_columns)
            error.station_ids = []
            raise error
        if issues:
            station_ids: list[str] = []
            for issue in issues:
                index = int(issue.get("row_number", 0)) - 2
                if 0 <= index < len(records):
                    station_id = records[index].get("station_id")
                    if station_id and station_id not in station_ids:
                        station_ids.append(station_id)
            error = PartitionParseError(source, task["partition_id"], str(path), issues)
            error.station_ids = station_ids
            raise error

        row_start = int(task.get("row_start", 0))
        row_end = int(task.get("row_end", len(records)))
        selected = records[row_start:row_end]
        shared_plan = self.bundle["shared_plans"][source]
        projection = shared_plan["projection_columns"]
        merged_predicate = shared_plan["merged_predicate"]

        emitted: list[dict[str, Any]] = []
        for row in selected:
            if evaluate(merged_predicate, row):
                projected = {column: row.get(column, "") for column in projection if column in row}
                projected["_source"] = source
                projected["_partition_id"] = task["partition_id"]
                projected["_split_id"] = task["split_id"]
                projected["_source_task_id"] = task["task_id"]
                emitted.append(projected)
        return {
            "task_id": task["task_id"],
            "source": source,
            "rows_read": len(selected),
            "raw_rows_in_split": len(records),
            "rows_emitted": len(emitted),
            "records": emitted,
        }

    def _execute_agg(self, task: dict[str, Any]) -> dict[str, Any]:
        items = task.get("routed_rows", [])
        accumulators = aggregate_routed_items(items, task["source"], self.plans_by_id)
        return {
            "task_id": task["task_id"],
            "source": task["source"],
            "input_rows": len(items),
            "group_count": len(accumulators),
            "accumulators": accumulators,
        }

    def _execute_merge(self, task: dict[str, Any]) -> dict[str, Any]:
        combined: dict[tuple[str, str, str], Any] = {}
        merge_source_accumulators(combined, self.agg_accumulators["telemetry"])
        merge_source_accumulators(combined, self.agg_accumulators["opening"])
        trusted = {
            plan["query_id"]
            for plan in self.plans
            if not self.untrusted[plan["query_id"]]
        }
        results = finalize_query_results(self.plans, combined, trusted)
        for query_id, reasons in self.untrusted.items():
            if reasons:
                results[query_id]["status"] = "untrusted"
                results[query_id]["untrusted_reasons"] = reasons
        self.final_results = results
        return {"task_id": task["task_id"], "result_query_count": len(results)}

    def _schedule_batch(self, tasks: list[dict[str, Any]], phase: str) -> dict[str, dict[str, Any]]:
        runtime: dict[str, dict[str, Any]] = {}
        for task in tasks:
            runtime[task["task_id"]] = {
                "task": task,
                "attempts": 0,
                "state": "pending",
                "terminal": False,
                "ready_at": self.clock,
                "last_error": None,
            }
            self.runtime[task["task_id"]] = runtime[task["task_id"]]

        running: list[dict[str, Any]] = []
        clock = self.clock
        while any(not item["terminal"] for item in runtime.values()) or running:
            for active in list(running):
                if active["end"] <= clock:
                    running.remove(active)

            free_slots = self.slots - len(running)
            launchable = [
                item
                for item in runtime.values()
                if not item["terminal"]
                and item["state"] in {"pending", "retry_wait"}
                and item["ready_at"] <= clock
            ]
            launchable.sort(
                key=lambda item: (
                    item["task"]["stage_id"],
                    item["task"].get("partition_id") or "",
                    item["task"]["task_id"],
                )
            )

            launched = 0
            for item in launchable:
                if launched >= free_slots:
                    break
                task = item["task"]
                attempt = item["attempts"] + 1
                start = clock
                end = clock + int(task["duration_units"])
                entry = {
                    "sequence": len(self.schedule_sequence) + 1,
                    "phase": phase,
                    "task_id": task["task_id"],
                    "stage_id": task["stage_id"],
                    "stage_name": task["stage_name"],
                    "task_kind": task["kind"],
                    "partition_id": task.get("partition_id"),
                    "partition_ref": task.get("partition_ref"),
                    "split_id": task.get("split_id"),
                    "bucket": task.get("bucket"),
                    "attempt": attempt,
                    "slots_required": int(task.get("slots_required", 1)),
                    "slots_used": 1,
                    "start_logical_time": start,
                    "end_logical_time": end,
                    "duration_units": int(task["duration_units"]),
                    "load_rows": int(task.get("load_rows", 0)),
                    "status": "running",
                    "error_type": None,
                    "error": None,
                    "rows_read": None,
                    "rows_emitted": None,
                    "input_rows": None,
                    "group_count": None,
                }
                self.schedule_sequence.append(entry)
                item["attempts"] = attempt
                item["ready_at"] = end
                running.append({"end": end, "task_id": task["task_id"], "attempt": attempt})
                launched += 1

                try:
                    self._execute_attempt(task, attempt, entry)
                    entry["status"] = "succeeded"
                    item["state"] = "succeeded"
                    item["terminal"] = True
                    if attempt > 1:
                        record = self.open_retry_records.pop((task["task_id"], attempt - 1), None)
                        if record is not None:
                            record["retry_start_logical_time"] = start
                            record["retry_end_logical_time"] = end
                            record["retry_duration_units"] = int(task["duration_units"])
                            record["retry_status"] = "succeeded"
                            record["status"] = "succeeded"
                except Exception as exc:  # noqa: BLE001 - kernel records all task failures
                    entry["status"] = "failed"
                    entry["error_type"] = type(exc).__name__
                    entry["error"] = str(exc)
                    item["last_error"] = {"type": type(exc).__name__, "message": str(exc)}
                    item["last_exception"] = exc
                    if attempt > 1:
                        record = self.open_retry_records.pop((task["task_id"], attempt - 1), None)
                        if record is not None:
                            record["retry_start_logical_time"] = start
                            record["retry_end_logical_time"] = end
                            record["retry_duration_units"] = int(task["duration_units"])
                            if item["attempts"] <= self.retry_limit:
                                record["retry_status"] = "failed"
                                record["status"] = "failed"
                            else:
                                record["retry_status"] = "failed_exhausted"
                                record["status"] = "failed_exhausted"
                    if attempt <= self.retry_limit:
                        item["state"] = "retry_wait"
                        record = {
                            "retry_id": f"RETRY-{len(self.retry_records) + 1:03d}",
                            "original_task_id": task["task_id"],
                            "stage_id": task["stage_id"],
                            "stage_name": task["stage_name"],
                            "task_kind": task["kind"],
                            "original_attempt": attempt,
                            "retry_number": attempt,
                            "max_retries": self.retry_limit,
                            "failure_type": type(exc).__name__,
                            "failure_reason": str(exc),
                            "affected_partitions": self._affected_partition_refs(task),
                            "affected_partition_ids": [task.get("partition_id")] if task.get("partition_id") else [],
                            "affected_splits": [task.get("split_id")] if task.get("split_id") else [],
                            "affected_query_ids": self._affected_query_ids(task),
                            "downstream_stage_ids": self._downstream_stage_ids(task),
                            "downstream_task_ids": [],
                            "retry_start_logical_time": None,
                            "retry_end_logical_time": None,
                            "retry_status": "running",
                            "status": "running",
                            "policy": (
                                "Only the failed task attempt is retried; completed sibling "
                                "tasks and unaffected partitions keep their results."
                            ),
                        }
                        self.retry_records.append(record)
                        self.open_retry_records[(task["task_id"], attempt)] = record
                    else:
                        item["state"] = "failed_exhausted"
                        item["terminal"] = True
                        self.failures.append(
                            {
                                "task_id": task["task_id"],
                                "stage_id": task["stage_id"],
                                "kind": task["kind"],
                                "partition_id": task.get("partition_id"),
                                "partition_ref": task.get("partition_ref"),
                                "split_id": task.get("split_id"),
                                "attempts": attempt,
                                "failure_type": type(exc).__name__,
                                "error": str(exc),
                                "affected_query_ids": self._affected_query_ids(task),
                                "retry_records": [
                                    record["retry_id"]
                                    for record in self.retry_records
                                    if record["original_task_id"] == task["task_id"]
                                ],
                            }
                        )

            active_ends = [active["end"] for active in running]
            waiting_ready = [
                item["ready_at"]
                for item in runtime.values()
                if not item["terminal"] and item["ready_at"] > clock
            ]
            if active_ends:
                clock = min(active_ends)
            elif waiting_ready:
                clock = min(waiting_ready)
            else:
                break

        self.clock = clock
        return runtime

    def _affected_partition_refs(self, task: dict[str, Any]) -> list[str]:
        refs: list[str] = []
        if task.get("partition_ref"):
            refs.append(task["partition_ref"])
        if task.get("split_id") and task["kind"].startswith("agg_"):
            refs.append(f"{task['stage_id']}:{task['split_id']}")
        if not refs and task["kind"] == "merge":
            refs.append("all-shuffle-results")
        return refs

    def _collect_scan_outputs(self, scan_runtime: dict[str, dict[str, Any]]) -> None:
        for task in self.scan_tasks:
            runtime_item = scan_runtime[task["task_id"]]
            result = self.task_results.get(task["task_id"])
            if result is not None:
                self.scan_records_by_source[task["source"]].extend(result["records"])
                continue
            if runtime_item["terminal"] and runtime_item["state"] == "failed_exhausted":
                error = runtime_item.get("last_error") or {}
                partition = next(
                    (
                        item
                        for item in self.catalog["sources"][task["source"]]["partitions"]
                        if item["partition_id"] == task["partition_id"]
                    ),
                    None,
                )
                station_ids = []
                issues: list[dict[str, Any]] = []
                missing_columns: list[str] = []
                exception = runtime_item.get("last_exception")
                if error.get("type") == "PartitionParseError":
                    if isinstance(exception, PartitionParseError):
                        issues = list(exception.issues)
                        missing_columns = list(exception.missing_columns)
                        station_ids = list(getattr(exception, "station_ids", []))
                if error.get("type") == "PartitionParseError":
                    reason = "parse_anomaly"
                    incident_id = f"INC-SHARED-{len(self.parse_incidents) + 1:03d}"
                    incident = {
                        "incident_id": incident_id,
                        "task_id": task["task_id"],
                        "source": task["source"],
                        "partition_id": task["partition_id"],
                        "partition_ref": task.get("partition_ref"),
                        "split_id": task.get("split_id"),
                        "path": task.get("file_path"),
                        "reason": error.get("message", "partition parse error"),
                        "issues": issues,
                        "missing_columns": missing_columns,
                        "affected_station_ids": station_ids,
                        "detected_by": "shared_scan_kernel",
                    }
                    self.parse_incidents.append(incident)
                else:
                    reason = "task_failed_after_retries"
                attributed = attribute_partition(
                    self.plans, task["source"], partition or {}, station_ids or None
                ) if partition else []
                if error.get("type") == "PartitionParseError":
                    incident["affected_query_ids"] = attributed
                for query_id in attributed:
                    self.untrusted[query_id].append(
                        {
                            "reason": reason,
                            "task_id": task["task_id"],
                            "partition_id": task["partition_id"],
                            "incident_id": incident_id if error.get("type") == "PartitionParseError" else None,
                        }
                    )

    def _route_shared_outputs(self) -> None:
        trusted = {qid for qid, reasons in self.untrusted.items() if not reasons}
        for source in ("telemetry", "opening"):
            merged_predicate = self.bundle["shared_plans"][source]["merged_predicate"]
            for row in self.scan_records_by_source[source]:
                # The scan already applied the OR candidate predicate; this assertion keeps the
                # boundary explicit if a caller supplies an unusual bundle.
                if not evaluate(merged_predicate, row):
                    continue
                for plan in self.plans:
                    query_id = plan["query_id"]
                    if query_id not in trusted:
                        continue
                    predicate_key = f"{source}_predicate"
                    if evaluate(plan[predicate_key], row):
                        item = {
                            "query_id": query_id,
                            "station_id": row["station_id"],
                            "window_id": plan["window"]["window_id"],
                            "source_task_id": row.get("_source_task_id"),
                            "row": {
                                key: value
                                for key, value in row.items()
                                if not key.startswith("_")
                            },
                        }
                        self.routed_items_by_source[source].append(item)
                        self.route_counts[source][query_id] += 1

    def _collect_agg_outputs(self, agg_runtime: dict[str, dict[str, Any]]) -> None:
        for task in self.agg_tasks:
            runtime_item = agg_runtime[task["task_id"]]
            result = self.task_results.get(task["task_id"])
            if result is not None:
                merge_source_accumulators(self.agg_accumulators[task["source"]], result["accumulators"])
            elif runtime_item["terminal"] and runtime_item["state"] == "failed_exhausted":
                for query_id in task.get("query_ids", []):
                    self.untrusted[query_id].append(
                        {
                            "reason": "aggregation_task_failed_after_retries",
                            "task_id": task["task_id"],
                            "bucket": task.get("bucket"),
                        }
                    )

    def _enrich_retry_lineage(self) -> None:
        task_by_id = {task["task_id"]: task for task in self.scan_tasks + self.agg_tasks}
        for record in self.retry_records:
            task_id = record["original_task_id"]
            task = task_by_id.get(task_id)
            downstream: list[str] = []
            if task is not None and task["kind"].startswith("scan_"):
                source = task["source"]
                for agg_task in self.agg_tasks:
                    if agg_task["source"] != source:
                        continue
                    touches = any(
                        item.get("source_task_id") == task_id
                        for item in agg_task.get("routed_rows", [])
                    )
                    if not touches and set(agg_task.get("query_ids", [])) & set(record["affected_query_ids"]):
                        touches = True
                    if touches:
                        downstream.append(agg_task["task_id"])
                downstream.append("MERGE_QUERY_RESULTS")
            elif task is not None and task["kind"].startswith("agg_"):
                downstream.append("MERGE_QUERY_RESULTS")
            record["downstream_task_ids"] = sorted(set(downstream))

    def run(self, *, compare_baseline: dict[str, Any] | None = None) -> dict[str, Any]:
        self.scan_tasks, scan_stage_summaries = build_scan_tasks(
            self.catalog, self.slots, self.scan_target_rows
        )
        scan_runtime = self._schedule_batch(self.scan_tasks, "scan")
        self._collect_scan_outputs(scan_runtime)
        self._route_shared_outputs()

        self.agg_tasks = []
        agg_summaries: list[dict[str, Any]] = []
        for source in ("telemetry", "opening"):
            tasks = build_agg_tasks(
                self.routed_items_by_source[source], source, self.slots, self.agg_target_rows
            )
            self.agg_tasks.extend(tasks)
            agg_summaries.append(agg_stage_summary(source, tasks, self.slots))
        agg_runtime = self._schedule_batch(self.agg_tasks, "shuffle_aggregate")
        self._collect_agg_outputs(agg_runtime)
        self._enrich_retry_lineage()

        trusted_before_merge = {qid for qid, reasons in self.untrusted.items() if not reasons}
        merge_task = {
            "task_id": "MERGE_QUERY_RESULTS",
            "stage_id": "STAGE_MERGE_QUERY",
            "stage_name": "查询结果合并",
            "kind": "merge",
            "task_kind": "merge",
            "source": None,
            "partition_id": None,
            "partition_ref": "all-query-aggregates",
            "split_id": "final-merge",
            "bucket": None,
            "load_rows": sum(len(accs) for accs in self.agg_accumulators.values()),
            "duration_units": duration_for_merge(self.plans),
            "slots_required": 1,
            "query_ids": sorted(trusted_before_merge),
        }
        merge_runtime = self._schedule_batch([merge_task], "merge")
        if not self.task_results.get(merge_task["task_id"]):
            self.final_results = finalize_query_results(
                self.plans, {}, set()
            )
            for plan in self.plans:
                self.final_results[plan["query_id"]]["status"] = "untrusted"
                self.final_results[plan["query_id"]]["untrusted_reasons"] = [
                    {"reason": "merge_stage_failed", "task_id": merge_task["task_id"]}
                ]

        stage_records = self._build_stage_records(scan_stage_summaries, agg_summaries, merge_task, merge_runtime)
        reuse_account = self._build_reuse_account()
        trust_report = {
            "trusted_query_ids": [qid for qid, reasons in self.untrusted.items() if not reasons],
            "untrusted_queries": [
                {"query_id": qid, "reasons": reasons}
                for qid, reasons in self.untrusted.items()
                if reasons
            ],
        }
        report: dict[str, Any] = {
            "schema_version": "1.0",
            "mode": "shared_scan_kernel",
            "batch_id": self.batch.get("batch_id"),
            "root": self.root,
            "config": {
                "slots": self.slots,
                "retry_limit": self.retry_limit,
                "scan_target_rows_per_task": self.scan_target_rows,
                "agg_target_rows_per_bucket": self.agg_target_rows,
                "logical_ticks_per_row": 200,
                "fault_specs": self.faults.specs,
            },
            "plan_bundle": self.bundle,
            "catalog": self.catalog,
            "stages": stage_records,
            "schedule_sequence": self.schedule_sequence,
            "retry_records": self.retry_records,
            "task_failures": self.failures,
            "parse_incidents": self.parse_incidents,
            "trust": trust_report,
            "results": self.final_results,
            "reuse_account": reuse_account,
            "execution_invariants": self._execution_invariants(),
        }
        if compare_baseline is not None:
            from .compare import compare_results

            report["comparison"] = compare_results(compare_baseline, report)
        return report

    def _build_stage_records(
        self,
        scan_summaries: list[dict[str, Any]],
        agg_summaries: list[dict[str, Any]],
        merge_task: dict[str, Any],
        merge_runtime: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        task_audit_by_stage: dict[str, list[dict[str, Any]]] = {}
        for task in self.scan_tasks + self.agg_tasks + [merge_task]:
            runtime_item = self.runtime.get(task["task_id"], {})
            entries = [entry for entry in self.schedule_sequence if entry["task_id"] == task["task_id"]]
            task_audit_by_stage.setdefault(task["stage_id"], []).append(
                {
                    "task_id": task["task_id"],
                    "partition_id": task.get("partition_id"),
                    "partition_ref": task.get("partition_ref"),
                    "split_id": task.get("split_id"),
                    "bucket": task.get("bucket"),
                    "load_rows": task.get("load_rows"),
                    "duration_units": task.get("duration_units"),
                    "attempts": runtime_item.get("attempts", len(entries)),
                    "final_status": runtime_item.get("state", entries[-1]["status"] if entries else "unknown"),
                    "schedule_intervals": [
                        {
                            "attempt": entry["attempt"],
                            "start_logical_time": entry["start_logical_time"],
                            "end_logical_time": entry["end_logical_time"],
                            "status": entry["status"],
                        }
                        for entry in entries
                    ],
                }
            )

        for summary in scan_summaries + agg_summaries:
            stage_id = summary["stage_id"]
            audits = task_audit_by_stage.get(stage_id, [])
            failed = [item for item in audits if item["final_status"] == "failed_exhausted"]
            retried = [item for item in audits if item["attempts"] > 1]
            records.append(
                {
                    **summary,
                    "status": "completed_with_failed_tasks" if failed else "completed",
                    "failed_task_count": len(failed),
                    "retried_task_count": len(retried),
                    "task_audit": audits,
                }
            )
        merge_audit = task_audit_by_stage.get("STAGE_MERGE_QUERY", [])
        merge_state = merge_runtime[merge_task["task_id"]]["state"]
        records.append(
            {
                "stage_id": "STAGE_MERGE_QUERY",
                "stage_name": "查询结果合并",
                "stage_kind": "merge",
                "source": None,
                "depends_on": ["STAGE_AGG_TELEMETRY", "STAGE_AGG_OPENING"],
                "shuffle_boundary_after": False,
                "task_count": 1,
                "load_rows": merge_task["load_rows"],
                "planned_parallelism": 1,
                "effective_slot_parallelism": 1,
                "status": "completed" if merge_state == "succeeded" else "failed",
                "failed_task_count": 0 if merge_state == "succeeded" else 1,
                "retried_task_count": 1 if merge_runtime[merge_task["task_id"]]["attempts"] > 1 else 0,
                "parallelism_basis": "所有 query/source 分组聚合完成后，由单个合并任务按查询装配三指标。",
                "task_audit": merge_audit,
            }
        )
        return records

    def _build_reuse_account(self) -> dict[str, Any]:
        catalog_totals = {
            source: self.catalog["sources"][source]["total_rows"]
            for source in ("telemetry", "opening")
        }
        raw_rows_per_query = sum(catalog_totals.values())
        baseline_total = raw_rows_per_query * len(self.plans)

        successful_scan_rows = 0
        successful_emitted = 0
        successful_scan_tasks = 0
        for task in self.scan_tasks:
            result = self.task_results.get(task["task_id"])
            if result is not None:
                successful_scan_rows += int(result["rows_read"])
                successful_emitted += int(result["rows_emitted"])
                successful_scan_tasks += 1

        route_by_query: dict[str, dict[str, int]] = {}
        for plan in self.plans:
            qid = plan["query_id"]
            telemetry = self.route_counts["telemetry"][qid]
            opening = self.route_counts["opening"][qid]
            route_by_query[qid] = {
                "telemetry_routed_rows": telemetry,
                "opening_routed_rows": opening,
                "total_routed_rows": telemetry + opening,
            }

        total_routed = sum(item["total_routed_rows"] for item in route_by_query.values())
        sharing = self.bundle["sharing_report"]
        total_split_reads_baseline = len(self.plans) * len(self.scan_tasks)
        return {
            "query_count": len(self.plans),
            "catalog_raw_rows_by_source": catalog_totals,
            "raw_rows_per_independent_query": raw_rows_per_query,
            "baseline_scan_rows_total": baseline_total,
            "shared_scan_successful_task_count": successful_scan_tasks,
            "shared_scan_planned_task_count": len(self.scan_tasks),
            "shared_scan_rows_read": successful_scan_rows,
            "shared_scan_merged_candidate_rows": successful_emitted,
            "shared_scan_io_saved_rows": max(0, baseline_total - successful_scan_rows),
            "shared_scan_io_reuse_ratio": round(
                1 - successful_scan_rows / baseline_total, 6
            )
            if baseline_total
            else 0.0,
            "split_scan_reuse_ratio": round(
                1 - successful_scan_tasks / total_split_reads_baseline, 6
            )
            if total_split_reads_baseline
            else 0.0,
            "predicate_fragment_reuse_ratio": sharing["predicate_fragment_reuse_ratio"],
            "exact_shared_clause_group_count": len(sharing["exact_shared_clause_groups"]),
            "shared_clause_occurrences": sharing["shared_clause_occurrences"],
            "total_clause_occurrences": sharing["clause_occurrences"],
            "query_routed_rows": route_by_query,
            "total_query_routed_rows": total_routed,
            "candidate_to_routed_fanout_ratio": round(total_routed / successful_emitted, 4)
            if successful_emitted
            else 0.0,
            "accounting_notes": [
                "shared_scan_rows_read counts raw CSV rows inspected by successful shared scan tasks once per split/range.",
                "Merged candidate rows pass the OR predicate; query routed rows apply each complete predicate again.",
                "IO reuse compares one shared read of every split against Q independent full scans of every split.",
                "Predicate fragment reuse counts query predicate clauses whose canonical signature is shared by >=2 queries.",
            ],
        }

    def _execution_invariants(self) -> dict[str, Any]:
        slot_violations: list[dict[str, Any]] = []
        events: list[tuple[int, int, str]] = []
        for entry in self.schedule_sequence:
            events.append((entry["start_logical_time"], 1, entry["task_id"]))
            events.append((entry["end_logical_time"], -1, entry["task_id"]))
        active = 0
        peak = 0
        for moment, delta, task_id in sorted(events, key=lambda item: (item[0], item[1])):
            active += delta
            peak = max(peak, active)
            if active > self.slots:
                slot_violations.append({"moment": moment, "active": active, "task_id": task_id})
        retried_task_ids = {record["original_task_id"] for record in self.retry_records}
        other_task_attempts = [
            entry
            for entry in self.schedule_sequence
            if entry["task_id"] not in retried_task_ids and entry["attempt"] > 1
        ]
        return {
            "slot_limit": self.slots,
            "observed_peak_slots": peak,
            "slot_violations": slot_violations,
            "schedule_entry_count": len(self.schedule_sequence),
            "retry_record_count": len(self.retry_records),
            "retried_task_ids": sorted(retried_task_ids),
            "unexpected_retry_entries_for_unfailed_tasks": len(other_task_attempts),
            "only_failed_tasks_retried": not other_task_attempts,
            "stage_barrier_enforced": True,
        }


def duration_for_merge(plans: list[dict[str, Any]]) -> int:
    return max(1, len(plans) // 4)


def run_shared(
    root: str,
    output_path: str | Path | None = None,
    *,
    slots: int = 4,
    retry_limit: int = 2,
    scan_target_rows: int = DEFAULT_SCAN_TARGET_ROWS,
    agg_target_rows: int = DEFAULT_AGG_TARGET_ROWS,
    faults: FaultInjection | None = None,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    engine = SharedScanEngine(
        root,
        slots=slots,
        retry_limit=retry_limit,
        scan_target_rows=scan_target_rows,
        agg_target_rows=agg_target_rows,
        faults=faults,
    )
    report = engine.run(compare_baseline=baseline)
    if output_path is not None:
        write_json(output_path, report)
    return report
