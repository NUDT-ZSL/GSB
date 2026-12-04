"""救援隧道工程装载、校验与 E_LOAD 错误隔离。"""

from __future__ import annotations

import json
import ipaddress
from pathlib import Path
from typing import Any, Iterable

from .ipv6 import IPv6ParseError, normalize_ipv6_prefix
from .model import (
    E_LOAD,
    ENCAPSULATION_OVERHEAD,
    EngineeringData,
    Gateway,
    Link,
    LinkEvent,
    LinkInterval,
    LoadError,
    Policy,
    Relay,
    Request,
    Team,
    Terminal,
)


def _as_int(value: Any, default: int | None = None) -> int | None:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


class _ErrorSink:
    def __init__(self) -> None:
        self.errors: list[LoadError] = []
        self._seen: set[tuple[str, str, str, str | None]] = set()

    def add(
        self,
        terminal_id: str,
        field_path: str,
        message: str,
        request_id: str | None = None,
        source: str = "",
    ) -> None:
        key = (terminal_id, field_path, message, request_id)
        if key in self._seen:
            return
        self._seen.add(key)
        self.errors.append(
            LoadError(
                terminal_id=terminal_id,
                field_path=field_path,
                message=message,
                request_id=request_id,
                source=source,
                code=E_LOAD,
            )
        )


def _load_json(source: str | Path | dict[str, Any]) -> tuple[dict[str, Any], str]:
    if isinstance(source, dict):
        return source, "<memory>"
    path = Path(source)
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("工程文件顶层必须是 JSON 对象")
    return payload, str(path)


def _path_link_ids(
    gateway_id: str | None,
    relays: Iterable[str],
    dispatch_id: str,
    links: dict[str, Link],
) -> list[str]:
    if not gateway_id:
        return []
    nodes = [gateway_id] + list(relays) + [dispatch_id]
    result: list[str] = []
    for left, right in zip(nodes, nodes[1:]):
        found = next(
            (
                link.link_id
                for link in links.values()
                if link.from_node == left and link.to_node == right
            ),
            None,
        )
        if found:
            result.append(found)
    return result


def _has_full_route(
    gateway_id: str | None,
    relays: list[str],
    dispatch_id: str,
    links: dict[str, Link],
) -> tuple[bool, str | None]:
    if not gateway_id:
        return False, "缺少入口网关"
    nodes = [gateway_id] + relays + [dispatch_id]
    for index, (left, right) in enumerate(zip(nodes, nodes[1:])):
        if not any(
            link.from_node == left and link.to_node == right
            for link in links.values()
        ):
            return False, f"缺少拓扑链路 {left} -> {right} (段序号 {index})"
    return True, None


