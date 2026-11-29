"""Project and device-ledger normalization."""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
import copy
import hashlib
import json
from typing import Any, Iterable

from .timecode import (
    ParsedTimecode,
    Rate,
    TimecodeError,
    parse_timecode_value,
    resolve_rate,
    resolve_rate_with_encoding,
    seconds_to_ms,
)


class KernelInputError(ValueError):
    """Fatal project-level input error."""


@dataclass
class Rejection:
    device_id: str
    index: int | None
    reasons: list[dict[str, Any]]
    raw: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "device_index": self.index,
            "reasons": self.reasons,
            "raw": self.raw,
        }


@dataclass
class Device:
    device_id: str
    name: str
    category: str
    vendor: str
    rate: Rate
    internal_rate: Rate
    input_interface: str
    lock_timeout_ms: int
    max_holdover_ms: int | None
    holdover_policy: str
    drift_ppm: float
    compensation_ms: float
    degradation_group: str | None
    priority: float
    field_sources: dict[str, Any]
    differences: list[dict[str, Any]]
    raw: dict[str, Any]

    @property
    def effective_timeout_ms(self) -> int:
        if self.max_holdover_ms is None:
            return self.lock_timeout_ms
        return min(self.lock_timeout_ms, self.max_holdover_ms)

    @property
    def allows_holdover(self) -> bool:
        return self.holdover_policy in {"freewheel", "jam", "holdover"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "device_id": self.device_id,
            "name": self.name,
            "category": self.category,
            "vendor": self.vendor,
            "timecode_format": self.rate.to_dict(),
            "internal_format": self.internal_rate.to_dict(),
            "input_interface": self.input_interface,
            "lock_timeout_ms": self.lock_timeout_ms,
            "max_holdover_ms": self.max_holdover_ms,
            "effective_timeout_ms": self.effective_timeout_ms,
            "holdover_policy": self.holdover_policy,
            "drift_ppm": self.drift_ppm,
            "compensation_ms": self.compensation_ms,
            "degradation_group": self.degradation_group,
            "priority": self.priority,
            "field_sources": self.field_sources,
            "differences": self.differences,
        }


@dataclass
class MasterFrame:
    seq: int
    logical_time_ms: int
    timecode: ParsedTimecode
    source_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "logical_time_ms": self.logical_time_ms,
            "timecode": self.timecode.text,
            "source_id": self.source_id,
            "frame_number": self.timecode.frame_number,
        }


@dataclass
class Master:
    generator_id: str
    rate: Rate
    start_timecode: ParsedTimecode
    frame_interval_ms: float
    timeline_start_ms: int
    timeline_end_ms: int
    frames: list[MasterFrame]
    stream_issues: list[dict[str, Any]]

    @property
    def start_seconds(self) -> Fraction:
        return self.start_timecode.elapsed_seconds

    def to_dict(self) -> dict[str, Any]:
        return {
            "generator_id": self.generator_id,
            "format": self.rate.to_dict(),
            "start_timecode": self.start_timecode.text,
            "start_timecode_seconds": round(float(self.start_seconds), 6),
            "frame_interval_ms": self.frame_interval_ms,
            "timeline_start_ms": self.timeline_start_ms,
            "timeline_end_ms": self.timeline_end_ms,
            "frame_count": len(self.frames),
            "stream_issues": self.stream_issues,
        }


@dataclass
class Anomaly:
    anomaly_id: str
    kind: str
    logical_time_ms: int
    duration_ms: int
    jump_frames: int
    source_from: str | None
    source_to: str | None
    last_timecode: str | None
    resume_timecode: str | None
    detected: bool
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "anomaly_id": self.anomaly_id,
            "kind": self.kind,
            "logical_time_ms": self.logical_time_ms,
            "duration_ms": self.duration_ms,
            "jump_frames": self.jump_frames,
            "source_from": self.source_from,
            "source_to": self.source_to,
            "last_timecode": self.last_timecode,
            "resume_timecode": self.resume_timecode,
            "detected": self.detected,
            "evidence": self.evidence,
        }


@dataclass
class Window:
    window_id: str
    name: str
    start_ms: int
    end_ms: int
    depends_on: list[str]
    implicit: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "name": self.name,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "depends_on": self.depends_on,
            "implicit": self.implicit,
        }


@dataclass
class TriggerEvent:
    event_id: str
    name: str
    window_id: str
    timecode: ParsedTimecode
    expected_base_ms: float
    tolerance_ms: float
    devices: list[str]
    compensation_ms: dict[str, float]
    order: int

    def expected_ms_for(self, device: Device) -> float:
        extra = self.compensation_ms.get(device.device_id, 0.0)
        return round(
            self.expected_base_ms + device.compensation_ms + extra,
            6,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "name": self.name,
            "window_id": self.window_id,
            "at_timecode": self.timecode.text,
            "expected_base_ms": round(self.expected_base_ms, 3),
            "tolerance_ms": self.tolerance_ms,
            "devices": self.devices,
            "compensation_ms": self.compensation_ms,
            "order": self.order,
        }


