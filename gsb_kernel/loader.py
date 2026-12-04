"""JSON loading, five-tuple/field validation and normalization.

Invalid entries are recorded as :class:`Issue` objects with stable business
error codes and skipped; loading always continues with the remaining entries.
"""

from __future__ import annotations

import ipaddress
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import (
    Issue,
    CODE_JSON_PARSE,
    CODE_STREAM_ID_MISSING,
    CODE_STREAM_FIVETUPLE_INCOMPLETE,
    CODE_STREAM_IP_INVALID,
    CODE_STREAM_PORT_INVALID,
    CODE_STREAM_PRIORITY_INVALID,
    CODE_STREAM_BANDWIDTH_INVALID,
    CODE_STREAM_BURST_INVALID,
    CODE_DUPLICATE_STREAM_ID,
    CODE_MEMBER_ID_MISSING,
    CODE_MEMBER_CAPACITY_INVALID,
    CODE_MEMBER_UTILIZATION_INVALID,
    CODE_MEMBER_HEALTH_INVALID,
    CODE_MEMBER_WEIGHT_INVALID,
    CODE_DUPLICATE_LINK_ID,
    CODE_FAULT_LINK_UNKNOWN,
    CODE_FAULT_TYPE_INVALID,
)
from .models import (
    AppConfig,
    FaultEvent,
    Member,
    Stream,
    HEALTH_ALIASES,
    PRIORITY_ALIASES,
    FAULT_TYPE_ALIASES,
)

STREAM_LIST_KEYS = ("streams", "flows", "tasks", "task_streams", "records")
MEMBER_LIST_KEYS = ("members", "links", "member_links", "aggregation_members", "records")
FAULT_LIST_KEYS = ("events", "faults", "fault_events", "incidents", "records")


