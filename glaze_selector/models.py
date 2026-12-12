from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass(slots=True)
class Material:
    material_id: str
    unit_price: float
    stock_kg: float
    contains_lead: bool = False
    oxide: str = ""
    name: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass(slots=True)
class RecipeTable:
    recipe_ids: list[str]
    components: dict[str, dict[str, float]]
    firing_temps: np.ndarray
    transparency: np.ndarray
    contains_lead: np.ndarray
    piece_mass_kg: np.ndarray
    explicit_defect_rate: np.ndarray
    atmosphere: list[str]
    index: dict[str, int]

    @property
    def count(self) -> int:
        return len(self.recipe_ids)


@dataclass(slots=True)
class RecipeMetrics:
    unit_cost: np.ndarray
    stock_ok: np.ndarray
    stock_coverage: np.ndarray
    component_cost: np.ndarray
    nonzero_components: np.ndarray


@dataclass(slots=True)
class ColorAggregate:
    lightness: np.ndarray
    a: np.ndarray
    b: np.ndarray
    valid: np.ndarray
    defect_rate: np.ndarray
    transparency: np.ndarray
    evidence_sample_idx: np.ndarray
    evidence_count: np.ndarray
    sample_ids: list[str]
    sample_recipe_idx: np.ndarray
    sample_batch_idx: np.ndarray
    batch_ids: list[str]
    sample_lab: np.ndarray

    @property
    def recipe_count(self) -> int:
        return len(self.lightness)


@dataclass(slots=True)
class Demand:
    demand_id: str
    preference: str
    target_l: float
    target_a: float
    target_b: float
    allowed_delta_e: float | None
    cost_cap: float | None
    temp_min: float | None
    temp_max: float | None
    transparency_requirement: float | None
    allow_lead: bool
    max_defect_rate: float | None
    quantity_kg: float = 1.0
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass(slots=True)
class BatchData:
    materials: dict[str, Material]
    material_order: list[str]
    recipes: RecipeTable
    metrics: RecipeMetrics
    colors: ColorAggregate
    demands: list[Demand]
    component_rows: int
    source_files: dict[str, str]


@dataclass(slots=True)
class RankingCandidate:
    recipe_idx: int
    recipe_id: str
    delta_e: float
    unit_cost: float
    firing_temp: float
    transparency: float
    contains_lead: bool
    defect_rate: float
    stock_ok: bool
    evidence_sample_ids: tuple[str, ...]
    evidence_batch_ids: tuple[str, ...]


@dataclass(slots=True)
class Rejection:
    recipe_idx: int
    recipe_id: str
    reason: str
    delta_e: float
    unit_cost: float
    firing_temp: float
    transparency: float
    contains_lead: bool
    defect_rate: float
    stock_ok: bool
    violated_value: float | bool
    limit_value: float | bool


@dataclass(slots=True)
class Relaxation:
    constraint: str
    status: str
    current_value: Any
    relaxed_value: Any
    candidate_count: int
    note: str


@dataclass(slots=True)
class DemandResult:
    demand: Demand
    feasible_count: int
    envelope_count: int
    empty: bool
    rankings: dict[str, list[RankingCandidate]]
    overlap: list[dict[str, Any]]
    rejections: list[Rejection]
    relaxations: list[Relaxation]


@dataclass(slots=True)
class RunResult:
    demand_results: list[DemandResult]
    elapsed_seconds: float
    peak_rss_mib: float
    material_count: int
    recipe_count: int
    sample_count: int
    component_rows: int
    source_files: dict[str, str]