def load_engineering(
    source: str | Path | dict[str, Any],
) -> EngineeringData:
    """装载工程并返回隔离后的运行数据。

    错误终端保留在 ``terminals`` 中供诊断列表展示，但会列入
    ``excluded_terminals``，其请求不会进入匹配、仿真、账目或运行期诊断。
    """

    raw, source_path = _load_json(source)
    sink = _ErrorSink()
    excluded: set[str] = set()

    teams: dict[str, Team] = {}
    for index, item in enumerate(raw.get("teams", [])):
        if not isinstance(item, dict):
            continue
        code = str(item.get("code", "")).strip()
        priority = _as_int(item.get("priority"))
        if not code or priority is None:
            continue
        teams[code] = Team(
            code=code,
            name=str(item.get("name", code)),
            priority=priority,
        )

    terminals: dict[str, Terminal] = {}
    for index, item in enumerate(raw.get("terminals", [])):
        if not isinstance(item, dict):
            continue
        terminal_id = str(item.get("terminal_id", "")).strip()
        field_base = f"terminals[{index}]"
        if not terminal_id:
            sink.add("*", f"{field_base}.terminal_id", "终端标识为空")
            continue
        if terminal_id in terminals:
            sink.add(terminal_id, f"{field_base}.terminal_id", "终端标识重复")
            excluded.add(terminal_id)
            continue
        team = str(item.get("team", "")).strip()
        try:
            normalized = normalize_ipv6_prefix(item.get("ipv6"), 128)
        except IPv6ParseError as exc:
            sink.add(terminal_id, f"{field_base}.ipv6", str(exc))
            terminals[terminal_id] = Terminal(
                terminal_id=terminal_id,
                team=team,
                original_address=str(item.get("ipv6", "")),
                normalized=normalize_ipv6_prefix("::", 128),
                valid=False,
            )
            excluded.add(terminal_id)
            continue
        if team not in teams:
            sink.add(terminal_id, f"{field_base}.team", f"未知救援队: {team}")
            excluded.add(terminal_id)
        terminals[terminal_id] = Terminal(
            terminal_id=terminal_id,
            team=team,
            original_address=str(item.get("ipv6", "")),
            normalized=normalized,
            valid=team in teams,
        )

    dispatch_id = ""
    topology = raw.get("topology", {})
    if isinstance(topology, dict):
        dispatch = topology.get("dispatch_center", {})
        if isinstance(dispatch, dict):
            dispatch_id = str(dispatch.get("node_id", "")).strip()
            if not dispatch_id:
                sink.add("*", "topology.dispatch_center.node_id", "调度中心节点标识为空")
    if not dispatch_id:
        dispatch_id = "DC"

    gateways: dict[str, Gateway] = {}
    invalid_gateway_ids: set[str] = set()
    for index, item in enumerate(topology.get("gateways", []) if isinstance(topology, dict) else []):
        if not isinstance(item, dict):
            continue
        gateway_id = str(item.get("gateway_id", "")).strip()
        path = f"topology.gateways[{index}]"
        if not gateway_id:
            sink.add("*", f"{path}.gateway_id", "网关标识为空")
            continue
        if gateway_id in gateways or gateway_id in invalid_gateway_ids:
            sink.add("*", f"{path}.gateway_id", "网关标识重复")
            invalid_gateway_ids.add(gateway_id)
            gateways.pop(gateway_id, None)
            continue
        team = str(item.get("team", "")).strip()
        try:
            normalized = normalize_ipv6_prefix(item.get("ipv6"), 128)
        except IPv6ParseError as exc:
            sink.add("*", f"{path}.ipv6", str(exc))
            invalid_gateway_ids.add(gateway_id)
            continue
        gateways[gateway_id] = Gateway(
            gateway_id=gateway_id,
            team=team,
            original_address=str(item.get("ipv6", "")),
            normalized=normalized,
        )

    relays: dict[str, Relay] = {}
    invalid_relay_ids: set[str] = set()
    for index, item in enumerate(topology.get("relays", []) if isinstance(topology, dict) else []):
        if not isinstance(item, dict):
            continue
        relay_id = str(item.get("relay_id", "")).strip()
        path = f"topology.relays[{index}]"
        if not relay_id:
            sink.add("*", f"{path}.relay_id", "中继标识为空")
            continue
        if relay_id in relays or relay_id in invalid_relay_ids:
            sink.add("*", f"{path}.relay_id", "中继标识重复")
            invalid_relay_ids.add(relay_id)
            relays.pop(relay_id, None)
            continue
        relays[relay_id] = Relay(
            relay_id=relay_id,
            team=str(item.get("team", "")).strip(),
        )

    links: dict[str, Link] = {}
    invalid_link_ids: set[str] = set()
    known_nodes = set(gateways) | set(relays) | {dispatch_id}
    for index, item in enumerate(topology.get("links", []) if isinstance(topology, dict) else []):
        if not isinstance(item, dict):
            continue
        link_id = str(item.get("link_id", "")).strip()
        path = f"topology.links[{index}]"
        if not link_id:
            sink.add("*", f"{path}.link_id", "链路标识为空")
            continue
        if link_id in links or link_id in invalid_link_ids:
            sink.add("*", f"{path}.link_id", "链路标识重复")
            invalid_link_ids.add(link_id)
            links.pop(link_id, None)
            continue
        left = str(item.get("from", "")).strip()
        right = str(item.get("to", "")).strip()
        base_latency = _as_int(item.get("base_latency_us"))
        bytes_per_us = _as_int(item.get("bytes_per_us"), 1)
        if left not in known_nodes:
            sink.add("*", f"{path}.from", f"链路引用不存在的节点: {left}")
            invalid_link_ids.add(link_id)
            continue
        if right not in known_nodes:
            sink.add("*", f"{path}.to", f"链路引用不存在的节点: {right}")
            invalid_link_ids.add(link_id)
            continue
        if base_latency is None or base_latency < 0:
            sink.add("*", f"{path}.base_latency_us", "链路基础时延必须为非负整数")
            invalid_link_ids.add(link_id)
            continue
        if bytes_per_us is None or bytes_per_us <= 0:
            sink.add("*", f"{path}.bytes_per_us", "链路吞吐率必须为正整数")
            invalid_link_ids.add(link_id)
            continue
        links[link_id] = Link(
            link_id=link_id,
            from_node=left,
            to_node=right,
            base_latency_us=base_latency,
            bytes_per_us=bytes_per_us,
        )

    policy_issues: list[tuple[str, str, str, str | None]] = []
    valid_policies: dict[str, Policy] = {}
    for index, item in enumerate(raw.get("policies", [])):
        if not isinstance(item, dict):
            continue
        policy_id = str(item.get("policy_id", "")).strip()
        field_base = f"policies[{index}]"
        if not policy_id:
            policy_issues.append(("*", f"{field_base}.policy_id", "策略标识为空", None))
            continue
        team = str(item.get("team", "")).strip()
        if team not in teams:
            policy_issues.append(
                ("*", f"{field_base}.team", f"策略引用未知救援队: {team}", policy_id)
            )
            continue
        try:
            prefix = normalize_ipv6_prefix(item.get("prefix"), 128)
        except IPv6ParseError as exc:
            policy_issues.append(
                ("*", f"{field_base}.prefix", str(exc), policy_id)
            )
            continue
        sequence = _as_int(item.get("sequence"))
        if sequence is None:
            policy_issues.append(
                ("*", f"{field_base}.sequence", "策略序号必须为整数", policy_id)
            )
            continue
        gateway_id = item.get("ingress_gateway_id")
        gateway_id = str(gateway_id).strip() if gateway_id is not None else None
        path_relays_raw = item.get("path_relays", [])
        if not isinstance(path_relays_raw, list):
            policy_issues.append(
                ("*", f"{field_base}.path_relays", "path_relays 必须是数组", policy_id)
            )
            continue
        path_relays = [str(value).strip() for value in path_relays_raw]
        encapsulation = str(item.get("encapsulation", "")).strip()
        route_state = str(item.get("route_state", "route")).strip()
        if encapsulation not in ENCAPSULATION_OVERHEAD:
            policy_issues.append(
                (
                    "*",
                    f"{field_base}.encapsulation",
                    f"未知封装方式: {encapsulation}",
                    policy_id,
                )
            )
            continue
        if route_state not in {"route", "blackhole"}:
            policy_issues.append(
                (
                    "*",
                    f"{field_base}.route_state",
                    f"未知路由状态: {route_state}",
                    policy_id,
                )
            )
            continue
        if route_state != "blackhole":
            if not gateway_id or gateway_id not in gateways:
                policy_issues.append(
                    (
                        "*",
                        f"{field_base}.ingress_gateway_id",
                        f"策略指向不存在的网关: {gateway_id}",
                        policy_id,
                    )
                )
                continue
            missing_relays = [relay for relay in path_relays if relay not in relays]
            if missing_relays:
                policy_issues.append(
                    (
                        "*",
                        f"{field_base}.path_relays",
                        "策略引用不存在的中继: " + ", ".join(missing_relays),
                        policy_id,
                    )
                )
                continue
            full_route, route_reason = _has_full_route(
                gateway_id, path_relays, dispatch_id, links
            )
            if not full_route:
                policy_issues.append(
                    (
                        "*",
                        f"{field_base}.path_relays",
                        f"拓扑引用缺失: {route_reason}",
                        policy_id,
                    )
                )
                continue
        mtu_bytes = _as_int(item.get("mtu_bytes"))
        max_fragments = _as_int(item.get("max_fragments_per_request"))
        max_retries = _as_int(item.get("max_retries"))
        backoff_us = _as_int(item.get("retry_backoff_us"))
        encap_us = _as_int(item.get("encap_us_per_fragment"))
        timeout_us = _as_int(item.get("request_timeout_us"))
        effective = item.get("effective_scope", {})
        from_us = _as_int(effective.get("from_us"), 0) if isinstance(effective, dict) else 0
        to_us = _as_int(effective.get("to_us"), 1_000_000) if isinstance(effective, dict) else 1_000_000
        numeric_values = {
            "mtu_bytes": mtu_bytes,
            "max_fragments_per_request": max_fragments,
            "max_retries": max_retries,
            "retry_backoff_us": backoff_us,
            "encap_us_per_fragment": encap_us,
            "request_timeout_us": timeout_us,
        }
        bad_numeric = [
            name for name, value in numeric_values.items() if value is None or value < 0
        ]
        if bad_numeric:
            policy_issues.append(
                (
                    "*",
                    f"{field_base}.{bad_numeric[0]}",
                    "策略字段必须为非负整数: " + ", ".join(bad_numeric),
                    policy_id,
                )
            )
            continue
        if from_us is None or to_us is None or from_us >= to_us:
            policy_issues.append(
                (
                    "*",
                    f"{field_base}.effective_scope",
                    "策略生效区间必须满足 from_us < to_us",
                    policy_id,
                )
            )
            continue
        policy = Policy(
            policy_id=policy_id,
            team=team,
            team_priority=teams[team].priority,
            sequence=sequence,
            prefix=prefix,
            ingress_gateway_id=gateway_id,
            path_relays=path_relays,
            encapsulation=encapsulation,
            mtu_bytes=mtu_bytes or 0,
            max_fragments=max_fragments or 0,
            max_retries=max_retries or 0,
            retry_backoff_us=backoff_us or 0,
            encap_us_per_fragment=encap_us or 0,
            request_timeout_us=timeout_us or 0,
            effective_from_us=from_us,
            effective_to_us=to_us,
            route_state=route_state,
        )
        valid_policies[policy_id] = policy

    events: list[LinkEvent] = []
    bad_event_links: list[tuple[str, str, str, str]] = []
    previous_at: int | None = None
    for index, item in enumerate(raw.get("link_events", [])):
        if not isinstance(item, dict):
            continue
        event_id = str(item.get("event_id", "")).strip()
        field_base = f"link_events[{index}]"
        if not event_id:
            sink.add("*", f"{field_base}.event_id", "链路事件标识为空")
            continue
        link_id = str(item.get("link_id", "")).strip()
        event_type = str(item.get("type", "")).strip()
        at_us = _as_int(item.get("at_us"))
        valid = True
        if at_us is None or at_us < 0:
            sink.add("*", f"{field_base}.at_us", "链路事件时刻必须为非负整数")
            valid = False
        elif previous_at is not None and at_us < previous_at:
            valid = False
            bad_event_links.append(
                (link_id, f"{field_base}.at_us", event_id, "链路事件逻辑时刻非单调")
            )
        if valid:
            previous_at = at_us
        if link_id not in links:
            sink.add("*", f"{field_base}.link_id", f"链路事件引用不存在的链路: {link_id}")
            valid = False
            bad_event_links.append(
                (
                    link_id,
                    f"{field_base}.link_id",
                    event_id,
                    f"链路事件引用不存在的链路: {link_id}",
                )
            )
        if event_type not in {"degrade", "outage", "recover"}:
            sink.add("*", f"{field_base}.type", f"未知链路事件类型: {event_type}")
            valid = False
            bad_event_links.append(
                (
                    link_id,
                    f"{field_base}.type",
                    event_id,
                    f"未知链路事件类型: {event_type}",
                )
            )
        duration = _as_int(item.get("duration_us"))
        multiplier = _as_int(item.get("latency_multiplier"), 1)
        if multiplier is None or multiplier < 1:
            sink.add("*", f"{field_base}.latency_multiplier", "降级倍数必须为正整数")
            valid = False
        events.append(
            LinkEvent(
                event_id=event_id,
                link_id=link_id,
                event_type=event_type,
                at_us=at_us or 0,
                duration_us=duration,
                latency_multiplier=multiplier or 1,
                reason=str(item.get("reason", "")),
                valid=valid,
            )
        )

    intervals: list[LinkInterval] = []
    for event in events:
        if not event.valid or event.event_type == "recover":
            continue
        end_us: int | None = None
        if event.duration_us is not None:
            if event.duration_us < 0:
                sink.add("*", f"link_events:{event.event_id}.duration_us", "事件持续时间不能为负")
                continue
            end_us = event.at_us + event.duration_us
        else:
            matching_recovery = [
                later.at_us
                for later in events
                if later.valid
                and later.event_type == "recover"
                and later.link_id == event.link_id
                and later.at_us >= event.at_us
            ]
            if matching_recovery:
                end_us = min(matching_recovery)
        if end_us is None:
            end_us = event.at_us
        if end_us <= event.at_us:
            continue
        intervals.append(
            LinkInterval(
                event_id=event.event_id,
                link_id=event.link_id,
                interval_type=event.event_type,
                start_us=event.at_us,
                end_us=end_us,
                latency_multiplier=event.latency_multiplier,
                reason=event.reason,
            )
        )
    intervals.sort(key=lambda item: (item.start_us, item.link_id, item.event_id))

    def terminals_for_prefix(prefix) -> set[str]:
        affected: set[str] = set()
        if prefix is None:
            return affected
        for terminal in terminals.values():
            if not terminal.valid:
                continue
            if (
                ipaddress.IPv6Address(terminal.normalized.address_expanded)
                in prefix.network
            ):
                affected.add(terminal.terminal_id)
        return affected

    def terminals_for_requests_matching(prefix) -> set[str]:
        affected: set[str] = set()
        if prefix is None:
            return affected
        for request in raw.get("requests", []):
            if not isinstance(request, dict):
                continue
            terminal_id = str(request.get("terminal_id", "")).strip()
            try:
                destination = normalize_ipv6_prefix(request.get("destination"), 128)
            except IPv6ParseError:
                continue
            if destination.network.network_address in prefix.network:
                affected.add(terminal_id)
        return affected

    for terminal_id, field_path, message, policy_id in policy_issues:
        affected = set()
        if policy_id:
            prefix = None
            for index, item in enumerate(raw.get("policies", [])):
                if isinstance(item, dict) and str(item.get("policy_id")) == policy_id:
                    try:
                        prefix = normalize_ipv6_prefix(item.get("prefix"), 128)
                    except IPv6ParseError:
                        prefix = None
                    break
            if prefix is not None:
                affected |= terminals_for_prefix(prefix)
                affected |= terminals_for_requests_matching(prefix)
        if not affected and terminal_id != "*":
            affected.add(terminal_id)
        if not affected:
            affected.add("*")
        for affected_terminal in sorted(affected):
            sink.add(
                affected_terminal,
                field_path,
                message,
                source=f"policy:{policy_id}" if policy_id else "policy",
            )
            if affected_terminal != "*":
                excluded.add(affected_terminal)
    for link_id, field_path, event_id, message in bad_event_links:
        affected: set[str] = set()
        link = links.get(link_id)
        if link:
            for policy in valid_policies.values():
                route_links = _path_link_ids(
                    policy.ingress_gateway_id,
                    policy.path_relays,
                    dispatch_id,
                    links,
                )
                if link_id not in route_links:
                    continue
                affected |= terminals_for_prefix(policy.prefix)
                affected |= terminals_for_requests_matching(policy.prefix)
        if not affected:
            affected.add("*")
        for terminal_id in sorted(affected):
            sink.add(
                terminal_id,
                field_path,
                f"链路事件 {event_id}: {message}",
                source=f"event:{event_id}",
            )
        excluded |= {terminal for terminal in affected if terminal != "*"}

    requests: list[Request] = []
    for index, item in enumerate(raw.get("requests", [])):
        if not isinstance(item, dict):
            continue
        request_id = str(item.get("request_id", "")).strip()
        terminal_id = str(item.get("terminal_id", "")).strip()
        field_base = f"requests[{index}]"
        if not request_id:
            sink.add(terminal_id or "*", f"{field_base}.request_id", "请求标识为空")
            continue
        if terminal_id not in terminals:
            sink.add(
                terminal_id or "*",
                f"{field_base}.terminal_id",
                "请求引用不存在的终端",
                request_id,
            )
            excluded.add(terminal_id)
            continue
        try:
            destination = normalize_ipv6_prefix(item.get("destination"), 128)
        except IPv6ParseError as exc:
            sink.add(terminal_id, f"{field_base}.destination", str(exc), request_id)
            excluded.add(terminal_id)
            continue
        payload_bytes = _as_int(item.get("payload_bytes"))
        if payload_bytes is None or payload_bytes <= 0:
            sink.add(
                terminal_id,
                f"{field_base}.payload_bytes",
                "资料分片载荷必须为正整数",
                request_id,
            )
            excluded.add(terminal_id)
            continue
        requested_at = _as_int(item.get("requested_at_us"))
        if requested_at is None or requested_at < 0:
            sink.add(
                terminal_id,
                f"{field_base}.requested_at_us",
                "请求逻辑时刻必须为非负整数",
                request_id,
            )
            excluded.add(terminal_id)
            continue
        if not terminals[terminal_id].valid or terminal_id in excluded:
            continue
        requests.append(
            Request(
                request_id=request_id,
                terminal_id=terminal_id,
                material_type=str(item.get("material_type", "")).strip() or "未分类",
                destination_original=str(item.get("destination", "")),
                destination_normalized=destination,
                payload_bytes=payload_bytes,
                requested_at_us=requested_at,
            )
        )

    for terminal_id in sorted(excluded):
        terminal = terminals.get(terminal_id)
        if terminal is not None:
            terminal.valid = False
    requests = [request for request in requests if request.terminal_id not in excluded]

    return EngineeringData(
        seed=int(raw.get("seed", 0) or 0),
        teams=teams,
        terminals=terminals,
        gateways=gateways,
        relays=relays,
        links=links,
        policies=valid_policies,
        requests=requests,
        events=events,
        intervals=intervals,
        load_errors=sink.errors,
        excluded_terminals=excluded,
        dispatch_node_id=dispatch_id,
        source_path=source_path,
    )
