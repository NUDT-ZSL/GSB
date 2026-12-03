"""健康分级阈值配置加载与“阈值变更时刻”分段解析。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .timeutil import to_epoch_seconds, to_iso_cst
from .model import GRADE_RANK


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class MetricBoundaries:
    degraded: float
    unhealthy: float

    def __post_init__(self) -> None:
        if self.degraded > self.unhealthy:
            raise ConfigError(
                f"阈值边界顺序错误: degraded={self.degraded} > unhealthy={self.unhealthy}"
            )


@dataclass(frozen=True)
class Thresholds:
    version: str
    consecutive_failures: MetricBoundaries
    timeout_ratio: MetricBoundaries
    effective_time: Optional[int] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "effective_time": self.effective_time,
            "effective_iso": to_iso_cst(self.effective_time) if self.effective_time is not None else None,
            "consecutive_failures": {
                "degraded": self.consecutive_failures.degraded,
                "unhealthy": self.consecutive_failures.unhealthy,
            },
            "timeout_ratio": {
                "degraded": self.timeout_ratio.degraded,
                "unhealthy": self.timeout_ratio.unhealthy,
            },
        }


@dataclass
class GateConfig:
    required_grade: str = "degraded"
    wait_seconds: int = 60
    eval_time: Optional[int] = None

    def __post_init__(self) -> None:
        if self.required_grade not in GRADE_RANK:
            raise ConfigError(f"未知门禁等级: {self.required_grade!r}")
        if int(self.wait_seconds) < 0:
            raise ConfigError("门禁等待时限不能为负")

    def to_dict(self) -> dict[str, Any]:
        return {
            "required_grade": self.required_grade,
            "required_rank": GRADE_RANK[self.required_grade],
            "wait_seconds": self.wait_seconds,
            "eval_time": self.eval_time,
            "eval_iso": to_iso_cst(self.eval_time) if self.eval_time is not None else None,
        }


@dataclass
class ThresholdConfig:
    window_size: int
    gate: GateConfig
    regimes: list[Thresholds] = field(default_factory=list)
    source: Optional[str] = None

    def resolve(self, logical_time: int) -> Thresholds:
        """返回在 ``logical_time`` 时刻生效的阈值版本（取最近一个已生效变更）。"""
        active = self.regimes[0]
        for regime in self.regimes:
            if regime.effective_time is None or regime.effective_time <= logical_time:
                active = regime
            else:
                break
        return active

    def changes(self) -> list[Thresholds]:
        return [r for r in self.regimes if r.effective_time is not None]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "window_size": self.window_size,
            "gate": self.gate.to_dict(),
            "regimes": [r.to_dict() for r in self.regimes],
        }


def _parse_boundaries(raw: Any, metric: str, *, ratio: bool = False) -> MetricBoundaries:
    if not isinstance(raw, dict):
        raise ConfigError(f"阈值 {metric} 必须是对象")
    try:
        degraded = float(raw["degraded"])
        unhealthy = float(raw["unhealthy"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"阈值 {metric} 缺少 degraded/unhealthy 数值边界") from exc
    if ratio and not (0.0 <= degraded <= 1.0 and 0.0 <= unhealthy <= 1.0):
        raise ConfigError(f"超时占比边界必须在 [0,1] 内: {raw}")
    if not ratio and (degraded < 0 or unhealthy < 0):
        raise ConfigError(f"连续失败边界不能为负: {raw}")
    return MetricBoundaries(degraded=degraded, unhealthy=unhealthy)


def config_from_dict(data: dict[str, Any], source: Optional[str] = None) -> ThresholdConfig:
    if not isinstance(data, dict):
        raise ConfigError("阈值配置根节点必须是 JSON 对象")
    window_size = int(data.get("window_size", 5))
    if window_size < 1:
        raise ConfigError("window_size 必须 >= 1")

    gate_raw = data.get("gate", {}) or {}
    eval_raw = gate_raw.get("eval_time")
    eval_time = to_epoch_seconds(eval_raw) if eval_raw is not None and eval_raw != "" else None
    gate = GateConfig(
        required_grade=str(gate_raw.get("required_grade", "degraded")),
        wait_seconds=int(gate_raw.get("wait_seconds", 60)),
        eval_time=eval_time,
    )

    thresholds_raw = data.get("thresholds")
    if not isinstance(thresholds_raw, dict):
        raise ConfigError("配置缺少 thresholds 段")
    default_raw = thresholds_raw.get("default")
    if not isinstance(default_raw, dict):
        raise ConfigError("配置缺少 thresholds.default 基线阈值")

    regimes: list[Thresholds] = []
    default_version = str(thresholds_raw.get("default_version", "t-v1"))
    regimes.append(
        Thresholds(
            version=default_version,
            consecutive_failures=_parse_boundaries(
                default_raw.get("consecutive_failures"), "consecutive_failures"),
            timeout_ratio=_parse_boundaries(
                default_raw.get("timeout_ratio"), "timeout_ratio", ratio=True),
            effective_time=None,
        )
    )
    for change in thresholds_raw.get("changes", []) or []:
        if not isinstance(change, dict):
            raise ConfigError("thresholds.changes 每一项必须是对象")
        effective_raw = change.get("effective_time")
        if effective_raw is None:
            raise ConfigError(f"阈值变更 {change.get('version')} 缺少 effective_time")
        effective = to_epoch_seconds(effective_raw)
        changed_raw = change.get("thresholds", {}) or {}
        base = default_raw
        merged = {
            "consecutive_failures": changed_raw.get(
                "consecutive_failures", base.get("consecutive_failures")),
            "timeout_ratio": changed_raw.get(
                "timeout_ratio", base.get("timeout_ratio")),
        }
        regimes.append(
            Thresholds(
                version=str(change.get("version", f"t-{effective}")),
                consecutive_failures=_parse_boundaries(
                    merged["consecutive_failures"], "consecutive_failures"),
                timeout_ratio=_parse_boundaries(
                    merged["timeout_ratio"], "timeout_ratio", ratio=True),
                effective_time=effective,
            )
        )
    regimes.sort(key=lambda r: (r.effective_time is not None, r.effective_time or 0))
    return ThresholdConfig(window_size=window_size, gate=gate, regimes=regimes, source=source)


def load_config(path: str | Path) -> ThresholdConfig:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"无法读取阈值配置: {path} ({exc})") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"阈值配置不是合法 JSON: {path}: {exc}") from exc
    return config_from_dict(data, source=str(path))


def resolve_config(config: str | Path | dict[str, Any] | ThresholdConfig) -> ThresholdConfig:
    """CLI/校验入口统一接受路径、dict 或已构造配置。"""
    if isinstance(config, ThresholdConfig):
        return config
    if isinstance(config, dict):
        return config_from_dict(config)
    return load_config(config)
