from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .model import (
    MappingNote,
    NormalizedConfig,
    ReleaseDeclaration,
    ResourceCategory,
    ResourceRef,
    SessionConfig,
)


class ConfigError(ValueError):
    """Raised when a schema configuration cannot be normalized safely."""


_MILLISECOND_UNITS = {
    "ms",
    "msec",
    "msecs",
    "millisecond",
    "milliseconds",
    "millis",
}
_SECOND_UNITS = {
    "s",
    "sec",
    "secs",
    "second",
    "seconds",
}

_CATEGORY_ALIASES: dict[str, ResourceCategory] = {
    "upload_channel": ResourceCategory.UPLOAD_CHANNEL,
    "upload": ResourceCategory.UPLOAD_CHANNEL,
    "channel": ResourceCategory.UPLOAD_CHANNEL,
    "upload_slot": ResourceCategory.UPLOAD_CHANNEL,
    "upload_placeholder": ResourceCategory.UPLOAD_CHANNEL,
    "upload_place_holder": ResourceCategory.UPLOAD_CHANNEL,
    "1": ResourceCategory.UPLOAD_CHANNEL,
    "device_lock": ResourceCategory.DEVICE_LOCK,
    "lock": ResourceCategory.DEVICE_LOCK,
    "device_lock_token": ResourceCategory.DEVICE_LOCK,
    "lock_token": ResourceCategory.DEVICE_LOCK,
    "2": ResourceCategory.DEVICE_LOCK,
    "snapshot_handle": ResourceCategory.SNAPSHOT_HANDLE,
    "snapshot": ResourceCategory.SNAPSHOT_HANDLE,
    "snapshot_fd": ResourceCategory.SNAPSHOT_HANDLE,
    "snapshot_handle_fd": ResourceCategory.SNAPSHOT_HANDLE,
    "3": ResourceCategory.SNAPSHOT_HANDLE,
}

_CATEGORY_ORDER = {
    ResourceCategory.UPLOAD_CHANNEL: 0,
    ResourceCategory.DEVICE_LOCK: 1,
    ResourceCategory.SNAPSHOT_HANDLE: 2,
}


def _decimal_value(value: Any, field_path: str) -> Decimal:
    if isinstance(value, bool):
        raise ConfigError(f"{field_path} must be numeric, got boolean")
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ConfigError(f"{field_path} is not a numeric duration: {value!r}") from exc


def duration_to_ms(value: Any, unit: str, field_path: str) -> int:
    """Convert a declared duration to an exact integer millisecond scale."""
    amount = _decimal_value(value, field_path)
    normalized_unit = str(unit or "").strip().lower().replace("-", "_")
    if normalized_unit in _MILLISECOND_UNITS:
        converted = amount
        factor = Decimal(1)
    elif normalized_unit in _SECOND_UNITS:
        converted = amount * Decimal(1000)
        factor = Decimal(1000)
    else:
        raise ConfigError(
            f"{field_path} uses unsupported unit {unit!r}; expected seconds or milliseconds"
        )
    if converted != converted.to_integral_value():
        raise ConfigError(
            f"{field_path} converts to non-integer milliseconds: {value}{unit} -> {converted}ms"
        )
    result = int(converted)
    if result < 0:
        raise ConfigError(f"{field_path} duration must be non-negative: {value}{unit}")
    return result


def normalize_category(raw_type: Any, field_path: str) -> ResourceCategory:
    if isinstance(raw_type, int) and not isinstance(raw_type, bool):
        key = str(raw_type)
    else:
        key = str(raw_type).strip().lower().replace("-", "_").replace(" ", "_")
    category = _CATEGORY_ALIASES.get(key)
    if category is None:
        raise ConfigError(f"{field_path} has unknown resource enum: {raw_type!r}")
    return category


def _display_duration(value: Any, unit: str) -> str:
    return f"{value}{unit}"


def _resolve_resource(
    resources: tuple[ResourceRef, ...], target: str, field_path: str
) -> ResourceRef:
    for resource in resources:
        if target in (resource.local_id, resource.canonical_id):
            return resource
    raise ConfigError(f"{field_path} targets unknown resource: {target!r}")


