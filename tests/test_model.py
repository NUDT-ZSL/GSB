from __future__ import annotations

from pathlib import Path

import numpy as np

from imaging_federation.assets import load_task_assets
from imaging_federation.model import PARAMETER_ORDER, loss_and_gradients


ROOT = Path(__file__).resolve().parents[1]


def test_manual_backward_matches_finite_difference() -> None:
    assets = load_task_assets(
        ROOT / "assets" / "model_spec.json",
        ROOT / "assets" / "gradients_manifest.json",
        ROOT / "assets" / "dataset.npz",
        rounds=1,
    )
    parameters = {
        name: np.asarray(value, dtype=np.float64).copy()
        for name, value in assets.parameters.items()
    }
    images = assets.train_images[:2]
    labels = assets.train_labels[:2]
    _, gradients = loss_and_gradients(parameters, images, labels)
    epsilon = 1e-6

    for name in PARAMETER_ORDER:
        indices = tuple(0 for _ in parameters[name].shape)
        original = float(parameters[name][indices])
        parameters[name][indices] = original + epsilon
        plus, _ = loss_and_gradients(parameters, images, labels)
        parameters[name][indices] = original - epsilon
        minus, _ = loss_and_gradients(parameters, images, labels)
        parameters[name][indices] = original
        numeric = (plus - minus) / (2.0 * epsilon)
        np.testing.assert_allclose(
            float(gradients[name][indices]),
            numeric,
            rtol=1e-5,
            atol=1e-7,
        )
