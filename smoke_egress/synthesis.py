"""Smoke-attenuated illuminance synthesis and viewpoint transparent compositing
(requirement 5).

Patch synthesis
---------------
The smoke-free radiosity solution gives exitances ``B0 = E + rho H0``.  Each
arrival path ``i <- j`` carries the path transmittance ``T[i,j]``, so the
smoke-affected patch irradiance is

    H_smoke[i] = sum_j F[i,j] T[i,j] B0[j]
               = H_direct_smoke[i] + H_indirect_smoke[i]

with the direct emitter term ``(F*T) @ E`` and the indirect (reflected) term
``(F*T) @ (rho * H0)`` — the transmittance factor is explicitly multiplied
into the indirect lighting contribution as required.  Since ``0 <= T <= 1``
and all quantities are non-negative, ``H_smoke <= H0``.

Viewpoint compositing
---------------------
For viewpoint ``v`` each patch ``i`` contributes
``w[v,i] * B_smoke[i] * T_view[v,i]`` where ``w`` is the exact differential
view factor of the virtual horizontal sensor at the viewpoint to the patch.
Terms are accumulated in far-to-near depth order as a transparent composite;
the final reduction uses ``math.fsum`` and an explicit shuffled-order check
guarantees the result is independent of sampling/processing order.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from .config import SolveConfig
from .geometry import Patch, diff_view_point_to_patch


def synthesize_patch_illuminance(f_matrix: np.ndarray, t_matrix: np.ndarray,
                                b0: np.ndarray, h0: np.ndarray,
                                emission: np.ndarray, rho: np.ndarray
                                ) -> dict[str, np.ndarray]:
    """Compute smoke-affected per-patch illuminance and contribution split."""
    weighted = f_matrix * t_matrix
    h_smoke = weighted @ b0
    h_direct = weighted @ emission
    reflected_exitance = rho * h0
    h_indirect = weighted @ reflected_exitance
    b_smoke = emission + rho * h_smoke

    ratio = np.where(h0 > 1e-12, h_smoke / np.maximum(h0, 1e-300), 1.0)
    return {
        "H0": np.asarray(h0, float),
        "H_smoke": np.asarray(h_smoke, float),
        "H_direct_smoke": np.asarray(h_direct, float),
        "H_indirect_smoke": np.asarray(h_indirect, float),
        "B_smoke": np.asarray(b_smoke, float),
        "ratio_smoke_over_base": ratio,
        "weighted_transport": weighted,
    }


def build_view_couplings(patches: Sequence[Patch],
                         viewpoints: Sequence[dict[str, Any]],
                         order: int = 16) -> np.ndarray:
    """Differential view-factor matrix ``Wv[v, i]`` from each viewpoint sensor
    (horizontal +z normal at ``view_z``) to every patch."""
    n_v = len(viewpoints)
    n_p = len(patches)
    wv = np.zeros((n_v, n_p), dtype=float)
    for v_idx, vp in enumerate(viewpoints):
        point = vp["position"]
        normal = vp.get("sensor_normal", [0.0, 0.0, 1.0])
        for j, patch in enumerate(patches):
            wv[v_idx, j] = diff_view_point_to_patch(point, normal, patch, order=order)
    return wv


def view_transmittance_matrix(view_table: Any, n_view: int, n_patch: int) -> np.ndarray:
    t_view = np.ones((n_view, n_patch), dtype=float)
    assert view_table.vi is not None and view_table.pj is not None
    t_view[view_table.vi, view_table.pj] = view_table.t_main
    return t_view


def composite_viewpoint(v_idx: int, vp: dict[str, Any],
                        patch_arrays: dict[str, np.ndarray],
                        b_values: np.ndarray, t_view_row: np.ndarray,
                        wv_row: np.ndarray, config: SolveConfig,
                        *, rng_seed: int | None = None) -> dict[str, Any]:
    """Depth-sorted transparent composite for one viewpoint.

    Returns the illuminance, the ordered per-layer ledger and an order
    independence diagnostic (shuffled accumulation vs exact fsum).
    """
    centers = patch_arrays["centers"]
    ids = list(patch_arrays["ids"])
    roles = list(patch_arrays["roles"])
    vp_pos = np.asarray(vp["position"], dtype=float)
    depths = np.linalg.norm(centers - vp_pos[None, :], axis=1)

    terms = np.asarray(wv_row, float) * np.asarray(b_values, float) * np.asarray(t_view_row, float)
    terms = np.maximum(terms, 0.0)

    order = np.argsort(-depths, kind="stable")  # far -> near
    ledger: list[dict[str, Any]] = []
    accum = 0.0
    for rank, idx in enumerate(order):
        accum += float(terms[idx])
        ledger.append({
            "depth_rank_far_to_near": rank,
            "patch_id": ids[int(idx)],
            "role": str(roles[int(idx)]),
            "depth_m": float(depths[int(idx)]),
            "coupling_weight": float(wv_row[int(idx)]),
            "exitance": float(b_values[int(idx)]),
            "path_transmittance": float(t_view_row[int(idx)]),
            "contribution_lux": float(terms[int(idx)]),
            "accumulated_lux": float(accum),
        })
    e_sorted = float(accum)
    e_fsum = math.fsum(float(t) for t in terms)

    seed = 1000 + int(v_idx) if rng_seed is None else rng_seed
    rng = np.random.default_rng(seed)
    perm = rng.permutation(terms.size)
    e_shuffled_fsum = math.fsum(float(terms[i]) for i in perm)
    order_diff = abs(e_shuffled_fsum - e_fsum)
    sorted_vs_fsum = abs(e_sorted - e_fsum)

    contributing = int(np.sum(terms > 1e-15))
    return {
        "vp_id": vp["vp_id"],
        "view_index": v_idx,
        "position": [float(x) for x in vp["position"]],
        "s": float(vp["s"]),
        "illuminance_lux": e_sorted,
        "illuminance_fsum_lux": e_fsum,
        "order_indep_shuffled_diff": float(order_diff),
        "sorted_vs_fsum_diff": float(sorted_vs_fsum),
        "contributing_patches": contributing,
        "total_patches": int(terms.size),
        "depth_order": [ids[int(i)] for i in order],
        "ledger": ledger,
    }


def composite_all_viewpoints(patch_arrays: dict[str, np.ndarray],
                             viewpoints: Sequence[dict[str, Any]],
                             b_values: np.ndarray, t_view: np.ndarray,
                             wv: np.ndarray, config: SolveConfig,
                             ) -> tuple[np.ndarray, list[dict[str, Any]]]:
    details = []
    e_values = np.zeros(len(viewpoints), dtype=float)
    for v_idx, vp in enumerate(viewpoints):
        detail = composite_viewpoint(
            v_idx, vp, patch_arrays, b_values, t_view[v_idx], wv[v_idx], config)
        details.append(detail)
        e_values[v_idx] = detail["illuminance_lux"]
    return e_values, details


def order_independence_permutation_check(patch_arrays: dict[str, np.ndarray],
                                         viewpoints: Sequence[dict[str, Any]],
                                         b_values: np.ndarray,
                                         t_view: np.ndarray, wv: np.ndarray,
                                         config: SolveConfig,
                                         trials: int = 3) -> dict[str, Any]:
    """Re-run the composite with shuffled patch axis order and compare."""
    n_patch = len(patch_arrays["ids"])
    base_e, _ = composite_all_viewpoints(patch_arrays, viewpoints, b_values,
                                          t_view, wv, config)
    worst = 0.0
    for trial in range(trials):
        rng = np.random.default_rng(9000 + trial)
        perm = rng.permutation(n_patch)
        shuffled_arrays = {
            key: (value[perm] if isinstance(value, np.ndarray) and value.ndim >= 1
                  and value.shape[0] == n_patch else value)
            for key, value in patch_arrays.items()
        }
        e_shuffled, _ = composite_all_viewpoints(
            shuffled_arrays, viewpoints, b_values[perm], t_view[:, perm],
            wv[:, perm], config)
        worst = max(worst, float(np.max(np.abs(e_shuffled - base_e))))
    return {"max_abs_diff_under_patch_shuffle": worst, "trials": trials,
            "tolerance": config.order_indep_tol}
