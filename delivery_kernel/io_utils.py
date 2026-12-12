from __future__ import annotations

import csv
import gzip
import json
import re
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from .errors import InputContractError


def ensure_dir(path: str | Path) -> Path:
    directory = Path(path).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def open_text(path: str | Path, mode: str = "r"):
    path = Path(path)
    if str(path).endswith(".gz"):
        if "b" in mode:
            return gzip.open(path, mode)
        return gzip.open(path, mode, encoding="utf-8")
    return path.open(mode, encoding="utf-8")


def norm_key(value: Any) -> str:
    text = str(value if value is not None else "").strip().lower()
    text = re.sub(r"[\s\-./:：，,（）()\[\]{}]+", "_", text)
    text = re.sub(r"[^0-9a-z\u4e00-\u9fff_]", "", text)
    return text.strip("_")


FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "group_id": (
        "group_id", "group", "subscription_group_id", "subscription_group",
        "consumer_group_id", "consumer_group", "subscriber_group", "group_name",
        "订阅组", "订阅组编号", "订阅者组", "消费组", "消费组编号", "组id", "组编号", "分组",
    ),
    "group_name": ("group_name", "name", "label", "组名", "订阅组名称", "消费组名称"),
    "partition": (
        "partition", "partition_id", "partition_no", "partition_index", "partition_number",
        "partition_name", "channel", "camera_channel", "通道", "相机通道", "分区", "分区号", "分区编号",
    ),
    "offset": (
        "offset", "offset_value", "offset_no", "position", "sequence", "seq", "site",
        "位点", "偏移", "偏移量", "序号",
    ),
    "timestamp": (
        "timestamp", "ts", "time", "event_time", "arrival_time", "arrival_ts",
        "logical_time", "logical_timestamp", "time_ms", "timestamp_ms", "occurred_at",
        "时刻", "逻辑时刻", "到达时刻", "事件时刻", "时间", "时间戳",
    ),
    "message_id": (
        "message_id", "msg_id", "id", "message_key", "msg_key", "event_id",
        "消息id", "消息编号", "消息标识", "标识", "事件id",
    ),
    "message_type": (
        "message_type", "msg_type", "type", "category", "kind", "event_type", "record_type",
        "消息类型", "类型", "类别", "事件类型",
    ),
    "priority": ("priority", "priority_level", "pri", "优先级", "优先级等级", "优先级别"),
    "weight": ("weight", "fair_weight", "share_weight", "group_weight", "权重", "公平权重", "声明权重"),
    "quota_min": ("quota_min", "min_quota", "minimum_quota", "quota_floor", "最低配额", "配额下限", "最小配额"),
    "quota_max": (
        "quota_max", "max_quota", "maximum_quota", "quota_cap", "single_group_quota",
        "quota_limit", "配额上限", "单组配额上限", "单组配额", "最大配额", "配额",
    ),
    "declared_quota": ("declared_quota", "fixed_quota", "configured_quota", "固定配额", "声明配额", "配额值"),
    "capacity_per_round": (
        "capacity_per_round", "round_capacity", "consume_capacity_per_round",
        "每轮消费能力", "每轮能力",
    ),
    "capacity_per_s": (
        "capacity_per_s", "capacity_per_second", "consume_capacity", "consumption_capacity",
        "consumer_capacity", "throughput_per_s", "capacity", "consumer_capability",
        "消费能力", "消费速率", "处理能力", "吞吐量", "能力",
    ),
    "threshold": ("threshold", "backlog_threshold", "threshold_count", "trigger_threshold", "积压阈值", "阈值", "声明阈值"),
    "heartbeat_interval_ms": (
        "heartbeat_interval_ms", "heartbeat_interval", "hb_interval_ms", "心跳间隔", "心跳周期",
    ),
    "retry_after_ms": ("retry_after_ms", "retry_delay_ms", "retry_delay", "重试延迟", "重投延迟"),
    "to_offset": ("to_offset", "reset_to_offset", "target_offset", "rewind_to", "回退到位点", "回退目标位点", "目标位点"),
    "from_offset": ("from_offset", "current_offset", "before_offset", "回退前位点", "当前位点"),
    "attempt": ("attempt", "attempt_no", "retry_count", "尝试次数", "重试次数"),
    "payload_bytes": ("payload_bytes", "payload_size", "bytes", "size_bytes", "载荷字节", "载荷大小", "字节数"),
    "is_heartbeat": ("is_heartbeat", "heartbeat", "is_hb", "心跳标记", "是否心跳"),
    "result": ("result", "status", "outcome", "结果", "状态"),
    "reason": ("reason", "cause", "原因", "失败原因"),
}

_ALIAS_LOOKUP: dict[str, str] = {}
for canonical, aliases in FIELD_ALIASES.items():
    for alias in aliases:
        _ALIAS_LOOKUP[norm_key(alias)] = canonical


