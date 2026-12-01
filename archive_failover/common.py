from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CAPACITY_PATH = ROOT / "data" / "capacity" / "region_capacity.json"
DEFAULT_POLICY_PATH = ROOT / "data" / "policy" / "decision_policy.json"
DEFAULT_DB_PATH = ROOT / "data" / "runtime" / "archive_failover.db"
CN_TIMEZONE = timezone(timedelta(hours=8))
FLOAT_EPS = 1e-9


class ArchiveFailoverError(Exception):
    """项目内可预期的输入或核算错误。"""


class ScenarioLoadError(ArchiveFailoverError):
    """情境、容量档案或策略文件无法读取。"""


class CapacityDataError(ArchiveFailoverError):
    """容量或采样数据不足以完成核算。"""


def load_json(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ScenarioLoadError(f"JSON 文件不存在: {file_path}") from exc
    except OSError as exc:
        raise ScenarioLoadError(f"JSON 文件无法读取: {file_path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ScenarioLoadError(
            f"JSON 解析失败: {file_path}: 第 {exc.lineno} 行第 {exc.colno} 列: {exc.msg}"
        ) from exc
    if not isinstance(data, dict):
        raise ScenarioLoadError(f"JSON 顶层必须是对象: {file_path}")
    return data


def resolve_input_path(base_dir: Path, reference: str | None, default: Path) -> Path:
    if not reference:
        return default
    candidate = Path(reference)
    if not candidate.is_absolute():
        candidate = (base_dir / candidate).resolve()
    return candidate


def parse_timestamp(value: Any, field_name: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ArchiveFailoverError(f"字段 {field_name} 不是有效的 ISO 时间字符串")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ArchiveFailoverError(f"字段 {field_name} 时间无法解析: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=CN_TIMEZONE)
    return parsed.astimezone(timezone.utc)


def to_cn_iso(value: datetime) -> str:
    return value.astimezone(CN_TIMEZONE).isoformat(timespec="seconds")


def canonical_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def round_value(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def format_qps(value: float) -> str:
    return f"{float(value):,.2f}"


def format_percent(value: float) -> str:
    return f"{float(value) * 100:.2f}%"


def format_ratio(value: float) -> str:
    return f"{float(value):.4f}"