@dataclass
class DegradationGroup:
    group_id: str
    strategy: str
    devices: list[str]
    switch_on: list[str]
    switch_delay_ms: int
    continuation: str
    holdover_ms: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "strategy": self.strategy,
            "devices": self.devices,
            "switch_on": self.switch_on,
            "switch_delay_ms": self.switch_delay_ms,
            "continuation": self.continuation,
            "holdover_ms": self.holdover_ms,
        }


@dataclass
class Project:
    raw: dict[str, Any]
    project_id: str
    seed: int | None
    master: Master
    devices: list[Device]
    rejected_devices: list[Rejection]
    device_issues: list[dict[str, Any]]
    windows: dict[str, Window]
    events: list[TriggerEvent]
    event_issues: list[dict[str, Any]]
    anomalies: list[Anomaly]
    groups: dict[str, DegradationGroup]
    project_issues: list[dict[str, Any]]

    @property
    def device_by_id(self) -> dict[str, Device]:
        return {device.device_id: device for device in self.devices}

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "seed": self.seed,
            "master": self.master.to_dict(),
            "normalized_devices": [device.to_dict() for device in self.devices],
            "rejected_devices": [
                rejection.to_dict() for rejection in self.rejected_devices
            ],
            "device_issues": self.device_issues,
            "windows": [window.to_dict() for window in self.windows.values()],
            "events": [event.to_dict() for event in self.events],
            "event_issues": self.event_issues,
            "anomalies": [anomaly.to_dict() for anomaly in self.anomalies],
            "degradation_groups": [
                group.to_dict() for group in self.groups.values()
            ],
            "project_issues": self.project_issues,
        }


_INTERFACE_ALIASES = {
    "ltc": "ltc",
    "linear timecode": "ltc",
    "smpte ltc": "ltc",
    "timecode in": "ltc",
    "mtc": "mtc",
    "midi timecode": "mtc",
    "midi": "mtc",
    "artnet": "artnet",
    "art-net": "artnet",
    "osc": "osc",
    "sdi": "sdi",
    "hd-sdi": "sdi",
    "video sdi": "sdi",
    "aes": "aes",
    "aes67": "aes67",
    "dante": "dante",
    "gpio": "gpio",
    "synthetic": "synthetic",
}

_HOLDOVER_ALIASES = {
    "freewheel": "freewheel",
    "flywheel": "freewheel",
    "holdover": "freewheel",
    "jam": "jam",
    "jam_sync": "jam",
    "none": "none",
    "no": "none",
    "stop": "none",
    "stop_on_loss": "none",
}

_CATEGORY_ALIASES = {
    "lighting": "lighting",
    "light": "lighting",
    "lx": "lighting",
    "音频": "audio",
    "音响": "audio",
    "audio": "audio",
    "sound": "audio",
    "video": "video",
    "visual": "video",
    "机械": "mechanical",
    "舞台机械": "mechanical",
    "mechanical": "mechanical",
    "stage machinery": "mechanical",
    "rigging": "mechanical",
}


def _source(path: str, raw: Any, normalized: Any, notes: list[str] | None = None) -> dict[str, Any]:
    return {
        "source": path,
        "raw": raw,
        "normalized": normalized,
        "notes": notes or [],
    }


def _difference(
    field_name: str,
    kind: str,
    raw: Any,
    normalized: Any,
    message: str,
) -> dict[str, Any]:
    return {
        "field": field_name,
        "kind": kind,
        "raw": raw,
        "normalized": normalized,
        "message": message,
    }


def _as_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_ms(value: Any) -> int | None:
    number = _as_number(value)
    if number is None:
        return None
    return int(round(number))


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def project_fingerprint(project: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(project).encode("utf-8")).hexdigest()


