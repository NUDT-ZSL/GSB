"""Scenario and topic configuration with strict validation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """Raised when a scenario declaration is invalid."""


def _require(mapping: dict[str, Any], key: str, where: str) -> Any:
    if key not in mapping:
        raise ConfigError(f"{where}: missing required key {key!r}")
    return mapping[key]


def _int(value: Any, where: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where}: expected integer, got {value!r}")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{where}: expected >= {minimum}, got {value}")
    return value


def _ratio(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}: expected number, got {value!r}")
    ratio = float(value)
    if not 0.0 < ratio <= 1.0:
        raise ConfigError(f"{where}: expected 0 < ratio <= 1, got {ratio}")
    return ratio


@dataclass(frozen=True)
class ConsumerConfig:
    initial_concurrency: int
    min_concurrency: int
    max_concurrency: int
    initial_batch: int
    min_batch: int
    max_batch: int
    processing_limit: int
    drain_target_ticks: int
    processing_limit_schedule: tuple[tuple[int, int], ...] = ()

    @classmethod
    def from_dict(cls, raw: dict[str, Any], where: str) -> "ConsumerConfig":
        value = cls(
            initial_concurrency=_int(
                _require(raw, "initial_concurrency", where),
                f"{where}.initial_concurrency",
                minimum=1,
            ),
            min_concurrency=_int(
                _require(raw, "min_concurrency", where),
                f"{where}.min_concurrency",
                minimum=1,
            ),
            max_concurrency=_int(
                _require(raw, "max_concurrency", where),
                f"{where}.max_concurrency",
                minimum=1,
            ),
            initial_batch=_int(
                _require(raw, "initial_batch", where),
                f"{where}.initial_batch",
                minimum=1,
            ),
            min_batch=_int(
                _require(raw, "min_batch", where),
                f"{where}.min_batch",
                minimum=1,
            ),
            max_batch=_int(
                _require(raw, "max_batch", where),
                f"{where}.max_batch",
                minimum=1,
            ),
            processing_limit=_int(
                _require(raw, "processing_limit", where),
                f"{where}.processing_limit",
                minimum=1,
            ),
            drain_target_ticks=_int(
                _require(raw, "drain_target_ticks", where),
                f"{where}.drain_target_ticks",
                minimum=1,
            ),
        )
        if value.min_concurrency > value.max_concurrency:
            raise ConfigError(f"{where}: min_concurrency exceeds max_concurrency")
        if value.min_batch > value.max_batch:
            raise ConfigError(f"{where}: min_batch exceeds max_batch")
        if not (
            value.min_concurrency
            <= value.initial_concurrency
            <= value.max_concurrency
        ):
            raise ConfigError(f"{where}: initial_concurrency outside bounds")
        if not value.min_batch <= value.initial_batch <= value.max_batch:
            raise ConfigError(f"{where}: initial_batch outside bounds")

        schedule: list[tuple[int, int]] = []
        raw_schedule = raw.get("processing_limit_schedule", [])
        if not isinstance(raw_schedule, list):
            raise ConfigError(f"{where}.processing_limit_schedule must be a list")
        last_tick = -1
        for index, entry in enumerate(raw_schedule):
            entry_where = f"{where}.processing_limit_schedule[{index}]"
            if not isinstance(entry, dict):
                raise ConfigError(f"{entry_where} must be an object")
            tick = _int(_require(entry, "tick", entry_where), f"{entry_where}.tick", minimum=0)
            limit = _int(
                _require(entry, "processing_limit", entry_where),
                f"{entry_where}.processing_limit",
                minimum=1,
            )
            if tick <= last_tick:
                raise ConfigError(f"{entry_where}: schedule ticks must increase")
            schedule.append((tick, limit))
            last_tick = tick
        return cls(
            initial_concurrency=value.initial_concurrency,
            min_concurrency=value.min_concurrency,
            max_concurrency=value.max_concurrency,
            initial_batch=value.initial_batch,
            min_batch=value.min_batch,
            max_batch=value.max_batch,
            processing_limit=value.processing_limit,
            drain_target_ticks=value.drain_target_ticks,
            processing_limit_schedule=tuple(schedule),
        )

    def limit_at(self, tick: int) -> int:
        limit = self.processing_limit
        for start_tick, scheduled_limit in self.processing_limit_schedule:
            if start_tick > tick:
                break
            limit = scheduled_limit
        return limit

    def to_dict(self) -> dict[str, Any]:
        return {
            "initial_concurrency": self.initial_concurrency,
            "min_concurrency": self.min_concurrency,
            "max_concurrency": self.max_concurrency,
            "initial_batch": self.initial_batch,
            "min_batch": self.min_batch,
            "max_batch": self.max_batch,
            "processing_limit": self.processing_limit,
            "drain_target_ticks": self.drain_target_ticks,
            "processing_limit_schedule": [
                {"tick": tick, "processing_limit": limit}
                for tick, limit in self.processing_limit_schedule
            ],
        }


@dataclass(frozen=True)
class ControlConfig:
    hysteresis_ticks: int
    drop_watermark_ratio: float
    drop_target_ratio: float
    recovery_ratio: float
    capacity: int

    @classmethod
    def from_dict(
        cls, raw: dict[str, Any], where: str, capacity: int
    ) -> "ControlConfig":
        value = cls(
            hysteresis_ticks=_int(
                _require(raw, "hysteresis_ticks", where),
                f"{where}.hysteresis_ticks",
                minimum=1,
            ),
            drop_watermark_ratio=_ratio(
                _require(raw, "drop_watermark_ratio", where),
                f"{where}.drop_watermark_ratio",
            ),
            drop_target_ratio=_ratio(
                _require(raw, "drop_target_ratio", where),
                f"{where}.drop_target_ratio",
            ),
            recovery_ratio=_ratio(
                _require(raw, "recovery_ratio", where),
                f"{where}.recovery_ratio",
            ),
            capacity=capacity,
        )
        if value.drop_target_ratio > value.drop_watermark_ratio:
            raise ConfigError(f"{where}: drop_target_ratio must not exceed watermark")
        if value.recovery_ratio > value.drop_target_ratio:
            raise ConfigError(f"{where}: recovery_ratio must not exceed drop target")
        return value

    @property
    def drop_watermark(self) -> int:
        return int(self.capacity * self.drop_watermark_ratio)

    @property
    def drop_target(self) -> int:
        return int(self.capacity * self.drop_target_ratio)

    @property
    def recovery_watermark(self) -> int:
        return int(self.capacity * self.recovery_ratio)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hysteresis_ticks": self.hysteresis_ticks,
            "drop_watermark_ratio": self.drop_watermark_ratio,
            "drop_target_ratio": self.drop_target_ratio,
            "recovery_ratio": self.recovery_ratio,
            "capacity": self.capacity,
            "drop_watermark": self.drop_watermark,
            "drop_target": self.drop_target,
            "recovery_watermark": self.recovery_watermark,
        }


@dataclass(frozen=True)
class TopicConfig:
    topic: str
    kind: str
    capacity: int
    arrival_model: dict[str, Any]
    payload_model: dict[str, Any]
    level_weights: dict[str, float]
    consumer: ConsumerConfig
    control: ControlConfig

    @classmethod
    def from_dict(cls, raw: dict[str, Any], where: str) -> "TopicConfig":
        topic = _require(raw, "topic", where)
        if not isinstance(topic, str) or not topic:
            raise ConfigError(f"{where}.topic must be a non-empty string")
        kind = _require(raw, "kind", where)
        if not isinstance(kind, str) or not kind:
            raise ConfigError(f"{where}.kind must be a non-empty string")
        capacity = _int(
            _require(raw, "capacity", where), f"{where}.capacity", minimum=1
        )
        consumer_raw = _require(raw, "consumer", where)
        control_raw = _require(raw, "control", where)
        if not isinstance(consumer_raw, dict):
            raise ConfigError(f"{where}.consumer must be an object")
        if not isinstance(control_raw, dict):
            raise ConfigError(f"{where}.control must be an object")
        consumer = ConsumerConfig.from_dict(consumer_raw, f"{where}.consumer")
        control = ControlConfig.from_dict(control_raw, f"{where}.control", capacity)
        if control.drop_watermark >= capacity:
            raise ConfigError(f"{where}: drop watermark must be below capacity")
        arrival_raw = raw.get("arrival_model", {})
        if not isinstance(arrival_raw, dict):
            raise ConfigError(f"{where}.arrival_model must be an object")
        payload_raw = raw.get("payload_bytes", {})
        if not isinstance(payload_raw, dict):
            raise ConfigError(f"{where}.payload_bytes must be an object")
        weights_raw = raw.get("level_weights", {})
        if not isinstance(weights_raw, dict):
            raise ConfigError(f"{where}.level_weights must be an object")
        level_weights: dict[str, float] = {}
        for level, weight in weights_raw.items():
            if isinstance(weight, bool) or not isinstance(weight, (int, float)):
                raise ConfigError(f"{where}.level_weights.{level} must be numeric")
            if float(weight) < 0:
                raise ConfigError(f"{where}.level_weights.{level} must be >= 0")
            level_weights[str(level)] = float(weight)
        return cls(
            topic=topic,
            kind=kind,
            capacity=capacity,
            arrival_model=dict(arrival_raw),
            payload_model=dict(payload_raw),
            level_weights=level_weights,
            consumer=consumer,
            control=control,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "topic": self.topic,
            "kind": self.kind,
            "capacity": self.capacity,
            "arrival_model": self.arrival_model,
            "payload_bytes": self.payload_model,
            "level_weights": self.level_weights,
            "consumer": self.consumer.to_dict(),
            "control": self.control.to_dict(),
        }


@dataclass(frozen=True)
class ScenarioConfig:
    schema_version: str
    scenario: str
    seed: int
    horizon_ticks: int
    event_levels: dict[str, int]
    highest_level: str
    topics: tuple[TopicConfig, ...]
    source_path: Path

    @property
    def topic_map(self) -> dict[str, TopicConfig]:
        return {topic.topic: topic for topic in self.topics}

    @classmethod
    def from_dict(cls, raw: dict[str, Any], source_path: Path) -> "ScenarioConfig":
        if not isinstance(raw, dict):
            raise ConfigError("scenario declaration must be an object")
        schema_version = _require(raw, "schema_version", "scenario")
        if schema_version != "1.0":
            raise ConfigError(
                f"scenario.schema_version: unsupported value {schema_version!r}"
            )
        scenario = _require(raw, "scenario", "scenario")
        if not isinstance(scenario, str) or not scenario:
            raise ConfigError("scenario.scenario must be a non-empty string")
        seed = _int(_require(raw, "seed", "scenario"), "scenario.seed", minimum=0)
        horizon_ticks = _int(
            _require(raw, "horizon_ticks", "scenario"),
            "scenario.horizon_ticks",
            minimum=1,
        )

        levels_raw = _require(raw, "event_levels", "scenario")
        if not isinstance(levels_raw, dict) or not levels_raw:
            raise ConfigError("scenario.event_levels must be a non-empty object")
        event_levels: dict[str, int] = {}
        for level, severity in levels_raw.items():
            if not isinstance(level, str) or not level:
                raise ConfigError("scenario.event_levels keys must be strings")
            level_severity = _int(
                severity, f"scenario.event_levels.{level}", minimum=1
            )
            if level_severity in event_levels.values():
                raise ConfigError(
                    f"scenario.event_levels.{level}: duplicate severity {level_severity}"
                )
            event_levels[level] = level_severity
        highest_level = _require(raw, "highest_level", "scenario")
        if highest_level not in event_levels:
            raise ConfigError("scenario.highest_level is not declared in event_levels")
        max_severity = max(event_levels.values())
        if event_levels[highest_level] != max_severity:
            raise ConfigError("scenario.highest_level must have the maximum severity")

        topics_raw = _require(raw, "topics", "scenario")
        if not isinstance(topics_raw, list) or not topics_raw:
            raise ConfigError("scenario.topics must be a non-empty list")
        topics: list[TopicConfig] = []
        names: set[str] = set()
        for index, topic_raw in enumerate(topics_raw):
            where = f"scenario.topics[{index}]"
            if not isinstance(topic_raw, dict):
                raise ConfigError(f"{where} must be an object")
            topic = TopicConfig.from_dict(topic_raw, where)
            if topic.topic in names:
                raise ConfigError(f"scenario.topics: duplicate topic {topic.topic!r}")
            for level in topic.level_weights:
                if level not in event_levels:
                    raise ConfigError(
                        f"{where}.level_weights: undeclared level {level!r}"
                    )
            names.add(topic.topic)
            topics.append(topic)
        return cls(
            schema_version=schema_version,
            scenario=scenario,
            seed=seed,
            horizon_ticks=horizon_ticks,
            event_levels=dict(sorted(event_levels.items(), key=lambda item: item[1])),
            highest_level=highest_level,
            topics=tuple(topics),
            source_path=source_path,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "scenario": self.scenario,
            "seed": self.seed,
            "horizon_ticks": self.horizon_ticks,
            "event_levels": self.event_levels,
            "highest_level": self.highest_level,
            "topics": [topic.to_dict() for topic in self.topics],
        }


def load_scenario(scenario_dir: str | Path) -> tuple[ScenarioConfig, Path]:
    scenario_path = Path(scenario_dir)
    config_path = scenario_path / "config.json"
    events_path = scenario_path / "events.jsonl"
    if not config_path.exists():
        raise ConfigError(f"missing scenario configuration: {config_path}")
    if not events_path.exists():
        raise ConfigError(f"missing scenario event stream: {events_path}")
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot read {config_path}: {exc}") from exc
    config = ScenarioConfig.from_dict(raw, config_path)
    return config, events_path

