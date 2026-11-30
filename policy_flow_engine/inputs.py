"""Deterministic local input loading and policy normalization."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ERROR_CODES, InputDataError
from .intervals import Interval, parse_ipv4_values, parse_port_value

PROTOCOL_NAMES = {
    "any",
    "tcp",
    "udp",
    "sctp",
    "icmp",
    "icmpv6",
    "gre",
    "esp",
    "ah",
}


@dataclass
class Policy:
    policy_id: str
    priority: int
    action: str
    decision_key: str
    decision_key_explicit: bool
    protocols: list[str]
    src_ports: list[Interval]
    dst_ports: list[Interval]
    src_intervals: list[Interval] = field(default_factory=list)
    dst_intervals: list[Interval] = field(default_factory=list)
    src_group: str | None = None
    dst_group: str | None = None
    description: str = ""
    input_index: int = 0

    def to_summary(self) -> dict:
        result = {
            "policy_id": self.policy_id,
            "priority": self.priority,
            "action": self.action,
            "decision_key": self.decision_key,
            "protocols": self.protocols,
        }
        if self.dst_group:
            result["dst_group"] = self.dst_group
        if self.description:
            result["description"] = self.description
        return result


@dataclass
class RuntimeConfig:
    default_action: str = "deny"
    action_order: tuple[str, ...] = ("deny", "allow")
    snapshot_version: str = "working"


def load_json(path: Path, entry_id: str) -> Any:
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise InputDataError(
            ERROR_CODES.INPUT_FILE_INVALID, entry_id, f"input file does not exist: {path}"
        ) from exc
    except json.JSONDecodeError as exc:
        raise InputDataError(
            ERROR_CODES.INPUT_FILE_INVALID,
            entry_id,
            f"invalid JSON in {path}: line {exc.lineno}, column {exc.colno}",
        ) from exc


def _coerce_priority(value: object, entry_id: str) -> int:
    if isinstance(value, bool):
        raise InputDataError(
            ERROR_CODES.PRIORITY_INVALID, entry_id, "priority must be an integer", "priority"
        )
    try:
        priority = int(value)
    except (TypeError, ValueError) as exc:
        raise InputDataError(
            ERROR_CODES.PRIORITY_INVALID, entry_id, "priority must be an integer", "priority"
        ) from exc
    if priority < 0:
        raise InputDataError(
            ERROR_CODES.PRIORITY_INVALID, entry_id, "priority must be non-negative", "priority"
        )
    return priority


def _parse_protocols(value: object, entry_id: str) -> list[str]:
    values = value if isinstance(value, list) else [value]
    protocols: list[str] = []
    for item in values:
        if isinstance(item, bool) or not isinstance(item, (str, int)):
            raise InputDataError(
                ERROR_CODES.PROTOCOL_INVALID,
                entry_id,
                f"invalid protocol value {item!r}",
                "protocol",
            )
        text = str(item).strip().lower()
        if text not in PROTOCOL_NAMES:
            if text.isdigit() and 0 <= int(text) <= 255:
                text = f"ip:{int(text)}"
            else:
                raise InputDataError(
                    ERROR_CODES.PROTOCOL_INVALID,
                    entry_id,
                    f"unsupported protocol {item!r}",
                    "protocol",
                )
        if text not in protocols:
            protocols.append(text)
    if not protocols:
        raise InputDataError(
            ERROR_CODES.PROTOCOL_INVALID, entry_id, "protocol set is empty", "protocol"
        )
    if "any" in protocols:
        return ["any"]
    return protocols


def _first_present(raw: dict, names: tuple[str, ...]) -> tuple[str | None, object]:
    for name in names:
        if name in raw:
            return name, raw[name]
    return None, None


def parse_policy(raw: object, index: int) -> Policy:
    fallback_id = f"policy[{index}]"
    if not isinstance(raw, dict):
        raise InputDataError(
            ERROR_CODES.POLICY_SCHEMA, fallback_id, "policy entry must be an object"
        )
    policy_id = raw.get("id", raw.get("policy_id", fallback_id))
    if not isinstance(policy_id, str) or not policy_id.strip():
        raise InputDataError(
            ERROR_CODES.POLICY_SCHEMA, fallback_id, "policy id must be a non-empty string", "id"
        )
    policy_id = policy_id.strip()
    if "priority" not in raw:
        raise InputDataError(
            ERROR_CODES.POLICY_SCHEMA, policy_id, "priority is required", "priority"
        )
    priority = _coerce_priority(raw["priority"], policy_id)
    action = str(raw.get("action", "")).strip().lower()
    if action not in {"allow", "deny"}:
        raise InputDataError(
            ERROR_CODES.ACTION_INVALID,
            policy_id,
            "action must be allow or deny",
            "action",
        )
    if "protocol" not in raw:
        raise InputDataError(
            ERROR_CODES.PROTOCOL_INVALID, policy_id, "protocol is required", "protocol"
        )
    protocols = _parse_protocols(raw["protocol"], policy_id)

    src_ports = parse_port_value(
        raw.get("src_port", raw.get("src_ports", "any")),
        entry_id=policy_id,
        field="src_port",
    )
    dst_ports = parse_port_value(
        raw.get("dst_port", raw.get("dst_ports", "any")),
        entry_id=policy_id,
        field="dst_port",
    )

    src_key, src_value = _first_present(raw, ("src", "source", "src_network", "src_ranges"))
    src_group_key, src_group_value = _first_present(raw, ("src_group", "source_group"))
    if src_key is None and src_group_key is None:
        raise InputDataError(
            ERROR_CODES.POLICY_SCHEMA, policy_id, "source network is required", "src"
        )
    src_intervals: list[Interval] = []
    if src_key is not None:
        src_intervals = parse_ipv4_values(src_value, entry_id=policy_id, field=src_key)
    src_group = None
    if src_group_key is not None:
        if not isinstance(src_group_value, str) or not src_group_value:
            raise InputDataError(
                ERROR_CODES.ADDRESS_GROUP_NOT_FOUND,
                policy_id,
                "source group name must be a non-empty string",
                src_group_key,
            )
        src_group = src_group_value

    dst_group_key, dst_group_value = _first_present(
        raw, ("dst_group", "destination_group", "address_group", "group")
    )
    dst_key, dst_value = _first_present(raw, ("dst", "destination", "dst_network"))
    dst_intervals: list[Interval] = []
    dst_group = None
    if dst_group_key is not None:
        if not isinstance(dst_group_value, str) or not dst_group_value:
            raise InputDataError(
                ERROR_CODES.ADDRESS_GROUP_NOT_FOUND,
                policy_id,
                "destination group name must be a non-empty string",
                dst_group_key,
            )
        dst_group = dst_group_value
    if dst_key is not None:
        dst_intervals = parse_ipv4_values(dst_value, entry_id=policy_id, field=dst_key)
    if dst_group is None and dst_key is None:
        raise InputDataError(
            ERROR_CODES.POLICY_SCHEMA,
            policy_id,
            "destination group or destination network is required",
            "dst_group",
        )

    decision_key_explicit = "decision_key" in raw or "tie_key" in raw
    decision_key = str(raw.get("decision_key", raw.get("tie_key", policy_id))).strip()
    if not decision_key:
        decision_key = policy_id

    return Policy(
        policy_id=policy_id,
        priority=priority,
        action=action,
        decision_key=decision_key,
        decision_key_explicit=decision_key_explicit,
        protocols=protocols,
        src_ports=src_ports,
        dst_ports=dst_ports,
        src_intervals=src_intervals,
        dst_intervals=dst_intervals,
        src_group=src_group,
        dst_group=dst_group,
        description=str(raw.get("description", "")),
        input_index=index,
    )


def load_address_groups(path: Path) -> dict[str, object]:
    payload = load_json(path, "address_groups")
    if isinstance(payload, dict) and isinstance(payload.get("groups"), dict):
        return payload["groups"]
    if isinstance(payload, dict):
        return payload
    raise InputDataError(
        ERROR_CODES.INPUT_FILE_INVALID,
        "address_groups",
        "address group file must contain an object named groups",
    )


def load_policies(path: Path) -> tuple[list[Policy], list[dict], list[str]]:
    payload = load_json(path, "policies")
    if isinstance(payload, dict):
        raw_policies = payload.get("policies")
    else:
        raw_policies = payload
    if not isinstance(raw_policies, list):
        raise InputDataError(
            ERROR_CODES.INPUT_FILE_INVALID, "policies", "policies input must be an array"
        )

    policies: list[Policy] = []
    errors: list[dict] = []
    all_policy_ids: list[str] = []
    id_counts: dict[str, int] = {}
    for index, raw in enumerate(raw_policies):
        fallback_id = f"policy[{index}]"
        if isinstance(raw, dict):
            candidate = raw.get("id", raw.get("policy_id"))
            policy_id = (
                candidate.strip()
                if isinstance(candidate, str) and candidate.strip()
                else fallback_id
            )
        else:
            policy_id = fallback_id
        if policy_id not in all_policy_ids:
            all_policy_ids.append(policy_id)
        if isinstance(raw, dict) and isinstance(
            raw.get("id", raw.get("policy_id")), str
        ):
            candidate = raw.get("id", raw.get("policy_id"))
            if candidate.strip():
                id_counts[candidate.strip()] = id_counts.get(candidate.strip(), 0) + 1
        try:
            policies.append(parse_policy(raw, index))
        except InputDataError as exc:
            errors.append(exc.to_dict())

    duplicate_ids = {policy_id for policy_id, count in id_counts.items() if count > 1}
    if duplicate_ids:
        kept: list[Policy] = []
        for policy in policies:
            if policy.policy_id in duplicate_ids:
                errors.append(
                    {
                        "code": ERROR_CODES.POLICY_ID_DUPLICATE,
                        "entry_id": policy.policy_id,
                        "field": "id",
                        "message": "policy id occurs more than once; all copies were skipped",
                    }
                )
            else:
                kept.append(policy)
        policies = kept

    tie_groups: dict[tuple[int, str], list[Policy]] = {}
    for policy in policies:
        tie_groups.setdefault((policy.priority, policy.decision_key), []).append(policy)
    invalid_tie_keys = {
        (priority, key)
        for (priority, key), group in tie_groups.items()
        if len(group) > 1
    }
    if invalid_tie_keys:
        kept = []
        for policy in policies:
            key = (policy.priority, policy.decision_key)
            if key in invalid_tie_keys:
                errors.append(
                    {
                        "code": ERROR_CODES.PRIORITY_TIE_NOT_DISTINGUISHABLE,
                        "entry_id": policy.policy_id,
                        "field": "decision_key",
                        "message": (
                            f"priority {policy.priority} and decision key "
                            f"{policy.decision_key!r} are not distinguishable"
                        ),
                    }
                )
            else:
                kept.append(policy)
        policies = kept

    return policies, errors, all_policy_ids


def load_config(path: Path) -> RuntimeConfig:
    if not path.exists():
        return RuntimeConfig()
    payload = load_json(path, "config")
    if not isinstance(payload, dict):
        raise InputDataError(
            ERROR_CODES.INPUT_FILE_INVALID, "config", "config must be an object"
        )
    default_action = str(payload.get("default_action", "deny")).lower()
    if default_action not in {"allow", "deny"}:
        raise InputDataError(
            ERROR_CODES.INPUT_FILE_INVALID,
            "config",
            "default_action must be allow or deny",
        )
    raw_order = payload.get("action_order", ["deny", "allow"])
    if not isinstance(raw_order, list) or not raw_order:
        raise InputDataError(
            ERROR_CODES.INPUT_FILE_INVALID,
            "config",
            "action_order must be a non-empty list",
        )
    action_order = tuple(str(item).lower() for item in raw_order)
    if set(action_order) != {"allow", "deny"}:
        raise InputDataError(
            ERROR_CODES.INPUT_FILE_INVALID,
            "config",
            "action_order must contain allow and deny exactly once",
        )
    return RuntimeConfig(
        default_action=default_action,
        action_order=action_order,
        snapshot_version=str(payload.get("snapshot_version", "working")),
    )

