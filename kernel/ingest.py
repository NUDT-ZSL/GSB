"""Parsing and validation for the fixed sample feeds.

Stream message validation (business code ``E_STREAM_FORMAT``):
* partition record matches the partition file;
* offset lies inside the configured partition offset domain;
* offsets are strictly increasing in file order within a partition;
* business message id is unique within the partition;
* required fields and timestamps are well formed.

Violating records are returned as reject rows and skipped; other partitions
continue independently.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import sample_path

MESSAGE_FIELDS = (
    "partition",
    "offset",
    "msg_id",
    "barcode",
    "version",
    "scan_ts",
    "logical_time",
)


def parse_ts(value: str) -> datetime:
    """Parse an ISO-8601 timestamp (timezone aware in the fixed sample)."""
    return datetime.fromisoformat(str(value))


def _read_jsonl(path: Path) -> list[tuple[int, str]]:
    rows: list[tuple[int, str]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, raw in enumerate(handle, start=1):
            line = raw.strip()
            if line:
                rows.append((line_no, line))
    return rows


def parse_messages(
    config: dict[str, Any], samples_dir: Path
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(valid_messages, stream_rejects)``."""
    messages: list[dict[str, Any]] = []
    rejects: list[dict[str, Any]] = []

    for partition_cfg in config["partitions"]:
        partition = int(partition_cfg["partition"])
        offset_min = int(partition_cfg["offset_min"])
        offset_max = int(partition_cfg["offset_max"])
        rel_file = partition_cfg["message_file"]
        path = sample_path(config, rel_file)

        last_accepted_offset: int | None = None
        seen_msg_ids: set[str] = set()

        for line_no, line in _read_jsonl(path):
            raw_line = line

            def reject(reason: str, **extra: Any) -> None:
                row: dict[str, Any] = {
                    "code": "E_STREAM_FORMAT",
                    "source": "stream",
                    "source_file": rel_file,
                    "line_no": line_no,
                    "partition": partition,
                    "reason": reason,
                    "raw": raw_line,
                }
                row.update(extra)
                rejects.append(row)

            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                reject(f"JSON 解析失败: {exc.msg}")
                continue

            if not isinstance(record, dict):
                reject("记录不是 JSON 对象")
                continue

            missing = [field for field in MESSAGE_FIELDS if field not in record]
            if missing:
                reject(f"缺少必填字段: {','.join(missing)}")
                continue

            try:
                record_partition = int(record["partition"])
                offset = int(record["offset"])
                version = int(record["version"])
                arrival_time = int(record["logical_time"])
            except (TypeError, ValueError):
                reject("分区/位点/版本/逻辑时刻字段必须为整数")
                continue

            msg_id = str(record["msg_id"])
            barcode = str(record["barcode"])
            scan_ts = str(record["scan_ts"])

            try:
                parse_ts(scan_ts)
            except ValueError:
                reject(f"扫描时刻格式非法: {scan_ts}", msg_id=msg_id, offset_value=offset)
                continue

            if record_partition != partition:
                reject(
                    f"记录分区号 {record_partition} 与文件所属分区 {partition} 不一致",
                    msg_id=msg_id,
                    offset_value=offset,
                )
                continue

            if not (offset_min <= offset <= offset_max):
                reject(
                    f"位点 {offset} 落在分区 {partition} 配置位点域 [{offset_min},{offset_max}] 之外",
                    msg_id=msg_id,
                    offset_value=offset,
                )
                continue

            if last_accepted_offset is not None and offset <= last_accepted_offset:
                reject(
                    f"位点 {offset} 未严格递增（上一合法位点为 {last_accepted_offset}）",
                    msg_id=msg_id,
                    offset_value=offset,
                )
                continue

            if msg_id in seen_msg_ids:
                reject(
                    f"业务消息ID {msg_id} 在分区 {partition} 内重复",
                    msg_id=msg_id,
                    offset_value=offset,
                )
                continue

            messages.append(
                {
                    "partition": partition,
                    "offset_value": offset,
                    "msg_id": msg_id,
                    "barcode": barcode,
                    "version": version,
                    "scan_ts": scan_ts,
                    "arrival_time": arrival_time,
                    "source_file": rel_file,
                    "line_no": line_no,
                }
            )
            last_accepted_offset = offset
            seen_msg_ids.add(msg_id)

    messages.sort(key=lambda item: (item["partition"], item["offset_value"]))
    return messages, rejects


def load_events(config: dict[str, Any], samples_dir: Path) -> list[dict[str, Any]]:
    """Load the consumer event file. ``event_seq`` defaults to physical line no."""
    path = sample_path(config, config["events_file"])
    events: list[dict[str, Any]] = []
    for line_no, line in _read_jsonl(path):
        record = json.loads(line)
        if not isinstance(record, dict):
            raise ValueError(f"{path}:{line_no} 事件记录不是 JSON 对象")
        record["event_seq"] = int(record.get("event_seq", line_no))
        record["_line_no"] = line_no
        events.append(record)
    return events


def load_receipts(config: dict[str, Any], samples_dir: Path) -> list[dict[str, Any]]:
    """Load resend result receipts (optional feed)."""
    rel = config.get("resend_receipts_file")
    if not rel:
        return []
    path = sample_path(config, rel)
    if not path.exists():
        return []
    receipts: list[dict[str, Any]] = []
    for line_no, line in _read_jsonl(path):
        record = json.loads(line)
        record["receipt_seq"] = int(record.get("receipt_seq", line_no))
        receipts.append(record)
    return receipts


def input_fingerprint(config: dict[str, Any], samples_dir: Path) -> str:
    """Stable sha256 fingerprint over config and every fixed sample feed."""
    import hashlib

    digest = hashlib.sha256()
    digest.update(config["_config_path"].encode("utf-8"))
    digest.update(Path(config["_config_path"]).read_bytes())
    for partition_cfg in config["partitions"]:
        path = sample_path(config, partition_cfg["message_file"])
        digest.update(path.name.encode("utf-8"))
        digest.update(path.read_bytes())
    for key in ("events_file", "resend_receipts_file"):
        rel = config.get(key)
        if not rel:
            continue
        path = sample_path(config, rel)
        if path.exists():
            digest.update(rel.encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()