@dataclass
class LoadedBundle:
    streams: list[Stream] = field(default_factory=list)
    members: list[Member] = field(default_factory=list)
    events: list[FaultEvent] = field(default_factory=list)
    config: AppConfig = field(default_factory=AppConfig)
    issues: list[Issue] = field(default_factory=list)
    paths: dict[str, str] = field(default_factory=dict)

    @property
    def stream_ids(self) -> set[str]:
        return {s.stream_id for s in self.streams}

    @property
    def link_ids(self) -> set[str]:
        return {m.link_id for m in self.members}


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _extract_list(doc: Any, keys: tuple[str, ...]) -> list[Any]:
    if isinstance(doc, list):
        return doc
    if isinstance(doc, dict):
        for key in keys:
            value = doc.get(key)
            if isinstance(value, list):
                return value
        # Fall back to the first list value.
        for value in doc.values():
            if isinstance(value, list):
                return value
    return []


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def _parse_port(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        port = value
    elif isinstance(value, str) and value.strip().isdigit():
        port = int(value.strip())
    else:
        return None
    if 1 <= port <= 65535:
        return port
    return None


def _parse_priority(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value in (1, 2, 3):
        return value
    if isinstance(value, float) and value.is_integer() and int(value) in (1, 2, 3):
        return int(value)
    if isinstance(value, str):
        return PRIORITY_ALIASES.get(value.strip().lower())
    return None


def _first_present(raw: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return None


def validate_stream(raw: Any, index: int) -> tuple[Stream | None, Issue | None]:
    if not isinstance(raw, dict):
        return None, Issue(
            CODE_STREAM_FIVETUPLE_INCOMPLETE,
            "stream",
            f"#index-{index}",
            "流条目必须是 JSON 对象",
            raw=raw if isinstance(raw, dict) else None,
        )

    stream_id = _first_present(raw, "stream_id", "id", "flow_id", "task_id")
    ref_id = str(stream_id) if stream_id not in (None, "") else f"#index-{index}"
    if stream_id in (None, "") or not isinstance(stream_id, (str, int)):
        return None, Issue(
            CODE_STREAM_ID_MISSING, "stream", ref_id,
            "缺少流标识 stream_id/id", field="stream_id", raw=raw,
        )
    stream_id = str(stream_id)

    src_ip = _first_present(raw, "src_ip", "source_ip", "src_addr", "source_address")
    dst_ip = _first_present(raw, "dst_ip", "dest_ip", "destination_ip", "dst_addr", "dest_addr")
    src_port = _first_present(raw, "src_port", "source_port")
    dst_port = _first_present(raw, "dst_port", "dest_port", "destination_port")
    protocol = _first_present(raw, "protocol", "proto")

    missing: list[str] = []
    if src_ip in (None, ""):
        missing.append("src_ip")
    if dst_ip in (None, ""):
        missing.append("dst_ip")
    if src_port in (None, ""):
        missing.append("src_port")
    if dst_port in (None, ""):
        missing.append("dst_port")
    if protocol in (None, ""):
        missing.append("protocol")
    if missing:
        return None, Issue(
            CODE_STREAM_FIVETUPLE_INCOMPLETE, "stream", stream_id,
            f"五元组字段不完整，缺少: {', '.join(missing)}",
            field=",".join(missing), raw=raw,
        )

    try:
        ipaddress.ip_address(str(src_ip).strip())
        ipaddress.ip_address(str(dst_ip).strip())
    except ValueError:
        return None, Issue(
            CODE_STREAM_IP_INVALID, "stream", stream_id,
            f"IP 地址非法: src={src_ip!r} dst={dst_ip!r}",
            field="src_ip/dst_ip", raw=raw,
        )

    src_port_int = _parse_port(src_port)
    dst_port_int = _parse_port(dst_port)
    if src_port_int is None or dst_port_int is None:
        return None, Issue(
            CODE_STREAM_PORT_INVALID, "stream", stream_id,
            f"端口必须是 1..65535 的整数: src_port={src_port!r} dst_port={dst_port!r}",
            field="src_port/dst_port", raw=raw,
        )

    protocol_str = str(protocol).strip().upper()
    if not protocol_str or not all(ch.isalnum() or ch in "-_" for ch in protocol_str):
        return None, Issue(
            CODE_STREAM_FIVETUPLE_INCOMPLETE, "stream", stream_id,
            f"协议字段非法: {protocol!r}", field="protocol", raw=raw,
        )

    priority = _parse_priority(_first_present(raw, "priority", "prio", "priority_level"))
    if priority is None:
        return None, Issue(
            CODE_STREAM_PRIORITY_INVALID, "stream", stream_id,
            "优先级必须是 1(高)/2(中)/3(低) 或 high/medium/low",
            field="priority", raw=raw,
        )

    bandwidth = _first_present(raw, "bandwidth_mbps", "bandwidth", "rate_mbps", "demand_mbps")
    if not _is_number(bandwidth) or float(bandwidth) <= 0:
        return None, Issue(
            CODE_STREAM_BANDWIDTH_INVALID, "stream", stream_id,
            f"带宽需求必须为正数(Mbps): {bandwidth!r}",
            field="bandwidth_mbps", raw=raw,
        )
    bandwidth_mbps = float(bandwidth)

    burst_raw = raw.get("burst")
    frame_bytes = _first_present(raw, "frame_size_bytes", "frame_bytes", "frame_size")
    burst_frames = _first_present(raw, "burst_frames", "burst_count", "frames_per_burst")
    if isinstance(burst_raw, dict):
        frame_bytes = burst_raw.get("frame_size_bytes", frame_bytes)
        burst_frames = burst_raw.get("burst_frames", burst_frames)

    frame_int = frame_bytes if isinstance(frame_bytes, int) and not isinstance(frame_bytes, bool) else None
    frames_int = burst_frames if isinstance(burst_frames, int) and not isinstance(burst_frames, bool) else None
    if frame_int is None and isinstance(frame_bytes, str) and frame_bytes.strip().isdigit():
        frame_int = int(frame_bytes.strip())
    if frames_int is None and isinstance(burst_frames, str) and burst_frames.strip().isdigit():
        frames_int = int(burst_frames.strip())
    if frame_int is None or not (1 <= frame_int <= 10_000_000):
        return None, Issue(
            CODE_STREAM_BURST_INVALID, "stream", stream_id,
            f"帧长 frame_size_bytes 必须是 1..10000000 的整数: {frame_bytes!r}",
            field="burst.frame_size_bytes", raw=raw,
        )
    if frames_int is None or not (1 <= frames_int <= 1_000_000):
        return None, Issue(
            CODE_STREAM_BURST_INVALID, "stream", stream_id,
            f"突发帧数 burst_frames 必须是 1..1000000 的整数: {burst_frames!r}",
            field="burst.burst_frames", raw=raw,
        )

    stream = Stream(
        stream_id=stream_id,
        src_ip=str(src_ip).strip(),
        src_port=src_port_int,
        dst_ip=str(dst_ip).strip(),
        dst_port=dst_port_int,
        protocol=protocol_str,
        priority=priority,
        bandwidth_mbps=bandwidth_mbps,
        frame_size_bytes=frame_int,
        burst_frames=frames_int,
        raw=raw,
    )
    return stream, None


def validate_member(raw: Any, index: int) -> tuple[Member | None, Issue | None]:
    if not isinstance(raw, dict):
        return None, Issue(
            CODE_MEMBER_ID_MISSING, "member", f"#index-{index}",
            "成员链路条目必须是 JSON 对象", raw=None,
        )

    link_id = _first_present(raw, "link_id", "id", "member_id", "link")
    ref_id = str(link_id) if link_id not in (None, "") else f"#index-{index}"
    if link_id in (None, "") or not isinstance(link_id, (str, int)):
        return None, Issue(
            CODE_MEMBER_ID_MISSING, "member", ref_id,
            "缺少链路标识 link_id/id", field="link_id", raw=raw,
        )
    link_id = str(link_id)

    capacity = _first_present(raw, "capacity_mbps", "capacity", "link_capacity_mbps")
    if not _is_number(capacity) or float(capacity) <= 0:
        return None, Issue(
            CODE_MEMBER_CAPACITY_INVALID, "member", link_id,
            f"链路容量必须为正数(Mbps): {capacity!r}",
            field="capacity_mbps", raw=raw,
        )
    capacity_mbps = float(capacity)

    utilization = _first_present(
        raw, "current_utilization", "utilization", "util", "observed_utilization"
    )
    if utilization is None:
        observed = 0.0
    elif _is_number(utilization) and 0.0 <= float(utilization) <= 1.0:
        observed = float(utilization)
    else:
        return None, Issue(
            CODE_MEMBER_UTILIZATION_INVALID, "member", link_id,
            f"当前利用率必须是 0..1 的分数: {utilization!r}",
            field="current_utilization", raw=raw,
        )

    health_raw = _first_present(raw, "health", "health_status", "status", "state")
    health_key = str(health_raw).strip().lower() if health_raw is not None else ""
    health = HEALTH_ALIASES.get(health_key)
    if health is None:
        return None, Issue(
            CODE_MEMBER_HEALTH_INVALID, "member", link_id,
            f"健康状态取值非法: {health_raw!r}，合法值 {sorted(set(HEALTH_ALIASES.values()))}",
            field="health", raw=raw,
        )

    weight_raw = _first_present(raw, "weight", "hash_weight", "member_weight")
    if weight_raw is None:
        weight = 1.0
    elif _is_number(weight_raw) and float(weight_raw) > 0:
        weight = float(weight_raw)
    else:
        return None, Issue(
            CODE_MEMBER_WEIGHT_INVALID, "member", link_id,
            f"成员权重必须为正数: {weight_raw!r}", field="weight", raw=raw,
        )

    member = Member(
        link_id=link_id,
        capacity_mbps=capacity_mbps,
        observed_util=observed,
        health=health,
        weight=weight,
        raw=raw,
    )
    return member, None


def validate_fault_event(
    raw: Any, index: int, known_links: set[str]
) -> tuple[FaultEvent | None, Issue | None]:
    if not isinstance(raw, dict):
        return None, Issue(
            CODE_FAULT_TYPE_INVALID, "fault", f"#index-{index}",
            "故障事件条目必须是 JSON 对象",
        )
    link_id = _first_present(raw, "link_id", "member_id", "link", "target")
    if link_id in (None, ""):
        return None, Issue(
            CODE_MEMBER_ID_MISSING, "fault", f"#index-{index}",
            "故障事件缺少 link_id", field="link_id", raw=raw,
        )
    link_id = str(link_id)
    if known_links and link_id not in known_links:
        return None, Issue(
            CODE_FAULT_LINK_UNKNOWN, "fault", link_id,
            f"故障事件引用了未知链路 {link_id}", field="link_id", raw=raw,
        )

    type_raw = _first_present(raw, "type", "event_type", "action", "kind")
    event_type = FAULT_TYPE_ALIASES.get(str(type_raw).strip().lower() if type_raw else "")
    if event_type is None:
        return None, Issue(
            CODE_FAULT_TYPE_INVALID, "fault", link_id,
            f"故障事件类型非法: {type_raw!r}，应为 fault/recover",
            field="type", raw=raw,
        )

    event_id = _first_present(raw, "event_id", "id", "incident_id")
    if event_id in (None, ""):
        event_id = f"EVT-{index:03d}-{link_id}"
    ts = str(_first_present(raw, "ts", "timestamp", "time", "at") or "")
    reason = str(_first_present(raw, "reason", "message", "detail", "note") or "")
    return FaultEvent(
        event_id=str(event_id),
        link_id=link_id,
        event_type=event_type,
        ts=ts,
        reason=reason,
        raw=raw,
    ), None


def load_config(path: str | Path | None) -> AppConfig:
    if not path:
        return AppConfig()
    config_path = Path(path)
    if not config_path.exists():
        return AppConfig()
    try:
        data = read_json(config_path)
    except (json.JSONDecodeError, OSError) as exc:
        raise ValueError(f"配置文件无法解析 {config_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"配置文件顶层必须是对象: {config_path}")
    return AppConfig(data)


def load_bundle(
    streams_path: str | Path,
    members_path: str | Path,
    faults_path: str | Path | None = None,
    config_path: str | Path | None = None,
) -> LoadedBundle:
    """Load and validate all inputs. Never raises for bad rows."""
    bundle = LoadedBundle(config=load_config(config_path))
    bundle.paths = {
        "streams": str(streams_path),
        "members": str(members_path),
        "faults": str(faults_path) if faults_path else "",
        "config": str(config_path) if config_path else "",
    }

    try:
        stream_doc = read_json(streams_path)
    except (json.JSONDecodeError, OSError) as exc:
        bundle.issues.append(
            Issue(CODE_JSON_PARSE, "file", str(streams_path), f"流清单 JSON 读取/解析失败: {exc}")
        )
        stream_doc = []
    for index, raw in enumerate(_extract_list(stream_doc, STREAM_LIST_KEYS), start=1):
        stream, issue = validate_stream(raw, index)
        if issue is not None:
            bundle.issues.append(issue)
            continue
        assert stream is not None
        if stream.stream_id in bundle.stream_ids:
            bundle.issues.append(Issue(
                CODE_DUPLICATE_STREAM_ID, "stream", stream.stream_id,
                f"流标识重复，跳过后续条目: {stream.stream_id}",
                field="stream_id", raw=raw if isinstance(raw, dict) else None,
            ))
            continue
        bundle.streams.append(stream)

    try:
        member_doc = read_json(members_path)
    except (json.JSONDecodeError, OSError) as exc:
        bundle.issues.append(
            Issue(CODE_JSON_PARSE, "file", str(members_path), f"成员状态 JSON 读取/解析失败: {exc}")
        )
        member_doc = []
    for index, raw in enumerate(_extract_list(member_doc, MEMBER_LIST_KEYS), start=1):
        member, issue = validate_member(raw, index)
        if issue is not None:
            bundle.issues.append(issue)
            continue
        assert member is not None
        if member.link_id in bundle.link_ids:
            bundle.issues.append(Issue(
                CODE_DUPLICATE_LINK_ID, "member", member.link_id,
                f"链路标识重复，跳过后续条目: {member.link_id}",
                field="link_id", raw=raw if isinstance(raw, dict) else None,
            ))
            continue
        bundle.members.append(member)

    if faults_path and Path(faults_path).exists():
        try:
            fault_doc = read_json(faults_path)
            for index, raw in enumerate(_extract_list(fault_doc, FAULT_LIST_KEYS), start=1):
                event, issue = validate_fault_event(raw, index, bundle.link_ids)
                if issue is not None:
                    bundle.issues.append(issue)
                    continue
                assert event is not None
                bundle.events.append(event)
        except (json.JSONDecodeError, OSError) as exc:
            bundle.issues.append(
                Issue(CODE_JSON_PARSE, "file", str(faults_path), f"故障事件 JSON 读取/解析失败: {exc}")
            )

    return bundle
