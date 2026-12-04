"""Composite the separated foreground onto catalog backgrounds and verify.

The separated foreground is a straight-alpha representation (transmission
color ``F`` plus coverage ``alpha``).  Compositing onto a target catalog
background ``T`` follows the same linear mixing equation used during the
shoot::

    O = alpha * F + (1 - alpha) * T

The verification re-derives the *expected* linear result independently from
the stored layer and measures per-pixel color difference against the actual
composite, so any quantization or layer bookkeeping error is caught.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .inversion import InversionResult
from .model import SampleModel

DELTA_E_LIMIT = 2.0 / 255.0      # ~2/255 of full range on a 0..1 scale


@dataclass
class CompositeResult:
    index: int
    background: np.ndarray          # HxWx3 constant plate
    composite: np.ndarray           # HxWx3
    expected: np.ndarray            # independently recomputed reference
    delta_e: np.ndarray             # HxW per-pixel color distance
    over_limit_mask: np.ndarray
    stats: dict


def _stats(delta_e: np.ndarray, over: np.ndarray) -> dict:
    return {
        "mean": float(delta_e.mean()),
        "p50": float(np.percentile(delta_e, 50)),
        "p95": float(np.percentile(delta_e, 95)),
        "p99": float(np.percentile(delta_e, 99)),
        "max": float(delta_e.max()),
        "over_limit_pixels": int(over.sum()),
        "over_limit_fraction": float(over.mean()),
        "consistent": bool(not over.any()),
    }


def composite_all(model: SampleModel, result: InversionResult) -> list[CompositeResult]:
    h, w = model.mask.shape
    # Quantize exactly as the on-disk layer will be stored, then read back, so
    # the consistency check measures the real round-trip error a catalog
    # pipeline would see rather than an exact float identity.
    maxv = (1 << model.bit_depth) - 1
    stored_alpha = np.rint(np.clip(result.alpha, 0, 1) * maxv) / maxv
    stored_f = np.rint(np.clip(result.transmission, 0, 1) * maxv) / maxv
    outputs: list[CompositeResult] = []
    for idx, rgb in enumerate(model.label.catalog_backgrounds):
        target = np.zeros((h, w, 3), dtype=np.float64)
        target[:] = np.asarray(rgb, dtype=np.float64)
        a = stored_alpha[..., None]
        composite = a * stored_f + (1.0 - a) * target
        # Outside the silhouette alpha is zero: composite must equal target.
        composite[~model.mask] = target[~model.mask]
        # Expected full-precision reference uses the unquantized estimation.
        expected = np.where(
            model.mask[..., None],
            result.alpha[..., None] * result.transmission
            + (1.0 - result.alpha[..., None]) * target,
            target,
        )
        delta_e = np.linalg.norm(np.clip(composite, 0, 1) - np.clip(expected, 0, 1), axis=2)
        over = delta_e > DELTA_E_LIMIT
        outputs.append(
            CompositeResult(
                index=idx,
                background=target,
                composite=np.clip(composite, 0, 1),
                expected=expected,
                delta_e=delta_e,
                over_limit_mask=over,
                stats=_stats(delta_e, over),
            )
        )
    return outputs
