from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any, Mapping

import numpy as np
from PIL import Image

from .evaluator import (
    BAND_INDEX,
    _persist_region_arrays,
    compute_full_region_results,
    conclude_region,
    run_evaluation,
)
from .io_utils import (
    atomic_write_json,
    load_array,
    read_json,
    reset_output_directory,
    write_json,
)
from .metrics import (
    BAND_ORDER,
    METRIC_ARRAY_NAMES,
    analyze_region_band,
    compute_metric_maps_for_bundle,
    config_fingerprint,
    crop_region,
    load_session_bundle,
)
from .reporting import write_evaluation_outputs


METRIC_AFFECTING_KEYS = (
    "target_mid_luminance",
    "laplacian_window",
    "sharpness_reference_energy",
    "score_weights",
    "clip_low_luminance",
    "clip_high_luminance",
    "histogram_bins",
    "histogram_mid_weight",
    "histogram_clip_weight",
)


def load_replacement_image(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        return np.asarray(image.convert("L"), dtype=np.uint8)


def _pixels(array: np.ndarray) -> np.ndarray:
    return np.rint(np.clip(array, 0.0, 1.0) * 255.0).astype(np.uint8)


def _changed_region_bands(
    baseline_bundle: Mapping[str, Any],
    replacement_band: str | None,
    replacement_pixels: np.ndarray | None,
) -> set[tuple[str, str]]:
    if replacement_band is None or replacement_pixels is None:
        return set()
    old_pixels = _pixels(baseline_bundle["images"][replacement_band])
    if replacement_pixels.shape != old_pixels.shape:
        raise ValueError(
            f"replacement image shape {replacement_pixels.shape} does not match "
            f"baseline {old_pixels.shape}"
        )
    changed = set()
    for region in baseline_bundle["manifest"]["regions"]:
        x, y, width, height = region["bbox"]
        mask = baseline_bundle["masks"][region["id"]][
            y : y + height, x : x + width
        ]
        old_crop = old_pixels[y : y + height, x : x + width]
        new_crop = replacement_pixels[y : y + height, x : x + width]
        if np.any(mask & (old_crop != new_crop)):
            changed.add((region["id"], replacement_band))
    return changed


def _metric_config_changed(
    baseline_config: Mapping[str, Any],
    config: Mapping[str, Any],
) -> bool:
    return any(
        baseline_config.get(key) != config.get(key)
        for key in METRIC_AFFECTING_KEYS
    )


def _refresh_threshold_fields(
    row: dict[str, Any],
    region: Mapping[str, Any],
    band: str,
    state: Mapping[str, Any],
    config: Mapping[str, Any],
    output_dir: Path,
    bundle: Mapping[str, Any],
) -> None:
    threshold = float(config["exposure_suitability_threshold"])
    pixel_threshold = float(config["pixel_exposure_deviation_threshold"])
    row["over_limit"] = bool(row["exposure_deviation"] > threshold)
    row["exceedance"] = float(max(0.0, row["exposure_deviation"] - threshold))
    row["region_exposure_threshold"] = threshold
    row["pixel_coverage_threshold"] = pixel_threshold
    pixel_deviation_path = (
        output_dir
        / state["regions"][region["id"]]["bands"][band]["arrays"][
            "pixel_exposure_deviation"
        ]
    )
    pixel_deviation = load_array(pixel_deviation_path)
    mask = crop_region(bundle["masks"][region["id"]], region["bbox"])
    row["coverage_ratio"] = float(
        np.mean(pixel_deviation[mask] > pixel_threshold)
    )


def _row_without_storage(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in row.items()
        if key not in {"arrays", "array_sha256"}
    }


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _compare_with_full(
    state: Mapping[str, Any],
    full_results: Mapping[str, Any],
) -> list[dict[str, Any]]:
    differences: list[dict[str, Any]] = []
    for region_id in state["region_order"]:
        if region_id not in state["regions"]:
            differences.append(
                {
                    "type": "missing_region",
                    "region_id": region_id,
                    "detail": "incremental state has no result",
                }
            )
            continue
        incremental = state["regions"][region_id]
        full = full_results[region_id]
        for band in BAND_ORDER:
            incremental_row = _row_without_storage(incremental["bands"][band])
            full_row = full["bands"][band]
            if _canonical(incremental_row) != _canonical(full_row):
                differences.append(
                    {
                        "type": "region_band_score",
                        "region_id": region_id,
                        "band": band,
                        "detail": "region score row differs from full recomputation",
                    }
                )
            if (
                incremental["bands"][band]["array_sha256"]
                != full["array_sha256"][band]
            ):
                differences.append(
                    {
                        "type": "region_band_array",
                        "region_id": region_id,
                        "band": band,
                        "detail": "raw metric array hashes differ",
                    }
                )
        if _canonical(incremental["conclusion"]) != _canonical(full["conclusion"]):
            differences.append(
                {
                    "type": "conclusion",
                    "region_id": region_id,
                    "detail": "discernibility conclusion differs from full recomputation",
                }
            )
    return differences


def _changed_recommendations(
    baseline_state: Mapping[str, Any],
    new_state: Mapping[str, Any],
) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    for region_id in new_state["region_order"]:
        if region_id not in new_state["regions"]:
            continue
        before = baseline_state["regions"][region_id]["conclusion"]
        after = new_state["regions"][region_id]["conclusion"]
        before_rec = before["recommendation"]
        after_rec = after["recommendation"]
        if (
            before_rec["recommended_band"] != after_rec["recommended_band"]
            or before_rec["adjustment_direction"]
            != after_rec["adjustment_direction"]
            or before_rec["recommendation"] != after_rec["recommendation"]
            or before["discernible"] != after["discernible"]
        ):
            changes.append(
                {
                    "region_id": region_id,
                    "before_discernible": before["discernible"],
                    "after_discernible": after["discernible"],
                    "before_band": before_rec["recommended_band"],
                    "after_band": after_rec["recommended_band"],
                    "before_adjustment": before_rec["adjustment_direction"],
                    "after_adjustment": after_rec["adjustment_direction"],
                    "before_recommendation": before_rec["recommendation"],
                    "after_recommendation": after_rec["recommendation"],
                    "reason": after["primary_reason"],
                }
            )
    return changes


def run_incremental(
    session_dir: Path,
    baseline_dir: Path,
    output_dir: Path,
    config: Mapping[str, Any],
    *,
    replacement_band: str | None = None,
    replacement_path: Path | None = None,
    threshold_delta: float | None = None,
) -> dict[str, Any]:
    if replacement_band is not None and replacement_band not in BAND_ORDER:
        raise ValueError(f"replacement band must be one of {BAND_ORDER}")
    if output_dir.resolve() == baseline_dir.resolve():
        raise ValueError("incremental output must differ from the baseline directory")
    reset_output_directory(output_dir)

    baseline_state = read_json(baseline_dir / "state" / "snapshot.json")
    if baseline_state.get("status") != "complete":
        raise ValueError("baseline snapshot is not complete")
    baseline_config = baseline_state["config"]
    if threshold_delta is not None:
        config = dict(config)
        config["exposure_suitability_threshold"] = round(
            float(
                np.clip(
                    float(config["exposure_suitability_threshold"])
                    + threshold_delta,
                    0.0,
                    1.0,
                )
            ),
            6,
        )
    replacement_pixels = (
        load_replacement_image(replacement_path) if replacement_path else None
    )
    baseline_bundle = load_session_bundle(session_dir)
    frame_overrides = (
        {replacement_band: replacement_pixels}
        if replacement_band is not None and replacement_pixels is not None
        else None
    )
    bundle = load_session_bundle(session_dir, frame_overrides=frame_overrides)
    if bundle["manifest_sha256"] != baseline_bundle["manifest_sha256"]:
        raise ValueError("session manifest changed since baseline evaluation")

    metric_config_changed = _metric_config_changed(baseline_config, config)
    changed_region_bands = _changed_region_bands(
        baseline_bundle, replacement_band, replacement_pixels
    )
    if metric_config_changed:
        changed_region_bands = {
            (region["id"], band)
            for region in bundle["manifest"]["regions"]
            for band in BAND_ORDER
        }
    metric_maps = (
        compute_metric_maps_for_bundle(bundle, config)
        if changed_region_bands
        else {}
    )
    regions_by_id = {
        region["id"]: region for region in bundle["manifest"]["regions"]
    }

    shutil.copytree(baseline_dir / "state", output_dir / "state")
    state = copy.deepcopy(baseline_state)
    state["config"] = dict(config)
    state["config_fingerprint"] = config_fingerprint(config)
    state["session"]["image_sources"] = {
        band: dict(bundle["image_sources"][band]) for band in BAND_ORDER
    }
    decision_regions = {
        region_id for region_id, _ in changed_region_bands
    }
    threshold_only = not metric_config_changed
    decision_config_changed = any(
        baseline_config.get(key) != config.get(key)
        for key in (
            "exposure_suitability_threshold",
            "pixel_exposure_deviation_threshold",
            "sharpness_discernible_threshold",
            "recommendation",
        )
    )
    if threshold_only and decision_config_changed:
        decision_regions = set(state["region_order"])

    for region_id, band in sorted(
        changed_region_bands,
        key=lambda item: (state["region_order"].index(item[0]), BAND_INDEX[item[1]]),
    ):
        region = regions_by_id[region_id]
        bbox = region["bbox"]
        mask = crop_region(bundle["masks"][region_id], bbox)
        luminance = crop_region(bundle["images"][band], bbox)
        cropped_maps = {
            name: crop_region(metric_maps[band][name], bbox)
            for name in METRIC_ARRAY_NAMES
        }
        row, arrays = analyze_region_band(
            cropped_maps, luminance, mask, config
        )
        files, hashes = _persist_region_arrays(
            output_dir, output_dir / "state", region_id, band, arrays
        )
        row["arrays"] = files
        row["array_sha256"] = hashes
        row["band"] = band
        row["band_label"] = {"under": "欠曝", "normal": "正常", "over": "过曝"}[band]
        state["regions"][region_id]["bands"][band] = row

    if threshold_only:
        for region_id in state["region_order"]:
            region = regions_by_id[region_id]
            for band in BAND_ORDER:
                _refresh_threshold_fields(
                    state["regions"][region_id]["bands"][band],
                    region,
                    band,
                    state,
                    config,
                    output_dir,
                    bundle,
                )

    for region_id in state["region_order"]:
        if region_id not in decision_regions:
            continue
        region_result = state["regions"][region_id]
        band_rows = {
            band: region_result["bands"][band] for band in BAND_ORDER
        }
        region_result["conclusion"] = conclude_region(
            regions_by_id[region_id],
            band_rows,
            bundle["manifest"],
            config,
        )

    state["status"] = "complete"
    atomic_write_json(output_dir / "state" / "snapshot.json", state)
    full_results = compute_full_region_results(bundle, config)
    differences = _compare_with_full(state, full_results)
    full_compare_match = not differences
    changed_recommendations = _changed_recommendations(
        baseline_state, state
    )
    total_region_bands = len(state["region_order"]) * len(BAND_ORDER)
    incremental_report = {
        "schema_version": "artwork-incremental-report-v1",
        "baseline_dir": str(baseline_dir),
        "output_dir": str(output_dir),
        "replacement": {
            "band": replacement_band,
            "path": str(replacement_path) if replacement_path else None,
            "changed_region_bands": [
                {"region_id": region_id, "band": band}
                for region_id, band in sorted(
                    changed_region_bands,
                    key=lambda item: (
                        state["region_order"].index(item[0]),
                        BAND_INDEX[item[1]],
                    ),
                )
            ],
            "changed_region_count": len(
                {region_id for region_id, _ in changed_region_bands}
            ),
        },
        "threshold_update": {
            "baseline_threshold": float(
                baseline_config["exposure_suitability_threshold"]
            ),
            "current_threshold": float(
                config["exposure_suitability_threshold"]
            ),
            "threshold_delta": (
                float(threshold_delta) if threshold_delta is not None else 0.0
            ),
            "decision_regions_recomputed": sorted(decision_regions),
            "changed_recommendations": changed_recommendations,
        },
        "recomputation": {
            "metric_config_changed": bool(metric_config_changed),
            "region_band_metrics_recomputed": len(changed_region_bands),
            "region_band_metrics_reused": (
                total_region_bands - len(changed_region_bands)
            ),
            "region_conclusions_recomputed": len(decision_regions),
        },
        "full_compare": {
            "match": bool(full_compare_match),
            "difference_count": len(differences),
            "differences": differences,
        },
        "accepted": bool(full_compare_match),
        "rejected": not full_compare_match,
        "fallback_to_full": not full_compare_match,
        "fallback_hint": (
            "增量结果与全量重算存在逐区域差异，已拒绝增量结果并回退到全量重算。"
            if not full_compare_match
            else "增量结果与全量逐区域比对一致，无需回退。"
        ),
        "config_fingerprint": config_fingerprint(config),
    }

    if not full_compare_match:
        incremental_report_path = output_dir.parent / (
            output_dir.name + "_rejected_incremental_report.json"
        )
        write_json(incremental_report_path, incremental_report)
        shutil.rmtree(output_dir)
        run_evaluation(
            session_dir,
            config,
            output_dir,
            frame_overrides=frame_overrides,
            preserve_output=False,
        )
        incremental_report["fallback_output"] = str(output_dir)
        write_json(output_dir / "incremental_report.json", incremental_report)
        return incremental_report

    write_evaluation_outputs(output_dir, bundle, state, config)
    write_json(output_dir / "incremental_report.json", incremental_report)
    return incremental_report
