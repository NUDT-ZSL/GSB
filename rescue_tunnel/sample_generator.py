"""固定种子救援隧道工程样本生成器。

生成器不导入生产装载器或匹配器，解析真值由独立的 ``ipaddress``
逻辑计算，便于和运行结果交叉核对。
"""

from __future__ import annotations

import ipaddress
import json
import random
from pathlib import Path
from typing import Any

DEFAULT_SEED = 20261205


def _prefix_parts(value: str) -> tuple[ipaddress.IPv6Address, int]:
    if "/" in value:
        address_text, prefix_text = value.rsplit("/", 1)
        prefix_length = int(prefix_text)
    else:
        address_text = value
        prefix_length = 128
    address = ipaddress.IPv6Address(address_text)
    return address, prefix_length


def _normalize(value: str) -> dict[str, Any]:
    address, prefix_length = _prefix_parts(value)
    network = ipaddress.IPv6Network((address, prefix_length), strict=False)
    return {
        "original": value,
        "address_expanded": address.exploded,
        "normalized": f"{network.network_address.exploded}/{prefix_length}",
        "network_expanded": network.network_address.exploded,
        "prefix_length": prefix_length,
        "host_bits_cleared": address != network.network_address,
    }


def _candidate_sort_key(policy: dict[str, Any], team_priorities: dict[str, int]) -> tuple:
    return (
        -policy["prefix_length"],
        -team_priorities[policy["team"]],
        policy["sequence"],
        policy["policy_id"],
    )


def _reference_match(
    destination: str,
    policies: list[dict[str, Any]],
    teams: dict[str, int],
    at_us: int,
) -> dict[str, Any]:
    address = ipaddress.IPv6Address(destination)
    active = [
        policy
        for policy in policies
        if policy["from_us"] <= at_us < policy["to_us"]
    ]
    matches: list[dict[str, Any]] = []
    for policy in active:
        network = ipaddress.IPv6Network(policy["prefix_normalized"])
        if address in network:
            matches.append(policy)
    if not matches:
        return {
            "matched": False,
            "winner_policy_id": None,
            "matched_prefix_normalized": None,
            "prefix_length": None,
            "same_length_candidate_ids": [],
            "next_hop": None,
        }
    matches.sort(key=lambda item: _candidate_sort_key(item, teams))
    max_length = max(item["prefix_length"] for item in matches)
    same_length = [
        item for item in matches if item["prefix_length"] == max_length
    ]
    winner = sorted(same_length, key=lambda item: _candidate_sort_key(item, teams))[0]
    return {
        "matched": True,
        "winner_policy_id": winner["policy_id"],
        "matched_prefix_original": winner["prefix_original"],
        "matched_prefix_normalized": winner["prefix_normalized"],
        "prefix_length": max_length,
        "same_length_candidate_ids": [
            item["policy_id"]
            for item in sorted(
                same_length, key=lambda item: _candidate_sort_key(item, teams)
            )
        ],
        "next_hop": winner["ingress_gateway_id"],
    }


def _reference_conflicts(
    policies: list[dict[str, Any]], team_priorities: dict[str, int]
) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    by_relay: dict[str, list[dict[str, Any]]] = {}
    for policy in policies:
        if not policy.get("valid_for_runtime", True):
            continue
        for relay in policy["path_relays"]:
            by_relay.setdefault(relay, []).append(policy)
    for relay, entries in sorted(by_relay.items()):
        for index, left in enumerate(entries):
            for right in entries[index + 1 :]:
                if left["team"] == right["team"]:
                    continue
                if left["encapsulation"] == right["encapsulation"]:
                    continue
                overlap_start = max(left["from_us"], right["from_us"])
                overlap_end = min(left["to_us"], right["to_us"])
                if overlap_start > overlap_end:
                    continue
                a, b = sorted(
                    [left, right], key=lambda item: item["policy_id"]
                )
                conflicts.append(
                    {
                        "relay_id": relay,
                        "source_policy_ids": [a["policy_id"], b["policy_id"]],
                        "source_teams": [a["team"], b["team"]],
                        "encapsulations": [
                            a["encapsulation"],
                            b["encapsulation"],
                        ],
                        "effective_scope": {
                            "from_us": overlap_start,
                            "to_us": overlap_end,
                        },
                        "sources": [
                            {
                                "policy_id": a["policy_id"],
                                "team": a["team"],
                                "priority": team_priorities[a["team"]],
                                "sequence": a["sequence"],
                                "encapsulation": a["encapsulation"],
                                "prefix_original": a["prefix_original"],
                                "prefix_normalized": a["prefix_normalized"],
                                "scope": {
                                    "from_us": a["from_us"],
                                    "to_us": a["to_us"],
                                },
                            },
                            {
                                "policy_id": b["policy_id"],
                                "team": b["team"],
                                "priority": team_priorities[b["team"]],
                                "sequence": b["sequence"],
                                "encapsulation": b["encapsulation"],
                                "prefix_original": b["prefix_original"],
                                "prefix_normalized": b["prefix_normalized"],
                                "scope": {
                                    "from_us": b["from_us"],
                                    "to_us": b["to_us"],
                                },
                            },
                        ],
                    }
                )
    return conflicts


