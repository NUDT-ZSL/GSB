from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

import numpy as np

from .errors import ParameterError
from .sample import CLASS_NAMES, validate_layers


@dataclass(frozen=True)
class FusionResult:
    fused_rgb: np.ndarray
    region_class: np.ndarray
    pixel_counts: dict[str, int]
    opacity: float


def _coerce_layers(
    base: np.ndarray | None,
    retouch: np.ndarray | None,
    damage: np.ndarray | None,
    damage_mask: np.ndarray | None,
    layers: Mapping[str, np.ndarray] | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if layers is not None:
        base = layers.get("base_layer", layers.get("base"))
        retouch = layers.get("retouch_layer", layers.get("retouch", layers.get("paint_layer")))
        damage = layers.get("damage_layer", layers.get("damage"))
        damage_mask = layers.get("damage_mask", layers.get("mask"))
        category_labels = layers.get("category_labels", layers.get("labels"))
    else:
        category_labels = damage_mask
    if base is None or retouch is None or damage is None or damage_mask is None:
        raise ParameterError(
            "base_layer, retouch_layer, damage_layer and damage_mask are required.",
            parameter="layers",
        )
    if category_labels is None:
        category_labels = damage_mask
    validate_layers(base, retouch, damage, damage_mask, category_labels)
    return (
        np.asarray(base, dtype=np.uint8),
        np.asarray(retouch, dtype=np.uint8),
        np.asarray(damage, dtype=np.uint8),
        np.asarray(damage_mask, dtype=np.uint8),
        np.asarray(category_labels, dtype=np.uint8),
    )


def fuse_layers(
    base: np.ndarray | None = None,
    retouch: np.ndarray | None = None,
    damage: np.ndarray | None = None,
    damage_mask: np.ndarray | None = None,
    *,
    opacity: float = 0.62,
    category_labels: np.ndarray | None = None,
    layers: Mapping[str, np.ndarray] | None = None,
) -> FusionResult:
    if not 0.0 <= opacity <= 1.0:
        raise ParameterError("Opacity must be in [0, 1].", parameter="opacity")
    base_array, retouch_array, damage_array, mask_array, labels_array = _coerce_layers(
        base, retouch, damage, damage_mask, layers
    )
    lossless_blend = np.rint(
        (1.0 - opacity) * base_array.astype(np.float64)
        + opacity * retouch_array.astype(np.float64)
    )
    lossless_blend = np.clip(lossless_blend, 0, 255).astype(np.uint8)
    fused = np.where((mask_array > 0)[..., None], damage_array, lossless_blend).astype(np.uint8)
    region_class = np.where(mask_array > 0, labels_array, 0).astype(np.uint8)
    counts_array = np.bincount(region_class.ravel(), minlength=4)
    pixel_counts = {CLASS_NAMES[index]: int(counts_array[index]) for index in range(4)}
    pixel_counts["total"] = int(region_class.size)
    return FusionResult(
        fused_rgb=fused,
        region_class=region_class,
        pixel_counts=pixel_counts,
        opacity=opacity,
    )
