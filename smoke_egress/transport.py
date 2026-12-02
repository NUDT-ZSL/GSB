"""Sampling paths and transmittance tables (requirement 4).

Two path families are tracked:

* ``pair``  : patch-center -> patch-center paths for every form-factor-active
  directed pair (used to attenuate radiosity transport);
* ``view``  : patch-center -> viewpoint paths (used by the depth-sorted
  viewpoint transparent composite).

Each path carries the main Simpson transmittance, a sample-count sensitivity
curve (trapezoid at several counts) and the independent exact bilinear-grid
reference ``T_ref`` plus the traversed grid cells for incremental invalidation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

import numpy as np

from .config import SolveConfig
from .smoke_field import (
    SmokeField,
    exact_tau_batch,
    optical_depth_quad,
    transmittance_from_tau,
)


@dataclass
class PathTable:
    kind: str
    path_ids: list[str]
    from_ids: list[str]
    to_ids: list[str]
    a: np.ndarray                       # (P,3) start points
    b: np.ndarray                       # (P,3) end points
    pi: np.ndarray | None = None        # patch index of ``from`` (pair) or -1 (view)
    pj: np.ndarray | None = None        # patch index of ``to`` (pair) or patch index (view)
    vi: np.ndarray | None = None        # viewpoint index for view paths
    lengths: np.ndarray | None = None
    tau_main: np.ndarray | None = None
    t_main: np.ndarray | None = None
    tau_sens: np.ndarray | None = None  # (P, K)
    t_sens: np.ndarray | None = None
    sens_counts: tuple[int, ...] = ()
    tau_exact: np.ndarray | None = None
    t_ref: np.ndarray | None = None
    cells: list[set[tuple[int, int]]] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.path_ids)

    def row_dicts(self) -> list[dict[str, Any]]:
        rows = []
        k_counts = list(self.sens_counts)
        for k, pid in enumerate(self.path_ids):
            row = {
                "path_id": pid,
                "kind": self.kind,
                "from_id": self.from_ids[k],
                "to_id": self.to_ids[k],
                "length_m": float(self.lengths[k]) if self.lengths is not None else None,
                "tau_simpson": float(self.tau_main[k]) if self.tau_main is not None else None,
                "transmittance": float(self.t_main[k]) if self.t_main is not None else None,
                "tau_exact_ref": float(self.tau_exact[k]) if self.tau_exact is not None else None,
                "transmittance_exact_ref": float(self.t_ref[k]) if self.t_ref is not None else None,
                "abs_diff_quad_vs_ref": float(abs(self.t_main[k] - self.t_ref[k]))
                if self.t_main is not None and self.t_ref is not None else None,
            }
            if self.t_sens is not None:
                for j, count in enumerate(k_counts):
                    row[f"T_n{count}"] = float(self.t_sens[k, j])
            rows.append(row)
        return rows


def build_pair_paths(patch_arrays: dict[str, np.ndarray], f_matrix: np.ndarray,
                     min_factor: float = 1e-10) -> PathTable:
    ids = list(patch_arrays["ids"])
    centers = patch_arrays["centers"]
    path_ids: list[str] = []
    from_ids: list[str] = []
    to_ids: list[str] = []
    starts: list[np.ndarray] = []
    ends: list[np.ndarray] = []
    pi_list: list[int] = []
    pj_list: list[int] = []
    n = len(ids)
    for i in range(n):
        for j in range(n):
            if i == j or f_matrix[i, j] <= min_factor:
                continue
            path_ids.append(f"PAIR-{i:03d}-{j:03d}")
            from_ids.append(ids[i])
            to_ids.append(ids[j])
            starts.append(centers[i])
            ends.append(centers[j])
            pi_list.append(i)
            pj_list.append(j)
    table = PathTable(
        kind="pair", path_ids=path_ids, from_ids=from_ids, to_ids=to_ids,
        a=np.array(starts, dtype=float).reshape(-1, 3),
        b=np.array(ends, dtype=float).reshape(-1, 3),
        pi=np.array(pi_list, dtype=int), pj=np.array(pj_list, dtype=int),
    )
    table.lengths = np.linalg.norm(table.b - table.a, axis=1)
    return table


def build_view_paths(patch_arrays: dict[str, np.ndarray],
                     viewpoints: Sequence[dict[str, Any]]) -> PathTable:
    ids = list(patch_arrays["ids"])
    centers = patch_arrays["centers"]
    path_ids: list[str] = []
    from_ids: list[str] = []   # viewpoint id
    to_ids: list[str] = []     # patch id
    starts: list[np.ndarray] = []
    ends: list[np.ndarray] = []
    vi_list: list[int] = []
    pj_list: list[int] = []
    for v_idx, vp in enumerate(viewpoints):
        vp_pos = np.asarray(vp["position"], dtype=float)
        for j, pid in enumerate(ids):
            path_ids.append(f"VIEW-{v_idx:02d}-{j:03d}")
            from_ids.append(str(vp["vp_id"]))
            to_ids.append(pid)
            starts.append(vp_pos)
            ends.append(centers[j])
            vi_list.append(v_idx)
            pj_list.append(j)
    table = PathTable(
        kind="view", path_ids=path_ids, from_ids=from_ids, to_ids=to_ids,
        a=np.array(starts, dtype=float).reshape(-1, 3),
        b=np.array(ends, dtype=float).reshape(-1, 3),
        pi=np.full(len(path_ids), -1, dtype=int),
        pj=np.array(pj_list, dtype=int),
        vi=np.array(vi_list, dtype=int),
    )
    table.lengths = np.linalg.norm(table.b - table.a, axis=1)
    return table


def compute_transmittance(table: PathTable, field: SmokeField,
                          config: SolveConfig, *,
                          subset: np.ndarray | None = None) -> dict[str, Any]:
    """Fill (or recompute for ``subset`` row indices) all transmittance arrays.

    Returns a summary diagnostics dict (computed over the whole table when a
    full computation is performed).
    """
    if subset is None:
        idx = np.arange(len(table))
        full = True
    else:
        idx = np.asarray(subset, dtype=int)
        full = False

    a_sub = table.a[idx]
    b_sub = table.b[idx]

    tau_main = optical_depth_quad(a_sub, b_sub, field, config.path_samples,
                                  method="simpson")
    t_main = transmittance_from_tau(tau_main)

    counts = tuple(config.sensitivity_counts)
    tau_sens = np.zeros((idx.size, len(counts)))
    t_sens = np.zeros((idx.size, len(counts)))
    for k, count in enumerate(counts):
        tau_k = optical_depth_quad(a_sub, b_sub, field, int(count),
                                   method="trapezoid")
        tau_sens[:, k] = tau_k
        t_sens[:, k] = transmittance_from_tau(tau_k)

    tau_exact, cells = exact_tau_batch(a_sub, b_sub, field)
    t_ref = transmittance_from_tau(tau_exact)

    if full or table.tau_main is None:
        table.sens_counts = counts
        table.tau_main = np.zeros(len(table))
        table.t_main = np.zeros(len(table))
        table.tau_sens = np.zeros((len(table), len(counts)))
        table.t_sens = np.zeros((len(table), len(counts)))
        table.tau_exact = np.zeros(len(table))
        table.t_ref = np.zeros(len(table))
        table.cells = [set() for _ in range(len(table))]

    table.tau_main[idx] = tau_main
    table.t_main[idx] = t_main
    table.tau_sens[idx] = tau_sens
    table.t_sens[idx] = t_sens
    table.tau_exact[idx] = tau_exact
    table.t_ref[idx] = t_ref
    for local, global_i in enumerate(idx):
        table.cells[global_i] = cells[local]

    if not full:
        return {"recomputed_paths": int(idx.size)}

    # ---- diagnostics over all paths ----
    quad_ref_abs = np.abs(table.t_main - table.t_ref)
    sens_vs_ref = np.abs(table.t_sens - table.t_ref[:, None])
    sensitivity_summary = []
    for k, count in enumerate(counts):
        sensitivity_summary.append({
            "samples": int(count),
            "max_abs_T_vs_exact_ref": float(sens_vs_ref[:, k].max()),
            "mean_abs_T_vs_exact_ref": float(sens_vs_ref[:, k].mean()),
        })
    spread = table.t_sens.max(axis=1) - table.t_sens.min(axis=1)
    return {
        "path_count": len(table),
        "main_integrator": f"composite Simpson, {config.path_samples} intervals",
        "sensitivity_counts": list(counts),
        "sensitivity_by_count": sensitivity_summary,
        "max_sensitivity_spread_T": float(spread.max()),
        "max_abs_quad_vs_exact_ref": float(quad_ref_abs.max()),
        "mean_abs_quad_vs_exact_ref": float(quad_ref_abs.mean()),
        "max_tau": float(table.tau_main.max()),
        "min_transmittance": float(table.t_main.min()),
        "mean_transmittance": float(table.t_main.mean()),
    }


def transmittance_matrix(patch_count: int, pair_table: PathTable) -> np.ndarray:
    """Assemble the dense ``Tmat[i,j]`` attenuation matrix from pair rows."""
    t_mat = np.ones((patch_count, patch_count), dtype=float)
    assert pair_table.pi is not None and pair_table.pj is not None
    t_mat[pair_table.pi, pair_table.pj] = pair_table.t_main
    return t_mat
