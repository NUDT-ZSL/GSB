"""Console report normalization, ordering and replay-safe deduplication."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any

from .model import Project
from .timecode import (
    ParsedTimecode,
    Rate,
    TimecodeError,
    parse_timecode_value,
    resolve_rate_with_encoding,
    seconds_to_ms,
)


@dataclass
class Report:
    seq: int
    device_id: str
    logical_time_ms: int
    heartbeat: bool
    reported_lock: str
    received_timecode: ParsedTimecode | None
    received_timecode_text: str | None
    received_format: str | None
    internal_timecode: ParsedTimecode | None
    internal_timecode_text: str | None
    internal_format: str | None
    source_id: str
    parse_error: str | None
    fingerprint: str
    raw: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "device_id": self.device_id,
            "logical_time_ms": self.logical_time_ms,
            "heartbeat": self.heartbeat,
            "reported_lock": self.reported_lock,
            "received_timecode": self.received_timecode_text,
            "received_timecode_parsed": (
                self.received_timecode.to_dict()
                if self.received_timecode is not None
                else None
            ),
            "received_format": self.received_format,
            "internal_timecode": self.internal_timecode_text,
            "internal_timecode_parsed": (
                self.internal_timecode.to_dict()
                if self.internal_timecode is not None
                else None
            ),
            "internal_format": self.internal_format,
            "source_id": self.source_id,
            "parse_error": self.parse_error,
        }


@dataclass
class TriggerReport:
    seq: int
    device_id: str
    event_id: str
    fired_at_ms: float
    fired_timecode: ParsedTimecode | None
    fired_timecode_text: str | None
    source_id: str
    fingerprint: str
    raw: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "device_id": self.device_id,
            "event_id": self.event_id,
            "fired_at_ms": self.fired_at_ms,
            "fired_timecode": self.fired_timecode_text,
            "source_id": self.source_id,
        }


@dataclass
class Telemetry:
    reports: list[Report]
    triggers: list[TriggerReport]
    issues: list[dict[str, Any]] = field(default_factory=list)

    @property
    def reports_by_device(self) -> dict[str, list[Report]]:
        result: dict[str, list[Report]] = {}
        for report in self.reports:
            result.setdefault(report.device_id, []).append(report)
        return result

    @property
    def triggers_by_key(self) -> dict[tuple[str, str], TriggerReport]:
        return {
            (trigger.device_id, trigger.event_id): trigger
            for trigger in self.triggers
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_count": len(self.reports),
            "trigger_count": len(self.triggers),
            "issues": self.issues,
        }


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _fingerprint(value: Any, prefix: str) -> str:
    digest = hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()[:16]
    return f"{prefix}:{digest}"


def _as_int(value: Any, default: int | None = None) -> int | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(round(float(value)))
        except (TypeError, ValueError):
            return default


def _as_float(value: Any, default: float | None = None) -> float | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_lock_value(value: Any) -> str:
    if isinstance(value, bool):
        return "locked" if value else "unlocked"
    if value is None:
        return "unknown"
    text = str(value).strip().lower()
    if text in {"locked", "lock", "true", "1", "in_lock", "ok", "synced"}:
        return "locked"
    if text in {
        "unlocked",
        "unlock",
        "false",
        "0",
        "lost",
        "free",
        "not_locked",
    }:
        return "unlocked"
    return "unknown"


def _rates_compatible(left: Rate, right: Rate) -> bool:
    return left.actual_fps == right.actual_fps and left.nominal_fps == right.nominal_fps


def _parse_optional_timecode(
    text: Any,
    declared_rate: Rate,
    format_raw: Any,
    field_name: str,
    encoding_raw: Any = None,
) -> tuple[ParsedTimecode | None, str | None, str | None]:
    if text is None or (isinstance(text, str) and not text.strip()):
        return None, None, None
    rate = declared_rate
    resolved_format: str | None = None
    if format_raw is not None:
        try:
            rate, _ = resolve_rate_with_encoding(format_raw, encoding_raw)
            resolved_format = rate.marker
        except TimecodeError as exc:
            return None, str(format_raw), f"{field_name}: {exc}"
        if not _rates_compatible(rate, declared_rate):
            return (
                None,
                str(format_raw),
                f"{field_name}: format {rate.marker} does not match declared "
                f"{declared_rate.marker}",
            )
    else:
        resolved_format = declared_rate.marker
    try:
        parsed = parse_timecode_value(
            text,
            rate,
            encoding="drop_frame" if rate.drop_frame else None,
        )
    except TimecodeError as exc:
        return None, resolved_format, f"{field_name}: {exc}"
    return parsed, resolved_format, None


def normalize_telemetry(raw: dict[str, Any], project: Project) -> Telemetry:
    if not isinstance(raw, dict):
        raise ValueError("telemetry JSON must be an object")
    devices = project.device_by_id
    issues: list[dict[str, Any]] = []
    report_conflicts: dict[tuple[str, int | str], list[tuple[str, Report]]] = {}
    raw_reports = raw.get("reports", raw.get("observations", []))
    if not isinstance(raw_reports, list):
        raise ValueError("telemetry.reports must be a list")
    reports: list[Report] = []
    unknown_devices: dict[str, int] = {}
    for index, entry in enumerate(raw_reports):
        if not isinstance(entry, dict):
            issues.append(
                {
                    "index": index,
                    "kind": "report",
                    "code": "INVALID_REPORT",
                    "message": "report entry is not an object",
                }
            )
            continue
        device_id = str(entry.get("device_id", entry.get("device", "")))
        device = devices.get(device_id)
        if device is None:
            unknown_devices[device_id] = unknown_devices.get(device_id, 0) + 1
            continue
        logical_ms = _as_int(
            entry.get("logical_time_ms", entry.get("at_ms", entry.get("time_ms"))),
            None,
        )
        if logical_ms is None:
            issues.append(
                {
                    "index": index,
                    "device_id": device_id,
                    "kind": "report",
                    "code": "MISSING_LOGICAL_TIME",
                }
            )
            continue
        seq = _as_int(entry.get("seq", entry.get("sequence")), index)
        assert seq is not None
        heartbeat_raw = entry.get("heartbeat", True)
        if isinstance(heartbeat_raw, str):
            heartbeat = heartbeat_raw.strip().lower() not in {
                "false",
                "0",
                "no",
                "off",
            }
        else:
            heartbeat = bool(heartbeat_raw)
        reported_lock = _normalize_lock_value(
            entry.get(
                "reported_lock",
                entry.get("lock_state", entry.get("locked", "unknown")),
            )
        )
        received_text = entry.get(
            "received_timecode", entry.get("timecode", entry.get("rx_timecode"))
        )
        received_format_raw = entry.get(
            "received_format", entry.get("timecode_format")
        )
        received, received_format, received_error = _parse_optional_timecode(
            received_text,
            device.rate,
            received_format_raw,
            "received_timecode",
            entry.get(
                "received_encoding",
                entry.get("timecode_encoding", entry.get("encoding")),
            ),
        )
        internal_text = entry.get(
            "internal_timecode", entry.get("internal_tc", entry.get("clock_timecode"))
        )
        internal_format_raw = entry.get(
            "internal_format", entry.get("clock_format")
        )
        internal, internal_format, internal_error = _parse_optional_timecode(
            internal_text,
            device.internal_rate,
            internal_format_raw,
            "internal_timecode",
            entry.get("internal_encoding"),
        )
        errors = [error for error in (received_error, internal_error) if error]
        parse_error = "; ".join(errors) if errors else None
        if parse_error:
            issues.append(
                {
                    "index": index,
                    "device_id": device_id,
                    "kind": "report",
                    "code": "TIMECODE_PARSE_ERROR",
                    "message": parse_error,
                    "logical_time_ms": logical_ms,
                }
            )
        report = Report(
            seq=seq,
            device_id=device_id,
            logical_time_ms=logical_ms,
            heartbeat=heartbeat,
            reported_lock=reported_lock,
            received_timecode=received,
            received_timecode_text=(
                str(received_text) if received_text is not None else None
            ),
            received_format=received_format,
            internal_timecode=internal,
            internal_timecode_text=(
                str(internal_text) if internal_text is not None else None
            ),
            internal_format=internal_format,
            source_id=str(entry.get("source_id", entry.get("source", "unknown"))),
            parse_error=parse_error,
            fingerprint=_fingerprint(entry, "r"),
            raw=entry,
        )
        reports.append(report)

    # Deduplicate replays. A conflicting duplicate with the same device/seq is
    # resolved by the canonical fingerprint, never by arrival order.
    for report in reports:
        key: tuple[str, int | str]
        if "seq" in report.raw or "sequence" in report.raw:
            key = (report.device_id, report.seq)
        else:
            key = (report.device_id, report.fingerprint)
        report_conflicts.setdefault(key, []).append((report.fingerprint, report))
    unique_reports: list[Report] = []
    for key, candidates in report_conflicts.items():
        candidates.sort(key=lambda item: item[0])
        unique_reports.append(candidates[0][1])
        if len({fingerprint for fingerprint, _ in candidates}) > 1:
            issues.append(
                {
                    "kind": "report",
                    "code": "CONFLICTING_REPLAY_REPORT",
                    "device_id": key[0],
                    "seq": key[1] if isinstance(key[1], int) else None,
                    "message": "same report key had conflicting payloads; "
                    "canonical fingerprint retained",
                }
            )
    def report_sort_key(report: Report) -> tuple[Any, ...]:
        has_sequence = "seq" in report.raw or "sequence" in report.raw
        return (
            report.logical_time_ms,
            report.device_id,
            (0, report.seq) if has_sequence else (1, report.fingerprint),
        )

    unique_reports.sort(key=report_sort_key)

    raw_triggers = raw.get("triggers", raw.get("trigger_reports", []))
    if not isinstance(raw_triggers, list):
        raise ValueError("telemetry.triggers must be a list")
    trigger_candidates: dict[tuple[str, str], list[TriggerReport]] = {}
    for index, entry in enumerate(raw_triggers):
        if not isinstance(entry, dict):
            issues.append(
                {
                    "index": index,
                    "kind": "trigger",
                    "code": "INVALID_TRIGGER_REPORT",
                    "message": "trigger entry is not an object",
                }
            )
            continue
        device_id = str(entry.get("device_id", entry.get("device", "")))
        event_id = str(entry.get("event_id", entry.get("cue_id", "")))
        device = devices.get(device_id)
        if device is None:
            unknown_devices[device_id] = unknown_devices.get(device_id, 0) + 1
            continue
        if not event_id:
            issues.append(
                {
                    "index": index,
                    "device_id": device_id,
                    "kind": "trigger",
                    "code": "MISSING_EVENT_ID",
                }
            )
            continue
        seq = _as_int(entry.get("seq", entry.get("sequence")), index)
        assert seq is not None
        fired_at = _as_float(
            entry.get("fired_at_ms", entry.get("actual_ms", entry.get("at_ms")))
        )
        fired_tc_text = entry.get(
            "fired_timecode", entry.get("timecode", entry.get("actual_timecode"))
        )
        fired_tc: ParsedTimecode | None = None
        if fired_at is None and fired_tc_text is not None:
            fired_tc, _, error = _parse_optional_timecode(
                fired_tc_text,
                device.internal_rate,
                entry.get("fired_format", entry.get("format")),
                "fired_timecode",
                entry.get("fired_encoding", entry.get("encoding")),
            )
            if error or fired_tc is None:
                issues.append(
                    {
                        "index": index,
                        "device_id": device_id,
                        "kind": "trigger",
                        "code": "INVALID_TRIGGER_TIMECODE",
                        "message": error,
                    }
                )
                continue
            fired_at = seconds_to_ms(
                fired_tc.elapsed_seconds - project.master.start_seconds
            )
        elif fired_tc_text is not None:
            fired_tc, _, _ = _parse_optional_timecode(
                fired_tc_text,
                device.internal_rate,
                entry.get("fired_format", entry.get("format")),
                "fired_timecode",
                entry.get("fired_encoding", entry.get("encoding")),
            )
        if fired_at is None:
            issues.append(
                {
                    "index": index,
                    "device_id": device_id,
                    "event_id": event_id,
                    "kind": "trigger",
                    "code": "MISSING_TRIGGER_TIME",
                }
            )
            continue
        trigger = TriggerReport(
            seq=seq,
            device_id=device_id,
            event_id=event_id,
            fired_at_ms=round(float(fired_at), 6),
            fired_timecode=fired_tc,
            fired_timecode_text=(
                str(fired_tc_text) if fired_tc_text is not None else None
            ),
            source_id=str(entry.get("source_id", entry.get("source", "unknown"))),
            fingerprint=_fingerprint(entry, "t"),
            raw=entry,
        )
        trigger_candidates.setdefault((device_id, event_id), []).append(trigger)

    unique_triggers: list[TriggerReport] = []
    for key, candidates in trigger_candidates.items():
        candidates.sort(
            key=lambda trigger: (
                trigger.fired_at_ms,
                trigger.seq,
                trigger.fingerprint,
            )
        )
        unique_triggers.append(candidates[0])
        if len(candidates) > 1:
            issues.append(
                {
                    "kind": "trigger",
                    "code": "DUPLICATE_TRIGGER_REPLAY",
                    "device_id": key[0],
                    "event_id": key[1],
                    "message": "duplicate trigger report ignored",
                    "duplicate_count": len(candidates) - 1,
                }
            )
    def trigger_sort_key(trigger: TriggerReport) -> tuple[Any, ...]:
        has_sequence = "seq" in trigger.raw or "sequence" in trigger.raw
        return (
            trigger.fired_at_ms,
            trigger.device_id,
            trigger.event_id,
            (0, trigger.seq) if has_sequence else (1, trigger.fingerprint),
        )

    unique_triggers.sort(key=trigger_sort_key)
    for device_id, count in sorted(unknown_devices.items()):
        issues.append(
            {
                "kind": "telemetry",
                "code": "REPORT_FOR_REJECTED_OR_UNKNOWN_DEVICE",
                "device_id": device_id,
                "ignored_count": count,
            }
        )
    return Telemetry(
        reports=unique_reports,
        triggers=unique_triggers,
        issues=issues,
    )
