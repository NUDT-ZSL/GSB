"""Typed scenario model.

The JSON loader is deliberately thin: this module only defines immutable
records and structural validation.  The admission engine consumes the records
without re-reading JSON.
"""

from __future__ import annotations

from dataclasses import dataclass


class ConfigError(ValueError):
    """Raised when the local scenario JSON is structurally invalid."""


@dataclass(frozen=True, slots=True)
class PoolConfig:
    physical_capacity_bytes: int
    exhaustion_threshold_bytes: int = 0


@dataclass(frozen=True, slots=True)
class VolumeConfig:
    volume_id: str
    declared_capacity_bytes: int
    priority: int


@dataclass(frozen=True, slots=True)
class RetentionEvent:
    event_seq: int
    batch_seq: int
    volume_id: str
    kind: str
    retained_bytes: int


@dataclass(frozen=True, slots=True)
class WriteRequest:
    request_seq: int
    batch_seq: int
    batch_label: str
    volume_id: str
    bytes: int
    write_type: str


@dataclass(frozen=True, slots=True)
class Scenario:
    seed: int | None
    pool: PoolConfig
    volumes: tuple[VolumeConfig, ...]
    retention_events: tuple[RetentionEvent, ...]
    write_requests: tuple[WriteRequest, ...]
    description: str = ""
    incremental_snapshot: RetentionEvent | None = None


RETENTION_KINDS = frozenset({"snapshot", "clone"})


def validate_scenario(scenario: Scenario) -> None:
    """Fail early for ambiguous or physically impossible declarations."""

    if scenario.pool.physical_capacity_bytes <= 0:
        raise ConfigError("pool.physical_capacity_bytes must be positive")
    if scenario.pool.exhaustion_threshold_bytes < 0:
        raise ConfigError("pool.exhaustion_threshold_bytes must be >= 0")
    if not scenario.volumes:
        raise ConfigError("at least one volume is required")

    volume_ids: set[str] = set()
    for volume in scenario.volumes:
        if not volume.volume_id:
            raise ConfigError("volume id must not be empty")
        if volume.volume_id in volume_ids:
            raise ConfigError(f"duplicate volume id: {volume.volume_id}")
        volume_ids.add(volume.volume_id)
        if volume.declared_capacity_bytes <= 0:
            raise ConfigError(
                f"volume {volume.volume_id} declared capacity must be positive"
            )

    event_seqs: set[int] = set()
    for event in scenario.retention_events:
        if event.event_seq in event_seqs:
            raise ConfigError(f"duplicate retention event_seq: {event.event_seq}")
        event_seqs.add(event.event_seq)
        if event.volume_id not in volume_ids:
            raise ConfigError(
                f"retention event {event.event_seq} references unknown volume "
                f"{event.volume_id}"
            )
        if event.kind not in RETENTION_KINDS:
            raise ConfigError(
                f"retention event {event.event_seq} has unsupported kind "
                f"{event.kind!r}"
            )
        if event.batch_seq < 0:
            raise ConfigError(
                f"retention event {event.event_seq} batch_seq must be >= 0"
            )
        if event.retained_bytes < 0:
            raise ConfigError(
                f"retention event {event.event_seq} retained_bytes must be >= 0"
            )

    request_seqs: set[int] = set()
    for request in scenario.write_requests:
        if request.request_seq in request_seqs:
            raise ConfigError(f"duplicate request_seq: {request.request_seq}")
        request_seqs.add(request.request_seq)
        if request.volume_id not in volume_ids:
            raise ConfigError(
                f"write request {request.request_seq} references unknown volume "
                f"{request.volume_id}"
            )
        if request.batch_seq < 0:
            raise ConfigError(
                f"write request {request.request_seq} batch_seq must be >= 0"
            )
        if request.bytes <= 0:
            raise ConfigError(
                f"write request {request.request_seq} bytes must be positive"
            )
        if not request.write_type:
            raise ConfigError(
                f"write request {request.request_seq} write_type must not be empty"
            )
        if not request.batch_label:
            raise ConfigError(
                f"write request {request.request_seq} batch label must not be empty"
            )

    incremental = scenario.incremental_snapshot
    if incremental is not None:
        if incremental.volume_id not in volume_ids:
            raise ConfigError(
                "incremental snapshot references unknown volume "
                f"{incremental.volume_id}"
            )
        if incremental.kind not in RETENTION_KINDS:
            raise ConfigError(
                f"incremental snapshot has unsupported kind {incremental.kind!r}"
            )
        if incremental.batch_seq < 0:
            raise ConfigError("incremental snapshot batch_seq must be >= 0")
        if incremental.retained_bytes < 0:
            raise ConfigError("incremental snapshot retained_bytes must be >= 0")
