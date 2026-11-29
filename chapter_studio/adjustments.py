from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .compositor import CompositeResult, composite_premultiplied, recompute_roi
from .model import BLEND_MODES, ChapterProject
from .utils import crop_bbox


LOCAL_RECOMPUTE_TOLERANCE = 1.0e-7


@dataclass
class AdjustmentSpec:
    layer_id: str
    field: str
    value: Any


@dataclass
class AdjustmentResult:
    project: ChapterProject
    records: list[dict[str, Any]]
    support_masks: list[np.ndarray]
    affected_mask: np.ndarray
    dependency_closure: list[str]


def parse_adjustment_spec(text: str) -> AdjustmentSpec:
    if "=" not in text:
        raise ValueError(
            f"Invalid adjustment {text!r}; expected layer.field=value"
        )
    target, raw_value = text.split("=", 1)
    target = target.strip()
    raw_value = raw_value.strip()
    if "." not in target:
        raise ValueError(
            f"Invalid adjustment target {target!r}; expected layer.field"
        )
    layer_id, field = target.rsplit(".", 1)
    if field in {"mode", "blend_mode"}:
        field = "blend_mode"
        if raw_value not in BLEND_MODES:
            raise ValueError(
                f"Invalid blend mode {raw_value!r}; choose from {BLEND_MODES}"
            )
        value: Any = raw_value
    elif field == "opacity":
        value = float(raw_value)
        if not 0.0 <= value <= 1.0:
            raise ValueError("Opacity must be between 0 and 1")
    else:
        raise ValueError(f"Unsupported adjustment field: {field}")
    return AdjustmentSpec(layer_id=layer_id, field=field, value=value)


def default_adjustment_specs(project: ChapterProject) -> list[AdjustmentSpec]:
    return [
        AdjustmentSpec(
            layer_id="interactive_object",
            field="blend_mode",
            value="screen",
        )
    ]


def _layer_support(layer, opacity: float | None = None) -> np.ndarray:
    effective_opacity = layer.opacity if opacity is None else opacity
    return (layer.pixels[:, :, 3] * effective_opacity) > 1.0e-7


def apply_adjustments(
    project: ChapterProject, specs: list[AdjustmentSpec]
) -> AdjustmentResult:
    adjusted = project.copy()
    records: list[dict[str, Any]] = []
    support_masks: list[np.ndarray] = []
    changed_indices: list[int] = []

    for sequence, spec in enumerate(specs, start=1):
        index = adjusted.layer_index(spec.layer_id)
        layer = adjusted.layers[index]
        if spec.field == "opacity":
            old_value = layer.opacity
            if abs(float(spec.value) - old_value) <= 1.0e-12:
                continue
            support = _layer_support(layer, old_value) | _layer_support(
                layer, float(spec.value)
            )
            layer.opacity = float(spec.value)
        elif spec.field == "blend_mode":
            old_value = layer.blend_mode
            if spec.value == old_value:
                continue
            support = _layer_support(layer)
            layer.blend_mode = str(spec.value)
        else:
            raise ValueError(f"Unsupported field: {spec.field}")
        records.append(
            {
                "sequence": sequence,
                "layer_index": index,
                "layer_id": layer.layer_id,
                "field": spec.field,
                "old_value": old_value,
                "new_value": (
                    round(float(spec.value), 8)
                    if spec.field == "opacity"
                    else str(spec.value)
                ),
                "support_pixel_count": int(support.sum()),
            }
        )
        support_masks.append(support)
        changed_indices.append(index)

    if not records:
        affected = np.zeros(project.shape, dtype=bool)
        return AdjustmentResult(
            project=adjusted,
            records=[],
            support_masks=[],
            affected_mask=affected,
            dependency_closure=[],
        )

    affected = np.zeros(project.shape, dtype=bool)
    for support in support_masks:
        affected |= support
    first_changed = min(changed_indices)
    dependency_closure = [
        layer.layer_id for layer in project.layers[first_changed:]
    ]
    for record in records:
        record["dependency_closure"] = dependency_closure
    return AdjustmentResult(
        project=adjusted,
        records=records,
        support_masks=support_masks,
        affected_mask=affected,
        dependency_closure=dependency_closure,
    )


def validate_local_recompute(
    original: ChapterProject,
    change: AdjustmentResult,
    full_result: CompositeResult,
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    if not change.records:
        zeros = np.zeros(original.shape, dtype=np.float32)
        return (
            {
                "consistent": True,
                "first_divergence": None,
                "message": "No effective adjustment; no pixels require recompute.",
                "tolerance": LOCAL_RECOMPUTE_TOLERANCE,
            },
            {
                "diff": zeros,
                "affected_mask": change.affected_mask,
                "local_rgba": full_result.rgba.copy(),
            },
        )

    bbox = crop_bbox(change.affected_mask)
    if bbox is None:
        raise RuntimeError("Adjustment closure produced an empty affected region")
    baseline_result = composite_premultiplied(original, capture_ledger=False)
    roi_result = recompute_roi(change.project, bbox)
    y0, y1, x0, x1 = bbox
    local_rgba = baseline_result.rgba.copy()
    local_rgba[y0:y1, x0:x1] = roi_result.rgba
    diff = np.abs(local_rgba - full_result.rgba)
    diff_scalar = diff.max(axis=2)
    divergence = diff_scalar > LOCAL_RECOMPUTE_TOLERANCE
    if np.any(divergence):
        y, x = np.argwhere(divergence)[0]
        first_divergence = {
            "x": int(x),
            "y": int(y),
            "max_channel_delta": round(float(diff[y, x].max()), 9),
            "local_rgba": [round(float(value), 8) for value in local_rgba[y, x]],
            "full_rgba": [round(float(value), 8) for value in full_result.rgba[y, x]],
        }
        consistent = False
        message = "Local and full recomposition diverged."
    else:
        first_divergence = None
        consistent = True
        message = "Local recomposition matches full recomposition pixel for pixel."
    report = {
        "consistent": consistent,
        "first_divergence": first_divergence,
        "message": message,
        "tolerance": LOCAL_RECOMPUTE_TOLERANCE,
        "max_channel_delta": round(float(diff.max()), 9),
        "max_alpha_delta": round(
            float(
                np.abs(local_rgba[:, :, 3] - full_result.rgba[:, :, 3]).max()
            ),
            9,
        ),
        "affected_pixel_count": int(change.affected_mask.sum()),
        "recomputed_roi": {
            "x": x0,
            "y": y0,
            "width": x1 - x0,
            "height": y1 - y0,
            "pixel_count": int((x1 - x0) * (y1 - y0)),
        },
        "dependency_closure": change.dependency_closure,
        "adjustment_records": change.records,
    }
    arrays = {
        "diff": diff.astype(np.float32),
        "affected_mask": change.affected_mask,
        "local_rgba": local_rgba.astype(np.float32),
    }
    return report, arrays

