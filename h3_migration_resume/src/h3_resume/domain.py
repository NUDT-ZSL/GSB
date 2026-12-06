from __future__ import annotations

import copy
import re
from typing import Any

ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")

VALIDATING = "validating"
PASSED = "passed"
FAILED = "failed"
TIMEOUT = "timeout"

DECISION_RESUMABLE = "resumable"
DECISION_COMPLETE = "complete"
DECISION_PENDING = "pending"
DECISION_INTERRUPTED = "interrupted"

REASON_PASSED_RESUME = "validation_passed_resume"
REASON_FULLY_ACKNOWLEDGED = "fully_acknowledged"
REASON_PENDING_VALIDATION = "awaiting_path_validation"
REASON_VALIDATION_FAILED = "path_validation_failed"
REASON_VALIDATION_TIMEOUT = "path_validation_timeout"
REASON_STREAM_STATE_NOT_ALLOWED = "stream_state_not_allowed"
REASON_NEW_STREAM_DURING_VALIDATION = "new_stream_during_validation"
REASON_INITIAL_PATH_READY = "initial_path_ready"

ALLOWED_STREAM_STATES = {
    "open",
    "active",
    "request_open",
    "request_half_closed",
    "half_closed_client",
    "client_half_closed",
}

BAD_STREAM_STATES = {
    "reset",
    "reset_stream",
    "canceled",
    "cancelled",
    "stopped",
    "stop_sending",
    "closed",
    "stream_closed",
    "aborted",
}

DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "validation_timeout_ms": 1200,
    "logical_horizon_ms": 7000,
    "policy": {
        "allow_new_streams_while_validating": False,
        "allow_existing_stream_receive_while_validating": True,
        "resume_requires_validation": PASSED,
        "timeout_is_terminal": True,
    },
}


def coerce_id(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        return text if text else None
    return None


def valid_id(value: Any) -> bool:
    text = coerce_id(value)
    return text is not None and bool(ID_PATTERN.fullmatch(text))


def deep_copy(value: Any) -> Any:
    return copy.deepcopy(value)


def normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    config = deep_copy(DEFAULT_CONFIG)
    if not raw:
        return config
    for key in ("schema_version", "validation_timeout_ms", "logical_horizon_ms"):
        if key in raw:
            config[key] = raw[key]
    if "timeout_ms" in raw and "validation_timeout_ms" not in raw:
        config["validation_timeout_ms"] = raw["timeout_ms"]
    policy = dict(config["policy"])
    if isinstance(raw.get("policy"), dict):
        policy.update(raw["policy"])
    config["policy"] = policy
    if not isinstance(config["validation_timeout_ms"], int) or isinstance(
        config["validation_timeout_ms"], bool
    ) or config["validation_timeout_ms"] <= 0:
        raise ValueError("config.validation_timeout_ms 必须是正整数")
    if not isinstance(config["logical_horizon_ms"], int) or isinstance(
        config["logical_horizon_ms"], bool
    ) or config["logical_horizon_ms"] <= 0:
        raise ValueError("config.logical_horizon_ms 必须是正整数")
    return config
