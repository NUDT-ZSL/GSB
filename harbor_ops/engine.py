from __future__ import annotations

import bisect
import hashlib
import ipaddress
import json
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


CAUSES = ("PASS", "CONFIG_ERROR", "NO_ROUTE", "UNREACHABLE", "QUEUE_TIMEOUT")


def load_project(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as source:
        project = json.load(source)
    if not isinstance(project, dict):
        raise ValueError("project root must be a JSON object")
    return project


def _round_ms(value: float) -> float:
    return round(value + 1e-12, 3)


def _json_hash(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def project_fingerprint(project: dict[str, Any]) -> str:
    core = {key: value for key, value in project.items() if key != "fingerprint"}
    return _json_hash(core)


def _public_subnet(subnet: dict[str, Any] | None) -> dict[str, Any] | None:
    if subnet is None:
        return None
    return {key: value for key, value in subnet.items() if not key.startswith("_")}


def _parse_mask(mask: Any) -> tuple[int, ipaddress.IPv4Network]:
    if isinstance(mask, bool):
        raise ValueError("mask must not be boolean")
    if isinstance(mask, int):
        prefix = mask
        if prefix < 0 or prefix > 32:
            raise ValueError("prefix length must be between 0 and 32")
        network = ipaddress.IPv4Network(f"0.0.0.0/{prefix}")
    else:
        text = str(mask).strip()
        if text.isdigit():
            prefix = int(text)
            if prefix < 0 or prefix > 32:
                raise ValueError("prefix length must be between 0 and 32")
            network = ipaddress.IPv4Network(f"0.0.0.0/{prefix}")
        else:
            network = ipaddress.IPv4Network(f"0.0.0.0/{text}")
        prefix = network.prefixlen
    return prefix, network


@dataclass
class LpmMatch:
    ip: str | None
    subnet: dict[str, Any] | None
    candidates: list[dict[str, Any]]
    basis: str

    @property
    def prefix_length(self) -> int | None:
        if self.subnet is None:
            return None
        return self.subnet["_network"].prefixlen

    @property
    def subnet_id(self) -> str | None:
        if self.subnet is None:
            return None
        return self.subnet.get("subnet_id")

    @property
    def next_hop(self) -> str | None:
        if self.subnet is None:
            return None
        return self.subnet.get("next_hop")

    def to_dict(self) -> dict[str, Any]:
        return {
            "ip": self.ip,
            "matched_subnet_id": self.subnet_id,
            "matched_cidr": self.subnet.get("cidr") if self.subnet else None,
            "matched_prefix_length": self.prefix_length,
            "next_hop": self.next_hop,
            "basis": self.basis,
            "candidates": self.candidates,
        }


@dataclass
class RequestAnalysis:
    index: int
    request: dict[str, Any]
    terminal_check: dict[str, Any] | None
    source_match: LpmMatch
    destination_match: LpmMatch
    declared_subnet: dict[str, Any] | None
    selected_subnet: dict[str, Any] | None
    reference_errors: list[dict[str, Any]]
    phase: str
    cause: dict[str, Any]
    path_link_ids: list[str] = field(default_factory=list)
    path_node_ids: list[str] = field(default_factory=list)
    area_id: str = "UNKNOWN"
    area_name: str = "UNKNOWN"
    terminal_type: str = "UNKNOWN"
    deadline_ms: float = 0.0
    submitted_ms: int = 0
    payload_kb: float = 0.0

    def match_dict(self) -> dict[str, Any]:
        source = self.source_match.to_dict()
        destination = self.destination_match.to_dict()
        if self.terminal_check is not None:
            source["normalized_cidr"] = self.terminal_check.get("normalized_cidr")
            source["mask"] = self.terminal_check.get("mask")
            source["mask_valid"] = self.terminal_check.get("mask_valid")
        declared = self.declared_subnet
        selected = self.selected_subnet
        return {
            "source": source,
            "destination": destination,
            "declared_subnet_id": declared.get("subnet_id") if declared else None,
            "declared_cidr": declared.get("cidr") if declared else None,
            "declared_next_hop": declared.get("next_hop") if declared else None,
            "selected_subnet_id": selected.get("subnet_id") if selected else None,
            "selected_cidr": selected.get("cidr") if selected else None,
            "selected_next_hop": selected.get("next_hop") if selected else None,
            "next_hop_matches_declared": (
                bool(declared and selected)
                and declared.get("subnet_id") == selected.get("subnet_id")
            ),
        }


class ProjectIndex:
    def __init__(self, project: dict[str, Any]):
        self.project = project
        self.project_errors: list[dict[str, Any]] = []
        self.areas = self._list("areas")
        self.devices = self._list("devices")
        self.terminals = self._list("terminals")
        self.subnets = self._list("subnets")
        self.links = self._list("links")
        self.requests = self._list("requests")
        self.events = self._list("events")
        self.profiles = self._list("service_profiles")

        self.area_by_id = self._index_by_id(
            self.areas, "area_id", "areas"
        )
        self.device_by_id = self._index_by_id(
            self.devices, "device_id", "devices"
        )
        self.terminal_by_id = self._index_by_id(
            self.terminals, "terminal_id", "terminals"
        )
        self.subnet_by_id = self._index_by_id(
            self.subnets, "subnet_id", "subnets"
        )
        self.link_by_id = self._index_by_id(
            self.links, "link_id", "links"
        )
        self.profile_by_id = self._index_by_id(
            self.profiles, "profile_id", "service_profiles"
        )
        self.terminal_index_by_id = {
            str(terminal.get("terminal_id", "")): index
            for index, terminal in enumerate(self.terminals)
            if terminal.get("terminal_id")
        }
        self.subnet_index_by_id = {
            str(subnet.get("subnet_id", "")): index
            for index, subnet in enumerate(self.subnets)
            if subnet.get("subnet_id")
        }
        self.request_index_by_id: dict[str, int] = {}
        for index, request in enumerate(self.requests):
            request_id = str(request.get("request_id", ""))
            if request_id in self.request_index_by_id:
                self.project_errors.append(
                    self._error(
                        "DUPLICATE_REQUEST_ID",
                        f"requests[{index}].request_id",
                        f"duplicate request_id {request_id}",
                        request_id=request_id,
                    )
                )
            else:
                self.request_index_by_id[request_id] = index

        self.nodes: set[str] = set(self.device_by_id) | set(self.terminal_by_id)
        self.node_kind: dict[str, str] = {
            key: "device" for key in self.device_by_id
        }
        self.node_kind.update(
            {key: "terminal" for key in self.terminal_by_id}
        )
        self.adjacency: dict[str, list[tuple[str, str]]] = defaultdict(list)
        self.links_by_node: dict[str, list[str]] = defaultdict(list)
        self._build_topology()
        self.route_table = self._build_route_table()
        self.terminal_checks = self._validate_terminals()
        self._terminal_errors = self._collect_terminal_errors()

    def _list(self, key: str) -> list[dict[str, Any]]:
        value = self.project.get(key, [])
        if not isinstance(value, list):
            self.project_errors.append(
                self._error(
                    "PROJECT_FIELD_NOT_LIST",
                    key,
                    f"{key} must be a JSON array",
                )
            )
            return []
        return [item for item in value if isinstance(item, dict)]

    def _index_by_id(
        self, items: list[dict[str, Any]], id_field: str, collection: str
    ) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for index, item in enumerate(items):
            item_id = str(item.get(id_field, ""))
            if not item_id:
                self.project_errors.append(
                    self._error(
                        "MISSING_ID",
                        f"{collection}[{index}].{id_field}",
                        f"missing {id_field}",
                    )
                )
                continue
            if item_id in result:
                self.project_errors.append(
                    self._error(
                        "DUPLICATE_ID",
                        f"{collection}[{index}].{id_field}",
                        f"duplicate {id_field} {item_id}",
                        object_id=item_id,
                    )
                )
                continue
            result[item_id] = item
        return result

    @staticmethod
    def _error(
        code: str,
        field_path: str,
        message: str,
        **evidence: Any,
    ) -> dict[str, Any]:
        return {
            "code": code,
            "field_path": field_path,
            "message": message,
            "evidence": evidence,
        }

    def _build_topology(self) -> None:
        for index, link in enumerate(self.links):
            link_id = str(link.get("link_id", ""))
            a_node = str(link.get("a_node_id", ""))
            b_node = str(link.get("b_node_id", ""))
            if not a_node or not b_node:
                self.project_errors.append(
                    self._error(
                        "LINK_ENDPOINT_MISSING",
                        f"links[{index}]",
                        "link must declare a_node_id and b_node_id",
                        link_id=link_id,
                    )
                )
                continue
            if a_node not in self.nodes or b_node not in self.nodes:
                self.project_errors.append(
                    self._error(
                        "LINK_ENDPOINT_UNKNOWN",
                        f"links[{index}]",
                        "link references an unknown endpoint",
                        link_id=link_id,
                        a_node_id=a_node,
                        b_node_id=b_node,
                    )
                )
                continue
            if a_node == b_node:
                self.project_errors.append(
                    self._error(
                        "LINK_SELF_LOOP",
                        f"links[{index}]",
                        "link endpoints must be different",
                        link_id=link_id,
                    )
                )
                continue
            if not str(link.get("a_port", "")) or not str(
                link.get("b_port", "")
            ):
                self.project_errors.append(
                    self._error(
                        "LINK_PORT_MISSING",
                        f"links[{index}]",
                        "link must declare both endpoint ports",
                        link_id=link_id,
                    )
                )
                continue
            self.adjacency[a_node].append((link_id, b_node))
            self.adjacency[b_node].append((link_id, a_node))
            self.links_by_node[a_node].append(link_id)
            self.links_by_node[b_node].append(link_id)
        for node in self.adjacency:
            self.adjacency[node].sort(key=lambda item: (item[0], item[1]))
        for node in self.links_by_node:
            self.links_by_node[node] = sorted(set(self.links_by_node[node]))

    def _build_route_table(self) -> list[dict[str, Any]]:
        route_table: list[dict[str, Any]] = []
        for index, subnet in enumerate(self.subnets):
            cidr = str(subnet.get("cidr", ""))
            try:
                network = ipaddress.IPv4Network(cidr, strict=True)
            except ValueError as exc:
                try:
                    network = ipaddress.IPv4Network(cidr, strict=False)
                except ValueError:
                    self.project_errors.append(
                        self._error(
                            "INVALID_SUBNET_CIDR",
                            f"subnets[{index}].cidr",
                            str(exc),
                            subnet_id=subnet.get("subnet_id"),
                            value=cidr,
                        )
                    )
                    continue
                self.project_errors.append(
                    self._error(
                        "NONCANONICAL_SUBNET_CIDR",
                        f"subnets[{index}].cidr",
                        "subnet CIDR has host bits; normalized for prefix matching",
                        subnet_id=subnet.get("subnet_id"),
                        value=cidr,
                        normalized_cidr=str(network),
                    )
                )
            clone = dict(subnet)
            clone["_network"] = network
            route_table.append(clone)
        return route_table

    def lpm(self, ip_value: Any) -> LpmMatch:
        try:
            ip = ipaddress.IPv4Address(str(ip_value))
        except ValueError:
            return LpmMatch(
                ip=None,
                subnet=None,
                candidates=[],
                basis="invalid IPv4 address",
            )
        candidates: list[dict[str, Any]] = []
        for subnet in self.route_table:
            if ip in subnet["_network"]:
                candidates.append(subnet)
        candidates.sort(
            key=lambda subnet: (
                -subnet["_network"].prefixlen,
                str(subnet.get("subnet_id", "")),
            )
        )
        public_candidates = []
        for rank, subnet in enumerate(candidates):
            public_candidates.append(
                {
                    "rank": rank,
                    "subnet_id": subnet.get("subnet_id"),
                    "cidr": subnet.get("cidr"),
                    "prefix_length": subnet["_network"].prefixlen,
                    "next_hop": subnet.get("next_hop"),
                    "selected": rank == 0,
                }
            )
        selected = candidates[0] if candidates else None
        if selected is None:
            basis = (
                f"{ip}: no route-table subnet contains the address; "
                "no matching route"
            )
        elif len(candidates) == 1:
            basis = (
                f"{ip}: matched {selected.get('cidr')} "
                f"(/{selected['_network'].prefixlen}), "
                f"next_hop={selected.get('next_hop')}"
            )
        else:
            trail = ", ".join(
                f"{item['cidr']}(/{item['prefix_length']})"
                for item in public_candidates
            )
            basis = (
                f"{ip}: longest-prefix match selected "
                f"{selected.get('cidr')} "
                f"(/{selected['_network'].prefixlen}), "
                f"next_hop={selected.get('next_hop')}; candidates: {trail}"
            )
        return LpmMatch(
            ip=str(ip),
            subnet=selected,
            candidates=public_candidates,
            basis=basis,
        )

    def _validate_terminals(self) -> dict[str, dict[str, Any]]:
        checks: dict[str, dict[str, Any]] = {}
        duplicate_groups: dict[str, list[str]] = defaultdict(list)
        for index, terminal in enumerate(self.terminals):
            terminal_id = str(terminal.get("terminal_id", ""))
            if not terminal_id:
                continue
            check: dict[str, Any] = {
                "terminal_id": terminal_id,
                "area_id": terminal.get("area_id"),
                "terminal_type": terminal.get("terminal_type"),
                "static_ip": terminal.get("static_ip"),
                "mask": terminal.get("mask"),
                "default_gateway": terminal.get("default_gateway"),
                "access_device_id": terminal.get("access_device_id"),
                "access_link_id": terminal.get("access_link_id"),
                "normalized_cidr": None,
                "prefix_length": None,
                "mask_valid": False,
                "source_match": None,
                "_errors": [],
            }
            errors: list[dict[str, Any]] = check["_errors"]
            try:
                static_ip = ipaddress.IPv4Address(
                    str(terminal.get("static_ip", ""))
                )
                duplicate_groups[str(static_ip)].append(terminal_id)
            except ValueError as exc:
                errors.append(
                    self._error(
                        "INVALID_STATIC_IP",
                        f"terminals[{index}].static_ip",
                        str(exc),
                        terminal_id=terminal_id,
                        value=terminal.get("static_ip"),
                    )
                )
                static_ip = None

            network = None
            try:
                prefix, mask_network = _parse_mask(terminal.get("mask"))
                check["prefix_length"] = prefix
                check["mask_valid"] = True
            except ValueError as exc:
                errors.append(
                    self._error(
                        "INVALID_MASK",
                        f"terminals[{index}].mask",
                        str(exc),
                        terminal_id=terminal_id,
                        value=terminal.get("mask"),
                    )
                )
                mask_network = None
                prefix = None

            if static_ip is not None and mask_network is not None:
                network = ipaddress.IPv4Network(
                    f"{static_ip}/{mask_network.prefixlen}", strict=False
                )
                check["normalized_cidr"] = str(network)
                if (
                    network.prefixlen <= 30
                    and static_ip in (
                        network.network_address,
                        network.broadcast_address,
                    )
                ):
                    errors.append(
                        self._error(
                            "STATIC_IP_NOT_HOST_ADDRESS",
                            f"terminals[{index}].static_ip",
                            "static address is the network or broadcast address",
                            terminal_id=terminal_id,
                            value=str(static_ip),
                            normalized_cidr=str(network),
                        )
                    )

            source_match = (
                self.lpm(static_ip)
                if static_ip is not None and network is not None
                else LpmMatch(
                    ip=str(static_ip) if static_ip else None,
                    subnet=None,
                    candidates=[],
                    basis="source ownership unavailable because IP or mask is invalid",
                )
            )
            check["source_match"] = source_match
            if network is not None and source_match.subnet is None:
                errors.append(
                    self._error(
                        "SOURCE_SUBNET_NOT_FOUND",
                        f"terminals[{index}].static_ip",
                        "static address does not match any configured subnet",
                        terminal_id=terminal_id,
                        value=str(static_ip),
                    )
                )

            try:
                gateway = ipaddress.IPv4Address(
                    str(terminal.get("default_gateway", ""))
                )
            except ValueError as exc:
                errors.append(
                    self._error(
                        "INVALID_DEFAULT_GATEWAY",
                        f"terminals[{index}].default_gateway",
                        str(exc),
                        terminal_id=terminal_id,
                        value=terminal.get("default_gateway"),
                    )
                )
                gateway = None
            if gateway is not None:
                if network is not None and gateway not in network:
                    errors.append(
                        self._error(
                            "GATEWAY_NOT_IN_SUBNET",
                            f"terminals[{index}].default_gateway",
                            "default gateway is outside the normalized terminal subnet",
                            terminal_id=terminal_id,
                            value=str(gateway),
                            normalized_cidr=str(network),
                        )
                    )
                if (
                    source_match.subnet is not None
                    and str(gateway) != str(source_match.next_hop)
                ):
                    errors.append(
                        self._error(
                            "GATEWAY_NEXT_HOP_MISMATCH",
                            f"terminals[{index}].default_gateway",
                            "default gateway does not equal the LPM route next hop",
                            terminal_id=terminal_id,
                            value=str(gateway),
                            expected_next_hop=source_match.next_hop,
                            matched_subnet_id=source_match.subnet_id,
                        )
                    )

            access_device_id = str(terminal.get("access_device_id", ""))
            access_link_id = str(terminal.get("access_link_id", ""))
            if access_device_id not in self.device_by_id:
                errors.append(
                    self._error(
                        "ACCESS_DEVICE_MISSING",
                        f"terminals[{index}].access_device_id",
                        "access device is not present in the device inventory",
                        terminal_id=terminal_id,
                        value=access_device_id,
                    )
                )
            link = self.link_by_id.get(access_link_id)
            if link is None:
                errors.append(
                    self._error(
                        "ACCESS_LINK_MISSING",
                        f"terminals[{index}].access_link_id",
                        "access link is not present in the link inventory",
                        terminal_id=terminal_id,
                        value=access_link_id,
                    )
                )
            else:
                endpoints = {
                    str(link.get("a_node_id", "")),
                    str(link.get("b_node_id", "")),
                }
                if (
                    terminal_id not in endpoints
                    or access_device_id not in endpoints
                ):
                    errors.append(
                        self._error(
                            "ACCESS_LINK_ENDPOINT_MISMATCH",
                            f"terminals[{index}].access_link_id",
                            "access link does not join this terminal to its access device",
                            terminal_id=terminal_id,
                            access_link_id=access_link_id,
                            a_node_id=link.get("a_node_id"),
                            b_node_id=link.get("b_node_id"),
                        )
                    )
            checks[terminal_id] = check

        for address, terminal_ids in duplicate_groups.items():
            if len(terminal_ids) < 2:
                continue
            for terminal_id in terminal_ids:
                check = checks[terminal_id]
                related = [item for item in terminal_ids if item != terminal_id]
                check["_errors"].append(
                    self._error(
                        "DUPLICATE_STATIC_IP",
                        f"terminals[{self.terminal_index_by_id[terminal_id]}].static_ip",
                        "static address is assigned to more than one terminal",
                        terminal_id=terminal_id,
                        address=address,
                        related_terminal_ids=related,
                    )
                )
        for check in checks.values():
            check["valid"] = not check["_errors"]
            check["excluded_from_latency"] = not check["valid"]
        return checks

    def _collect_terminal_errors(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for terminal in self.terminals:
            terminal_id = str(terminal.get("terminal_id", ""))
            check = self.terminal_checks.get(terminal_id)
            if not check:
                continue
            for error in check["_errors"]:
                result.append(
                    {
                        "terminal_id": terminal_id,
                        "area_id": check.get("area_id"),
                        "terminal_type": check.get("terminal_type"),
                        **error,
                    }
                )
        return result

    def terminal_assignment_list(self) -> list[dict[str, Any]]:
        assignments: list[dict[str, Any]] = []
        for terminal in self.terminals:
            terminal_id = str(terminal.get("terminal_id", ""))
            check = self.terminal_checks.get(terminal_id)
            if check is None:
                continue
            match = check["source_match"]
            assignments.append(
                {
                    "terminal_id": terminal_id,
                    "area_id": check.get("area_id"),
                    "terminal_type": check.get("terminal_type"),
                    "static_ip": check.get("static_ip"),
                    "mask": check.get("mask"),
                    "mask_valid": check.get("mask_valid"),
                    "normalized_cidr": check.get("normalized_cidr"),
                    "prefix_length": check.get("prefix_length"),
                    "default_gateway": check.get("default_gateway"),
                    "access_link_id": check.get("access_link_id"),
                    "source_match": match.to_dict(),
                    "valid": check["valid"],
                    "excluded_from_latency": check["excluded_from_latency"],
                    "errors": list(check["_errors"]),
                }
            )
        return assignments

    def find_path(
        self, start: str, goal: str
    ) -> tuple[list[str], list[str]] | None:
        if start not in self.nodes or goal not in self.nodes:
            return None
        if start == goal:
            return [], [start]
        queue: deque[tuple[str, list[str], list[str]]] = deque(
            [(start, [], [start])]
        )
        visited = {start}
        while queue:
            node, link_path, node_path = queue.popleft()
            for link_id, neighbor in self.adjacency.get(node, []):
                if neighbor in visited:
                    continue
                next_links = link_path + [link_id]
                next_nodes = node_path + [neighbor]
                if neighbor == goal:
                    return next_links, next_nodes
                visited.add(neighbor)
                queue.append((neighbor, next_links, next_nodes))
        return None

    def incident_links(self, target_id: str) -> list[str]:
        if target_id in self.link_by_id:
            return [target_id]
        if target_id in self.device_by_id:
            return list(self.links_by_node.get(target_id, []))
        return []


class Timeline:
    def __init__(
        self, index: ProjectIndex, *, enabled: bool = True
    ) -> None:
        self.index = index
        self.enabled = enabled
        self.raw_events = sorted(
            enumerate(index.events),
            key=lambda item: (
                _safe_number(item[1].get("at_ms"), default=float("inf")),
                item[0],
            ),
        )
        self.transitions: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.device_events: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self.errors: list[dict[str, Any]] = []
        self.boundaries: list[dict[str, Any]] = []
        self._order = 0
        if enabled:
            self._build()
        self.fingerprint = _json_hash(
            {
                "events": index.events if enabled else [],
                "state_policy": "last transition at or before request time; device reboot is a closed down interval",
            }
        )

    def _build(self) -> None:
        seen_event_ids: set[str] = set()
        for original_index, event in self.raw_events:
            event_id = str(event.get("event_id", ""))
            at_ms_number = _safe_number(event.get("at_ms"), default=None)
            if not event_id:
                self.errors.append(
                    ProjectIndex._error(
                        "EVENT_ID_MISSING",
                        f"events[{original_index}].event_id",
                        "event_id is required",
                    )
                )
                continue
            if event_id in seen_event_ids:
                self.errors.append(
                    ProjectIndex._error(
                        "DUPLICATE_EVENT_ID",
                        f"events[{original_index}].event_id",
                        f"duplicate event_id {event_id}",
                        event_id=event_id,
                    )
                )
                continue
            seen_event_ids.add(event_id)
            if at_ms_number is None:
                self.errors.append(
                    ProjectIndex._error(
                        "EVENT_TIME_INVALID",
                        f"events[{original_index}].at_ms",
                        "at_ms must be numeric",
                        event_id=event_id,
                    )
                )
                continue
            at_ms = int(at_ms_number)
            kind = str(event.get("kind", ""))
            target = str(event.get("target_id", ""))
            links = self.index.incident_links(target)
            if not links:
                self.errors.append(
                    ProjectIndex._error(
                        "EVENT_TARGET_MISSING",
                        f"events[{original_index}].target_id",
                        "event target is neither a known link nor a known device with links",
                        event_id=event_id,
                        target_id=target,
                    )
                )
                continue
            if kind == "link_down":
                for link_id in links:
                    self._add_transition(
                        link_id, at_ms, "down", event_id, kind, target
                    )
                self.boundaries.append(
                    {
                        "boundary_id": event_id,
                        "source_event_id": event_id,
                        "phase": "event",
                        "at_ms": at_ms,
                        "target_id": target,
                        "affected_link_ids": links,
                    }
                )
            elif kind == "link_up":
                for link_id in links:
                    self._add_transition(
                        link_id, at_ms, "up", event_id, kind, target
                    )
                self.boundaries.append(
                    {
                        "boundary_id": event_id,
                        "source_event_id": event_id,
                        "phase": "event",
                        "at_ms": at_ms,
                        "target_id": target,
                        "affected_link_ids": links,
                    }
                )
            elif kind == "device_reboot":
                duration = _safe_number(event.get("duration_ms"), default=None)
                if duration is None or duration <= 0:
                    self.errors.append(
                        ProjectIndex._error(
                            "EVENT_DURATION_INVALID",
                            f"events[{original_index}].duration_ms",
                            "device_reboot requires a positive duration_ms",
                            event_id=event_id,
                        )
                    )
                    continue
                if target not in self.index.device_by_id:
                    self.errors.append(
                        ProjectIndex._error(
                            "EVENT_DEVICE_MISSING",
                            f"events[{original_index}].target_id",
                            "device_reboot target is not a known device",
                            event_id=event_id,
                            target_id=target,
                        )
                    )
                    continue
                recovery_at = at_ms + int(duration)
                for link_id in links:
                    self._add_transition(
                        link_id, at_ms, "down", event_id, kind, target
                    )
                    self._add_transition(
                        link_id,
                        recovery_at,
                        "up",
                        event_id + "-RECOVERED",
                        "device_recovered",
                        target,
                    )
                self.device_events[target].append(
                    {
                        "event_id": event_id,
                        "at_ms": at_ms,
                        "recovery_at_ms": recovery_at,
                        "state": "down",
                    }
                )
                self.boundaries.append(
                    {
                        "boundary_id": event_id,
                        "source_event_id": event_id,
                        "phase": "reboot_start",
                        "at_ms": at_ms,
                        "recovery_at_ms": recovery_at,
                        "target_id": target,
                        "affected_link_ids": links,
                    }
                )
                self.boundaries.append(
                    {
                        "boundary_id": event_id + "-RECOVERED",
                        "source_event_id": event_id,
                        "phase": "reboot_recovery",
                        "at_ms": recovery_at,
                        "target_id": target,
                        "affected_link_ids": links,
                    }
                )
            else:
                self.errors.append(
                    ProjectIndex._error(
                        "EVENT_KIND_UNKNOWN",
                        f"events[{original_index}].kind",
                        f"unsupported event kind {kind!r}",
                        event_id=event_id,
                        value=kind,
                    )
                )
        for link_id in self.transitions:
            self.transitions[link_id].sort(
                key=lambda item: (item["at_ms"], item["_order"])
            )
        self.boundaries.sort(
            key=lambda item: (item["at_ms"], item["boundary_id"])
        )

    def _add_transition(
        self,
        link_id: str,
        at_ms: int,
        state: str,
        event_id: str,
        kind: str,
        target_id: str,
    ) -> None:
        self.transitions[link_id].append(
            {
                "at_ms": at_ms,
                "state": state,
                "event_id": event_id,
                "kind": kind,
                "target_id": target_id,
                "_order": self._order,
            }
        )
        self._order += 1

    def transitions_for(self, link_id: str) -> list[dict[str, Any]]:
        return [
            {key: value for key, value in item.items() if key != "_order"}
            for item in self.transitions.get(link_id, [])
        ]

    def state_at(self, link_id: str, at_ms: int) -> tuple[str, dict[str, Any] | None]:
        state = "up"
        previous: dict[str, Any] | None = None
        for transition in self.transitions.get(link_id, []):
            if transition["at_ms"] > at_ms:
                break
            state = transition["state"]
            previous = transition
        return state, previous

    def next_transition(
        self, link_id: str, after_ms: int
    ) -> dict[str, Any] | None:
        for transition in self.transitions.get(link_id, []):
            if transition["at_ms"] > after_ms:
                return {
                    key: value
                    for key, value in transition.items()
                    if key != "_order"
                }
        return None

    def device_state_at(self, device_id: str, at_ms: int) -> str:
        state = "up"
        for event in self.device_events.get(device_id, []):
            if event["at_ms"] <= at_ms < event["recovery_at_ms"]:
                state = "down"
        return state


def _safe_number(value: Any, default: Any = 0) -> int | float | Any:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return value
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return default


def _cause(
    code: str,
    error_code: str,
    message: str,
    **evidence: Any,
) -> dict[str, Any]:
    return {
        "code": code,
        "error_code": error_code,
        "message": message,
        "evidence": evidence,
    }


def _analyze_request(
    index: ProjectIndex, request: dict[str, Any], request_index: int
) -> RequestAnalysis:
    terminal_id = str(request.get("terminal_id", ""))
    terminal = index.terminal_by_id.get(terminal_id)
    terminal_check = index.terminal_checks.get(terminal_id)
    source_ip = terminal.get("static_ip") if terminal else None
    source_match = index.lpm(source_ip) if source_ip else LpmMatch(
        ip=None,
        subnet=None,
        candidates=[],
        basis="source terminal is missing",
    )
    dest_ip = request.get("destination_ip")
    destination_match = index.lpm(dest_ip)
    declared_id = str(request.get("destination_subnet_id", ""))
    declared_subnet = index.subnet_by_id.get(declared_id)
    selected_subnet = destination_match.subnet
    reference_errors: list[dict[str, Any]] = []
    phase = "PASS"
    cause = _cause("PASS", "OK", "request passes preflight checks")

    area_id = str(
        (terminal_check or {}).get("area_id")
        or request.get("area_id")
        or "UNKNOWN"
    )
    area = index.area_by_id.get(area_id, {})
    area_name = str(area.get("name", area_id))
    terminal_type_value = (
        (terminal_check or {}).get("terminal_type")
        or (terminal.get("terminal_type") if terminal else None)
    )
    terminal_type = str(terminal_type_value or "UNKNOWN")

    submitted_raw = _safe_number(request.get("submitted_ms"), default=None)
    if submitted_raw is None:
        reference_errors.append(
            index._error(
                "REQ_TIME_INVALID",
                f"requests[{request_index}].submitted_ms",
                "submitted_ms must be numeric",
                request_id=request.get("request_id"),
            )
        )
        submitted_ms = 0
    else:
        submitted_ms = int(submitted_raw)

    request_kb = _safe_number(request.get("request_kb"), default=0)
    response_kb = _safe_number(request.get("response_kb"), default=0)
    payload_kb = max(0.0, float(request_kb) + float(response_kb))
    profile_id = str(request.get("service_profile_id", ""))
    profile = index.profile_by_id.get(profile_id)
    deadline_override = _safe_number(request.get("deadline_ms"), default=None)
    deadline = (
        float(deadline_override)
        if deadline_override is not None
        else float(_safe_number((profile or {}).get("deadline_ms"), default=0))
    )
    if profile is None and deadline_override is None:
        reference_errors.append(
            index._error(
                "REQ_SERVICE_PROFILE_MISSING",
                f"requests[{request_index}].service_profile_id",
                "service profile is missing and no deadline_ms override is present",
                request_id=request.get("request_id"),
                value=profile_id,
            )
        )
    if deadline <= 0:
        reference_errors.append(
            index._error(
                "REQ_DEADLINE_INVALID",
                f"requests[{request_index}].deadline_ms",
                "deadline must be positive",
                request_id=request.get("request_id"),
                value=deadline,
            )
        )

    if terminal is None or terminal_check is None:
        reference_errors.append(
            index._error(
                "REQ_TERMINAL_MISSING",
                f"requests[{request_index}].terminal_id",
                "request terminal is not present in the terminal inventory",
                request_id=request.get("request_id"),
                value=terminal_id,
            )
        )
    elif not terminal_check["valid"]:
        first = terminal_check["_errors"][0]
        reference_errors.append(
            index._error(
                first["code"],
                first["field_path"],
                f"source terminal is invalid: {first['message']}",
                request_id=request.get("request_id"),
                terminal_id=terminal_id,
            )
        )
    elif source_match.subnet is None:
        reference_errors.append(
            index._error(
                "NO_SOURCE_SUBNET_MATCH",
                f"requests[{request_index}].terminal_id",
                "source address has no longest-prefix route match",
                request_id=request.get("request_id"),
                terminal_id=terminal_id,
            )
        )

    if terminal is not None and request.get("area_id") is not None:
        if str(request.get("area_id")) != str(terminal.get("area_id")):
            reference_errors.append(
                index._error(
                    "REQ_AREA_MISMATCH",
                    f"requests[{request_index}].area_id",
                    "request area does not match the source terminal area",
                    request_id=request.get("request_id"),
                    request_area_id=request.get("area_id"),
                    terminal_area_id=terminal.get("area_id"),
                )
            )

    if declared_subnet is None:
        reference_errors.append(
            index._error(
                "REQ_SUBNET_MISSING",
                f"requests[{request_index}].destination_subnet_id",
                "destination subnet reference is missing",
                request_id=request.get("request_id"),
                value=declared_id,
            )
        )

    if destination_match.ip is None:
        reference_errors.append(
            index._error(
                "REQ_DESTINATION_IP_INVALID",
                f"requests[{request_index}].destination_ip",
                "destination_ip is not a valid IPv4 address",
                request_id=request.get("request_id"),
                value=dest_ip,
            )
        )

    for subnet_name, subnet in (
        ("declared", declared_subnet),
        ("selected", selected_subnet),
    ):
        if subnet is None:
            continue
        egress_link_id = str(subnet.get("egress_link_id", ""))
        if egress_link_id not in index.link_by_id:
            reference_errors.append(
                index._error(
                    "REQ_LINK_MISSING",
                    f"subnets[{index.subnet_index_by_id[subnet.get('subnet_id')]}].egress_link_id"
                    if subnet.get("subnet_id") in index.subnet_index_by_id
                    else f"requests[{request_index}].destination_subnet_id",
                    f"{subnet_name} route egress link is missing from the topology",
                    request_id=request.get("request_id"),
                    subnet_id=subnet.get("subnet_id"),
                    value=egress_link_id,
                )
            )
        endpoint = str(subnet.get("endpoint_node_id", ""))
        if endpoint not in index.nodes:
            reference_errors.append(
                index._error(
                    "REQ_ENDPOINT_MISSING",
                    f"subnets[{index.subnet_index_by_id[subnet.get('subnet_id')]}].endpoint_node_id"
                    if subnet.get("subnet_id") in index.subnet_index_by_id
                    else f"requests[{request_index}].destination_subnet_id",
                    f"{subnet_name} route endpoint is missing from the topology",
                    request_id=request.get("request_id"),
                    subnet_id=subnet.get("subnet_id"),
                    value=endpoint,
                )
            )

    if (
        terminal_check is not None
        and terminal_check["valid"]
        and source_match.subnet is not None
    ):
        source_subnet = source_match.subnet
        source_egress = str(source_subnet.get("egress_link_id", ""))
        source_endpoint = str(source_subnet.get("endpoint_node_id", ""))
        if source_egress not in index.link_by_id:
            reference_errors.append(
                index._error(
                    "REQ_LINK_MISSING",
                    f"subnets[{index.subnet_index_by_id[source_subnet.get('subnet_id')]}].egress_link_id"
                    if source_subnet.get("subnet_id")
                    in index.subnet_index_by_id
                    else f"requests[{request_index}].terminal_id",
                    "source LPM route egress link is missing from the topology",
                    request_id=request.get("request_id"),
                    subnet_id=source_subnet.get("subnet_id"),
                    value=source_egress,
                )
            )
        if source_endpoint not in index.nodes:
            reference_errors.append(
                index._error(
                    "REQ_ENDPOINT_MISSING",
                    f"subnets[{index.subnet_index_by_id[source_subnet.get('subnet_id')]}].endpoint_node_id"
                    if source_subnet.get("subnet_id")
                    in index.subnet_index_by_id
                    else f"requests[{request_index}].terminal_id",
                    "source LPM route endpoint is missing from the topology",
                    request_id=request.get("request_id"),
                    subnet_id=source_subnet.get("subnet_id"),
                    value=source_endpoint,
                )
            )

    if reference_errors:
        phase = "CONFIG_ERROR"
        first = reference_errors[0]
        cause = _cause(
            "CONFIG_ERROR",
            first["code"],
            first["message"],
            field_path=first["field_path"],
            **first["evidence"],
        )
    elif (
        declared_subnet is not None
        and selected_subnet is not None
        and declared_subnet.get("subnet_id")
        != selected_subnet.get("subnet_id")
    ):
        phase = "NO_ROUTE"
        cause = _cause(
            "NO_ROUTE",
            "PREFIX_NEXT_HOP_MISMATCH",
            "longest-prefix route selects a different next hop than the declared subnet",
            declared_subnet_id=declared_subnet.get("subnet_id"),
            declared_cidr=declared_subnet.get("cidr"),
            declared_next_hop=declared_subnet.get("next_hop"),
            selected_subnet_id=selected_subnet.get("subnet_id"),
            selected_cidr=selected_subnet.get("cidr"),
            selected_next_hop=selected_subnet.get("next_hop"),
            selected_prefix_length=destination_match.prefix_length,
            basis=destination_match.basis,
        )
    elif destination_match.ip is not None and selected_subnet is None:
        phase = "NO_ROUTE"
        cause = _cause(
            "NO_ROUTE",
            "NO_MATCHING_ROUTE",
            "destination address has no longest-prefix route match",
            destination_ip=dest_ip,
            basis=destination_match.basis,
        )

    path_link_ids: list[str] = []
    path_node_ids: list[str] = []
    if phase == "PASS" and selected_subnet is not None and terminal is not None:
        endpoint = str(selected_subnet.get("endpoint_node_id", ""))
        path = index.find_path(terminal_id, endpoint)
        if path is None:
            phase = "NO_ROUTE"
            cause = _cause(
                "NO_ROUTE",
                "TOPOLOGY_NO_PATH",
                "no topology path exists from source terminal to selected route endpoint",
                terminal_id=terminal_id,
                endpoint_node_id=endpoint,
                selected_subnet_id=selected_subnet.get("subnet_id"),
            )
        else:
            path_link_ids, path_node_ids = path
            if not path_link_ids:
                phase = "NO_ROUTE"
                cause = _cause(
                    "NO_ROUTE",
                    "TOPOLOGY_NO_PATH",
                    "selected route endpoint is not connected by any link segment",
                    terminal_id=terminal_id,
                    endpoint_node_id=endpoint,
                )

    return RequestAnalysis(
        index=request_index,
        request=request,
        terminal_check=terminal_check,
        source_match=source_match,
        destination_match=destination_match,
        declared_subnet=declared_subnet,
        selected_subnet=selected_subnet,
        reference_errors=reference_errors,
        phase=phase,
        cause=cause,
        path_link_ids=list(path_link_ids),
        path_node_ids=list(path_node_ids),
        area_id=area_id,
        area_name=area_name,
        terminal_type=terminal_type,
        deadline_ms=round(deadline, 3),
        submitted_ms=submitted_ms,
        payload_kb=payload_kb,
    )


def _build_queue_profile(
    index: ProjectIndex, analyses: list[RequestAnalysis]
) -> dict[str, list[int]]:
    profile: dict[str, list[int]] = defaultdict(list)
    for analysis in analyses:
        if analysis.phase != "PASS":
            continue
        for link_id in set(analysis.path_link_ids):
            profile[link_id].append(analysis.submitted_ms)
    for link_id in profile:
        profile[link_id].sort()
    return profile


def _compute_result(
    index: ProjectIndex,
    analysis: RequestAnalysis,
    timeline: Timeline,
    queue_profile: dict[str, list[int]],
    context_timeline: Timeline | None = None,
) -> dict[str, Any]:
    context_timeline = context_timeline or timeline
    request = analysis.request
    request_id = str(request.get("request_id", ""))
    match = analysis.match_dict()
    base_result: dict[str, Any] = {
        "request_id": request_id,
        "terminal_id": request.get("terminal_id"),
        "area_id": analysis.area_id,
        "area_name": analysis.area_name,
        "terminal_type": analysis.terminal_type,
        "service_profile_id": request.get("service_profile_id"),
        "submitted_ms": analysis.submitted_ms,
        "deadline_ms": analysis.deadline_ms,
        "destination_ip": request.get("destination_ip"),
        "destination_subnet_id": request.get("destination_subnet_id"),
        "match": match,
        "reference_errors": analysis.reference_errors,
        "result_status": "FAIL",
        "sla_met": False,
        "exceeds_limit": True,
        "attribution": analysis.cause["code"],
        "primary_cause": analysis.cause,
        "unique_main_cause": True,
        "path_link_ids": [],
        "path_node_ids": [],
        "segments": [],
        "latency": {
            "end_to_end_ms": None,
            "queue_ms": None,
            "transmission_ms": None,
            "propagation_ms": None,
        },
    }
    if analysis.phase != "PASS":
        return base_result

    payload_mb = analysis.payload_kb * 1024 * 8 / 1_000_000
    total_queue = 0.0
    total_transmission = 0.0
    total_propagation = 0.0
    total_ms = 0.0
    blocked = False
    outage_evidence: dict[str, Any] | None = None
    segments: list[dict[str, Any]] = []
    timing_policy = index.project.get("timing_policy", {})
    queue_window_ms = int(
        _safe_number(timing_policy.get("queue_window_ms"), default=750)
    )
    round_digits = int(
        _safe_number(timing_policy.get("latency_round_digits"), default=3)
    )

    for ordinal, link_id in enumerate(analysis.path_link_ids, start=1):
        link = index.link_by_id.get(link_id)
        if link is None:
            blocked = True
            outage_evidence = outage_evidence or {
                "link_id": link_id,
                "reason": "path link is absent from topology",
            }
            segments.append(
                {
                    "ordinal": ordinal,
                    "link_id": link_id,
                    "state_at_request": "missing",
                    "available": False,
                    "blocked_by_prior_outage": False,
                    "referenced": False,
                }
            )
            continue
        state, previous = timeline.state_at(link_id, analysis.submitted_ms)
        next_transition = context_timeline.next_transition(
            link_id, analysis.submitted_ms
        )
        prior_transitions = [
            item
            for item in context_timeline.transitions_for(link_id)
            if item["at_ms"] <= analysis.submitted_ms
        ]
        available = state == "up" and not blocked
        blocked_by_prior = blocked and state == "up"
        queue_ms: float | None = None
        transmission_ms: float | None = None
        propagation_ms: float | None = None
        segment_total_ms: float | None = None
        queue_depth: int | None = None
        if available:
            times = queue_profile.get(link_id, [])
            left = bisect.bisect_left(
                times, analysis.submitted_ms - queue_window_ms
            )
            right = bisect.bisect_right(times, analysis.submitted_ms)
            queue_depth = right - left
            base_queue = float(
                _safe_number(link.get("base_queue_ms"), default=0)
            )
            queue_per_mb = float(
                _safe_number(link.get("queue_per_mb_ms"), default=0)
            )
            bandwidth = float(
                _safe_number(link.get("bandwidth_mbps"), default=0)
            )
            total_bits = analysis.payload_kb * 1024 * 8
            queue_ms = round(
                base_queue + queue_per_mb * payload_mb * queue_depth,
                round_digits,
            )
            transmission_ms = (
                round(total_bits / (bandwidth * 1000), round_digits)
                if bandwidth > 0
                else 0.0
            )
            propagation_ms = round(
                float(_safe_number(link.get("propagation_ms"), default=0)),
                round_digits,
            )
            segment_total_ms = round(
                queue_ms + transmission_ms + propagation_ms, round_digits
            )
            if not blocked:
                total_queue += queue_ms
                total_transmission += transmission_ms
                total_propagation += propagation_ms
                total_ms += segment_total_ms
        if state != "up" and outage_evidence is None:
            outage_evidence = {
                "link_id": link_id,
                "state_at_request": state,
                "last_event": previous,
                "next_event": next_transition,
            }
        a_node = str(link.get("a_node_id", ""))
        b_node = str(link.get("b_node_id", ""))
        segments.append(
            {
                "ordinal": ordinal,
                "link_id": link_id,
                "segment_id": link.get("segment_id"),
                "a_node_id": a_node,
                "a_port": link.get("a_port"),
                "b_node_id": b_node,
                "b_port": link.get("b_port"),
                "bandwidth_mbps": link.get("bandwidth_mbps"),
                "state_at_request": state,
                "available": available,
                "blocked_by_prior_outage": blocked_by_prior,
                "referenced": True,
                "a_device_state": timeline.device_state_at(
                    a_node, analysis.submitted_ms
                ),
                "b_device_state": timeline.device_state_at(
                    b_node, analysis.submitted_ms
                ),
                "last_transition": previous,
                "next_transition": next_transition,
                "state_changes_before_request": prior_transitions,
                "queue_window_ms": queue_window_ms,
                "queue_depth": queue_depth,
                "queue_ms": queue_ms,
                "transmission_ms": transmission_ms,
                "propagation_ms": propagation_ms,
                "segment_total_ms": segment_total_ms,
            }
        )
        if state != "up":
            blocked = True

    if blocked and outage_evidence is not None:
        cause = _cause(
            "UNREACHABLE",
            "LINK_OUTAGE",
            "source-to-destination path contains an unavailable link segment",
            **outage_evidence,
        )
        end_to_end = None
    else:
        end_to_end = round(total_ms, round_digits)
        if end_to_end > analysis.deadline_ms:
            cause = _cause(
                "QUEUE_TIMEOUT",
                "SLA_LATENCY_EXCEEDED",
                "path is reachable but queue-inclusive end-to-end latency exceeds the business deadline",
                measured_ms=end_to_end,
                deadline_ms=analysis.deadline_ms,
                deficit_ms=round(end_to_end - analysis.deadline_ms, round_digits),
                queue_ms=round(total_queue, round_digits),
                transmission_ms=round(total_transmission, round_digits),
                propagation_ms=round(total_propagation, round_digits),
            )
        else:
            cause = _cause(
                "PASS",
                "OK",
                "path is reachable and within the business deadline",
                measured_ms=end_to_end,
                deadline_ms=analysis.deadline_ms,
            )

    passed = cause["code"] == "PASS"
    base_result.update(
        {
            "result_status": "PASS" if passed else "FAIL",
            "sla_met": passed,
            "exceeds_limit": not passed,
            "attribution": cause["code"],
            "primary_cause": cause,
            "path_link_ids": list(analysis.path_link_ids),
            "path_node_ids": list(analysis.path_node_ids),
            "segments": segments,
            "latency": {
                "end_to_end_ms": end_to_end,
                "queue_ms": round(total_queue, round_digits),
                "transmission_ms": round(total_transmission, round_digits),
                "propagation_ms": round(total_propagation, round_digits),
            },
        }
    )
    return base_result


def _segment_signature(result: dict[str, Any]) -> list[dict[str, Any]]:
    keys = (
        "ordinal",
        "link_id",
        "state_at_request",
        "available",
        "blocked_by_prior_outage",
        "queue_ms",
        "transmission_ms",
        "propagation_ms",
        "segment_total_ms",
    )
    return [
        {key: segment.get(key) for key in keys}
        for segment in result.get("segments", [])
    ]


def _diff_values(
    left: Any, right: Any, path: str = ""
) -> list[str]:
    if type(left) is not type(right):
        return [f"{path or '$'}: type {type(left).__name__} != {type(right).__name__}"]
    if isinstance(left, dict):
        differences: list[str] = []
        for key in sorted(set(left) | set(right)):
            child = f"{path}.{key}" if path else key
            if key not in left or key not in right:
                differences.append(f"{child}: missing on one side")
            else:
                differences.extend(_diff_values(left[key], right[key], child))
            if len(differences) >= 20:
                break
        return differences
    if isinstance(left, list):
        if len(left) != len(right):
            return [f"{path}: list length {len(left)} != {len(right)}"]
        differences = []
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            differences.extend(
                _diff_values(left_item, right_item, f"{path}[{index}]")
            )
            if len(differences) >= 20:
                break
        return differences
    if left != right:
        return [f"{path}: {left!r} != {right!r}"]
    return []


def _aggregate(results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    by_cell: dict[tuple[str, str], dict[str, Any]] = {}
    by_area: dict[str, dict[str, Any]] = {}
    totals = {
        "request_count": 0,
        "pass_count": 0,
        "fail_count": 0,
        "pass_rate": 0.0,
        "attribution_counts": {cause: 0 for cause in CAUSES},
        "segment_detail_count": 0,
        "latency_sum_ms": 0.0,
        "evaluated_latency_count": 0,
        "mean_latency_ms": None,
    }

    def ensure_cell(area_id: str, area_name: str, terminal_type: str) -> dict[str, Any]:
        key = (area_id, terminal_type)
        if key not in by_cell:
            by_cell[key] = {
                "area_id": area_id,
                "area_name": area_name,
                "terminal_type": terminal_type,
                "request_count": 0,
                "pass_count": 0,
                "fail_count": 0,
                "pass_rate": 0.0,
                "attribution_counts": {cause: 0 for cause in CAUSES},
                "segment_detail_count": 0,
                "latency_sum_ms": 0.0,
                "evaluated_latency_count": 0,
                "mean_latency_ms": None,
            }
        return by_cell[key]

    def add(record: dict[str, Any], result: dict[str, Any]) -> None:
        record["request_count"] += 1
        passed = bool(result.get("sla_met"))
        record["pass_count"] += int(passed)
        record["fail_count"] += int(not passed)
        attribution = str(result.get("attribution", "CONFIG_ERROR"))
        record["attribution_counts"][attribution] = (
            record["attribution_counts"].get(attribution, 0) + 1
        )
        record["segment_detail_count"] += len(result.get("segments", []))
        latency = result.get("latency", {}).get("end_to_end_ms")
        if latency is not None:
            record["latency_sum_ms"] += float(latency)
            record["evaluated_latency_count"] += 1

    for result in sorted(results.values(), key=lambda item: item["request_id"]):
        area_id = str(result.get("area_id") or "UNKNOWN")
        area_name = str(result.get("area_name") or area_id)
        terminal_type = str(result.get("terminal_type") or "UNKNOWN")
        cell = ensure_cell(area_id, area_name, terminal_type)
        if area_id not in by_area:
            by_area[area_id] = {
                "area_id": area_id,
                "area_name": area_name,
                "request_count": 0,
                "pass_count": 0,
                "fail_count": 0,
                "pass_rate": 0.0,
                "attribution_counts": {cause: 0 for cause in CAUSES},
                "segment_detail_count": 0,
                "latency_sum_ms": 0.0,
                "evaluated_latency_count": 0,
                "mean_latency_ms": None,
            }
        add(cell, result)
        add(by_area[area_id], result)
        add(totals, result)

    def finalize(record: dict[str, Any]) -> dict[str, Any]:
        count = record["request_count"]
        record["pass_rate"] = (
            round(record["pass_count"] / count, 6) if count else 0.0
        )
        evaluated = record["evaluated_latency_count"]
        record["mean_latency_ms"] = (
            round(record["latency_sum_ms"] / evaluated, 3)
            if evaluated
            else None
        )
        return record

    cells = [
        finalize(by_cell[key])
        for key in sorted(by_cell, key=lambda key: (key[0], key[1]))
    ]
    areas = [
        finalize(by_area[key]) for key in sorted(by_area)
    ]
    finalize(totals)
    return {
        "by_area_terminal_type": cells,
        "by_area": areas,
        "totals": totals,
    }


def _reconcile(
    results: dict[str, dict[str, Any]], aggregates: dict[str, Any]
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    total = aggregates["totals"]
    checks.append(
        {
            "check": "request_detail_count",
            "expected": len(results),
            "actual": total["request_count"],
            "ok": len(results) == total["request_count"],
        }
    )
    cell_count = sum(
        cell["request_count"] for cell in aggregates["by_area_terminal_type"]
    )
    checks.append(
        {
            "check": "area_terminal_type_count_sum",
            "expected": len(results),
            "actual": cell_count,
            "ok": cell_count == len(results),
        }
    )
    area_count = sum(cell["request_count"] for cell in aggregates["by_area"])
    checks.append(
        {
            "check": "area_count_sum",
            "expected": len(results),
            "actual": area_count,
            "ok": area_count == len(results),
        }
    )
    attribution_sum = sum(total["attribution_counts"].values())
    checks.append(
        {
            "check": "attribution_sum",
            "expected": len(results),
            "actual": attribution_sum,
            "ok": attribution_sum == len(results),
        }
    )
    actual_segments = sum(len(result.get("segments", [])) for result in results.values())
    checks.append(
        {
            "check": "segment_detail_count",
            "expected": actual_segments,
            "actual": total["segment_detail_count"],
            "ok": actual_segments == total["segment_detail_count"],
        }
    )
    cell_checks = []
    for cell in aggregates["by_area_terminal_type"]:
        attribution_cell_sum = sum(cell["attribution_counts"].values())
        cell_checks.append(
            {
                "area_id": cell["area_id"],
                "terminal_type": cell["terminal_type"],
                "request_count": cell["request_count"],
                "attribution_sum": attribution_cell_sum,
                "ok": attribution_cell_sum == cell["request_count"],
            }
        )
    checks.append(
        {
            "check": "per_cell_attribution_sum",
            "expected": True,
            "actual": all(item["ok"] for item in cell_checks),
            "ok": all(item["ok"] for item in cell_checks),
        }
    )
    return {
        "ok": all(check["ok"] for check in checks),
        "checks": checks,
        "cell_checks": cell_checks,
    }


def _event_impact(
    index: ProjectIndex,
    analyses: list[RequestAnalysis],
    boundary: dict[str, Any],
) -> dict[str, Any]:
    affected_links = set(boundary["affected_link_ids"])
    candidate_analyses = [
        analysis
        for analysis in analyses
        if analysis.phase == "PASS"
        and affected_links.intersection(analysis.path_link_ids)
    ]
    recalculated = [
        analysis
        for analysis in candidate_analyses
        if analysis.submitted_ms >= boundary["at_ms"]
    ]
    terminals: set[str] = set()
    subnets: set[str] = set()
    for link_id in affected_links:
        link = index.link_by_id.get(link_id, {})
        for node_id in (link.get("a_node_id"), link.get("b_node_id")):
            if node_id in index.terminal_by_id:
                terminals.add(str(node_id))
                match = index.terminal_checks.get(str(node_id), {}).get(
                    "source_match"
                )
                if match is not None and match.subnet_id:
                    subnets.add(str(match.subnet_id))
    for analysis in candidate_analyses:
        terminals.add(str(analysis.request.get("terminal_id", "")))
        if analysis.source_match.subnet_id:
            subnets.add(str(analysis.source_match.subnet_id))
        for subnet in (analysis.declared_subnet, analysis.selected_subnet):
            if subnet is not None and subnet.get("subnet_id"):
                subnets.add(str(subnet["subnet_id"]))
    for subnet in index.route_table:
        if subnet.get("egress_link_id") in affected_links:
            subnets.add(str(subnet.get("subnet_id")))
    candidate_ids = sorted(
        str(analysis.request.get("request_id", ""))
        for analysis in candidate_analyses
    )
    recalculated_ids = sorted(
        str(analysis.request.get("request_id", ""))
        for analysis in recalculated
    )
    return {
        "boundary_id": boundary["boundary_id"],
        "source_event_id": boundary["source_event_id"],
        "phase": boundary["phase"],
        "at_ms": boundary["at_ms"],
        "target_id": boundary["target_id"],
        "affected_link_ids": sorted(affected_links),
        "affected_terminal_ids": sorted(item for item in terminals if item),
        "affected_subnet_ids": sorted(item for item in subnets if item),
        "candidate_request_ids": candidate_ids,
        "recalculated_request_ids": recalculated_ids,
        "recalculated_request_count": len(recalculated_ids),
    }


def _incremental_replay(
    index: ProjectIndex,
    analyses: list[RequestAnalysis],
    queue_profile: dict[str, list[int]],
    full_timeline: Timeline,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    empty_timeline = Timeline(index, enabled=False)
    cache: dict[str, dict[str, Any]] = {}
    for analysis in analyses:
        result = _compute_result(
            index,
            analysis,
            empty_timeline,
            queue_profile,
            context_timeline=full_timeline,
        )
        cache[str(result["request_id"])] = result
    runs: list[dict[str, Any]] = []
    recalculated_total = 0
    for boundary in full_timeline.boundaries:
        impact = _event_impact(index, analyses, boundary)
        for request_id in impact["recalculated_request_ids"]:
            request_index = index.request_index_by_id[request_id]
            analysis = analyses[request_index]
            cache[request_id] = _compute_result(
                index,
                analysis,
                full_timeline,
                queue_profile,
                context_timeline=full_timeline,
            )
        recalculated_total += impact["recalculated_request_count"]
        impact["cumulative_recalculation_operations"] = recalculated_total
        runs.append(impact)
    return cache, {
        "event_runs": runs,
        "recalculated_request_operations": recalculated_total,
        "state_source": "single Timeline.state_at(link_id, submitted_ms) resolver",
        "timeline_fingerprint": full_timeline.fingerprint,
    }


def _consistency_report(
    full_results: dict[str, dict[str, Any]],
    incremental_results: dict[str, dict[str, Any]],
    full_aggregates: dict[str, Any],
    incremental_aggregates: dict[str, Any],
    replay: dict[str, Any],
) -> dict[str, Any]:
    differences: list[dict[str, Any]] = []
    all_ids = sorted(set(full_results) | set(incremental_results))
    for request_id in all_ids:
        if request_id not in full_results:
            differences.append(
                {"request_id": request_id, "fields": ["missing from full results"]}
            )
            continue
        if request_id not in incremental_results:
            differences.append(
                {
                    "request_id": request_id,
                    "fields": ["missing from incremental results"],
                }
            )
            continue
        fields = _diff_values(
            full_results[request_id], incremental_results[request_id]
        )
        if fields:
            differences.append({"request_id": request_id, "fields": fields})
    aggregate_differences = _diff_values(
        full_aggregates, incremental_aggregates, "aggregates"
    )
    full_segments = sum(
        len(result.get("segments", [])) for result in full_results.values()
    )
    incremental_segments = sum(
        len(result.get("segments", []))
        for result in incremental_results.values()
    )
    return {
        "consistent": not differences and not aggregate_differences,
        "request_count": len(full_results),
        "difference_count": len(differences),
        "differences": differences,
        "full_segment_detail_count": full_segments,
        "incremental_segment_detail_count": incremental_segments,
        "aggregate_consistent": not aggregate_differences,
        "aggregate_differences": aggregate_differences,
        **replay,
    }


def _topology_snapshot(index: ProjectIndex) -> dict[str, Any]:
    nodes = []
    for terminal_id in sorted(index.terminal_by_id):
        terminal = index.terminal_by_id[terminal_id]
        nodes.append(
            {
                "node_id": terminal_id,
                "node_kind": "terminal",
                "terminal_type": terminal.get("terminal_type"),
                "area_id": terminal.get("area_id"),
            }
        )
    for device_id in sorted(index.device_by_id):
        device = index.device_by_id[device_id]
        nodes.append(
            {
                "node_id": device_id,
                "node_kind": device.get("kind"),
                "terminal_type": None,
                "area_id": device.get("area_id"),
            }
        )
    links = []
    for link in index.links:
        link_id = str(link.get("link_id", ""))
        a_node = str(link.get("a_node_id", ""))
        b_node = str(link.get("b_node_id", ""))
        links.append(
            {
                "link_id": link_id,
                "segment_id": link.get("segment_id"),
                "a_node_id": a_node,
                "a_port": link.get("a_port"),
                "b_node_id": b_node,
                "b_port": link.get("b_port"),
                "medium": link.get("medium"),
                "bandwidth_mbps": link.get("bandwidth_mbps"),
                "propagation_ms": link.get("propagation_ms"),
                "base_queue_ms": link.get("base_queue_ms"),
                "queue_per_mb_ms": link.get("queue_per_mb_ms"),
                "valid": (
                    a_node in index.nodes
                    and b_node in index.nodes
                    and a_node != b_node
                    and bool(link.get("a_port"))
                    and bool(link.get("b_port"))
                ),
            }
        )
    links.sort(key=lambda item: item["link_id"])
    return {
        "node_count": len(nodes),
        "link_count": len(links),
        "nodes": nodes,
        "links": links,
        "validation": {
            "all_link_endpoints_known": all(
                item["valid"] for item in links
            ),
            "all_terminals_attached": all(
                str(terminal.get("access_link_id", "")) in index.link_by_id
                for terminal in index.terminals
            ),
        },
    }


def evaluate_project(project: dict[str, Any]) -> dict[str, Any]:
    index = ProjectIndex(project)
    expected_fingerprint = project.get("fingerprint")
    if expected_fingerprint is not None:
        actual_fingerprint = project_fingerprint(project)
        if expected_fingerprint != actual_fingerprint:
            index.project_errors.append(
                ProjectIndex._error(
                    "PROJECT_FINGERPRINT_MISMATCH",
                    "fingerprint",
                    "project fingerprint does not match canonical project content",
                    expected=expected_fingerprint,
                    actual=actual_fingerprint,
                )
            )
    full_timeline = Timeline(index, enabled=True)
    analyses = [
        _analyze_request(index, request, request_index)
        for request_index, request in enumerate(index.requests)
    ]
    queue_profile = _build_queue_profile(index, analyses)
    full_results: dict[str, dict[str, Any]] = {}
    for analysis in analyses:
        result = _compute_result(
            index, analysis, full_timeline, queue_profile
        )
        full_results[str(result["request_id"])] = result
    incremental_results, replay = _incremental_replay(
        index, analyses, queue_profile, full_timeline
    )
    full_aggregates = _aggregate(full_results)
    incremental_aggregates = _aggregate(incremental_results)
    reconciliation = _reconcile(full_results, full_aggregates)
    consistency = _consistency_report(
        full_results,
        incremental_results,
        full_aggregates,
        incremental_aggregates,
        replay,
    )
    consistency["aggregate_reconciliation"] = reconciliation
    consistency["incremental_aggregates_match_full"] = (
        incremental_aggregates == full_aggregates
    )
    timeout_list = [
        {
            "request_id": result["request_id"],
            "terminal_id": result["terminal_id"],
            "area_id": result["area_id"],
            "terminal_type": result["terminal_type"],
            "attribution": result["attribution"],
            "error_code": result["primary_cause"]["error_code"],
            "message": result["primary_cause"]["message"],
            "submitted_ms": result["submitted_ms"],
            "deadline_ms": result["deadline_ms"],
        }
        for result in sorted(
            full_results.values(), key=lambda item: item["request_id"]
        )
        if result["exceeds_limit"]
    ]
    terminal_assignments = index.terminal_assignment_list()
    project_errors = sorted(
        index.project_errors + full_timeline.errors,
        key=lambda item: (item.get("field_path", ""), item.get("code", "")),
    )
    attribution_counts = full_aggregates["totals"]["attribution_counts"]
    report = {
        "schema_version": "1.0",
        "policy_version": project.get("policy_version"),
        "project": {
            "project_id": project.get("project_id"),
            "seed": project.get("seed"),
            "fingerprint": project.get("fingerprint"),
            "route_algorithm": "IPv4 longest-prefix match; prefix length desc, subnet_id as deterministic tie-break",
            "unique_attribution_order": [
                "CONFIG_ERROR",
                "NO_ROUTE",
                "UNREACHABLE",
                "QUEUE_TIMEOUT",
            ],
        },
        "summary": {
            "request_count": len(full_results),
            "pass_count": full_aggregates["totals"]["pass_count"],
            "fail_count": full_aggregates["totals"]["fail_count"],
            "pass_rate": full_aggregates["totals"]["pass_rate"],
            "attribution_counts": attribution_counts,
            "terminal_count": len(terminal_assignments),
            "invalid_terminal_count": sum(
                1 for item in terminal_assignments if not item["valid"]
            ),
            "terminal_error_count": len(index._terminal_errors),
            "timeout_count": len(timeout_list),
            "segment_detail_count": full_aggregates["totals"][
                "segment_detail_count"
            ],
            "project_error_count": len(project_errors),
            "incremental_consistent": consistency["consistent"],
            "aggregate_reconciled": reconciliation["ok"],
        },
        "project_errors": project_errors,
        "timeline": {
            "fingerprint": full_timeline.fingerprint,
            "events": index.events,
            "boundaries": full_timeline.boundaries,
        },
        "topology": _topology_snapshot(index),
        "request_validation": {
            "missing_reference_request_ids": [
                result["request_id"]
                for result in sorted(
                    full_results.values(), key=lambda item: item["request_id"]
                )
                if result["reference_errors"]
            ],
            "aborted_without_latency_request_ids": [
                result["request_id"]
                for result in sorted(
                    full_results.values(), key=lambda item: item["request_id"]
                )
                if result["reference_errors"]
                or (not result["segments"] and not result["sla_met"])
            ],
        },
        "terminal_errors": index._terminal_errors,
        "terminal_assignments": terminal_assignments,
        "requests": [
            full_results[request_id] for request_id in sorted(full_results)
        ],
        "timeout_list": timeout_list,
        "aggregates": full_aggregates,
        "reconciliation": reconciliation,
        "incremental_consistency": consistency,
    }
    return report
