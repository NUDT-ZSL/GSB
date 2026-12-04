"""领域模型与诊断常量。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .ipv6 import NormalizedPrefix

E_LOAD = "E_LOAD"

DIAG_PREFIX_NO_MATCH = "PREFIX_NO_MATCH"
DIAG_FRAGMENT_OVER_CAPACITY = "FRAGMENT_OVER_CAPACITY"
DIAG_POLICY_CONFLICT = "POLICY_ENCAPSULATION_CONFLICT"
DIAG_RETRY_LIMIT = "RETRY_LIMIT"
DIAG_SUSTAINED_DEGRADATION = "SUSTAINED_DEGRADATION"

RUNTIME_DIAGNOSES = (
    DIAG_PREFIX_NO_MATCH,
    DIAG_FRAGMENT_OVER_CAPACITY,
    DIAG_POLICY_CONFLICT,
    DIAG_RETRY_LIMIT,
    DIAG_SUSTAINED_DEGRADATION,
)

DIAGNOSIS_LABELS = {
    DIAG_PREFIX_NO_MATCH: "前缀无匹配",
    DIAG_FRAGMENT_OVER_CAPACITY: "分片超封装容量",
    DIAG_POLICY_CONFLICT: "策略封装冲突",
    DIAG_RETRY_LIMIT: "重传超限",
    DIAG_SUSTAINED_DEGRADATION: "链路持续降级",
}

ENCAPSULATION_LABELS = {
    "native": "原生转发",
    "gre": "GRE 类封装",
    "dual": "双层封装",
    "reject": "拒绝转发",
}

ENCAPSULATION_OVERHEAD = {
    "native": 0,
    "gre": 24,
    "dual": 48,
    "reject": 0,
}


@dataclass
class LoadError:
    terminal_id: str
    field_path: str
    message: str
    request_id: str | None = None
    source: str = ""
    code: str = E_LOAD

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "terminal_id": self.terminal_id,
            "field_path": self.field_path,
            "message": self.message,
            "request_id": self.request_id,
            "source": self.source,
        }


@dataclass(frozen=True)
class Team:
    code: str
    name: str
    priority: int


@dataclass
class Terminal:
    terminal_id: str
    team: str
    original_address: str
    normalized: NormalizedPrefix
    valid: bool = True


@dataclass
class Gateway:
    gateway_id: str
    team: str
    original_address: str
    normalized: NormalizedPrefix


@dataclass
class Relay:
    relay_id: str
    team: str


@dataclass
class Link:
    link_id: str
    from_node: str
    to_node: str
    base_latency_us: int
    bytes_per_us: int


@dataclass
class Policy:
    policy_id: str
    team: str
    team_priority: int
    sequence: int
    prefix: NormalizedPrefix
    ingress_gateway_id: str | None
    path_relays: list[str]
    encapsulation: str
    mtu_bytes: int
    max_fragments: int
    max_retries: int
    retry_backoff_us: int
    encap_us_per_fragment: int
    request_timeout_us: int
    effective_from_us: int
    effective_to_us: int
    route_state: str = "route"

    @property
    def overhead_bytes(self) -> int:
        return ENCAPSULATION_OVERHEAD[self.encapsulation]

    @property
    def max_payload_bytes(self) -> int:
        return max(0, self.mtu_bytes - self.overhead_bytes)

    @property
    def route_nodes(self) -> list[str]:
        return [self.ingress_gateway_id] + self.path_relays if self.ingress_gateway_id else []

    def active_at(self, at_us: int) -> bool:
        return self.effective_from_us <= at_us < self.effective_to_us

    def scope_dict(self) -> dict[str, Any]:
        return {
            "from_us": self.effective_from_us,
            "to_us": self.effective_to_us,
            "prefix_original": self.prefix.original,
            "prefix_normalized": self.prefix.normalized,
        }


@dataclass
class LinkEvent:
    event_id: str
    link_id: str
    event_type: str
    at_us: int
    duration_us: int | None = None
    latency_multiplier: int = 1
    reason: str = ""
    valid: bool = True


@dataclass
class LinkInterval:
    event_id: str
    link_id: str
    interval_type: str
    start_us: int
    end_us: int
    latency_multiplier: int = 1
    reason: str = ""


@dataclass
class Request:
    request_id: str
    terminal_id: str
    material_type: str
    destination_original: str
    destination_normalized: NormalizedPrefix
    payload_bytes: int
    requested_at_us: int


@dataclass
class MatchResult:
    matched: bool
    winner: Policy | None = None
    all_candidates: list[Policy] = field(default_factory=list)
    same_length_candidates: list[Policy] = field(default_factory=list)
    rationale: str = ""
    next_hop: str | None = None


@dataclass
class Conflict:
    conflict_id: str
    relay_id: str
    source_a: dict[str, Any]
    source_b: dict[str, Any]
    overlap_from_us: int
    overlap_to_us: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "conflict_id": self.conflict_id,
            "relay_id": self.relay_id,
            "source_a": self.source_a,
            "source_b": self.source_b,
            "overlap_from_us": self.overlap_from_us,
            "overlap_to_us": self.overlap_to_us,
            "effective_scope": {
                "from_us": self.overlap_from_us,
                "to_us": self.overlap_to_us,
            },
        }


@dataclass
class EngineeringData:
    seed: int
    teams: dict[str, Team]
    terminals: dict[str, Terminal]
    gateways: dict[str, Gateway]
    relays: dict[str, Relay]
    links: dict[str, Link]
    policies: dict[str, Policy]
    requests: list[Request]
    events: list[LinkEvent]
    intervals: list[LinkInterval]
    load_errors: list[LoadError]
    excluded_terminals: set[str]
    dispatch_node_id: str
    source_path: str = ""


@dataclass
class RequestResult:
    request_id: str
    terminal_id: str
    terminal_team: str
    material_type: str
    destination_original: str
    destination_normalized: str
    payload_bytes: int
    requested_at_us: int
    status: str
    diagnosis: str | None
    diagnosis_detail: str
    timed_out: bool = False
    matched_policy_id: str | None = None
    matched_prefix_original: str | None = None
    matched_prefix_normalized: str | None = None
    prefix_length: int | None = None
    same_length_candidates: list[dict[str, Any]] = field(default_factory=list)
    all_candidates: list[dict[str, Any]] = field(default_factory=list)
    winner_rationale: str = ""
    next_hop: str | None = None
    route_nodes: list[str] = field(default_factory=list)
    route_hops: list[dict[str, Any]] = field(default_factory=list)
    encapsulation: str | None = None
    overhead_bytes: int | None = None
    mtu_bytes: int | None = None
    max_payload_bytes: int | None = None
    needs_split: bool = False
    fragment_payloads: list[int] = field(default_factory=list)
    max_fragments: int | None = None
    fragment_count: int = 0
    retransmissions: int = 0
    retry_limit: int | None = None
    success_fragments: int = 0
    transferred_bytes: int = 0
    queue_us: int = 0
    encapsulation_us: int = 0
    hop_transmission_us: int = 0
    retrans_wait_us: int = 0
    total_us: int = 0
    component_sum_us: int = 0
    per_hop: list[dict[str, Any]] = field(default_factory=list)
    fragment_details: list[dict[str, Any]] = field(default_factory=list)
    last_failure_hop: dict[str, Any] | None = None
    conflict_sources: list[dict[str, Any]] = field(default_factory=list)
    suggestion: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in self.__dict__.items()
        }
