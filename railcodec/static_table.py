"""Helpers for deterministic static-table references."""

from __future__ import annotations

from .model import STATIC_EXACT_LOOKUP, STATIC_TABLE, StaticEntry


def lookup_exact(name: str, value: str) -> StaticEntry | None:
    return STATIC_EXACT_LOOKUP.get((name, value))


def lookup_by_index(index: int) -> StaticEntry | None:
    if 0 <= index < len(STATIC_TABLE):
        return STATIC_TABLE[index]
    return None


def static_table_as_list() -> list[dict[str, object]]:
    return [entry.as_dict() for entry in STATIC_TABLE]
