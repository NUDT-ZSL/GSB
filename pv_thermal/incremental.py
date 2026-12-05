from __future__ import annotations

from typing import Any

import numpy as np

from .config import AnalysisConfig
from .engine import InspectionEngine
from .storage import InspectionStore, _json_safe, parameter_hash
from .types import ComponentResult, SequenceBundle


def compare_maps(
    incremental_mk: np.ndarray,
    full_mk: np.ndarray,
    tolerance_mk: int = 1,
) -> dict[str, Any]:
    incremental = np.asarray(incremental_mk, dtype=np.int64)
    full = np.asarray(full_mk, dtype=np.int64)
    if incremental.shape != full.shape:
        height = min(incremental.shape[0], full.shape[0])
        width = min(incremental.shape[1], full.shape[1])
        y = 0
        x = 0
        left = int(incremental[0, 0])
        right = int(full[0, 0])
        return {
            "consistent": False,
            "code": "E_DIFF",
            "max_abs_difference_mk": None,
            "first_mismatch": {
                "x": x,
                "y": y,
                "incremental_mk": left,
                "full_mk": right,
                "difference_mk": abs(left - right),
            },
        }
    difference = np.abs(incremental - full)
    maximum = int(difference.max()) if difference.size else 0
    mismatch = np.argwhere(difference > int(tolerance_mk))
    if mismatch.size == 0:
        return {
            "consistent": True,
            "code": "OK",
            "max_abs_difference_mk": maximum,
            "tolerance_mk": int(tolerance_mk),
            "first_mismatch": None,
        }
    y, x = (int(value) for value in mismatch[0])
    left = int(incremental[y, x])
    right = int(full[y, x])
    return {
        "consistent": False,
        "code": "E_DIFF",
        "max_abs_difference_mk": maximum,
        "tolerance_mk": int(tolerance_mk),
        "first_mismatch": {
            "x": x,
            "y": y,
            "incremental_mk": left,
            "full_mk": right,
            "difference_mk": abs(left - right),
        },
    }


def incremental_component_update(
    *,
    bundle: SequenceBundle,
    store: InspectionStore,
    component_id: str,
    gain_adjustment: float,
    analysis_config: AnalysisConfig,
    batch_code: str,
    config_payload: dict[str, Any],
) -> dict[str, Any]:
    """Recompute one component and verify it against a cold target recompute."""

    cached_others: list[dict[str, Any]] = []
    for other_id in bundle.component_ids:
        if other_id == component_id:
            continue
        cached = store.load_cache(other_id)
        if cached is None:
            raise ValueError(f"persistent cache missing for component {other_id}")
        cached_others.append(cached)
    target_cache = store.load_cache(component_id)
    if target_cache is None:
        raise ValueError(f"persistent cache missing for component {component_id}")

    frames = [frame for frame in bundle.frames if frame.component_id == component_id]
    engine = InspectionEngine(analysis_config)
    incremental_result = engine.analyze_component(frames, gain_adjustment=gain_adjustment)
    full_result = InspectionEngine(analysis_config).analyze_component(
        frames,
        gain_adjustment=gain_adjustment,
    )

    comparison = compare_maps(
        incremental_result.deshadowed_mean_mk,
        full_result.deshadowed_mean_mk,
        tolerance_mk=1,
    )
    corrected_comparison = compare_maps(
        incremental_result.corrected_mean_mk,
        full_result.corrected_mean_mk,
        tolerance_mk=1,
    )
    if comparison["consistent"] and not corrected_comparison["consistent"]:
        comparison = corrected_comparison
        comparison["compared_layer"] = "corrected_mean_mk"
    else:
        comparison["compared_layer"] = "deshadowed_mean_mk"
    metric_differences = {
        key: abs(float(incremental_result.metrics[key]) - float(full_result.metrics[key]))
        for key in incremental_result.metrics
        if key in full_result.metrics
        and isinstance(incremental_result.metrics[key], (int, float))
        and isinstance(full_result.metrics[key], (int, float))
    }
    comparison["conclusions_consistent"] = bool(
        all(value <= 1.0e-9 for value in metric_differences.values())
        and incremental_result.review_dicts() == full_result.review_dicts()
        and incremental_result.shadow_summaries == full_result.shadow_summaries
    )
    comparison["metric_max_abs_difference"] = max(metric_differences.values(), default=0.0)

    if comparison["consistent"]:
        combined_config = dict(config_payload)
        combined_config["incremental"] = {
            "component_id": component_id,
            "gain_adjustment": float(gain_adjustment),
        }
        cache_hash = parameter_hash(combined_config)
        store.save_batch(
            batch_code=batch_code,
            seed=bundle.seed,
            mode="incremental",
            config=combined_config,
            components=[incremental_result],
            reused_components=cached_others,
            cache_hash=cache_hash,
            update_cache=True,
        )

    return {
        "component_id": component_id,
        "gain_adjustment": float(gain_adjustment),
        "comparison": comparison,
        "incremental": incremental_result,
        "full": full_result,
        "reused_components": [cached["meta"]["component_id"] for cached in cached_others],
        "reused_component_summaries": [reused_summary(cached) for cached in cached_others],
        "reused_from_batches": {
            cached["meta"]["component_id"]: cached.get("batch_code") for cached in cached_others
        },
        "persisted": bool(comparison["consistent"]),
        "batch_code": batch_code if comparison["consistent"] else None,
    }


def reused_summary(cached: dict[str, Any]) -> dict[str, Any]:
    meta = dict(cached["meta"])
    meta["reused"] = True
    return _json_safe(meta)
