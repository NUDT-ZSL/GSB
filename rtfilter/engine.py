"""Runtime-filter execution pipeline and ledger construction."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .bloom import BloomFilter, BloomFilterError, BloomSpec
from .config import FilterConfig
from .errors import (
    CODES,
    KeyNormalizationError,
    PartitionUnreadableError,
    StatsSummaryError,
)
from .partition import PartitionData, read_partition
from .plan import (
    Opportunity,
    PartitionMeta,
    QueryPlan,
    audit_opportunities,
    load_dim_rows,
)
from .query import QueryOutput, SqliteJoinRunner, compare_outputs
from .stats import PartitionStats, SelectivityEstimate


class RuntimeFilterRunner:
    """Runs the complete build/probe/verify/persist pipeline."""

    def __init__(
        self,
        plan: QueryPlan,
        config: FilterConfig,
        output_dir: Path,
    ):
        self.plan = plan
        self.config = config
        self.output_dir = output_dir
        self.filter_dir = output_dir / "filters"
        self.run_id = _new_run_id()
        self.started_at = _utc_now()
        self.opportunities: list[Opportunity] = []
        self.errors: list[dict[str, Any]] = []
        self.partition_ledger: list[dict[str, Any]] = []
        self.filter_ledger: list[dict[str, Any]] = []
        self.verification_ledger: list[dict[str, Any]] = []
        self.baseline_rows: list[dict[str, Any]] = []
        self.filtered_rows: list[dict[str, Any]] = []
        self.fact_table_info: dict[str, str] = {}
        self.query_output: QueryOutput | None = None
        self.baseline_output: QueryOutput | None = None
        self.accepted = False
        self.report: dict[str, Any] = {}
        self._probe_partitions: dict[str, list[PartitionMeta]] = {}
        self._probe_columns: dict[str, set[str]] = {}

    def run(self) -> dict[str, Any]:
        self.filter_dir.mkdir(parents=True, exist_ok=True)
        build_rows = load_dim_rows(self.plan)
        build_columns = self.plan.build_columns()
        for probe in self.plan.probe_sides:
            node = str(probe["node_id"])
            self._probe_partitions[node] = self.plan.partitions_for(node)
            self._probe_columns[node] = _safe_probe_columns(
                self._probe_partitions[node]
            )

        self.opportunities = audit_opportunities(
            self.plan,
            build_rows,
            self._probe_partitions,
            build_columns=build_columns,
            probe_columns=self._probe_columns,
        )
        self._record_opportunity_errors()
        self._build_filters()
        self._scan_partitions()
        self._execute_query(build_rows)
        self._persist()
        return self.report

    def _record_opportunity_errors(self) -> None:
        for opp in self.opportunities:
            if not opp.eligible:
                self._record_error(
                    stage="opportunity_audit",
                    code=opp.reason_code or "OPPORTUNITY_REJECTED",
                    message=opp.reason or "机会点不可用",
                    opportunity_id=opp.opportunity_id,
                    key_column=opp.build_column,
                    detail={
                        "build_node": opp.build_node,
                        "probe_node": opp.probe_node,
                        "build_column": opp.build_column,
                        "probe_column": opp.probe_column,
                        "partition_scope": opp.partition_scope,
                        "build_key_samples": opp.build_key_samples,
                        "build_null_samples": opp.build_null_samples,
                        "build_invalid_samples": opp.build_invalid_samples,
                    },
                )

    def _build_filters(self) -> None:
        if self.config.capacity <= 0:
            self._disable_all_eligible(
                "FILTER_CAPACITY_ZERO", {"capacity": self.config.capacity}
            )
            return
        if self.config.memory_limit_bytes <= 0:
            self._disable_all_eligible(
                "FILTER_MEMORY_LIMIT_ZERO",
                {"memory_limit_bytes": self.config.memory_limit_bytes},
            )
            return
        spec = BloomSpec(
            capacity=self.config.capacity,
            target_false_positive_rate=self.config.target_false_positive_rate,
            memory_limit_bytes=self.config.memory_limit_bytes,
            seed=self.config.hash_seed,
        )
        for opp in self.opportunities:
            if not opp.eligible:
                continue
            try:
                bloom = BloomFilter.create(spec, sorted(opp.candidate_keys))
                blob = bloom.to_bytes()
                roundtrip = BloomFilter.from_bytes(blob)
                version = hashlib.sha256(blob).hexdigest()
                filename = f"{_safe_name(opp.opportunity_id)}_{version[:16]}.bin"
                path = self.filter_dir / filename
                path.write_bytes(blob)
                opp.bloom = roundtrip
                opp.filter_blob = blob
                opp.filter_version = version
                opp.filter_blob_path = str(path.relative_to(self.output_dir))
            except BloomFilterError as exc:
                opp.eligible = False
                opp.reason_code = "FILTER_BUILD_FAILED"
                opp.reason = CODES["FILTER_BUILD_FAILED"].message
                self._record_error(
                    stage="filter_build",
                    code="FILTER_BUILD_FAILED",
                    message=str(exc),
                    opportunity_id=opp.opportunity_id,
                    key_column=opp.build_column,
                    detail={
                        "capacity": self.config.capacity,
                        "memory_limit_bytes": self.config.memory_limit_bytes,
                        "candidate_key_count": len(opp.candidate_keys),
                    },
                )

    def _disable_all_eligible(self, code: str, detail: dict[str, Any]) -> None:
        message = CODES[code].message
        for opp in self.opportunities:
            if not opp.eligible:
                continue
            opp.eligible = False
            opp.reason_code = code
            opp.reason = message
            self._record_error(
                stage="filter_build",
                code=code,
                message=message,
                opportunity_id=opp.opportunity_id,
                key_column=opp.build_column,
                detail={**detail, "partition_scope": opp.partition_scope},
            )

    def _scan_partitions(self) -> None:
        for node, partitions in self._probe_partitions.items():
            scope_opps = [
                opp
                for opp in self.opportunities
                if opp.probe_node == node
            ]
            for meta in partitions:
                self._scan_one_partition(node, meta, scope_opps)

    def _scan_one_partition(
        self,
        probe_node: str,
        meta: PartitionMeta,
        scope_opps: list[Opportunity],
    ) -> None:
        in_scope = [
            opp for opp in scope_opps if meta.partition_id in opp.partition_scope
        ]
        try:
            data = read_partition(meta)
        except PartitionUnreadableError as exc:
            self._record_error(
                stage="partition_scan",
                code="PARTITION_UNREADABLE",
                message=str(exc),
                partition_id=meta.partition_id,
                detail={**exc.detail, "probe_node": probe_node},
            )
            empty_filter_rows = [
                self._base_filter_row(opp, meta, None, readable=False)
                for opp in in_scope
            ]
            for row in empty_filter_rows:
                row.update(
                    {
                        "fallback": 1,
                        "fallback_code": "PARTITION_UNREADABLE",
                        "fallback_reason": exc.message,
                        "applied": 0,
                    }
                )
            self.filter_ledger.extend(empty_filter_rows)
            self.partition_ledger.append(
                self._partition_row(
                    meta,
                    total_rows=None,
                    retained_rows=0,
                    rows_cut=0,
                    active_filters=0,
                    fallback=1,
                    reasons=["PARTITION_UNREADABLE"],
                    filter_versions=[opp.filter_version for opp in in_scope if opp.filter_version],
                )
            )
            return

        if not self.fact_table_info:
            self.fact_table_info = dict(data.table_info)
        total_rows = len(data.rows)
        try:
            stats = PartitionStats.load(meta.path)
            stats_error: StatsSummaryError | None = None
        except StatsSummaryError as exc:
            stats = None
            stats_error = exc
            code = str(exc.detail.get("code") or exc.code)
            self._record_error(
                stage="stats_summary",
                code=code,
                message=str(exc),
                partition_id=meta.partition_id,
                detail={**exc.detail, "probe_node": probe_node},
            )

        filter_rows: list[dict[str, Any]] = []
        decisions: dict[str, bool] = {}
        for opp in in_scope:
            row, decision = self._evaluate_opportunity(
                opp, meta, data, stats, stats_error, total_rows
            )
            filter_rows.append(row)
            decisions[opp.opportunity_id] = decision

        built_rows = [row for opp, row in zip(in_scope, filter_rows) if opp.filter_blob]
        built_active = [
            row
            for opp, row in zip(in_scope, filter_rows)
            if opp.filter_blob and decisions[opp.opportunity_id]
        ]
        partition_fallback = bool(built_rows) and len(built_active) != len(built_rows)
        if partition_fallback:
            for opp, row in zip(in_scope, filter_rows):
                if not opp.filter_blob:
                    continue
                if not decisions[opp.opportunity_id]:
                    continue
                row.update(
                    {
                        "applied": 0,
                        "fallback": 1,
                        "fallback_code": "PARTITION_FILTER_FALLBACK",
                        "fallback_reason": CODES["PARTITION_FILTER_FALLBACK"].message,
                    }
                )
                decisions[opp.opportunity_id] = False

        active_opps = [
            opp
            for opp in in_scope
            if opp.filter_blob and decisions[opp.opportunity_id]
        ]
        retained = list(data.rows)
        for opp in active_opps:
            kept: list[dict[str, Any]] = []
            dropped = 0
            for fact_row in retained:
                if not self._row_passes(fact_row, [opp]):
                    dropped += 1
                    continue
                kept.append(fact_row)
            for filter_row in filter_rows:
                if filter_row["opportunity_id"] == opp.opportunity_id:
                    filter_row["rows_cut"] = dropped
                    break
            retained = kept
        rows_cut = total_rows - len(retained)

        for row in filter_rows:
            if not row["applied"]:
                row["rows_cut"] = 0
        self.filter_ledger.extend(filter_rows)

        reasons = [
            str(row["fallback_code"])
            for opp, row in zip(in_scope, filter_rows)
            if opp.filter_blob and row.get("fallback_code")
        ]
        if not active_opps and not reasons:
            reasons = [
                opp.reason_code
                for opp in in_scope
                if opp.reason_code
            ] or ["NO_FILTER_OPPORTUNITY"]
        self.partition_ledger.append(
            self._partition_row(
                meta,
                total_rows=total_rows,
                retained_rows=len(retained),
                rows_cut=rows_cut,
                active_filters=len(active_opps),
                fallback=1 if not active_opps else 0,
                reasons=reasons,
                filter_versions=[
                    opp.filter_version for opp in in_scope if opp.filter_version
                ],
            )
        )
        for row in data.rows:
            baseline = dict(row)
            baseline["_partition_id"] = meta.partition_id
            self.baseline_rows.append(baseline)
        for row in retained:
            filtered = dict(row)
            filtered["_partition_id"] = meta.partition_id
            self.filtered_rows.append(filtered)

    def _evaluate_opportunity(
        self,
        opp: Opportunity,
        meta: PartitionMeta,
        data: PartitionData,
        stats: PartitionStats | None,
        stats_error: StatsSummaryError | None,
        total_rows: int,
    ) -> tuple[dict[str, Any], bool]:
        row = self._base_filter_row(opp, meta, total_rows, readable=True)
        if not opp.eligible or opp.filter_blob is None:
            row.update(
                {
                    "fallback": 1,
                    "fallback_code": opp.reason_code or "FILTER_NOT_BUILT",
                    "fallback_reason": opp.reason or "过滤器未构建",
                    "applied": 0,
                }
            )
            return row, False
        if opp.probe_column not in data.columns:
            code = "PROBE_KEY_COLUMN_MISSING"
            self._record_error(
                stage="partition_scan",
                code=code,
                message=CODES[code].message,
                opportunity_id=opp.opportunity_id,
                partition_id=meta.partition_id,
                key_column=opp.probe_column,
            )
            row.update(
                {
                    "fallback": 1,
                    "fallback_code": code,
                    "fallback_reason": CODES[code].message,
                    "applied": 0,
                }
            )
            return row, False
        try:
            bloom = BloomFilter.from_bytes(opp.filter_blob)
        except BloomFilterError as exc:
            code = "FILTER_DESERIALIZE_FAILED"
            self._record_error(
                stage="filter_dispatch",
                code=code,
                message=str(exc),
                opportunity_id=opp.opportunity_id,
                partition_id=meta.partition_id,
                key_column=opp.probe_column,
                detail={"filter_version": opp.filter_version},
            )
            row.update(
                {
                    "fallback": 1,
                    "fallback_code": code,
                    "fallback_reason": CODES[code].message,
                    "deserialized": 0,
                    "applied": 0,
                }
            )
            return row, False
        row["deserialized"] = 1

        normalized_keys: list[str | None] = []
        invalid = 0
        for fact_row in data.rows:
            try:
                normalized_keys.append(
                    opp.probe_spec.normalize(fact_row.get(opp.probe_column))
                )
            except KeyNormalizationError:
                invalid += 1
        audit = bloom.audit(normalized_keys, opp.candidate_keys)
        row.update(
            {
                "fact_key_samples": audit.fact_key_samples,
                "null_key_samples": audit.null_key_samples,
                "distinct_fact_keys": audit.distinct_fact_keys,
                "non_member_rows": audit.non_member_samples,
                "non_member_cut_rows": audit.non_member_samples
                - audit.false_positive_samples,
                "false_positive_rows": audit.false_positive_samples,
                "false_positive_keys": audit.distinct_false_positive_keys,
                "actual_fpr": audit.false_positive_rate,
                "distinct_actual_fpr": audit.distinct_false_positive_rate,
                "normalization_errors": invalid,
            }
        )

        estimate: SelectivityEstimate | None = None
        estimate_error: StatsSummaryError | None = None
        if stats is not None:
            try:
                estimate = stats.estimate_hit_ratio(
                    opp.probe_column, opp.candidate_keys, opp.probe_spec
                )
                row["estimated_hit_ratio"] = estimate.estimated_hit_ratio
                row["estimated_hit_rows"] = estimate.estimated_hit_rows
            except StatsSummaryError as exc:
                estimate_error = exc
                code = str(exc.detail.get("code") or exc.code)
                self._record_error(
                    stage="stats_summary",
                    code=code,
                    message=str(exc),
                    opportunity_id=opp.opportunity_id,
                    partition_id=meta.partition_id,
                    key_column=opp.probe_column,
                    detail={**exc.detail, "filter_version": opp.filter_version},
                )

        reason_code: str | None = None
        reason_message: str | None = None
        if invalid:
            reason_code = "PROBE_KEY_NORMALIZATION_FAILED"
            reason_message = CODES[reason_code].message
            self._record_error(
                stage="partition_scan",
                code=reason_code,
                message=reason_message,
                opportunity_id=opp.opportunity_id,
                partition_id=meta.partition_id,
                key_column=opp.probe_column,
                detail={"invalid_key_count": invalid},
            )
        elif stats_error is not None:
            reason_code = str(stats_error.detail.get("code") or stats_error.code)
            reason_message = CODES.get(reason_code, CODES["STATS_HISTOGRAM_INVALID"]).message
        elif estimate_error is not None:
            reason_code = str(
                estimate_error.detail.get("code") or estimate_error.code
            )
            reason_message = CODES.get(
                reason_code, CODES["STATS_HISTOGRAM_INVALID"]
            ).message
        elif estimate is not None and not (
            estimate.estimated_hit_ratio < self.config.fallback_estimated_hit_ratio
        ):
            reason_code = "ESTIMATED_HIT_RATIO_ABOVE_THRESHOLD"
            reason_message = CODES[reason_code].message
        elif audit.false_positive_rate > self.config.max_false_positive_rate:
            reason_code = "FALSE_POSITIVE_RATE_EXCEEDED"
            reason_message = CODES[reason_code].message
            self._record_error(
                stage="fpr_audit",
                code=reason_code,
                message=reason_message,
                opportunity_id=opp.opportunity_id,
                partition_id=meta.partition_id,
                key_column=opp.probe_column,
                detail={
                    "actual_fpr": audit.false_positive_rate,
                    "max_false_positive_rate": self.config.max_false_positive_rate,
                    "false_positive_rows": audit.false_positive_samples,
                    "non_member_rows": audit.non_member_samples,
                    "filter_version": opp.filter_version,
                },
            )

        cut_if_applied = 0
        for key in normalized_keys:
            if key is None or key not in bloom:
                cut_if_applied += 1
        active = reason_code is None
        row.update(
            {
                "rows_cut_if_applied": cut_if_applied,
                "rows_retained_if_applied": total_rows - cut_if_applied,
                "fallback": 0 if active else 1,
                "fallback_code": reason_code,
                "fallback_reason": reason_message,
                "applied": 1 if active else 0,
                "filter_hash_count": bloom.hash_count,
                "filter_bit_count": bloom.bit_count,
                "filter_memory_bytes": bloom.bit_memory_bytes,
                "filter_predicted_fpr": bloom.predicted_false_positive_rate,
            }
        )
        return row, active

    def _row_passes(self, row: dict[str, Any], active_opps: list[Opportunity]) -> bool:
        for opp in active_opps:
            try:
                key = opp.probe_spec.normalize(row.get(opp.probe_column))
            except KeyNormalizationError:
                return False
            if key is None or opp.bloom is None or key not in opp.bloom:
                return False
        return True

    def _base_filter_row(
        self,
        opp: Opportunity,
        meta: PartitionMeta,
        total_rows: int | None,
        *,
        readable: bool,
    ) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "plan_id": self.plan.plan_id,
            "opportunity_id": opp.opportunity_id,
            "join_id": opp.join_id,
            "build_node": opp.build_node,
            "probe_node": opp.probe_node,
            "build_column": opp.build_column,
            "probe_column": opp.probe_column,
            "partition_id": meta.partition_id,
            "partition_path": str(meta.path),
            "clearing_date": meta.clearing_date,
            "merchant_bucket": meta.merchant_bucket,
            "partition_readable": 1 if readable else 0,
            "total_rows": total_rows,
            "rows_cut": 0,
            "rows_cut_if_applied": None,
            "rows_retained_if_applied": None,
            "fact_key_samples": None,
            "null_key_samples": None,
            "distinct_fact_keys": None,
            "non_member_rows": None,
            "non_member_cut_rows": None,
            "false_positive_rows": None,
            "false_positive_keys": None,
            "actual_fpr": None,
            "distinct_actual_fpr": None,
            "normalization_errors": None,
            "estimated_hit_ratio": None,
            "estimated_hit_rows": None,
            "fallback": None,
            "fallback_code": None,
            "fallback_reason": None,
            "filter_capacity": self.config.capacity,
            "filter_hash_count": None,
            "filter_bit_count": None,
            "filter_memory_bytes": None,
            "memory_limit_bytes": self.config.memory_limit_bytes,
            "filter_target_fpr": self.config.target_false_positive_rate,
            "filter_predicted_fpr": None,
            "max_false_positive_rate": self.config.max_false_positive_rate,
            "filter_version": opp.filter_version,
            "filter_blob_path": opp.filter_blob_path,
            "deserialized": 0,
            "applied": 0,
        }

    def _partition_row(
        self,
        meta: PartitionMeta,
        *,
        total_rows: int | None,
        retained_rows: int,
        rows_cut: int,
        active_filters: int,
        fallback: int,
        reasons: list[str],
        filter_versions: list[str],
    ) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "plan_id": self.plan.plan_id,
            "partition_id": meta.partition_id,
            "partition_path": str(meta.path),
            "clearing_date": meta.clearing_date,
            "merchant_bucket": meta.merchant_bucket,
            "total_rows": total_rows,
            "rows_retained": retained_rows,
            "rows_cut": rows_cut,
            "active_filter_count": active_filters,
            "fallback": fallback,
            "fallback_reasons_json": json.dumps(
                list(dict.fromkeys(reasons)), ensure_ascii=False, sort_keys=True
            ),
            "filter_versions_json": json.dumps(
                filter_versions, ensure_ascii=False, sort_keys=True
            ),
        }

    def _execute_query(self, build_rows: list[dict[str, Any]]) -> None:
        if self.fact_table_info:
            runner = SqliteJoinRunner(self.plan, build_rows, self.fact_table_info)
            self.baseline_output = runner.execute(
                self.baseline_rows, include_raw=True
            )
            self.query_output = runner.execute(
                self.filtered_rows, include_raw=True
            )
        else:
            self.baseline_output = QueryOutput([], [], [])
            self.query_output = QueryOutput([], [], [])
        verified, checks = compare_outputs(
            self.baseline_output, self.query_output
        )
        self.verification_ledger = [
            {
                "run_id": self.run_id,
                "plan_id": self.plan.plan_id,
                "check_type": check["check_type"],
                "status": check["status"],
                "partition_id": check.get("partition_id"),
                "key_value": check.get("key_value"),
                "detail_json": check.get("detail_json"),
            }
            for check in checks
        ]
        if not verified:
            self._record_error(
                stage="verification",
                code="RESULT_MISMATCH",
                message=CODES["RESULT_MISMATCH"].message,
                detail={
                    "mismatch_count": sum(
                        1 for check in checks if check["status"] == "MISMATCH"
                    ),
                    "checks": checks[:50],
                },
            )
        self.accepted = verified

    def _record_error(
        self,
        *,
        stage: str,
        code: str,
        message: str,
        opportunity_id: str | None = None,
        partition_id: str | None = None,
        key_column: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self.errors.append(
            {
                "run_id": self.run_id,
                "plan_id": self.plan.plan_id,
                "stage": stage,
                "code": code,
                "opportunity_id": opportunity_id,
                "partition_id": partition_id,
                "key_column": key_column,
                "message": message,
                "detail_json": json.dumps(
                    detail or {}, ensure_ascii=False, sort_keys=True, default=str
                ),
            }
        )

    def _persist(self) -> None:
        from .ledger import persist_run

        self.report = persist_run(self)


def _safe_probe_columns(partitions: list[PartitionMeta]) -> set[str]:
    for meta in partitions:
        try:
            conn = sqlite3.connect(f"file:{meta.path}?mode=ro", uri=True)
        except sqlite3.Error:
            continue
        try:
            columns = {
                str(row[1])
                for row in conn.execute(f"PRAGMA table_info({_quote_ident(meta.table)})")
            }
            if columns:
                return columns
        except sqlite3.Error:
            continue
        finally:
            conn.close()
    return set()


def _quote_ident(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _new_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{uuid.uuid4().hex[:8]}"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)[:120]