def _normalize_device(
    raw: dict[str, Any], index: int
) -> tuple[Device | None, Rejection | None, list[dict[str, Any]]]:
    reasons: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    sources: dict[str, Any] = {}
    device_id = str(raw.get("device_id") or raw.get("id") or f"device[{index}]")

    def reject(field_name: str, code: str, message: str, value: Any) -> None:
        reasons.append(
            {
                "field": field_name,
                "code": code,
                "message": message,
                "raw": value,
            }
        )

    raw_format = raw.get("timecode_format", raw.get("format"))
    rate: Rate | None = None
    if raw_format is None or (isinstance(raw_format, str) and not raw_format.strip()):
        reject(
            "timecode_format",
            "MISSING_TIMECODE_FORMAT",
            "device has no timecode format marker",
            raw_format,
        )
    else:
        try:
            encoding_raw = raw.get(
                "timecode_encoding",
                raw.get(
                    "encoding",
                    (
                        "drop_frame"
                        if raw.get("drop_frame") is True
                        else (
                            "non_drop_frame"
                            if raw.get("drop_frame") is False
                            else None
                        )
                    ),
                ),
            )
            rate, notes = resolve_rate_with_encoding(raw_format, encoding_raw)
            sources["timecode_format"] = _source(
                f"devices[{index}].timecode_format", raw_format, rate.marker, notes
            )
            if notes:
                differences.append(
                    _difference(
                        "timecode_format",
                        "normalized_alias",
                        raw_format,
                        rate.marker,
                        "; ".join(notes),
                    )
                )
        except TimecodeError as exc:
            reject(
                "timecode_format",
                "UNSUPPORTED_TIMECODE_FORMAT",
                str(exc),
                raw_format,
            )

    interface_raw = raw.get("input_interface", raw.get("interface"))
    interface_key = (
        str(interface_raw).strip().lower() if interface_raw is not None else ""
    )
    interface = _INTERFACE_ALIASES.get(interface_key)
    if interface is None:
        reject(
            "input_interface",
            "UNSUPPORTED_INPUT_INTERFACE",
            f"unsupported input interface: {interface_raw!r}",
            interface_raw,
        )
    else:
        sources["input_interface"] = _source(
            f"devices[{index}].input_interface",
            interface_raw,
            interface,
            [] if interface_key == interface else [f"{interface_raw!r} normalized"],
        )
        if interface_key != interface:
            differences.append(
                _difference(
                    "input_interface",
                    "normalized_alias",
                    interface_raw,
                    interface,
                    "input interface alias normalized",
                )
            )

    timeout_raw = raw.get("lock_timeout_ms")
    timeout = _int_ms(timeout_raw)
    if timeout is None or timeout < 0:
        reject(
            "lock_timeout_ms",
            "MISSING_OR_INVALID_LOCK_TIMEOUT",
            "lock_timeout_ms is required and must be a non-negative number",
            timeout_raw,
        )
    else:
        sources["lock_timeout_ms"] = _source(
            f"devices[{index}].lock_timeout_ms", timeout_raw, timeout
        )
        if not isinstance(timeout_raw, int):
            differences.append(
                _difference(
                    "lock_timeout_ms",
                    "numeric_coercion",
                    timeout_raw,
                    timeout,
                    "timeout coerced to integer milliseconds",
                )
            )

    holdover_present = "holdover" in raw or "holdover_policy" in raw
    holdover_raw = raw.get("holdover", raw.get("holdover_policy", "none"))
    max_holdover: int | None = None
    drift_ppm = 0.0
    internal_rate: Rate | None = None
    if isinstance(holdover_raw, dict):
        policy_raw = holdover_raw.get("policy", holdover_raw.get("mode", "none"))
        max_holdover = _int_ms(
            holdover_raw.get("max_holdover_ms", holdover_raw.get("max_ms"))
        )
        drift_ppm = _as_number(holdover_raw.get("drift_ppm", 0.0)) or 0.0
        internal_raw = holdover_raw.get("internal_format")
        if internal_raw is not None:
            try:
                internal_rate, notes = resolve_rate_with_encoding(
                    internal_raw,
                    holdover_raw.get("internal_encoding"),
                )
                if notes:
                    differences.append(
                        _difference(
                            "holdover.internal_format",
                            "normalized_alias",
                            internal_raw,
                            internal_rate.marker,
                            "; ".join(notes),
                        )
                    )
            except TimecodeError as exc:
                reject(
                    "holdover.internal_format",
                    "UNSUPPORTED_INTERNAL_FORMAT",
                    str(exc),
                    internal_raw,
                )
    else:
        policy_raw = holdover_raw
    policy_key = str(policy_raw or "none").strip().lower()
    policy = _HOLDOVER_ALIASES.get(policy_key, policy_key)
    if policy not in {"freewheel", "jam", "none"}:
        differences.append(
            _difference(
                "holdover.policy",
                "unknown_policy_defaulted",
                policy_raw,
                "none",
                "unknown holdover policy treated as no holdover",
            )
        )
        policy = "none"
    elif not holdover_present:
        differences.append(
            _difference(
                "holdover.policy",
                "default_applied",
                None,
                "none",
                "holdover policy omitted; no holdover assumed",
            )
        )
    if internal_rate is None and rate is not None:
        internal_rate = rate
    sources["holdover"] = _source(
        f"devices[{index}].holdover",
        holdover_raw,
        {
            "policy": policy,
            "internal_format": internal_rate.marker if internal_rate else None,
            "max_holdover_ms": max_holdover,
            "drift_ppm": drift_ppm,
        },
    )

    compensation = _as_number(
        raw.get("compensation_ms", raw.get("timecode_compensation_ms", 0.0))
    )
    if compensation is None:
        compensation = 0.0
        differences.append(
            _difference(
                "compensation_ms",
                "default_applied",
                raw.get("compensation_ms"),
                0.0,
                "invalid compensation replaced with zero",
            )
        )
    sources["compensation_ms"] = _source(
        f"devices[{index}].compensation_ms",
        raw.get("compensation_ms", raw.get("timecode_compensation_ms")),
        compensation,
    )

    category_raw = raw.get("category", raw.get("type", "unknown"))
    category_key = str(category_raw).strip().lower()
    category = _CATEGORY_ALIASES.get(category_key, category_key or "unknown")
    sources["category"] = _source(
        f"devices[{index}].category", category_raw, category
    )

    degradation_raw = raw.get("degradation", {})
    if not isinstance(degradation_raw, dict):
        degradation_raw = {}
    group = degradation_raw.get(
        "group", raw.get("degradation_group", raw.get("group"))
    )
    priority = _as_number(degradation_raw.get("priority", raw.get("priority")))
    if priority is None:
        priority = float(index)
        differences.append(
            _difference(
                "degradation.priority",
                "default_applied",
                raw.get("priority"),
                priority,
                "missing priority derived from ledger order",
            )
        )
    if group is not None:
        group = str(group)

    if reasons:
        return (
            None,
            Rejection(device_id, index, reasons, raw),
            differences,
        )
    assert rate is not None and internal_rate is not None and timeout is not None
    device = Device(
        device_id=device_id,
        name=str(raw.get("name") or device_id),
        category=category,
        vendor=str(raw.get("vendor") or "unknown"),
        rate=rate,
        internal_rate=internal_rate,
        input_interface=interface or "unknown",
        lock_timeout_ms=timeout,
        max_holdover_ms=max_holdover,
        holdover_policy=policy,
        drift_ppm=drift_ppm,
        compensation_ms=round(compensation, 6),
        degradation_group=group,
        priority=priority,
        field_sources=sources,
        differences=differences,
        raw=raw,
    )
    return device, None, []


