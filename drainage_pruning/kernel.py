"""Partition pruning kernel with scan metrics and independent full-scan oracle."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from . import audit
from .partitions import (
    Partition,
    discover_partitions,
    make_missing_partition,
    read_inspection_records,
    read_telemetry,
)
from .predicates import (
    ParsedQuery,
    QueryParseError,
    effective_query_sql,
    parse_query_predicates,
)
from .timeutil import (
    TimestampError,
    boundary_endpoints,
    day_intersects_window,
    iter_days,
    normalize_timestamp,
    parse_timestamp,
    timestamp_sort_key,
)


class QueryExecutionError(RuntimeError):
    """Raised when the residual SQLite query cannot be executed."""


@dataclass
class QueryRequest:
    query_sql: str
    window_start: str | datetime
    window_end: str | datetime
    station_ids: Iterable[str]
    query_id: str | None = None


@dataclass
class QueryResultReport:
    payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return self.payload

    def __getitem__(self, key: str) -> Any:
        return self.payload[key]


@dataclass
class _ResultSet:
    columns: list[str] = field(default_factory=list)
    rows: list[tuple[Any, ...]] = field(default_factory=list)


def _json_value(value: Any) -> Any:
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return {"hex": value.hex()}
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def _json_rows(rows: list[tuple[Any, ...]]) -> list[list[Any]]:
    return [[_json_value(value) for value in row] for row in rows]


def _ratio_reduction(before: int | None, after: int | None) -> dict[str, Any]:
    if before is None or after is None:
        return {
            "before": before,
            "after": after,
            "reduced_by": None,
            "reduced_ratio": None,
            "reduced_percent": None,
        }
    reduced_by = before - after
    ratio = reduced_by / before if before else 0.0
    return {
        "before": before,
        "after": after,
        "reduced_by": reduced_by,
        "reduced_ratio": ratio,
        "reduced_percent": round(ratio * 100, 6),
    }


def _normalize_station_ids(station_ids: Iterable[str]) -> tuple[list[str], bool]:
    seen: set[str] = set()
    normalized: list[str] = []
    for station in station_ids:
        text = str(station).strip()
        if not text or text.startswith("#"):
            continue
        # A line may contain a comma-separated station list.
        for part in text.split(","):
            value = part.strip()
            if not value or value in seen:
                continue
            seen.add(value)
            normalized.append(value)
    return normalized, len(normalized) == 0


def _operator(
    partition_id: str,
    suffix: str,
    kind: str,
    input_rows: int,
    hit_rows: int,
    output_rows: int,
    *,
    predicate_ordinal: int | None = None,
    description: str = "",
    parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "partition_id": partition_id,
        "operator_id": f"{partition_id}:{suffix}",
        "operator_kind": kind,
        "predicate_ordinal": predicate_ordinal,
        "input_rows": input_rows,
        "filter_hit_rows": hit_rows,
        "output_rows": output_rows,
        "details": {
            "description": description,
            "parameters": parameters or {},
        },
    }


def _result_column_indices(columns: list[str]) -> tuple[int, int]:
    station_index: int | None = None
    time_index: int | None = None
    for index, column in enumerate(columns):
        lowered = column.lower()
        if station_index is None and (
            "station_id" in lowered
            or lowered in {"station", "site", "site_id", "sid"}
        ):
            station_index = index
        if time_index is None and (
            "collected_at" in lowered
            or "collect_time" in lowered
            or "sample_time" in lowered
            or lowered in {"time", "ts", "timestamp"}
        ):
            time_index = index
    if station_index is None and columns:
        station_index = 0
    if time_index is None and len(columns) > 1:
        time_index = 1
    return (station_index if station_index is not None else 0,
            time_index if time_index is not None else min(1, max(0, len(columns) - 1)))


def _sort_result(columns: list[str], rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    if not rows:
        return []
    station_index, time_index = _result_column_indices(columns)
    if not columns:
        return rows

    def key(row: tuple[Any, ...]) -> tuple[Any, ...]:
        station = row[station_index] if station_index < len(row) else None
        time_value = row[time_index] if time_index < len(row) else None
        time_key = timestamp_sort_key(time_value)
        return (str(station), time_key, tuple(row))

    return sorted(rows, key=key)


class QueryKernel:
    """Build reports for pruned scans and independently verify them."""

    def __init__(
        self,
        partitions_dir: str | Path,
        inspections_dir: str | Path | None = None,
        audit_db: str | Path | None = None,
    ) -> None:
        self.partitions_dir = Path(partitions_dir)
        self.inspections_dir = (
            Path(inspections_dir) if inspections_dir is not None else None
        )
        self.audit_db = Path(audit_db) if audit_db is not None else None

    def execute(
        self,
        request: QueryRequest,
        *,
        persist: bool = True,
        run_benchmark: bool = True,
    ) -> QueryResultReport:
        start_text = str(request.window_start).strip()
        end_text = str(request.window_end).strip()
        runtime_start = parse_timestamp(start_text)
        runtime_end = parse_timestamp(
            end_text,
            end_of_day=len(end_text) == 10 and end_text[4:5] == "-" and end_text[7:8] == "-",
        )
        if runtime_end < runtime_start:
            raise QueryParseError("外部时间窗口终点早于起点")

        station_ids, empty_station_list = _normalize_station_ids(request.station_ids)
        query_id = request.query_id or (
            "q-"
            + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            + "-"
            + uuid.uuid4().hex[:10]
        )

        sql = request.query_sql.strip()
        if not sql:
            raise QueryParseError("查询 SQL 不能为空")

        try:
            existing = discover_partitions(self.partitions_dir)
        except FileNotFoundError:
            existing = {}
        if not self.partitions_dir.exists():
            # An empty station list is still a valid diagnostic-only request.
            if not empty_station_list:
                raise FileNotFoundError(f"分区目录不存在: {self.partitions_dir}")

        parsed = parse_query_predicates(
            sql, runtime_start, runtime_end, station_ids
        )
        effective_sql = effective_query_sql(sql, runtime_start, runtime_end)

        partition_state = self._classify_partitions(
            existing=existing,
            station_ids=station_ids,
            empty_station_list=empty_station_list,
            runtime_start=runtime_start,
            runtime_end=runtime_end,
        )
        scanned = [
            item for item in partition_state if item["scanned"]
        ]
        pruned = [
            item for item in partition_state if not item["scanned"]
        ]

        diagnostics = self._diagnostics(
            empty_station_list=empty_station_list,
            station_ids=station_ids,
            scanned=scanned,
            pruned=pruned,
            parsed=parsed,
        )

        operators: list[dict[str, Any]] = []
        selected_rows: list[dict[str, Any]] = []
        scan_station_ids = sorted(
            {
                item["station_id"] for item in scanned if not item["missing"]
            }
        )

        if empty_station_list:
            for item in scanned:
                item["input_rows"] = 0
                item["output_rows"] = 0
                item["filter_hit_rows"] = 0
            pruned_result = _ResultSet()
        else:
            for item in scanned:
                partition = Partition(
                    station_id=item["station_id"],
                    partition_date=date.fromisoformat(item["partition_date"]),
                    path=Path(item["path"]),
                    exists=item["exists"],
                )
                rows, partition_operators = self._scan_partition(
                    partition=partition,
                    parsed=parsed,
                    runtime_start=runtime_start,
                    runtime_end=runtime_end,
                    station_ids=station_ids,
                )
                operators.extend(partition_operators)
                selected_rows.extend(rows)
                item.update(partition_operators[-1]["details"]["partition_summary"])

            inspections = self._load_inspections(scan_station_ids)
            pruned_result = self._execute_sql(
                effective_sql,
                telemetry_rows=selected_rows,
                inspection_rows=inspections,
                station_ids=station_ids,
            )

        benchmark_result = _ResultSet()
        benchmark_info: dict[str, Any]
        raw_before_rows: int | None
        if not run_benchmark:
            benchmark_info = {
                "enabled": False,
                "reason": "disabled_by_caller",
                "partition_count": len(existing),
                "raw_rows_scanned": None,
                "runtime_scope_rows_loaded": None,
                "result_count": None,
                "columns": [],
            }
            raw_before_rows = self._count_existing_rows(existing) if existing else 0
        elif empty_station_list:
            benchmark_info = {
                "enabled": False,
                "reason": "empty_station_list_short_circuit",
                "partition_count": 0,
                "raw_rows_scanned": 0,
                "runtime_scope_rows_loaded": 0,
                "result_count": 0,
                "columns": [],
            }
            raw_before_rows = 0
        else:
            benchmark_result, benchmark_info, raw_before_rows, origin_map = (
                self._run_full_scan_benchmark(
                    existing=existing,
                    effective_sql=effective_sql,
                    runtime_start=runtime_start,
                    runtime_end=runtime_end,
                    station_ids=station_ids,
                )
            )
            benchmark_info["origin_map"] = origin_map

        consistency = self._compare_results(
            columns=pruned_result.columns,
            pruned_rows=pruned_result.rows,
            benchmark_columns=benchmark_result.columns,
            benchmark_rows=benchmark_result.rows,
            parsed=parsed,
            runtime_start=runtime_start,
            runtime_end=runtime_end,
            station_ids=station_ids,
            origin_map=benchmark_info.get("origin_map", {}),
            empty_station_list=empty_station_list,
        )
        if "origin_map" in benchmark_info:
            benchmark_info.pop("origin_map", None)

        scanned_existing_count = sum(
            1 for item in scanned if item["exists"]
        )
        missing_count = sum(1 for item in scanned if item["missing"])
        all_filtered_count = sum(
            1 for item in scanned if item["all_rows_filtered"]
        )
        scanned_input_rows = sum(item["input_rows"] for item in scanned)
        pushdown_output_rows = sum(item["output_rows"] for item in scanned)

        partition_reduction = _ratio_reduction(
            len(existing),
            scanned_existing_count,
        )
        row_reduction = _ratio_reduction(
            raw_before_rows,
            scanned_input_rows if not empty_station_list else 0,
        )
        benchmark_output_rows = (
            len(benchmark_result.rows) if benchmark_info["enabled"] else 0
        )
        result_reduction = _ratio_reduction(
            benchmark_output_rows,
            len(pruned_result.rows),
        )

        stats = {
            "partition_counts": {
                "before_pruning": len(existing),
                "scanned": len(scanned),
                "scanned_existing": scanned_existing_count,
                "missing_partition_scans": missing_count,
                "pruned": len(pruned),
                "all_rows_filtered_after_scan": all_filtered_count,
            },
            "row_counts": {
                "before_pruning": raw_before_rows,
                "scan_input_rows": scanned_input_rows,
                "pushdown_output_rows": pushdown_output_rows,
                "query_result_rows": len(pruned_result.rows),
                "full_scan_benchmark_result_rows": benchmark_output_rows,
            },
            "reduction": {
                "scan_partitions": partition_reduction,
                "scan_rows": row_reduction,
                "result_rows": result_reduction,
            },
            "measurement_note": (
                "空站点列表触发短路，不读取历史分区。"
                if empty_station_list
                else "全量剖面用于统计裁剪前规模；裁剪路径只读取被保留的现有分区。"
            ),
        }

        all_items = sorted(partition_state, key=lambda item: item["partition_id"])
        scanned_items = [item for item in all_items if item["scanned"]]
        pruned_items = [item for item in all_items if not item["scanned"]]
        boundary_hits = [
            {
                "partition_id": item["partition_id"],
                "station_id": item["station_id"],
                "partition_date": item["partition_date"],
                "endpoint": endpoint,
                "boundary_timestamp": (
                    normalize_timestamp(runtime_start)
                    if endpoint == "start"
                    else normalize_timestamp(runtime_end)
                ),
                "retained": True,
            }
            for item in scanned_items
            for endpoint in item["boundary_endpoints"]
        ]

        result_payload = {
            "columns": pruned_result.columns,
            "rows": _json_rows(pruned_result.rows),
            "row_count": len(pruned_result.rows),
            "sort_order": ["station_id", "collected_at"],
        }
        benchmark_payload = {
            "enabled": benchmark_info["enabled"],
            "reason": benchmark_info["reason"],
            "partition_count": benchmark_info["partition_count"],
            "raw_rows_scanned": benchmark_info["raw_rows_scanned"],
            "runtime_scope_rows_loaded": benchmark_info["runtime_scope_rows_loaded"],
            "result_count": benchmark_info["result_count"],
            "columns": benchmark_result.columns,
            "sql_execution": "独立的 SQLite 全分区装载后执行原始查询",
        }

        predicate_decisions = [decision.as_dict() for decision in parsed.decisions]
        report = {
            "schema_version": "1.0",
            "query_id": query_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "query_sql": sql,
            "effective_query_sql": effective_sql,
            "runtime": {
                "window_start": normalize_timestamp(runtime_start),
                "window_end": normalize_timestamp(runtime_end),
                "station_ids": station_ids,
                "station_list_empty": empty_station_list,
                "station_list_size": len(station_ids),
            },
            "diagnostics": diagnostics,
            "predicates": predicate_decisions,
            "predicate_decisions": predicate_decisions,
            "predicate_summary": {
                "total": len(parsed.decisions),
                "pushable": sum(1 for d in parsed.decisions if d.pushable),
                "blocked": sum(1 for d in parsed.decisions if not d.pushable),
            },
            "partitions": {
                "scanned": scanned_items,
                "pruned": pruned_items,
                "all": all_items,
                "scanned_ids": [item["partition_id"] for item in scanned_items],
                "pruned_ids": [item["partition_id"] for item in pruned_items],
            },
            "scan_partition_ids": [item["partition_id"] for item in scanned_items],
            "pruned_partition_ids": [item["partition_id"] for item in pruned_items],
            "boundary_hits": boundary_hits,
            "operators": operators,
            "operator_metrics": operators,
            "stats": stats,
            "benchmark": benchmark_payload,
            "consistency": consistency,
            "result": result_payload,
            "audit": {
                "db_path": str(self.audit_db) if self.audit_db else None,
                "persisted": bool(persist and self.audit_db),
            },
        }

        if persist and self.audit_db is not None:
            audit.save_query_report(self.audit_db, report)

        return QueryResultReport(report)

    def _classify_partitions(
        self,
        *,
        existing: dict[str, Partition],
        station_ids: list[str],
        empty_station_list: bool,
        runtime_start: datetime,
        runtime_end: datetime,
    ) -> list[dict[str, Any]]:
        station_set = set(station_ids)
        items: dict[str, dict[str, Any]] = {}

        for partition_id, partition in existing.items():
            reasons: list[dict[str, str]] = []
            if empty_station_list:
                reasons.append(
                    {
                        "code": "empty_station_list",
                        "message": "站点列表为空，禁止退化为全量扫描。",
                    }
                )
            elif partition.station_id not in station_set:
                reasons.append(
                    {
                        "code": "station_not_in_runtime_list",
                        "message": (
                            f"站点 {partition.station_id} 不在运行时重点站点列表中。"
                        ),
                    }
                )

            intersects = day_intersects_window(
                partition.partition_date, runtime_start, runtime_end
            )
            if not intersects:
                reasons.append(
                    {
                        "code": "date_outside_runtime_window",
                        "message": (
                            f"分区日期 {partition.partition_date.isoformat()} "
                            f"与窗口 {normalize_timestamp(runtime_start)}"
                            f"~{normalize_timestamp(runtime_end)} 无交集。"
                        ),
                    }
                )

            scanned = not reasons
            endpoints = (
                boundary_endpoints(
                    partition.partition_date, runtime_start, runtime_end
                )
                if scanned
                else []
            )
            items[partition_id] = {
                "partition_id": partition_id,
                "station_id": partition.station_id,
                "partition_date": partition.partition_date.isoformat(),
                "path": str(partition.path),
                "scanned": scanned,
                "exists": True,
                "missing": False,
                "prune_reason": reasons[0]["code"] if reasons else None,
                "prune_basis": reasons,
                "boundary_endpoints": endpoints,
                "input_rows": 0,
                "filter_hit_rows": 0,
                "output_rows": 0,
                "all_rows_filtered": False,
            }

        if not empty_station_list:
            for station_id in station_ids:
                for day in iter_days(runtime_start, runtime_end):
                    partition_id = f"{station_id}/{day.isoformat()}"
                    if partition_id in existing:
                        continue
                    missing = make_missing_partition(
                        self.partitions_dir, station_id, day
                    )
                    items[partition_id] = {
                        "partition_id": partition_id,
                        "station_id": station_id,
                        "partition_date": day.isoformat(),
                        "path": str(missing.path),
                        "scanned": True,
                        "exists": False,
                        "missing": True,
                        "prune_reason": None,
                        "prune_basis": [],
                        "boundary_endpoints": boundary_endpoints(
                            day, runtime_start, runtime_end
                        ),
                        "input_rows": 0,
                        "filter_hit_rows": 0,
                        "output_rows": 0,
                        "all_rows_filtered": False,
                    }
        return list(items.values())

    def _diagnostics(
        self,
        *,
        empty_station_list: bool,
        station_ids: list[str],
        scanned: list[dict[str, Any]],
        pruned: list[dict[str, Any]],
        parsed: ParsedQuery,
    ) -> dict[str, Any]:
        warnings: list[str] = []
        pushable_kinds = {d.kind for d in parsed.decisions if d.pushable}
        if "collection_time_range" not in pushable_kinds:
            warnings.append(
                "查询 SQL 未提供可下推的采集时刻谓词；运行时窗口仍作为权威扫描边界。"
            )
        if "station_equality" not in pushable_kinds:
            warnings.append(
                "查询 SQL 未提供可下推的站点等值谓词；运行时站点列表仍作为权威扫描边界。"
            )

        if empty_station_list:
            code = "empty_station_list"
            message = (
                "站点列表为空：扫描清单为空、结果集为空；"
                "这是空列表短路，不是“站点列表非空但无匹配分区”。"
            )
        elif not any(item["exists"] for item in scanned):
            code = "no_matching_partitions"
            missing_count = sum(1 for item in scanned if item["missing"])
            message = (
                f"站点列表非空（{len(station_ids)} 个），但运行窗口内没有匹配的现有分区；"
                f"{missing_count} 个缺失日期分区已按扫描零行记账。"
            )
        else:
            code = "ok"
            message = (
                f"共保留 {len(scanned)} 个扫描分区，裁剪 {len(pruned)} 个历史分区。"
            )

        return {
            "code": code,
            "message": message,
            "empty_station_list": empty_station_list,
            "station_list_size": len(station_ids),
            "missing_partition_scans": sum(
                1 for item in scanned if item["missing"]
            ),
            "warnings": warnings,
        }

    def _scan_partition(
        self,
        *,
        partition: Partition,
        parsed: ParsedQuery,
        runtime_start: datetime,
        runtime_end: datetime,
        station_ids: list[str],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        partition_id = partition.partition_id
        rows = read_telemetry(partition.path) if partition.exists else []
        operators: list[dict[str, Any]] = [
            _operator(
                partition_id,
                "scan",
                "partition_scan",
                len(rows),
                len(rows),
                len(rows),
                description=(
                    "读取缺失分区，输入按零行计"
                    if not partition.exists
                    else "读取分区全部遥测行"
                ),
                parameters={
                    "path": str(partition.path),
                    "exists": partition.exists,
                },
            )
        ]

        candidate_rows = list(rows)
        station_set = set(station_ids)

        def runtime_window(row: dict[str, object], parser: Callable[[str], datetime]) -> bool:
            value = parser(str(row.get("collected_at", "")))
            return runtime_start <= value <= runtime_end

        def runtime_station(row: dict[str, object], _parser: Callable[[str], datetime]) -> bool:
            return str(row.get("station_id", "")) in station_set

        runtime_filters = [
            (
                "filter:runtime_window",
                0,
                "runtime_time_window_filter",
                "运行时时间窗口",
                runtime_window,
                {
                    "window_start": normalize_timestamp(runtime_start),
                    "window_end": normalize_timestamp(runtime_end),
                },
            ),
            (
                "filter:runtime_stations",
                None,
                "runtime_station_list_filter",
                "运行时重点站点列表",
                runtime_station,
                {"station_ids": sorted(station_set)},
            ),
        ]
        query_filters = [
            (
                f"filter:p{decision.ordinal}",
                decision.ordinal,
                "pushdown_predicate_filter",
                decision.raw_text,
                decision.filter.evaluate,
                decision.parameters,
            )
            for decision in parsed.decisions
            if decision.pushable and decision.filter is not None
        ]

        for suffix, ordinal, kind, description, evaluator, parameters in (
            runtime_filters + query_filters
        ):
            stage_input = len(candidate_rows)
            hits: list[dict[str, Any]] = []
            for row in candidate_rows:
                try:
                    matched = bool(evaluator(row, parse_timestamp))
                except (TimestampError, ValueError, TypeError):
                    matched = False
                if matched:
                    hits.append(row)
            operators.append(
                _operator(
                    partition_id,
                    suffix,
                    kind,
                    stage_input,
                    stage_input if kind == "partition_scan" else len(hits),
                    len(hits),
                    predicate_ordinal=ordinal,
                    description=description,
                    parameters=parameters,
                )
            )
            candidate_rows = hits

        summary = {
            "input_rows": len(rows),
            "filter_hit_rows": len(candidate_rows),
            "output_rows": len(candidate_rows),
            "all_rows_filtered": bool(rows) and not candidate_rows,
            "missing": not partition.exists,
        }
        operators[-1]["details"]["partition_summary"] = summary
        return candidate_rows, operators

    def _load_inspections(self, station_ids: Iterable[str]) -> list[dict[str, object]]:
        if self.inspections_dir is None:
            return []
        return read_inspection_records(self.inspections_dir, station_ids)

    def _execute_sql(
        self,
        sql: str,
        *,
        telemetry_rows: list[dict[str, object]],
        inspection_rows: list[dict[str, object]],
        station_ids: list[str],
    ) -> _ResultSet:
        connection = sqlite3.connect(":memory:")
        try:
            connection.executescript(
                """
                CREATE TABLE telemetry (
                    station_id TEXT NOT NULL,
                    collected_at TEXT NOT NULL,
                    level_m REAL,
                    flow_m3s REAL,
                    device_status TEXT
                );
                CREATE INDEX telemetry_station_time
                    ON telemetry (station_id, collected_at);
                CREATE TABLE inspection_records (
                    station_id TEXT NOT NULL,
                    inspected_at TEXT NOT NULL,
                    anomaly_flag INTEGER,
                    note TEXT
                );
                CREATE INDEX inspection_station_time
                    ON inspection_records (station_id, inspected_at);
                CREATE TEMP TABLE __runtime_stations (
                    station_id TEXT PRIMARY KEY
                );
                """
            )
            connection.executemany(
                "INSERT INTO telemetry "
                "(station_id, collected_at, level_m, flow_m3s, device_status) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (
                        row["station_id"],
                        row["collected_at"],
                        row["level_m"],
                        row["flow_m3s"],
                        row["device_status"],
                    )
                    for row in telemetry_rows
                ],
            )
            connection.executemany(
                "INSERT INTO inspection_records "
                "(station_id, inspected_at, anomaly_flag, note) "
                "VALUES (?, ?, ?, ?)",
                [
                    (
                        row["station_id"],
                        row["inspected_at"],
                        row["anomaly_flag"],
                        row["note"],
                    )
                    for row in inspection_rows
                ],
            )
            connection.executemany(
                "INSERT INTO __runtime_stations (station_id) VALUES (?)",
                [(station,) for station in station_ids],
            )
            try:
                cursor = connection.execute(sql)
                columns = [description[0] for description in cursor.description or []]
                result_rows = [tuple(row) for row in cursor.fetchall()]
            except sqlite3.Error as exc:
                raise QueryExecutionError(f"查询执行失败: {exc}") from exc
            return _ResultSet(columns=columns, rows=_sort_result(columns, result_rows))
        finally:
            connection.close()

    def _count_existing_rows(self, existing: dict[str, Partition]) -> int | None:
        if not existing:
            return 0
        total = 0
        try:
            from .partitions import count_telemetry

            for partition in existing.values():
                total += count_telemetry(partition.path)
            return total
        except sqlite3.Error:
            return None

    def _run_full_scan_benchmark(
        self,
        *,
        existing: dict[str, Partition],
        effective_sql: str,
        runtime_start: datetime,
        runtime_end: datetime,
        station_ids: list[str],
    ) -> tuple[_ResultSet, dict[str, Any], int, dict[tuple[str, str], dict[str, Any]]]:
        raw_rows_scanned = 0
        runtime_rows: list[dict[str, object]] = []
        origin_map: dict[tuple[str, str], dict[str, Any]] = {}
        station_set = set(station_ids)
        for partition in existing.values():
            for row in read_telemetry(partition.path):
                raw_rows_scanned += 1
                try:
                    row_time = parse_timestamp(str(row["collected_at"]))
                except TimestampError:
                    continue
                if not (runtime_start <= row_time <= runtime_end):
                    continue
                if str(row["station_id"]) not in station_set:
                    continue
                runtime_rows.append(row)
                key = (
                    str(row["station_id"]),
                    normalize_timestamp(str(row["collected_at"])),
                )
                origin_map[key] = {
                    "partition_id": partition.partition_id,
                    "row": row,
                }

        all_station_ids = sorted(set(existing_station_ids(existing)) | station_set)
        inspections = self._load_inspections(all_station_ids)
        result = self._execute_sql(
            effective_sql,
            telemetry_rows=runtime_rows,
            inspection_rows=inspections,
            station_ids=station_ids,
        )
        info = {
            "enabled": True,
            "reason": "full_partition_scan_no_partition_pruning",
            "partition_count": len(existing),
            "raw_rows_scanned": raw_rows_scanned,
            "runtime_scope_rows_loaded": len(runtime_rows),
            "result_count": len(result.rows),
            "columns": result.columns,
        }
        return result, info, raw_rows_scanned, origin_map

    def _compare_results(
        self,
        *,
        columns: list[str],
        pruned_rows: list[tuple[Any, ...]],
        benchmark_columns: list[str],
        benchmark_rows: list[tuple[Any, ...]],
        parsed: ParsedQuery,
        runtime_start: datetime,
        runtime_end: datetime,
        station_ids: list[str],
        origin_map: dict[tuple[str, str], dict[str, Any]],
        empty_station_list: bool,
    ) -> dict[str, Any]:
        pruned_rows = _sort_result(columns, pruned_rows)
        benchmark_rows = _sort_result(benchmark_columns, benchmark_rows)
        if empty_station_list:
            return {
                "consistent": True,
                "status": "empty_station_list_short_circuit",
                "rows_compared": 0,
                "pruned_result_count": 0,
                "benchmark_result_count": 0,
                "first_mismatch": None,
                "comparison_order": ["station_id", "collected_at"],
                "note": "空站点列表按业务规则短路；裁剪结果与基准语义均为空。",
            }

        compared = 0
        limit = max(len(pruned_rows), len(benchmark_rows))
        for index in range(limit):
            pruned_row = pruned_rows[index] if index < len(pruned_rows) else None
            benchmark_row = benchmark_rows[index] if index < len(benchmark_rows) else None
            if pruned_row == benchmark_row:
                compared += 1
                continue

            station_index, time_index = _result_column_indices(
                columns or benchmark_columns
            )
            source_row = pruned_row if pruned_row is not None else benchmark_row
            station_value: Any = None
            time_value: Any = None
            if source_row is not None and columns:
                if station_index < len(source_row):
                    station_value = source_row[station_index]
                if time_index < len(source_row):
                    time_value = source_row[time_index]

            partition_id = ""
            normalized_time = ""
            if time_value is not None:
                try:
                    normalized_time = normalize_timestamp(str(time_value))
                except TimestampError:
                    normalized_time = str(time_value)
            key = (str(station_value), normalized_time)
            origin = origin_map.get(key)
            if origin is not None:
                partition_id = origin["partition_id"]
                source_row_dict = origin["row"]
            else:
                source_row_dict = None
                if station_value is not None and time_value is not None:
                    try:
                        day = parse_timestamp(str(time_value)).date().isoformat()
                        partition_id = f"{station_value}/{day}"
                    except TimestampError:
                        partition_id = ""

            if pruned_row is None:
                mismatch_kind = "missing_in_pruned_result"
                divergent = self._divergent_predicate(
                    source_row_dict,
                    parsed=parsed,
                    runtime_start=runtime_start,
                    runtime_end=runtime_end,
                    station_ids=station_ids,
                )
            elif benchmark_row is None:
                mismatch_kind = "extra_in_pruned_result"
                divergent = "query_residual_or_projection"
            else:
                mismatch_kind = "row_value_difference"
                divergent = self._row_difference_predicate(
                    columns, benchmark_columns, pruned_row, benchmark_row
                )
            return {
                "consistent": False,
                "status": "mismatch",
                "rows_compared": compared,
                "pruned_result_count": len(pruned_rows),
                "benchmark_result_count": len(benchmark_rows),
                "first_mismatch": {
                    "row_index": index,
                    "kind": mismatch_kind,
                    "partition_id": partition_id or None,
                    "station_id": station_value,
                    "collected_at": time_value,
                    "divergent_predicate": divergent,
                    "pruned_row": _json_rows([pruned_row])[0] if pruned_row else None,
                    "benchmark_row": (
                        _json_rows([benchmark_row])[0] if benchmark_row else None
                    ),
                },
                "comparison_order": ["station_id", "collected_at"],
                "note": "逐行比较全部返回列。",
            }

        return {
            "consistent": True,
            "status": "passed",
            "rows_compared": compared,
            "pruned_result_count": len(pruned_rows),
            "benchmark_result_count": len(benchmark_rows),
            "first_mismatch": None,
            "comparison_order": ["station_id", "collected_at"],
            "result_digest": hashlib.sha256(
                json.dumps(_json_rows(pruned_rows), ensure_ascii=False, sort_keys=True)
                .encode("utf-8")
            ).hexdigest(),
            "note": "裁剪结果与全量扫描基准逐行一致。",
        }

    def _divergent_predicate(
        self,
        row: dict[str, Any] | None,
        *,
        parsed: ParsedQuery,
        runtime_start: datetime,
        runtime_end: datetime,
        station_ids: list[str],
    ) -> str:
        if row is None:
            return "unknown_source_row"
        if str(row.get("station_id", "")) not in set(station_ids):
            return "runtime_station_list"
        try:
            row_time = parse_timestamp(str(row.get("collected_at", "")))
        except TimestampError:
            return "timestamp_parse"
        if not (runtime_start <= row_time <= runtime_end):
            return "runtime_time_window"
        for decision in parsed.decisions:
            if not decision.pushable or decision.filter is None:
                continue
            try:
                if not decision.filter.evaluate(row, parse_timestamp):
                    return decision.raw_text
            except (TimestampError, ValueError, TypeError):
                return decision.raw_text
        return "runtime_time_window_partition_intersection"

    def _row_difference_predicate(
        self,
        pruned_columns: list[str],
        benchmark_columns: list[str],
        pruned_row: tuple[Any, ...],
        benchmark_row: tuple[Any, ...],
    ) -> str:
        pruned_by_name = dict(zip(pruned_columns, pruned_row))
        benchmark_by_name = dict(zip(benchmark_columns, benchmark_row))
        for column in pruned_columns:
            if column in benchmark_by_name and pruned_by_name[column] != benchmark_by_name[column]:
                return f"projection_column:{column}"
        return "row_order_or_duplicate_key"


def existing_station_ids(existing: dict[str, Partition]) -> set[str]:
    return {partition.station_id for partition in existing.values()}

