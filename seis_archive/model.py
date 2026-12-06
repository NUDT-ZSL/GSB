"""数据模型、JSON 工具与时间窗 -> 采样序号换算。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any

DTYPE = "int32"
SAMPLE_DTYPE = "<i4"
BLOCK_MAGIC = b"GSB1"
BLOCK_FORMAT_VERSION = 1


def load_json(path: Path | str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(path: Path | str, payload: Any, *, indent: int = 2) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=indent, sort_keys=False)
        handle.write("\n")
    return path


def canonical_json(payload: Any) -> str:
    """确定性 JSON 文本（键排序、无多余空白），用于账目一致性比对。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def parse_iso_time(value: str) -> datetime:
    """解析 ISO8601 时刻；要求带时区或按本地时区处理（样本统一带 +08:00）。"""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("时间为空")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise ValueError(f"时刻缺少时区信息: {value!r}")
    return parsed


def _delta_microseconds(start: datetime, end: datetime) -> int:
    delta = end - start
    return (
        delta.days * 86_400 * 1_000_000
        + delta.seconds * 1_000_000
        + delta.microseconds
    )


def time_to_sample_index(record_start_time: str, query_time: str, sample_rate_hz: Any) -> int:
    """把查询时刻换算为相对记录起始的半开序号（四舍五入到最近采样点）。

    使用 Fraction 做精确有理运算，避免浮点在边界上产生 1 个采样的误差。
    样本查询时刻均生成在采样网格上，因此结果为精确整数。
    """
    t0 = parse_iso_time(record_start_time)
    t1 = parse_iso_time(query_time)
    delta_us = _delta_microseconds(t0, t1)
    if delta_us < 0:
        raise ValueError("查询时刻早于记录起始时刻")
    rate = Fraction(str(sample_rate_hz))
    index = Fraction(delta_us, 1_000_000) * rate
    rounded = int(round(index))
    if abs(index - rounded) > Fraction(1, 1000):
        raise ValueError(
            f"查询时刻 {query_time} 不在采样网格上（rate={sample_rate_hz}）: "
            f"index={float(index):.6f}"
        )
    return rounded


def sample_index_to_time(record_start_time: str, index: int, sample_rate_hz: Any) -> str:
    """采样序号反算 ISO 时刻（供样本生成器在网格上构造查询）。"""
    t0 = parse_iso_time(record_start_time)
    rate = Fraction(str(sample_rate_hz))
    seconds = Fraction(index, 1) / rate
    microseconds = int(seconds * 1_000_000)
    result = t0 + timedelta(microseconds=microseconds)
    return result.isoformat()


@dataclass
class ChannelConfig:
    station: str
    channel: str
    sample_rate_hz: int
    block_frames: int
    overlap_frames: int = 0
    label: str = ""

    @property
    def key(self) -> tuple[str, str]:
        return (self.station, self.channel)

    def to_dict(self) -> dict[str, Any]:
        return {
            "station": self.station,
            "channel": self.channel,
            "sample_rate_hz": self.sample_rate_hz,
            "block_frames": self.block_frames,
            "overlap_frames": self.overlap_frames,
            "label": self.label,
        }


@dataclass
class WaveformRecord:
    record_id: str
    station: str
    channel: str
    sample_rate_hz: int
    start_time: str
    block_frames: int
    n_samples: int
    waveform_file: str
    array_key: str
    dtype: str = DTYPE
    raw_sha256: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.station, self.channel)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "station": self.station,
            "channel": self.channel,
            "sample_rate_hz": self.sample_rate_hz,
            "start_time": self.start_time,
            "block_frames": self.block_frames,
            "n_samples": self.n_samples,
            "dtype": self.dtype,
            "waveform_file": self.waveform_file,
            "array_key": self.array_key,
            "raw_sha256": self.raw_sha256,
        }


@dataclass
class LoadError:
    record_id: str
    field_path: str
    code: str
    message: str
    source_file: str = "waveform_records.json"

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "source_file": self.source_file,
            "field_path": self.field_path,
            "code": self.code,
            "message": self.message,
        }


@dataclass
class QueryRequest:
    query_id: str
    station: str
    channel: str
    start_time: str
    end_time: str
    scenario: str = "generic"
    description: str = ""
    tags: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "QueryRequest":
        return cls(
            query_id=str(raw["query_id"]),
            station=str(raw["station"]),
            channel=str(raw["channel"]),
            start_time=str(raw["start_time"]),
            end_time=str(raw["end_time"]),
            scenario=str(raw.get("scenario", "generic")),
            description=str(raw.get("description", "")),
            tags=list(raw.get("tags", [])),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "station": self.station,
            "channel": self.channel,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "scenario": self.scenario,
            "description": self.description,
            "tags": self.tags,
        }
