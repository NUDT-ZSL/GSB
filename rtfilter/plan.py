"""Query-plan loading, schema inspection and runtime-filter opportunity audit."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import CODES, KeyNormalizationError, PlanError
from .keycodec import KeySpec


def load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError as exc:
        raise PlanError(f"文件不存在: {path}") from exc
    except json.JSONDecodeError as exc:
        raise PlanError(f"JSON 解析失败: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise PlanError(f"JSON 顶层必须是对象: {path}")
    return value


def resolve_data_path(data_root: Path, relative: str | Path) -> Path:
    path = Path(relative)
    return path if path.is_absolute() else data_root / path


@dataclass
class PartitionMeta:
    partition_id: str
    path: Path
    table: str
    clearing_date: str | None = None
    merchant_bucket: Any = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Opportunity:
    opportunity_id: str
    join_id: str
    build_node: str
    probe_node: str
    build_column: str
    probe_column: str
    build_spec: KeySpec
    probe_spec: KeySpec
    filter_direction: str
    partition_scope: list[str]
    eligible: bool
    reason_code: str | None = None
    reason: str | None = None
    build_key_samples: int = 0
    build_null_samples: int = 0
    build_invalid_samples: int = 0
    candidate_keys: set[str] = field(default_factory=set)
    filter_version: str | None = None
    filter_blob_path: str | None = None
    filter_blob: bytes | None = None
    bloom: Any = None

    def to_audit_dict(self) -> dict[str, Any]:
        return {
            "opportunity_id": self.opportunity_id,
            "join_id": self.join_id,
            "build_node": self.build_node,
            "probe_node": self.probe_node,
            "join_key_column": self.build_column,
            "probe_key_column": self.probe_column,
            "build_key_type": self.build_spec.kind,
            "probe_key_type": self.probe_spec.kind,
            "filter_direction": self.filter_direction,
            "partition_scope": list(self.partition_scope),
            "eligible": self.eligible,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "build_key_samples": self.build_key_samples,
            "build_null_samples": self.build_null_samples,
            "build_invalid_samples": self.build_invalid_samples,
            "candidate_key_count": len(self.candidate_keys),
            "candidate_keys_preview": sorted(self.candidate_keys)[:10],
            "filter_version": self.filter_version,
            "filter_blob_path": self.filter_blob_path,
        }


class QueryPlan:
    """The subset of the plan contract needed by the execution engine."""

    def __init__(self, raw: dict[str, Any], data_root: Path):
        self.raw = raw
        self.data_root = data_root
        self.plan_id = str(raw.get("plan_id") or "unnamed-plan")
        self.build_side = raw.get("build_side") or {}
        self.probe_sides = raw.get("probe_sides") or []
        self.joins = raw.get("joins") or []
        self.aggregate = raw.get("aggregate") or {}
        self.error_detail = raw.get("error_detail") or {}
        self._validate()

    @classmethod
    def load(cls, path: Path, data_root: Path) -> "QueryPlan":
        return cls(load_json(path), data_root)

    def _validate(self) -> None:
        if not self.build_side:
            raise PlanError("计划缺少 build_side")
        if not self.build_side.get("database") or not self.build_side.get("table"):
            raise PlanError("build_side 缺少 database 或 table")
        if not self.probe_sides:
            raise PlanError("计划缺少 probe_sides")
        if not self.joins:
            raise PlanError("计划缺少 joins")
        self.build_node = str(self.build_side.get("node_id") or "build")
        self.probe_by_id: dict[str, dict[str, Any]] = {}
        for probe in self.probe_sides:
            node_id = str(probe.get("node_id") or "")
            if not node_id:
                raise PlanError("probe_side 缺少 node_id")
            if node_id in self.probe_by_id:
                raise PlanError(f"probe_side node_id 重复: {node_id}")
            if not probe.get("partition_manifest"):
                raise PlanError(f"probe_side {node_id} 缺少 partition_manifest")
            if not probe.get("table"):
                raise PlanError(f"probe_side {node_id} 缺少 table")
            self.probe_by_id[node_id] = probe
        for join in self.joins:
            if not join.get("join_id"):
                raise PlanError("join 缺少 join_id")
            if str(join.get("build_node")) != self.build_node:
                raise PlanError(
                    f"join {join.get('join_id')} 的 build_node 与 build_side 不一致"
                )
            probe_node = str(join.get("probe_node") or "")
            if probe_node not in self.probe_by_id:
                raise PlanError(
                    f"join {join.get('join_id')} 引用了未知 probe_node: {probe_node}"
                )
            if not join.get("keys"):
                raise PlanError(f"join {join.get('join_id')} 缺少 keys")

    @property
    def dim_db_path(self) -> Path:
        return resolve_data_path(self.data_root, self.build_side["database"])

    def partitions_for(self, probe_node: str) -> list[PartitionMeta]:
        probe = self.probe_by_id[probe_node]
        manifest_path = resolve_data_path(
            self.data_root, probe["partition_manifest"]
        )
        manifest = load_json(manifest_path)
        raw_parts = manifest.get("partitions")
        if not isinstance(raw_parts, list) or not raw_parts:
            raise PlanError(f"分区清单为空: {manifest_path}")
        partitions: list[PartitionMeta] = []
        for item in raw_parts:
            if not isinstance(item, dict) or not item.get("partition_id") or not item.get("path"):
                raise PlanError(f"分区清单条目缺少 partition_id/path: {manifest_path}")
            partitions.append(
                PartitionMeta(
                    partition_id=str(item["partition_id"]),
                    path=resolve_data_path(self.data_root, item["path"]),
                    table=str(item.get("table") or probe["table"]),
                    clearing_date=item.get("clearing_date"),
                    merchant_bucket=item.get("merchant_bucket"),
                    extra=item,
                )
            )
        return partitions

    def build_columns(self) -> set[str]:
        return _sqlite_columns(self.dim_db_path, str(self.build_side["table"]))

    def probe_columns(self, probe_node: str) -> set[str]:
        probe = self.probe_by_id[probe_node]
        partitions = self.partitions_for(probe_node)
        last_error: Exception | None = None
        for partition in partitions:
            try:
                return _sqlite_columns(partition.path, partition.table)
            except sqlite3.Error as exc:
                last_error = exc
        if last_error is not None:
            raise PlanError(f"无法读取任何事实分区结构: {last_error}") from last_error
        return set()


def _sqlite_columns(path: Path, table: str) -> set[str]:
    if not path.exists():
        raise PlanError(f"数据库文件不存在: {path}")
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise PlanError(f"无法打开数据库: {path}: {exc}") from exc
    try:
        rows = conn.execute(f"PRAGMA table_info({_quote_ident(table)})").fetchall()
    except sqlite3.Error as exc:
        raise PlanError(f"无法读取表结构: {path}: {exc}") from exc
    finally:
        conn.close()
    return {str(row[1]) for row in rows}


def _quote_ident(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def load_dim_rows(plan: QueryPlan) -> list[dict[str, Any]]:
    build = plan.build_side
    path = plan.dim_db_path
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error as exc:
        raise PlanError(f"无法读取维表库: {path}: {exc}") from exc
    try:
        rows = [
            dict(row)
            for row in conn.execute(
                f"SELECT * FROM {_quote_ident(str(build['table']))}"
            )
        ]
    except sqlite3.Error as exc:
        raise PlanError(f"读取维表失败: {path}: {exc}") from exc
    finally:
        conn.close()
    filters = build.get("filters") or []
    return [row for row in rows if all(_matches_filter(row, item) for item in filters)]


def _matches_filter(row: dict[str, Any], filt: dict[str, Any]) -> bool:
    column = filt.get("column")
    if not column:
        return False
    value = row.get(column)
    op = str(filt.get("op") or "=").lower()
    expected = filt.get("value")
    if op in {"=", "==", "eq"}:
        return value == expected
    if op in {"!=", "<>", "ne"}:
        return value != expected
    if op == "in":
        return value in (filt.get("values") or [])
    if op == "not_in":
        return value not in (filt.get("values") or [])
    if op == ">":
        return value is not None and value > expected
    if op == ">=":
        return value is not None and value >= expected
    if op == "<":
        return value is not None and value < expected
    if op == "<=":
        return value is not None and value <= expected
    if op == "is_null":
        return value is None
    if op == "is_not_null":
        return value is not None
    raise PlanError(f"不支持的维表过滤操作: {op}")


def audit_opportunities(
    plan: QueryPlan,
    build_rows: list[dict[str, Any]],
    probe_partitions: dict[str, list[PartitionMeta]],
    build_columns: set[str] | None = None,
    probe_columns: dict[str, set[str]] | None = None,
) -> list[Opportunity]:
    build_columns = build_columns if build_columns is not None else plan.build_columns()
    probe_columns = probe_columns or {}
    opportunities: list[Opportunity] = []
    for join in plan.joins:
        join_id = str(join["join_id"])
        probe_node = str(join["probe_node"])
        partition_scope = [
            part.partition_id for part in probe_partitions.get(probe_node, [])
        ]
        explicit_scope = join.get("partition_ids")
        if explicit_scope:
            partition_scope = [pid for pid in partition_scope if pid in set(explicit_scope)]
        direction = str(join.get("filter_direction") or "build_to_probe")
        for key in join["keys"]:
            opp_id = str(
                key.get("opportunity_id")
                or f"{join_id}:{key.get('build_key', {}).get('column')}"
            )
            reason_code: str | None = None
            reason: str | None = None
            build_key = key.get("build_key") or {}
            probe_key = key.get("probe_key") or {}
            build_col = str(build_key.get("column") or "")
            probe_col = str(probe_key.get("column") or "")
            build_declared = _declared_type(plan.dim_db_path, str(plan.build_side["table"]), build_col)
            try:
                build_spec = KeySpec.from_plan(build_key, sql_declared_type=build_declared)
                probe_declared = _declared_type_from_columns(
                    probe_columns.get(probe_node, set()), probe_col
                )
                probe_spec = KeySpec.from_plan(probe_key, sql_declared_type=probe_declared)
            except (KeyNormalizationError, PlanError) as exc:
                build_spec = KeySpec(
                    column=build_col or "?",
                    kind="text",
                    declared_type=build_declared,
                )
                probe_spec = KeySpec(
                    column=probe_col or "?",
                    kind="text",
                    declared_type=probe_declared if "probe_declared" in locals() else None,
                )
                opportunities.append(
                    Opportunity(
                        opportunity_id=opp_id,
                        join_id=join_id,
                        build_node=plan.build_node,
                        probe_node=probe_node,
                        build_column=build_col,
                        probe_column=probe_col,
                        build_spec=build_spec,
                        probe_spec=probe_spec,
                        filter_direction=direction,
                        partition_scope=partition_scope,
                        eligible=False,
                        reason_code="PLAN_KEY_MISSING",
                        reason=str(exc),
                    )
                )
                continue

            opp = Opportunity(
                opportunity_id=opp_id,
                join_id=join_id,
                build_node=plan.build_node,
                probe_node=probe_node,
                build_column=build_col,
                probe_column=probe_col,
                build_spec=build_spec,
                probe_spec=probe_spec,
                filter_direction=direction,
                partition_scope=partition_scope,
                eligible=True,
            )
            if key.get("enabled", True) is False:
                opp.eligible = False
                opp.reason_code = "FILTER_DISABLED_BY_PLAN"
                opp.reason = CODES["FILTER_DISABLED_BY_PLAN"].message
                opportunities.append(opp)
                continue
            if build_col not in build_columns:
                opp.eligible = False
                opp.reason_code = "DIM_KEY_COLUMN_MISSING"
                opp.reason = CODES["DIM_KEY_COLUMN_MISSING"].message
                opportunities.append(opp)
                continue
            if probe_col not in probe_columns.get(probe_node, set()):
                opp.eligible = False
                opp.reason_code = "PROBE_KEY_COLUMN_MISSING"
                opp.reason = CODES["PROBE_KEY_COLUMN_MISSING"].message
                opportunities.append(opp)
                continue
            if build_spec.family != probe_spec.family:
                opp.eligible = False
                opp.reason_code = "KEY_TYPE_MISMATCH"
                opp.reason = (
                    f"{CODES['KEY_TYPE_MISMATCH'].message}: "
                    f"{build_spec.kind} != {probe_spec.kind}"
                )
                opportunities.append(opp)
                continue

            raw_values = [row.get(build_col) for row in build_rows]
            opp.build_key_samples = len(raw_values)
            candidate_keys: set[str] = set()
            invalid = 0
            for value in raw_values:
                try:
                    normalized = build_spec.normalize(value)
                except KeyNormalizationError:
                    invalid += 1
                    continue
                if normalized is None:
                    opp.build_null_samples += 1
                else:
                    candidate_keys.add(normalized)
            opp.build_invalid_samples = invalid
            opp.candidate_keys = candidate_keys
            if opp.build_null_samples:
                opp.eligible = False
                opp.reason_code = "BUILD_KEY_HAS_NULL"
                opp.reason = CODES["BUILD_KEY_HAS_NULL"].message
            elif invalid:
                opp.eligible = False
                opp.reason_code = "BUILD_KEY_NORMALIZATION_FAILED"
                opp.reason = CODES["BUILD_KEY_NORMALIZATION_FAILED"].message
            opportunities.append(opp)
    return opportunities


def _declared_type(path: Path, table: str, column: str) -> str | None:
    if not column or not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error:
        return None
    try:
        for row in conn.execute(f"PRAGMA table_info({_quote_ident(table)})"):
            if str(row[1]) == column:
                return str(row[2])
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return None


def _declared_type_from_columns(columns: set[str], column: str) -> str | None:
    # The engine supplies a dictionary of declared types in the "columns" cache
    # when available; plain column-name sets intentionally fall back to the plan.
    if isinstance(columns, dict):  # pragma: no cover - compatibility path
        return columns.get(column)
    return None
