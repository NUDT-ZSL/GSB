"""Acceptance checks against generator-embedded ground truth.

The generator stores the exact alpha and transmission maps it rendered from.
These helpers compare the pipeline estimates against them and also score the
edge-residual localization against the injected defect map.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .inversion import LAYER_ALPHA_MAX, InversionResult
from .model import SampleModel
from .pipeline import PipelineOutput


@dataclass
class AccuracyReport:
    alpha_mae: float
    alpha_max_abs: float
    transmission_mae: float
    transmission_max_abs: float
    layer_agreement: float
    residual_precision: float
    residual_recall: float
    monotonic_recall: float


def score(output: PipelineOutput) -> AccuracyReport:
    model: SampleModel = output.model
    result: InversionResult = output.result
    if model.truth_alpha is None or model.truth_transmission is None:
        raise ValueError("ground truth maps are required for validation")
    mask = model.mask
    alpha_mae = float(np.abs(result.alpha[mask] - model.truth_alpha[mask]).mean())
    alpha_max = float(np.abs(result.alpha[mask] - model.truth_alpha[mask]).max())
    t_mae = float(np.abs(result.transmission[mask] - model.truth_transmission[mask]).mean())
    t_max = float(np.abs(result.transmission[mask] - model.truth_transmission[mask]).max())

    # Layer membership must agree with the ground-truth alpha boundary.
    truth_layer = model.truth_alpha < LAYER_ALPHA_MAX
    est_layer = result.alpha < LAYER_ALPHA_MAX
    layer_agreement = float((truth_layer == est_layer)[mask].mean())

    # Residual localization: only the outer color halo survives the linear
    # un-mixing as an observable color leak (interior trenches are scored via
    # the monotonicity channel).
    if model.truth_residual is not None and model.truth_residual.any():
        truth_res = (model.truth_residual > 0.06) & ~mask
        est_res = output.edge.residual_mask
        tp = int((truth_res & est_res).sum())
        precision = tp / max(int(est_res.sum()), 1)
        recall = tp / max(int(truth_res.sum()), 1)
    else:
        precision, recall = 1.0, 1.0

    # Monotonicity recall: the injected edge trench (truth residual at the
    # dip strength) should overlap the spatial alpha-anomaly mask.
    dip_truth = (model.truth_residual > 0.20) & (model.truth_residual < 0.27) & mask
    dip_pixels = dip_truth & output.edge.monotonic_mask
    monotonic_recall = float(dip_pixels.sum() / max(int(dip_truth.sum()), 1))

    return AccuracyReport(
        alpha_mae=alpha_mae,
        alpha_max_abs=alpha_max,
        transmission_mae=t_mae,
        transmission_max_abs=t_max,
        layer_agreement=layer_agreement,
        residual_precision=precision,
        residual_recall=recall,
        monotonic_recall=monotonic_recall,
    )
