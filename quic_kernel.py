#!/usr/bin/env python3
"""Deterministic QUIC migration and 0-RTT replay simulation kernel.

The kernel intentionally models only the state needed by the exercise:
connection paths, path-validation decisions, 0-RTT ticket use, latency
accounting, and replay-rejection aggregation.  It has no network or time
dependencies.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


SCHEMA_VERSION = "1.0"

OUTPUT_CONNECTIONS = "connection_migrations.json"
OUTPUT_DECISIONS = "request_decisions.json"
OUTPUT_LATENCY = "latency_ledger.json"
OUTPUT_HOTSPOTS = "replay_hotspots.json"
OUTPUT_ERRORS = "validation_errors.json"

EVENT_TYPE_ALIASES = {
    "connection_open": "connection_open",
    "connection_established": "connection_open",
    "open": "connection_open",
    "path_switch": "path_switch",
    "path_change": "path_switch",
    "migration": "path_switch",
    "path_validation_response": "path_validation_response",
    "path_validation_result": "path_validation_response",
    "path_validation": "path_validation_response",
    "validation_response": "path_validation_response",
    "zero_rtt_request": "zero_rtt_request",
    "zero_rtt": "zero_rtt_request",
    "0rtt_request": "zero_rtt_request",
    "request_0rtt": "zero_rtt_request",
}


class KernelInputError(Exception):
    """Raised when the input document cannot be interpreted at all."""


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _number(value: Any) -> int | float:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _duration(start: int | float, end: int | float) -> int | float:
    value = end - start
    if isinstance(value, float):
        value = round(value, 6)
    return _number(value)


def _canonical(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def _first_present(mapping: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _connection_id(event: dict[str, Any]) -> Optional[str]:
    value = _first_present(event, ("connection_id", "connectionId", "cid"))
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _event_type(event: dict[str, Any]) -> Optional[str]:
    value = _first_present(event, ("type", "event_type"))
    if not isinstance(value, str):
        return None
    return EVENT_TYPE_ALIASES.get(value.strip().lower())


def _timestamp(event: dict[str, Any]) -> int | float:
    value = _first_present(
        event, ("timestamp", "time", "timestamp_ms", "at_ms")
    )
    if not _is_number(value):
        raise ValueError("timestamp must be a finite JSON number in milliseconds")
    return _number(value)


def _valid_path(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, dict):
        return bool(value)
    if isinstance(value, list):
        return bool(value)
    return False


def _path_from_addresses(event: dict[str, Any]) -> Any:
    client = _first_present(
        event, ("client_address", "new_client_address", "address")
    )
    server = _first_present(event, ("server_address", "new_server_address"))
    if client is None:
        return None
    if not isinstance(client, str) or not client.strip():
        raise ValueError("client_address must be a non-empty string")
    if server is not None and (
        not isinstance(server, str) or not server.strip()
    ):
        raise ValueError("server_address must be a non-empty string")
    path: dict[str, Any] = {"client_address": client.strip()}
    if server is not None:
        path["server_address"] = server.strip()
    return path


def _extract_path(event: dict[str, Any], *, for_switch: bool) -> Any:
    if for_switch:
        keys = ("new_path", "to_path", "path")
    else:
        keys = ("path", "initial_path")
    if any(key in event for key in keys):
        value = _first_present(event, keys)
    else:
        value = _path_from_addresses(event)
    if not _valid_path(value):
        raise ValueError(
            "path must be a non-empty string, object, or array, "
            "or client_address must be supplied"
        )
    return copy.deepcopy(value)


def _session_parameters(event: dict[str, Any]) -> dict[str, Any]:
    if "session_params" in event:
        value = event["session_params"]
    elif "session" in event:
        value = event["session"]
    else:
        value = {}
    if not isinstance(value, dict):
        raise ValueError("session_params must be a JSON object")
    return copy.deepcopy(value)


def _optional_number(
    event: dict[str, Any], keys: tuple[str, ...], label: str
) -> Optional[int | float]:
    if not any(key in event for key in keys):
        return None
    value = _first_present(event, keys)
    if value is None:
        return None
    if not _is_number(value) or value < 0:
        raise ValueError(f"{label} must be a non-negative number")
    return _number(value)


def _error(
    code: str,
    message: str,
    *,
    event_index: Optional[int] = None,
    scope: str = "input",
    connection_id: Optional[str] = None,
    timestamp: Optional[int | float] = None,
    event_type: Optional[str] = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "message": message,
        "event_index": event_index,
        "scope": scope,
        "connection_id": connection_id,
        "timestamp": timestamp,
        "event_type": event_type,
    }


@dataclass(frozen=True)
class SimConfig:
    replay_window_ms: int | float
    ticket_retention_ms: Optional[int | float]
    ticket_ttl_ms: Optional[int | float]

    def as_output(self) -> dict[str, Any]:
        return {
            "replay_window_ms": self.replay_window_ms,
            "ticket_retention_ms": self.ticket_retention_ms,
            "ticket_ttl_ms": self.ticket_ttl_ms,
        }


@dataclass(frozen=True)
class TicketDefinition:
    ticket_id: str
    issued_at: Optional[int | float]
    expires_at: Optional[int | float]
    retention_ms: Optional[int | float]
    connection_id: Optional[str]


@dataclass
class MigrationState:
    migration_id: int
    switch_time: int | float
    old_path: Any
    new_path: Any
    challenge: dict[str, Any]
    validation_result: str = "pending"
    validation_time: Optional[int | float] = None
    completed_at: Optional[int | float] = None
    fallback_count: int = 0
    requests: list[dict[str, Any]] = field(default_factory=list)
    first_success_request: Optional[dict[str, Any]] = None

    def switch_latency_ms(self) -> Optional[int | float]:
        if self.first_success_request is None:
            return None
        return _duration(
            self.switch_time, self.first_success_request["timestamp"]
        )


@dataclass
class ConnectionState:
    connection_id: str
    opened_at: int | float
    initial_path: Any
    active_path: Any
    initial_session_parameters: dict[str, Any]
    session_parameters: dict[str, Any]
    mode: str = "open"
    migrations: list[MigrationState] = field(default_factory=list)
    fallback_count: int = 0


class Simulator:
    def __init__(
        self,
        config: SimConfig,
        ticket_definitions: dict[str, TicketDefinition],
        errors: list[dict[str, Any]],
    ) -> None:
        self.config = config
        self.ticket_definitions = ticket_definitions
        self.errors = errors
        self.connections: dict[str, ConnectionState] = {}
        self.decisions: list[dict[str, Any]] = []
        self.accepted_tickets: dict[str, dict[str, Any]] = {}
        self.ticket_observations: dict[str, dict[str, Any]] = {}
        self.last_timestamp: Optional[int | float] = None

    def process(self, events: list[Any]) -> None:
        for event_index, raw_event in enumerate(events):
            if not isinstance(raw_event, dict):
                self.errors.append(
                    _error(
                        "event_not_object",
                        "each event must be a JSON object",
                        event_index=event_index,
                        scope=f"events[{event_index}]",
                    )
                )
                continue

            connection_id = _connection_id(raw_event)
            event_type = _event_type(raw_event)
            try:
                timestamp = _timestamp(raw_event)
            except ValueError as exc:
                self.errors.append(
                    _error(
                        "invalid_timestamp",
                        str(exc),
                        event_index=event_index,
                        scope=f"events[{event_index}]",
                        connection_id=connection_id,
                        event_type=event_type,
                    )
                )
                continue

            if (
                self.last_timestamp is not None
                and timestamp < self.last_timestamp
            ):
                self.errors.append(
                    _error(
                        "timestamp_regression",
                        (
                            "event timestamp is earlier than the preceding "
                            "event timestamp"
                        ),
                        event_index=event_index,
                        scope=f"events[{event_index}]",
                        connection_id=connection_id,
                        timestamp=timestamp,
                        event_type=event_type,
                    )
                )
                continue
            self.last_timestamp = timestamp

            if event_type is None:
                self.errors.append(
                    _error(
                        "invalid_event_type",
                        "event type is missing or unsupported",
                        event_index=event_index,
                        scope=f"events[{event_index}]",
                        connection_id=connection_id,
                        timestamp=timestamp,
                    )
                )
                continue

            if connection_id is None:
                self.errors.append(
                    _error(
                        "missing_connection_id",
                        "connection_id must be a non-empty string",
                        event_index=event_index,
                        scope=f"events[{event_index}]",
                        timestamp=timestamp,
                        event_type=event_type,
                    )
                )
                continue

            handler = getattr(self, f"_handle_{event_type}")
            handler(
                raw_event,
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
            )

    def _event_error(
        self,
        code: str,
        message: str,
        *,
        event_index: int,
        timestamp: int | float,
        connection_id: str,
        event_type: str,
    ) -> None:
        self.errors.append(
            _error(
                code,
                message,
                event_index=event_index,
                scope=f"events[{event_index}]",
                connection_id=connection_id,
                timestamp=timestamp,
                event_type=event_type,
            )
        )

    def _handle_connection_open(
        self,
        event: dict[str, Any],
        *,
        event_index: int,
        timestamp: int | float,
        connection_id: str,
    ) -> None:
        if connection_id in self.connections:
            self._event_error(
                "duplicate_connection_open",
                "connection_id has already been opened",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="connection_open",
            )
            return
        try:
            path = _extract_path(event, for_switch=False)
            session_parameters = _session_parameters(event)
        except ValueError as exc:
            self._event_error(
                "invalid_connection_open",
                str(exc),
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="connection_open",
            )
            return

        self.connections[connection_id] = ConnectionState(
            connection_id=connection_id,
            opened_at=timestamp,
            initial_path=path,
            active_path=copy.deepcopy(path),
            initial_session_parameters=copy.deepcopy(session_parameters),
            session_parameters=session_parameters,
        )

    def _handle_path_switch(
        self,
        event: dict[str, Any],
        *,
        event_index: int,
        timestamp: int | float,
        connection_id: str,
    ) -> None:
        connection = self.connections.get(connection_id)
        if connection is None:
            self._event_error(
                "unknown_connection",
                "path switch refers to an unopened connection",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="path_switch",
            )
            return
        if connection.mode == "migrating":
            self._event_error(
                "path_switch_while_migrating",
                "a new path switch cannot start before validation completes",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="path_switch",
            )
            return
        try:
            new_path = _extract_path(event, for_switch=True)
        except ValueError as exc:
            self._event_error(
                "invalid_path_switch",
                str(exc),
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="path_switch",
            )
            return
        if _canonical(new_path) == _canonical(connection.active_path):
            self._event_error(
                "path_switch_to_active_path",
                "new path is identical to the active path",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="path_switch",
            )
            return

        migration_id = len(connection.migrations) + 1
        digest = hashlib.sha256(
            _canonical(
                {
                    "connection_id": connection_id,
                    "migration_id": migration_id,
                    "old_path": connection.active_path,
                    "new_path": new_path,
                    "switch_time": timestamp,
                }
            ).encode("utf-8")
        ).hexdigest()
        challenge = {
            "algorithm": "sha256",
            "challenge_id": f"pv-{digest[:16]}",
            "token": digest,
            "generated_at": timestamp,
        }
        connection.migrations.append(
            MigrationState(
                migration_id=migration_id,
                switch_time=timestamp,
                old_path=copy.deepcopy(connection.active_path),
                new_path=copy.deepcopy(new_path),
                challenge=challenge,
            )
        )
        connection.mode = "migrating"

    @staticmethod
    def _validation_result(value: Any) -> Optional[str]:
        if value is True:
            return "success"
        if value is False:
            return "failure"
        if isinstance(value, str):
            normalised = value.strip().lower()
            if normalised in {"success", "succeeded", "pass", "passed", "ok"}:
                return "success"
            if normalised in {"failure", "failed", "fail", "reject"}:
                return "failure"
        return None

    def _handle_path_validation_response(
        self,
        event: dict[str, Any],
        *,
        event_index: int,
        timestamp: int | float,
        connection_id: str,
    ) -> None:
        connection = self.connections.get(connection_id)
        if connection is None:
            self._event_error(
                "unknown_connection",
                "validation response refers to an unopened connection",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="path_validation_response",
            )
            return
        if connection.mode != "migrating" or not connection.migrations:
            self._event_error(
                "unexpected_path_validation",
                "no path validation is pending for this connection",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="path_validation_response",
            )
            return

        raw_result = _first_present(
            event, ("result", "validation_result", "status")
        )
        result = self._validation_result(raw_result)
        if result is None:
            self._event_error(
                "invalid_validation_result",
                "validation result must indicate success or failure",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="path_validation_response",
            )
            return

        migration = connection.migrations[-1]
        challenge_id = _first_present(
            event, ("challenge_id", "path_challenge_id")
        )
        if challenge_id is not None and (
            not isinstance(challenge_id, str)
            or challenge_id != migration.challenge["challenge_id"]
        ):
            self._event_error(
                "path_challenge_mismatch",
                "validation response does not match the pending challenge",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="path_validation_response",
            )
            return

        migration.validation_result = result
        migration.validation_time = timestamp
        migration.completed_at = timestamp
        if result == "success":
            connection.active_path = copy.deepcopy(migration.new_path)
            connection.mode = "validated"
        else:
            connection.mode = "validation_failed"

    def _ticket_metadata(
        self, event: dict[str, Any], ticket_id: str
    ) -> tuple[
        Optional[int | float],
        Optional[int | float],
        Optional[int | float],
        Optional[str],
    ]:
        ticket = self.ticket_definitions.get(ticket_id)
        issued_at = _optional_number(
            event, ("ticket_issued_at", "issued_at"), "ticket_issued_at"
        )
        expires_at = _optional_number(
            event, ("ticket_expires_at", "expires_at"), "ticket_expires_at"
        )
        retention_ms = _optional_number(
            event,
            ("ticket_retention_ms", "retention_ms"),
            "ticket_retention_ms",
        )
        connection_id = _first_present(
            event, ("ticket_connection_id",)
        )
        if connection_id is not None and (
            not isinstance(connection_id, str) or not connection_id.strip()
        ):
            raise ValueError("ticket_connection_id must be a non-empty string")
        if connection_id is not None:
            connection_id = connection_id.strip()

        if ticket is not None:
            if issued_at is None:
                issued_at = ticket.issued_at
            if expires_at is None:
                expires_at = ticket.expires_at
            if retention_ms is None:
                retention_ms = ticket.retention_ms
            if connection_id is None:
                connection_id = ticket.connection_id
        if retention_ms is None:
            retention_ms = self.config.ticket_retention_ms
        return issued_at, expires_at, retention_ms, connection_id

    def _handle_zero_rtt_request(
        self,
        event: dict[str, Any],
        *,
        event_index: int,
        timestamp: int | float,
        connection_id: str,
    ) -> None:
        connection = self.connections.get(connection_id)
        if connection is None:
            self._event_error(
                "unknown_connection",
                "0-RTT request refers to an unopened connection",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="zero_rtt_request",
            )
            return

        ticket_id = _first_present(event, ("ticket_id", "session_ticket_id"))
        fingerprint = _first_present(
            event,
            ("request_fingerprint", "fingerprint", "request_hash"),
        )
        endpoint = _first_present(
            event,
            ("endpoint", "target_endpoint", "business_api", "target_api"),
        )
        if not isinstance(ticket_id, str) or not ticket_id.strip():
            self._event_error(
                "missing_ticket_id",
                "ticket_id must be a non-empty string",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="zero_rtt_request",
            )
            return
        if not isinstance(fingerprint, str) or not fingerprint.strip():
            self._event_error(
                "missing_request_fingerprint",
                "request_fingerprint must be a non-empty string",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="zero_rtt_request",
            )
            return
        if not isinstance(endpoint, str) or not endpoint.strip():
            self._event_error(
                "missing_endpoint",
                "endpoint must be a non-empty string",
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="zero_rtt_request",
            )
            return

        ticket_id = ticket_id.strip()
        fingerprint = fingerprint.strip()
        endpoint = endpoint.strip()
        try:
            (
                issued_at,
                expires_at,
                retention_ms,
                ticket_connection_id,
            ) = self._ticket_metadata(event, ticket_id)
        except ValueError as exc:
            self._event_error(
                "invalid_ticket_metadata",
                str(exc),
                event_index=event_index,
                timestamp=timestamp,
                connection_id=connection_id,
                event_type="zero_rtt_request",
            )
            return

        migration = connection.migrations[-1] if connection.migrations else None
        decision: dict[str, Any] = {
            "event_index": event_index,
            "timestamp": timestamp,
            "connection_id": connection_id,
            "connection_state_at_arrival": connection.mode,
            "migration_id": migration.migration_id if migration else None,
            "ticket_id": ticket_id,
            "request_fingerprint": fingerprint,
            "endpoint": endpoint,
            "path_verified": False,
            "path_basis": None,
            "transport": "0rtt",
            "decision": None,
            "accepted_0rtt": False,
            "forwarded_to_1rtt": False,
            "final_result": None,
            "reason": None,
            "basis": [],
            "time_since_switch_ms": (
                _duration(migration.switch_time, timestamp)
                if migration
                else None
            ),
            "ticket_check": {
                "status": "not_checked",
                "reason": "path_validation_not_complete",
                "within_replay_window": None,
                "issued_at": issued_at,
                "expires_at": expires_at,
                "retention_ms": retention_ms,
                "age_ms": None,
                "first_accepted_use": None,
            },
        }

        if connection.mode == "migrating":
            self._record_path_fallback(
                connection,
                migration,
                decision,
                path_basis="migration_pending_validation",
                reason="path_validation_pending_1rtt_fallback",
                basis=(
                    "connection_migrating",
                    "path_validation_pending",
                    "ticket_replay_check_skipped",
                    "forwarded_via_1rtt",
                ),
            )
            return
        if connection.mode == "validation_failed":
            self._record_path_fallback(
                connection,
                migration,
                decision,
                path_basis="migration_validation_failed",
                reason="path_validation_failed_1rtt_fallback",
                basis=(
                    "connection_validation_failed",
                    "path_not_verified",
                    "ticket_replay_check_skipped",
                    "forwarded_via_1rtt",
                ),
            )
            return

        decision["path_verified"] = True
        decision["path_basis"] = "path_verified"
        decision["transport"] = "0rtt"
        self._decide_ticket(
            connection,
            migration,
            decision,
            issued_at=issued_at,
            expires_at=expires_at,
            retention_ms=retention_ms,
            ticket_connection_id=ticket_connection_id,
        )

    def _record_path_fallback(
        self,
        connection: ConnectionState,
        migration: Optional[MigrationState],
        decision: dict[str, Any],
        *,
        path_basis: str,
        reason: str,
        basis: tuple[str, ...],
    ) -> None:
        decision["path_basis"] = path_basis
        decision["transport"] = "1rtt"
        decision["decision"] = "fallback_1rtt"
        decision["accepted_0rtt"] = False
        decision["forwarded_to_1rtt"] = True
        decision["final_result"] = "fallback_1rtt"
        decision["reason"] = reason
        decision["basis"] = list(basis)
        if migration is not None:
            migration.fallback_count += 1
            migration.requests.append(copy.deepcopy(decision))
        connection.fallback_count += 1
        self.decisions.append(decision)

    def _decide_ticket(
        self,
        connection: ConnectionState,
        migration: Optional[MigrationState],
        decision: dict[str, Any],
        *,
        issued_at: Optional[int | float],
        expires_at: Optional[int | float],
        retention_ms: Optional[int | float],
        ticket_connection_id: Optional[str],
    ) -> None:
        timestamp = decision["timestamp"]
        ticket_id = decision["ticket_id"]
        fingerprint = decision["request_fingerprint"]
        ticket_check = decision["ticket_check"]
        observation = self.ticket_observations.setdefault(
            ticket_id,
            {
                "first_seen_at": timestamp,
                "presented_count": 0,
                "rejected_count": 0,
            },
        )
        observation["presented_count"] += 1

        reason: Optional[str] = None
        status = "rejected"
        basis: list[str] = ["path_verified"]
        age: Optional[int | float] = None
        expiry_source: Optional[str] = None

        if (
            ticket_connection_id is not None
            and ticket_connection_id != connection.connection_id
        ):
            reason = "ticket_connection_mismatch"
            basis.extend(
                ["ticket_bound_to_other_connection", "connection_binding_failed"]
            )
        elif issued_at is not None and timestamp < issued_at:
            age = _duration(issued_at, timestamp)
            reason = "ticket_not_yet_valid"
            basis.extend(["ticket_not_yet_valid", "request_before_issue"])
        elif expires_at is not None and timestamp > expires_at:
            age = _duration(issued_at, timestamp) if issued_at is not None else None
            expiry_source = "expires_at"
            reason = "ticket_expired"
            basis.extend(["ticket_expired", "request_after_expiry"])
        elif issued_at is not None:
            age = _duration(issued_at, timestamp)
            if retention_ms is not None and age > retention_ms:
                reason = "ticket_out_of_retention"
                basis.extend(
                    ["ticket_out_of_retention", "ticket_age_exceeds_retention"]
                )
        elif self.config.ticket_ttl_ms is not None:
            age = _duration(observation["first_seen_at"], timestamp)
            if age > self.config.ticket_ttl_ms:
                expiry_source = "first_seen_ttl"
                reason = "ticket_expired"
                basis.extend(
                    ["ticket_expired", "ticket_ttl_from_first_seen_exceeded"]
                )

        prior_use = self.accepted_tickets.get(ticket_id)
        within_window: Optional[bool] = None
        if reason is None:
            if prior_use is None:
                status = "accepted"
                reason = "accepted_first_ticket_use"
                basis.extend(
                    ["ticket_first_use", "ticket_not_expired"]
                )
                self.accepted_tickets[ticket_id] = {
                    "ticket_id": ticket_id,
                    "request_fingerprint": fingerprint,
                    "connection_id": connection.connection_id,
                    "endpoint": decision["endpoint"],
                    "timestamp": timestamp,
                    "event_index": decision["event_index"],
                }
                accepted_use = self.accepted_tickets[ticket_id]
            else:
                elapsed = _duration(prior_use["timestamp"], timestamp)
                within_window = elapsed <= self.config.replay_window_ms
                if prior_use["request_fingerprint"] == fingerprint:
                    reason = "replay_duplicate_ticket"
                    basis.extend(
                        [
                            "ticket_already_used",
                            "duplicate_request_fingerprint",
                        ]
                    )
                else:
                    reason = "replay_ticket_fingerprint_conflict"
                    basis.extend(
                        [
                            "ticket_already_used",
                            "different_request_fingerprint",
                        ]
                    )
                basis.append(
                    "prior_use_within_replay_window"
                    if within_window
                    else "prior_use_outside_replay_window"
                )

        if status == "rejected":
            observation["rejected_count"] += 1

        ticket_check.update(
            {
                "status": status,
                "reason": reason,
                "within_replay_window": within_window,
                "issued_at": issued_at,
                "expires_at": expires_at,
                "retention_ms": retention_ms,
                "age_ms": age,
                "expiry_source": expiry_source,
                "first_accepted_use": (
                    copy.deepcopy(prior_use)
                    if prior_use is not None
                    else (
                        copy.deepcopy(accepted_use)
                        if status == "accepted"
                        else None
                    )
                ),
            }
        )

        decision["decision"] = "accepted" if status == "accepted" else "rejected"
        decision["accepted_0rtt"] = status == "accepted"
        decision["forwarded_to_1rtt"] = False
        decision["final_result"] = (
            "accepted_0rtt" if status == "accepted" else "rejected"
        )
        decision["reason"] = reason
        decision["basis"] = basis

        if migration is not None:
            migration.requests.append(copy.deepcopy(decision))
            if status == "accepted" and migration.first_success_request is None:
                migration.first_success_request = {
                    "event_index": decision["event_index"],
                    "timestamp": timestamp,
                    "ticket_id": ticket_id,
                    "request_fingerprint": fingerprint,
                    "endpoint": decision["endpoint"],
                    "time_since_switch_ms": _duration(
                        migration.switch_time, timestamp
                    ),
                }
        self.decisions.append(decision)

    def outputs(self) -> dict[str, dict[str, Any]]:
        connections = self._connections_output()
        decisions = self._decisions_output()
        latency = self._latency_output()
        hotspots = self._hotspots_output()
        errors = self._errors_output()
        return {
            OUTPUT_CONNECTIONS: connections,
            OUTPUT_DECISIONS: decisions,
            OUTPUT_LATENCY: latency,
            OUTPUT_HOTSPOTS: hotspots,
            OUTPUT_ERRORS: errors,
        }

    def _connections_output(self) -> dict[str, Any]:
        connection_outputs: list[dict[str, Any]] = []
        for connection in self.connections.values():
            migrations: list[dict[str, Any]] = []
            for migration in connection.migrations:
                accepted_count = sum(
                    1
                    for request in migration.requests
                    if request["decision"] == "accepted"
                )
                rejected_count = sum(
                    1
                    for request in migration.requests
                    if request["decision"] == "rejected"
                )
                fallback_requests = sum(
                    1
                    for request in migration.requests
                    if request["decision"] == "fallback_1rtt"
                )
                migrations.append(
                    {
                        "migration_id": migration.migration_id,
                        "switch_time": migration.switch_time,
                        "old_path": copy.deepcopy(migration.old_path),
                        "new_path": copy.deepcopy(migration.new_path),
                        "path_validation_challenge": copy.deepcopy(
                            migration.challenge
                        ),
                        "status": migration.validation_result,
                        "validation_result": migration.validation_result,
                        "validation_time": migration.validation_time,
                        "completed_at": migration.completed_at,
                        "fallback_count": migration.fallback_count,
                        "fallback_request_count": fallback_requests,
                        "accepted_request_count": accepted_count,
                        "rejected_request_count": rejected_count,
                        "request_count": len(migration.requests),
                        "first_success_request": copy.deepcopy(
                            migration.first_success_request
                        ),
                        "switch_latency_ms": migration.switch_latency_ms(),
                        "requests": copy.deepcopy(migration.requests),
                    }
                )

            initial_keys = set(connection.initial_session_parameters)
            final_keys = set(connection.session_parameters)
            session_parameters_preserved = (
                connection.initial_session_parameters
                == connection.session_parameters
            )
            connection_outputs.append(
                {
                    "connection_id": connection.connection_id,
                    "opened_at": connection.opened_at,
                    "status": connection.mode,
                    "initial_path": copy.deepcopy(connection.initial_path),
                    "active_path": copy.deepcopy(connection.active_path),
                    "target_path": (
                        copy.deepcopy(connection.migrations[-1].new_path)
                        if connection.mode == "migrating"
                        else None
                    ),
                    "session_before": {
                        "path": copy.deepcopy(connection.initial_path),
                        "session_parameters": copy.deepcopy(
                            connection.initial_session_parameters
                        ),
                    },
                    "session_after": {
                        "path": copy.deepcopy(connection.active_path),
                        "session_parameters": copy.deepcopy(
                            connection.session_parameters
                        ),
                    },
                    "session_parameters_preserved": (
                        session_parameters_preserved
                    ),
                    "lost_session_parameter_keys": sorted(
                        initial_keys - final_keys
                    ),
                    "path_changed": _canonical(connection.initial_path)
                    != _canonical(connection.active_path),
                    "migration_count": len(connection.migrations),
                    "fallback_count": connection.fallback_count,
                    "migrations": migrations,
                }
            )

        validation_counts = {"success": 0, "failure": 0, "pending": 0}
        migration_count = 0
        for connection in self.connections.values():
            for migration in connection.migrations:
                migration_count += 1
                validation_counts[migration.validation_result] += 1

        return {
            "schema_version": SCHEMA_VERSION,
            "config": self.config.as_output(),
            "summary": {
                "connection_count": len(self.connections),
                "migrated_connection_count": sum(
                    1
                    for connection in self.connections.values()
                    if connection.migrations
                ),
                "migration_count": migration_count,
                "successful_validation_count": validation_counts["success"],
                "failed_validation_count": validation_counts["failure"],
                "pending_validation_count": validation_counts["pending"],
                "total_fallback_count": sum(
                    connection.fallback_count
                    for connection in self.connections.values()
                ),
            },
            "connections": connection_outputs,
        }

    def _decisions_output(self) -> dict[str, Any]:
        accepted_count = sum(
            1 for decision in self.decisions if decision["accepted_0rtt"]
        )
        rejected_count = sum(
            1
            for decision in self.decisions
            if decision["decision"] == "rejected"
        )
        fallback_count = sum(
            1
            for decision in self.decisions
            if decision["decision"] == "fallback_1rtt"
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "config": self.config.as_output(),
            "summary": {
                "request_count": len(self.decisions),
                "accepted_0rtt_count": accepted_count,
                "rejected_count": rejected_count,
                "fallback_1rtt_count": fallback_count,
            },
            "decisions": self.decisions,
        }

    def _latency_output(self) -> dict[str, Any]:
        connection_accounts: list[dict[str, Any]] = []
        all_accounts: list[dict[str, Any]] = []

        for connection in self.connections.values():
            accounts: list[dict[str, Any]] = []
            for migration in connection.migrations:
                latency = migration.switch_latency_ms()
                if migration.first_success_request is not None:
                    unmeasured_reason = None
                elif migration.validation_result == "pending":
                    unmeasured_reason = "path_validation_pending"
                elif migration.validation_result == "failure":
                    unmeasured_reason = "path_validation_failed"
                else:
                    unmeasured_reason = "no_accepted_0rtt_request"
                account = {
                    "connection_id": connection.connection_id,
                    "migration_id": migration.migration_id,
                    "switch_time": migration.switch_time,
                    "old_path": copy.deepcopy(migration.old_path),
                    "new_path": copy.deepcopy(migration.new_path),
                    "validation_result": migration.validation_result,
                    "fallback_count": migration.fallback_count,
                    "first_success_time": (
                        migration.first_success_request["timestamp"]
                        if migration.first_success_request is not None
                        else None
                    ),
                    "first_success_request": copy.deepcopy(
                        migration.first_success_request
                    ),
                    "latency_ms": latency,
                    "unmeasured_reason": unmeasured_reason,
                }
                accounts.append(account)
                all_accounts.append(copy.deepcopy(account))

            measured = [
                account["latency_ms"]
                for account in accounts
                if account["latency_ms"] is not None
            ]
            connection_accounts.append(
                {
                    "connection_id": connection.connection_id,
                    "switch_count": len(accounts),
                    "measured_switch_count": len(measured),
                    "total_latency_ms": sum(measured) if measured else 0,
                    "average_latency_ms": self._average(measured),
                    "max_latency_ms": max(measured) if measured else None,
                    "migrations": accounts,
                }
            )

        measured_all = [
            account["latency_ms"]
            for account in all_accounts
            if account["latency_ms"] is not None
        ]
        return {
            "schema_version": SCHEMA_VERSION,
            "accounting_basis": (
                "switch_time_to_first_accepted_0rtt_request"
            ),
            "summary": {
                "switch_count": len(all_accounts),
                "measured_switch_count": len(measured_all),
                "unmeasured_switch_count": len(all_accounts)
                - len(measured_all),
                "total_latency_ms": sum(measured_all) if measured_all else 0,
                "average_latency_ms": self._average(measured_all),
                "min_latency_ms": min(measured_all) if measured_all else None,
                "max_latency_ms": max(measured_all) if measured_all else None,
            },
            "connections": connection_accounts,
        }

    @staticmethod
    def _average(values: list[int | float]) -> Optional[int | float]:
        if not values:
            return None
        average = sum(values) / len(values)
        if isinstance(average, float):
            average = round(average, 6)
        return _number(average)

    def _hotspots_output(self) -> dict[str, Any]:
        by_endpoint: dict[str, list[dict[str, Any]]] = {}
        for decision in self.decisions:
            if decision["decision"] != "rejected":
                continue
            by_endpoint.setdefault(decision["endpoint"], []).append(decision)

        hotspots: list[dict[str, Any]] = []
        for endpoint, rejections in by_endpoint.items():
            reason_counts: dict[str, int] = {}
            ticket_counts: dict[str, int] = {}
            connection_ids: set[str] = set()
            for rejection in rejections:
                reason_counts[rejection["reason"]] = (
                    reason_counts.get(rejection["reason"], 0) + 1
                )
                ticket_counts[rejection["ticket_id"]] = (
                    ticket_counts.get(rejection["ticket_id"], 0) + 1
                )
                connection_ids.add(rejection["connection_id"])

            ordered_tickets = sorted(
                ticket_counts.items(), key=lambda item: (-item[1], item[0])
            )
            top_count = ordered_tickets[0][1]
            top_ticket_ids = [
                ticket_id
                for ticket_id, count in ordered_tickets
                if count == top_count
            ]
            hotspots.append(
                {
                    "endpoint": endpoint,
                    "rejection_count": len(rejections),
                    "reason_counts": reason_counts,
                    "ticket_ids": [
                        {"ticket_id": ticket_id, "rejection_count": count}
                        for ticket_id, count in ordered_tickets
                    ],
                    "top_ticket_id": ordered_tickets[0][0],
                    "top_ticket_ids": top_ticket_ids,
                    "top_ticket_rejection_count": top_count,
                    "connection_ids": sorted(connection_ids),
                    "first_rejected_at": min(
                        rejection["timestamp"] for rejection in rejections
                    ),
                    "last_rejected_at": max(
                        rejection["timestamp"] for rejection in rejections
                    ),
                    "rejections": [
                        {
                            "event_index": rejection["event_index"],
                            "timestamp": rejection["timestamp"],
                            "connection_id": rejection["connection_id"],
                            "migration_id": rejection["migration_id"],
                            "ticket_id": rejection["ticket_id"],
                            "request_fingerprint": rejection[
                                "request_fingerprint"
                            ],
                            "reason": rejection["reason"],
                            "within_replay_window": rejection[
                                "ticket_check"
                            ]["within_replay_window"],
                        }
                        for rejection in rejections
                    ],
                }
            )

        hotspots.sort(
            key=lambda hotspot: (
                -hotspot["rejection_count"],
                hotspot["endpoint"],
            )
        )
        hottest = hotspots[0] if hotspots else None
        return {
            "schema_version": SCHEMA_VERSION,
            "summary": {
                "replay_rejection_count": sum(
                    hotspot["rejection_count"] for hotspot in hotspots
                ),
                "affected_endpoint_count": len(hotspots),
                "affected_ticket_count": len(
                    {
                        decision["ticket_id"]
                        for decision in self.decisions
                        if decision["decision"] == "rejected"
                    }
                ),
                "hottest_endpoint": (
                    hottest["endpoint"] if hottest is not None else None
                ),
                "hottest_endpoint_rejection_count": (
                    hottest["rejection_count"]
                    if hottest is not None
                    else 0
                ),
                "hottest_endpoint_ticket_id": (
                    hottest["top_ticket_id"] if hottest is not None else None
                ),
            },
            "hotspots": hotspots,
        }

    def _errors_output(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "summary": {"error_count": len(self.errors)},
            "errors": self.errors,
        }


def _read_config(
    data: dict[str, Any], errors: list[dict[str, Any]]
) -> SimConfig:
    raw_config = data.get("config", {})
    if raw_config is None:
        raw_config = {}
    if not isinstance(raw_config, dict):
        errors.append(
            _error(
                "invalid_config",
                "config must be a JSON object",
                scope="config",
            )
        )
        raw_config = {}

    def config_number(
        keys: tuple[str, ...], default: Optional[int | float]
    ) -> Optional[int | float]:
        value = _first_present(raw_config, keys)
        if value is None:
            value = _first_present(data, keys)
        if value is None:
            return default
        if not _is_number(value) or value < 0:
            errors.append(
                _error(
                    "invalid_config_value",
                    f"{keys[0]} must be a non-negative number",
                    scope="config",
                )
            )
            return default
        return _number(value)

    replay_window = config_number(
        ("replay_window_ms", "replay_window"), None
    )
    if replay_window is None:
        errors.append(
            _error(
                "missing_replay_window",
                (
                    "config.replay_window_ms is required; "
                    "using 30000 for continued simulation"
                ),
                scope="config",
            )
        )
        replay_window = 30000

    ticket_retention = config_number(
        (
            "ticket_retention_ms",
            "ticket_max_age_ms",
            "ticket_retention_window_ms",
        ),
        None,
    )
    ticket_ttl = config_number(
        ("ticket_ttl_ms", "ticket_default_ttl_ms"), None
    )
    return SimConfig(
        replay_window_ms=replay_window,
        ticket_retention_ms=ticket_retention,
        ticket_ttl_ms=ticket_ttl,
    )


def _read_ticket_definitions(
    data: dict[str, Any], errors: list[dict[str, Any]]
) -> dict[str, TicketDefinition]:
    raw_tickets = data.get("tickets", [])
    if raw_tickets is None:
        raw_tickets = []

    entries: list[tuple[str, Any]]
    if isinstance(raw_tickets, dict):
        entries = [
            (ticket_id, definition)
            for ticket_id, definition in raw_tickets.items()
        ]
    elif isinstance(raw_tickets, list):
        entries = [
            (f"tickets[{index}]", definition)
            for index, definition in enumerate(raw_tickets)
        ]
    else:
        errors.append(
            _error(
                "invalid_tickets",
                "tickets must be an array or object",
                scope="tickets",
            )
        )
        return {}

    definitions: dict[str, TicketDefinition] = {}
    for source_index, (source_key, raw_definition) in enumerate(entries):
        scope = f"tickets[{source_index}]"
        if isinstance(raw_tickets, dict):
            ticket_id = source_key
            scope = f"tickets.{source_key}"
        else:
            if not isinstance(raw_definition, dict):
                errors.append(
                    _error(
                        "invalid_ticket_definition",
                        "ticket definition must be a JSON object",
                        scope=scope,
                    )
                )
                continue
            ticket_id = raw_definition.get("ticket_id")
        if isinstance(raw_definition, (int, float)) and not isinstance(
            raw_definition, bool
        ):
            raw_definition = {"issued_at": raw_definition}
        if not isinstance(raw_definition, dict):
            errors.append(
                _error(
                    "invalid_ticket_definition",
                    "ticket definition must be a JSON object",
                    scope=scope,
                )
            )
            continue
        if not isinstance(ticket_id, str) or not ticket_id.strip():
            errors.append(
                _error(
                    "missing_ticket_id",
                    "ticket definition requires a non-empty ticket_id",
                    scope=scope,
                )
            )
            continue
        ticket_id = ticket_id.strip()
        if ticket_id in definitions:
            errors.append(
                _error(
                    "duplicate_ticket_definition",
                    f"duplicate definition for ticket_id {ticket_id}",
                    scope=scope,
                )
            )
            continue

        try:
            issued_at = _optional_number(
                raw_definition,
                ("issued_at", "issue_time", "ticket_issued_at"),
                "issued_at",
            )
            expires_at = _optional_number(
                raw_definition,
                ("expires_at", "expiry_time", "ticket_expires_at"),
                "expires_at",
            )
            retention_ms = _optional_number(
                raw_definition,
                ("retention_ms", "ticket_retention_ms"),
                "retention_ms",
            )
        except ValueError as exc:
            errors.append(
                _error(
                    "invalid_ticket_definition",
                    str(exc),
                    scope=scope,
                )
            )
            continue
        connection_id = _first_present(
            raw_definition, ("connection_id", "connectionId", "cid")
        )
        if connection_id is not None and (
            not isinstance(connection_id, str) or not connection_id.strip()
        ):
            errors.append(
                _error(
                    "invalid_ticket_definition",
                    "connection_id must be a non-empty string",
                    scope=scope,
                )
            )
            continue
        definitions[ticket_id] = TicketDefinition(
            ticket_id=ticket_id,
            issued_at=issued_at,
            expires_at=expires_at,
            retention_ms=retention_ms,
            connection_id=(
                connection_id.strip()
                if isinstance(connection_id, str)
                else None
            ),
        )
    return definitions


def simulate(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if not isinstance(data, dict):
        raise KernelInputError("input document must be a JSON object")

    errors: list[dict[str, Any]] = []
    config = _read_config(data, errors)
    ticket_definitions = _read_ticket_definitions(data, errors)

    raw_events = data.get("events")
    if not isinstance(raw_events, list):
        errors.append(
            _error(
                "invalid_events",
                "events must be a JSON array",
                scope="events",
            )
        )
        raw_events = []

    simulator = Simulator(config, ticket_definitions, errors)
    simulator.process(raw_events)
    return simulator.outputs()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    text = (
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            separators=(",", ": "),
        )
        + "\n"
    )
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def run_kernel(
    input_path: str | Path, output_dir: str | Path
) -> dict[str, dict[str, Any]]:
    input_file = Path(input_path)
    try:
        with input_file.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        raise KernelInputError(f"cannot read input file: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise KernelInputError(f"invalid JSON input: {exc}") from exc

    outputs = simulate(data)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    for filename, payload in outputs.items():
        _write_json(destination / filename, payload)
    return outputs


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run the deterministic QUIC path migration and 0-RTT "
            "replay simulation kernel."
        )
    )
    parser.add_argument(
        "input_path",
        nargs="?",
        help="path to the JSON event input file",
    )
    parser.add_argument(
        "-i",
        "--input",
        dest="input_option",
        help="path to the JSON event input file",
    )
    parser.add_argument(
        "-o",
        "--out-dir",
        default="output",
        help="directory for generated reports (default: output)",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    input_path = args.input_option or args.input_path
    if input_path is None:
        parser.error("an input file is required (positional or --input)")

    try:
        outputs = run_kernel(input_path, args.out_dir)
    except (KernelInputError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    connections = outputs[OUTPUT_CONNECTIONS]["summary"]
    decisions = outputs[OUTPUT_DECISIONS]["summary"]
    errors = outputs[OUTPUT_ERRORS]["summary"]
    print(
        "processed "
        f"{connections['connection_count']} connection(s), "
        f"{decisions['request_count']} 0-RTT request(s), "
        f"{errors['error_count']} invalid event(s)"
    )
    print(f"reports written to {Path(args.out_dir)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
