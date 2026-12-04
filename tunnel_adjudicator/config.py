"""本地 JSON 配置的加载与校验。"""

import json
from dataclasses import dataclass
from pathlib import Path


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class SloSpec:
    percentile: float
    threshold_ms: int
    error_budget: int


@dataclass(frozen=True)
class DependencySpec:
    resource: str
    mean_ms: int
    jitter_ms: int


@dataclass(frozen=True)
class InterfaceSpec:
    name: str
    kind: str
    weight: int
    base_bytes: int
    bytes_jitter: float
    concurrency: int
    arrival_mean_ms: int
    process_base_ms: int
    process_jitter_ms: int
    bytes_per_ms: int
    overlap_probability: float
    dependencies: tuple
    slo: SloSpec


@dataclass(frozen=True)
class Config:
    seed: int
    period_ms: int
    window_ms: int
    target_requests: int
    tail_percentile: float
    tie_precision: float
    interfaces: tuple
    resources: tuple

    @property
    def window_count(self) -> int:
        if self.period_ms % self.window_ms != 0:
            raise ConfigError("period_ms 必须能被 window_ms 整除")
        return self.period_ms // self.window_ms


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ConfigError(message)


def load_config(path) -> Config:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    _require(isinstance(raw.get("seed"), int), "seed 必须为整数")
    _require(isinstance(raw.get("period_ms"), int) and raw["period_ms"] > 0, "period_ms 必须为正整数")
    _require(isinstance(raw.get("window_ms"), int) and raw["window_ms"] > 0, "window_ms 必须为正整数")
    _require(raw["period_ms"] % raw["window_ms"] == 0, "period_ms 必须能被 window_ms 整除")
    _require(isinstance(raw.get("target_requests"), int) and raw["target_requests"] > 0, "target_requests 必须为正整数")
    tail = raw.get("tail_percentile", 90)
    _require(isinstance(tail, (int, float)) and 0 < tail <= 100, "tail_percentile 必须位于 (0,100]")
    tie_precision = raw.get("tie_precision", 0.02)
    _require(isinstance(tie_precision, (int, float)) and tie_precision >= 0, "tie_precision 必须为非负数")

    resources = tuple(raw.get("resources", []))
    resource_names = {item["name"] for item in resources}

    interfaces = []
    seen_names = set()
    for item in raw["interfaces"]:
        name = item["name"]
        _require(name not in seen_names, f"接口名重复: {name}")
        seen_names.add(name)
        slo_raw = item["slo"]
        slo = SloSpec(
            percentile=float(slo_raw["percentile"]),
            threshold_ms=int(slo_raw["threshold_ms"]),
            error_budget=int(slo_raw["error_budget"]),
        )
        _require(0 < slo.percentile <= 100, f"{name} 的 SLO 分位必须位于 (0,100]")
        _require(slo.threshold_ms > 0 and slo.error_budget > 0, f"{name} 的 SLO 阈值与预算必须为正")
        deps = tuple(
            DependencySpec(
                resource=dep["resource"],
                mean_ms=int(dep["mean_ms"]),
                jitter_ms=int(dep["jitter_ms"]),
            )
            for dep in item.get("dependencies", [])
        )
        for dep in deps:
            _require(dep.resource in resource_names, f"{name} 引用了未声明资源 {dep.resource}")
            _require(dep.mean_ms > 0 and dep.jitter_ms >= 0, f"{name} 依赖参数非法")
        spec = InterfaceSpec(
            name=name,
            kind=item.get("kind", "upload"),
            weight=int(item.get("weight", 1)),
            base_bytes=int(item["base_bytes"]),
            bytes_jitter=float(item.get("bytes_jitter", 0.2)),
            concurrency=int(item["concurrency"]),
            arrival_mean_ms=int(item["arrival_mean_ms"]),
            process_base_ms=int(item["process_base_ms"]),
            process_jitter_ms=int(item.get("process_jitter_ms", 0)),
            bytes_per_ms=int(item["bytes_per_ms"]),
            overlap_probability=float(item.get("overlap_probability", 0.0)),
            dependencies=deps,
            slo=slo,
        )
        _require(spec.concurrency > 0 and spec.arrival_mean_ms > 0, f"{name} 并发与到达参数必须为正")
        interfaces.append(spec)

    _require(interfaces, "interfaces 不能为空")
    return Config(
        seed=int(raw["seed"]),
        period_ms=int(raw["period_ms"]),
        window_ms=int(raw["window_ms"]),
        target_requests=int(raw["target_requests"]),
        tail_percentile=float(tail),
        tie_precision=float(tie_precision),
        interfaces=tuple(interfaces),
        resources=resources,
    )
