from __future__ import annotations

import copy
import threading
from pathlib import Path
from typing import Any

from .allocator import allocate_members, assert_quota_safe, device_usage
from .checkpoint import CheckpointStore, RestoreResult
from .errors import BusinessError
from .inputs import load_and_validate


SCHEMA_VERSION = 1


def _sorted_ids(values: list[str] | set[str]) -> list[str]:
    return sorted(str(value) for value in values)


class OrchestratorEngine:
    def __init__(self, data_dir: str | Path, db_path: str | Path):
        self.data_dir = Path(data_dir)
        self.db_path = Path(db_path)
        self.inputs, self.validation = load_and_validate(self.data_dir)
        self._lock = threading.RLock()
        self.store = CheckpointStore(self.db_path)
        self.restore_result: RestoreResult
        restored = self.store.restore()
        self.restore_result = restored
        if restored.snapshot is None:
            baseline = self._build_baseline()
            metadata = self.store.commit(baseline)
            baseline["_checkpoint"] = metadata
            self.state = baseline
        else:
            self._validate_restored_snapshot(restored.snapshot)
            restored.snapshot["_checkpoint"] = restored.metadata
            self.state = restored.snapshot

    def close(self) -> None:
        with self._lock:
            self.store.close()

    def _build_baseline(self) -> dict[str, Any]:
        devices: dict[str, dict[str, Any]] = {}
        for device in self.validation.devices:
            devices[device.device_id] = {
                "device_id": device.device_id,
                "instrument_type": device.instrument_type,
                "gpu_capacity_mb": device.gpu_capacity_mb,
                "max_step_samples": device.max_step_samples,
                "online": device.online,
                "joined_at_sequence": 0,
            }

        members: dict[str, dict[str, Any]] = {}
        for member in self.validation.members:
            members[member.member_id] = {
                **member.to_dict(),
                "status": "waiting",
                "device_id": None,
                "consumed_samples": 0,
                "consumed_intervals": [],
                "last_consumed_position_exclusive": None,
                "failed_at_event_id": None,
                "failed_at_sequence": None,
                "failed_at_logical_time": None,
            }
        allocate_members(members, devices)
        assert_quota_safe(members, devices)

        snapshot: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "checkpoint_version": 0,
            "advance_sequence": 0,
            "event_index": 0,
            "last_logical_time": None,
            "generation": {
                "input_fingerprint": self.inputs.fingerprints,
                "sample_stream_length": len(self.inputs.sample_stream),
            },
            "devices": devices,
            "members": members,
            "rejections": self.validation.rejections,
            "validation_summary": self._validation_summary(),
            "cursor": 0,
            "stats": {
                "events_processed": 0,
                "reorg_triggers": 0,
                "effective_training_steps": 0,
                "training_rounds": 0,
                "samples_consumed_total": 0,
                "removed_members_total": 0,
                "migrated_members_total": 0,
                "remounted_members_total": 0,
            },
            "history": [],
            "last_reconciliation": None,
        }
        self._validate_internal_state(snapshot)
        return snapshot

    def _validation_summary(self) -> dict[str, Any]:
        code_counts: dict[str, int] = {}
        for rejection in self.validation.rejections:
            code = str(rejection["business_code"])
            code_counts[code] = code_counts.get(code, 0) + 1
        return {
            "accepted_members": len(self.validation.members),
            "accepted_devices": len(self.validation.devices),
            "rejected_entries": len(self.validation.rejections),
            "rejection_code_counts": code_counts,
        }

    def _validate_restored_snapshot(self, snapshot: dict[str, Any]) -> None:
        current_fingerprint = self.inputs.fingerprints
        if snapshot.get("generation", {}).get("input_fingerprint") != current_fingerprint:
            raise BusinessError(
                5001,
                "input files changed since the latest checkpoint was written",
                {
                    "checkpoint_fingerprint": snapshot.get("generation", {}).get(
                        "input_fingerprint"
                    ),
                    "current_fingerprint": current_fingerprint,
                },
            )
        self._validate_internal_state(snapshot)

    def _validate_internal_state(self, snapshot: dict[str, Any]) -> None:
        if snapshot.get("schema_version") != SCHEMA_VERSION:
            raise BusinessError(
                4001,
                "checkpoint state schema version is unsupported",
                {"schema_version": snapshot.get("schema_version")},
            )
        if snapshot.get("checkpoint_version") != snapshot.get("advance_sequence"):
            raise BusinessError(4002, "checkpoint version and advance sequence differ")
        if snapshot.get("advance_sequence") != snapshot.get("event_index"):
            raise BusinessError(4002, "advance sequence and event index differ")
        if int(snapshot["event_index"]) > len(self.inputs.events):
            raise BusinessError(4002, "event index exceeds the input event sequence")
        stream_length = len(self.inputs.sample_stream)
        if snapshot.get("generation", {}).get("sample_stream_length") != stream_length:
            raise BusinessError(4002, "sample stream length differs from the checkpoint")
        cursor = int(snapshot["cursor"])
        if cursor < 0 or cursor > stream_length:
            raise BusinessError(4002, "checkpoint cursor is outside the sample stream")

        declared_by_id = {
            member.member_id: member for member in self.validation.members
        }
        state_members = snapshot.get("members")
        if not isinstance(state_members, dict):
            raise BusinessError(4002, "checkpoint members are missing")
        if set(state_members) != set(declared_by_id):
            raise BusinessError(
                3008,
                "checkpoint member set does not match accepted declarations",
                {
                    "missing": _sorted_ids(set(declared_by_id) - set(state_members)),
                    "unexpected": _sorted_ids(set(state_members) - set(declared_by_id)),
                },
            )
        for member_id, declaration in declared_by_id.items():
            member = state_members[member_id]
            for key, expected in declaration.to_dict().items():
                if member.get(key) != expected:
                    raise BusinessError(
                        3008,
                        "checkpoint member declaration differs from the input file",
                        {
                            "member_id": member_id,
                            "field": key,
                            "expected": expected,
                            "actual": member.get(key),
                        },
                    )

        state_devices = snapshot.get("devices")
        if not isinstance(state_devices, dict):
            raise BusinessError(4002, "checkpoint devices are missing")
        for device in self.validation.devices:
            state_device = state_devices.get(device.device_id)
            if state_device is None:
                raise BusinessError(
                    4002,
                    "baseline device is absent from the checkpoint",
                    {"device_id": device.device_id},
                )
            baseline_capability = int(state_device.get("joined_at_sequence", 0)) == 0
            if baseline_capability and (
                state_device["instrument_type"] != device.instrument_type
                or int(state_device["gpu_capacity_mb"]) != device.gpu_capacity_mb
            ):
                raise BusinessError(
                    4002,
                    "device capability differs from the input ledger",
                    {"device_id": device.device_id},
                )
        try:
            assert_quota_safe(state_members, state_devices)
        except ValueError as exc:
            raise BusinessError(4002, str(exc)) from exc

        try:
            self._validate_sample_coverage(state_members, cursor, stream_length)
        except ValueError as exc:
            raise BusinessError(4002, str(exc)) from exc
        history = snapshot.get("history")
        if not isinstance(history, list) or len(history) != int(snapshot["event_index"]):
            raise BusinessError(
                4002,
                "checkpoint history does not match the processed event count",
            )

    @staticmethod
    def _validate_sample_coverage(
        members: dict[str, dict[str, Any]],
        cursor: int,
        stream_length: int,
    ) -> None:
        all_ranges: list[tuple[int, int]] = []
        for member in members.values():
            intervals = member.get("consumed_intervals", [])
            consumed = sum(int(end) - int(start) for start, end in intervals)
            if consumed != int(member["consumed_samples"]):
                raise ValueError(
                    f"member {member['member_id']} interval length differs from consumption"
                )
            for start, end in intervals:
                start_value = int(start)
                end_value = int(end)
                if start_value < 0 or end_value <= start_value or end_value > stream_length:
                    raise ValueError(
                        f"member {member['member_id']} has an invalid sample interval"
                    )
                all_ranges.append((start_value, end_value))
        all_ranges.sort()
        expected = 0
        for start, end in all_ranges:
            if start != expected:
                raise ValueError("sample position intervals are not contiguous")
            expected = end
        if expected != cursor:
            raise ValueError("sample position intervals do not cover the checkpoint cursor")

    def _reconcile(
        self,
        old_effective: set[str],
        snapshot: dict[str, Any],
        removed: list[str],
    ) -> dict[str, Any]:
        members = snapshot["members"]
        effective = {
            member_id
            for member_id, member in members.items()
            if member["status"] in {"assigned", "waiting"}
        }
        active = {
            member_id
            for member_id, member in members.items()
            if member["status"] == "assigned"
        }
        waiting = {
            member_id
            for member_id, member in members.items()
            if member["status"] == "waiting"
        }
        for member_id in effective:
            member = members.get(member_id)
            if member is None:
                raise BusinessError(
                    3008,
                    "reorganised member is absent from checkpoint state",
                    {"member_id": member_id},
                )
            if member["status"] == "assigned":
                device = snapshot["devices"].get(member["device_id"])
                if device is None or not device["online"]:
                    raise BusinessError(
                        3008,
                        "reorganised member is mounted on an unavailable device",
                        {"member_id": member_id, "device_id": member["device_id"]},
                    )
        for member_id in removed:
            member = members.get(member_id)
            if member is None or member["status"] != "failed":
                raise BusinessError(
                    3008,
                    "removed member was not excluded from the effective set",
                    {"member_id": member_id},
                )
        try:
            assert_quota_safe(members, snapshot["devices"])
            self._validate_sample_coverage(
                members,
                int(snapshot["cursor"]),
                len(self.inputs.sample_stream),
            )
        except ValueError as exc:
            raise BusinessError(3008, str(exc)) from exc
        return {
            "checkpoint_member_set": _sorted_ids(old_effective),
            "current_effective_members": _sorted_ids(effective),
            "active_members": _sorted_ids(active),
            "waiting_members": _sorted_ids(waiting),
            "removed_from_effective": _sorted_ids(removed),
            "retained_members": _sorted_ids(effective & old_effective),
            "introduced_members": _sorted_ids(effective - old_effective),
            "checkpoint_member_set_matches": True,
            "quota_safe": True,
            "sample_positions_contiguous": True,
            "cursor_before_training": int(snapshot["cursor"]),
        }

    def _apply_event(
        self,
        snapshot: dict[str, Any],
        event: Any,
        sequence: int,
    ) -> list[str]:
        event_type = event.event_type
        device_id = event.device_id
        if event_type == "device_failure":
            device = snapshot["devices"].get(device_id)
            if device is None:
                raise BusinessError(
                    3003,
                    f"failure event references an unknown device: {device_id}",
                    {"event_id": event.event_id, "device_id": device_id},
                )
            removed: list[str] = []
            was_online = bool(device["online"])
            if device["online"]:
                device["online"] = False
                for member in snapshot["members"].values():
                    if (
                        member["status"] == "assigned"
                        and member["device_id"] == device_id
                    ):
                        member["status"] = "failed"
                        member["device_id"] = None
                        member["failed_at_event_id"] = event.event_id
                        member["failed_at_sequence"] = sequence
                        member["failed_at_logical_time"] = event.logical_time
                        removed.append(member["member_id"])
            snapshot["last_event_outcome"] = {
                "event_type": "device_failure",
                "device_id": device_id,
                "device_was_online": was_online,
                "removed_members": removed,
            }
            return removed

        if event_type == "device_join":
            existing = snapshot["devices"].get(device_id)
            if existing is not None and existing["online"]:
                raise BusinessError(
                    3004,
                    f"device is already online: {device_id}",
                    {"event_id": event.event_id, "device_id": device_id},
                )
            instrument_type = event.instrument_type
            capacity = event.gpu_capacity_mb
            max_step = event.max_step_samples
            if existing is not None:
                instrument_type = instrument_type or existing["instrument_type"]
                capacity = (
                    capacity
                    if capacity is not None
                    else existing["gpu_capacity_mb"]
                )
                max_step = (
                    max_step
                    if max_step is not None
                    else existing["max_step_samples"]
                )
            if (
                not isinstance(instrument_type, str)
                or not instrument_type.strip()
                or capacity is None
                or int(capacity) <= 0
                or max_step is None
                or int(max_step) <= 0
            ):
                raise BusinessError(
                    3005,
                    "join event requires a type, positive capacity and step limit",
                    {"event_id": event.event_id, "device_id": device_id},
                )
            snapshot["devices"][device_id] = {
                "device_id": device_id,
                "instrument_type": instrument_type.strip(),
                "gpu_capacity_mb": int(capacity),
                "max_step_samples": int(max_step),
                "online": True,
                "joined_at_sequence": sequence,
            }
            snapshot["last_event_outcome"] = {
                "event_type": "device_join",
                "device_id": device_id,
                "removed_members": [],
            }
            return []

        raise BusinessError(
            3002,
            f"unsupported event type: {event_type}",
            {"event_id": event.event_id},
        )

    def _reallocate(
        self,
        snapshot: dict[str, Any],
        old_members: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        allocate_members(snapshot["members"], snapshot["devices"])
        assert_quota_safe(snapshot["members"], snapshot["devices"])
        migrations: list[dict[str, Any]] = []
        for member_id, member in sorted(snapshot["members"].items()):
            old = old_members.get(member_id)
            if old is None:
                continue
            old_status = old["status"]
            new_status = member["status"]
            old_device = old["device_id"]
            new_device = member["device_id"]
            if old_status == new_status == "assigned" and old_device == new_device:
                continue
            if old_status == "waiting" and new_status == "assigned":
                kind = "waiting_to_assigned"
            elif old_status == "assigned" and new_status == "assigned":
                kind = "device_migration"
            elif old_status == "assigned" and new_status == "waiting":
                kind = "assigned_to_waiting"
            elif old_status == "failed" or new_status == "failed":
                continue
            else:
                continue
            migrations.append(
                {
                    "member_id": member_id,
                    "kind": kind,
                    "from_status": old_status,
                    "from_device_id": old_device,
                    "to_status": new_status,
                    "to_device_id": new_device,
                }
            )
        return migrations

    @staticmethod
    def _append_interval(member: dict[str, Any], start: int, end: int) -> None:
        intervals = member["consumed_intervals"]
        if intervals and int(intervals[-1][1]) == start:
            intervals[-1][1] = end
        else:
            intervals.append([start, end])

    def _train(
        self,
        snapshot: dict[str, Any],
        rounds: int,
    ) -> dict[str, Any]:
        active_members = sorted(
            (
                member
                for member in snapshot["members"].values()
                if member["status"] == "assigned"
            ),
            key=lambda member: member["member_id"],
        )
        start_cursor = int(snapshot["cursor"])
        cursor = start_cursor
        stream_length = len(self.inputs.sample_stream)
        member_steps = 0
        for _round_index in range(rounds):
            for member in active_members:
                step_samples = int(member["step_samples"])
                end = cursor + step_samples
                if end > stream_length:
                    raise BusinessError(
                        3006,
                        "the sample stream is exhausted before the event can finish",
                        {
                            "required_position": end,
                            "stream_length": stream_length,
                            "cursor": cursor,
                            "member_id": member["member_id"],
                        },
                    )
                self._append_interval(member, cursor, end)
                member["consumed_samples"] = int(member["consumed_samples"]) + step_samples
                member["last_consumed_position_exclusive"] = end
                cursor = end
                member_steps += 1
        snapshot["cursor"] = cursor
        return {
            "rounds_requested": rounds,
            "rounds_completed": rounds if active_members else 0,
            "active_members": [member["member_id"] for member in active_members],
            "member_steps": member_steps,
            "samples_consumed": cursor - start_cursor,
            "position_start": start_cursor,
            "position_end_exclusive": cursor,
        }

    def advance(
        self,
        event_id: str | None = None,
        expected_sequence: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            next_index = int(self.state["event_index"])
            if next_index >= len(self.inputs.events):
                raise BusinessError(
                    3007,
                    "there is no pending event to advance",
                    {
                        "processed_events": next_index,
                        "event_count": len(self.inputs.events),
                    },
                )
            next_sequence = next_index + 1
            if expected_sequence is not None and int(expected_sequence) != next_sequence:
                raise BusinessError(
                    3001,
                    "expected_sequence does not match the next event",
                    {"expected": next_sequence, "actual": expected_sequence},
                )
            event = self.inputs.events[next_index]
            if event_id is not None and event_id != event.event_id:
                raise BusinessError(
                    3001,
                    "event_id does not match the next event",
                    {"expected": event.event_id, "actual": event_id},
                )

            old_state = self.state
            snapshot = copy.deepcopy(old_state)
            snapshot.pop("_checkpoint", None)
            old_effective = {
                member_id
                for member_id, member in snapshot["members"].items()
                if member["status"] in {"assigned", "waiting"}
            }
            old_members = {
                member_id: {
                    "status": member["status"],
                    "device_id": member["device_id"],
                }
                for member_id, member in snapshot["members"].items()
            }
            removed = self._apply_event(
                snapshot,
                event,
                next_sequence,
            )
            migrations = self._reallocate(snapshot, old_members)
            reconciliation = self._reconcile(old_effective, snapshot, removed)
            training = self._train(snapshot, event.steps_after_event)
            reconciliation["cursor_after_training"] = int(snapshot["cursor"])
            reconciliation["training_member_steps"] = training["member_steps"]

            snapshot["checkpoint_version"] = next_sequence
            snapshot["advance_sequence"] = next_sequence
            snapshot["event_index"] = next_sequence
            snapshot["last_logical_time"] = event.logical_time
            snapshot["last_reconciliation"] = reconciliation
            stats = snapshot["stats"]
            stats["events_processed"] += 1
            stats["reorg_triggers"] += 1
            stats["effective_training_steps"] += training["member_steps"]
            stats["training_rounds"] += training["rounds_completed"]
            stats["samples_consumed_total"] = int(snapshot["cursor"])
            stats["removed_members_total"] += len(removed)
            stats["migrated_members_total"] += sum(
                1 for migration in migrations if migration["kind"] == "device_migration"
            )
            stats["remounted_members_total"] += sum(
                1
                for migration in migrations
                if migration["kind"] == "waiting_to_assigned"
            )
            assignments = {
                member_id: member["device_id"]
                for member_id, member in snapshot["members"].items()
                if member["status"] == "assigned"
            }
            active = sorted(assignments)
            waiting = sorted(
                member_id
                for member_id, member in snapshot["members"].items()
                if member["status"] == "waiting"
            )
            history_entry = {
                "advance_sequence": next_sequence,
                "checkpoint_version": next_sequence,
                "event_id": event.event_id,
                "event_type": event.event_type,
                "logical_time": event.logical_time,
                "trigger_time": event.logical_time,
                "device_id": event.device_id,
                "removed_members": _sorted_ids(removed),
                "migrations": migrations,
                "assignments": assignments,
                "active_members": active,
                "waiting_members": waiting,
                "device_usage": device_usage(
                    snapshot["members"],
                    snapshot["devices"],
                ),
                "training": training,
                "continuity": reconciliation,
                "cursor_before_training": reconciliation["cursor_before_training"],
                "cursor_after_training": reconciliation["cursor_after_training"],
            }
            snapshot["history"].append(history_entry)
            snapshot.pop("last_event_outcome", None)
            self._validate_internal_state(snapshot)
            metadata = self.store.commit(snapshot)
            snapshot["_checkpoint"] = metadata
            self.state = snapshot
            return {
                "ok": True,
                "sequence": next_sequence,
                "advance_sequence": next_sequence,
                "event_id": event.event_id,
                "event_type": event.event_type,
                "logical_time": event.logical_time,
                "removed_members": _sorted_ids(removed),
                "migrations": migrations,
                "waiting_members": waiting,
                "assignments": assignments,
                "device_usage": history_entry["device_usage"],
                "training": training,
                "continuity": reconciliation,
                "checkpoint": metadata,
                "totals": self._totals(),
            }

    def _totals(self) -> dict[str, Any]:
        stats = dict(self.state["stats"])
        stats.update(
            {
                "cursor_position": int(self.state["cursor"]),
                "sample_stream_length": len(self.inputs.sample_stream),
                "events_remaining": len(self.inputs.events)
                - int(self.state["event_index"]),
            }
        )
        return stats

    def assignments_view(self) -> dict[str, Any]:
        with self._lock:
            members = [
                {
                    **{
                        key: member[key]
                        for key in (
                            "member_id",
                            "instrument_type",
                            "step_samples",
                            "gpu_quota_mb",
                            "status",
                            "device_id",
                            "consumed_samples",
                            "consumed_intervals",
                            "last_consumed_position_exclusive",
                            "failed_at_event_id",
                            "failed_at_sequence",
                            "failed_at_logical_time",
                        )
                    },
                }
                for member in sorted(
                    self.state["members"].values(),
                    key=lambda item: item["member_id"],
                )
            ]
            devices = device_usage(
                self.state["members"],
                self.state["devices"],
            )
            next_event = (
                self.inputs.events[int(self.state["event_index"])].to_dict()
                if int(self.state["event_index"]) < len(self.inputs.events)
                else None
            )
            return {
                "ok": True,
                "sequence": int(self.state["advance_sequence"]),
                "checkpoint_version": int(self.state["checkpoint_version"]),
                "checkpoint": self.state.get("_checkpoint"),
                "cursor_position": int(self.state["cursor"]),
                "members": members,
                "devices": devices,
                "waiting_members": [
                    member["member_id"]
                    for member in members
                    if member["status"] == "waiting"
                ],
                "failed_members": [
                    member["member_id"]
                    for member in members
                    if member["status"] == "failed"
                ],
                "active_members": [
                    member["member_id"]
                    for member in members
                    if member["status"] == "assigned"
                ],
                "rejections": self.state["rejections"],
                "validation_summary": self.state["validation_summary"],
                "next_event": next_event,
            }

    def events_view(self) -> dict[str, Any]:
        with self._lock:
            processed_count = int(self.state["event_index"])
            history_by_sequence = {
                entry["advance_sequence"]: entry
                for entry in self.state["history"]
            }
            events = []
            for index, event in enumerate(self.inputs.events, start=1):
                item = event.to_dict()
                item["sequence"] = index
                item["processed"] = index <= processed_count
                item["reorg"] = history_by_sequence.get(index)
                events.append(item)
            next_event = (
                self.inputs.events[processed_count].to_dict()
                if processed_count < len(self.inputs.events)
                else None
            )
            if next_event is not None:
                next_event["sequence"] = processed_count + 1
            return {
                "ok": True,
                "sequence": int(self.state["advance_sequence"]),
                "processed_events": processed_count,
                "event_count": len(self.inputs.events),
                "next_event": next_event,
                "events": events,
            }

    def _report_checks(self) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        history = self.state["history"]
        checks: list[dict[str, Any]] = []

        def add_check(
            name: str,
            expected: Any,
            actual: Any,
        ) -> None:
            checks.append(
                {
                    "name": name,
                    "expected": expected,
                    "actual": actual,
                    "passed": expected == actual,
                }
            )

        event_count = len(history)
        effective_steps = sum(
            int(entry["training"]["member_steps"]) for entry in history
        )
        sample_total = sum(
            int(entry["training"]["samples_consumed"]) for entry in history
        )
        removed_total = sum(len(entry["removed_members"]) for entry in history)
        migrated_total = sum(
            1
            for entry in history
            for migration in entry["migrations"]
            if migration["kind"] == "device_migration"
        )
        remounted_total = sum(
            1
            for entry in history
            for migration in entry["migrations"]
            if migration["kind"] == "waiting_to_assigned"
        )
        add_check("event_count", event_count, self.state["event_index"])
        add_check(
            "effective_training_steps",
            effective_steps,
            self.state["stats"]["effective_training_steps"],
        )
        add_check(
            "samples_consumed_total",
            sample_total,
            self.state["stats"]["samples_consumed_total"],
        )
        training_rounds = sum(
            int(entry["training"]["rounds_completed"]) for entry in history
        )
        add_check(
            "training_rounds",
            training_rounds,
            self.state["stats"]["training_rounds"],
        )
        add_check("final_cursor", sample_total, self.state["cursor"])
        add_check(
            "removed_members_total",
            removed_total,
            self.state["stats"]["removed_members_total"],
        )
        add_check(
            "migrated_members_total",
            migrated_total,
            self.state["stats"]["migrated_members_total"],
        )
        add_check(
            "remounted_members_total",
            remounted_total,
            self.state["stats"]["remounted_members_total"],
        )
        expected_cursor = 0
        chain_ok = True
        for entry in history:
            before = int(entry["cursor_before_training"])
            after = int(entry["cursor_after_training"])
            consumed = int(entry["training"]["samples_consumed"])
            if before != expected_cursor or after != before + consumed:
                chain_ok = False
                break
            expected_cursor = after
        add_check("event_cursor_chain", True, chain_ok)
        add_check("event_final_cursor", expected_cursor, self.state["cursor"])
        event_checkpoints_ok = all(
            int(entry["checkpoint_version"]) == int(entry["advance_sequence"])
            for entry in history
        )
        add_check("event_checkpoint_versions", True, event_checkpoints_ok)
        try:
            self._validate_sample_coverage(
                self.state["members"],
                int(self.state["cursor"]),
                len(self.inputs.sample_stream),
            )
            coverage_ok = True
        except ValueError:
            coverage_ok = False
        add_check("sample_interval_coverage", True, coverage_ok)
        try:
            assert_quota_safe(
                self.state["members"],
                self.state["devices"],
            )
            quota_ok = True
        except ValueError:
            quota_ok = False
        add_check("quota_safety", True, quota_ok)
        recompute = {
            "effective_training_steps": effective_steps,
            "samples_consumed_total": sample_total,
            "removed_members_total": removed_total,
            "migrated_members_total": migrated_total,
            "remounted_members_total": remounted_total,
            "event_count": event_count,
            "final_cursor": expected_cursor,
            "training_rounds": training_rounds,
            "formulae": {
                "effective_training_steps": (
                    "sum(event.training.member_steps)"
                ),
                "samples_consumed_total": (
                    "sum(event.training.samples_consumed)"
                ),
                "training_rounds": (
                    "sum(event.training.rounds_completed)"
                ),
                "final_cursor": (
                    "sum(event.training.position_end_exclusive - "
                    "event.training.position_start)"
                ),
                "removed_members_total": "sum(len(event.removed_members))",
                "migrated_members_total": (
                    "sum(event migrations with kind=device_migration)"
                ),
                "remounted_members_total": (
                    "sum(event migrations with kind=waiting_to_assigned)"
                ),
            },
        }
        return checks, recompute

    def report(self) -> dict[str, Any]:
        with self._lock:
            checks, recompute = self._report_checks()
            continuation_valid = all(check["passed"] for check in checks)
            return {
                "ok": True,
                "report_version": 1,
                "continuation_valid": continuation_valid,
                "sequence": int(self.state["advance_sequence"]),
                "checkpoint_version": int(self.state["checkpoint_version"]),
                "checkpoint": self.state.get("_checkpoint"),
                "input_fingerprint": self.state["generation"]["input_fingerprint"],
                "stats": self._totals(),
                "recomputed": recompute,
                "verification": {
                    "all_passed": continuation_valid,
                    "checks": checks,
                },
                "events": self.state["history"],
                "rejections": self.state["rejections"],
                "validation_summary": self.state["validation_summary"],
            }

    def checkpoints_view(self) -> dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "current": self.state.get("_checkpoint"),
                "restore": {
                    "fallback_used": self.restore_result.fallback_used,
                    "fallback_reason": self.restore_result.fallback_reason,
                },
                "checkpoints": self.store.list_checkpoints(),
                "audit": self.store.list_audit(),
            }

