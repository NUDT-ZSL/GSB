from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .io_utils import (
    array_sha256,
    atomic_write_json,
    read_json,
    relative_to,
    reset_output_directory,
    save_array,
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


STATE_SCHEMA = "artwork-evaluation-state-v1"
OUTPUT_METRIC_NAMES = METRIC_ARRAY_NAMES + ("pixel_exposure_deviation",)


BAND_LABELS = {"under": "欠曝", "normal": "正常", "over": "过曝"}
BAND_INDEX = {band: index for index, band in enumerate(BAND_ORDER)}
FACTOR_LABELS = {
    "none": "无主要限制",
    "sharpness": "清晰度不足",
    "exposure": "曝光偏离",
    "both": "清晰度与曝光双重限制",
}


def _exposure_by_band(manifest: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["band"]: item for item in manifest["exposures"]}


def _band_quality(row: Mapping[str, Any], config: Mapping[str, Any]) -> float:
    weights = config["score_weights"]
    return float(
        weights["sharpness"] * row["sharpness_score"]
        + weights["exposure"] * row["exposure_suitability_score"]
    )


def _acceptable_bands(
    band_rows: Mapping[str, Mapping[str, Any]],
    config: Mapping[str, Any],
) -> list[str]:
    threshold = float(config["exposure_suitability_threshold"])
    return [
        band
        for band in BAND_ORDER
        if band_rows[band]["exposure_deviation"] <= threshold
    ]


def _viable_bands(
    band_rows: Mapping[str, Mapping[str, Any]],
    config: Mapping[str, Any],
) -> list[str]:
    sharpness_floor = float(config["sharpness_discernible_threshold"])
    exposure_threshold = float(config["exposure_suitability_threshold"])
    return [
        band
        for band in BAND_ORDER
        if band_rows[band]["sharpness_score"] >= sharpness_floor
        and band_rows[band]["exposure_deviation"] <= exposure_threshold
    ]


def _next_band(band: str, direction: int) -> str:
    index = BAND_INDEX[band] + direction
    index = max(0, min(len(BAND_ORDER) - 1, index))
    return BAND_ORDER[index]


def _direction_for_band(row: Mapping[str, Any], config: Mapping[str, Any]) -> str:
    target = float(config["target_mid_luminance"])
    margin = float(config["recommendation"]["exposure_direction_margin"])
    median = float(row["histogram_median"])
    if median < target - margin or row["low_clip_fraction"] >= 0.30:
        return "underexposed"
    if median > target + margin or row["high_clip_fraction"] >= 0.30:
        return "overexposed"
    return "centered"


def _primary_factor(
    region: Mapping[str, Any],
    band_rows: Mapping[str, Mapping[str, Any]],
    discernible: bool,
    config: Mapping[str, Any],
) -> tuple[str, str]:
    if discernible:
        return "none", "至少一个曝光档同时满足清晰度下限与曝光适宜性阈值"
    sharpness_floor = float(config["sharpness_discernible_threshold"])
    exposure_threshold = float(config["exposure_suitability_threshold"])
    maximum_sharpness = max(row["sharpness_score"] for row in band_rows.values())
    minimum_exposure = min(row["exposure_deviation"] for row in band_rows.values())
    sharpness_gap = max(0.0, sharpness_floor - maximum_sharpness) / max(
        sharpness_floor, 1e-9
    )
    exposure_gap = max(0.0, minimum_exposure - exposure_threshold) / max(
        exposure_threshold, 1e-9
    )
    flags = region.get("marker_flags", {})
    if bool(flags.get("all_dark", False)):
        return "exposure", "全暗标记区三档均无有效亮度中值，主要受曝光偏离限制"
    highlight_evidence = any(
        row["high_clip_fraction"] >= 0.20 or row["high_clip_fraction"] >= 0.08
        and row["histogram_median"] > config["target_mid_luminance"]
        for row in band_rows.values()
    )
    if bool(flags.get("local_highlight", False)) and highlight_evidence:
        return "exposure", "局部高光标记存在高亮截断，主要受曝光偏离限制"
    if sharpness_gap > exposure_gap:
        return (
            "sharpness",
            f"最大区域清晰度 {maximum_sharpness:.4f} 低于下限 "
            f"{sharpness_floor:.4f}，主要受清晰度不足限制",
        )
    if exposure_gap > sharpness_gap:
        return (
            "exposure",
            f"最低曝光偏离 {minimum_exposure:.4f} 超过阈值 "
            f"{exposure_threshold:.4f}，主要受曝光偏离限制",
        )
    return "both", "清晰度不足与曝光偏离同时存在且程度接近"


def _recommendation(
    region: Mapping[str, Any],
    band_rows: Mapping[str, Mapping[str, Any]],
    exposures: Mapping[str, Mapping[str, Any]],
    discernible: bool,
    best_band: str,
    primary_factor: str,
    config: Mapping[str, Any],
) -> dict[str, Any]:
    acceptable = _acceptable_bands(band_rows, config)
    threshold = float(config["exposure_suitability_threshold"])
    if discernible:
        return {
            "reshoot_required": False,
            "recommended_band": best_band,
            "recommended_ev": float(exposures[best_band]["ev"]),
            "adjustment_direction": "none",
            "recommendation": (
                f"{BAND_LABELS[best_band]}档已可辨；本轮阈值 {threshold:.4f}，"
                "无需重拍，超限档仅作为采集风险记录。"
            ),
            "acceptable_bands": acceptable,
            "recommendation_basis": "已存在同时满足清晰度与曝光适宜性的曝光档",
        }

    max_sharpness = max(row["sharpness_score"] for row in band_rows.values())
    sharp_bands = [
        band
        for band in BAND_ORDER
        if abs(band_rows[band]["sharpness_score"] - max_sharpness) <= 1e-12
    ]
    exp_bands = [
        band
        for band in BAND_ORDER
        if band_rows[band]["exposure_deviation"]
        == min(row["exposure_deviation"] for row in band_rows.values())
    ]
    if primary_factor in {"sharpness", "both"}:
        sharp_preferred = [
            band for band in acceptable if band in sharp_bands
        ] or sharp_bands
        candidate = max(
            sharp_bands,
            key=lambda band: (
                band_rows[band]["exposure_suitability_score"],
                -BAND_INDEX[band],
            ),
        )
        if sharp_preferred:
            candidate = max(
                sharp_preferred,
                key=lambda band: (
                    band_rows[band]["sharpness_score"],
                    band_rows[band]["exposure_suitability_score"],
                    -BAND_INDEX[band],
                ),
            )
    else:
        candidate = max(
            exp_bands,
            key=lambda band: (
                band_rows[band]["sharpness_score"],
                -BAND_INDEX[band],
            ),
        )
        if acceptable:
            candidate = max(
                acceptable,
                key=lambda band: (
                    band_rows[band]["sharpness_score"],
                    -BAND_INDEX[band],
                ),
            )

    direction = _direction_for_band(band_rows[candidate], config)
    flags = region.get("marker_flags", {})
    if bool(flags.get("all_dark", False)):
        recommended_band = "normal"
        adjustment = "increase_exposure_improve_focus"
        text = (
            "全暗标记区在所有档位均无可用亮度层次；建议改用正常曝光档重拍，"
            "增加柔和侧向补光并先确认标记区是否存在可恢复的纸面纹理。"
        )
    elif bool(flags.get("local_highlight", False)) and any(
        row["high_clip_fraction"] >= 0.08 for row in band_rows.values()
    ):
        recommended_band = "under"
        adjustment = "decrease_exposure"
        text = (
            "局部高光标记在正常/过曝档发生高光截断；建议降低到欠曝档重拍，"
            "压低高光并缩短曝光时间，保留印泥边缘。"
        )
    elif direction == "underexposed":
        recommended_band = _next_band(candidate, 1)
        adjustment = (
            "increase_exposure_improve_focus"
            if primary_factor in {"sharpness", "both"}
            else "increase_exposure"
        )
        text = (
            f"{BAND_LABELS[candidate]}档亮度中值 {band_rows[candidate]['histogram_median']:.4f} "
            f"低于目标中值；建议提升至{BAND_LABELS[recommended_band]}档，"
            "增加柔和侧向补光，并改善对焦以恢复笔画凹槽。"
        )
    elif direction == "overexposed":
        recommended_band = _next_band(candidate, -1)
        adjustment = (
            "decrease_exposure_improve_focus"
            if primary_factor in {"sharpness", "both"}
            else "decrease_exposure"
        )
        text = (
            f"{BAND_LABELS[candidate]}档亮度中值 {band_rows[candidate]['histogram_median']:.4f} "
            f"高于目标中值或出现高光截断；建议退回{BAND_LABELS[recommended_band]}档，"
            "降低曝光并压低高光后重拍。"
        )
    else:
        recommended_band = candidate
        adjustment = (
            "improve_focus"
            if primary_factor == "sharpness"
            else "decrease_exposure_improve_focus"
        )
        text = (
            f"{BAND_LABELS[candidate]}档曝光方向接近中值，但局部拉普拉斯能量不足；"
            "建议维持该曝光档，改善对焦与低角度侧光，必要时分块补拍。"
        )
    if primary_factor == "exposure" and direction == "centered":
        text += " 若亮度中值正常而边缘仍消失，应按实体磨损处理并转人工复核。"
    text += (
        f" 当前曝光适宜性阈值为 {threshold:.4f}，"
        f"可接受档为：{','.join(BAND_LABELS[b] for b in acceptable) or '无'}。"
    )
    return {
        "reshoot_required": True,
        "recommended_band": recommended_band,
        "recommended_ev": float(exposures[recommended_band]["ev"]),
        "adjustment_direction": adjustment,
        "recommendation": text,
        "acceptable_bands": acceptable,
        "recommendation_basis": (
            f"最佳清晰度档={BAND_LABELS[max(sharp_bands, key=BAND_INDEX.__getitem__)]}，"
            f"最小曝光偏离档={BAND_LABELS[min(exp_bands, key=BAND_INDEX.__getitem__)]}，"
            f"当前阈值={threshold:.4f}，可接受档={','.join(BAND_LABELS[b] for b in acceptable) or '无'}"
        ),
    }


def conclude_region(
    region: Mapping[str, Any],
    band_rows: Mapping[str, Mapping[str, Any]],
    manifest: Mapping[str, Any],
    config: Mapping[str, Any],
) -> dict[str, Any]:
    exposures = _exposure_by_band(manifest)
    viable = _viable_bands(band_rows, config)
    acceptable = _acceptable_bands(band_rows, config)
    discernible = bool(viable)
    best_band = max(
        viable,
        key=lambda band: (
            _band_quality(band_rows[band], config),
            -BAND_INDEX[band],
        ),
    ) if viable else max(
        BAND_ORDER,
        key=lambda band: (
            band_rows[band]["exposure_suitability_score"],
            band_rows[band]["sharpness_score"],
            -BAND_INDEX[band],
        ),
    )
    primary_factor, primary_reason = _primary_factor(
        region, band_rows, discernible, config
    )
    recommendation = _recommendation(
        region,
        band_rows,
        exposures,
        discernible,
        best_band,
        primary_factor,
        config,
    )
    if discernible:
        factor_text = "无；最佳曝光档已满足判定条件"
    else:
        factor_text = FACTOR_LABELS[primary_factor]
    return {
        "region_id": region["id"],
        "label": region["label"],
        "kind": region["kind"],
        "discernible": discernible,
        "discernible_label": "可辨" if discernible else "不可辨",
        "best_band": best_band,
        "best_ev": float(exposures[best_band]["ev"]),
        "viable_bands": viable,
        "acceptable_bands": acceptable,
        "over_bands": [
            band for band in BAND_ORDER if band_rows[band]["over_limit"]
        ],
        "primary_factor": primary_factor,
        "primary_factor_label": factor_text,
        "primary_reason": primary_reason,
        "recommendation": recommendation,
        "validation_only": {
            "clarity_truth": float(region["clarity_truth"]),
            "truth_threshold": float(manifest["truth_policy"]["decision_threshold_truth"]),
            "truth_discernible": float(region["clarity_truth"])
            >= float(manifest["truth_policy"]["decision_threshold_truth"]),
            "construction_expectation": region.get("validation_expectation", {}),
        },
    }


def _region_band_arrays_path(state_dir: Path, region_id: str, band: str) -> Path:
    return state_dir / "regions" / region_id / band


def _persist_region_arrays(
    output_dir: Path,
    state_dir: Path,
    region_id: str,
    band: str,
    arrays: Mapping[str, np.ndarray],
) -> tuple[dict[str, str], dict[str, str]]:
    files: dict[str, str] = {}
    hashes: dict[str, str] = {}
    directory = _region_band_arrays_path(state_dir, region_id, band)
    for name in OUTPUT_METRIC_NAMES:
        path = directory / f"{name}.npy"
        save_array(path, arrays[name])
        files[name] = relative_to(path, output_dir)
        hashes[name] = array_sha256(arrays[name])
    return files, hashes


def _compute_region(
    region: Mapping[str, Any],
    bundle: Mapping[str, Any],
    metric_maps: Mapping[str, Mapping[str, np.ndarray]],
    config: Mapping[str, Any],
    output_dir: Path,
    state_dir: Path,
) -> dict[str, Any]:
    bbox = region["bbox"]
    mask = crop_region(bundle["masks"][region["id"]], bbox)
    band_results: dict[str, Any] = {}
    band_rows: dict[str, dict[str, Any]] = {}
    for band in BAND_ORDER:
        luminance = crop_region(bundle["images"][band], bbox)
        cropped_maps = {
            name: crop_region(metric_maps[band][name], bbox)
            for name in METRIC_ARRAY_NAMES
        }
        row, arrays = analyze_region_band(cropped_maps, luminance, mask, config)
        files, hashes = _persist_region_arrays(
            output_dir, state_dir, region["id"], band, arrays
        )
        row["arrays"] = files
        row["array_sha256"] = hashes
        row["band"] = band
        row["band_label"] = BAND_LABELS[band]
        band_results[band] = row
        band_rows[band] = row
    conclusion = conclude_region(region, band_rows, bundle["manifest"], config)
    return {
        "region_id": region["id"],
        "label": region["label"],
        "kind": region["kind"],
        "bbox": list(bbox),
        "mask_file": region["mask_file"],
        "clarity_truth": float(region["clarity_truth"]),
        "marker_flags": dict(region.get("marker_flags", {})),
        "validation_expectation": dict(region.get("validation_expectation", {})),
        "bands": band_results,
        "conclusion": conclusion,
    }


def compute_full_region_results(
    bundle: Mapping[str, Any],
    config: Mapping[str, Any],
) -> dict[str, Any]:
    """Recompute every region without persisting, for incremental verification."""
    metric_maps = compute_metric_maps_for_bundle(bundle, config)
    results: dict[str, Any] = {}
    for region in bundle["manifest"]["regions"]:
        bbox = region["bbox"]
        mask = crop_region(bundle["masks"][region["id"]], bbox)
        band_rows: dict[str, dict[str, Any]] = {}
        array_hashes: dict[str, dict[str, str]] = {}
        for band in BAND_ORDER:
            luminance = crop_region(bundle["images"][band], bbox)
            cropped_maps = {
                name: crop_region(metric_maps[band][name], bbox)
                for name in METRIC_ARRAY_NAMES
            }
            row, arrays = analyze_region_band(
                cropped_maps, luminance, mask, config
            )
            row["band"] = band
            row["band_label"] = BAND_LABELS[band]
            band_rows[band] = row
            array_hashes[band] = {
                name: array_sha256(arrays[name])
                for name in OUTPUT_METRIC_NAMES
            }
        results[region["id"]] = {
            "bands": band_rows,
            "array_sha256": array_hashes,
            "conclusion": conclude_region(
                region, band_rows, bundle["manifest"], config
            ),
        }
    return results


def _check_resume_compatibility(
    state: Mapping[str, Any],
    bundle: Mapping[str, Any],
    config: Mapping[str, Any],
) -> None:
    if state.get("schema_version") != STATE_SCHEMA:
        raise ValueError("snapshot schema is incompatible")
    if state["session"]["manifest_sha256"] != bundle["manifest_sha256"]:
        raise ValueError("snapshot belongs to a different session manifest")
    if state["config_fingerprint"] != config_fingerprint(config):
        raise ValueError(
            "threshold configuration changed since the snapshot; "
            "start a new evaluation or use the incremental command"
        )
    for band in BAND_ORDER:
        saved = state["session"]["image_sources"][band]
        current = bundle["image_sources"][band]
        if saved["sha256"] != current["sha256"]:
            raise ValueError(f"{band} image changed since the snapshot")


def _initial_state(
    bundle: Mapping[str, Any],
    config: Mapping[str, Any],
) -> dict[str, Any]:
    region_order = [region["id"] for region in bundle["manifest"]["regions"]]
    return {
        "schema_version": STATE_SCHEMA,
        "status": "running",
        "session": {
            "seed": int(bundle["manifest"]["seed"]),
            "manifest_sha256": bundle["manifest_sha256"],
            "image_size": dict(bundle["manifest"]["image_size"]),
            "image_sources": {
                band: dict(bundle["image_sources"][band])
                for band in BAND_ORDER
            },
        },
        "config": dict(config),
        "config_fingerprint": config_fingerprint(config),
        "region_order": region_order,
        "completed_regions": [],
        "pending_regions": list(region_order),
        "regions": {},
        "progress": {"completed": 0, "total": len(region_order)},
    }


def _update_state_progress(state: dict[str, Any]) -> None:
    state["completed_regions"] = [
        region_id
        for region_id in state["region_order"]
        if region_id in state["regions"]
    ]
    state["pending_regions"] = [
        region_id
        for region_id in state["region_order"]
        if region_id not in state["regions"]
    ]
    state["progress"] = {
        "completed": len(state["completed_regions"]),
        "total": len(state["region_order"]),
    }


def run_evaluation(
    session_dir: Path,
    config: Mapping[str, Any],
    output_dir: Path,
    *,
    interrupt_after_regions: int | None = None,
    resume: bool = False,
    frame_overrides: Mapping[str, np.ndarray] | None = None,
    preserve_output: bool = False,
) -> dict[str, Any]:
    from .reporting import write_evaluation_outputs

    bundle = load_session_bundle(session_dir, frame_overrides=frame_overrides)
    state_dir = output_dir / "state"
    snapshot_path = state_dir / "snapshot.json"
    if resume:
        if not snapshot_path.exists():
            raise FileNotFoundError(
                f"no snapshot to resume: {snapshot_path}; run evaluate first"
            )
        state = read_json(snapshot_path)
        _check_resume_compatibility(state, bundle, config)
        if state.get("status") == "complete":
            write_evaluation_outputs(
                output_dir, bundle, state, config, preserve_state=preserve_output
            )
            return state
    else:
        if not preserve_output:
            reset_output_directory(output_dir)
        else:
            output_dir.mkdir(parents=True, exist_ok=True)
        state = _initial_state(bundle, config)
        atomic_write_json(snapshot_path, state)

    metric_maps = compute_metric_maps_for_bundle(bundle, config)
    regions_by_id = {
        region["id"]: region for region in bundle["manifest"]["regions"]
    }
    if (
        interrupt_after_regions is not None
        and interrupt_after_regions <= 0
    ):
        state["status"] = "interrupted"
        _update_state_progress(state)
        atomic_write_json(snapshot_path, state)
        write_evaluation_outputs(
            output_dir,
            bundle,
            state,
            config,
            preserve_state=True,
            partial=True,
        )
        return state
    processed_now = 0
    for region_id in state["region_order"]:
        if region_id in state["regions"]:
            continue
        region_result = _compute_region(
            regions_by_id[region_id],
            bundle,
            metric_maps,
            config,
            output_dir,
            state_dir,
        )
        state["regions"][region_id] = region_result
        processed_now += 1
        _update_state_progress(state)
        state["status"] = "running"
        atomic_write_json(snapshot_path, state)
        if (
            interrupt_after_regions is not None
            and processed_now >= max(0, interrupt_after_regions)
        ):
            state["status"] = "interrupted"
            _update_state_progress(state)
            atomic_write_json(snapshot_path, state)
            write_evaluation_outputs(
                output_dir,
                bundle,
                state,
                config,
                preserve_state=True,
                partial=True,
            )
            return state

    _update_state_progress(state)
    state["status"] = "complete"
    atomic_write_json(snapshot_path, state)
    write_evaluation_outputs(
        output_dir, bundle, state, config, preserve_state=preserve_output
    )
    return state
