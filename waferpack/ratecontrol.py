"""Lagrangian rate-distortion allocation and layer bitstream writing."""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .codec import decode_layer_stream, encode_layer_stream, stream_path, write_stream
from .config import BUDGET_DEMAND_FRACTION, QSTEP_CANDIDATES
from .metrics import psnr
from .util import ensure_dir, read_json, write_json


@dataclass
class Candidate:
    layer_id: int
    shot_id: int
    qstep: int
    bytes_total: int
    sse_sum: float
    visible_pixels: int
    psnr_value: float
    min_frame_psnr: float
    quality_ok: bool
    frame_rates: tuple[int, ...]

    @property
    def mse(self) -> float:
        return self.sse_sum / max(1, self.visible_pixels)

    def lagrangian_cost(self, lam: float) -> float:
        return self.mse + lam * self.bytes_total


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _alpha_for(layout: dict[str, Any], layer_id: int, shot_id: int) -> float:
    for weight in layout["blend_table"]["weights"]:
        if int(weight["layer_id"]) == layer_id and int(weight["shot_id"]) == shot_id:
            return float(weight["alpha"])
    raise KeyError((layer_id, shot_id))


def _candidate_for_cell(
    layout: dict[str, Any],
    targets: np.ndarray,
    masks: np.ndarray,
    layer_index: int,
    layer: dict[str, Any],
    shot: dict[str, Any],
    qstep: int,
) -> Candidate:
    layer_id = int(layer["layer_id"])
    shot_id = int(shot["shot_id"])
    alpha = _alpha_for(layout, layer_id, shot_id)
    frame_rates: list[int] = []
    sse_sum = 0.0
    visible_pixels = 0
    frame_psnrs: list[float] = []
    for frame_index in range(int(shot["start_frame"]), int(shot["end_frame"]) + 1):
        frame = layout["frames"][frame_index]
        image = targets[frame_index, layer_index]
        mask = masks[frame_index, layer_index]
        encoded = encode_layer_stream(
            layer_id=layer_id,
            layer_name=layer["name"],
            frame_index=frame_index,
            timestamp_ms=int(frame["timestamp_ms"]),
            shot_id=shot_id,
            image=image,
            mask=mask,
            palette=layer["palette"],
            palette_version=int(layer["palette_version"]),
            blend_version=int(
                next(
                    weight["blend_version"]
                    for weight in layout["blend_table"]["weights"]
                    if int(weight["layer_id"]) == layer_id
                    and int(weight["shot_id"]) == shot_id
                )
            ),
            blend_alpha=alpha,
            background_rgb=layout["blend_table"]["background_rgb"],
            layer_order=layout["layer_order"],
            qstep=qstep,
            revision_id=1,
            block_size=int(layout["block_size"]),
        )
        frame_rates.append(len(encoded))
        decoded = decode_layer_stream(encoded)
        count = int(np.count_nonzero(mask))
        diff = image.astype(np.float64) - decoded.image.astype(np.float64)
        frame_sse = float(np.sum(diff[mask] ** 2)) if count else 0.0
        sse_sum += frame_sse
        visible_pixels += count * 3
        frame_psnrs.append(
            psnr(image, decoded.image, mask) if count else math.inf
        )
    aggregate_psnr = (
        10.0 * math.log10((255.0 * 255.0) / (sse_sum / max(1, visible_pixels)))
        if sse_sum > 0.0
        else math.inf
    )
    finite_frame_psnrs = [value for value in frame_psnrs if math.isfinite(value)]
    min_frame_psnr = min(finite_frame_psnrs) if finite_frame_psnrs else math.inf
    quality_ok = (
        aggregate_psnr + 1e-9 >= float(layer["min_psnr"])
        and min_frame_psnr + 1e-9 >= float(layer["min_psnr"])
    )
    return Candidate(
        layer_id=layer_id,
        shot_id=shot_id,
        qstep=qstep,
        bytes_total=sum(frame_rates),
        sse_sum=sse_sum,
        visible_pixels=visible_pixels,
        psnr_value=aggregate_psnr,
        min_frame_psnr=min_frame_psnr,
        quality_ok=quality_ok,
        frame_rates=tuple(frame_rates),
    )


