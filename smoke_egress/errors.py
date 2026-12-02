"""Typed business errors carrying machine-readable error codes and exit codes."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from . import (
    E_ACCEPT,
    E_EXTINCTION,
    E_GENERIC,
    E_IO,
    E_POWER,
    E_SCHEMA,
    E_SNAP,
    EXIT_ACCEPTANCE,
    EXIT_EXTINCTION,
    EXIT_GENERIC,
    EXIT_IO,
    EXIT_POWER,
    EXIT_SCHEMA,
    EXIT_SNAPSHOT,
)


class SmokeEgressError(Exception):
    """Base class for all pipeline errors."""

    code = E_GENERIC
    exit_code = EXIT_GENERIC

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class SchemaError(SmokeEgressError):
    """Scene description is malformed or patch subdivision is incomplete (E_SCHEMA)."""

    code = E_SCHEMA
    exit_code = EXIT_SCHEMA

    def __init__(self, message: str, *, issues: Sequence[dict[str, Any]] | None = None,
                 details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details)
        self.issues = [dict(item) for item in (issues or [])]
        self.details["issues"] = self.issues

    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        data["issues"] = self.issues
        return data


class SceneIOError(SmokeEgressError):
    """A required scene/result file cannot be read or written (E_IO)."""

    code = E_IO
    exit_code = EXIT_IO


class ExtinctionError(SmokeEgressError):
    """Extinction coefficient outside the legal range (E_EXTINCTION)."""

    code = E_EXTINCTION
    exit_code = EXIT_EXTINCTION


class PowerError(SmokeEgressError):
    """Light source power outside the legal range (E_POWER)."""

    code = E_POWER
    exit_code = EXIT_POWER


class GeometryError(SmokeEgressError):
    """Geometry / form-factor numerical failure (E_GEOMETRY)."""

    code = "E_GEOMETRY"
    exit_code = 8


class SnapshotStaleError(SmokeEgressError):
    """A snapshot's smoke/light versions do not match the current scene (E_SNAP)."""

    code = E_SNAP
    exit_code = EXIT_SNAPSHOT


class AcceptanceError(SmokeEgressError):
    """An acceptance cross-check failed (E_ACCEPT)."""

    code = E_ACCEPT
    exit_code = EXIT_ACCEPTANCE
