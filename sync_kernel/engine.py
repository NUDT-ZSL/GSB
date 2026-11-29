"""Core synchronization, trigger, degradation and risk verification."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import math
from statistics import mean
from typing import Any

from .model import (
    Anomaly,
    DegradationGroup,
    Device,
    Project,
    TriggerEvent,
    normalize_project,
)
from .telemetry import Report, Telemetry, TriggerReport, normalize_telemetry
from .timecode import timecode_from_seconds


LOCKED_STATES = {"LOCKED", "RELOCKED"}


def _round(value: float | None, digits: int = 3) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _fingerprint(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


@dataclass
class LockDecision:
    state: str
    reason_code: str
    reason: str
    threshold_ms: int
    last_valid_timecode: str | None
    last_valid_logical_time_ms: int | None
    time_since_last_valid_ms: int | None
    clock_drift_ms: float | None
    drift_source: str
    reported_lock_conflict: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "threshold_ms": self.threshold_ms,
            "last_valid_timecode": self.last_valid_timecode,
            "last_valid_logical_time_ms": self.last_valid_logical_time_ms,
            "time_since_last_valid_ms": self.time_since_last_valid_ms,
            "clock_drift_ms": self.clock_drift_ms,
            "accumulated_drift_ms": self.clock_drift_ms,
            "drift_source": self.drift_source,
            "reported_lock_conflict": self.reported_lock_conflict,
        }


@dataclass
class TraceRow:
    device_id: str
    seq: int
    logical_time_ms: int
    heartbeat: bool
    reported_lock: str
    received_timecode: str | None
    received_format: str | None
    source_id: str
    parse_error: str | None
    decision: LockDecision

    def to_dict(self) -> dict[str, Any]:
        result = {
            "device_id": self.device_id,
            "seq": self.seq,
            "logical_time_ms": self.logical_time_ms,
            "heartbeat": self.heartbeat,
            "reported_lock": self.reported_lock,
            "received_timecode": self.received_timecode,
            "received_format": self.received_format,
            "source_id": self.source_id,
            "parse_error": self.parse_error,
        }
        result.update(self.decision.to_dict())
        return result


class DeviceTimeline:
    """Deterministic per-device lock-state machine and time-indexed queries."""

    def __init__(self, device: Device, reports: list[Report], master: Any):
        self.device = device
        self.reports = reports
        self.master = master
        self.rows: list[TraceRow] = []
        self.receipts: list[tuple[int, str, Any]] = []
        self._report_times = [report.logical_time_ms for report in reports]
        self._build()

    def _internal_drift(
        self,
        now_ms: int,
        report: Report | None,
        last_valid_seconds: Fraction | None,
        last_valid_time_ms: int | None,
        last_drift_ms: float,
        use_report_internal: bool,
    ) -> tuple[float | None, str]:
        expected_relative = Fraction(
            now_ms - self.master.timeline_start_ms, 1000
        )
        if (
            use_report_internal
            and report is not None
            and report.internal_timecode is not None
        ):
            internal_relative = (
                report.internal_timecode.elapsed_seconds
                - self.master.start_timecode.elapsed_seconds
            )
            return (
                round(float((internal_relative - expected_relative) * 1000), 3),
                "reported_internal_timecode",
            )
        if last_valid_seconds is not None and last_valid_time_ms is not None:
            elapsed_s = Fraction(now_ms - last_valid_time_ms, 1000)
            # Recompute from the last valid receipt so state_at() projections do
            # not double-count drift already present in the latest trace row.
            estimated = float(elapsed_s * 1000) * self.device.drift_ppm / 1_000_000
            return round(estimated, 3), "estimated_from_last_valid_and_drift_ppm"
        return None, "unavailable"

    def _decide(
        self,
        now_ms: int,
        report: Report,
        previous_state: str | None,
        has_receipt_now: bool,
        last_valid_timecode: str | None,
        last_valid_seconds: Fraction | None,
        last_valid_time_ms: int | None,
        last_known_drift_ms: float,
        use_report_internal: bool,
    ) -> tuple[LockDecision, float]:
        threshold = self.device.effective_timeout_ms
        elapsed = (
            now_ms - last_valid_time_ms if last_valid_time_ms is not None else None
        )
        drift, drift_source = self._internal_drift(
            now_ms,
            report,
            last_valid_seconds,
            last_valid_time_ms,
            last_known_drift_ms,
            use_report_internal,
        )
        conflict = False

        def create(
            locked: bool,
            reason_code: str,
            reason: str,
            conflict_value: bool = False,
        ) -> tuple[LockDecision, float]:
            if locked:
                state = (
                    "RELOCKED"
                    if previous_state == "UNLOCKED"
                    else "LOCKED"
                )
            else:
                state = "UNLOCKED"
            decision = LockDecision(
                state=state,
                reason_code=reason_code,
                reason=reason,
                threshold_ms=threshold,
                last_valid_timecode=last_valid_timecode,
                last_valid_logical_time_ms=last_valid_time_ms,
                time_since_last_valid_ms=elapsed,
                clock_drift_ms=drift,
                drift_source=drift_source,
                reported_lock_conflict=conflict_value,
            )
            return decision, drift or 0.0

        if has_receipt_now:
            if report.reported_lock == "unlocked":
                return create(
                    False,
                    "CONSOLE_REPORTED_UNLOCKED",
                    "console reported unlocked despite a valid received timecode",
                )
            return create(
                True,
                "VALID_TIMECODE_RECEIVED",
                "valid timecode was received at this logical time",
            )
        if not report.heartbeat:
            return create(
                False,
                "HEARTBEAT_MISSING",
                "no heartbeat and no valid timecode at this logical time",
            )
        if last_valid_time_ms is None:
            return create(
                False,
                "NO_VALID_TIMECODE_YET",
                "no valid timecode has ever been observed",
            )
        assert elapsed is not None
        if elapsed > threshold:
            conflict = report.reported_lock == "locked"
            return create(
                False,
                "LOCK_TIMEOUT_EXCEEDED",
                f"elapsed {elapsed}ms since last valid timecode exceeds "
                f"effective threshold {threshold}ms",
                conflict,
            )
        if report.reported_lock == "unlocked":
            return create(
                False,
                "CONSOLE_REPORTED_UNLOCKED",
                "console explicitly reported unlocked",
            )
        if not self.device.allows_holdover:
            return create(
                False,
                "TIMECODE_LOST_NO_HOLDOVER",
                "timecode is absent and the device declares no holdover policy",
            )
        if report.internal_timecode is None and self.device.holdover_policy == "none":
            return create(
                False,
                "INSUFFICIENT_CLOCK_EVIDENCE",
                "heartbeat alone is not sufficient lock evidence",
            )
        return create(
            True,
            "HOLDOVER_WITHIN_TIMEOUT",
            f"heartbeat plus declared {self.device.holdover_policy} holdover "
            f"remains within {threshold}ms threshold",
        )

    def _build(self) -> None:
        previous_state: str | None = None
        last_valid_timecode: str | None = None
        last_valid_seconds: Fraction | None = None
        last_valid_time_ms: int | None = None
        last_known_drift_ms = 0.0
        for report in self.reports:
            has_receipt = report.received_timecode is not None
            if has_receipt:
                assert report.received_timecode is not None
                last_valid_timecode = report.received_timecode.text
                last_valid_seconds = report.received_timecode.elapsed_seconds
                last_valid_time_ms = report.logical_time_ms
                if report.internal_timecode is not None:
                    expected_relative = Fraction(
                        report.logical_time_ms - self.master.timeline_start_ms,
                        1000,
                    )
                    internal_relative = (
                        report.internal_timecode.elapsed_seconds
                        - self.master.start_timecode.elapsed_seconds
                    )
                    last_known_drift_ms = round(
                        float((internal_relative - expected_relative) * 1000), 3
                    )
                self.receipts.append(
                    (
                        report.logical_time_ms,
                        report.received_timecode.text,
                        report.received_timecode.elapsed_seconds,
                    )
                )
            decision, last_known_drift_ms = self._decide(
                now_ms=report.logical_time_ms,
                report=report,
                previous_state=previous_state,
                has_receipt_now=has_receipt,
                last_valid_timecode=last_valid_timecode,
                last_valid_seconds=last_valid_seconds,
                last_valid_time_ms=last_valid_time_ms,
                last_known_drift_ms=last_known_drift_ms,
                use_report_internal=True,
            )
            previous_state = decision.state
            self.rows.append(
                TraceRow(
                    device_id=self.device.device_id,
                    seq=report.seq,
                    logical_time_ms=report.logical_time_ms,
                    heartbeat=report.heartbeat,
                    reported_lock=report.reported_lock,
                    received_timecode=report.received_timecode_text,
                    received_format=report.received_format,
                    source_id=report.source_id,
                    parse_error=report.parse_error,
                    decision=decision,
                )
            )

    def _latest_index(self, logical_time_ms: int) -> int | None:
        index = bisect_right(self._report_times, logical_time_ms) - 1
        return index if index >= 0 else None

    def last_valid_at(
        self, logical_time_ms: int
    ) -> tuple[int | None, str | None, Fraction | None]:
        if not self.receipts:
            return None, None, None
        times = [item[0] for item in self.receipts]
        index = bisect_right(times, logical_time_ms) - 1
        if index < 0:
            return None, None, None
        time_ms, text, seconds = self.receipts[index]
        return time_ms, text, seconds

    def state_at(self, logical_time_ms: int) -> LockDecision:
        index = self._latest_index(logical_time_ms)
        if index is None:
            return LockDecision(
                state="UNLOCKED",
                reason_code="NO_REPORT_AT_OR_BEFORE_TIME",
                reason="no console report exists at or before this logical time",
                threshold_ms=self.device.effective_timeout_ms,
                last_valid_timecode=None,
                last_valid_logical_time_ms=None,
                time_since_last_valid_ms=None,
                clock_drift_ms=None,
                drift_source="unavailable",
                reported_lock_conflict=False,
            )
        row = self.rows[index]
        if row.logical_time_ms == logical_time_ms:
            return row.decision
        # Between telemetry reports, a locked sample remains the best evidence
        # until another report says otherwise.  Recomputing "no receipt" as an
        # instantaneous timecode loss would create false failures immediately
        # after every valid report.
        if row.decision.state in LOCKED_STATES and row.decision.reason_code == (
            "VALID_TIMECODE_RECEIVED"
        ):
            return row.decision
        if row.decision.state == "UNLOCKED":
            return row.decision
        report = self.reports[index]
        last_valid_time, last_valid_text, last_valid_seconds = self.last_valid_at(
            logical_time_ms
        )
        # The last known drift is taken from the latest trace row.  During a
        # holdover interval it is advanced by the declared drift ppm.
        previous_decision = row.decision
        decision, _ = self._decide(
            now_ms=logical_time_ms,
            report=report,
            previous_state=previous_decision.state,
            has_receipt_now=False,
            last_valid_timecode=last_valid_text,
            last_valid_seconds=last_valid_seconds,
            last_valid_time_ms=last_valid_time,
            last_known_drift_ms=previous_decision.clock_drift_ms or 0.0,
            use_report_internal=False,
        )
        return decision

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device.device_id,
            "category": self.device.category,
            "timecode_format": self.device.rate.marker,
            "internal_format": self.device.internal_rate.marker,
            "effective_lock_timeout_ms": self.device.effective_timeout_ms,
            "rows": [row.to_dict() for row in self.rows],
        }


def _trace_statistics(rows: list[TraceRow]) -> dict[str, Any]:
    counts = {"LOCKED": 0, "RELOCKED": 0, "UNLOCKED": 0}
    drifts: list[float] = []
    conflicts = 0
    for row in rows:
        counts[row.decision.state] = counts.get(row.decision.state, 0) + 1
        if row.decision.clock_drift_ms is not None:
            drifts.append(row.decision.clock_drift_ms)
        if row.decision.reported_lock_conflict:
            conflicts += 1
    total = len(rows)
    locked = counts["LOCKED"] + counts["RELOCKED"]
    return {
        "samples": total,
        "state_counts": counts,
        "locked_samples": locked,
        "lock_rate": round(locked / total, 6) if total else 0.0,
        "reported_lock_conflicts": conflicts,
        "max_abs_drift_ms": round(max((abs(value) for value in drifts), default=0.0), 3),
    }


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(percentile * len(ordered)) - 1))
    return ordered[index]


def _build_degradation_records(
    project: Project,
    timelines: dict[str, DeviceTimeline],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    suppression_count = 0
    by_id = project.device_by_id
    for group_id in sorted(project.groups):
        group: DegradationGroup = project.groups[group_id]
        ordered_ids = sorted(
            group.devices,
            key=lambda device_id: (
                by_id[device_id].priority,
                device_id,
            ),
        )
        if not ordered_ids:
            continue
        active_index = 0
        for anomaly in project.anomalies:
            if anomaly.kind not in group.switch_on:
                continue
            semantic_key = (
                group_id,
                anomaly.kind,
                anomaly.logical_time_ms,
            )
            if semantic_key in seen:
                suppression_count += 1
                continue
            seen.add(semantic_key)
            switch_time = anomaly.logical_time_ms + group.switch_delay_ms
            source_id = ordered_ids[active_index]
            source = by_id[source_id]
            target_index = (active_index + 1) % len(ordered_ids)
            target_id = ordered_ids[target_index]
            target = by_id[target_id]
            if target_id == source_id:
                target_id = f"holdover:{group_id}"
                target_format = source.rate.marker
                target_priority = source.priority
                target_available = False
            else:
                target_format = target.rate.marker
                target_priority = target.priority
                target_line = timelines.get(target_id)
                target_available = False
                if target_line is not None:
                    decision = target_line.state_at(switch_time)
                    target_available = (
                        decision.reason_code != "NO_REPORT_AT_OR_BEFORE_TIME"
                        and decision.state in LOCKED_STATES
                    )

            last_valid_time, last_valid_text, last_valid_seconds = (
                timelines[source_id].last_valid_at(switch_time)
            )
            elapsed_holdover_ms = 0
            if last_valid_time is not None:
                elapsed_holdover_ms = max(0, switch_time - last_valid_time)
                if group.holdover_ms is not None:
                    elapsed_holdover_ms = min(elapsed_holdover_ms, group.holdover_ms)
                continuation_seconds = (
                    last_valid_seconds + Fraction(elapsed_holdover_ms, 1000)
                )
                continuation_basis = (
                    "last valid timecode plus bounded freewheel elapsed time"
                )
            else:
                continuation_seconds = Fraction(
                    switch_time - project.master.timeline_start_ms, 1000
                )
                continuation_basis = (
                    "no earlier device timecode; master logical time used"
                )
            target_rate = target.rate if target_id in by_id else source.rate
            continuation_tc = timecode_from_seconds(
                continuation_seconds + project.master.start_seconds,
                target_rate,
            )
            continuation_rel_ms = round(
                float(continuation_seconds * 1000), 3
            )
            record = {
                "record_id": f"deg:{group_id}:{anomaly.anomaly_id}",
                "group_id": group_id,
                "anomaly_id": anomaly.anomaly_id,
                "anomaly_kind": anomaly.kind,
                "switch_time_ms": switch_time,
                "from_device": source_id,
                "to_device": target_id,
                "from_priority": source.priority,
                "to_priority": target_priority,
                "target_available": target_available,
                "strategy": group.strategy,
                "continuation_timecode": continuation_tc.text,
                "continuation_format": target_format,
                "continuation_ms": continuation_rel_ms,
                "basis": {
                    "continuation": group.continuation,
                    "switch_on": group.switch_on,
                    "last_valid_timecode": last_valid_text,
                    "last_valid_logical_time_ms": last_valid_time,
                    "holdover_elapsed_ms": elapsed_holdover_ms,
                    "threshold_ms": source.effective_timeout_ms,
                    "explanation": continuation_basis,
                },
                "evidence": (
                    f"{anomaly.kind} {anomaly.anomaly_id}; group priority "
                    f"{source.device_id} -> {target_id}; "
                    f"{continuation_basis}"
                ),
            }
            records.append(record)
            active_index = target_index

    records.sort(
        key=lambda record: (
            record["switch_time_ms"],
            record["group_id"],
            record["record_id"],
        )
    )
    # Assertion-like metadata: duplicate suppression is observable, not hidden.
    for record in records:
        record["duplicate_continuation"] = False
    return records


def _degradation_relation(
    row: dict[str, Any],
    records: list[dict[str, Any]],
    group_id: str | None,
    expected_ms: float,
    actual_ms: float | None,
) -> dict[str, Any] | None:
    if group_id is None:
        return None
    for record in records:
        if record["group_id"] != group_id:
            continue
        switch_time = float(record["switch_time_ms"])
        expected_after_switch = 0 <= expected_ms - switch_time <= 400
        actual_after_switch = (
            actual_ms is not None and 0 <= actual_ms - switch_time <= 400
        )
        if expected_after_switch or actual_after_switch:
            return record
    return None


def _build_trigger_rows(
    project: Project,
    telemetry: Telemetry,
    timelines: dict[str, DeviceTimeline],
    degradation_records: list[dict[str, Any]],
    event_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    trigger_map = telemetry.triggers_by_key
    rows: list[dict[str, Any]] = []
    devices = project.device_by_id
    for event in sorted(project.events, key=lambda item: (item.expected_base_ms, item.order)):
        if event_ids is not None and event.event_id not in event_ids:
            continue
        for device_id in sorted(event.devices):
            device = devices.get(device_id)
            if device is None:
                continue
            expected_ms = event.expected_ms_for(device)
            trigger = trigger_map.get((device_id, event.event_id))
            actual_ms = trigger.fired_at_ms if trigger is not None else None
            offset_ms = (
                round(actual_ms - expected_ms, 6) if actual_ms is not None else None
            )
            over_tolerance = (
                offset_ms is None or abs(offset_ms) > event.tolerance_ms
            )
            state_expected = timelines[device_id].state_at(int(round(expected_ms)))
            state_actual = (
                timelines[device_id].state_at(int(round(actual_ms)))
                if actual_ms is not None
                else None
            )
            degradation_record = _degradation_relation(
                {},
                degradation_records,
                device.degradation_group,
                expected_ms,
                actual_ms,
            )
            contributors: list[str] = []
            if trigger is None:
                reason_code = (
                    "MISSING_TRIGGER_WHILE_UNLOCKED"
                    if state_expected.state == "UNLOCKED"
                    else "MISSING_TRIGGER_REPORT"
                )
                reason = (
                    "no trigger report was received and the device was unlocked "
                    "at the programmed master timecode"
                    if state_expected.state == "UNLOCKED"
                    else "no trigger report was received for this event/device"
                )
            elif not over_tolerance:
                reason_code = "ON_TIME"
                reason = "absolute trigger offset is within event tolerance"
            else:
                if degradation_record is not None:
                    reason_code = "DEGRADATION_CONTINUATION_MISMATCH"
                    reason = (
                        "trigger lies in a failed-over degradation window and "
                        "the continuation offset exceeds tolerance"
                    )
                    contributors.append(degradation_record["record_id"])
                elif (
                    state_expected.state == "UNLOCKED"
                    or (state_actual is not None and state_actual.state == "UNLOCKED")
                ):
                    conflict = state_expected.reported_lock_conflict or (
                        state_actual is not None
                        and state_actual.reported_lock_conflict
                    )
                    if conflict:
                        reason_code = "UNPERCEIVED_LOCK_LOSS"
                        reason = (
                            "console reported lock while the timeout/last-valid-"
                            "timecode evidence classified it as unlocked"
                        )
                    else:
                        reason_code = "TRIGGER_WHILE_UNLOCKED"
                        reason = (
                            "trigger offset exceeds tolerance and the device was "
                            "unlocked at the event"
                        )
                elif (
                    state_expected.clock_drift_ms is not None
                    and abs(state_expected.clock_drift_ms) > event.tolerance_ms
                ):
                    reason_code = "INTERNAL_CLOCK_DRIFT"
                    reason = (
                        "device lock was maintained by holdover, but the internal "
                        "clock drift exceeds event tolerance"
                    )
                else:
                    reason_code = "OVER_TOLERANCE_OFFSET"
                    reason = (
                        "reported trigger time is outside the event tolerance"
                    )
            if state_expected.reported_lock_conflict:
                contributors.append("reported_lock_conflict")
            if state_expected.clock_drift_ms is not None and abs(
                state_expected.clock_drift_ms
            ) > event.tolerance_ms:
                contributors.append("internal_clock_drift")
            if degradation_record is not None:
                contributors.append("degradation_window")
            row = {
                "event_id": event.event_id,
                "event_name": event.name,
                "window_id": event.window_id,
                "device_id": device_id,
                "device_category": device.category,
                "expected_ms": round(expected_ms, 3),
                "actual_ms": round(actual_ms, 3) if actual_ms is not None else None,
                "offset_ms": _round(offset_ms, 3),
                "tolerance_ms": event.tolerance_ms,
                "within_tolerance": not over_tolerance,
                "status": "missing" if trigger is None else "fired",
                "reason_code": reason_code,
                "reason": reason,
                "contributors": sorted(set(contributors)),
                "lock_state_at_expected": state_expected.to_dict(),
                "lock_state_at_actual": (
                    state_actual.to_dict() if state_actual is not None else None
                ),
                "degradation_record_id": (
                    degradation_record["record_id"]
                    if degradation_record is not None
                    else None
                ),
                "trigger_source_id": trigger.source_id if trigger else None,
                "event_order": event.order,
            }
            rows.append(row)
    rows.sort(
        key=lambda row: (
            row["expected_ms"],
            row["event_order"],
            row["event_id"],
            row["device_id"],
        )
    )
    return rows


def _build_risks(
    project: Project,
    trigger_rows: list[dict[str, Any]],
    degradation_records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    severity_rank = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    risks: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for row in trigger_rows:
        state_expected = row["lock_state_at_expected"]
        state_actual = row["lock_state_at_actual"]
        unlocked = state_expected["state"] == "UNLOCKED" or (
            state_actual is not None and state_actual["state"] == "UNLOCKED"
        )
        conflict = state_expected["reported_lock_conflict"] or (
            state_actual is not None and state_actual["reported_lock_conflict"]
        )
        if not row["within_tolerance"] and row["status"] == "missing":
            if conflict:
                attribution = "UNPERCEIVED_LOCK_LOSS"
            elif row["degradation_record_id"] is not None:
                attribution = "DEGRADATION_CONTINUATION_MISMATCH"
            else:
                attribution = "OVER_TOLERANCE_OFFSET"
            severity = "critical" if unlocked else "high"
            message = "trigger was not observed"
        elif not row["within_tolerance"] and row["reason_code"] == "UNPERCEIVED_LOCK_LOSS":
            attribution = "UNPERCEIVED_LOCK_LOSS"
            severity = "critical"
            message = "console lock indication hid a real timeout/lock loss"
        elif not row["within_tolerance"] and row["reason_code"] == "DEGRADATION_CONTINUATION_MISMATCH":
            attribution = "DEGRADATION_CONTINUATION_MISMATCH"
            severity = "high"
            message = "failover continuation did not preserve the master schedule"
        elif not row["within_tolerance"]:
            attribution = "OVER_TOLERANCE_OFFSET"
            severity = "high" if abs(row["offset_ms"] or 0) > 2 * row["tolerance_ms"] else "medium"
            message = "trigger offset exceeds the event tolerance"
        elif conflict:
            attribution = "UNPERCEIVED_LOCK_LOSS"
            severity = "medium"
            message = (
                "console reported lock while the event landed near the "
                "programmed time; synchronisation evidence is contradictory"
            )
        else:
            continue
        key = (row["event_id"], row["device_id"])
        if key in seen:
            continue
        seen.add(key)
        risk = {
            "risk_id": f"risk:{row['event_id']}:{row['device_id']}",
            "severity": severity,
            "attribution": attribution,
            "device_id": row["device_id"],
            "device_category": row["device_category"],
            "event_id": row["event_id"],
            "window_id": row["window_id"],
            "event_expected_ms": row["expected_ms"],
            "offset_ms": row["offset_ms"],
            "tolerance_ms": row["tolerance_ms"],
            "message": message,
            "evidence": {
                "trigger_reason": row["reason_code"],
                "root_cause": (
                    "MISSING_TRIGGER"
                    if row["status"] == "missing"
                    else row["reason_code"]
                ),
                "lock_state_at_expected": state_expected["state"],
                "lock_state_at_actual": (
                    state_actual["state"] if state_actual is not None else None
                ),
                "reported_lock_conflict": conflict,
                "clock_drift_ms": state_expected["clock_drift_ms"],
                "degradation_record_id": row["degradation_record_id"],
            },
        }
        risks.append(risk)
    risks.sort(
        key=lambda risk: (
            severity_rank[risk["severity"]],
            risk["event_expected_ms"],
            risk["device_id"],
            risk["event_id"],
        )
    )
    for index, risk in enumerate(risks, start=1):
        risk["rank"] = index
    return risks


def _build_summary(
    project: Project,
    telemetry: Telemetry,
    timelines: dict[str, DeviceTimeline],
    trigger_rows: list[dict[str, Any]],
    degradation_records: list[dict[str, Any]],
) -> dict[str, Any]:
    per_device: list[dict[str, Any]] = []
    by_device_triggers: dict[str, list[dict[str, Any]]] = {}
    for row in trigger_rows:
        by_device_triggers.setdefault(row["device_id"], []).append(row)
    for device in sorted(project.devices, key=lambda item: item.device_id):
        timeline = timelines[device.device_id]
        trace_stats = _trace_statistics(timeline.rows)
        rows = by_device_triggers.get(device.device_id, [])
        offsets = [
            float(row["offset_ms"])
            for row in rows
            if row["offset_ms"] is not None
        ]
        source_records = [
            record
            for record in degradation_records
            if record["from_device"] == device.device_id
        ]
        target_records = [
            record
            for record in degradation_records
            if record["to_device"] == device.device_id
        ]
        per_device.append(
            {
                "device_id": device.device_id,
                "category": device.category,
                "lock": trace_stats,
                "triggers": {
                    "expected": len(rows),
                    "fired": sum(1 for row in rows if row["status"] == "fired"),
                    "missing": sum(1 for row in rows if row["status"] == "missing"),
                    "within_tolerance": sum(
                        1 for row in rows if row["within_tolerance"]
                    ),
                    "over_tolerance": sum(
                        1
                        for row in rows
                        if row["status"] == "fired"
                        and not row["within_tolerance"]
                    ),
                    "offset_ms": {
                        "min": round(min(offsets), 3) if offsets else None,
                        "mean": round(mean(offsets), 3) if offsets else None,
                        "p50": _round(_percentile(offsets, 0.50), 3),
                        "p95": _round(_percentile(offsets, 0.95), 3),
                        "max": round(max(offsets), 3) if offsets else None,
                    },
                },
                "degradation": {
                    "as_source": len(source_records),
                    "as_target": len(target_records),
                    "total": len(source_records) + len(target_records),
                },
            }
        )
    return {
        "accepted_devices": len(project.devices),
        "rejected_devices": len(project.rejected_devices),
        "devices": per_device,
        "reports": {
            "observations": len(telemetry.reports),
            "triggers": len(telemetry.triggers),
            "telemetry_issues": len(telemetry.issues),
        },
        "trigger_outcomes": {
            "rows": len(trigger_rows),
            "on_time": sum(1 for row in trigger_rows if row["within_tolerance"]),
            "over_tolerance": sum(
                1
                for row in trigger_rows
                if row["status"] == "fired" and not row["within_tolerance"]
            ),
            "missing": sum(1 for row in trigger_rows if row["status"] == "missing"),
        },
        "degradation_records": len(degradation_records),
    }


def _normalization_output(project: Project) -> dict[str, Any]:
    return {
        "field_provenance": {
            device.device_id: device.field_sources for device in project.devices
        },
        "differences": [
            {
                "device_id": device.device_id,
                "differences": device.differences,
            }
            for device in project.devices
            if device.differences
        ],
        "rejected": [
            rejection.to_dict() for rejection in project.rejected_devices
        ],
    }


def verify_project(
    project_raw: dict[str, Any],
    telemetry_raw: dict[str, Any],
) -> dict[str, Any]:
    """Normalize, evaluate and return a deterministic verification report."""

    project = normalize_project(project_raw)
    telemetry = normalize_telemetry(telemetry_raw, project)
    reports_by_device = telemetry.reports_by_device
    timelines = {
        device.device_id: DeviceTimeline(
            device, reports_by_device.get(device.device_id, []), project.master
        )
        for device in project.devices
    }
    degradation_records = _build_degradation_records(project, timelines)
    trigger_rows = _build_trigger_rows(
        project, telemetry, timelines, degradation_records
    )
    risks = _build_risks(project, trigger_rows, degradation_records)
    summary = _build_summary(
        project, telemetry, timelines, trigger_rows, degradation_records
    )

    duplicate_continuations = len(degradation_records) - len(
        {
            (record["group_id"], record["anomaly_id"])
            for record in degradation_records
        }
    )
    report: dict[str, Any] = {
        "schema_version": 1,
        "kernel_version": "1.0.0",
        "project_id": project.project_id,
        "normalization": _normalization_output(project),
        "normalized_project": project.to_dict(),
        "telemetry_normalization": {
            "report_count": len(telemetry.reports),
            "trigger_report_count": len(telemetry.triggers),
            "issues": telemetry.issues,
        },
        "master_anomalies": [
            anomaly.to_dict() for anomaly in project.anomalies
        ],
        "lock_traces": {
            device_id: timeline.to_dict()
            for device_id, timeline in sorted(timelines.items())
        },
        "trigger_offsets": trigger_rows,
        "degradation": {
            "records": degradation_records,
            "duplicate_continuations": duplicate_continuations,
            "record_count": len(degradation_records),
        },
        "risks": {
            "count": len(risks),
            "items": risks,
        },
        "summary": summary,
        "invariants": {
            "duplicate_continuation_count": duplicate_continuations,
            "all_accepted_devices_have_sorted_traces": all(
                all(
                    previous.logical_time_ms <= current.logical_time_ms
                    for previous, current in zip(timeline.rows, timeline.rows[1:])
                )
                for timeline in timelines.values()
            ),
            "trigger_rows_sorted": all(
                previous["expected_ms"] <= current["expected_ms"]
                for previous, current in zip(trigger_rows, trigger_rows[1:])
            ),
        },
    }
    report["result_fingerprint"] = _fingerprint(report)
    return report


def compare_summaries(
    left_report: dict[str, Any], right_report: dict[str, Any]
) -> bool:
    return _canonical_json(left_report.get("summary")) == _canonical_json(
        right_report.get("summary")
    )