def _select_for_lambda(
    cells: list[tuple[int, int]],
    table: dict[tuple[int, int], list[Candidate]],
    lam: float,
) -> tuple[dict[tuple[int, int], Candidate], int, float]:
    selected: dict[tuple[int, int], Candidate] = {}
    total_bytes = 0
    total_sse = 0.0
    for cell in cells:
        candidates = table[cell]
        selected_candidate = min(
            candidates,
            key=lambda item: (
                item.lagrangian_cost(lam),
                item.bytes_total,
                item.qstep,
            ),
        )
        selected[cell] = selected_candidate
        total_bytes += selected_candidate.bytes_total
        total_sse += selected_candidate.sse_sum
    return selected, total_bytes, total_sse


def _build_table(
    layout: dict[str, Any],
    targets: np.ndarray,
    masks: np.ndarray,
) -> tuple[list[tuple[int, int]], dict[tuple[int, int], list[Candidate]]]:
    cells: list[tuple[int, int]] = []
    table: dict[tuple[int, int], list[Candidate]] = {}
    for layer_index, layer in enumerate(layout["layers"]):
        layer_id = int(layer["layer_id"])
        for shot in layout["shots"]:
            shot_id = int(shot["shot_id"])
            cell = (layer_id, shot_id)
            cells.append(cell)
            table[cell] = [
                _candidate_for_cell(
                    layout,
                    targets,
                    masks,
                    layer_index,
                    layer,
                    shot,
                    int(qstep),
                )
                for qstep in QSTEP_CANDIDATES
            ]
    return cells, table