def canonical_field_name(key: Any) -> str | None:
    return _ALIAS_LOOKUP.get(norm_key(key))


def get_field(row: Mapping[str, Any], canonical: str, default: Any = None) -> Any:
    if not isinstance(row, Mapping):
        return default
    direct = FIELD_ALIASES.get(canonical, (canonical,))
    for alias in direct:
        if alias in row and row[alias] is not None:
            return row[alias]
    normalized = {norm_key(key): value for key, value in row.items()}
    for alias in direct:
        key = norm_key(alias)
        if key in normalized and normalized[key] is not None:
            return normalized[key]
    return default


def first_present(row: Mapping[str, Any], *canonicals: str, default: Any = None) -> Any:
    for canonical in canonicals:
        value = get_field(row, canonical, None)
        if value is not None:
            return value
    return default


def parse_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip().replace(",", "")
    match = re.search(r"[-+]?\d+", text)
    return int(match.group(0)) if match else default


def parse_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    match = re.search(r"[-+]?\d+(?:\.\d+)?", text)
    return float(match.group(0)) if match else default


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "on", "是", "真", "心跳"}:
        return True
    if text in {"0", "false", "no", "n", "off", "否", "假"}:
        return False
    return default


def time_to_ms(value: Any, unit: str = "ms") -> int:
    if value is None:
        return 0
    if isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"\d+(?:\.\d+)?", text):
            value = float(text)
        else:
            try:
                from datetime import datetime

                return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)
            except (ValueError, TypeError):
                match = re.search(r"\d+(?:\.\d+)?", text)
                value = float(match.group(0)) if match else 0.0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        number = float(value)
        if unit == "s":
            return int(round(number * 1000))
        if unit == "us":
            return int(round(number / 1000))
        if unit == "ns":
            return int(round(number / 1_000_000))
        if unit == "auto":
            if number >= 100_000_000_000:
                return int(number / 1_000_000)
            if number >= 100_000:
                return int(number)
            return int(round(number * 1000))
        return int(round(number))
    return 0


def read_json(path: str | Path) -> Any:
    with open_text(path, "r") as handle:
        return json.load(handle)


def write_json(path: str | Path, payload: Any) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def iter_json_rows(path: str | Path) -> Iterator[dict[str, Any]]:
    path = Path(path)
    suffix = path.name.lower()
    if suffix.endswith(".jsonl") or suffix.endswith(".ndjson") or suffix.endswith(".jsonl.gz") or suffix.endswith(".ndjson.gz"):
        with open_text(path, "r") as handle:
            for line_number, line in enumerate(handle, start=1):
                text = line.strip()
                if not text:
                    continue
                try:
                    item = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise InputContractError(f"{path}:{line_number}: invalid JSONL: {exc.msg}") from exc
                if isinstance(item, Mapping):
                    yield dict(item)
        return
    if suffix.endswith(".csv") or suffix.endswith(".tsv") or suffix.endswith(".csv.gz") or suffix.endswith(".tsv.gz"):
        yield from iter_csv_rows(path)
        return
    payload = read_json(path)
    if isinstance(payload, Mapping):
        for key in ("records", "arrivals", "messages", "events", "rows", "items", "data", "groups", "subscriptions"):
            if key in payload and isinstance(payload[key], list):
                payload = payload[key]
                break
        else:
            if all(isinstance(value, Mapping) for value in payload.values()):
                for value in payload.values():
                    yield dict(value)
                return
    if not isinstance(payload, list):
        raise InputContractError(f"{path}: expected a JSON array or JSONL/CSV rows")
    for index, item in enumerate(payload):
        if isinstance(item, Mapping):
            yield dict(item)
        else:
            raise InputContractError(f"{path}: item {index} is not an object")


def iter_csv_rows(path: str | Path) -> Iterator[dict[str, Any]]:
    path = Path(path)
    delimiter = "\t" if path.name.lower().endswith(".tsv") or ".tsv.gz" in path.name.lower() else ","
    with open_text(path, "r") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter)
        if reader.fieldnames is None:
            raise InputContractError(f"{path}: CSV header is missing")
        for line_number, row in enumerate(reader, start=2):
            if None in row:
                raise InputContractError(f"{path}:{line_number}: extra CSV fields")
            yield {str(key).strip(): value for key, value in row.items() if key is not None}


def write_jsonl(path: str | Path, rows: Iterator[Mapping[str, Any]] | list[Mapping[str, Any]]) -> None:
    path = Path(path)
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str))
            handle.write("\n")


def write_csv(path: str | Path, fieldnames: list[str], rows: Iterator[Mapping[str, Any]]) -> int:
    path = Path(path)
    ensure_dir(path.parent)
    count = 0
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
            count += 1
    return count


def sha256_file(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    import hashlib

    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()
