"""Non-negative matrix factorisation with multiplicative updates."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from .constants import DENOMINATOR_FLOOR
from .errors import InvalidMatrixError, InvalidRankSequenceError, RankDimensionError


@dataclass(frozen=True)
class NMFConfig:
    max_iter: int = 500
    tolerance: float = 1.0e-8
    denominator_floor: float = DENOMINATOR_FLOOR
    random_state: int = 20261207
    check_nonfinite: bool = True
    initial_lower: float = 0.10
    initial_upper: float = 1.00

    def validate(self) -> None:
        if self.max_iter < 1:
            raise ValueError("max_iter must be positive")
        if not np.isfinite(self.tolerance) or self.tolerance < 0:
            raise ValueError("tolerance must be finite and non-negative")
        if not np.isfinite(self.denominator_floor) or self.denominator_floor <= 0:
            raise ValueError("denominator_floor must be finite and positive")
        if self.initial_lower < 0 or self.initial_upper <= self.initial_lower:
            raise ValueError("initial factor range is invalid")


@dataclass
class NMFResult:
    rank: int
    coefficients: np.ndarray
    basis: np.ndarray
    basis_full: np.ndarray
    initial_coefficients: np.ndarray
    initial_basis: np.ndarray
    retained_column_indices: list[int]
    dropped_column_indices: list[int]
    retained_feature_names: list[str]
    dropped_feature_names: list[str]
    iterations: list[dict[str, Any]]
    protection_events: list[dict[str, Any]]
    denominator_clip_total: int
    status: str
    converged: bool
    input_shape: tuple[int, int]
    effective_input_shape: tuple[int, int]
    input_frobenius_norm: float
    config: dict[str, Any] = field(default_factory=dict)

    @property
    def reconstruction_error(self) -> float:
        if not self.iterations:
            return math.nan
        return float(self.iterations[-1]["reconstruction_error"])

    @property
    def relative_error(self) -> float:
        if not self.iterations:
            return math.nan
        return float(self.iterations[-1]["relative_reconstruction_error"])


def reconstruction_error(
    matrix: np.ndarray,
    coefficients: np.ndarray,
    basis: np.ndarray,
) -> tuple[float, float]:
    """Return absolute Frobenius and relative Frobenius reconstruction errors."""

    x = np.asarray(matrix, dtype=float)
    w = np.asarray(coefficients, dtype=float)
    h = np.asarray(basis, dtype=float)
    with np.errstate(over="ignore", invalid="ignore"):
        residual = x - w @ h
    absolute = _stable_frobenius_norm(residual)
    denominator = max(_stable_frobenius_norm(x), 1.0e-15)
    return absolute, absolute / denominator


def _stable_frobenius_norm(matrix: np.ndarray) -> float:
    """Frobenius norm with scaling to avoid overflow for large finite inputs."""

    values = np.asarray(matrix, dtype=float)
    if values.size == 0:
        return 0.0
    if not np.all(np.isfinite(values)):
        return float("inf") if not np.any(np.isnan(values)) else float("nan")
    maximum = float(np.max(np.abs(values)))
    if maximum == 0.0:
        return 0.0
    scaled = values / maximum
    with np.errstate(over="ignore", invalid="ignore"):
        value = float(maximum * np.sqrt(np.sum(scaled * scaled)))
    if not np.isfinite(value):
        return float(np.finfo(float).max)
    return value


def _validate_matrix(matrix: np.ndarray, rank: int) -> np.ndarray:
    x = np.asarray(matrix, dtype=float)
    if x.ndim != 2:
        raise InvalidMatrixError(
            "NMF input must be a two-dimensional matrix",
            details={"shape": list(x.shape)},
        )
    if x.shape[0] < 1 or x.shape[1] < 1:
        raise InvalidMatrixError(
            "NMF input matrix must not be empty",
            details={"shape": list(x.shape)},
        )
    if not np.all(np.isfinite(x)):
        raise InvalidMatrixError(
            "NMF input matrix contains NaN or infinity",
            details={"shape": list(x.shape)},
        )
    if np.any(x < 0):
        raise InvalidMatrixError(
            "NMF input matrix contains negative values",
            details={"shape": list(x.shape), "minimum": float(np.min(x))},
        )
    if not isinstance(rank, (int, np.integer)) or int(rank) < 1:
        raise InvalidRankSequenceError(
            "NMF rank must be a positive integer",
            details={"rank": int(rank) if isinstance(rank, (int, np.integer)) else str(rank)},
        )
    rank = int(rank)
    if rank > x.shape[0] or rank > x.shape[1]:
        raise RankDimensionError(
            f"rank {rank} exceeds the sample/feature limit "
            f"min({x.shape[0]}, {x.shape[1]})",
            details={
                "rank": rank,
                "sample_count": int(x.shape[0]),
                "feature_count": int(x.shape[1]),
                "maximum_rank": int(min(x.shape[0], x.shape[1])),
            },
        )
    return x


def _canonical_component_order(basis: np.ndarray) -> list[int]:
    feature_count = basis.shape[1]
    order: list[int] = []
    for component_index in range(basis.shape[0]):
        max_abs = float(np.max(np.abs(basis[component_index]))) if feature_count else 0.0
        signature = tuple(
            -abs(float(value)) for value in basis[component_index]
        )
        order.append((component_index, -max_abs, signature))
    ordered = sorted(order, key=lambda item: (item[1], item[2], item[0]))
    return [item[0] for item in ordered]


def _check_finite_factors(
    coefficients: np.ndarray,
    basis: np.ndarray,
    check_nonfinite: bool,
) -> tuple[bool, str]:
    if not check_nonfinite:
        return True, ""
    if not np.all(np.isfinite(coefficients)):
        return False, "non_finite_coefficient_matrix"
    if not np.all(np.isfinite(basis)):
        return False, "non_finite_basis_matrix"
    if np.any(coefficients < 0) or np.any(basis < 0):
        return False, "negative_factor_value"
    return True, ""


def solve_nmf(
    matrix: np.ndarray,
    rank: int,
    config: NMFConfig | None = None,
    feature_names: Sequence[str] | None = None,
) -> NMFResult:
    """Solve one rank with a fixed, documented multiplicative-update order.

    Each iteration first updates H, then W:

    H <- H * (W.T X) / max(W.T W H, floor)
    W <- W * (X H.T) / max(W H H.T, floor)

    Both divisions use the configured lower bound. If either factor becomes
    non-finite after an update, both factors are restored to the snapshot from
    before that iteration and the rank stops with a recorded protection event.
    """

    cfg = config or NMFConfig()
    cfg.validate()
    x = _validate_matrix(matrix, rank)
    rank = int(rank)
    n_samples, feature_count = x.shape
    names = list(feature_names) if feature_names is not None else [
        f"col_{index}" for index in range(feature_count)
    ]
    if len(names) != feature_count:
        raise ValueError("feature_names length does not match matrix columns")

    retained_indices = [index for index in range(feature_count) if np.any(x[:, index] > 0)]
    dropped_indices = [index for index in range(feature_count) if index not in retained_indices]
    retained_names = [names[index] for index in retained_indices]
    dropped_names = [names[index] for index in dropped_indices]
    x_effective = x[:, retained_indices]
    effective_features = x_effective.shape[1]
    if rank > effective_features or rank > n_samples:
        raise RankDimensionError(
            f"rank {rank} exceeds the effective sample/feature limit "
            f"after all-zero column removal: min({n_samples}, {effective_features})",
            details={
                "rank": rank,
                "sample_count": n_samples,
                "feature_count": feature_count,
                "effective_feature_count": effective_features,
                "dropped_all_zero_columns": dropped_names,
                "maximum_rank": int(min(n_samples, effective_features)),
            },
        )
    if effective_features == 0:
        raise InvalidMatrixError("NMF input has no non-zero feature columns")

    seed = int(cfg.random_state) + rank * 1009
    rng = np.random.default_rng(seed)
    coefficients = rng.uniform(
        cfg.initial_lower,
        cfg.initial_upper,
        size=(n_samples, rank),
    )
    basis = rng.uniform(
        cfg.initial_lower,
        cfg.initial_upper,
        size=(rank, effective_features),
    )
    initial_coefficients = coefficients.copy()
    initial_basis = basis.copy()

    input_norm = _stable_frobenius_norm(x_effective)
    abs_error, rel_error = reconstruction_error(
        x_effective, coefficients, basis
    )
    iterations: list[dict[str, Any]] = [
        {
            "iteration": 0,
            "reconstruction_error": abs_error,
            "relative_reconstruction_error": rel_error,
            "denominator_clips": 0,
            "protection_triggered": False,
        }
    ]
    protection_events: list[dict[str, Any]] = []
    denominator_clip_total = 0
    status = "max_iter_reached"
    converged = False

    for iteration in range(1, cfg.max_iter + 1):
        snapshot_coefficients = coefficients.copy()
        snapshot_basis = basis.copy()

        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            numerator_basis = coefficients.T @ x_effective
            denominator_basis = coefficients.T @ coefficients @ basis
        basis_clip_count = int(
            np.count_nonzero(denominator_basis < cfg.denominator_floor)
        )
        denominator_clip_total += basis_clip_count
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            basis_candidate = basis * numerator_basis / np.maximum(
                denominator_basis, cfg.denominator_floor
            )

        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            numerator_coefficients = x_effective @ basis_candidate.T
            denominator_coefficients = (
                coefficients @ basis_candidate @ basis_candidate.T
            )
        coefficient_clip_count = int(
            np.count_nonzero(denominator_coefficients < cfg.denominator_floor)
        )
        denominator_clip_total += coefficient_clip_count
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            coefficient_candidate = coefficients * numerator_coefficients / np.maximum(
                denominator_coefficients, cfg.denominator_floor
            )

        finite, reason = _check_finite_factors(
            coefficient_candidate,
            basis_candidate,
            cfg.check_nonfinite,
        )
        if not finite:
            coefficients = snapshot_coefficients
            basis = snapshot_basis
            protection_events.append(
                {
                    "rank": rank,
                    "iteration": iteration,
                    "factor": (
                        "coefficient_matrix"
                        if reason == "non_finite_coefficient_matrix"
                        else "basis_matrix"
                        if reason == "non_finite_basis_matrix"
                        else "both"
                    ),
                    "reason": reason,
                    "action": "rolled_back_to_last_acceptable_iteration",
                    "rolled_back_to_iteration": iteration - 1,
                }
            )
            status = "protected_nonfinite_rollback"
            iterations.append(
                {
                    "iteration": iteration,
                    "reconstruction_error": iterations[-1]["reconstruction_error"],
                    "relative_reconstruction_error": iterations[-1][
                        "relative_reconstruction_error"
                    ],
                    "denominator_clips": basis_clip_count + coefficient_clip_count,
                    "protection_triggered": True,
                }
            )
            break

        coefficients = coefficient_candidate
        basis = basis_candidate
        abs_error, rel_error = reconstruction_error(x_effective, coefficients, basis)
        if not np.isfinite(abs_error) or not np.isfinite(rel_error):
            coefficients = snapshot_coefficients
            basis = snapshot_basis
            protection_events.append(
                {
                    "rank": rank,
                    "iteration": iteration,
                    "factor": "both",
                    "reason": "non_finite_reconstruction_error",
                    "action": "rolled_back_to_last_acceptable_iteration",
                    "rolled_back_to_iteration": iteration - 1,
                }
            )
            status = "protected_nonfinite_rollback"
            iterations.append(
                {
                    "iteration": iteration,
                    "reconstruction_error": iterations[-1]["reconstruction_error"],
                    "relative_reconstruction_error": iterations[-1][
                        "relative_reconstruction_error"
                    ],
                    "denominator_clips": basis_clip_count + coefficient_clip_count,
                    "protection_triggered": True,
                }
            )
            break

        iterations.append(
            {
                "iteration": iteration,
                "reconstruction_error": abs_error,
                "relative_reconstruction_error": rel_error,
                "denominator_clips": basis_clip_count + coefficient_clip_count,
                "protection_triggered": False,
            }
        )
        previous_relative = float(
            iterations[-2]["relative_reconstruction_error"]
        )
        improvement = previous_relative - rel_error
        if improvement <= cfg.tolerance * max(previous_relative, 1.0):
            status = "converged"
            converged = True
            break

    order = _canonical_component_order(basis)
    basis = basis[order, :]
    coefficients = coefficients[:, order]

    basis_full = np.zeros((rank, feature_count), dtype=float)
    if retained_indices:
        basis_full[:, retained_indices] = basis

    return NMFResult(
        rank=rank,
        coefficients=coefficients,
        basis=basis,
        basis_full=basis_full,
        initial_coefficients=initial_coefficients,
        initial_basis=initial_basis,
        retained_column_indices=retained_indices,
        dropped_column_indices=dropped_indices,
        retained_feature_names=retained_names,
        dropped_feature_names=dropped_names,
        iterations=iterations,
        protection_events=protection_events,
        denominator_clip_total=denominator_clip_total,
        status=status,
        converged=converged,
        input_shape=(n_samples, feature_count),
        effective_input_shape=(n_samples, effective_features),
        input_frobenius_norm=input_norm,
        config={
            "update_order": ["basis_H", "coefficient_W"],
            "update_equations": [
                "H <- H * (W.T @ X) / max(W.T @ W @ H, denominator_floor)",
                "W <- W * (X @ H.T) / max(W @ H @ H.T, denominator_floor)",
            ],
            "max_iter": cfg.max_iter,
            "tolerance": cfg.tolerance,
            "denominator_floor": cfg.denominator_floor,
            "init_lower": cfg.initial_lower,
            "init_upper": cfg.initial_upper,
            "init_seed_formula": "random_state + rank * 1009",
            "init_seed": seed,
            "canonical_component_order": "descending maximum absolute basis loading",
        },
    )


def solve_rank_sequence(
    matrix: np.ndarray,
    ranks: Sequence[int],
    config: NMFConfig | None = None,
    feature_names: Sequence[str] | None = None,
) -> list[NMFResult]:
    """Solve the requested ranks one by one, preserving the supplied order."""

    rank_values = list(ranks)
    if not rank_values:
        raise InvalidRankSequenceError("rank sequence must not be empty")
    if any(
        isinstance(rank, (bool, np.bool_))
        or not isinstance(rank, (int, np.integer))
        for rank in rank_values
    ):
        raise InvalidRankSequenceError(
            "all ranks must be integers",
            details={"rank_sequence": [str(rank) for rank in rank_values]},
        )
    rank_values = [int(rank) for rank in rank_values]
    if len(set(rank_values)) != len(rank_values):
        raise InvalidRankSequenceError(
            "rank sequence must not contain duplicates",
            details={"rank_sequence": rank_values},
        )
    if any(rank < 1 for rank in rank_values):
        raise InvalidRankSequenceError(
            "all ranks must be positive integers",
            details={"rank_sequence": rank_values},
        )
    results: list[NMFResult] = []
    for rank in rank_values:
        results.append(solve_nmf(matrix, rank, config=config, feature_names=feature_names))
    return results
