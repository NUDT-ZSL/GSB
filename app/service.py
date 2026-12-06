from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .config import load_config
from .errors import (
    DEVICE_NOT_FOUND,
    LEDGER_VERSION_CONFLICT,
    BusinessError,
    ValidationError,
)
from .metrics import build_metrics_report
from .reference import compare_with_reference, run_reference
from .state_machine import run_kernel
from .store import LedgerStore
from .validation import (
    load_and_validate,
    load_event_stream,
    validate_devices,
    validate_replicas,
)


def _canonical_hash(
    config_raw: dict[str, Any],
    replicas_raw: dict[str, Any],
    devices_raw: dict[str, Any],
    events_raw: dict[str, Any],
) -> str:
    payload = json.dumps(
        {
            "config": config_raw,
            "replicas": replicas_raw,
            "devices": devices_raw,
            "events": events_raw,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


@dataclass
class StartupState:
    status: str
    version: str
    previous_version: str | None
    version_changed: bool
    fingerprint: str
    conflict_reason: str | None = None


class LabService:
    def __init__(
        self,
        config_path: str | Path,
        *,
        base_dir: str | Path | None = None,
        database_path: str | Path | None = None,
    ):
        self.config_path = Path(config_path)
        self.base_dir = Path(base_dir or Path.cwd())
        self.config = load_config(self.config_path)
        replicas_path = self.base_dir / "data/replicas.json"
        devices_path = self.base_dir / "data/devices.json"
        events_path = self.base_dir / self.config.event_stream_path
        self.replicas, self.devices, validation_errors = load_and_validate(
            replicas_path, devices_path
        )
        if validation_errors:
            raise ValidationError(validation_errors)
        self.event_stream = load_event_stream(events_path, self.replicas)
        self.default_device_id = str(
            self.event_stream.get("device_id") or self.devices[0].device_id
        )
        matching_devices = [
            device
            for device in self.devices
            if device.device_id == self.default_device_id
        ]
        if not matching_devices:
            raise ValidationError(
                [
                    BusinessError(
                        DEVICE_NOT_FOUND,
                        f"event stream references unknown device "
                        f"'{self.default_device_id}'",
                        device_id=self.default_device_id,
                    )
                ]
            )
        self.default_device = matching_devices[0]
        self.replicas_raw = {
            "replicas": [
                {
                    "replica_id": replica.replica_id,
                    "scanner_group": replica.scanner_group,
                    "memory_required_mb": replica.memory_required_mb,
                    "estimated_slices": replica.estimated_slices,
                    "retention_weight": replica.retention_weight,
                }
                for replica in self.replicas
            ]
        }
        self.devices_raw = {
            "devices": [
                {
                    "device_id": device.device_id,
                    "time_slice_capacity": device.time_slice_capacity,
                    "memory_capacity_mb": device.memory_capacity_mb,
                    "time_slice_seconds": device.time_slice_seconds,
                }
                for device in self.devices
            ]
        }
        with open(self.config_path, "r", encoding="utf-8") as handle:
            self.config_raw = json.load(handle)
        self.fingerprint = _canonical_hash(
            self.config_raw,
            self.replicas_raw,
            self.devices_raw,
            self.event_stream,
        )
        db_path = (
            Path(database_path)
            if database_path is not None
            else self.base_dir / self.config.database_path
        )
        if not db_path.is_absolute():
            db_path = self.base_dir / db_path
        self.store = LedgerStore(db_path)
        self.startup: StartupState | None = None

    def initialize(self) -> StartupState:
        version = self.config.ledger_version
        existing = self.store.get_version(version)
        if existing is not None:
            current_fingerprint = existing["source_fingerprint"]
            if current_fingerprint == self.fingerprint:
                self.startup = StartupState(
                    status="reused",
                    version=version,
                    previous_version=existing.get("previous_version"),
                    version_changed=bool(existing.get("previous_version")),
                    fingerprint=self.fingerprint,
                )
            else:
                self.startup = StartupState(
                    status="version_conflict",
                    version=version,
                    previous_version=existing.get("previous_version"),
                    version_changed=True,
                    fingerprint=self.fingerprint,
                    conflict_reason=(
                        "ledger_version already exists with a different "
                        "configuration/event fingerprint"
                    ),
                )
            return self.startup

        kernel_result = run_kernel(
            self.config,
            self.replicas,
            self.devices,
            self.event_stream,
        )
        reference_actions = run_reference(
            self.config,
            self.replicas,
            self.devices,
            self.event_stream,
        )
        comparison = compare_with_reference(kernel_result, reference_actions)
        metrics_report = build_metrics_report(
            kernel_result,
            self.config,
            self.default_device,
            self.replicas,
        )
        self.store.write_run(
            version=version,
            fingerprint=self.fingerprint,
            seed=(
                int(self.event_stream["seed"])
                if self.event_stream.get("seed") is not None
                else None
            ),
            created_at=datetime.now(timezone.utc).isoformat(),
            kernel_result=kernel_result,
            comparison=comparison,
            metrics_report=metrics_report,
        )
        ledger = self.store.get_version(version)
        assert ledger is not None
        previous = ledger.get("previous_version")
        self.startup = StartupState(
            status="created",
            version=version,
            previous_version=previous,
            version_changed=bool(previous),
            fingerprint=self.fingerprint,
        )
        return self.startup

    def current_version(self) -> str:
        if self.startup is None:
            self.initialize()
        assert self.startup is not None
        return self.startup.version

    def ledger_info(self, version: str | None = None) -> dict[str, Any]:
        requested = version or self.current_version()
        ledger = self.store.require_version(requested)
        is_current = requested == self.current_version()
        conflict = (
            is_current
            and self.startup is not None
            and self.startup.status == "version_conflict"
        )
        return {
            "version": ledger["version"],
            "source_fingerprint": ledger["source_fingerprint"],
            "seed": ledger["seed"],
            "ledger_status": "version_conflict" if conflict else ledger["status"],
            "previous_version": ledger.get("previous_version"),
            "version_changed": bool(ledger.get("previous_version")),
            "is_current": is_current,
            "created_at": ledger["created_at"],
            "summary": ledger["summary"],
            "startup_status": self.startup.status if self.startup else None,
            "conflict_reason": (
                self.startup.conflict_reason
                if conflict and self.startup
                else None
            ),
            "conflict_code": LEDGER_VERSION_CONFLICT if conflict else 0,
        }

    def versions(self) -> list[dict[str, Any]]:
        rows = self.store.list_versions()
        current = self.current_version()
        for row in rows:
            row["is_current"] = row["version"] == current
        return rows

    def ledger_bundle(self, version: str) -> dict[str, Any]:
        info = self.ledger_info(version)
        events = self.store.query_events(version, limit=5000)
        leases = self.store.query_leases(version)
        utilization = {
            device.device_id: self.store.query_utilization(
                version, device.device_id
            )
            for device in self.devices
        }
        return {
            "info": info,
            "initial_lease_state_table": self.store.get_initial_states(version),
            "events": events,
            "leases": leases,
            "utilization": utilization,
            "comparison": self.store.get_comparison(version),
            "capacity_audit": self.store.get_capacity_audit(version),
            "metrics_report": self.store.get_metrics_report(version),
        }

    def initial_states(self, version: str | None = None) -> list[dict[str, Any]]:
        return self.store.get_initial_states(version or self.current_version())

    def query_leases(
        self,
        *,
        version: str | None = None,
        replica_id: str | None = None,
        from_tick: int | None = None,
        to_tick: int | None = None,
        event_types: Iterable[str] | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        version = version or self.current_version()
        self.store.require_version(version)
        if from_tick is not None and to_tick is not None and from_tick > to_tick:
            raise BusinessError(
                2102,
                "from_tick must be <= to_tick",
                tick=from_tick,
            )
        limit = limit or self.config.default_limit
        alias_map = {
            "grant": "LEASE_GRANTED",
            "granted": "LEASE_GRANTED",
            "lease_granted": "LEASE_GRANTED",
            "renew": "LEASE_RENEWED",
            "renewal": "LEASE_RENEWED",
            "renewed": "LEASE_RENEWED",
            "expire": "LEASE_EXPIRED",
            "expired": "LEASE_EXPIRED",
            "expiry": "LEASE_EXPIRED",
            "evict": "LEASE_EVICTED",
            "eviction": "LEASE_EVICTED",
            "evicted": "LEASE_EVICTED",
            "complete": "LEASE_COMPLETED",
            "completed": "LEASE_COMPLETED",
            "requeue": "REQUEUE_INSERTED",
        }
        normalized_types = (
            [
                alias_map.get(value.strip().lower(), value)
                for value in event_types
                if value
            ]
            if event_types
            else None
        )
        events = self.store.query_events(
            version,
            replica_id=replica_id,
            from_tick=from_tick,
            to_tick=to_tick,
            event_types=normalized_types,
            limit=limit,
        )
        leases = self.store.query_leases(
            version,
            replica_id=replica_id,
            from_tick=from_tick,
            to_tick=to_tick,
        )
        return {
            "version": version,
            "replica_id": replica_id,
            "from_tick": from_tick,
            "to_tick": to_tick,
            "events": events,
            "records": events,
            "event_count": len(events),
            "leases": leases,
        }

    def utilization(
        self,
        device_id: str,
        *,
        version: str | None = None,
        from_tick: int | None = None,
        to_tick: int | None = None,
    ) -> dict[str, Any]:
        version = version or self.current_version()
        self.store.require_version(version)
        if from_tick is not None and to_tick is not None and from_tick > to_tick:
            raise BusinessError(
                2102,
                "from_tick must be <= to_tick",
                tick=from_tick,
            )
        rows = self.store.query_utilization(
            version,
            device_id,
            from_tick=from_tick,
            to_tick=to_tick,
        )
        return {
            "version": version,
            "device_id": device_id,
            "rows": rows,
            "row_count": len(rows),
        }

    def metrics_report(self, version: str | None = None) -> dict[str, Any]:
        return self.store.get_metrics_report(version or self.current_version())

    def comparison(self, version: str | None = None) -> dict[str, Any]:
        return self.store.get_comparison(version or self.current_version())

    def capacity_audit(self, version: str | None = None) -> dict[str, Any]:
        return self.store.get_capacity_audit(version or self.current_version())

    def validate_payload(
        self,
        replicas_raw: list[dict[str, Any]],
        devices_raw: list[dict[str, Any]],
    ) -> dict[str, Any]:
        replicas, replica_errors = validate_replicas(replicas_raw)
        devices, device_errors = validate_devices(devices_raw)
        errors = replica_errors + device_errors
        return {
            "code": errors[0].code if errors else 0,
            "valid": not errors,
            "codes": [error.code for error in errors],
            "errors": [error.as_dict() for error in errors],
            "replica_state_table": [
                {
                    "replica_id": replica.replica_id,
                    "scanner_group": replica.scanner_group,
                    "memory_required_mb": replica.memory_required_mb,
                    "estimated_slices": replica.estimated_slices,
                    "retention_weight": replica.retention_weight,
                    "lease_state": "IDLE",
                }
                for replica in replicas
            ],
            "devices": [
                {
                    "device_id": device.device_id,
                    "time_slice_capacity": device.time_slice_capacity,
                    "memory_capacity_mb": device.memory_capacity_mb,
                    "time_slice_seconds": device.time_slice_seconds,
                }
                for device in devices
            ],
        }

