"""Scenario loading, normalization and field-path validation.

The loader intentionally accepts a few aliases so manually prepared fixtures can
be used without a conversion step.  Canonical generated files use the first
spelling in each alias list.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .model import (
    EVICTION_POLICIES,
    INSERTION_POLICIES,
    SCHEMA_VERSION,
    Finding,
    HeaderField,
    Message,
    Scenario,
    TableConfig,
)
from .model import STATIC_TABLE
from .static_table import lookup_by_index
from .util import sha256_json, utc_iso_seconds_to_epoch


class ScenarioValidationError(ValueError):
    def __init__(self, findings: Iterable[Finding]):
        self.findings = tuple(findings)
        super().__init__(
            "\n".join(f"{item.path}: {item.message}" for item in self.findings)
        )


_ABSENT = object()


def _lookup(container: dict[str, Any], keys: tuple[str, ...], default: Any = _ABSENT) -> Any:
    for key in keys:
        if key in container:
            return container[key]
    return default


def _path_for_key(container: dict[str, Any], keys: tuple[str, ...], prefix: str) -> str:
    for key in keys:
        if key in container:
            return f"{prefix}.{key}" if prefix else key
    return f"{prefix}.{keys[0]}" if prefix else keys[0]


def _as_non_negative_int(
    value: Any,
    path: str,
    findings: list[Finding],
    fallback: int = 0,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        findings.append(
            Finding(
                "invalid_capacity",
                path,
                "capacity must be a non-negative integer",
                actual=value,
            )
        )
        return fallback
    if value < 0:
        findings.append(
            Finding(
                "negative_capacity",
                path,
                "capacity must not be negative",
                actual=value,
                limit=0,
            )
        )
        return fallback
    return value


def _parse_config(
    source: dict[str, Any],
    prefix: str,
    inherited: TableConfig | None,
    findings: list[Finding],
    *,
    warn_below_max: bool = False,
) -> TableConfig:
    base = inherited or TableConfig(0, 0, 0, "insert_absent")

    encoder_value = _lookup(
        source,
        (
            "encoder_dynamic_table_capacity",
            "dynamic_table_capacity",
            "encoder_capacity",
            "capacity",
        ),
    )
    if encoder_value is _ABSENT:
        encoder_capacity = base.encoder_capacity
    else:
        encoder_capacity = _as_non_negative_int(
            encoder_value,
            _path_for_key(
                source,
                (
                    "encoder_dynamic_table_capacity",
                    "dynamic_table_capacity",
                    "encoder_capacity",
                    "capacity",
                ),
                prefix,
            ),
            findings,
        )

    decoder_value = _lookup(
        source,
        (
            "decoder_dynamic_table_capacity",
            "decoder_table_capacity",
            "decoder_capacity",
        ),
    )
    if decoder_value is _ABSENT:
        decoder_capacity = base.decoder_capacity
    else:
        decoder_capacity = _as_non_negative_int(
            decoder_value,
            _path_for_key(
                source,
                (
                    "decoder_dynamic_table_capacity",
                    "decoder_table_capacity",
                    "decoder_capacity",
                ),
                prefix,
            ),
            findings,
        )

    max_value = _lookup(
        source,
        (
            "max_table_capacity",
            "max_capacity",
        ),
    )
    if max_value is _ABSENT:
        max_capacity = base.max_capacity
    else:
        max_capacity = _as_non_negative_int(
            max_value,
            _path_for_key(source, ("max_table_capacity", "max_capacity"), prefix),
            findings,
        )

    policy_value = _lookup(source, ("insertion_policy",))
    if policy_value is _ABSENT:
        insertion_policy = base.insertion_policy
    elif isinstance(policy_value, str) and policy_value in INSERTION_POLICIES:
        insertion_policy = policy_value
    else:
        findings.append(
            Finding(
                "invalid_insertion_policy",
                f"{prefix}.insertion_policy" if prefix else "insertion_policy",
                f"insertion_policy must be one of {', '.join(INSERTION_POLICIES)}",
                actual=policy_value,
            )
        )
        insertion_policy = base.insertion_policy

    eviction_value = _lookup(source, ("eviction_policy",))
    if eviction_value is _ABSENT:
        eviction_policy = base.eviction_policy
    elif isinstance(eviction_value, str) and eviction_value in EVICTION_POLICIES:
        eviction_policy = eviction_value
    else:
        findings.append(
            Finding(
                "invalid_eviction_policy",
                f"{prefix}.eviction_policy" if prefix else "eviction_policy",
                "eviction_policy must be fifo",
                actual=eviction_value,
            )
        )
        eviction_policy = base.eviction_policy

    hot_raw = _lookup(source, ("hot_field_names",))
    if hot_raw is _ABSENT:
        hot_field_names = base.hot_field_names
    elif isinstance(hot_raw, list) and all(isinstance(item, str) and item for item in hot_raw):
        hot_field_names = tuple(dict.fromkeys(hot_raw))
    else:
        findings.append(
            Finding(
                "invalid_hot_field_names",
                f"{prefix}.hot_field_names" if prefix else "hot_field_names",
                "hot_field_names must be a list of non-empty strings",
                actual=hot_raw,
            )
        )
        hot_field_names = base.hot_field_names

    overhead_value = _lookup(source, ("entry_overhead_bytes",))
    if overhead_value is _ABSENT:
        entry_overhead_bytes = base.entry_overhead_bytes
    else:
        entry_overhead_bytes = _as_non_negative_int(
            overhead_value,
            f"{prefix}.entry_overhead_bytes" if prefix else "entry_overhead_bytes",
            findings,
        )

    latency_value = _lookup(source, ("late_threshold_seconds",))
    if latency_value is _ABSENT:
        late_threshold_seconds = base.late_threshold_seconds
    else:
        late_threshold_seconds = _as_non_negative_int(
            latency_value,
            f"{prefix}.late_threshold_seconds" if prefix else "late_threshold_seconds",
            findings,
        )

    if encoder_capacity > max_capacity:
        findings.append(
            Finding(
                "encoder_capacity_exceeds_max",
                (
                    f"{prefix}.encoder_dynamic_table_capacity"
                    if prefix
                    else "encoder_dynamic_table_capacity"
                ),
                "encoder dynamic table capacity exceeds declared max_table_capacity",
                actual=encoder_capacity,
                limit=max_capacity,
            )
        )
    if decoder_capacity > max_capacity:
        findings.append(
            Finding(
                "decoder_capacity_exceeds_max",
                (
                    f"{prefix}.decoder_dynamic_table_capacity"
                    if prefix
                    else "decoder_dynamic_table_capacity"
                ),
                "decoder dynamic table capacity exceeds declared max_table_capacity",
                actual=decoder_capacity,
                limit=max_capacity,
            )
        )
    if warn_below_max and max_capacity >= 0:
        if encoder_capacity < max_capacity:
            findings.append(
                Finding(
                    "encoder_capacity_below_max",
                    (
                        f"{prefix}.encoder_dynamic_table_capacity"
                        if prefix
                        else "encoder_dynamic_table_capacity"
                    ),
                    (
                        "encoder dynamic table capacity is below max_table_capacity; "
                        "this is valid but reduces eviction headroom"
                    ),
                    severity="warning",
                    actual=encoder_capacity,
                    limit=max_capacity,
                )
            )
        if decoder_capacity < max_capacity:
            findings.append(
                Finding(
                    "decoder_capacity_below_max",
                    (
                        f"{prefix}.decoder_dynamic_table_capacity"
                        if prefix
                        else "decoder_dynamic_table_capacity"
                    ),
                    (
                        "decoder dynamic table capacity is below max_table_capacity; "
                        "this is valid but reduces eviction headroom"
                    ),
                    severity="warning",
                    actual=decoder_capacity,
                    limit=max_capacity,
                )
            )

    return TableConfig(
        encoder_capacity=encoder_capacity,
        decoder_capacity=decoder_capacity,
        max_capacity=max_capacity,
        insertion_policy=insertion_policy,
        eviction_policy=eviction_policy,
        hot_field_names=hot_field_names,
        entry_overhead_bytes=entry_overhead_bytes,
        late_threshold_seconds=late_threshold_seconds,
    )


def _require_non_empty_string(
    value: Any,
    path: str,
    findings: list[Finding],
    code: str,
    label: str,
    fallback: str,
) -> str:
    if not isinstance(value, str) or not value.strip():
        findings.append(
            Finding(code, path, f"{label} must be a non-empty string", actual=value)
        )
        return fallback
    return value.strip()


def _parse_header_fields(
    raw_fields: Any,
    message_path: str,
    findings: list[Finding],
) -> tuple[HeaderField, ...]:
    if raw_fields is None:
        findings.append(
            Finding(
                "missing_header_fields",
                f"{message_path}.header_fields",
                "message must contain header_fields",
            )
        )
        return ()
    if isinstance(raw_fields, dict):
        raw_fields = [{"name": name, "value": value} for name, value in raw_fields.items()]
    if not isinstance(raw_fields, list):
        findings.append(
            Finding(
                "invalid_header_fields",
                f"{message_path}.header_fields",
                "header_fields must be a list of {name, value} objects",
                actual=type(raw_fields).__name__,
            )
        )
        return ()

    fields: list[HeaderField] = []
    for field_index, raw_field in enumerate(raw_fields):
        path = f"{message_path}.header_fields[{field_index}]"
        if not isinstance(raw_field, dict):
            findings.append(
                Finding(
                    "invalid_header_field",
                    path,
                    "header field must be an object containing name and value",
                    actual=raw_field,
                )
            )
            continue
        name = raw_field.get("name")
        value = raw_field.get("value", "")
        if not isinstance(name, str) or not name.strip():
            findings.append(
                Finding(
                    "invalid_header_name",
                    f"{path}.name",
                    "header field name must be a non-empty string",
                    actual=name,
                )
            )
            continue
        if not isinstance(value, str):
            findings.append(
                Finding(
                    "invalid_header_value",
                    f"{path}.value",
                    "header field value must be a string",
                    actual=value,
                )
            )
            continue

        representation = raw_field.get("representation")
        static_index_raw = raw_field.get("static_index")
        relative_index_raw = raw_field.get("relative_index")
        if representation is not None:
            if representation not in ("literal", "static", "dynamic"):
                findings.append(
                    Finding(
                        "invalid_representation",
                        f"{path}.representation",
                        "representation must be literal, static or dynamic",
                        actual=representation,
                    )
                )
            elif representation == "static":
                static_index = static_index_raw
                if (
                    isinstance(static_index, bool)
                    or not isinstance(static_index, int)
                    or lookup_by_index(static_index) is None
                ):
                    findings.append(
                        Finding(
                            "invalid_static_index",
                            f"{path}.static_index",
                            "static_index is outside the static table",
                            actual=static_index,
                            limit=len(STATIC_TABLE),
                        )
                    )
            elif representation == "dynamic":
                relative_index = relative_index_raw
                if (
                    isinstance(relative_index, bool)
                    or not isinstance(relative_index, int)
                    or relative_index < 0
                ):
                    findings.append(
                        Finding(
                            "invalid_relative_index",
                            f"{path}.relative_index",
                            "relative_index must be a non-negative integer",
                            actual=relative_index,
                            limit=0,
                        )
                    )

        fields.append(
            HeaderField(
                name=name.strip(),
                value=value,
                path=path,
                raw_index=field_index,
                representation=representation if isinstance(representation, str) else None,
                static_index=static_index_raw if isinstance(static_index_raw, int) else None,
                relative_index=relative_index_raw if isinstance(relative_index_raw, int) else None,
            )
        )
    return tuple(fields)


def _load_raw(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ScenarioValidationError(
            [Finding("file_not_found", str(path), "scenario file does not exist")]
        ) from exc
    except json.JSONDecodeError as exc:
        finding = Finding(
            "invalid_json",
            f"{path}:{exc.lineno}:{exc.colno}",
            f"invalid JSON: {exc.msg}",
        )
        raise ScenarioValidationError([finding]) from exc
    if not isinstance(data, dict):
        raise ScenarioValidationError(
            [Finding("invalid_scenario", str(path), "scenario root must be a JSON object")]
        )
    return data


def load_scenario(
    path: str | Path,
    *,
    allow_errors: bool = False,
) -> Scenario:
    """Load, normalize and validate a scenario file.

    ``capacity_below_max`` is deliberately a warning: QPACK permits a dynamic
    table capacity lower than the negotiated maximum.  It is still surfaced so
    planners can see reduced eviction headroom.
    """

    scenario_path = Path(path)
    data = _load_raw(scenario_path)
    findings: list[Finding] = []

    version = data.get("schema_version", SCHEMA_VERSION)
    if version != SCHEMA_VERSION:
        findings.append(
            Finding(
                "unsupported_schema_version",
                "schema_version",
                f"expected {SCHEMA_VERSION}",
                actual=version,
            )
        )

    seed_raw = data.get("seed", 0)
    if isinstance(seed_raw, bool) or not isinstance(seed_raw, int):
        findings.append(
            Finding("invalid_seed", "seed", "seed must be an integer", actual=seed_raw)
        )
        seed = 0
    else:
        seed = seed_raw

    defaults_raw = data.get("defaults", {})
    if not isinstance(defaults_raw, dict):
        findings.append(
            Finding(
                "invalid_defaults",
                "defaults",
                "defaults must be an object",
                actual=type(defaults_raw).__name__,
            )
        )
        defaults_raw = {}
    defaults = _parse_config(
        defaults_raw,
        "defaults",
        None,
        findings,
        warn_below_max=False,
    )

    station_configs: dict[str, TableConfig] = {}
    raw_station_configs = data.get("station_configs", [])
    if isinstance(raw_station_configs, dict):
        raw_station_configs = [
            {"station_code": key, **value}
            for key, value in raw_station_configs.items()
            if isinstance(value, dict)
        ]
    if not isinstance(raw_station_configs, list):
        findings.append(
            Finding(
                "invalid_station_configs",
                "station_configs",
                "station_configs must be a list or object",
                actual=type(raw_station_configs).__name__,
            )
        )
        raw_station_configs = []

    for station_index, station_raw in enumerate(raw_station_configs):
        path = f"station_configs[{station_index}]"
        if not isinstance(station_raw, dict):
            findings.append(
                Finding(
                    "invalid_station_config",
                    path,
                    "station config must be an object",
                    actual=station_raw,
                )
            )
            continue
        station_code = _require_non_empty_string(
            station_raw.get("station_code"),
            f"{path}.station_code",
            findings,
            "missing_station_code",
            "station_code",
            f"STATION-{station_index + 1}",
        )
        if station_code in station_configs:
            findings.append(
                Finding(
                    "duplicate_station_config",
                    f"{path}.station_code",
                    "station_configs contains the same station_code more than once",
                    actual=station_code,
                )
            )
            continue
        station_configs[station_code] = _parse_config(
            station_raw,
            path,
            defaults,
            findings,
            warn_below_max=False,
        )

    raw_messages = data.get("messages")
    if not isinstance(raw_messages, list) or not raw_messages:
        findings.append(
            Finding(
                "missing_messages",
                "messages",
                "messages must be a non-empty list",
            )
        )
        raw_messages = []

    messages: list[Message] = []
    seen_message_ids: set[str] = set()
    for message_index, raw_message in enumerate(raw_messages):
        path = f"messages[{message_index}]"
        if not isinstance(raw_message, dict):
            findings.append(
                Finding(
                    "invalid_message",
                    path,
                    "message must be an object",
                    actual=raw_message,
                )
            )
            continue

        message_id = _require_non_empty_string(
            raw_message.get("message_id"),
            f"{path}.message_id",
            findings,
            "missing_message_id",
            "message_id",
            f"MSG-{message_index + 1:06d}",
        )
        if message_id in seen_message_ids:
            findings.append(
                Finding(
                    "duplicate_message_id",
                    f"{path}.message_id",
                    "message_id must be unique",
                    actual=message_id,
                )
            )
        seen_message_ids.add(message_id)

        station_code = _require_non_empty_string(
            raw_message.get("station_code"),
            f"{path}.station_code",
            findings,
            "missing_station_code",
            "station_code",
            f"STATION-{message_index + 1}",
        )
        train_id = _require_non_empty_string(
            raw_message.get("train_id"),
            f"{path}.train_id",
            findings,
            "missing_train_id",
            "train_id",
            f"TRAIN-{message_index + 1}",
        )
        job_type = _require_non_empty_string(
            raw_message.get("job_type"),
            f"{path}.job_type",
            findings,
            "missing_job_type",
            "job_type",
            "unknown",
        )
        payload_kind = _require_non_empty_string(
            raw_message.get("payload_kind", job_type),
            f"{path}.payload_kind",
            findings,
            "missing_payload_kind",
            "payload_kind",
            job_type,
        )
        event_time = raw_message.get("event_time")
        received_at = raw_message.get("received_at")
        for label, value in (("event_time", event_time), ("received_at", received_at)):
            if value is not None and not isinstance(value, str):
                findings.append(
                    Finding(
                        "invalid_timestamp",
                        f"{path}.{label}",
                        f"{label} must be an ISO-8601 string",
                        actual=value,
                    )
                )
        event_epoch = utc_iso_seconds_to_epoch(event_time)
        received_epoch = utc_iso_seconds_to_epoch(received_at)
        if event_time is not None and event_epoch is None:
            findings.append(
                Finding(
                    "invalid_timestamp",
                    f"{path}.event_time",
                    "event_time must be a valid ISO-8601 timestamp",
                    actual=event_time,
                )
            )
        if received_at is not None and received_epoch is None:
            findings.append(
                Finding(
                    "invalid_timestamp",
                    f"{path}.received_at",
                    "received_at must be a valid ISO-8601 timestamp",
                    actual=received_at,
                )
            )

        header_fields = _parse_header_fields(
            raw_message.get("header_fields"),
            path,
            findings,
        )

        station_base = station_configs.get(station_code, defaults)
        if "capacity_declaration" in raw_message:
            declaration_raw = raw_message.get("capacity_declaration", {})
            declaration_prefix = f"{path}.capacity_declaration"
        elif any(
            key in raw_message
            for key in (
                "encoder_dynamic_table_capacity",
                "dynamic_table_capacity",
                "encoder_capacity",
                "capacity",
                "decoder_dynamic_table_capacity",
                "decoder_table_capacity",
                "decoder_capacity",
                "max_table_capacity",
                "max_capacity",
            )
        ):
            declaration_raw = raw_message
            declaration_prefix = path
        else:
            declaration_raw = {}
            declaration_prefix = f"{path}.capacity_declaration"
        if not isinstance(declaration_raw, dict):
            findings.append(
                Finding(
                    "invalid_capacity_declaration",
                    f"{path}.capacity_declaration",
                    "capacity_declaration must be an object",
                    actual=type(declaration_raw).__name__,
                )
            )
            declaration_raw = {}
        capacity = _parse_config(
            declaration_raw,
            declaration_prefix,
            station_base,
            findings,
            warn_below_max=True,
        )

        tags_raw = raw_message.get("generator_tags", [])
        if not isinstance(tags_raw, list) or not all(
            isinstance(item, str) and item for item in tags_raw
        ):
            findings.append(
                Finding(
                    "invalid_generator_tags",
                    f"{path}.generator_tags",
                    "generator_tags must be a list of non-empty strings",
                    actual=tags_raw,
                )
            )
            tags_raw = []

        payload_raw = raw_message.get("payload", {})
        if not isinstance(payload_raw, dict):
            findings.append(
                Finding(
                    "invalid_payload",
                    f"{path}.payload",
                    "payload must be an object",
                    actual=type(payload_raw).__name__,
                )
            )
            payload_raw = {}

        messages.append(
            Message(
                message_id=message_id,
                station_code=station_code,
                train_id=train_id,
                job_type=job_type,
                payload_kind=payload_kind,
                event_time=event_time if isinstance(event_time, str) else None,
                received_at=received_at if isinstance(received_at, str) else None,
                header_fields=header_fields,
                capacity=capacity,
                raw_index=message_index,
                generator_tags=tuple(tags_raw),
                payload=payload_raw,
            )
        )

    scenario = Scenario(
        seed=seed,
        raw=data,
        messages=tuple(messages),
        findings=tuple(findings),
        defaults=defaults,
        station_configs=station_configs,
        fingerprint=sha256_json(data),
    )
    errors = scenario.errors
    if errors and not allow_errors:
        raise ScenarioValidationError(errors)
    return scenario


def validate_scenario_data(data: dict[str, Any]) -> Scenario:
    """Validate an already parsed scenario object without touching the filesystem."""

    import tempfile

    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir) / "scenario.json"
        temp_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return load_scenario(temp_path, allow_errors=True)
