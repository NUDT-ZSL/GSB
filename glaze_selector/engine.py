from __future__ import annotations

import math
from typing import Any

import numpy as np

from .models import (
    BatchData,
    Demand,
    DemandResult,
    RankingCandidate,
    Rejection,
    Relaxation,
    RunResult,
)


REASON_LABELS = {
    "color": "色差超限",
    "cost": "成本超限",
    "temperature": "温度带不符",
    "transparency": "透明度不符",
    "lead": "含铅限制",
    "stock": "库存不足",
    "defect": "缺陷率过高",
}

TEMP_EPS = 0.01

CONSTRAINT_ORDER = (
    "color",
    "cost",
    "temperature",
    "transparency",
    "lead",
    "stock",
    "defect",
)


def _safe_ratio(value: float, limit: float) -> float:
    scale = max(abs(limit), 1.0e-12)
    return abs(value - limit) / scale


class Selector:
    """Constraint-first shortlist builder with auditable evidence."""

    def __init__(
        self,
        batch: BatchData,
        *,
        shortlist_size: int = 20,
        rejection_limit: int = 28,
    ):
        self.batch = batch
        self.shortlist_size = max(2, shortlist_size)
        self.rejection_limit = max(0, rejection_limit)
        self.recipes = batch.recipes
        self.metrics = batch.metrics
        self.colors = batch.colors
        self._central_lab = np.column_stack(
            (self.colors.lightness, self.colors.a, self.colors.b)
        ).astype(np.float64)
        self._sample_lab = self.colors.sample_lab.astype(np.float64, copy=False)
        self._recipe_ids_array = np.asarray(self.recipes.recipe_ids, dtype=object)

    def _delta_e(self, demand: Demand) -> np.ndarray:
        target = np.asarray(
            (demand.target_l, demand.target_a, demand.target_b), dtype=np.float64
        )
        if not np.all(np.isfinite(target)):
            return np.full(self.recipes.count, np.nan, dtype=np.float64)
        diff = self._central_lab - target
        return np.sqrt(np.einsum("ij,ij->i", diff, diff))

    def _constraint_masks(
        self,
        demand: Demand,
        delta_e: np.ndarray,
    ) -> dict[str, np.ndarray]:
        n = self.recipes.count
        finite_color = self.colors.valid & np.isfinite(delta_e)
        finite_cost = np.isfinite(self.metrics.unit_cost)
        finite_temp = np.isfinite(self.recipes.firing_temps)
        finite_trans = np.isfinite(self.colors.transparency)
        universe = finite_color & finite_cost & finite_temp & finite_trans

        color = np.ones(n, dtype=np.bool_)
        if demand.allowed_delta_e is not None:
            color = finite_color & (delta_e <= demand.allowed_delta_e + 1.0e-12)
        else:
            color = finite_color

        cost = finite_cost.copy()
        if demand.cost_cap is not None:
            cost &= self.metrics.unit_cost <= demand.cost_cap + 1.0e-12

        temperature = finite_temp.copy()
        if demand.temp_min is not None:
            temperature &= self.recipes.firing_temps >= demand.temp_min - TEMP_EPS
        if demand.temp_max is not None:
            temperature &= self.recipes.firing_temps <= demand.temp_max + TEMP_EPS

        transparency = finite_trans.copy()
        if demand.transparency_requirement is not None:
            transparency &= (
                self.colors.transparency
                >= demand.transparency_requirement - 1.0e-9
            )

        lead = np.ones(n, dtype=np.bool_)
        if not demand.allow_lead:
            lead = ~self.recipes.contains_lead

        required_kg = max(0.0, float(demand.quantity_kg))
        stock = (
            self.metrics.stock_coverage.astype(np.float64)
            * self.recipes.piece_mass_kg.astype(np.float64)
            >= required_kg - 1.0e-9
        )

        defect = np.ones(n, dtype=np.bool_)
        if demand.max_defect_rate is not None:
            defect = np.isfinite(self.colors.defect_rate) & (
                self.colors.defect_rate <= demand.max_defect_rate + 1.0e-12
            )

        all_mask = (
            universe
            & color
            & cost
            & temperature
            & transparency
            & lead
            & stock
            & defect
        )
        return {
            "universe": universe,
            "color": color,
            "cost": cost,
            "temperature": temperature,
            "transparency": transparency,
            "lead": lead,
            "stock": stock,
            "defect": defect,
            "all": all_mask,
        }

    def _preference_order(
        self,
        indices: np.ndarray,
        preference: str,
        delta_e: np.ndarray,
    ) -> np.ndarray:
        if indices.size == 0:
            return indices
        recipe_labels = self._recipe_ids_array[indices]
        if preference == "cost":
            order = np.lexsort(
                (
                    recipe_labels,
                    delta_e[indices],
                    self.metrics.unit_cost[indices],
                )
            )
        else:
            order = np.lexsort(
                (
                    recipe_labels,
                    self.metrics.unit_cost[indices],
                    delta_e[indices],
                )
            )
        return indices[order]

    def _shortlist_indices(
        self,
        demand: Demand,
        delta_e: np.ndarray,
        masks: dict[str, np.ndarray],
    ) -> tuple[np.ndarray, int]:
        feasible = np.flatnonzero(masks["all"])
        feasible_count = int(feasible.size)
        if feasible_count == 0:
            return feasible, 0

        has_both = demand.allowed_delta_e is not None and demand.cost_cap is not None
        if has_both:
            envelope_mask = (
                masks["all"]
                & (delta_e <= 0.5 * demand.allowed_delta_e + 1.0e-12)
                & (self.metrics.unit_cost >= 0.6 * demand.cost_cap - 1.0e-12)
                & (self.metrics.unit_cost <= demand.cost_cap + 1.0e-12)
            )
        else:
            envelope_mask = masks["all"]
        envelope = np.flatnonzero(envelope_mask)
        envelope_count = int(envelope.size)
        source = envelope if envelope_count else feasible
        if source.size <= self.shortlist_size:
            return source, envelope_count

        hue_order = self._preference_order(source, "hue", delta_e)
        cost_order = self._preference_order(source, "cost", delta_e)
        core_count = min(10, self.shortlist_size // 2)
        selected: list[int] = []
        seen: set[int] = set()
        for idx in np.concatenate((hue_order[:core_count], cost_order[:core_count])):
            value = int(idx)
            if value not in seen:
                seen.add(value)
                selected.append(value)
        if len(selected) < self.shortlist_size:
            remaining = np.asarray([idx for idx in source if int(idx) not in seen], dtype=np.int64)
            if remaining.size:
                half_color = (
                    0.5 * demand.allowed_delta_e
                    if demand.allowed_delta_e is not None
                    else max(float(np.nanmedian(delta_e[remaining])), 1.0e-9)
                )
                cap = demand.cost_cap if demand.cost_cap is not None else 1.0
                balance = delta_e[remaining] / max(half_color, 1.0e-9) + (
                    self.metrics.unit_cost[remaining] / max(cap, 1.0e-9)
                )
                fill_order = remaining[np.argsort(balance, kind="stable")]
                selected.extend(
                    int(idx)
                    for idx in fill_order[: self.shortlist_size - len(selected)]
                )
        return np.asarray(selected[: self.shortlist_size], dtype=np.int64), envelope_count

    def _evidence_for(self, recipe_idx: int) -> tuple[tuple[str, ...], tuple[str, ...]]:
        count = int(self.colors.evidence_count[recipe_idx])
        sample_indices = self.colors.evidence_sample_idx[recipe_idx, :count]
        sample_ids = tuple(
            self.colors.sample_ids[int(sample_idx)]
            for sample_idx in sample_indices
            if sample_idx >= 0
        )
        batch_ids = tuple(
            self.colors.batch_ids[int(self.colors.sample_batch_idx[int(sample_idx)])]
            for sample_idx in sample_indices
            if sample_idx >= 0
        )
        return sample_ids, batch_ids

    def _make_candidate(
        self,
        recipe_idx: int,
        delta_e: np.ndarray,
        demand: Demand,
    ) -> RankingCandidate:
        sample_ids, batch_ids = self._evidence_for(recipe_idx)
        return RankingCandidate(
            recipe_idx=int(recipe_idx),
            recipe_id=self.recipes.recipe_ids[int(recipe_idx)],
            delta_e=float(delta_e[int(recipe_idx)]),
            unit_cost=float(self.metrics.unit_cost[int(recipe_idx)]),
            firing_temp=float(self.recipes.firing_temps[int(recipe_idx)]),
            transparency=float(self.colors.transparency[int(recipe_idx)]),
            contains_lead=bool(self.recipes.contains_lead[int(recipe_idx)]),
            defect_rate=float(self.colors.defect_rate[int(recipe_idx)]),
            stock_ok=bool(
                self.metrics.stock_coverage[int(recipe_idx)]
                * self.recipes.piece_mass_kg[int(recipe_idx)]
                >= demand.quantity_kg - 1.0e-9
            ),
            evidence_sample_ids=sample_ids,
            evidence_batch_ids=batch_ids,
        )

    def _rejections(
        self,
        demand: Demand,
        delta_e: np.ndarray,
        masks: dict[str, np.ndarray],
    ) -> list[Rejection]:
        if self.rejection_limit <= 0:
            return []
        fail_flags = np.column_stack(
            [~(masks[name] | ~masks["universe"]) for name in CONSTRAINT_ORDER]
        )
        # The expression above treats a missing/invalid measurement as a constraint
        # failure; candidates outside the observation universe are never emitted.
        fail_flags = fail_flags & masks["universe"][:, None]
        counts = fail_flags.sum(axis=1)
        records: list[tuple[float, str, int]] = []
        per_reason = max(1, self.rejection_limit // len(CONSTRAINT_ORDER))
        for column, name in enumerate(CONSTRAINT_ORDER):
            eligible = np.flatnonzero((counts == 1) & fail_flags[:, column])
            if eligible.size == 0:
                continue
            if name == "color" and demand.allowed_delta_e is not None:
                score = (delta_e[eligible] - demand.allowed_delta_e) / max(
                    demand.allowed_delta_e, 1.0e-9
                )
            elif name == "cost" and demand.cost_cap is not None:
                score = (self.metrics.unit_cost[eligible] - demand.cost_cap) / max(
                    demand.cost_cap, 1.0e-9
                )
            elif name == "temperature":
                low = -np.inf if demand.temp_min is None else demand.temp_min
                high = np.inf if demand.temp_max is None else demand.temp_max
                temps = self.recipes.firing_temps[eligible]
                distance = np.where(temps < low, low - temps, np.where(temps > high, temps - high, 0.0))
                score = distance / max(
                    float(high - low) if math.isfinite(high - low) else 250.0, 1.0
                )
            elif name == "transparency" and demand.transparency_requirement is not None:
                score = (
                    demand.transparency_requirement
                    - self.colors.transparency[eligible]
                )
            elif name == "lead":
                score = np.ones(eligible.size, dtype=np.float64)
            elif name == "stock":
                required = max(demand.quantity_kg, 1.0e-12)
                available = (
                    self.metrics.stock_coverage[eligible]
                    * self.recipes.piece_mass_kg[eligible]
                )
                score = np.maximum(0.0, (required - available) / required)
            elif name == "defect" and demand.max_defect_rate is not None:
                score = (
                    self.colors.defect_rate[eligible] - demand.max_defect_rate
                ) / max(demand.max_defect_rate, 0.01)
            else:
                score = np.zeros(eligible.size, dtype=np.float64)
            keep = min(per_reason, eligible.size)
            chosen = eligible[np.argsort(score, kind="stable")[:keep]]
            for idx in chosen:
                records.append((float(score[np.searchsorted(eligible, idx)]), name, int(idx)))
        records.sort(key=lambda item: (item[0], item[1], self.recipes.recipe_ids[item[2]]))
        output: list[Rejection] = []
        for _, name, idx in records[: self.rejection_limit]:
            if name == "color":
                violated: float | bool = float(delta_e[idx])
                limit: float | bool = float(demand.allowed_delta_e or float("nan"))
            elif name == "cost":
                violated = float(self.metrics.unit_cost[idx])
                limit = float(demand.cost_cap or float("nan"))
            elif name == "temperature":
                violated = float(self.recipes.firing_temps[idx])
                limit = (demand.temp_min, demand.temp_max)
            elif name == "transparency":
                violated = float(self.colors.transparency[idx])
                limit = float(demand.transparency_requirement or float("nan"))
            elif name == "lead":
                violated = bool(self.recipes.contains_lead[idx])
                limit = bool(demand.allow_lead)
            elif name == "stock":
                violated = float(
                    self.metrics.stock_coverage[idx]
                    * self.recipes.piece_mass_kg[idx]
                )
                limit = float(demand.quantity_kg)
            else:
                violated = float(self.colors.defect_rate[idx])
                limit = float(demand.max_defect_rate or float("nan"))
            sample_ids, batch_ids = self._evidence_for(idx)
            output.append(
                Rejection(
                    recipe_idx=idx,
                    recipe_id=self.recipes.recipe_ids[idx],
                    reason=REASON_LABELS[name],
                    delta_e=float(delta_e[idx]),
                    unit_cost=float(self.metrics.unit_cost[idx]),
                    firing_temp=float(self.recipes.firing_temps[idx]),
                    transparency=float(self.colors.transparency[idx]),
                    contains_lead=bool(self.recipes.contains_lead[idx]),
                    defect_rate=float(self.colors.defect_rate[idx]),
                    stock_ok=bool(masks["stock"][idx]),
                    violated_value=violated,
                    limit_value=limit,
                )
            )
        return output

    def _relaxations(
        self,
        demand: Demand,
        delta_e: np.ndarray,
        masks: dict[str, np.ndarray],
    ) -> list[Relaxation]:
        output: list[Relaxation] = []
        universe = masks["universe"]
        declared: list[tuple[str, Any]] = []
        if demand.allowed_delta_e is not None:
            declared.append(("color", demand.allowed_delta_e))
        if demand.cost_cap is not None:
            declared.append(("cost", demand.cost_cap))
        if demand.temp_min is not None or demand.temp_max is not None:
            declared.append(("temperature", (demand.temp_min, demand.temp_max)))
        if demand.transparency_requirement is not None:
            declared.append(("transparency", demand.transparency_requirement))
        declared.append(("lead", demand.allow_lead))
        declared.append(("stock", demand.quantity_kg))
        if demand.max_defect_rate is not None:
            declared.append(("defect", demand.max_defect_rate))

        for name, current in declared:
            other = universe.copy()
            for other_name in CONSTRAINT_ORDER:
                if other_name != name:
                    other &= masks[other_name]
            candidates = np.flatnonzero(other)
            if candidates.size == 0:
                output.append(
                    Relaxation(
                        constraint=name,
                        status="not_relaxable",
                        current_value=current,
                        relaxed_value=None,
                        candidate_count=0,
                        note="保持其他条件不变时，即使完全放开本项也无候选",
                    )
                )
                continue
            relaxed: Any = None
            note = ""
            if name == "color":
                values = delta_e[candidates]
                finite = values[np.isfinite(values)]
                if finite.size == 0:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "没有可取得的色差取值")
                    )
                    continue
                value = float(np.min(finite))
                if demand.allowed_delta_e is not None and value <= demand.allowed_delta_e + 1.0e-12:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "本项当前已满足，阻挡来自其他约束")
                    )
                    continue
                else:
                    relaxed = value
                    note = "允许色差放宽到最近可取得候选"
            elif name == "cost":
                values = self.metrics.unit_cost[candidates]
                finite = values[np.isfinite(values)]
                if finite.size == 0:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "没有可取得的成本取值")
                    )
                    continue
                value = float(np.min(finite))
                if demand.cost_cap is not None and value <= demand.cost_cap + 1.0e-12:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "本项当前已满足，阻挡来自其他约束")
                    )
                    continue
                else:
                    relaxed = value
                    note = "单件成本上限放宽到最近可取得候选"
            elif name == "temperature":
                temps = self.recipes.firing_temps[candidates]
                finite = temps[np.isfinite(temps)]
                if finite.size == 0:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "没有可取得的烧成温度")
                    )
                    continue
                low = -np.inf if demand.temp_min is None else demand.temp_min
                high = np.inf if demand.temp_max is None else demand.temp_max
                below = finite[finite < low - TEMP_EPS]
                above = finite[finite > high + TEMP_EPS]
                data_min = float(np.min(finite))
                data_max = float(np.max(finite))
                options: list[tuple[float, float, float]] = []
                if below.size:
                    new_low = float(np.max(below))
                    options.append((low - new_low, new_low, high))
                if above.size:
                    new_high = float(np.min(above))
                    options.append((new_high - high, low, new_high))
                if not options:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "本项当前已满足，阻挡来自其他约束")
                    )
                    continue
                else:
                    _, new_low, new_high = min(options, key=lambda item: item[0])
                    new_low = data_min if not math.isfinite(new_low) else max(new_low, data_min)
                    new_high = data_max if not math.isfinite(new_high) else min(new_high, data_max)
                    relaxed = [new_low, new_high]
                    note = "只向最近一侧扩展温度带"
            elif name == "transparency":
                values = self.colors.transparency[candidates]
                finite = values[np.isfinite(values)]
                if finite.size == 0:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "没有可取得的透明度等级")
                    )
                    continue
                value = float(np.min(finite))
                if (
                    demand.transparency_requirement is not None
                    and value >= demand.transparency_requirement - 1.0e-9
                ):
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "本项当前已满足，阻挡来自其他约束")
                    )
                    continue
                else:
                    relaxed = value
                    note = "最低透明度要求放宽到最近可取得候选"
            elif name == "lead":
                if demand.allow_lead:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "含铅限制本来已放开")
                    )
                    continue
                elif np.any(self.recipes.contains_lead[candidates]):
                    relaxed = True
                    note = "允许含铅后可取得候选"
                else:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "不存在仅受含铅限制的候选")
                    )
                    continue
            elif name == "stock":
                output.append(
                    Relaxation(
                        name,
                        "not_relaxable",
                        current,
                        None,
                        0,
                        "库存是输入事实，不能通过放宽需求阈值获得",
                    )
                )
                continue
            elif name == "defect":
                values = self.colors.defect_rate[candidates]
                finite = values[np.isfinite(values)]
                if finite.size == 0:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "没有可取得的缺陷率")
                    )
                    continue
                value = float(np.min(finite))
                if demand.max_defect_rate is not None and value <= demand.max_defect_rate + 1.0e-12:
                    output.append(
                        Relaxation(name, "not_relaxable", current, None, 0, "本项当前已满足，阻挡来自其他约束")
                    )
                    continue
                else:
                    relaxed = value
                    note = "缺陷率上限放宽到最近可取得候选"
            output.append(
                Relaxation(
                    constraint=name,
                    status="relaxed" if relaxed is not None else "not_relaxable",
                    current_value=current,
                    relaxed_value=relaxed,
                    candidate_count=int(candidates.size),
                    note=note,
                )
            )
        return output

    def evaluate_demand(self, demand: Demand) -> DemandResult:
        delta_e = self._delta_e(demand)
        masks = self._constraint_masks(demand, delta_e)
        feasible_count = int(masks["all"].sum())
        empty = feasible_count == 0
        if empty:
            return DemandResult(
                demand=demand,
                feasible_count=0,
                envelope_count=0,
                empty=True,
                rankings={"hue": [], "cost": []},
                overlap=[],
                rejections=[],
                relaxations=self._relaxations(demand, delta_e, masks),
            )

        selected, envelope_count = self._shortlist_indices(demand, delta_e, masks)
        hue_candidates = [
            self._make_candidate(int(idx), delta_e, demand)
            for idx in self._preference_order(selected, "hue", delta_e)
        ]
        cost_candidates = [
            self._make_candidate(int(idx), delta_e, demand)
            for idx in self._preference_order(selected, "cost", delta_e)
        ]
        hue_position = {
            candidate.recipe_id: position
            for position, candidate in enumerate(hue_candidates, 1)
        }
        cost_position = {
            candidate.recipe_id: position
            for position, candidate in enumerate(cost_candidates, 1)
        }
        overlap = []
        by_id = {candidate.recipe_id: candidate for candidate in hue_candidates}
        for recipe_id, position in hue_position.items():
            if recipe_id not in cost_position:
                continue
            candidate = by_id[recipe_id]
            overlap.append(
                {
                    "recipe_id": recipe_id,
                    "hue_position": position,
                    "cost_position": cost_position[recipe_id],
                    "delta_e": candidate.delta_e,
                    "unit_cost": candidate.unit_cost,
                    "firing_temp": candidate.firing_temp,
                    "transparency": candidate.transparency,
                    "evidence_sample_ids": list(candidate.evidence_sample_ids),
                    "evidence_batch_ids": list(candidate.evidence_batch_ids),
                }
            )
        overlap.sort(key=lambda item: (item["hue_position"], item["cost_position"]))
        return DemandResult(
            demand=demand,
            feasible_count=feasible_count,
            envelope_count=envelope_count,
            empty=False,
            rankings={"hue": hue_candidates, "cost": cost_candidates},
            overlap=overlap,
            rejections=self._rejections(demand, delta_e, masks),
            relaxations=[],
        )

    def run(self, *, elapsed_seconds: float, peak_rss_mib: float) -> RunResult:
        results = [self.evaluate_demand(demand) for demand in self.batch.demands]
        return RunResult(
            demand_results=results,
            elapsed_seconds=elapsed_seconds,
            peak_rss_mib=peak_rss_mib,
            material_count=len(self.batch.materials),
            recipe_count=self.recipes.count,
            sample_count=len(self.colors.sample_ids),
            component_rows=self.batch.component_rows,
            source_files=self.batch.source_files,
        )