def allocate_and_encode(
    project_dir: str | Path,
    output_dir: str | Path,
    budget_bytes_override: int | None = None,
) -> dict[str, Any]:
    project_path = Path(project_dir)
    out = ensure_dir(output_dir)
    layout = read_json(project_path / "layout.json")
    targets = np.load(project_path / "layer_targets.npy", allow_pickle=False)
    masks = np.load(project_path / "ground_truth" / "masks.npy", allow_pickle=False)
    cells, table = _build_table(layout, targets, masks)

    candidate_rows: list[dict[str, Any]] = []
    for cell in cells:
        for candidate in table[cell]:
            candidate_rows.append(
                {
                    "layer_id": candidate.layer_id,
                    "shot_id": candidate.shot_id,
                    "qstep": candidate.qstep,
                    "bytes": candidate.bytes_total,
                    "mse": f"{candidate.mse:.9f}",
                    "psnr_db": f"{candidate.psnr_value:.6f}",
                    "min_frame_psnr_db": f"{candidate.min_frame_psnr:.6f}",
                    "quality_ok": int(candidate.quality_ok),
                }
            )
    _write_csv(
        out / "rate" / "candidates.csv",
        [
            "layer_id",
            "shot_id",
            "qstep",
            "bytes",
            "mse",
            "psnr_db",
            "min_frame_psnr_db",
            "quality_ok",
        ],
        candidate_rows,
    )

    demand: dict[tuple[int, int], Candidate] = {}
    minimum_rate: dict[tuple[int, int], Candidate] = {}
    for cell in cells:
        feasible = [candidate for candidate in table[cell] if candidate.quality_ok]
        if not feasible:
            raise RuntimeError(
                f"no quality-feasible candidate for layer {cell[0]} shot {cell[1]}"
            )
        demand[cell] = min(feasible, key=lambda item: (item.qstep, item.bytes_total))
        minimum_rate[cell] = min(
            feasible, key=lambda item: (item.bytes_total, item.qstep)
        )

    demand_bytes = sum(item.bytes_total for item in demand.values())
    minimum_feasible_bytes = sum(item.bytes_total for item in minimum_rate.values())
    derived_budget = max(
        minimum_feasible_bytes,
        int(round(demand_bytes * BUDGET_DEMAND_FRACTION)),
    )
    derived_budget = min(derived_budget, demand_bytes)
    if budget_bytes_override is None:
        budget_bytes = derived_budget
        budget_derivation = (
            f"max(minimum quality-feasible bytes, {BUDGET_DEMAND_FRACTION:.2f} "
            "* quality-target demand bytes)"
        )
    else:
        if int(budget_bytes_override) < minimum_feasible_bytes:
            raise ValueError(
                "requested budget is below the minimum quality-feasible rate "
                f"({minimum_feasible_bytes} bytes)"
            )
        budget_bytes = min(int(budget_bytes_override), demand_bytes)
        budget_derivation = "CLI --budget-bytes override"

    low_lambda = 1e-9
    high_lambda = 1.0
    low_selection, low_bytes, _ = _select_for_lambda(cells, table, low_lambda)
    high_selection, high_bytes, _ = _select_for_lambda(cells, table, high_lambda)
    while high_bytes > budget_bytes and high_lambda < 1e12:
        high_lambda *= 10.0
        high_selection, high_bytes, _ = _select_for_lambda(cells, table, high_lambda)
    if low_bytes <= budget_bytes:
        selected = low_selection
        selected_lambda = low_lambda
    elif high_bytes > budget_bytes:
        selected = {cell: minimum_rate[cell] for cell in cells}
        selected_lambda = high_lambda
    else:
        best: dict[tuple[int, int], Candidate] | None = None
        best_lambda = high_lambda
        best_bytes = high_bytes
        best_sse = sum(candidate.sse_sum for candidate in high_selection.values())
        lo = low_lambda
        hi = high_lambda
        for _ in range(100):
            mid = math.sqrt(lo * hi)
            current, current_bytes, current_sse = _select_for_lambda(cells, table, mid)
            if current_bytes <= budget_bytes:
                if (
                    best is None
                    or current_sse < best_sse - 1e-9
                    or (
                        abs(current_sse - best_sse) <= 1e-9
                        and current_bytes > best_bytes
                    )
                ):
                    best = current
                    best_lambda = mid
                    best_bytes = current_bytes
                    best_sse = current_sse
                hi = mid
            else:
                lo = mid
        selected = best if best is not None else high_selection
        selected_lambda = best_lambda

    selected_bytes = sum(candidate.bytes_total for candidate in selected.values())
    if selected_bytes > budget_bytes:
        raise RuntimeError("rate allocation exceeded the overall byte budget")

    allocation_rows: list[dict[str, Any]] = []
    selected_map: dict[str, dict[str, Any]] = {}
    for layer in layout["layers"]:
        layer_id = int(layer["layer_id"])
        selected_map[str(layer_id)] = {}
        for shot in layout["shots"]:
            shot_id = int(shot["shot_id"])
            candidate = selected[(layer_id, shot_id)]
            allocation_rows.append(
                {
                    "layer_id": layer_id,
                    "layer_name": layer["name"],
                    "shot_id": shot_id,
                    "frame_start": int(shot["start_frame"]),
                    "frame_end": int(shot["end_frame"]),
                    "qstep": candidate.qstep,
                    "bytes": candidate.bytes_total,
                    "mse": f"{candidate.mse:.9f}",
                    "psnr_db": f"{candidate.psnr_value:.6f}",
                    "min_frame_psnr_db": f"{candidate.min_frame_psnr:.6f}",
                    "min_psnr_required": float(layer["min_psnr"]),
                    "min_ssim_required": float(layer["min_ssim"]),
                    "quality_ok": 1,
                    "lambda": f"{selected_lambda:.12e}",
                }
            )
            selected_map[str(layer_id)][str(shot_id)] = {
                "qstep": candidate.qstep,
                "bytes": candidate.bytes_total,
                "psnr_db": candidate.psnr_value,
                "min_frame_psnr_db": candidate.min_frame_psnr,
            }
    _write_csv(
        out / "rate" / "allocation.csv",
        [
            "layer_id",
            "layer_name",
            "shot_id",
            "frame_start",
            "frame_end",
            "qstep",
            "bytes",
            "mse",
            "psnr_db",
            "min_frame_psnr_db",
            "min_psnr_required",
            "min_ssim_required",
            "quality_ok",
            "lambda",
        ],
        allocation_rows,
    )

    layer_demand: dict[int, int] = {int(layer["layer_id"]): 0 for layer in layout["layers"]}
    layer_selected: dict[int, int] = {int(layer["layer_id"]): 0 for layer in layout["layers"]}
    for (layer_id, _), candidate in demand.items():
        layer_demand[layer_id] += candidate.bytes_total
    for (layer_id, _), candidate in selected.items():
        layer_selected[layer_id] += candidate.bytes_total
    demand_total = sum(layer_demand.values())
    activity_path = out / "analysis" / "activity_report.json"
    activity_weight: dict[int, float]
    if activity_path.exists():
        activity_report = read_json(activity_path)
        sensitivity_weights = {
            int(layer_id): float(data["sensitivity_weight"])
            for layer_id, data in activity_report["layers"].items()
        }
        sensitivity_total = sum(sensitivity_weights.values())
        activity_weight = {
            layer_id: (
                sensitivity_weights[layer_id] / sensitivity_total
                if sensitivity_total > 0
                else layer_demand[layer_id] / max(1, demand_total)
            )
            for layer_id in layer_demand
        }
        activity_basis = "analysis/activity_report.json distortion_sensitivity"
    else:
        activity_weight = {
            layer_id: layer_demand[layer_id] / max(1, demand_total)
            for layer_id in layer_demand
        }
        activity_basis = "demand-byte share (activity report unavailable)"
    soft_budget_weights = {
        layer_id: (
            0.70 * (layer_demand[layer_id] / max(1, demand_total))
            + 0.30 * activity_weight[layer_id]
        )
        for layer_id in layer_demand
    }
    weight_total = sum(soft_budget_weights.values())
    soft_layer_budgets = {
        layer_id: (
            int(round(budget_bytes * value / weight_total)) if weight_total else 0
        )
        for layer_id, value in soft_budget_weights.items()
    }
    accounting_rows: list[dict[str, Any]] = []
    fallbacks: list[dict[str, Any]] = []
    for layer in layout["layers"]:
        layer_id = int(layer["layer_id"])
        allocated = layer_selected[layer_id]
        soft_budget = soft_layer_budgets[layer_id]
        overshoot = max(0, allocated - soft_budget)
        suggestions: list[dict[str, Any]] = []
        if overshoot > 0:
            for shot in layout["shots"]:
                shot_id = int(shot["shot_id"])
                cell = (layer_id, shot_id)
                current = selected[cell]
                larger = [
                    candidate
                    for candidate in table[cell]
                    if candidate.qstep > current.qstep and candidate.quality_ok
                ]
                if not larger:
                    continue
                next_candidate = min(
                    larger,
                    key=lambda item: (
                        max(0, current.bytes_total - item.bytes_total)
                        / max(1e-9, item.mse - current.mse),
                        item.qstep,
                    ),
                )
                suggested_saving = current.bytes_total - next_candidate.bytes_total
                if suggested_saving <= 0:
                    continue
                suggestions.append(
                    {
                        "shot_id": shot_id,
                        "current_qstep": current.qstep,
                        "suggested_qstep": next_candidate.qstep,
                        "estimated_saved_bytes": suggested_saving,
                        "psnr_change_db": next_candidate.psnr_value - current.psnr_value,
                    }
                )
        fallback_estimate = sum(item["estimated_saved_bytes"] for item in suggestions)
        accounting_rows.append(
            {
                "layer_id": layer_id,
                "layer_name": layer["name"],
                "allocated_bytes": allocated,
                "demand_bytes_at_quality_target": layer_demand[layer_id],
                "soft_layer_budget_bytes": soft_budget,
                "overshoot_bytes": overshoot,
                "fallback_estimated_saving_bytes": fallback_estimate,
                "fallback_quality_ok": 1 if overshoot == 0 or suggestions else 0,
            }
        )
        fallbacks.append(
            {
                "layer_id": layer_id,
                "layer_name": layer["name"],
                "allocated_bytes": allocated,
                "soft_layer_budget_bytes": soft_budget,
                "overshoot_bytes": overshoot,
                "suggestions": suggestions,
                "estimated_total_saved_bytes": fallback_estimate,
            }
        )
    _write_csv(
        out / "rate" / "layer_accounting.csv",
        [
            "layer_id",
            "layer_name",
            "allocated_bytes",
            "demand_bytes_at_quality_target",
            "soft_layer_budget_bytes",
            "overshoot_bytes",
            "fallback_estimated_saving_bytes",
            "fallback_quality_ok",
        ],
        accounting_rows,
    )

    stream_rows: list[dict[str, Any]] = []
    for layer_index, layer in enumerate(layout["layers"]):
        layer_id = int(layer["layer_id"])
        for frame in layout["frames"]:
            frame_index = int(frame["frame_index"])
            shot_id = int(frame["shot_id"])
            qstep = selected[(layer_id, shot_id)].qstep
            encoded = encode_layer_stream(
                layer_id=layer_id,
                layer_name=layer["name"],
                frame_index=frame_index,
                timestamp_ms=int(frame["timestamp_ms"]),
                shot_id=shot_id,
                image=targets[frame_index, layer_index],
                mask=masks[frame_index, layer_index],
                palette=layer["palette"],
                palette_version=int(layer["palette_version"]),
                blend_version=int(
                    next(
                        weight["blend_version"]
                        for weight in layout["blend_table"]["weights"]
                        if int(weight["layer_id"]) == layer_id
                        and int(weight["shot_id"]) == shot_id
                    )
                ),
                blend_alpha=_alpha_for(layout, layer_id, shot_id),
                background_rgb=layout["blend_table"]["background_rgb"],
                layer_order=layout["layer_order"],
                qstep=qstep,
                revision_id=1,
                block_size=int(layout["block_size"]),
            )
            path = stream_path(out / "streams", layer_id, int(frame["timestamp_ms"]))
            stream_rows.append(write_stream(path, encoded))
    stream_rows.sort(key=lambda row: (row["timestamp_ms"], row["layer_id"]))
    write_json(out / "stream_manifest.json", {"streams": stream_rows})

    plan = {
        "method": "Lagrangian qstep allocation over layer-shot cells",
        "objective": "sum(per-cell MSE + lambda * actual_stream_bytes)",
        "lambda": selected_lambda,
        "qstep_candidates": list(QSTEP_CANDIDATES),
        "budget_bytes": budget_bytes,
        "budget_derivation": budget_derivation,
        "demand_bytes_at_quality_target": demand_bytes,
        "minimum_feasible_bytes": minimum_feasible_bytes,
        "allocated_bytes": selected_bytes,
        "budget_slack_bytes": budget_bytes - selected_bytes,
        "soft_layer_budgets": {
            str(layer_id): value for layer_id, value in soft_layer_budgets.items()
        },
        "activity_basis": activity_basis,
        "activity_weights": {
            str(layer_id): value for layer_id, value in activity_weight.items()
        },
        "soft_budget_weights": {
            str(layer_id): value for layer_id, value in soft_budget_weights.items()
        },
        "selected": selected_map,
        "cells": [[layer_id, shot_id] for layer_id, shot_id in cells],
    }
    write_json(out / "rate" / "budget_plan.json", plan)
    write_json(
        out / "rate" / "fallbacks.json",
        {
            "overall_budget_bytes": budget_bytes,
            "allocated_bytes": selected_bytes,
            "layers": fallbacks,
        },
    )
    return {
        "plan": plan,
        "selected": selected,
        "table": table,
        "streams": stream_rows,
    }
