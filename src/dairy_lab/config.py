"""配置加载与版本指纹。"""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import CONFIG_VERSION
from .errors import ConfigError


DEFAULT_PIPELINE_CONFIG = Path(__file__).resolve().parents[2] / "configs" / "pipeline.json"


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(f"配置文件不存在: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件 JSON 解析失败 {path}:{exc.lineno}: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件顶层必须是对象: {path}")
    return data


@dataclass
class PipelineConfig:
    """流水线判定参数；values 为合并后的完整字典。"""

    values: dict[str, Any]
    path: Path | None = None
    sha256: str | None = None

    @property
    def config_version(self) -> str:
        return str(self.values.get("config_version", CONFIG_VERSION))

    @property
    def tool_version(self) -> str:
        return str(self.values.get("tool_version", "1.0.0"))

    def section(self, name: str) -> dict[str, Any]:
        value = self.values.get(name, {})
        if not isinstance(value, dict):
            raise ConfigError(f"流水线配置节 {name} 必须是对象")
        return value


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """递归合并；override 中的字典覆盖/补充 base，其余类型直接覆盖。"""

    merged = copy.deepcopy(base)
    for key, value in override.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_pipeline_config(
    path: str | Path | None = None,
    batch_config: dict[str, Any] | None = None,
) -> PipelineConfig:
    """加载全局流水线配置，并用批次配置中的 analysis 节覆盖。"""

    config_path = Path(path) if path else DEFAULT_PIPELINE_CONFIG
    values = load_json(config_path)
    digest = sha256_file(config_path) if config_path.exists() else None
    if batch_config and isinstance(batch_config.get("analysis"), dict):
        values = deep_merge(values, batch_config["analysis"])
    return PipelineConfig(values=values, path=config_path, sha256=digest)


@dataclass
class BatchConfig:
    raw: dict[str, Any]
    path: Path | None = None
    sha256: str | None = None

    @property
    def batch_id(self) -> str:
        value = self.raw.get("batch_id")
        if not value or not isinstance(value, str):
            raise ConfigError("批次配置缺少字符串字段 batch_id")
        return value

    @property
    def config_version(self) -> str:
        return str(self.raw.get("config_version", CONFIG_VERSION))

    @property
    def seed(self) -> int:
        return int(self.raw.get("seed", 0))

    @property
    def duration_s(self) -> float:
        return float(self.raw["duration_s"])

    @property
    def curve_fs(self) -> int:
        return int(self.raw["curve_fs"])

    @property
    def audio_fs(self) -> int:
        return int(self.raw["audio_fs"])

    @property
    def channels(self) -> list[str]:
        channels = self.raw.get("channels")
        if not isinstance(channels, list) or not channels:
            raise ConfigError(f"批次 {self.batch_id} 缺少非空 channels 列表")
        return [str(item) for item in channels]

    def peaks_for(self, channel: str) -> list[dict[str, Any]]:
        return [p for p in self.raw.get("peaks", []) if str(p.get("channel")) == channel]

    def events_for(self, channel: str) -> list[dict[str, Any]]:
        return [e for e in self.raw.get("bubble_events", []) if str(e.get("channel")) == channel]


def load_batch_config(path: str | Path) -> BatchConfig:
    path = Path(path)
    data = load_json(path)
    return BatchConfig(raw=data, path=path, sha256=sha256_file(path))