def generate_sample(seed: int = DEFAULT_SEED) -> tuple[dict[str, Any], dict[str, Any]]:
    rng = random.Random(seed)
    teams = [
        {"code": "RED", "name": "红队", "priority": 90},
        {"code": "BLUE", "name": "蓝队", "priority": 70},
        {"code": "GREEN", "name": "绿队", "priority": 50},
    ]
    team_priorities = {team["code"]: team["priority"] for team in teams}

    terminals = [
        {
            "terminal_id": "T-R01",
            "ipv6": "2001:0DB8:1000:0000:0000:0000:0000:00A1",
            "team": "RED",
        },
        {
            "terminal_id": "T-R02",
            "ipv6": "2001:db8:1000::a2",
            "team": "RED",
        },
        {
            "terminal_id": "T-B01",
            "ipv6": "2001:db8:1001::b1",
            "team": "BLUE",
        },
        {
            "terminal_id": "T-B02",
            "ipv6": "2001:db8:3000:0001::b2",
            "team": "BLUE",
        },
        {
            "terminal_id": "T-R03",
            "ipv6": "2001:db8:2000::a3",
            "team": "RED",
        },
        {
            "terminal_id": "T-R04",
            "ipv6": "2001:db8:9000::a4",
            "team": "RED",
        },
        {
            "terminal_id": "T-B04",
            "ipv6": "2001:db8:dead::b4",
            "team": "BLUE",
        },
        {
            "terminal_id": "T-R05",
            "ipv6": "2001:db8:1000::a5",
            "team": "RED",
        },
        {
            "terminal_id": "T-R06",
            "ipv6": "2001:db8:4000::a6",
            "team": "RED",
        },
        {
            "terminal_id": "T-R07",
            "ipv6": "2001:db8:5000::a7",
            "team": "RED",
        },
        {
            "terminal_id": "T-G01",
            "ipv6": "2001:db8:3000:0002::c1",
            "team": "GREEN",
        },
        {
            "terminal_id": "T-INV",
            "ipv6": "2001:db8:7000::a8",
            "team": "GREEN",
        },
        {
            "terminal_id": "T-BAD",
            "ipv6": "2001:db8:6000::a9",
            "team": "GREEN",
        },
        {
            "terminal_id": "T-MAL",
            "ipv6": "2001:db8::zz",
            "team": "GREEN",
        },
    ]

    topology = {
        "dispatch_center": {
            "node_id": "DC",
            "ipv6": "2001:db8:ffff::1",
        },
        "gateways": [
            {
                "gateway_id": "GW-R1",
                "ipv6": "2001:db8:aa00::1",
                "team": "RED",
            },
            {
                "gateway_id": "GW-B1",
                "ipv6": "2001:0db8:bb00:0000:0000:0000:0000:0001",
                "team": "BLUE",
            },
            {
                "gateway_id": "GW-C1",
                "ipv6": "2001:db8:cc00::1",
                "team": "RED",
            },
            {
                "gateway_id": "GW-D1",
                "ipv6": "2001:db8:dd00::1",
                "team": "RED",
            },
            {
                "gateway_id": "GW-E1",
                "ipv6": "2001:db8:ee00::1",
                "team": "RED",
            },
            {
                "gateway_id": "GW-G1",
                "ipv6": "2001:db8:7700::1",
                "team": "GREEN",
            },
        ],
        "relays": [
            {"relay_id": "R-A1", "team": "RED"},
            {"relay_id": "R-A2", "team": "RED"},
            {"relay_id": "R-B1", "team": "BLUE"},
            {"relay_id": "R-C1", "team": "SHARED"},
            {"relay_id": "R-D1", "team": "RED"},
            {"relay_id": "R-E1", "team": "RED"},
            {"relay_id": "R-E2", "team": "RED"},
            {"relay_id": "R-ALT-C", "team": "SHARED"},
            {"relay_id": "R-ALT-D", "team": "SHARED"},
            {"relay_id": "R-ALT-E", "team": "SHARED"},
            {"relay_id": "R-AUX", "team": "GREEN"},
        ],
        "links": [
            {
                "link_id": "L-GW-R1-A1",
                "from": "GW-R1",
                "to": "R-A1",
                "base_latency_us": 80 + rng.randrange(0, 6),
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-A1-A2",
                "from": "R-A1",
                "to": "R-A2",
                "base_latency_us": 90 + rng.randrange(0, 6),
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-A2-DC",
                "from": "R-A2",
                "to": "DC",
                "base_latency_us": 70 + rng.randrange(0, 6),
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-GW-B1-B1",
                "from": "GW-B1",
                "to": "R-B1",
                "base_latency_us": 100,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-B1-DC",
                "from": "R-B1",
                "to": "DC",
                "base_latency_us": 60,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-GW-C1-C1",
                "from": "GW-C1",
                "to": "R-C1",
                "base_latency_us": 100,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-C1-DC",
                "from": "R-C1",
                "to": "DC",
                "base_latency_us": 80,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-GW-C1-ALT",
                "from": "GW-C1",
                "to": "R-ALT-C",
                "base_latency_us": 130,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-ALT-C-DC",
                "from": "R-ALT-C",
                "to": "DC",
                "base_latency_us": 50,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-GW-D1-D1",
                "from": "GW-D1",
                "to": "R-D1",
                "base_latency_us": 300,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-D1-DC",
                "from": "R-D1",
                "to": "DC",
                "base_latency_us": 90,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-GW-D1-ALT",
                "from": "GW-D1",
                "to": "R-ALT-D",
                "base_latency_us": 140,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-ALT-D-DC",
                "from": "R-ALT-D",
                "to": "DC",
                "base_latency_us": 60,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-GW-E1-E1",
                "from": "GW-E1",
                "to": "R-E1",
                "base_latency_us": 100,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-E1-E2",
                "from": "R-E1",
                "to": "R-E2",
                "base_latency_us": 200,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-E2-DC",
                "from": "R-E2",
                "to": "DC",
                "base_latency_us": 60,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-GW-E1-ALT",
                "from": "GW-E1",
                "to": "R-ALT-E",
                "base_latency_us": 130,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-ALT-E-DC",
                "from": "R-ALT-E",
                "to": "DC",
                "base_latency_us": 50,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-GW-G1-AUX",
                "from": "GW-G1",
                "to": "R-AUX",
                "base_latency_us": 110,
                "bytes_per_us": 500,
            },
            {
                "link_id": "L-AUX-DC",
                "from": "R-AUX",
                "to": "DC",
                "base_latency_us": 50,
                "bytes_per_us": 500,
            },
        ],
    }

    def policy(
        policy_id: str,
        team: str,
        sequence: int,
        prefix: str,
        gateway: str | None,
        relays: list[str],
        encapsulation: str,
        *,
        mtu: int = 1400,
        max_fragments: int = 4,
        max_retries: int = 2,
        backoff_us: int = 400,
        encap_us: int = 40,
        timeout_us: int = 20000,
        route_state: str = "route",
    ) -> dict[str, Any]:
        return {
            "policy_id": policy_id,
            "team": team,
            "priority": team_priorities[team],
            "sequence": sequence,
            "prefix": prefix,
            "ingress_gateway_id": gateway,
            "path_relays": relays,
            "encapsulation": encapsulation,
            "mtu_bytes": mtu,
            "max_fragments_per_request": max_fragments,
            "max_retries": max_retries,
            "retry_backoff_us": backoff_us,
            "encap_us_per_fragment": encap_us,
            "request_timeout_us": timeout_us,
            "effective_scope": {"from_us": 0, "to_us": 1_000_000},
            "route_state": route_state,
        }

    policies = [
        policy(
            "P-RED-EDGE",
            "RED",
            10,
            "2001:db8:1000::/52",
            "GW-R1",
            ["R-A1", "R-A2"],
            "gre",
            max_fragments=4,
            max_retries=2,
        ),
        policy(
            "P-BLU-EDGE",
            "BLUE",
            20,
            "2001:0DB8:1000:0000::/52",
            "GW-B1",
            ["R-B1"],
            "native",
            mtu=1500,
        ),
        policy(
            "P-BLU-SPECIFIC",
            "BLUE",
            5,
            "2001:db8:1001::/64",
            "GW-B1",
            ["R-B1"],
            "native",
            mtu=1500,
        ),
        policy(
            "P-RED-EQUAL",
            "RED",
            11,
            "2001:db8:3000::/56",
            "GW-R1",
            ["R-A1", "R-A2"],
            "gre",
        ),
        policy(
            "P-BLU-EQUAL",
            "BLUE",
            21,
            "2001:0db8:3000:0000::/56",
            "GW-B1",
            ["R-B1"],
            "native",
            mtu=1500,
        ),
        policy(
            "P-RED-CONFLICT",
            "RED",
            30,
            "2001:db8:2000::/56",
            "GW-C1",
            ["R-C1"],
            "gre",
        ),
        policy(
            "P-BLU-CONFLICT",
            "BLUE",
            40,
            "2001:db8:2001::/56",
            "GW-C1",
            ["R-C1"],
            "dual",
            max_fragments=3,
        ),
        policy(
            "P-BLACKHOLE",
            "GREEN",
            90,
            "2001:db8:9000::/48",
            None,
            [],
            "reject",
            route_state="blackhole",
        ),
        policy(
            "P-RED-OUTAGE",
            "RED",
            31,
            "2001:db8:4000::/56",
            "GW-E1",
            ["R-E1", "R-E2"],
            "gre",
            max_retries=1,
            backoff_us=300,
            encap_us=35,
        ),
        policy(
            "P-RED-DEGRADE",
            "RED",
            32,
            "2001:db8:5000::/56",
            "GW-D1",
            ["R-D1"],
            "native",
            mtu=1500,
            max_fragments=3,
            max_retries=2,
            encap_us=30,
            timeout_us=5000,
        ),
        policy(
            "P-GRN-AUX",
            "GREEN",
            50,
            "2001:db8:7000::/56",
            "GW-G1",
            ["R-AUX"],
            "native",
            mtu=1500,
        ),
        policy(
            "P-BAD-GW",
            "GREEN",
            51,
            "2001:db8:6000::/56",
            "GW-MISSING",
            ["R-C1"],
            "gre",
        ),
    ]

    requests = [
        {
            "request_id": "Q-NORMAL-01",
            "terminal_id": "T-R01",
            "material_type": "影像",
            "destination": "2001:DB8:1000:0000:0000:0000:0000:00A1",
            "payload_bytes": 1150 + rng.randrange(0, 80),
            "requested_at_us": 1000,
        },
        {
            "request_id": "Q-NORMAL-02",
            "terminal_id": "T-R02",
            "material_type": "影像",
            "destination": "2001:db8:1000::a2",
            "payload_bytes": 2600,
            "requested_at_us": 1100,
        },
        {
            "request_id": "Q-SPEC-01",
            "terminal_id": "T-B01",
            "material_type": "地图",
            "destination": "2001:db8:1001::b1",
            "payload_bytes": 800,
            "requested_at_us": 2000,
        },
        {
            "request_id": "Q-EQUAL-01",
            "terminal_id": "T-B02",
            "material_type": "地图",
            "destination": "2001:db8:3000:0001::b2",
            "payload_bytes": 700,
            "requested_at_us": 2500,
        },
        {
            "request_id": "Q-CONFLICT-01",
            "terminal_id": "T-R03",
            "material_type": "影像",
            "destination": "2001:db8:2000::a3",
            "payload_bytes": 1000,
            "requested_at_us": 3000,
        },
        {
            "request_id": "Q-EQUAL-02",
            "terminal_id": "T-G01",
            "material_type": "地图",
            "destination": "2001:db8:3000:0002::c1",
            "payload_bytes": 500,
            "requested_at_us": 3500,
        },
        {
            "request_id": "Q-BLACKHOLE-01",
            "terminal_id": "T-R04",
            "material_type": "文档",
            "destination": "2001:db8:9000::a4",
            "payload_bytes": 600,
            "requested_at_us": 4000,
        },
        {
            "request_id": "Q-NOMATCH-01",
            "terminal_id": "T-B04",
            "material_type": "气象",
            "destination": "2001:db8:dead::b4",
            "payload_bytes": 500,
            "requested_at_us": 4500,
        },
        {
            "request_id": "Q-FRAG-01",
            "terminal_id": "T-R05",
            "material_type": "影像",
            "destination": "2001:db8:1000::a5",
            "payload_bytes": 9000,
            "requested_at_us": 5000,
        },
        {
            "request_id": "Q-QUEUE-01",
            "terminal_id": "T-R02",
            "material_type": "地图",
            "destination": "2001:db8:1000::a2",
            "payload_bytes": 500,
            "requested_at_us": 6100,
        },
        {
            "request_id": "Q-SUCCESS-05",
            "terminal_id": "T-R01",
            "material_type": "文档",
            "destination": "2001:db8:1000::a1",
            "payload_bytes": 600,
            "requested_at_us": 6000,
        },
        {
            "request_id": "Q-SPEC-02",
            "terminal_id": "T-B01",
            "material_type": "文档",
            "destination": "2001:db8:1001::b1",
            "payload_bytes": 700,
            "requested_at_us": 7200,
        },
        {
            "request_id": "Q-CONFLICT-02",
            "terminal_id": "T-R03",
            "material_type": "文档",
            "destination": "2001:db8:2001::a3",
            "payload_bytes": 800,
            "requested_at_us": 8000,
        },
        {
            "request_id": "Q-RETRY-01",
            "terminal_id": "T-R06",
            "material_type": "影像",
            "destination": "2001:db8:4000::a6",
            "payload_bytes": 1200,
            "requested_at_us": 10000,
        },
        {
            "request_id": "Q-DEGRADE-01",
            "terminal_id": "T-R07",
            "material_type": "气象",
            "destination": "2001:db8:5000::a7",
            "payload_bytes": 900,
            "requested_at_us": 31000,
        },
        {
            "request_id": "Q-INV-01",
            "terminal_id": "T-INV",
            "material_type": "文档",
            "destination": "2001:db8:7000::a8",
            "payload_bytes": 400,
            "requested_at_us": 12000,
        },
        {
            "request_id": "Q-BAD-01",
            "terminal_id": "T-BAD",
            "material_type": "文档",
            "destination": "2001:db8:6000::a9",
            "payload_bytes": 400,
            "requested_at_us": 12500,
        },
    ]

    link_events = [
        {
            "event_id": "EV-OUT-1",
            "link_id": "L-E1-E2",
            "type": "outage",
            "at_us": 10200,
            "reason": "第一段瞬断",
        },
        {
            "event_id": "EV-REC-1",
            "link_id": "L-E1-E2",
            "type": "recover",
            "at_us": 10700,
            "reason": "第一段瞬断恢复",
        },
        {
            "event_id": "EV-OUT-2",
            "link_id": "L-E1-E2",
            "type": "outage",
            "at_us": 11050,
            "reason": "第二段瞬断",
        },
        {
            "event_id": "EV-REC-2",
            "link_id": "L-E1-E2",
            "type": "recover",
            "at_us": 11450,
            "reason": "第二段瞬断恢复",
        },
        {
            "event_id": "EV-DEG-1",
            "link_id": "L-GW-D1-D1",
            "type": "degrade",
            "at_us": 30000,
            "duration_us": 10000,
            "latency_multiplier": 60,
            "reason": "连续降雨导致链路持续降级",
        },
        {
            "event_id": "EV-BAD-TIME",
            "link_id": "L-GW-G1-AUX",
            "type": "outage",
            "at_us": 5000,
            "reason": "故意构造的非单调事件",
        },
    ]

    engineering = {
        "schema_version": "rescue-tunnel-v1",
        "seed": seed,
        "time_unit": "microsecond",
        "teams": teams,
        "terminals": terminals,
        "topology": topology,
        "policies": policies,
        "requests": requests,
        "link_events": link_events,
        "scenario_notes": [
            "T-MAL 使用非法 IPv6，仅用于 E_LOAD 样本。",
            "P-BAD-GW 指向不存在的 GW-MISSING，T-BAD 被装载期隔离。",
            "EV-BAD-TIME 逻辑时刻回退，只隔离使用 L-GW-G1-AUX 的终端。",
            "R-C1 同时出现 RED/GRE 与 BLUE/双层封装策略。",
            "Q-BLACKHOLE-01 命中显式黑洞前缀，归入前缀无匹配诊断。",
        ],
    }

    normalized_terminals = []
    for index, terminal in enumerate(terminals):
        try:
            normalized = _normalize(terminal["ipv6"])
            normalized_terminals.append(
                {
                    "terminal_id": terminal["terminal_id"],
                    "team": terminal["team"],
                    "valid": True,
                    **normalized,
                }
            )
        except (ValueError, ipaddress.AddressValueError):
            normalized_terminals.append(
                {
                    "terminal_id": terminal["terminal_id"],
                    "team": terminal["team"],
                    "valid": False,
                    "original": terminal["ipv6"],
                    "error_field_path": f"terminals[{index}].ipv6",
                }
            )

    normalized_policies = []
    valid_policy_ids: set[str] = set()
    for index, item in enumerate(policies):
        try:
            prefix = _normalize(item["prefix"])
        except ValueError:
            prefix = None
        valid = (
            prefix is not None
            and (
                item["route_state"] == "blackhole"
                or item["ingress_gateway_id"] in {
                    gateway["gateway_id"]
                    for gateway in topology["gateways"]
                }
            )
        )
        if prefix is not None and valid:
            valid_policy_ids.add(item["policy_id"])
        normalized_policies.append(
            {
                "policy_id": item["policy_id"],
                "team": item["team"],
                "priority": item["priority"],
                "sequence": item["sequence"],
                "prefix_original": item["prefix"],
                "prefix_normalized": prefix["normalized"] if prefix else None,
                "prefix_length": prefix["prefix_length"] if prefix else None,
                "ingress_gateway_id": item["ingress_gateway_id"],
                "path_relays": item["path_relays"],
                "encapsulation": item["encapsulation"],
                "from_us": item["effective_scope"]["from_us"],
                "to_us": item["effective_scope"]["to_us"],
                "valid_for_runtime": item["policy_id"] in valid_policy_ids,
                "error_field_path": (
                    None
                    if item["policy_id"] in valid_policy_ids
                    else f"policies[{index}].ingress_gateway_id"
                ),
            }
        )

    reference_requests = []
    excluded_ids = {"T-MAL", "T-BAD", "T-INV"}
    for request in requests:
        if request["terminal_id"] in excluded_ids:
            reference_requests.append(
                {
                    "request_id": request["request_id"],
                    "terminal_id": request["terminal_id"],
                    "excluded_by_load_error": True,
                }
            )
            continue
        reference_requests.append(
            {
                "request_id": request["request_id"],
                "terminal_id": request["terminal_id"],
                "excluded_by_load_error": False,
                **_reference_match(
                    request["destination"],
                    normalized_policies,
                    team_priorities,
                    request["requested_at_us"],
                ),
            }
        )

    truth = {
        "schema_version": "rescue-tunnel-parser-truth-v1",
        "seed": seed,
        "normalized_gateways": [
            {
                "gateway_id": gateway["gateway_id"],
                **_normalize(gateway["ipv6"]),
            }
            for gateway in topology["gateways"]
        ],
        "normalized_terminals": normalized_terminals,
        "normalized_policies": normalized_policies,
        "requests": reference_requests,
        "conflicts": _reference_conflicts(normalized_policies, team_priorities),
        "expected_load_errors": [
            {
                "terminal_id": "T-MAL",
                "field_path": "terminals[13].ipv6",
                "reason": "非法 IPv6 地址",
            },
            {
                "terminal_id": "T-BAD",
                "field_path": "policies[11].ingress_gateway_id",
                "reason": "策略指向不存在的网关 GW-MISSING",
            },
            {
                "terminal_id": "T-INV",
                "field_path": "link_events[5].at_us",
                "reason": "链路事件逻辑时刻非单调",
            },
        ],
        "expected_runtime_diagnoses": {
            "Q-CONFLICT-01": "POLICY_ENCAPSULATION_CONFLICT",
            "Q-CONFLICT-02": "POLICY_ENCAPSULATION_CONFLICT",
            "Q-BLACKHOLE-01": "PREFIX_NO_MATCH",
            "Q-NOMATCH-01": "PREFIX_NO_MATCH",
            "Q-FRAG-01": "FRAGMENT_OVER_CAPACITY",
            "Q-RETRY-01": "RETRY_LIMIT",
            "Q-DEGRADE-01": "SUSTAINED_DEGRADATION",
        },
        "blackhole_requests": ["Q-BLACKHOLE-01"],
        "conflict_relays": ["R-C1"],
    }
    return engineering, truth


def write_sample(
    engineering_path: str | Path,
    truth_path: str | Path,
    seed: int = DEFAULT_SEED,
) -> tuple[Path, Path]:
    engineering, truth = generate_sample(seed)
    engineering_path = Path(engineering_path)
    truth_path = Path(truth_path)
    engineering_path.parent.mkdir(parents=True, exist_ok=True)
    truth_path.parent.mkdir(parents=True, exist_ok=True)
    engineering_path.write_text(
        json.dumps(engineering, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    truth_path.write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return engineering_path, truth_path
