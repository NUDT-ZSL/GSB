"""基线快照与站点事务日志解析、校验和重复投递去重。"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import (
    DuplicateContentConflictError,
    InputFileError,
    JsonParseError,
    LogFormatError,
    MissingSiteIdError,
    BaselineFormatError,
)
from .schema import canonical_json, normalize_field_name, stable_hash
from .vectors import normalize_version_vector

ID_ALIASES = {
    "plot_id": ("plot_id", "plot", "plot_code", "plot_no", "样地编号", "样地号", "样地"),
    "species_id": (
        "species_id",
        "species",
        "species_code",
        "species_no",
        "物种编号",
        "物种号",
        "物种",
    ),
    "site_id": ("site_id", "site", "station_id", "site_code", "station_code", "站点编号", "站点号", "站点"),
}

TIME_ALIASES = (
    "logical_time",
    "logical_clock",
    "logical_timestamp",
    "clock",
    "sequence",
    "seq",
    "逻辑时刻",
    "逻辑时钟",
)

ENTRY_ID_ALIASES = (
    "entry_id",
    "log_entry_id",
    "log_id",
    "transaction_id",
    "tx_id",
    "record_id",
    "日志条目编号",
    "条目编号",
)

VECTOR_ALIASES = ("version_vector", "version-vector", "vv", "vector", "版本向量")
CHANGE_KEYS = ("changes", "updates", "field_updates", "fields", "values", "measurements")


@dataclass
class BaselineRecord:
    plot_id: str
    species_id: str
    values: dict[str, Any]
    version_vector: dict[str, int]
    source_index: int
    snapshot_id: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def object_key(self) -> str:
        return f"{self.plot_id}::{self.species_id}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "plot_id": self.plot_id,
            "species_id": self.species_id,
            "values": self.values,
            "version_vector": self.version_vector,
            "source_index": self.source_index,
            "snapshot_id": self.snapshot_id,
        }


@dataclass
class BaselineSnapshot:
    records: list[BaselineRecord]
    source_path: str | None = None
    raw: Any = None


@dataclass
class LogEntry:
    entry_id: str
    site_id: str
    plot_id: str
    species_id: str
    logical_time: str | int
    version_vector: dict[str, int]
    changes: dict[str, Any]
    source_index: int
    version_vector_source: str = "explicit"
    entry_id_generated: bool = False
    observed_at: str | None = None
    delivery_count: int = 1
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def object_key(self) -> str:
        return f"{self.plot_id}::{self.species_id}"

    @property
    def duplicate_key(self) -> tuple[str, str | int]:
        return (self.plot_id, self.species_id, self.site_id, self.logical_time)

    def signature(self) -> dict[str, Any]:
        return {
            "site_id": self.site_id,
            "plot_id": self.plot_id,
            "species_id": self.species_id,
            "logical_time": self.logical_time,
            "version_vector": self.version_vector,
            "changes": self.changes,
        }

    def to_dict(self, *, include_raw: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "entry_id": self.entry_id,
            "site_id": self.site_id,
            "plot_id": self.plot_id,
            "species_id": self.species_id,
            "logical_time": self.logical_time,
            "version_vector": self.version_vector,
            "changes": self.changes,
            "source_index": self.source_index,
            "version_vector_source": self.version_vector_source,
            "entry_id_generated": self.entry_id_generated,
            "observed_at": self.observed_at,
            "delivery_count": self.delivery_count,
        }
        if include_raw:
            result["raw"] = self.raw
        return result


@dataclass
class DuplicateReport:
    duplicate_key: list[Any]
    representative_entry_id: str
    raw_delivery_count: int
    duplicate_entry_ids: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "duplicate_key": self.duplicate_key,
            "representative_entry_id": self.representative_entry_id,
            "raw_delivery_count": self.raw_delivery_count,
            "duplicate_entry_ids": self.duplicate_entry_ids,
        }


@dataclass
class DedupResult:
    entries: list[LogEntry]
    duplicates: list[DuplicateReport]
    raw_count: int


def read_text_file(path: str | Path) -> str:
    file_path = Path(path)
    try:
        return file_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise InputFileError(
            f"输入文件不存在: {file_path}", details={"path": str(file_path)}
        ) from exc
    except OSError as exc:
        raise InputFileError(
            f"无法读取输入文件: {file_path}",
            details={"path": str(file_path), "error": exc.strerror or str(exc)},
        ) from exc


def _first_mapping_value(item: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    for alias in aliases:
        if alias in item and item[alias] is not None:
            return item[alias]
    return None


def _required_id(item: dict[str, Any], field_name: str, aliases: tuple[str, ...], index: int) -> str:
    value = _first_mapping_value(item, aliases)
    if value is None or (isinstance(value, str) and not value.strip()):
        if field_name == "site_id":
            raise MissingSiteIdError(
                f"第 {index + 1} 条日志缺少站点编号(site_id)",
                details={"source_index": index, "aliases": list(aliases), "entry": item},
            )
        raise LogFormatError(
            f"第 {index + 1} 条日志缺少 {field_name}",
            details={"source_index": index, "aliases": list(aliases)},
        )
    if not isinstance(value, str) and not isinstance(value, int):
        raise LogFormatError(
            f"第 {index + 1} 条日志的 {field_name} 必须是字符串或整数",
            details={"source_index": index, "value": value},
        )
    return str(value).strip()


def _extract_changes(item: dict[str, Any], index: int) -> dict[str, Any]:
    changes: dict[str, Any] = {}
    for key in CHANGE_KEYS:
        if key not in item or item[key] is None:
            continue
        payload = item[key]
        if isinstance(payload, Mapping):
            for raw_field, raw_value in payload.items():
                field_name = normalize_field_name(raw_field)
                if field_name in changes:
                    raise LogFormatError(
                        f"第 {index + 1} 条日志在同一更新块中重复字段 {field_name}",
                        details={"source_index": index, "field": field_name},
                    )
                changes[field_name] = raw_value
        elif isinstance(payload, list):
            for change_index, change in enumerate(payload):
                if not isinstance(change, dict):
                    raise LogFormatError(
                        f"第 {index + 1} 条日志的 {key}[{change_index}] 必须是对象",
                        details={"source_index": index, "change_index": change_index},
                    )
                raw_field = _first_mapping_value(
                    change,
                    ("field", "field_name", "name", "key", "字段", "字段名"),
                )
                if raw_field is None:
                    raise LogFormatError(
                        f"第 {index + 1} 条日志的字段更新缺少字段名",
                        details={"source_index": index, "change_index": change_index},
                    )
                raw_value = _first_mapping_value(
                    change,
                    ("value", "new_value", "next_value", "updated_value", "取值", "新值"),
                )
                field_name = normalize_field_name(raw_field)
                changes[field_name] = raw_value
        else:
            raise LogFormatError(
                f"第 {index + 1} 条日志的 {key} 必须是对象或字段更新数组",
                details={"source_index": index, "key": key, "value_type": type(payload).__name__},
            )

    if not changes:
        for raw_key, raw_value in item.items():
            try:
                field_name = normalize_field_name(raw_key)
            except ValueError:
                continue
            if field_name in {
                "plot_id",
                "species_id",
                "site_id",
            } or raw_key in {
                "entry_id",
                "logical_time",
                "version_vector",
                "timestamp",
                "observed_at",
            }:
                continue
            changes[field_name] = raw_value

    if not changes:
        raise LogFormatError(
            f"第 {index + 1} 条日志没有可合并的字段更新",
            details={"source_index": index},
        )
    return changes


def _parse_log_document(document: Any, *, source_name: str = "<log>") -> list[LogEntry]:
    if isinstance(document, dict) and "entries" not in document and any(
        alias in document for alias in ID_ALIASES["site_id"]
    ):
        raw_entries = [document]
    elif isinstance(document, list):
        raw_entries = document
    elif isinstance(document, dict):
        for key in ("entries", "transactions", "logs", "items", "records"):
            if isinstance(document.get(key), list):
                raw_entries = document[key]
                break
        else:
            raise LogFormatError(
                "日志 JSON 必须是条目数组，或包含 entries/transactions/logs 数组的对象",
                details={"source": source_name},
            )
    else:
        raise LogFormatError(
            "日志根节点必须是 JSON 数组或对象", details={"source": source_name}
        )

    entries: list[LogEntry] = []
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            raise LogFormatError(
                f"第 {index + 1} 条日志条目必须是 JSON 对象",
                details={"source_index": index, "value": item},
            )

        site_id = _required_id(item, "site_id", ID_ALIASES["site_id"], index)
        plot_id = _required_id(item, "plot_id", ID_ALIASES["plot_id"], index)
        species_id = _required_id(item, "species_id", ID_ALIASES["species_id"], index)

        logical_time = _first_mapping_value(item, TIME_ALIASES)
        if logical_time is None or isinstance(logical_time, bool) or not isinstance(
            logical_time, (str, int)
        ):
            raise LogFormatError(
                f"第 {index + 1} 条日志缺少有效的逻辑时刻 logical_time",
                details={"source_index": index, "logical_time": logical_time},
            )
        if isinstance(logical_time, str) and not logical_time.strip():
            raise LogFormatError(
                f"第 {index + 1} 条日志的逻辑时刻不能为空字符串",
                details={"source_index": index},
            )

        raw_vector = _first_mapping_value(item, VECTOR_ALIASES)
        vector_source = "explicit"
        if raw_vector is None:
            if isinstance(logical_time, int) and logical_time >= 0:
                version_vector = {site_id: logical_time}
                vector_source = "reconstructed_from_logical_time"
            else:
                raise LogFormatError(
                    f"第 {index + 1} 条日志缺少 version_vector，且逻辑时刻不是非负整数，无法重建向量",
                    details={"source_index": index},
                )
        else:
            try:
                version_vector = normalize_version_vector(
                    raw_vector, context=f"第 {index + 1} 条日志的 version_vector", error_type=LogFormatError
                )
            except ValueError as exc:
                raise LogFormatError(str(exc), details={"source_index": index}) from exc

        changes = _extract_changes(item, index)
        entry_id = _first_mapping_value(item, ENTRY_ID_ALIASES)
        entry_id_generated = False
        if entry_id is None or (isinstance(entry_id, str) and not entry_id.strip()):
            entry_id = "AUTO-" + stable_hash(
                site_id,
                plot_id,
                species_id,
                logical_time,
                version_vector,
                changes,
                length=20,
            )
            entry_id_generated = True
        else:
            entry_id = str(entry_id).strip()

        observed_at = item.get("observed_at") or item.get("timestamp") or item.get("occurred_at")
        if observed_at is not None and not isinstance(observed_at, str):
            observed_at = str(observed_at)

        entries.append(
            LogEntry(
                entry_id=entry_id,
                site_id=site_id,
                plot_id=plot_id,
                species_id=species_id,
                logical_time=logical_time,
                version_vector=version_vector,
                changes=changes,
                source_index=index,
                version_vector_source=vector_source,
                entry_id_generated=entry_id_generated,
                observed_at=observed_at,
                raw=item,
            )
        )
    return entries


def parse_log_text(text: str, *, source_name: str = "<log>") -> list[LogEntry]:
    """解析 JSON 文档或 JSONL 日志文本。"""
    stripped = text.strip()
    if not stripped:
        raise LogFormatError("日志文件为空", details={"source": source_name})

    try:
        document = json.loads(stripped)
    except json.JSONDecodeError as json_exc:
        lines = [line.strip() for line in stripped.splitlines() if line.strip()]
        if not lines or all(not line.startswith("{") for line in lines):
            raise JsonParseError(
                f"日志 JSON 解析失败: {json_exc.msg} (line {json_exc.lineno}, col {json_exc.colno})",
                details={
                    "source": source_name,
                    "line": json_exc.lineno,
                    "column": json_exc.colno,
                    "error": json_exc.msg,
                },
            ) from json_exc
        records: list[Any] = []
        for line_number, line in enumerate(lines, start=1):
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as line_exc:
                raise LogFormatError(
                    f"第 {line_number} 行 JSONL 日志格式错误: {line_exc.msg}",
                    details={"source": source_name, "line": line_number},
                ) from line_exc
        document = records
    return _parse_log_document(document, source_name=source_name)


def load_log_entries(path: str | Path) -> list[LogEntry]:
    """加载日志并返回保留全部投递副本的标准化条目。"""
    text = read_text_file(path)
    return parse_log_text(text, source_name=str(path))


def _parse_baseline_document(document: Any, *, source_name: str) -> BaselineSnapshot:
    if isinstance(document, list):
        raw_records = document
    elif isinstance(document, dict):
        for key in ("records", "baseline_records", "baseline_snapshot", "snapshot", "items"):
            if isinstance(document.get(key), list):
                raw_records = document[key]
                break
        else:
            if "plot_id" in document or "样地编号" in document:
                raw_records = [document]
            else:
                raise BaselineFormatError(
                    "基线快照必须是记录数组，或包含 records/baseline_records 数组的对象",
                    details={"source": source_name},
                )
    else:
        raise BaselineFormatError("基线快照根节点必须是 JSON 对象或数组", details={"source": source_name})

    records: list[BaselineRecord] = []
    for index, item in enumerate(raw_records):
        if not isinstance(item, dict):
            raise BaselineFormatError(
                f"第 {index + 1} 条基线记录必须是对象", details={"source_index": index}
            )
        plot_id = _required_id(item, "plot_id", ID_ALIASES["plot_id"], index)
        species_id = _required_id(item, "species_id", ID_ALIASES["species_id"], index)

        values: dict[str, Any] = {}
        for key in ("values", "fields", "measurements", "records"):
            payload = item.get(key)
            if isinstance(payload, Mapping):
                for raw_field, value in payload.items():
                    values[normalize_field_name(raw_field)] = value
            elif isinstance(payload, list):
                for change in payload:
                    if isinstance(change, dict):
                        raw_field = _first_mapping_value(
                            change, ("field", "field_name", "name", "字段")
                        )
                        value = _first_mapping_value(
                            change, ("value", "current_value", "baseline_value", "取值")
                        )
                        if raw_field is not None:
                            values[normalize_field_name(raw_field)] = value
        if not values:
            for raw_key, value in item.items():
                try:
                    field_name = normalize_field_name(raw_key)
                except ValueError:
                    continue
                if field_name not in {"plot_id", "species_id"} and raw_key not in {
                    "version_vector",
                    "snapshot_id",
                    "source",
                }:
                    values[field_name] = value

        raw_vector = _first_mapping_value(item, VECTOR_ALIASES)
        version_vector = normalize_version_vector(
            raw_vector or {}, context=f"第 {index + 1} 条基线的 version_vector", error_type=BaselineFormatError
        )
        snapshot_id = item.get("snapshot_id") or item.get("id")
        records.append(
            BaselineRecord(
                plot_id=plot_id,
                species_id=species_id,
                values=values,
                version_vector=version_vector,
                source_index=index,
                snapshot_id=str(snapshot_id) if snapshot_id is not None else None,
                raw=item,
            )
        )
    return BaselineSnapshot(records=records, source_path=source_name, raw=document)


def load_baseline(path: str | Path) -> BaselineSnapshot:
    text = read_text_file(path)
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise JsonParseError(
            f"基线快照 JSON 解析失败: {exc.msg} (line {exc.lineno}, col {exc.colno})",
            details={"path": str(path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    return _parse_baseline_document(document, source_name=str(path))


def deduplicate_entries(entries: list[LogEntry]) -> DedupResult:
    """按 ``(site_id, logical_time)`` 幂等去重。"""
    groups: dict[tuple[str, str | int], list[LogEntry]] = {}
    group_order: list[tuple[str, str | int]] = []
    for entry in entries:
        key = entry.duplicate_key
        if key not in groups:
            groups[key] = []
            group_order.append(key)
        groups[key].append(entry)

    unique_entries: list[LogEntry] = []
    reports: list[DuplicateReport] = []
    for key in group_order:
        occurrences = groups[key]
        signatures = {canonical_json(entry.signature()) for entry in occurrences}
        if len(signatures) > 1:
            raise DuplicateContentConflictError(
                f"同一站点同一逻辑时刻 {key!r} 出现内容不一致的重复投递，无法幂等选择",
                details={
                    "duplicate_key": list(key),
                    "entry_ids": [entry.entry_id for entry in occurrences],
                    "signatures": sorted(signatures),
                },
            )
        representative = sorted(
            occurrences,
            key=lambda entry: (
                entry.entry_id,
                canonical_json(entry.changes),
                entry.source_index,
                id(entry),
            ),
        )[0]
        representative.delivery_count = len(occurrences)
        unique_entries.append(representative)
        if len(occurrences) > 1:
            reports.append(
                DuplicateReport(
                    duplicate_key=list(key),
                    representative_entry_id=representative.entry_id,
                    raw_delivery_count=len(occurrences),
                    duplicate_entry_ids=[entry.entry_id for entry in occurrences],
                )
            )
    return DedupResult(entries=unique_entries, duplicates=reports, raw_count=len(entries))
