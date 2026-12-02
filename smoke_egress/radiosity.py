"""Diffuse radiosity iteration for the smoke-free base solution (requirement 3).

With ``F[i,j]`` the view factor from patch ``i`` to ``j`` and the
reciprocity-consistent relation ``H_i = sum_j F[i,j] B_j``, the radiosity
equation is

    B = E + diag(rho) F B          <=>   (I - diag(rho) F) B = E

where ``E`` is the Lambertian luminous exitance of emissive fixture patches
(``E = power / area``).  We solve the fixed point with in-place Gauss-Seidel
iterations and record the per-round update residual and equation residual so
that a non-converged run still leaves a diagnostic trajectory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import SolveConfig


@dataclass
class RadiosityResult:
    B: np.ndarray                         # radiosity/exitance [lm/m^2]
    H: np.ndarray                         # smoke-free irradiance [lux] = F @ B
    iterations: int
    converged: bool
    final_update_residual: float
    final_equation_residual: float
    trajectory: list[dict[str, float]] = field(default_factory=list)
    energy_balance: dict[str, float] = field(default_factory=dict)

    def to_report(self) -> dict[str, Any]:
        return {
            "iterations": int(self.iterations),
            "converged": bool(self.converged),
            "tolerance": None,  # filled by caller if needed
            "final_update_residual": float(self.final_update_residual),
            "final_equation_residual": float(self.final_equation_residual),
            "trajectory_length": len(self.trajectory),
            "trajectory": self.trajectory,
            "energy_balance": self.energy_balance,
            "H_min": float(self.H.min()),
            "H_max": float(self.H.max()),
            "H_mean": float(self.H.mean()),
        }


def solve_radiosity(f_matrix: np.ndarray, rho: np.ndarray, emission: np.ndarray,
                    config: SolveConfig | None = None,
                    *, tol: float | None = None,
                    max_iter: int | None = None,
                    record_trajectory: bool = True,
                    areas: np.ndarray | None = None) -> RadiosityResult:
    """Gauss-Seidel fixed-point iteration for ``B = E + D_rho F B``."""
    cfg = config or SolveConfig()
    tol = cfg.radiosity_tol if tol is None else tol
    max_iter = cfg.radiosity_max_iter if max_iter is None else max_iter

    n = f_matrix.shape[0]
    rho = np.asarray(rho, dtype=float)
    emission = np.asarray(emission, dtype=float)
    B = emission.copy()  # initial guess: emitters at their exitance
    trajectory: list[dict[str, float]] = []
    converged = False
    update_res = float("inf")
    eq_res = float("inf")

    for iteration in range(1, max_iter + 1):
        B_old = B.copy()
        for i in range(n):
            # Gauss-Seidel: use already-updated B[j] for j < i
            incoming = float(f_matrix[i, :i] @ B[:i])
            incoming += float(f_matrix[i, i + 1:] @ B[i + 1:])
            B[i] = emission[i] + rho[i] * incoming

        update_res = float(np.max(np.abs(B - B_old)) /
                           max(float(np.max(np.abs(B))), 1e-300))
        equation = B - emission - rho * (f_matrix @ B)
        eq_res = float(np.max(np.abs(equation)) /
                       max(float(np.max(np.abs(B))), 1e-300))
        if record_trajectory or iteration <= 20 or iteration % 10 == 0:
            trajectory.append({
                "iteration": iteration,
                "update_residual": update_res,
                "equation_residual": eq_res,
                "B_max": float(np.max(np.abs(B))),
            })
        if update_res < tol:
            converged = True
            break

    H = f_matrix @ B
    energy = energy_balance(f_matrix, rho, emission, B, H, areas=areas)
    return RadiosityResult(
        B=B, H=H, iterations=iteration, converged=converged,
        final_update_residual=update_res, final_equation_residual=eq_res,
        trajectory=trajectory, energy_balance=energy)


def energy_balance(f_matrix: np.ndarray, rho: np.ndarray, emission: np.ndarray,
                   B: np.ndarray, H: np.ndarray,
                   areas: np.ndarray | None = None) -> dict[str, float]:
    """Global power balance diagnostic.

    Emitted power ``sum A_i E_i`` should equal absorbed power
    ``sum A_i (1-rho_i) H_i`` for a closed enclosure (up to F numerical error).
    """
    n = f_matrix.shape[0]
    if areas is None:
        areas = np.ones(n)
    emitted = float(np.sum(areas * emission))
    absorbed = float(np.sum(areas * (1.0 - rho) * H))
    denominator = max(emitted, 1e-300)
    return {
        "emitted_power_W_lm": emitted,
        "absorbed_power_W_lm": absorbed,
        "balance_ratio_absorbed_over_emitted": absorbed / denominator,
        "relative_imbalance": abs(absorbed - emitted) / denominator,
    }


def source_response(f_matrix: np.ndarray, rho: np.ndarray,
                    fixture_index: int, area: float,
                    config: SolveConfig) -> np.ndarray:
    """Radiosity response ``g_s = M e_{fixture}`` to unit exitance at one
    fixture patch (used by the exact linear power-revision update)."""
    emission = np.zeros(f_matrix.shape[0])
    emission[fixture_index] = 1.0
    result = solve_radiosity(f_matrix, rho, emission, config,
                             tol=min(config.radiosity_tol, 1e-12),
                             max_iter=config.radiosity_max_iter * 3,
                             record_trajectory=False)
    return result.B
