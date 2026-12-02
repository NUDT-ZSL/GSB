"""Typed business errors carrying ``E_`` prefixed JSON codes and exit codes."""

from __future__ import annotations

import json
import sys
from typing import Any, Sequence

from . import (
    E_ANGULAR_SPEED,
    E_BASELINE_ORDER,
    E_BUFFER_MISSING,
    E_CONFIG,
    E_EXPOSURE_RANGE,
    E_INTEGRITY,
    E_SCHEMA,
    EXIT_ANGULAR_SPEED,
    EXIT_BASELINE_ORDER,
    EXIT_BUFFER_MISSING,
    EXIT_CONFIG,
    EXIT_EXPOSURE,
    EXIT_GENERIC,
    EXIT_INTEGRITY,
    EXIT_SCHEMA,
)


class RobotBlurError(Exception):
    """Base class for all expected, machine-reported failures."""

    code: str = "E_ERROR"
    exit_code: int = EXIT_GENERIC

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details: dict[str, Any] = dict(details or {})

    def to_dict(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "code": self.code,
            "message": self.message,
        }
        if self.details:
            record["details"] = self.details
        return record


class ExposureRangeError(RobotBlurError):
    """Exposure duration outside the accepted physical/range bounds."""

    code = E_EXPOSURE_RANGE
    exit_code = EXIT_EXPOSURE


class AngularSpeedError(RobotBlurError):
    """Joint angular velocity is missing, non-finite or non-positive."""

    code = E_ANGULAR_SPEED
    exit_code = EXIT_ANGULAR_SPEED


class MissingBufferError(RobotBlurError):
    """A required input buffer/file is absent or unreadable."""

    code = E_BUFFER_MISSING
    exit_code = EXIT_BUFFER_MISSING

    def __init__(self, message: str, *, missing: Sequence[str] | None = None,
                 details: dict[str, Any] | None = None) -> None:
        merged = dict(details or {})
        if missing:
            merged["missing"] = list(missing)
        super().__init__(message, details=merged)


class BaselineOrderError(RobotBlurError):
    """Frame baseline is mis-ordered or its identity hashes do not match."""

    code = E_BASELINE_ORDER
    exit_code = EXIT_BASELINE_ORDER


class SchemaError(RobotBlurError):
    """A buffer fails the shape/dtype/contract validation."""

    code = E_SCHEMA
    exit_code = EXIT_SCHEMA

    def __init__(self, message: str, *, issues: Sequence[dict[str, Any]] | None = None,
                 details: dict[str, Any] | None = None) -> None:
        merged = dict(details or {})
        if issues:
            merged["issues"] = list(issues)
        super().__init__(message, details=merged)


class ConfigError(RobotBlurError):
    """A run configuration value is invalid."""

    code = E_CONFIG
    exit_code = EXIT_CONFIG


class IntegrityError(RobotBlurError):
    """A consistency/acceptance invariant was violated."""

    code = E_INTEGRITY
    exit_code = EXIT_INTEGRITY


def emit_error(record: dict[str, Any], stream=sys.stdout) -> None:
    """Write the single JSON error record (one object, no extra text)."""
    json.dump(record, stream, ensure_ascii=False, indent=2, sort_keys=False)
    stream.write("\n")


def error_record_json(exc: RobotBlurError) -> str:
    return json.dumps(exc.to_dict(), ensure_ascii=False, indent=2)
