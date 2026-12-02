"""Linear source-response coefficients.

The whole smoke pipeline is linear in the emitted exitance vector ``E``
(only the two fixture patches carry emission ``E_s = P_s / A_s``).  Caching
the radiosity response ``g_s = (I - diag(rho) F)^{-1} e_{fixture_s}`` gives
per-lumen response vectors for patches and viewpoints, used both by the
adjustment recommendations and by the exact power-revision incremental update.
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .config import SolveConfig
from .geometry import Patch
from .radiosity import source_response


def compute_source_responses(f_matrix: np.ndarray, t_matrix: np.ndarray,
                             wv: np.ndarray, t_view: np.ndarray,
                             patch_arrays: dict[str, np.ndarray],
                             patches: Sequence[Patch],
                             lights: Sequence[dict[str, Any]],
                             config: SolveConfig) -> dict[str, Any]:
    n_patch = len(patches)
    n_view = wv.shape[0]
    rho = patch_arrays["rho"]
    ids = list(patch_arrays["ids"])
    index_by_id = {pid: i for i, pid in enumerate(ids)}

    patch_resp = np.zeros((n_patch, len(lights)), dtype=float)   # lux per lm
    view_resp = np.zeros((n_view, len(lights)), dtype=float)     # lux per lm
    responses_b: list[np.ndarray] = []
    fixture_indices: list[int] = []

    weighted_transport = f_matrix * t_matrix
    view_transport = wv * t_view

    for s_idx, light in enumerate(lights):
        fixture_id = str(light["fixture_patch_id"])
        fs = index_by_id[fixture_id]
        area = float(light.get("fixture_area") or patches[fs].area)
        g_s = source_response(f_matrix, rho, fs, area, config)
        responses_b.append(g_s)
        fixture_indices.append(fs)
        patch_resp[:, s_idx] = (weighted_transport @ g_s) / area

        b_resp = rho * patch_resp[:, s_idx]
        b_resp[fs] += 1.0 / area
        view_resp[:, s_idx] = view_transport @ b_resp

    return {
        "PatchResp": patch_resp,
        "ViewResp": view_resp,
        "B_response": responses_b,
        "fixture_indices": fixture_indices,
    }
