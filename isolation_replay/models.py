"""Data models used by the isolation replay engine.

All models intentionally use plain, JSON-friendly fields so a run can be
persisted and compared field by field across deterministic reruns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional


def _json_ready(value: Any) -> Any:
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, Mapping):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_ready(item) for item in value]
    return value


@dataclass(frozen=True)
class LoadError:
    error_seq: int
    source_file: str
    source_line: int
    request_id: str
    team: str
    field: str
    reason: str
    raw_value: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_seq": self.error_seq,
            "source_file": self.source_file,
            "source_line": self.source_line,
            "request_id": self.request_id,
            "team": self.team,
            "field": self.field,
            "reason": self.reason,
            "raw_value": self.raw_value,
        }


@dataclass(frozen=True)
class Account:
    account_id: str
    team: str
    channel_name: str
    equipment_ids: tuple[str, ...]
    connected: bool
    source_file: str = ""
    source_line: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "account_id": self.account_id,
            "team": self.team,
            "channel_name": self.channel_name,
            "equipment_ids": list(self.equipment_ids),
            "connected": self.connected,
        }


@dataclass(frozen=True)
class AccountInventory:
    teams: tuple[str, ...]
    accounts: tuple[Account, ...]
    channel_by_team: Mapping[str, str]
    account_index: Mapping[tuple[str, str], Account]

    def team_exists(self, team: str) -> bool:
        return team in self.teams

    def account_for_equipment(self, team: str, equipment_id: str) -> Optional[Account]:
        return self.account_index.get((team, equipment_id))

    def accounts_for_team(self, team: str) -> tuple[Account, ...]:
        return tuple(account for account in self.accounts if account.team == team)

    def channel_name(self, team: str) -> Optional[str]:
        return self.channel_by_team.get(team)


@dataclass(frozen=True)
class VisibilityRule:
    rule_id: str
    team: str
    topic_pattern: str
    allowed: bool
    source_file: str = ""
    source_line: int = 0
    ordinal: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "team": self.team,
            "topic": self.topic_pattern,
            "allowed": self.allowed,
        }


@dataclass(frozen=True)
class WhitelistRule:
    rule_id: str
    source_team: str
    target_team: str
    topic_pattern: str
    allowed: bool
    source_file: str = ""
    source_line: int = 0
    ordinal: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "source_team": self.source_team,
            "target_team": self.target_team,
            "topic": self.topic_pattern,
            "allowed": self.allowed,
        }


@dataclass(frozen=True)
class NormalizedRequest:
    request_id: str
    sequence: int
    source_file: str
    source_line: int
    record_type: str
    source_team: str
    target_team: str
    equipment_id: str
    topic: str
    request_time: str
    operation: str
    wants_subscription: bool
    wants_write: bool
    labels: Mapping[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "sequence": self.sequence,
            "source_file": self.source_file,
            "source_line": self.source_line,
            "record_type": self.record_type,
            "source_team": self.source_team,
            "target_team": self.target_team,
            "equipment_id": self.equipment_id,
            "topic": self.topic,
            "request_time": self.request_time,
            "operation": self.operation,
            "wants_subscription": self.wants_subscription,
            "wants_write": self.wants_write,
            "labels": _json_ready(dict(self.labels)),
        }


@dataclass(frozen=True)
class Decision:
    request_id: str
    sequence: int
    target_team: str
    target_channel: Optional[str]
    admitted: bool
    subscription_admitted: Optional[bool]
    subscription_rule_id: Optional[str]
    subscription_reason: str
    write_admitted: Optional[bool]
    write_rule_id: Optional[str]
    write_reason: str
    reason_code: str
    reason: str
    missing_rules: tuple[str, ...] = ()
    trace: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "sequence": self.sequence,
            "target_team": self.target_team,
            "target_channel": self.target_channel,
            "admitted": self.admitted,
            "subscription_admitted": self.subscription_admitted,
            "subscription_rule_id": self.subscription_rule_id,
            "subscription_reason": self.subscription_reason,
            "write_admitted": self.write_admitted,
            "write_rule_id": self.write_rule_id,
            "write_reason": self.write_reason,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "missing_rules": list(self.missing_rules),
            "trace": _json_ready(dict(self.trace)),
        }


@dataclass(frozen=True)
class Violation:
    request_id: str
    sequence: int
    source_team: str
    target_team: str
    topic: str
    request_time: str
    violation_types: tuple[str, ...]
    boundary_rule_ids: tuple[str, ...]
    reasons: tuple[str, ...]
    cross_team: bool

    @property
    def subscription_violation(self) -> bool:
        return "subscription" in self.violation_types

    @property
    def write_violation(self) -> bool:
        return "write" in self.violation_types

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "sequence": self.sequence,
            "source_team": self.source_team,
            "target_team": self.target_team,
            "topic": self.topic,
            "request_time": self.request_time,
            "violation_types": list(self.violation_types),
            "boundary_rule_ids": list(self.boundary_rule_ids),
            "reasons": list(self.reasons),
            "cross_team": self.cross_team,
        }


@dataclass(frozen=True)
class DeliveryRecord:
    delivery_seq: int
    request_id: str
    channel_name: Optional[str]
    status: str
    delivered: bool
    reason_code: str
    reason: str
    message_id: str
    sender_account_id: Optional[str] = None
    receiver_account_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "delivery_seq": self.delivery_seq,
            "request_id": self.request_id,
            "channel_name": self.channel_name,
            "status": self.status,
            "delivered": self.delivered,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "message_id": self.message_id,
            "sender_account_id": self.sender_account_id,
            "receiver_account_id": self.receiver_account_id,
        }


@dataclass(frozen=True)
class TeamReport:
    team: str
    valid_request_count: int
    admitted_count: int
    subscription_intercepted_count: int
    write_intercepted_count: int
    load_error_count: int
    violation_count: int
    subscription_violation_count: int
    write_violation_count: int
    delivered_count: int
    delivery_failed_count: int
    not_admitted_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "team": self.team,
            "valid_request_count": self.valid_request_count,
            "admitted_count": self.admitted_count,
            "subscription_intercepted_count": self.subscription_intercepted_count,
            "write_intercepted_count": self.write_intercepted_count,
            "load_error_count": self.load_error_count,
            "violation_count": self.violation_count,
            "subscription_violation_count": self.subscription_violation_count,
            "write_violation_count": self.write_violation_count,
            "delivered_count": self.delivered_count,
            "delivery_failed_count": self.delivery_failed_count,
            "not_admitted_count": self.not_admitted_count,
        }
