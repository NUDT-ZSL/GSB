from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class InputError(ValueError):
    """Raised when a local input file cannot be interpreted."""


class ConfigError(ValueError):
    """Raised when a rollout declaration is inconsistent."""


@dataclass(frozen=True)
class Version:
    version_id: str
    memory_mib: float
    init_ticks: float = 0.0
    aliases: tuple[str, ...] = ()
    source_index: int = 0


@dataclass(frozen=True)
class Request:
    request_id: str
    tick: float
    class_id: str
    duration: float
    priority: float
    source_index: int
    requested_version: str | None = None
    validation_error: str | None = None


@dataclass(frozen=True)
class Phase:
    phase_id: str
    start_tick: float
    end_tick: float
    targets: dict[str, float]
    class_targets: dict[str, dict[str, float]] = field(default_factory=dict)
    window_start: float | None = None
    window_end: float | None = None
    window_declared: bool = False
    source_index: int = 0

    def required_versions(self) -> tuple[str, ...]:
        versions = {version for version, weight in self.targets.items() if weight > 0.0}
        for target in self.class_targets.values():
            versions.update(version for version, weight in target.items() if weight > 0.0)
        return tuple(sorted(versions, key=str.casefold))

    def targets_for_class(self, class_id: str) -> dict[str, float]:
        return self.class_targets.get(class_id, self.targets)

    @property
    def effective_window_start(self) -> float:
        return self.start_tick if self.window_start is None else self.window_start

    @property
    def effective_window_end(self) -> float:
        if self.window_end is None:
            return self.start_tick
        return self.window_end


@dataclass(frozen=True)
class RollbackSpec:
    rollback_id: str
    target_version: str
    source_versions: tuple[str, ...] = ()
    effective_tick: float | None = None
    check_tick: float | None = None
    condition: Any = None
    triggered: bool | None = None
    source_index: int = 0


@dataclass(frozen=True)
class Config:
    memory_limit_mib: float
    phases: tuple[Phase, ...]
    rollbacks: tuple[RollbackSpec, ...]
    initial_version: str | None = None
    average_rate: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def version_ids(self) -> tuple[str, ...]:
        result: set[str] = set()
        for phase in self.phases:
            result.update(phase.required_versions())
        for rollback in self.rollbacks:
            result.add(rollback.target_version)
        if self.initial_version:
            result.add(self.initial_version)
        return tuple(sorted(result, key=str.casefold))


@dataclass
class LoadedInputs:
    requests: list[Request]
    versions: list[Version]
    config: Config
    sources: dict[str, str] = field(default_factory=dict)


def version_alias_index(versions: list[Version]) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for version in versions:
        candidates = (version.version_id, *version.aliases)
        for candidate in candidates:
            if not candidate:
                continue
            key = str(candidate).strip().casefold()
            existing = aliases.get(key)
            if existing is not None and existing != version.version_id:
                raise ConfigError(
                    f"alias {candidate!r} refers to both {existing!r} and "
                    f"{version.version_id!r}"
                )
            aliases[key] = version.version_id
    return aliases

