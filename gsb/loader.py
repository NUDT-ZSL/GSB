from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Iterable

from .errors import BusinessError, make_error


@dataclass
class StationSpec:
    id: str
    relay_limit: int | float
    index: int

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "relay_limit": self.relay_limit}


@dataclass
class LinkSpec:
    id: str
    source: str
    target: str
    capacity: int | float
    delay: int | float
    health_threshold: int | float
    bidirectional: bool
    index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "target": self.target,
            "capacity": self.capacity,
            "delay": self.delay,
            "health_threshold": self.health_threshold,
            "bidirectional": self.bidirectional,
        }


@dataclass
class GroupSpec:
    id: str
    source: str
    destination: str
    length: int | float
    priority: int
    arrival_time: int | float
    station_sequence: list[str] | None
    index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "source": self.source,
            "destination": self.destination,
            "length": self.length,
            "priority": self.priority,
            "arrival_time": self.arrival_time,
            "station_sequence": self.station_sequence,
        }


@dataclass
class EventSpec:
    id: str
    time: int | float
    kind: str
    link_id: str
    health: int | float
    index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "time": self.time,
            "type": self.kind,
            "link_id": self.link_id,
            "health": self.health,
        }


@dataclass
class ProjectSpec:
    project_id: str
    directed: bool
    stations: list[StationSpec]
    links: list[LinkSpec]
    groups: list[GroupSpec]
    events: list[EventSpec]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def stations_by_id(self) -> dict[str, StationSpec]:
        return {item.id: item for item in self.stations}

    @property
    def links_by_id(self) -> dict[str, LinkSpec]:
        return {item.id: item for item in self.links}

    @property
    def groups_by_id(self) -> dict[str, GroupSpec]:
        return {item.id: item for item in self.groups}

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "directed": self.directed,
            "metadata": self.metadata,
            "stations": [item.to_dict() for item in self.stations],
            "links": [item.to_dict() for item in self.links],
            "groups": [item.to_dict() for item in self.groups],
            "events": [item.to_dict() for item in self.events],
        }


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def payload_checksum(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _first(item: dict[str, Any], names: Iterable[str]) -> tuple[Any, str | None]:
    for name in names:
        if name in item:
            return item[name], name
    return None, None


def _as_items(
    value: Any,
    field_name: str,
    *,
    envelope: str | None = None,
    errors: list[dict[str, Any]] | None = None,
) -> list[tuple[dict[str, Any], str]]:
    if value is None:
        return []
    if not isinstance(value, (list, dict)):
        if errors is not None:
            errors.append(
                make_error(
                    "TOPOLOGY_ITEMS_INVALID",
                    f"{field_name} must be a list, object, or null",
                    field_name,
                )
            )
        return []
    if isinstance(value, dict) and envelope and envelope in value:
        value = value[envelope]
    if isinstance(value, list):
        result: list[tuple[dict[str, Any], str]] = []
        for index, item in enumerate(value):
            location = f"{field_name}[{index}]"
            if not isinstance(item, dict):
                if errors is not None:
                    errors.append(
                        make_error(
                            "TOPOLOGY_ITEM_INVALID",
                            f"{field_name}[{index}] must be an object",
                            location,
                        )
                    )
                continue
            result.append((item, location))
        return result
    if isinstance(value, dict):
        if "items" in value and isinstance(value["items"], list):
            return _as_items(
                value["items"], field_name, errors=errors
            )
        result: list[tuple[dict[str, Any], str]] = []
        for key, item in value.items():
            if not isinstance(item, dict):
                if errors is not None:
                    errors.append(
                        make_error(
                            "TOPOLOGY_ITEM_INVALID",
                            f"{field_name}.{key} must be an object",
                            f"{field_name}.{key}",
                        )
                    )
                continue
            normalized = dict(item)
            normalized.setdefault("id", key)
            result.append((normalized, f"{field_name}.{key}"))
        return result
    return []


def _topology_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if isinstance(payload.get("project"), dict):
        merged = dict(payload)
        project = dict(payload["project"])
        merged.update(project)
        return merged
    return payload


def normalize_event(
    item: dict[str, Any],
    location: str,
    *,
    known_links: set[str] | None = None,
    index: int = 0,
) -> tuple[EventSpec | None, list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    event_id, _ = _first(item, ("id", "event_id", "event_key"))
    if event_id is None or not str(event_id).strip():
        event_id = f"evt_{index:04d}"
    time_value, time_field = _first(
        item, ("time", "logical_time", "at", "timestamp", "t")
    )
    logical_time = _number(time_value) if time_field else 0
    if logical_time is None or logical_time < 0:
        errors.append(
            make_error(
                "EVENT_TIME_INVALID",
                "event time must be a finite non-negative number",
                f"{location}.{time_field or 'time'}",
            )
        )
        logical_time = 0
    kind_value, kind_field = _first(
        item, ("type", "event_type", "action", "kind", "status")
    )
    kind_text = str(kind_value).strip().lower() if kind_value is not None else ""
    if kind_text in {
        "interrupt",
        "interrupted",
        "interruption",
        "link_down",
        "link_interrupt",
        "down",
        "broken",
        "fail",
        "failure",
        "中断",
        "链路中断",
    }:
        kind = "interrupt"
    elif kind_text in {
        "restore",
        "restored",
        "restoration",
        "link_up",
        "link_restore",
        "up",
        "recover",
        "recovered",
        "recovery",
        "恢复",
        "链路恢复",
    }:
        kind = "restore"
    else:
        errors.append(
            make_error(
                "EVENT_TYPE_INVALID",
                "event type must be interrupt or restore",
                f"{location}.{kind_field or 'type'}",
                details={"value": kind_value},
            )
        )
        kind = "interrupt"
    link_id, link_field = _first(
        item, ("link_id", "link", "edge_id", "edge", "affected_link")
    )
    link_text = str(link_id).strip() if link_id is not None else ""
    if not link_text:
        errors.append(
            make_error(
                "EVENT_LINK_REQUIRED",
                "event must reference a link",
                f"{location}.{link_field or 'link_id'}",
            )
        )
    elif known_links is not None and link_text not in known_links:
        errors.append(
            make_error(
                "EVENT_LINK_NOT_FOUND",
                f"event references unknown link {link_text}",
                f"{location}.{link_field or 'link_id'}",
                details={"link_id": link_text},
            )
        )
    health_value, health_field = _first(
        item, ("health", "health_score", "quality", "score")
    )
    if health_field is None:
        health: int | float = 0 if kind == "interrupt" else 1
    else:
        parsed_health = _number(health_value)
        if parsed_health is None or parsed_health < 0:
            errors.append(
                make_error(
                    "EVENT_HEALTH_INVALID",
                    "event health must be a finite non-negative number",
                    f"{location}.{health_field}",
                )
            )
            parsed_health = 0 if kind == "interrupt" else 1
        health = parsed_health
    if errors:
        return None, errors
    return EventSpec(
        id=str(event_id),
        time=logical_time,
        kind=kind,
        link_id=link_text,
        health=health,
        index=index,
    ), []


def _group_station_sequence(item: dict[str, Any]) -> list[str] | None:
    value, _ = _first(
        item,
        (
            "station_sequence",
            "stations",
            "station_path",
            "path",
            "route",
            "hops",
        ),
    )
    if value is None:
        return None
    if isinstance(value, str):
        return [part.strip() for part in value.split(",") if part.strip()]
    if isinstance(value, list):
        result: list[str] = []
        for hop in value:
            if isinstance(hop, str):
                result.append(hop)
            elif isinstance(hop, dict):
                station, _ = _first(
                    hop,
                    (
                        "station_id",
                        "station",
                        "site",
                        "from_station",
                        "source",
                        "src",
                    ),
                )
                if station is not None:
                    result.append(str(station))
        return result
    return None


def load_project(
    raw_payload: dict[str, Any],
    *,
    provided_project_id: str | None = None,
) -> ProjectSpec:
    payload = _topology_payload(raw_payload)
    errors: list[dict[str, Any]] = []

    topology = payload.get("topology")
    if not isinstance(topology, dict):
        topology = payload.get("network")
    if not isinstance(topology, dict):
        topology = {}
    station_source = payload.get(
        "stations",
        payload.get(
            "sites",
            payload.get(
                "nodes",
                topology.get("stations", topology.get("sites", topology.get("nodes"))),
            ),
        ),
    )
    link_source = payload.get(
        "links",
        payload.get(
            "relay_links",
            payload.get(
                "edges",
                topology.get(
                    "links",
                    topology.get("relay_links", topology.get("edges")),
                ),
            ),
        ),
    )
    group_source = payload.get(
        "groups", payload.get("observations", payload.get("observation_groups"))
    )
    event_source = payload.get(
        "events",
        payload.get(
            "event_trace",
            payload.get("timeline", payload.get("incidents")),
        ),
    )

    station_items = _as_items(
        station_source, "stations", envelope="items", errors=errors
    )
    link_items = _as_items(
        link_source, "links", envelope="items", errors=errors
    )
    group_items = _as_items(
        group_source, "groups", envelope="items", errors=errors
    )
    event_items = _as_items(
        event_source, "events", envelope="items", errors=errors
    )

    if not station_items:
        errors.append(
            make_error(
                "TOPOLOGY_STATIONS_REQUIRED",
                "at least one station is required",
                "stations",
            )
        )
    if not link_items:
        errors.append(
            make_error(
                "TOPOLOGY_LINKS_REQUIRED",
                "at least one relay link is required",
                "links",
            )
        )

    stations: list[StationSpec] = []
    station_ids: set[str] = set()
    for position, (item, location) in enumerate(station_items):
        sid_value, sid_field = _first(
            item, ("id", "station_id", "node_id", "code", "site_id")
        )
        sid = str(sid_value).strip() if sid_value is not None else ""
        if not sid:
            errors.append(
                make_error(
                    "STATION_ID_REQUIRED",
                    "station id is required",
                    f"{location}.{sid_field or 'id'}",
                )
            )
            continue
        if sid in station_ids:
            errors.append(
                make_error(
                    "DUPLICATE_STATION_ID",
                    f"duplicate station id {sid}",
                    f"{location}.{sid_field or 'id'}",
                    details={"station_id": sid},
                )
            )
            continue
        limit_value, limit_field = _first(
            item,
            (
                "relay_limit",
                "forward_limit",
                "forwarding_limit",
                "relay_capacity",
                "relay_cap",
                "forwarding_capacity",
                "forwarding_cap",
                "capacity",
                "max_forward",
            ),
        )
        relay_limit = _number(limit_value)
        if relay_limit is None or relay_limit < 0:
            errors.append(
                make_error(
                    "STATION_RELAY_LIMIT_INVALID",
                    "station relay limit must be a finite non-negative number",
                    f"{location}.{limit_field or 'relay_limit'}",
                    details={"station_id": sid, "value": limit_value},
                )
            )
            relay_limit = 0
        station_ids.add(sid)
        stations.append(
            StationSpec(id=sid, relay_limit=relay_limit, index=position)
        )

    links: list[LinkSpec] = []
    link_ids: set[str] = set()
    for position, (item, location) in enumerate(link_items):
        lid_value, lid_field = _first(
            item, ("id", "link_id", "edge_id", "channel_id", "code")
        )
        lid = str(lid_value).strip() if lid_value is not None else ""
        if not lid:
            errors.append(
                make_error(
                    "LINK_ID_REQUIRED",
                    "link id is required",
                    f"{location}.{lid_field or 'id'}",
                )
            )
            continue
        if lid in link_ids:
            errors.append(
                make_error(
                    "DUPLICATE_LINK_ID",
                    f"duplicate link id {lid}",
                    f"{location}.{lid_field or 'id'}",
                    details={"link_id": lid},
                )
            )
            continue
        source_value, source_field = _first(
            item,
            (
                "source",
                "source_station",
                "from",
                "from_station",
                "src",
                "from_node",
                "a_station",
                "a",
            ),
        )
        target_value, target_field = _first(
            item,
            (
                "target",
                "target_station",
                "destination",
                "to",
                "to_station",
                "dst",
                "to_node",
                "b_station",
                "b",
            ),
        )
        source = str(source_value).strip() if source_value is not None else ""
        target = str(target_value).strip() if target_value is not None else ""
        if not source:
            errors.append(
                make_error(
                    "LINK_SOURCE_REQUIRED",
                    "link source station is required",
                    f"{location}.{source_field or 'source'}",
                    details={"link_id": lid},
                )
            )
        elif source not in station_ids:
            errors.append(
                make_error(
                    "LINK_ENDPOINT_NOT_FOUND",
                    f"link {lid} references unknown source station {source}",
                    f"{location}.{source_field or 'source'}",
                    details={"link_id": lid, "station_id": source},
                )
            )
        if not target:
            errors.append(
                make_error(
                    "LINK_TARGET_REQUIRED",
                    "link target station is required",
                    f"{location}.{target_field or 'target'}",
                    details={"link_id": lid},
                )
            )
        elif target not in station_ids:
            errors.append(
                make_error(
                    "LINK_ENDPOINT_NOT_FOUND",
                    f"link {lid} references unknown target station {target}",
                    f"{location}.{target_field or 'target'}",
                    details={"link_id": lid, "station_id": target},
                )
            )
        if source and target and source == target:
            errors.append(
                make_error(
                    "LINK_SELF_LOOP",
                    f"link {lid} has identical endpoints",
                    f"{location}.{target_field or 'target'}",
                    details={"link_id": lid, "station_id": source},
                )
            )
        capacity_value, capacity_field = _first(
            item,
            (
                "capacity",
                "bandwidth",
                "max_capacity",
                "link_capacity",
                "max_flow",
            ),
        )
        capacity = _number(capacity_value)
        if capacity is None or capacity <= 0:
            errors.append(
                make_error(
                    "LINK_CAPACITY_INVALID",
                    "link capacity must be a finite number greater than zero",
                    f"{location}.{capacity_field or 'capacity'}",
                    details={"link_id": lid, "value": capacity_value},
                )
            )
            capacity = 0
        delay_value, delay_field = _first(
            item, ("delay", "latency", "delay_ms", "cost")
        )
        delay = _number(delay_value) if delay_field else 0
        if delay is None or delay < 0:
            errors.append(
                make_error(
                    "LINK_DELAY_INVALID",
                    "link delay must be a finite non-negative number",
                    f"{location}.{delay_field or 'delay'}",
                )
            )
            delay = 0
        threshold_value, threshold_field = _first(
            item,
            (
                "health_threshold",
                "healthy_threshold",
                "min_health",
                "required_health",
                "health_requirement",
                "health_min",
                "threshold",
            ),
        )
        threshold = _number(threshold_value) if threshold_field else 0
        if threshold is None or threshold < 0:
            errors.append(
                make_error(
                    "LINK_HEALTH_THRESHOLD_INVALID",
                    "link health threshold must be a finite non-negative number",
                    f"{location}.{threshold_field or 'health_threshold'}",
                )
            )
            threshold = 0
        bidirectional_value, _ = _first(
            item, ("bidirectional", "undirected", "two_way")
        )
        bidirectional = bool(bidirectional_value) if bidirectional_value is not None else False
        link_ids.add(lid)
        links.append(
            LinkSpec(
                id=lid,
                source=source,
                target=target,
                capacity=capacity,
                delay=delay,
                health_threshold=threshold,
                bidirectional=bidirectional,
                index=position,
            )
        )

    groups: list[GroupSpec] = []
    group_ids: set[str] = set()
    for position, (item, location) in enumerate(group_items):
        gid_value, gid_field = _first(
            item,
            ("id", "group_id", "observation_id", "request_id", "flow_id"),
        )
        gid = str(gid_value).strip() if gid_value is not None else ""
        if not gid:
            errors.append(
                make_error(
                    "GROUP_ID_REQUIRED",
                    "observation group id is required",
                    f"{location}.{gid_field or 'id'}",
                )
            )
            continue
        if gid in group_ids:
            errors.append(
                make_error(
                    "DUPLICATE_GROUP_ID",
                    f"duplicate observation group id {gid}",
                    f"{location}.{gid_field or 'id'}",
                    details={"group_id": gid},
                )
            )
            continue
        source_value, source_field = _first(
            item,
            ("source", "source_station", "from", "from_station", "src"),
        )
        target_value, target_field = _first(
            item,
            (
                "destination",
                "destination_station",
                "target",
                "target_station",
                "to",
                "dst",
            ),
        )
        source = str(source_value).strip() if source_value is not None else ""
        destination = str(target_value).strip() if target_value is not None else ""
        station_sequence = _group_station_sequence(item)
        if station_sequence:
            if not source:
                source = station_sequence[0]
            if not destination:
                destination = station_sequence[-1]
            if station_sequence[0] != source:
                errors.append(
                    make_error(
                        "GROUP_PATH_ENDPOINT_MISMATCH",
                        "station sequence must start at the group source",
                        f"{location}.station_sequence[0]",
                        details={
                            "group_id": gid,
                            "expected": source,
                            "actual": station_sequence[0],
                        },
                    )
                )
            if station_sequence[-1] != destination:
                errors.append(
                    make_error(
                        "GROUP_PATH_ENDPOINT_MISMATCH",
                        "station sequence must end at the group destination",
                        f"{location}.station_sequence[{len(station_sequence) - 1}]",
                        details={
                            "group_id": gid,
                            "expected": destination,
                            "actual": station_sequence[-1],
                        },
                    )
                )
            if len(set(station_sequence)) != len(station_sequence):
                errors.append(
                    make_error(
                        "GROUP_PATH_CYCLE",
                        "station sequence must not repeat a station",
                        f"{location}.station_sequence",
                        details={"group_id": gid, "station_sequence": station_sequence},
                    )
                )
            if any(a == b for a, b in zip(station_sequence, station_sequence[1:])):
                errors.append(
                    make_error(
                        "GROUP_PATH_EMPTY_SEGMENT",
                        "station sequence must not contain adjacent identical stations",
                        f"{location}.station_sequence",
                        details={"group_id": gid},
                    )
                )
        if not source:
            errors.append(
                make_error(
                    "GROUP_SOURCE_REQUIRED",
                    "observation group source station is required",
                    f"{location}.{source_field or 'source'}",
                    details={"group_id": gid},
                )
            )
        if not destination:
            errors.append(
                make_error(
                    "GROUP_DESTINATION_REQUIRED",
                    "observation group destination station is required",
                    f"{location}.{target_field or 'destination'}",
                    details={"group_id": gid},
                )
            )
        for station, station_field in (
            (source, source_field or "source"),
            (destination, target_field or "destination"),
        ):
            if station and station not in station_ids:
                errors.append(
                    make_error(
                        "GROUP_ENDPOINT_NOT_FOUND",
                        f"observation group {gid} references unknown station {station}",
                        f"{location}.{station_field}",
                        details={"group_id": gid, "station_id": station},
                    )
                )
        if station_sequence:
            for seq_index, station in enumerate(station_sequence):
                if station not in station_ids:
                    errors.append(
                        make_error(
                            "GROUP_STATION_NOT_FOUND",
                            f"observation group {gid} references unknown station {station}",
                            f"{location}.station_sequence[{seq_index}]",
                            details={"group_id": gid, "station_id": station},
                        )
                    )
        length_value, length_field = _first(
            item,
            (
                "length",
                "size",
                "bytes",
                "data_length",
                "payload_size",
                "amount",
            ),
        )
        length = _number(length_value)
        if length is None or length <= 0:
            errors.append(
                make_error(
                    "GROUP_LENGTH_INVALID",
                    "observation group length must be a finite number greater than zero",
                    f"{location}.{length_field or 'length'}",
                    details={"group_id": gid, "value": length_value},
                )
            )
            length = 0
        priority_value, priority_field = _first(
            item, ("priority", "priority_level", "prio")
        )
        priority = _number(priority_value) if priority_field else 0
        if priority is None or not float(priority).is_integer():
            errors.append(
                make_error(
                    "GROUP_PRIORITY_INVALID",
                    "observation group priority must be an integer",
                    f"{location}.{priority_field or 'priority'}",
                )
            )
            priority = 0
        arrival_value, arrival_field = _first(
            item,
            ("arrival_time", "arrival", "release_time", "time", "ready_at"),
        )
        arrival = _number(arrival_value) if arrival_field else 0
        if arrival is None or arrival < 0:
            errors.append(
                make_error(
                    "GROUP_ARRIVAL_INVALID",
                    "observation group arrival time must be a finite non-negative number",
                    f"{location}.{arrival_field or 'arrival_time'}",
                )
            )
            arrival = 0
        group_ids.add(gid)
        groups.append(
            GroupSpec(
                id=gid,
                source=source,
                destination=destination,
                length=length,
                priority=int(priority),
                arrival_time=arrival,
                station_sequence=station_sequence,
                index=position,
            )
        )

    events: list[EventSpec] = []
    event_ids: set[str] = set()
    for position, (item, location) in enumerate(event_items):
        event, event_errors = normalize_event(
            item,
            location,
            known_links=link_ids,
            index=position,
        )
        errors.extend(event_errors)
        if event is None:
            continue
        if event.id in event_ids:
            errors.append(
                make_error(
                    "DUPLICATE_EVENT_ID",
                    f"duplicate event id {event.id}",
                    f"{location}.id",
                    details={"event_id": event.id},
                )
            )
            continue
        event_ids.add(event.id)
        events.append(event)

    if errors:
        raise BusinessError(errors, status_code=422)

    events.sort(key=lambda event: (event.time, event.index))
    directed_value = payload.get("directed", payload.get("directed_links", True))
    directed = bool(directed_value)
    project_id = str(
        provided_project_id
        or raw_payload.get("project_id")
        or payload.get("project_id")
        or ""
    ).strip()
    project = ProjectSpec(
        project_id=project_id,
        directed=directed,
        stations=stations,
        links=links,
        groups=groups,
        events=events,
        metadata={
            key: value
            for key, value in payload.items()
            if key
            not in {
                "stations",
                "links",
                "groups",
                "observations",
                "events",
                "event_trace",
                "timeline",
                "topology",
                "project",
            }
            and not isinstance(value, (dict, list))
        },
    )
    if not project.project_id:
        stable = {
            "directed": project.directed,
            "stations": [item.to_dict() for item in project.stations],
            "links": [item.to_dict() for item in project.links],
            "groups": [item.to_dict() for item in project.groups],
            "events": [item.to_dict() for item in project.events],
        }
        project.project_id = "prj_" + payload_checksum(stable)[:16]
    return project