def _note(
    field_path: str, raw_value: Any, normalized_value: str, rule: str
) -> MappingNote:
    if not isinstance(raw_value, str):
        raw_text = json.dumps(raw_value, ensure_ascii=False, sort_keys=True)
    else:
        raw_text = raw_value
    return MappingNote(field_path, raw_text, normalized_value, rule)


def _build_release(
    order: int,
    raw_declaration: str,
    target: str,
    resources: tuple[ResourceRef, ...],
    field_path: str,
    notes: list[MappingNote],
) -> ReleaseDeclaration:
    resource = _resolve_resource(resources, target, field_path)
    action = f"RELEASE_{resource.category.value}"
    notes.append(
        _note(
            f"{field_path}.action",
            raw_declaration,
            f"{action} -> {resource.canonical_id}",
            "schema action verb resolves through target resource category",
        )
    )
    return ReleaseDeclaration(
        order=order,
        action=action,
        resource_id=resource.canonical_id,
        target_local=resource.local_id,
        raw_declaration=raw_declaration,
    )


def _parse_v1(data: dict[str, Any], source_path: str) -> NormalizedConfig:
    notes: list[MappingNote] = []
    sessions: list[SessionConfig] = []
    for session_index, raw_session in enumerate(data.get("sessions", [])):
        path = f"$.sessions[{session_index}]"
        native_session = str(raw_session["sid"])
        canonical_session = str(raw_session["coordination_key"])
        terminal = raw_session.get("terminal", {})
        native_terminal = str(terminal.get("tid", ""))
        canonical_terminal = str(terminal.get("logical_key", ""))
        lease_raw = raw_session["lease_seconds"]
        lease_ms = duration_to_ms(lease_raw, "seconds", f"{path}.lease_seconds")
        warning_raw = raw_session.get("warning_seconds", max(1, lease_ms // 1000 // 10))
        warning_ms = duration_to_ms(
            warning_raw, "seconds", f"{path}.warning_seconds"
        )
        notes.extend(
            [
                _note(
                    f"{path}.sid", native_session, canonical_session,
                    "legacy session id maps to coordination logical key",
                ),
                _note(
                    f"{path}.terminal.tid", native_terminal, canonical_terminal,
                    "legacy terminal id maps to logical terminal key",
                ),
                _note(
                    f"{path}.lease_seconds",
                    _display_duration(lease_raw, "s"),
                    f"{lease_ms}ms",
                    "seconds multiplied by 1000 into integer milliseconds",
                ),
                _note(
                    f"{path}.warning_seconds",
                    _display_duration(warning_raw, "s"),
                    f"{warning_ms}ms",
                    "seconds multiplied by 1000 into integer milliseconds",
                ),
            ]
        )
        resources: list[ResourceRef] = []
        for resource_index, raw_resource in enumerate(raw_session.get("resources", [])):
            resource_path = f"{path}.resources[{resource_index}]"
            category = normalize_category(raw_resource["kind"], f"{resource_path}.kind")
            local_id = str(raw_resource["id"])
            canonical_id = str(raw_resource["logical_key"])
            resources.append(
                ResourceRef(
                    canonical_id=canonical_id,
                    category=category,
                    local_id=local_id,
                    schema_enum=str(raw_resource["kind"]),
                    logical_key_field="logical_key",
                )
            )
            notes.append(
                _note(
                    f"{resource_path}.kind",
                    str(raw_resource["kind"]),
                    category.value,
                    "legacy kind alias maps to unified resource category",
                )
            )
            notes.append(
                _note(
                    f"{resource_path}.id",
                    local_id,
                    canonical_id,
                    "native resource id resolves to stable canonical resource key",
                )
            )
        resource_tuple = tuple(resources)
        releases: list[ReleaseDeclaration] = []
        for order, raw_policy in enumerate(raw_session.get("release_policy", []), start=1):
            declaration = str(raw_policy)
            verb, separator, target = declaration.partition(":")
            if not separator or not target:
                raise ConfigError(f"{path}.release_policy[{order - 1}] must be verb:target")
            releases.append(
                _build_release(
                    order,
                    declaration,
                    target,
                    resource_tuple,
                    f"{path}.release_policy[{order - 1}]",
                    notes,
                )
            )
        sessions.append(
            SessionConfig(
                session_id=canonical_session,
                terminal_id=canonical_terminal,
                native_session_id=native_session,
                native_terminal_id=native_terminal,
                lease_ms=lease_ms,
                warning_ms=warning_ms,
                resources=resource_tuple,
                releases=tuple(releases),
                provenance=tuple(notes),
                raw_lease_display=_display_duration(lease_raw, "seconds"),
                raw_warning_display=_display_duration(warning_raw, "seconds"),
            )
        )
        notes = []
    return _build_config(data, source_path, sessions)


def _parse_v2(data: dict[str, Any], source_path: str) -> NormalizedConfig:
    sessions: list[SessionConfig] = []
    session_map = data.get("session_map", {})
    for session_index, (map_key, raw_session) in enumerate(session_map.items()):
        path = f"$.session_map.{map_key}"
        notes: list[MappingNote] = []
        native_session = str(raw_session.get("sessionUuid", map_key))
        canonical_session = str(raw_session["canonicalSessionId"])
        terminal = raw_session.get("terminal", {})
        native_terminal = str(terminal.get("terminalId", ""))
        canonical_terminal = str(terminal["canonicalTerminalId"])
        lease = raw_session["lease"]
        lease_ms = duration_to_ms(
            lease.get("value"), lease.get("unit", "ms"), f"{path}.lease"
        )
        warning = raw_session.get("warningLead", {"value": max(1, lease_ms // 10), "unit": "ms"})
        warning_ms = duration_to_ms(
            warning.get("value"), warning.get("unit", "ms"), f"{path}.warningLead"
        )
        notes.extend(
            [
                _note(f"{path}.sessionUuid", native_session, canonical_session, "UUID maps to canonical session"),
                _note(f"{path}.terminal.terminalId", native_terminal, canonical_terminal, "terminal UUID maps to canonical terminal"),
                _note(
                    f"{path}.lease",
                    json.dumps(lease, ensure_ascii=False, sort_keys=True),
                    f"{lease_ms}ms",
                    "nested duration unit is normalized to integer milliseconds",
                ),
                _note(
                    f"{path}.warningLead",
                    json.dumps(warning, ensure_ascii=False, sort_keys=True),
                    f"{warning_ms}ms",
                    "warning lead unit is normalized to integer milliseconds",
                ),
            ]
        )
        resources: list[ResourceRef] = []
        for resource_index, raw_resource in enumerate(raw_session.get("resourceBindings", [])):
            resource_path = f"{path}.resourceBindings[{resource_index}]"
            category = normalize_category(raw_resource["resourceType"], f"{resource_path}.resourceType")
            local_id = str(raw_resource["resourceId"])
            canonical_id = str(raw_resource["canonicalKey"])
            resources.append(
                ResourceRef(
                    canonical_id=canonical_id,
                    category=category,
                    local_id=local_id,
                    schema_enum=str(raw_resource["resourceType"]),
                    logical_key_field="canonicalKey",
                )
            )
            notes.append(_note(f"{resource_path}.resourceType", str(raw_resource["resourceType"]), category.value, "mixed enum alias maps to unified category"))
            notes.append(_note(f"{resource_path}.resourceId", local_id, canonical_id, "resource UUID maps to canonical resource key"))
        resource_tuple = tuple(resources)
        releases: list[ReleaseDeclaration] = []
        for order, raw_action in enumerate(raw_session.get("teardownActions", []), start=1):
            action_path = f"{path}.teardownActions[{order - 1}]"
            raw_declaration = json.dumps(raw_action, ensure_ascii=False, sort_keys=True)
            target = str(raw_action.get("target", raw_action.get("targetId", "")))
            releases.append(
                _build_release(order, raw_declaration, target, resource_tuple, action_path, notes)
            )
        sessions.append(
            SessionConfig(
                session_id=canonical_session,
                terminal_id=canonical_terminal,
                native_session_id=native_session,
                native_terminal_id=native_terminal,
                lease_ms=lease_ms,
                warning_ms=warning_ms,
                resources=resource_tuple,
                releases=tuple(releases),
                provenance=tuple(notes),
                raw_lease_display=json.dumps(lease, ensure_ascii=False, sort_keys=True),
                raw_warning_display=json.dumps(warning, ensure_ascii=False, sort_keys=True),
            )
        )
    return _build_config(data, source_path, sessions)


def _parse_v3(data: dict[str, Any], source_path: str) -> NormalizedConfig:
    entries = data.get("engineering", {}).get("entries", [])
    sessions: list[SessionConfig] = []
    for session_index, raw_session in enumerate(entries):
        path = f"$.engineering.entries[{session_index}]"
        notes: list[MappingNote] = []
        session_ref = raw_session["session"]
        terminal_ref = raw_session["terminal"]
        native_session = str(session_ref.get("code", ""))
        canonical_session = str(session_ref["logical_ref"])
        native_terminal = str(terminal_ref.get("code", ""))
        canonical_terminal = str(terminal_ref["logical_ref"])
        lease = raw_session["leaseDuration"]
        lease_ms = duration_to_ms(lease.get("amount"), lease.get("unit", "s"), f"{path}.leaseDuration")
        warning = raw_session.get(
            "expiryWarning", {"amount": max(1, lease_ms / 1000 / 10), "unit": "s"}
        )
        warning_ms = duration_to_ms(warning.get("amount"), warning.get("unit", "s"), f"{path}.expiryWarning")
        notes.extend(
            [
                _note(f"{path}.session.code", native_session, canonical_session, "code enum-style session id maps to logical ref"),
                _note(f"{path}.terminal.code", native_terminal, canonical_terminal, "terminal code maps to logical terminal ref"),
                _note(
                    f"{path}.leaseDuration",
                    json.dumps(lease, ensure_ascii=False, sort_keys=True),
                    f"{lease_ms}ms",
                    "decimal seconds are converted exactly to integer milliseconds",
                ),
                _note(
                    f"{path}.expiryWarning",
                    json.dumps(warning, ensure_ascii=False, sort_keys=True),
                    f"{warning_ms}ms",
                    "decimal seconds are converted exactly to integer milliseconds",
                ),
            ]
        )
        resources: list[ResourceRef] = []
        for resource_index, raw_resource in enumerate(raw_session.get("resources", [])):
            resource_path = f"{path}.resources[{resource_index}]"
            category = normalize_category(raw_resource["type_code"], f"{resource_path}.type_code")
            local_id = str(raw_resource["ref"])
            canonical_id = str(raw_resource["logical_ref"])
            resources.append(
                ResourceRef(
                    canonical_id=canonical_id,
                    category=category,
                    local_id=local_id,
                    schema_enum=f"code:{raw_resource['type_code']}",
                    logical_key_field="logical_ref",
                )
            )
            notes.append(_note(f"{resource_path}.type_code", str(raw_resource["type_code"]), category.value, "numeric type code maps through 1/2/3 resource enum"))
            notes.append(_note(f"{resource_path}.ref", local_id, canonical_id, "resource ref maps to stable logical resource ref"))
        resource_tuple = tuple(resources)
        releases: list[ReleaseDeclaration] = []
        for order, raw_action in enumerate(raw_session.get("releaseDeclarations", []), start=1):
            action_path = f"{path}.releaseDeclarations[{order - 1}]"
            raw_declaration = json.dumps(raw_action, ensure_ascii=False, sort_keys=True)
            target = str(raw_action.get("target_ref", ""))
            releases.append(
                _build_release(order, raw_declaration, target, resource_tuple, action_path, notes)
            )
        sessions.append(
            SessionConfig(
                session_id=canonical_session,
                terminal_id=canonical_terminal,
                native_session_id=native_session,
                native_terminal_id=native_terminal,
                lease_ms=lease_ms,
                warning_ms=warning_ms,
                resources=resource_tuple,
                releases=tuple(releases),
                provenance=tuple(notes),
                raw_lease_display=json.dumps(lease, ensure_ascii=False, sort_keys=True),
                raw_warning_display=json.dumps(warning, ensure_ascii=False, sort_keys=True),
            )
        )
    return _build_config(data, source_path, sessions)


def _build_config(
    data: dict[str, Any], source_path: str, sessions: list[SessionConfig]
) -> NormalizedConfig:
    if not sessions:
        raise ConfigError(f"{source_path} contains no sessions")
    sessions.sort(key=lambda session: session.session_id)
    seen_sessions: set[str] = set()
    resource_index: dict[str, ResourceRef] = {}
    for session in sessions:
        if session.session_id in seen_sessions:
            raise ConfigError(f"duplicate canonical session id: {session.session_id}")
        seen_sessions.add(session.session_id)
        if session.warning_ms >= session.lease_ms:
            raise ConfigError(
                f"session {session.session_id} warning {session.warning_ms} >= lease {session.lease_ms}"
            )
        resource_ids = [resource.canonical_id for resource in session.resources]
        if len(resource_ids) != len(set(resource_ids)):
            raise ConfigError(f"session {session.session_id} has duplicate canonical resources")
        release_targets = [release.resource_id for release in session.releases]
        if sorted(release_targets) != sorted(resource_ids):
            raise ConfigError(
                f"session {session.session_id} release declarations do not cover every resource exactly once: "
                f"resources={resource_ids}, releases={release_targets}"
            )
        for resource in session.resources:
            existing = resource_index.get(resource.canonical_id)
            if existing is not None and existing.category != resource.category:
                raise ConfigError(
                    f"resource {resource.canonical_id} has conflicting categories: "
                    f"{existing.category} vs {resource.category}"
                )
            resource_index.setdefault(resource.canonical_id, resource)
    return NormalizedConfig(
        schema_id=str(data.get("schema", "unknown")),
        schema_version=str(data.get("schema_version", data.get("version", "unknown"))),
        source_path=source_path,
        sessions=tuple(sessions),
        resource_index=resource_index,
    )


def normalize_config_data(data: dict[str, Any], source_path: str = "<memory>") -> NormalizedConfig:
    schema_id = str(data.get("schema", ""))
    if schema_id.startswith("tree-coordination/session-config@1") or data.get("dialect") == "legacy_flat":
        return _parse_v1(data, source_path)
    if schema_id.startswith("coordination.session/v2") or data.get("dialect") == "nested_units":
        return _parse_v2(data, source_path)
    if schema_id.startswith("tree.session.config/v3") or data.get("dialect") == "code_enum_decimal_seconds":
        return _parse_v3(data, source_path)
    raise ConfigError(f"unsupported schema dialect in {source_path}: {schema_id!r}")


def normalize_config_file(path: str | Path) -> NormalizedConfig:
    config_path = Path(path)
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid JSON config {config_path}: {exc}") from exc
    return normalize_config_data(data, str(config_path))


def load_configs(config_dir: str | Path) -> list[NormalizedConfig]:
    directory = Path(config_dir)
    paths = sorted(directory.glob("coordination_schema_v*.json"))
    if len(paths) != 3:
        raise ConfigError(f"expected exactly three schema configs in {directory}, found {len(paths)}")
    return [normalize_config_file(path) for path in paths]


def canonical_model_signature(config: NormalizedConfig) -> tuple[tuple[Any, ...], ...]:
    """A schema-independent semantic signature used by cross-version checks."""
    signature: list[tuple[Any, ...]] = []
    for session in config.sessions:
        signature.append(
            (
                session.session_id,
                session.terminal_id,
                session.lease_ms,
                session.warning_ms,
                tuple(
                    (resource.canonical_id, resource.category.value)
                    for resource in sorted(session.resources, key=lambda item: item.canonical_id)
                ),
                tuple(
                    (release.order, release.action, release.resource_id)
                    for release in sorted(session.releases, key=lambda item: item.order)
                ),
            )
        )
    return tuple(signature)
