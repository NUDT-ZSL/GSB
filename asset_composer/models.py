"""Immutable domain models used by the composition kernel."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


AttributeBounds = dict[str, dict[str, float]]
Constraints = dict[str, dict[str, Any]]


@dataclass(frozen=True)
class Material:
    id: str
    type: str
    duration: float
    scene: str
    attributes: dict[str, float]
    available: int = 1

    def field_value(self, name: str) -> Any:
        if name == "id":
            return self.id
        if name == "type":
            return self.type
        if name == "duration":
            return self.duration
        if name == "scene":
            return self.scene
        return self.attributes.get(name)


@dataclass(frozen=True)
class MaterialSlot:
    key: str
    quantity: int
    material_id: str | None
    types: tuple[str, ...]
    constraints: Constraints


@dataclass(frozen=True)
class Step:
    id: str
    name: str
    process: str
    params: dict[str, Any]
    input_constraints: Constraints
    effects: dict[str, Any]


@dataclass(frozen=True)
class OutputSpec:
    asset_type: str
    quantity: int
    attribute_effects: dict[str, Any]


@dataclass(frozen=True)
class Recipe:
    id: str
    name: str
    required_materials: tuple[MaterialSlot, ...]
    prerequisites: tuple[str, ...]
    steps: tuple[Step, ...]
    output: OutputSpec
    aggregation: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Demand:
    id: str
    name: str
    quantity: int
    asset_type: str
    attributes: Constraints
    required_processes: tuple[str, ...]


@dataclass(frozen=True)
class Project:
    schema_version: int
    project_id: str
    name: str
    attribute_bounds: AttributeBounds
    materials: tuple[Material, ...]
    recipes: tuple[Recipe, ...]
    demands: tuple[Demand, ...]
    raw: dict[str, Any]

    @property
    def material_by_id(self) -> dict[str, Material]:
        return {material.id: material for material in self.materials}

    @property
    def recipe_by_id(self) -> dict[str, Recipe]:
        return {recipe.id: recipe for recipe in self.recipes}

    @property
    def demand_by_id(self) -> dict[str, Demand]:
        return {demand.id: demand for demand in self.demands}