def _normalize_master_frames(
    raw: dict[str, Any], master_rate: Rate, start_seconds: Fraction
) -> tuple[list[MasterFrame], list[dict[str, Any]]]:
    del start_seconds  # Kept in signature for future segment-relative formats.
    stream = raw.get("stream", raw.get("frames", []))
    issues: list[dict[str, Any]] = []
    if not isinstance(stream, list):
        raise KernelInputError("master.stream must be a list")
    frames: list[MasterFrame] = []
    for index, entry in enumerate(stream):
        if not isinstance(entry, dict):
            issues.append(
                {
                    "index": index,
                    "code": "INVALID_MASTER_FRAME",
                    "message": "master stream entry is not an object",
                }
            )
            continue
        logical = _int_ms(
            entry.get("logical_time_ms", entry.get("at_ms", entry.get("logical_ms")))
        )
        if logical is None:
            issues.append(
                {
                    "index": index,
                    "code": "MISSING_LOGICAL_TIME",
                    "message": "master frame has no logical_time_ms",
                }
            )
            continue
        raw_timecode = entry.get("timecode", entry.get("value"))
        rate = master_rate
        if entry.get("format") is not None:
            try:
                rate, _ = resolve_rate_with_encoding(
                    entry.get("format"),
                    entry.get("timecode_encoding", entry.get("encoding")),
                )
            except TimecodeError as exc:
                issues.append(
                    {
                        "index": index,
                        "code": "INVALID_MASTER_FORMAT",
                        "message": str(exc),
                        "raw": entry.get("format"),
                    }
                )
                continue
        try:
            parsed = parse_timecode_value(
                raw_timecode,
                rate,
                encoding="drop_frame" if rate.drop_frame else None,
            )
        except TimecodeError as exc:
            issues.append(
                {
                    "index": index,
                    "code": "INVALID_MASTER_TIMECODE",
                    "message": str(exc),
                    "raw": raw_timecode,
                }
            )
            continue
        source_id = str(entry.get("source_id", entry.get("source", "master")))
        seq_value = entry.get("seq", index)
        try:
            seq = int(seq_value)
        except (TypeError, ValueError):
            seq = index
        frames.append(
            MasterFrame(
                seq=seq,
                logical_time_ms=logical,
                timecode=parsed,
                source_id=source_id,
            )
        )
    # Canonical ordering and deduplication make shuffled replays equivalent.
    frames.sort(
        key=lambda frame: (
            frame.logical_time_ms,
            frame.seq,
            frame.timecode.text,
            frame.source_id,
        )
    )
    unique: list[MasterFrame] = []
    seen: set[tuple[int, int, str, str]] = set()
    for frame in frames:
        key = (
            frame.logical_time_ms,
            frame.seq,
            frame.timecode.text,
            frame.source_id,
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(frame)
    return unique, issues


def _detect_anomalies(
    frames: list[MasterFrame], frame_interval_ms: float
) -> list[Anomaly]:
    anomalies: list[Anomaly] = []
    if len(frames) < 2:
        return anomalies
    nominal_interval = max(float(frame_interval_ms), 0.001)
    for previous, current in zip(frames, frames[1:]):
        dt_ms = current.logical_time_ms - previous.logical_time_ms
        if dt_ms > nominal_interval * 1.75 + 0.001:
            anomalies.append(
                Anomaly(
                    anomaly_id=(
                        f"auto-loss-{previous.logical_time_ms}-"
                        f"{current.logical_time_ms}"
                    ),
                    kind="loss",
                    logical_time_ms=previous.logical_time_ms,
                    duration_ms=max(0, dt_ms - int(round(nominal_interval))),
                    jump_frames=0,
                    source_from=previous.source_id,
                    source_to=previous.source_id,
                    last_timecode=previous.timecode.text,
                    resume_timecode=current.timecode.text,
                    detected=True,
                    evidence=[
                        f"master gap {dt_ms}ms exceeds nominal interval "
                        f"{nominal_interval:.3f}ms"
                    ],
                )
            )
        previous_elapsed = previous.timecode.elapsed_seconds
        current_elapsed = current.timecode.elapsed_seconds
        expected_delta = Fraction(dt_ms, 1000)
        actual_delta = current_elapsed - previous_elapsed
        jump_threshold = previous.timecode.rate.frame_duration_ms * 2 / 1000
        if abs(actual_delta - expected_delta) > jump_threshold:
            jump_frames = int(
                round((actual_delta - expected_delta) * current.timecode.rate.actual_fps)
            )
            anomalies.append(
                Anomaly(
                    anomaly_id=f"auto-jump-{current.logical_time_ms}-{jump_frames}",
                    kind="jump",
                    logical_time_ms=current.logical_time_ms,
                    duration_ms=0,
                    jump_frames=jump_frames,
                    source_from=previous.source_id,
                    source_to=current.source_id,
                    last_timecode=previous.timecode.text,
                    resume_timecode=current.timecode.text,
                    detected=True,
                    evidence=[
                        "master timecode delta differs from logical-time delta",
                        f"logical_delta_ms={dt_ms}",
                        f"timecode_delta_ms="
                        f"{seconds_to_ms(actual_delta, 3)}",
                    ],
                )
            )
        if current.source_id != previous.source_id:
            anomalies.append(
                Anomaly(
                    anomaly_id=(
                        f"auto-switch-{current.logical_time_ms}-"
                        f"{previous.source_id}-{current.source_id}"
                    ),
                    kind="source_switch",
                    logical_time_ms=current.logical_time_ms,
                    duration_ms=0,
                    jump_frames=0,
                    source_from=previous.source_id,
                    source_to=current.source_id,
                    last_timecode=previous.timecode.text,
                    resume_timecode=current.timecode.text,
                    detected=True,
                    evidence=[
                        f"source changed from {previous.source_id} "
                        f"to {current.source_id}"
                    ],
                )
            )
    return anomalies


def _normalize_explicit_anomalies(raw: dict[str, Any]) -> list[Anomaly]:
    entries = raw.get("anomalies", [])
    if not isinstance(entries, list):
        return []
    anomalies: list[Anomaly] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind", entry.get("type", ""))).lower()
        kind = {
            "timecode_loss": "loss",
            "loss_of_timecode": "loss",
            "timecode_jump": "jump",
            "source_change": "source_switch",
            "switch": "source_switch",
        }.get(kind, kind)
        if kind not in {"loss", "jump", "source_switch"}:
            continue
        logical = _int_ms(
            entry.get("logical_time_ms", entry.get("at_ms", entry.get("time_ms")))
        )
        if logical is None:
            continue
        anomaly_id = str(
            entry.get("anomaly_id", entry.get("id", f"explicit-{kind}-{logical}"))
        )
        anomalies.append(
            Anomaly(
                anomaly_id=anomaly_id,
                kind=kind,
                logical_time_ms=logical,
                duration_ms=max(0, _int_ms(entry.get("duration_ms")) or 0),
                jump_frames=int(entry.get("jump_frames", 0) or 0),
                source_from=entry.get("source_from", entry.get("from_source")),
                source_to=entry.get("source_to", entry.get("to_source")),
                last_timecode=entry.get("last_timecode"),
                resume_timecode=entry.get("resume_timecode"),
                detected=False,
                evidence=["explicit project anomaly"],
            )
        )
    return anomalies


def _merge_anomalies(
    explicit: Iterable[Anomaly], detected: Iterable[Anomaly]
) -> list[Anomaly]:
    merged: dict[tuple[str, int], Anomaly] = {}
    for anomaly in explicit:
        merged[(anomaly.kind, anomaly.logical_time_ms)] = anomaly
    for anomaly in detected:
        key = (anomaly.kind, anomaly.logical_time_ms)
        if key in merged:
            explicit_anomaly = merged[key]
            if not explicit_anomaly.last_timecode:
                explicit_anomaly.last_timecode = anomaly.last_timecode
            if not explicit_anomaly.resume_timecode:
                explicit_anomaly.resume_timecode = anomaly.resume_timecode
            if explicit_anomaly.duration_ms == 0:
                explicit_anomaly.duration_ms = anomaly.duration_ms
            if explicit_anomaly.jump_frames == 0:
                explicit_anomaly.jump_frames = anomaly.jump_frames
            explicit_anomaly.evidence.extend(anomaly.evidence)
            continue
        merged[key] = anomaly
    return sorted(
        merged.values(),
        key=lambda anomaly: (
            anomaly.logical_time_ms,
            {"loss": 0, "jump": 1, "source_switch": 2}[anomaly.kind],
            anomaly.anomaly_id,
        ),
    )


def _normalize_windows(raw: dict[str, Any]) -> dict[str, Window]:
    entries = raw.get("windows", [])
    windows: dict[str, Window] = {}
    if not isinstance(entries, list):
        return windows
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        window_id = str(entry.get("window_id", entry.get("id", f"W{index + 1}")))
        start = _int_ms(entry.get("start_ms", entry.get("start_time_ms", 0))) or 0
        end = _int_ms(entry.get("end_ms", entry.get("end_time_ms", start))) or start
        if end < start:
            end = start
        depends = entry.get("depends_on", [])
        if not isinstance(depends, list):
            depends = [depends] if depends else []
        windows[window_id] = Window(
            window_id=window_id,
            name=str(entry.get("name", window_id)),
            start_ms=start,
            end_ms=end,
            depends_on=[str(value) for value in depends],
        )
    return windows


def _normalize_events(
    raw: dict[str, Any], master: Master, accepted_ids: list[str]
) -> tuple[list[TriggerEvent], list[dict[str, Any]], list[dict[str, Any]]]:
    entries = raw.get("events", raw.get("program", []))
    issues: list[dict[str, Any]] = []
    default_values: list[dict[str, Any]] = []
    if not isinstance(entries, list):
        raise KernelInputError("events must be a list")
    parsed_entries: list[tuple[int, dict[str, Any], TriggerEvent | None]] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            issues.append(
                {
                    "event_index": index,
                    "code": "INVALID_EVENT",
                    "message": "event entry is not an object",
                }
            )
            continue
        event_id = str(entry.get("event_id", entry.get("id", f"E{index + 1}")))
        explicit_expected_ms: float | None = None
        raw_timecode = entry.get(
            "at_timecode", entry.get("timecode", entry.get("master_timecode"))
        )
        if raw_timecode is None:
            expected_ms = _as_number(
                entry.get("expected_ms", entry.get("at_ms", entry.get("logical_time_ms")))
            )
            if expected_ms is None:
                issues.append(
                    {
                        "event_id": event_id,
                        "event_index": index,
                        "code": "MISSING_EVENT_TIMECODE",
                        "message": "event has neither at_timecode nor expected_ms",
                    }
                )
                continue
            explicit_expected_ms = expected_ms
            try:
                from .timecode import timecode_from_seconds

                parsed = timecode_from_seconds(
                    Fraction(str(expected_ms)) / 1000 + master.start_seconds,
                    master.rate,
                )
            except TimecodeError as exc:
                issues.append(
                    {
                        "event_id": event_id,
                        "event_index": index,
                        "code": "INVALID_EVENT_MS",
                        "message": str(exc),
                    }
                )
                continue
        else:
            try:
                parsed = parse_timecode_value(
                    raw_timecode,
                    master.rate,
                    encoding="drop_frame" if master.rate.drop_frame else None,
                )
            except TimecodeError as exc:
                issues.append(
                    {
                        "event_id": event_id,
                        "event_index": index,
                        "code": "INVALID_EVENT_TIMECODE",
                        "message": str(exc),
                        "raw": raw_timecode,
                    }
                )
                continue

        tolerance = _as_number(entry.get("tolerance_ms", entry.get("tolerance")))
        if tolerance is None:
            tolerance = 25.0
            default_values.append(
                _difference(
                    f"events[{index}].tolerance_ms",
                    "default_applied",
                    entry.get("tolerance_ms"),
                    tolerance,
                    "missing event tolerance defaulted to 25ms",
                )
            )
        if tolerance < 0:
            issues.append(
                {
                    "event_id": event_id,
                    "event_index": index,
                    "code": "NEGATIVE_EVENT_TOLERANCE",
                    "message": "tolerance_ms must be non-negative",
                }
            )
            continue
        window_id_raw = entry.get("window_id", entry.get("window"))
        window_id = str(window_id_raw) if window_id_raw is not None else ""
        if not window_id:
            window_id = f"implicit:{event_id}"
            default_values.append(
                _difference(
                    f"events[{index}].window_id",
                    "default_applied",
                    None,
                    window_id,
                    "missing window assigned an implicit window",
                )
            )

        compensation_raw = entry.get(
            "device_compensation_ms", entry.get("compensation_ms", {})
        )
        compensation: dict[str, float] = {}
        if isinstance(compensation_raw, dict):
            for device_id, value in compensation_raw.items():
                number = _as_number(value)
                if number is not None:
                    compensation[str(device_id)] = round(number, 6)
        elif isinstance(compensation_raw, (int, float)) and not isinstance(
            compensation_raw, bool
        ):
            # A scalar compensation applies uniformly to all selected devices.
            compensation = {
                device_id: round(float(compensation_raw), 6)
                for device_id in accepted_ids
            }

        devices_raw = entry.get("devices")
        if isinstance(devices_raw, list):
            selected = [str(device_id) for device_id in devices_raw]
        else:
            selected = list(accepted_ids)
        selected = [device_id for device_id in selected if device_id in accepted_ids]
        if not selected:
            issues.append(
                {
                    "event_id": event_id,
                    "event_index": index,
                    "code": "EVENT_HAS_NO_ACCEPTED_DEVICES",
                    "message": "event references no accepted devices",
                }
            )
            continue

        expected_base = (
            round(explicit_expected_ms, 6)
            if explicit_expected_ms is not None
            else round(
                seconds_to_ms(parsed.elapsed_seconds - master.start_seconds),
                6,
            )
        )
        event = TriggerEvent(
            event_id=event_id,
            name=str(entry.get("name", event_id)),
            window_id=window_id,
            timecode=parsed,
            expected_base_ms=expected_base,
            tolerance_ms=round(tolerance, 6),
            devices=selected,
            compensation_ms=compensation,
            order=0,
        )
        parsed_entries.append((index, entry, event))

    parsed_entries.sort(
        key=lambda item: (
            item[2].expected_base_ms if item[2] else float("inf"),
            str(item[1].get("event_id", item[1].get("id", item[0]))),
            item[0],
        )
    )
    events: list[TriggerEvent] = []
    for order, (_, _, event) in enumerate(parsed_entries):
        if event is None:
            continue
        event.order = order
        events.append(event)
    return events, issues, default_values


def _normalize_groups(
    raw: dict[str, Any], devices: list[Device]
) -> dict[str, DegradationGroup]:
    entries = raw.get("degradation_groups", [])
    groups: dict[str, DegradationGroup] = {}
    if isinstance(entries, list):
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            group_id = str(
                entry.get("group_id", entry.get("id", f"group-{index + 1}"))
            )
            group_devices_raw = entry.get("devices", [])
            if not isinstance(group_devices_raw, list):
                group_devices_raw = []
            group_devices = [str(value) for value in group_devices_raw]
            switch_on = entry.get(
                "switch_on",
                entry.get("triggers", ["loss", "jump", "source_switch"]),
            )
            if not isinstance(switch_on, list):
                switch_on = ["loss", "jump", "source_switch"]
            groups[group_id] = DegradationGroup(
                group_id=group_id,
                strategy=str(entry.get("strategy", "priority_failover")),
                devices=group_devices,
                switch_on=[str(value) for value in switch_on],
                switch_delay_ms=max(
                    0, _int_ms(entry.get("switch_delay_ms", 0)) or 0
                ),
                continuation=str(
                    entry.get("continuation", "last_valid_plus_elapsed")
                ),
                holdover_ms=_int_ms(entry.get("holdover_ms")),
            )

    # Derive groups from device metadata when no explicit group table exists.
    grouped: dict[str, list[Device]] = {}
    for device in devices:
        if device.degradation_group:
            grouped.setdefault(device.degradation_group, []).append(device)
    for group_id, members in grouped.items():
        if group_id in groups:
            continue
        groups[group_id] = DegradationGroup(
            group_id=group_id,
            strategy="priority_failover",
            devices=[
                device.device_id
                for device in sorted(members, key=lambda item: (item.priority, item.device_id))
            ],
            switch_on=["loss", "jump", "source_switch"],
            switch_delay_ms=0,
            continuation="last_valid_plus_elapsed",
            holdover_ms=None,
        )
    # Remove rejected/unknown members while preserving priority order.
    accepted = {device.device_id for device in devices}
    for group in groups.values():
        group.devices = [device_id for device_id in group.devices if device_id in accepted]
        if not group.devices:
            members = sorted(
                (device for device in devices if device.degradation_group == group.group_id),
                key=lambda item: (item.priority, item.device_id),
            )
            group.devices = [device.device_id for device in members]
    return groups


def normalize_project(raw: dict[str, Any]) -> Project:
    if not isinstance(raw, dict):
        raise KernelInputError("project JSON must be an object")
    copied = copy.deepcopy(raw)
    master_raw = copied.get("master", copied.get("timecode_generator"))
    if not isinstance(master_raw, dict):
        raise KernelInputError("project has no master generator object")
    try:
        master_rate, _ = resolve_rate_with_encoding(
            master_raw.get("format", master_raw.get("timecode_format")),
            master_raw.get(
                "timecode_encoding",
                master_raw.get(
                    "encoding",
                    (
                        "drop_frame"
                        if master_raw.get("drop_frame") is True
                        else (
                            "non_drop_frame"
                            if master_raw.get("drop_frame") is False
                            else None
                        )
                    ),
                ),
            ),
        )
    except TimecodeError as exc:
        raise KernelInputError(f"invalid master format: {exc}") from exc
    start_raw = master_raw.get("start_timecode", "00:00:00:00")
    try:
        start_timecode = parse_timecode_value(start_raw, master_rate)
    except TimecodeError as exc:
        raise KernelInputError(f"invalid master start timecode: {exc}") from exc

    frames, stream_issues = _normalize_master_frames(
        master_raw, master_rate, start_timecode.elapsed_seconds
    )
    if not frames:
        raise KernelInputError("master stream has no valid frames")
    frame_interval_raw = _as_number(master_raw.get("frame_interval_ms"))
    if frame_interval_raw is None:
        deltas = [
            current.logical_time_ms - previous.logical_time_ms
            for previous, current in zip(frames, frames[1:])
            if current.logical_time_ms > previous.logical_time_ms
        ]
        frame_interval_raw = (
            float(sorted(deltas)[len(deltas) // 2]) if deltas else 40.0
        )
    timeline_start = _int_ms(master_raw.get("timeline_start_ms")) or frames[0].logical_time_ms
    timeline_end = (
        _int_ms(master_raw.get("timeline_end_ms"))
        or frames[-1].logical_time_ms
    )
    master = Master(
        generator_id=str(
            master_raw.get("generator_id", master_raw.get("id", "master"))
        ),
        rate=master_rate,
        start_timecode=start_timecode,
        frame_interval_ms=round(float(frame_interval_raw), 6),
        timeline_start_ms=timeline_start,
        timeline_end_ms=timeline_end,
        frames=frames,
        stream_issues=stream_issues,
    )

    raw_devices = copied.get("devices", [])
    if not isinstance(raw_devices, list):
        raise KernelInputError("devices must be a list")
    devices: list[Device] = []
    rejected: list[Rejection] = []
    device_issues: list[dict[str, Any]] = []
    for index, entry in enumerate(raw_devices):
        if not isinstance(entry, dict):
            rejected.append(
                Rejection(
                    device_id=f"device[{index}]",
                    index=index,
                    reasons=[
                        {
                            "field": None,
                            "code": "INVALID_DEVICE_ENTRY",
                            "message": "device entry is not an object",
                        }
                    ],
                    raw={"value": entry},
                )
            )
            continue
        try:
            device, rejection, local_differences = _normalize_device(entry, index)
        except Exception as exc:  # Defensive isolation: one ledger row cannot stop all.
            device = None
            rejection = Rejection(
                device_id=str(entry.get("device_id", f"device[{index}]")),
                index=index,
                reasons=[
                    {
                        "field": None,
                        "code": "DEVICE_NORMALIZATION_ERROR",
                        "message": f"{type(exc).__name__}: {exc}",
                    }
                ],
                raw=entry,
            )
            local_differences = []
        if rejection is not None:
            rejected.append(rejection)
            device_issues.append(
                {
                    "device_id": rejection.device_id,
                    "device_index": index,
                    "status": "rejected",
                    "differences": local_differences,
                }
            )
            continue
        assert device is not None
        devices.append(device)
        device_issues.append(
            {
                "device_id": device.device_id,
                "device_index": index,
                "status": "accepted",
                "differences": device.differences,
            }
        )
    # Duplicate device IDs are ambiguous. Keep the first deterministic entry and
    # reject subsequent duplicates rather than silently merging state.
    unique_devices: list[Device] = []
    seen_ids: set[str] = set()
    for device in devices:
        if device.device_id in seen_ids:
            rejected.append(
                Rejection(
                    device_id=device.device_id,
                    index=None,
                    reasons=[
                        {
                            "field": "device_id",
                            "code": "DUPLICATE_DEVICE_ID",
                            "message": "duplicate device_id skipped",
                        }
                    ],
                    raw=device.raw,
                )
            )
            continue
        seen_ids.add(device.device_id)
        unique_devices.append(device)
    devices = unique_devices
    accepted_ids = [device.device_id for device in devices]

    windows = _normalize_windows(copied)
    event_defaults: list[dict[str, Any]] = []
    events, event_issues, event_defaults = _normalize_events(
        copied, master, accepted_ids
    )
    for event in events:
        if event.window_id not in windows:
            start = max(0, int(event.expected_base_ms) - 1000)
            end = int(event.expected_base_ms) + 1000
            windows[event.window_id] = Window(
                window_id=event.window_id,
                name=f"implicit window for {event.event_id}",
                start_ms=start,
                end_ms=end,
                depends_on=[],
                implicit=True,
            )

    explicit_anomalies = _normalize_explicit_anomalies(master_raw)
    detected_anomalies = _detect_anomalies(frames, master.frame_interval_ms)
    anomalies = _merge_anomalies(explicit_anomalies, detected_anomalies)
    groups = _normalize_groups(copied, devices)

    project_issues: list[dict[str, Any]] = []
    if not devices:
        project_issues.append(
            {
                "code": "NO_ACCEPTED_DEVICES",
                "message": "all device ledger entries were rejected",
            }
        )
    if not events:
        project_issues.append(
            {
                "code": "NO_VALID_EVENTS",
                "message": "no valid programme events remained after parsing",
            }
        )
    for window in windows.values():
        for dependency in window.depends_on:
            if dependency not in windows:
                project_issues.append(
                    {
                        "code": "UNKNOWN_WINDOW_DEPENDENCY",
                        "window_id": window.window_id,
                        "depends_on": dependency,
                    }
                )

    return Project(
        raw=copied,
        project_id=str(copied.get("project_id", "unnamed-project")),
        seed=int(copied["seed"]) if copied.get("seed") is not None else None,
        master=master,
        devices=devices,
        rejected_devices=rejected,
        device_issues=device_issues,
        windows=windows,
        events=events,
        event_issues=event_issues + event_defaults,
        anomalies=anomalies,
        groups=groups,
        project_issues=project_issues,
    )
