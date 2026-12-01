"""Business exit codes and structured error objects."""

from __future__ import annotations

from typing import Any

EXIT_OK = 0
EXIT_GRAPH_INVALID = 2
EXIT_CONFIG = 3
EXIT_INPUT = 4
EXIT_INTERNAL = 5


class SkillRecError(Exception):
    """Base class for expected pipeline failures."""

    exit_code = EXIT_INTERNAL


class GraphValidationError(SkillRecError):
    """The input graph failed validation; ``errors`` are locatable error objects."""

    exit_code = EXIT_GRAPH_INVALID

    def __init__(self, errors: list[dict[str, Any]], report: dict[str, Any] | None = None):
        self.errors = errors
        self.report = report
        super().__init__(f"graph validation failed with {len(errors)} error(s)")


class ConfigError(SkillRecError):
    exit_code = EXIT_CONFIG


class InputError(SkillRecError):
    exit_code = EXIT_INPUT


def make_error(
    code: str,
    message: str,
    node_id: str | None = None,
    edge_id: str | None = None,
    edge_ids: list[str] | None = None,
    **details: Any,
) -> dict[str, Any]:
    """Build a locatable error object.

    Every validation error carries a stable ``code`` and a human readable
    ``message``; whenever possible it also carries ``node_id`` and/or
    ``edge_id`` (and ``edge_ids`` for duplicate-edge groups).
    """
    obj: dict[str, Any] = {"code": code, "message": message}
    if node_id is not None:
        obj["node_id"] = node_id
    if edge_id is not None:
        obj["edge_id"] = edge_id
    if edge_ids is not None:
        obj["edge_ids"] = list(edge_ids)
    if details:
        obj["details"] = details
    return obj
