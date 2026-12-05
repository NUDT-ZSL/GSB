"""Immutable-ish domain models for components, supports and load edges."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class InterfaceSpec:
    """A named mating interface on a component or base support."""

    id: str
    interface_type: str
    role: str = "interface"


@dataclass(frozen=True)
class ComponentSpec:
    """A recycled structural component from the fixed-seed catalogue."""

    id: str
    name: str
    self_weight: float
    load_capacity: float
    interface_type: str
    level: int
    allocation_weight: float = 1.0
    interfaces: tuple[InterfaceSpec, ...] = field(default_factory=tuple)
    weak_interface_id: str | None = None

    def interface(self, interface_id: str | None) -> InterfaceSpec | None:
        if interface_id is None:
            return self.interfaces[0] if self.interfaces else None
        for interface in self.interfaces:
            if interface.id == interface_id:
                return interface
        return None


@dataclass(frozen=True)
class SupportSpec:
    """A finite base support point and its mateable interface."""

    id: str
    interface_id: str
    interface_type: str
    label: str = ""
    allocation_weight: float = 1.0


@dataclass
class Edge:
    """
    A directed load/support edge.

    The source is always the upper load-bearing component.  For a component
    connection the target is the lower component; for a support contact the
    target is a base support point.
    """

    id: str
    kind: str
    interface_type: str
    source_component_id: str
    source_interface_id: str
    target_component_id: str | None = None
    target_interface_id: str | None = None
    target_support_id: str | None = None
    allocation_weight: float | None = None


@dataclass
class Scenario:
    """All validated inputs needed to advance one command sequence."""

    components: dict[str, ComponentSpec]
    supports: dict[str, SupportSpec]
    edges: list[Edge]
    turns: list[dict[str, Any]]
    initial_active_ids: list[str]
    seed: int | None = None
    source_docs: dict[str, Any] = field(default_factory=dict)
