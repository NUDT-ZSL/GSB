"""Local seam replacement driven by angle distortion and cut length."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable
import math

import numpy as np

from .distortion import DistortionResult, compute_distortion
from .errors import TopologyError, topology_error
from .mesh import Edge, Mesh, UnwrapConstraints, canonical_edge
from .parametric import UnwrapResult, unwrap_mesh


@dataclass
class CutEvaluation:
    cuts: frozenset[Edge]
    feasible: bool
    score: float
    seam_length: float
    seam_length_normalized: float
    weighted_angle_error: float
    weighted_area_error: float
    distortion: DistortionResult | None = None
    unwrap: UnwrapResult | None = None
    failure_code: str | None = None
    failure_message: str | None = None
    failure_details: dict | None = None

    def to_dict(self) -> dict:
        payload = {
            "cuts": [list(e) for e in sorted(self.cuts)],
            "seam_count": len(self.cuts),
            "seam_length": float(self.seam_length),
            "seam_length_normalized": float(self.seam_length_normalized),
            "weighted_angle_error": (
                float(self.weighted_angle_error) if self.feasible else None
            ),
            "weighted_angle_error_degrees": (
                math.degrees(self.weighted_angle_error) if self.feasible else None
            ),
            "weighted_area_error": (
                float(self.weighted_area_error) if self.feasible else None
            ),
            "target": float(self.score) if self.feasible else None,
            "feasible": bool(self.feasible),
        }
        if self.failure_code is not None:
            payload["failure_code"] = self.failure_code
            payload["failure_message"] = self.failure_message
        return payload


@dataclass
class OptimizationResult:
    initial_evaluation: CutEvaluation
    final_evaluation: CutEvaluation
    rounds: tuple[dict, ...]
    final_unwrap: UnwrapResult
    final_distortion: DistortionResult

    @property
    def final_cuts(self) -> frozenset[Edge]:
        return self.final_evaluation.cuts

    @property
    def seam_length(self) -> float:
        return float(self.final_evaluation.seam_length)

    @property
    def target(self) -> float:
        return float(self.final_evaluation.score)

    def to_dict(self, *, include_uv: bool = False) -> dict:
        payload = {
            "initial": self.initial_evaluation.to_dict(),
            "final": self.final_evaluation.to_dict(),
            "rounds": list(self.rounds),
            "round_count": len(self.rounds),
            "final_cuts": [list(e) for e in sorted(self.final_cuts)],
            "final_seam_length": self.seam_length,
            "final_target": self.target,
        }
        if include_uv:
            payload["final_uv"] = self.final_unwrap.to_dict()
            payload["final_distortion"] = self.final_distortion.to_dict()
        return payload


def _mesh_surface_area(mesh: Mesh) -> float:
    points = mesh.vertices[mesh.faces]
    areas = 0.5 * np.linalg.norm(
        np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]), axis=1
    )
    return float(np.sum(areas))


def evaluate_cuts(
    mesh: Mesh,
    cuts: Iterable[Edge],
    constraints: UnwrapConstraints | None = None,
) -> CutEvaluation:
    cuts = frozenset(canonical_edge(int(a), int(b)) for a, b in cuts)
    constraints = constraints or mesh.constraints
    seam_length = float(
        sum(
            np.linalg.norm(mesh.vertices[a] - mesh.vertices[b])
            for a, b in cuts
        )
    )
    normalizer = max(math.sqrt(_mesh_surface_area(mesh)), 1e-12)
    normalized = seam_length / normalizer
    try:
        unwrap = unwrap_mesh(mesh, cuts, constraints)
        distortion = compute_distortion(mesh, unwrap, constraints)
    except TopologyError as exc:
        return CutEvaluation(
            cuts=cuts,
            feasible=False,
            score=float("inf"),
            seam_length=seam_length,
            seam_length_normalized=normalized,
            weighted_angle_error=float("inf"),
            weighted_area_error=float("inf"),
            failure_code=exc.code,
            failure_message=exc.message,
            failure_details=exc.details,
        )
    score = float(
        constraints.angle_weight * distortion.weighted_angle_error
        + constraints.seam_weight * normalized
    )
    return CutEvaluation(
        cuts=cuts,
        feasible=True,
        score=score,
        seam_length=seam_length,
        seam_length_normalized=normalized,
        weighted_angle_error=float(distortion.weighted_angle_error),
        weighted_area_error=float(distortion.weighted_area_error),
        distortion=distortion,
        unwrap=unwrap,
    )


def optimize_seams(
    mesh: Mesh,
    constraints: UnwrapConstraints | None = None,
    *,
    initial_cuts: Iterable[Edge] | None = None,
    candidate_edges: Iterable[Edge] | None = None,
    required_edges: Iterable[Edge] | None = None,
) -> OptimizationResult:
    """Greedily toggle candidate seam edges while the weighted target falls.

    Each round evaluates all one-edge local replacements and accepts exactly
    one replacement only when it strictly lowers
    ``angle_weight * weighted_angle_error + seam_weight * normalized_length``.
    Required cut edges are never removed.  Topologically invalid trials are
    scored as infeasible and skipped.
    """

    constraints = constraints or mesh.constraints
    required = frozenset(
        mesh.required_seams if required_edges is None else required_edges
    )
    if initial_cuts is None:
        current = set(mesh.seams) | set(required)
    else:
        current = set(initial_cuts) | set(required)
    candidates = frozenset(
        mesh.effective_candidates() if candidate_edges is None else candidate_edges
    )
    candidates = set(candidates) | set(required)
    eligible = sorted(candidates - required)

    cache: dict[frozenset[Edge], CutEvaluation] = {}

    def evaluate(cuts: frozenset[Edge]) -> CutEvaluation:
        if cuts not in cache:
            cache[cuts] = evaluate_cuts(mesh, cuts, constraints)
        return cache[cuts]

    current_eval = evaluate(frozenset(current))
    initial_eval = current_eval
    rounds: list[dict] = [
        {
            "round": 0,
            "action": "initial",
            "accepted": True,
            "target": current_eval.score if current_eval.feasible else None,
            "feasible": current_eval.feasible,
            "seam_length": current_eval.seam_length,
            "seam_count": len(current_eval.cuts),
            "weighted_angle_error": current_eval.weighted_angle_error
            if current_eval.feasible
            else None,
        }
    ]

    for round_index in range(1, max(0, constraints.optimization_iterations) + 1):
        best: CutEvaluation | None = None
        best_edge: Edge | None = None
        best_action: str | None = None
        for edge in eligible:
            trial_cuts = frozenset(current ^ {edge})
            if not required.issubset(trial_cuts):
                continue
            trial = evaluate(trial_cuts)
            if not trial.feasible:
                continue
            if not current_eval.feasible:
                candidate_key = (trial.score, edge, 0 if edge in current else 1)
                if best is None or candidate_key < (
                    best.score,
                    best_edge,
                    0 if best_edge in current else 1,
                ):
                    best = trial
                    best_edge = edge
                    best_action = "remove" if edge in current else "add"
                continue
            if trial.score < current_eval.score - 1e-12:
                action_rank = 0 if edge in current else 1
                candidate_key = (trial.score, edge, action_rank)
                if best is None:
                    best = trial
                    best_edge = edge
                    best_action = "remove" if edge in current else "add"
                else:
                    best_key = (
                        best.score,
                        best_edge,
                        0 if best_edge in current else 1,
                    )
                    if candidate_key < best_key:
                        best = trial
                        best_edge = edge
                        best_action = "remove" if edge in current else "add"
        if best is None or best_edge is None:
            rounds.append(
                {
                    "round": round_index,
                    "action": "none",
                    "accepted": False,
                    "target": current_eval.score if current_eval.feasible else None,
                    "feasible": current_eval.feasible,
                    "seam_length": current_eval.seam_length,
                    "seam_count": len(current_eval.cuts),
                    "evaluated_replacements": len(eligible),
                }
            )
            break

        previous_target = current_eval.score if current_eval.feasible else None
        current = set(best.cuts)
        current_eval = best
        rounds.append(
            {
                "round": round_index,
                "action": best_action,
                "edge": list(best_edge),
                "accepted": True,
                "previous_target": previous_target,
                "target": current_eval.score,
                "target_delta": (
                    float(current_eval.score - previous_target)
                    if previous_target is not None
                    else None
                ),
                "seam_length": current_eval.seam_length,
                "seam_count": len(current_eval.cuts),
                "weighted_angle_error": current_eval.weighted_angle_error,
                "evaluated_replacements": len(eligible),
            }
        )

    if not current_eval.feasible:
        raise topology_error(
            "optimized seam set leaves a component that cannot be unfolded",
            {
                "failure_code": current_eval.failure_code,
                "failure_message": current_eval.failure_message,
                "failure_details": current_eval.failure_details,
                "final_cuts": [list(e) for e in sorted(current_eval.cuts)],
            },
        )
    assert current_eval.unwrap is not None
    assert current_eval.distortion is not None
    return OptimizationResult(
        initial_evaluation=initial_eval,
        final_evaluation=current_eval,
        rounds=tuple(rounds),
        final_unwrap=current_eval.unwrap,
        final_distortion=current_eval.distortion,
    )
