"""文件读写、JSON/JSONL 装载与来源行号定位。"""

from __future__ import annotations

import json
import os
from typing import Any, Iterable

from .errors import ERR_PARSE, ERR_PATH, ERR_OUTPUT, KernelError


def read_text(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except FileNotFoundError as exc:
        raise KernelError(ERR_PATH, f"输入文件不存在: {path}") from exc
    except OSError as exc:
        raise KernelError(ERR_PATH, f"无法读取输入文件 {path}: {exc}") from exc


def load_json_object(path: str) -> dict[str, Any]:
    text = read_text(path)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise KernelError(ERR_PARSE, f"JSON 解析失败 {path}:{exc.lineno}: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise KernelError(ERR_PARSE, f"{path} 顶层必须是 JSON 对象")
    return data


def _line_of_key(raw_text: str, key: str, value: Any) -> int:
    """在美化 JSON 中按主键值定位记录起始行（1-based）；找不到返回 1。"""
    if value is None:
        return 1
    needle = json.dumps(str(value), ensure_ascii=False)
    for line_no, line in enumerate(raw_text.splitlines(), start=1):
        if needle in line:
            return line_no
    return 1


def load_jsonl_records(path: str, key_field: str | None = None) -> list[dict[str, Any]]:
    """装载 JSONL/NDJSON；每条记录附加 ``_source_line`` 物理行号。"""
    text = read_text(path)
    records: list[dict[str, Any]] = []
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise KernelError(
                ERR_PARSE,
                f"JSONL 解析失败 {path}:{line_no}: {exc.msg}",
                {"path": path, "line": line_no},
            ) from exc
        if not isinstance(record, dict):
            raise KernelError(ERR_PARSE, f"{path}:{line_no} 记录必须是 JSON 对象")
        record["_source_line"] = line_no
        record["_source_file"] = path
        records.append(record)
    if not records and os.path.splitext(path)[1].lower() == ".json":
        return load_json_array_records(path, key_field)
    return records


def load_json_array_records(path: str, key_field: str | None = None) -> list[dict[str, Any]]:
    """装载顶层为数组的 JSON（每行号通过主键文本定位）。"""
    text = read_text(path)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise KernelError(ERR_PARSE, f"JSON 解析失败 {path}:{exc.lineno}: {exc.msg}") from exc
    if not isinstance(data, list):
        raise KernelError(ERR_PARSE, f"{path} 顶层必须是 JSON 数组或 JSONL")
    records: list[dict[str, Any]] = []
    for index, record in enumerate(data):
        if not isinstance(record, dict):
            raise KernelError(ERR_PARSE, f"{path} 第 {index + 1} 条记录必须是 JSON 对象")
        line_no = 1
        if key_field and key_field in record:
            line_no = _line_of_key(text, key_field, record[key_field])
        record["_source_line"] = line_no
        record["_source_file"] = path
        records.append(record)
    return records


def load_records(path: str, key_field: str | None = None) -> list[dict[str, Any]]:
    """按扩展名选择 JSONL 或 JSON 数组装载。"""
    suffix = os.path.splitext(path)[1].lower()
    if suffix in {".jsonl", ".ndjson"}:
        return load_jsonl_records(path, key_field)
    if suffix == ".json":
        text = read_text(path)
        stripped = text.lstrip()
        if stripped.startswith("["):
            return load_json_array_records(path, key_field)
        if stripped.startswith("{"):
            # 单个对象也允许作为单条记录
            obj = load_json_object(path)
            obj["_source_line"] = 1
            obj["_source_file"] = path
            return [obj]
    raise KernelError(ERR_PARSE, f"不支持的输入记录格式: {path}（仅支持 .json/.jsonl）")


def discover_inputs(input_dir: str) -> dict[str, str]:
    """在输入目录中按约定文件名发现各角色文件。"""
    if not os.path.isdir(input_dir):
        raise KernelError(ERR_PATH, f"输入目录不存在: {input_dir}")
    candidates = {
        "config": ["config.json", "scenario_config.json"],
        "catalog": ["catalog.json", "event_catalog.json"],
        "teams": ["teams.json", "team_config.json", "teams.config.json"],
        "subscriptions": ["subscriptions.jsonl", "subscriptions.json", "rules.jsonl", "rules.json"],
        "events": ["events.jsonl", "events.json", "event_stream.jsonl"],
        "receipts": ["receipts.jsonl", "receipts.json", "acks.jsonl"],
        "changes": ["subscription_changes.jsonl", "subscription_changes.json", "changes.jsonl", "changes.json"],
        "scenario": ["scenario.json"],
    }
    found: dict[str, str] = {}
    for role, names in candidates.items():
        for name in names:
            path = os.path.join(input_dir, name)
            if os.path.isfile(path):
                found[role] = os.path.abspath(path)
                break
    if "events" not in found and "scenario" not in found:
        raise KernelError(
            ERR_PATH,
            f"在 {input_dir} 中未找到事件流文件（期望 events.jsonl 或 scenario.json）",
        )
    return found


def ensure_dir(path: str) -> None:
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        raise KernelError(ERR_OUTPUT, f"无法创建输出目录 {path}: {exc}") from exc


def write_json(path: str, payload: Any) -> None:
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
            handle.write("\n")
    except (OSError, TypeError, ValueError) as exc:
        raise KernelError(ERR_OUTPUT, f"写入账目文件失败 {path}: {exc}") from exc


def write_jsonl(path: str, records: Iterable[dict[str, Any]]) -> None:
    ensure_dir(os.path.dirname(os.path.abspath(path)))
    try:
        with open(path, "w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=False))
                handle.write("\n")
    except OSError as exc:
        raise KernelError(ERR_OUTPUT, f"写入 JSONL 账目失败 {path}: {exc}") from exc
