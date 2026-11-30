"""End-to-end batch orchestration, persistence and incremental reruns."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image, ImageDraw

from .config import ALGORITHM_VERSION, effective_sample_config
from .contours import ContourResult, measure_contour_deviations
from .deconvolution import (
    DeconvolutionEstimate,
    estimate_deconvolution_parameters,
    evaluate_reference_restoration,
    execute_deconvolution,
)
from .denoise import DenoiseResult, edge_preserving_denoise
from .errors import BusinessError, E_INPUT_INVALID
from .fusion import fuse_layout
from .geometry import (
    GeometryResult,
    correct_geometry,
    marker_brightness_stability,
    warp_to_canonical,
)
from .io_utils import (
    atomic_directory,
    directory_hashes,
    read_json,
    read_png_gray,
    sha256_file,
    stable_hash,
    write_json,
    write_png_rgb,
    write_png_u16,
)
from .vignetting import VignettingResult, apply_flat_field

PER_SAMPLE_IMAGE_FILES = (
    "flat_field_corrected.png",
    "denoised_raw.png",
    "restored_raw.png",
    "corrected.png",
    "display.png",
    "quality_overlay.png",
)


def _load_manifest(data_dir: Path) -> dict[str, Any]:
    path = data_dir / "manifest.json"
    if not path.exists():
        raise BusinessError(
            E_INPUT_INVALID,
            "Dataset manifest is missing. Run the generator first.",
            {"path": str(path)},
        )
    manifest = read_json(path)
    if not isinstance(manifest, dict) or not manifest.get("samples"):
        raise BusinessError(E_INPUT_INVALID, "Dataset manifest is invalid.")
    return manifest


def _load_layout(data_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    path = data_dir / manifest["layout"]
    if not path.exists():
        raise BusinessError(
            E_INPUT_INVALID, "Layout file is missing.", {"path": str(path)}
        )
    return read_json(path)


def _sample_input_hashes(
    data_dir: Path, sample: dict[str, Any], layout_path: Path
) -> dict[str, str]:
    result = {"layout": sha256_file(layout_path)}
    for key in ("raw", "reference", "truth", "truth_arrays"):
        if key in sample:
            result[key] = sha256_file(data_dir / sample[key])
    return result


def sample_fingerprint(
    data_dir: Path,
    manifest: dict[str, Any],
    sample: dict[str, Any],
    layout_path: Path,
    effective_config: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    inputs = _sample_input_hashes(data_dir, sample, layout_path)
    payload = {
        "algorithm_version": ALGORITHM_VERSION,
        "generator_version": manifest.get("generator_version"),
        "dataset_seed": manifest.get("seed"),
        "sample_id": sample["id"],
        "input_hashes": inputs,
        "effective_config": effective_config,
    }
    return stable_hash(payload), payload


def _check(
    check_id: str,
    category: str,
    value: Any,
    operator: str,
    threshold: Any,
    passed: bool,
    detail: str | None = None,
) -> dict[str, Any]:
    entry = {
        "id": check_id,
        "category": category,
        "value": value,
        "operator": operator,
        "threshold": threshold,
        "pass": bool(passed),
    }
    if detail:
        entry["detail"] = detail
    return entry


def _quality_checks(
    config: dict[str, Any],
    vignetting: VignettingResult,
    denoise: DenoiseResult,
    deconv_estimate: DeconvolutionEstimate,
    sigma_truth_error: float,
    restoration: dict[str, Any],
    geometry: GeometryResult,
    stability: dict[str, Any],
    before_contours: ContourResult,
    after_contours: ContourResult,
    fusion_metrics: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    vc = config["vignetting"]
    dc = config["denoise"]
    dec = config["deconvolution"]
    gc = config["geometry"]
    checks: list[dict[str, Any]] = []

    checks.append(
        _check(
            "vignetting_background_nu_reduction",
            "vignetting",
            vignetting.metrics["background_nonuniformity_reduction"],
            ">=",
            vc["minimum_background_reduction"],
            vignetting.metrics["background_nonuniformity_reduction"]
            >= vc["minimum_background_reduction"],
        )
    )
    checks.append(
        _check(
            "vignetting_ball_nu_reduction",
            "vignetting",
            vignetting.metrics["ball_nonuniformity_reduction"],
            ">=",
            vc["minimum_ball_reduction"],
            vignetting.metrics["ball_nonuniformity_reduction"]
            >= vc["minimum_ball_reduction"],
        )
    )
    checks.append(
        _check(
            "vignetting_gain_truth_mae",
            "vignetting",
            vignetting.metrics["gain_truth_mae_normalized"],
            "<=",
            vc["maximum_gain_truth_mae"],
            vignetting.metrics["gain_truth_mae_normalized"]
            <= vc["maximum_gain_truth_mae"],
        )
    )
    checks.append(
        _check(
            "vignetting_gain_truth_correlation",
            "vignetting",
            vignetting.metrics["gain_truth_correlation"],
            ">=",
            vc["minimum_gain_truth_correlation"],
            vignetting.metrics["gain_truth_correlation"]
            >= vc["minimum_gain_truth_correlation"],
        )
    )
    checks.append(
        _check(
            "vignetting_gain_cap",
            "vignetting",
            vignetting.model["gain_max"],
            "<=",
            vignetting.model["gain_cap"],
            vignetting.metrics["gain_cap_respected"],
        )
    )
    checks.append(
        _check(
            "vignetting_background_nu_vs_truth",
            "vignetting",
            vignetting.metrics["background_nu_delta_vs_truth_corrected"],
            "<=",
            vc["maximum_background_nu_delta_vs_truth"],
            vignetting.metrics["background_nu_delta_vs_truth_corrected"]
            <= vc["maximum_background_nu_delta_vs_truth"],
        )
    )
    checks.append(
        _check(
            "vignetting_ball_nu_vs_truth",
            "vignetting",
            vignetting.metrics["ball_nu_delta_vs_truth_corrected"],
            "<=",
            vc["maximum_ball_nu_delta_vs_truth"],
            vignetting.metrics["ball_nu_delta_vs_truth_corrected"]
            <= vc["maximum_ball_nu_delta_vs_truth"],
        )
    )

    checks.append(
        _check(
            "denoise_flat_residual_noise",
            "denoise",
            denoise.metrics["flat_residual_noise_after"],
            "<=",
            dc["max_flat_residual_noise"],
            denoise.metrics["noise_check_pass"],
        )
    )
    checks.append(
        _check(
            "denoise_contour_gradient_keep",
            "denoise",
            denoise.metrics["contour_band_gradient_keep_ratio"],
            ">=",
            dc["min_gradient_keep_ratio"],
            denoise.metrics["edge_check_pass"],
        )
    )

    checks.append(
        _check(
            "deconvolution_edge_consistency",
            "deconvolution",
            deconv_estimate.diagnostics["sigma_consistency_difference"],
            "<=",
            dec["edge_consistency_tolerance"],
            deconv_estimate.diagnostics["edge_conflict_check_pass"],
        )
    )
    checks.append(
        _check(
            "deconvolution_sharpness_gain",
            "deconvolution",
            restoration["sharpness_gain_ratio"],
            ">=",
            dec["sharpness_gain_floor"],
            restoration["sharpness_pass"]
            and restoration["sharpness_gain_ratio"] >= dec["sharpness_gain_floor"],
        )
    )
    checks.append(
        _check(
            "deconvolution_reference_sharpness",
            "deconvolution",
            restoration["sharpness_to_reference_ratio"],
            "in",
            [dec["sharpness_reference_floor"], dec["sharpness_reference_ceiling"]],
            dec["sharpness_reference_floor"]
            <= restoration["sharpness_to_reference_ratio"]
            <= dec["sharpness_reference_ceiling"],
        )
    )
    checks.append(
        _check(
            "deconvolution_ghost_halo",
            "deconvolution",
            restoration["ghost_halo_ratio"],
            "<=",
            dec["ghost_ratio_limit"],
            restoration["ghost_pass"],
        )
    )
    checks.append(
        _check(
            "deconvolution_halo_error_after",
            "deconvolution",
            restoration["halo_error_after"],
            "<=",
            dec["maximum_halo_error_after"],
            restoration["halo_error_after"] <= dec["maximum_halo_error_after"],
        )
    )

    before_categories = before_contours.summary["categories"]
    after_categories = after_contours.summary["categories"]
    before_p95_values = [
        item["distribution"]["p95_px"]
        for item in before_categories.values()
        if item["distribution"]["p95_px"] is not None
    ]
    after_p95_values = [
        item["distribution"]["p95_px"]
        for item in after_categories.values()
        if item["distribution"]["p95_px"] is not None
    ]
    before_p95 = max(before_p95_values) if before_p95_values else None
    after_p95 = max(after_p95_values) if after_p95_values else None
    increase = (
        float(after_p95 - before_p95)
        if before_p95 is not None and after_p95 is not None
        else None
    )
    checks.append(
        _check(
            "deconvolution_structural_deformation",
            "deconvolution",
            increase,
            "<=",
            dec["max_structural_p95_increase_px"],
            increase is not None
            and increase <= dec["max_structural_p95_increase_px"],
        )
    )
    checks.append(
        _check(
            "deconvolution_sigma_truth_error",
            "deconvolution",
            sigma_truth_error,
            "<=",
            dec["maximum_sigma_truth_error_px"],
            sigma_truth_error <= dec["maximum_sigma_truth_error_px"],
        )
    )

    checks.append(
        _check(
            "geometry_marker_residual_rms",
            "geometry",
            geometry.metrics["marker_residual_rms_px"],
            "<=",
            gc["marker_residual_limit_px"],
            geometry.metrics["pass"],
        )
    )
    checks.append(
        _check(
            "geometry_marker_brightness_stability",
            "geometry",
            stability["max_centroid_shift_px"],
            "<=",
            gc["marker_centroid_shift_limit_px"],
            stability["pass"],
        )
    )

    checks.append(
        _check(
            "contours_outlier_count",
            "contours",
            after_contours.summary["outlier_structure_count"],
            "==",
            0,
            after_contours.summary["deviation_pass"],
        )
    )
    checks.append(
        _check(
            "contours_measurement_coverage",
            "contours",
            after_contours.summary["mean_measurement_coverage"],
            ">=",
            after_contours.summary["minimum_measurement_coverage"],
            after_contours.summary["coverage_pass"],
        )
    )
    checks.append(
        _check(
            "fusion_marker_registration",
            "fusion",
            fusion_metrics["marker_registration_rms_px"],
            "<=",
            gc["marker_residual_limit_px"],
            fusion_metrics["pass"],
        )
    )
    metrics = {
        "contour_p95_before_max_px": before_p95,
        "contour_p95_after_max_px": after_p95,
        "contour_p95_increase_px": increase,
    }
    return checks, metrics


def _render_quality_overlay(
    image: np.ndarray,
    truth_contours: list[dict[str, Any]],
    outliers: list[dict[str, Any]],
) -> np.ndarray:
    from .fusion import display_contrast

    gray = display_contrast(image)
    rgb = np.repeat(gray[..., None], 3, axis=2)
    canvas = Image.fromarray(
        np.clip(np.rint(rgb * 255.0), 0, 255).astype(np.uint8), mode="RGB"
    )
    draw = ImageDraw.Draw(canvas)
    outlier_ids = {entry["id"] for entry in outliers}
    for contour in truth_contours:
        points = [tuple(map(float, point)) for point in contour["points"]]
        color = (255, 70, 70) if contour["id"] in outlier_ids else (60, 220, 130)
        width = 2 if contour["id"] in outlier_ids else 1
        if len(points) >= 2:
            draw.line(points + [points[0]], fill=color, width=width)
    return np.asarray(canvas, dtype=np.uint8)


def _build_sample_outputs(
    data_dir: Path,
    output_dir: Path,
    sample: dict[str, Any],
    layout: dict[str, Any],
    config: dict[str, Any],
    fingerprint: str,
    fingerprint_payload: dict[str, Any],
) -> dict[str, Any]:
    sample_id = sample["id"]
    raw = read_png_gray(data_dir / sample["raw"])
    reference = read_png_gray(data_dir / sample["reference"])
    truth = read_json(data_dir / sample["truth"])
    truth_file = np.load(data_dir / sample["truth_arrays"])
    truth_arrays = {
        name: np.asarray(truth_file[name]) for name in truth_file.files
    }
    truth_file.close()

    vignetting = apply_flat_field(
        raw, truth_arrays, config["vignetting"], reference=reference
    )
    stability = marker_brightness_stability(
        raw,
        vignetting.corrected,
        {
            marker["id"]: (marker["x"], marker["y"])
            for marker in layout["calibration_markers"]
        },
        config["geometry"],
    )
    denoise = edge_preserving_denoise(
        vignetting.corrected, truth_arrays, config["denoise"]
    )
    deconv_estimate = estimate_deconvolution_parameters(
        denoise.image, config["deconvolution"]
    )
    truth_sigma = float(truth["degradation"]["defocus_sigma"])
    sigma_truth_error = abs(
        float(deconv_estimate.parameters["sigma"]) - truth_sigma
    )
    restored_raw = execute_deconvolution(
        denoise.image, deconv_estimate.parameters
    )
    layout_markers = {
        marker["id"]: (marker["x"], marker["y"])
        for marker in layout["calibration_markers"]
    }
    geometry = correct_geometry(
        vignetting.corrected,
        stability["flat_field_centroids"],
        layout_markers,
        config["geometry"],
    )
    denoised_canonical = warp_to_canonical(
        denoise.image,
        geometry.homography,
        geometry.radial_coefficient,
        geometry.distortion_center,
        raw.shape,
    )
    restored_canonical = warp_to_canonical(
        restored_raw,
        geometry.homography,
        geometry.radial_coefficient,
        geometry.distortion_center,
        raw.shape,
    )
    restoration = evaluate_reference_restoration(
        denoised_canonical,
        restored_canonical,
        reference,
        truth_arrays["contour_band"].astype(bool),
        config["deconvolution"],
    )
    before_contours = measure_contour_deviations(
        denoised_canonical, truth["contours"], config["contours"]
    )
    after_contours = measure_contour_deviations(
        restored_canonical, truth["contours"], config["contours"]
    )
    fused, fusion_metrics = fuse_layout(
        restored_canonical,
        layout,
        geometry.metrics,
        config["fusion"]["display_stretch"],
        config["fusion"].get("display_crop_px", 0),
    )
    checks, quality_metrics = _quality_checks(
        config,
        vignetting,
        denoise,
        deconv_estimate,
        sigma_truth_error,
        restoration,
        geometry,
        stability,
        before_contours,
        after_contours,
        fusion_metrics,
    )
    overall_pass = bool(all(check["pass"] for check in checks))
    status = "pass" if overall_pass else "quality_fail"
    review_ready = bool(overall_pass and config["quality"]["require_all_checks"])
    parameters = {
        "schema_version": 1,
        "sample_id": sample_id,
        "algorithm_version": ALGORITHM_VERSION,
        "input_fingerprint": fingerprint,
        "fingerprint_payload": fingerprint_payload,
        "vignetting": vignetting.model,
        "denoise": denoise.parameters,
        "deconvolution": {
            "estimation": deconv_estimate.diagnostics,
            "execution": deconv_estimate.parameters,
            "estimation_execution_separated": True,
            "reproducible": True,
        },
        "geometry": geometry.parameters,
        "fusion": {
            "layer_order": fusion_metrics["layer_order"],
            "operations": fusion_metrics["operations"],
        },
        "quality_thresholds": {
            "vignetting": config["vignetting"],
            "denoise": config["denoise"],
            "deconvolution": config["deconvolution"],
            "geometry": config["geometry"],
            "contours": config["contours"],
        },
        "effective_config_digest": stable_hash(config),
    }
    verification = {
        "schema_version": 1,
        "sample_id": sample_id,
        "status": status,
        "review_ready": review_ready,
        "checks": checks,
        "failed_checks": [check["id"] for check in checks if not check["pass"]],
        "vignetting": vignetting.metrics,
        "denoise": denoise.metrics,
        "deconvolution": {
            "estimation": deconv_estimate.diagnostics,
            "execution": deconv_estimate.parameters,
            "estimation_execution_separated": True,
            "reference_comparison": restoration,
            "estimator_vs_truth": {
                "estimated_sigma_px": deconv_estimate.parameters["sigma"],
                "truth_defocus_sigma_px": truth_sigma,
                "absolute_error_px": sigma_truth_error,
            },
        },
        "geometry": geometry.metrics,
        "marker_brightness_stability": stability,
        "contours": after_contours.summary,
        "contours_before_restoration": before_contours.summary,
        "contour_quality_metrics": quality_metrics,
        "fusion": fusion_metrics,
    }
    outlier_payload = {
        "sample_id": sample_id,
        "generated_from": "restored geometric image versus contour truth",
        "categories": after_contours.summary["categories"],
        "outliers": after_contours.outliers,
        "outlier_structure_count": len(after_contours.outliers),
    }

    write_png_u16(output_dir / "flat_field_corrected.png", vignetting.corrected)
    write_png_u16(output_dir / "denoised_raw.png", denoise.image)
    write_png_u16(output_dir / "restored_raw.png", restored_raw)
    write_png_u16(output_dir / "corrected.png", restored_canonical)
    write_png_rgb(output_dir / "display.png", fused)
    write_png_rgb(
        output_dir / "quality_overlay.png",
        _render_quality_overlay(
            restored_canonical, truth["contours"], after_contours.outliers
        ),
    )
    write_json(output_dir / "params.json", parameters)
    write_json(output_dir / "verification.json", verification)
    write_json(output_dir / "contour_outliers.json", outlier_payload)
    image_hashes = {
        name: sha256_file(output_dir / name)
        for name in PER_SAMPLE_IMAGE_FILES
        if (output_dir / name).exists()
    }
    run_record = {
        "schema_version": 1,
        "sample_id": sample_id,
        "status": status,
        "review_ready": review_ready,
        "fingerprint": fingerprint,
        "image_hashes": image_hashes,
        "algorithm_version": ALGORITHM_VERSION,
    }
    write_json(output_dir / "run.json", run_record)
    return {
        "sample_id": sample_id,
        "status": status,
        "review_ready": review_ready,
        "checks": checks,
        "image_hashes": image_hashes,
        "verification": verification,
        "parameters": parameters,
        "contour_outliers": outlier_payload,
        "display_written": True,
    }


def _existing_hashes(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    return directory_hashes(
        [candidate for candidate in path.rglob("*") if candidate.is_file()], path
    )


def _expected_outputs_exist(path: Path) -> bool:
    expected = list(PER_SAMPLE_IMAGE_FILES) + [
        "params.json",
        "verification.json",
        "contour_outliers.json",
        "run.json",
    ]
    return all((path / name).exists() for name in expected)


def _reuse_summary(output_sample: Path) -> dict[str, Any]:
    verification = read_json(output_sample / "verification.json")
    parameters = read_json(output_sample / "params.json")
    outlier_payload = read_json(output_sample / "contour_outliers.json")
    run_record = read_json(output_sample / "run.json")
    return {
        "sample_id": verification["sample_id"],
        "status": verification["status"],
        "review_ready": verification["review_ready"],
        "checks": verification["checks"],
        "image_hashes": run_record["image_hashes"],
        "verification": verification,
        "parameters": parameters,
        "contour_outliers": outlier_payload,
        "display_written": True,
    }


def _write_error_sample(
    output_sample: Path,
    sample_id: str,
    fingerprint: str,
    error: BusinessError,
) -> dict[str, Any]:
    if output_sample.exists():
        shutil.rmtree(output_sample)
    output_sample.mkdir(parents=True, exist_ok=True)
    payload = {
        "sample_id": sample_id,
        "status": "error",
        "fingerprint": fingerprint,
        "display_written": False,
        "error": error.as_dict(),
    }
    write_json(output_sample / "error.json", payload)
    return {
        "sample_id": sample_id,
        "status": "error",
        "review_ready": False,
        "checks": [],
        "image_hashes": {},
        "verification": payload,
        "parameters": None,
        "contour_outliers": None,
        "display_written": False,
        "error": error.as_dict(),
    }


def _write_review_markdown(path: Path, checklist: dict[str, Any]) -> None:
    lines = [
        "# 封装剖面展示图核验清单",
        "",
        "| 样本 | 结论 | 背景不均匀度降幅 | 焊球不均匀度降幅 | 平坦区噪声 | 轮廓梯度保持 | 锐度/参考 | 重影比 | 标记残差(px) | 焊球P95(px) | 弧线P95(px) | 超限结构 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for sample in checklist["samples"]:
        verification = sample.get("verification", {})
        if sample["status"] == "error":
            lines.append(
                f"| {sample['sample_id']} | ERROR | - | - | - | - | - | - | - | - | - | - |"
            )
            continue
        v = verification.get("vignetting", {})
        d = verification.get("denoise", {})
        r = verification.get("deconvolution", {}).get("reference_comparison", {})
        g = verification.get("geometry", {})
        cats = verification.get("contours", {}).get("categories", {})
        ball_p95 = cats.get("solder_ball", {}).get("distribution", {}).get("p95_px")
        wire_p95 = cats.get("bond_wire", {}).get("distribution", {}).get("p95_px")
        lines.append(
            "| {id} | {status} | {bg} | {ball} | {noise} | {keep} | {sharp} | {ghost} | {res} | {bp} | {wp} | {out} |".format(
                id=sample["sample_id"],
                status="PASS" if sample["review_ready"] else "REVIEW",
                bg=_fmt(v.get("background_nonuniformity_reduction")),
                ball=_fmt(v.get("ball_nonuniformity_reduction")),
                noise=_fmt(d.get("flat_residual_noise_after")),
                keep=_fmt(d.get("contour_band_gradient_keep_ratio")),
                sharp=_fmt(r.get("sharpness_to_reference_ratio")),
                ghost=_fmt(r.get("ghost_halo_ratio")),
                res=_fmt(g.get("marker_residual_rms_px")),
                bp=_fmt(ball_p95),
                wp=_fmt(wire_p95),
                out=verification.get("contours", {}).get(
                    "outlier_structure_count", "-"
                ),
            )
        )
    lines.extend(
        [
            "",
            "结论为 PASS 的样本可进入技术评审；REVIEW/ERROR 样本需按 `verification.json` 或 `error.json` 中的失败项处理。",
            "同图未变更参数时复用已有输出；增量报告中 `reused` 样本的图像哈希前后一致。",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def process_dataset(
    data_dir: Path,
    output_dir: Path,
    config: dict[str, Any],
    selected_samples: list[str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    output_dir = Path(output_dir)
    manifest = _load_manifest(data_dir)
    layout = _load_layout(data_dir, manifest)
    layout_path = data_dir / manifest["layout"]
    output_samples = output_dir / "samples"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_samples.mkdir(parents=True, exist_ok=True)

    selected = set(selected_samples or [])
    processed: list[str] = []
    reused: list[str] = []
    summaries: list[dict[str, Any]] = []
    before_hashes: dict[str, dict[str, str]] = {}
    after_hashes: dict[str, dict[str, str]] = {}
    fingerprints: dict[str, str] = {}

    for sample in manifest["samples"]:
        sample_id = sample["id"]
        if selected and sample_id not in selected:
            continue
        effective = effective_sample_config(config, sample_id)
        fingerprint, payload = sample_fingerprint(
            data_dir, manifest, sample, layout_path, effective
        )
        fingerprints[sample_id] = fingerprint
        output_sample = output_samples / sample_id
        before = _existing_hashes(output_sample)
        before_hashes[sample_id] = before
        run_path = output_sample / "run.json"
        can_reuse = False
        if not force and _expected_outputs_exist(output_sample) and run_path.exists():
            existing_run = read_json(run_path)
            can_reuse = existing_run.get("fingerprint") == fingerprint
        if can_reuse:
            reused.append(sample_id)
            summary = _reuse_summary(output_sample)
            summaries.append(summary)
            after_hashes[sample_id] = _existing_hashes(output_sample)
            continue

        try:

            def build(temp_dir: Path) -> None:
                nonlocal summary
                summary = _build_sample_outputs(
                    data_dir,
                    temp_dir,
                    sample,
                    layout,
                    effective,
                    fingerprint,
                    payload,
                )

            summary: dict[str, Any] | None = None
            atomic_directory(output_sample, build)
            if summary is None:
                raise RuntimeError("Sample build produced no summary.")
            processed.append(sample_id)
            summaries.append(summary)
        except BusinessError as error:
            summary = _write_error_sample(
                output_sample, sample_id, fingerprint, error
            )
            processed.append(sample_id)
            summaries.append(summary)
        after_hashes[sample_id] = _existing_hashes(output_sample)

    summaries.sort(key=lambda item: item["sample_id"])
    all_pass = bool(summaries) and all(
        item["status"] == "pass" for item in summaries
    )
    errors = [item for item in summaries if item["status"] == "error"]
    quality_failures = [
        item for item in summaries if item["status"] == "quality_fail"
    ]
    checklist = {
        "schema_version": 1,
        "algorithm_version": ALGORITHM_VERSION,
        "status": (
            "pass"
            if all_pass
            else "error"
            if errors
            else "review_required"
        ),
        "review_ready_count": sum(
            1 for item in summaries if item.get("review_ready")
        ),
        "sample_count": len(summaries),
        "error_count": len(errors),
        "quality_failure_count": len(quality_failures),
        "samples": summaries,
    }
    parameter_records = {
        "schema_version": 1,
        "algorithm_version": ALGORITHM_VERSION,
        "samples": {
            item["sample_id"]: item.get("parameters")
            for item in summaries
            if item.get("parameters") is not None
        },
    }
    byte_changes = {
        sample_id: sorted(
            {
                name
                for name in set(before_hashes.get(sample_id, {}))
                | set(after_hashes.get(sample_id, {}))
                if before_hashes.get(sample_id, {}).get(name)
                != after_hashes.get(sample_id, {}).get(name)
            }
        )
        for sample_id in sorted(after_hashes)
    }
    reused_unchanged = all(
        not byte_changes.get(sample_id) for sample_id in reused
    )
    incremental = {
        "schema_version": 1,
        "mode": "forced" if force else "incremental",
        "processed": processed,
        "reused": reused,
        "before_hashes": before_hashes,
        "after_hashes": after_hashes,
        "byte_changes": byte_changes,
        "reused_samples_byte_identical": reused_unchanged,
        "only_processed_samples_changed": all(
            not byte_changes.get(sample_id)
            for sample_id in reused
        ),
        "fingerprints": fingerprints,
    }
    index = {
        "schema_version": 1,
        "algorithm_version": ALGORITHM_VERSION,
        "samples": [
            {
                "id": item["sample_id"],
                "status": item["status"],
                "review_ready": item.get("review_ready", False),
                "display": (
                    f"samples/{item['sample_id']}/display.png"
                    if item.get("display_written")
                    else None
                ),
                "verification": f"samples/{item['sample_id']}/verification.json",
                "parameters": (
                    f"samples/{item['sample_id']}/params.json"
                    if item.get("parameters") is not None
                    else None
                ),
                "error": (
                    f"samples/{item['sample_id']}/error.json"
                    if item["status"] == "error"
                    else None
                ),
            }
            for item in summaries
        ],
    }
    run_manifest = {
        "schema_version": 1,
        "algorithm_version": ALGORITHM_VERSION,
        "dataset_generator_version": manifest.get("generator_version"),
        "dataset_seed": manifest.get("seed"),
        "sample_fingerprints": fingerprints,
        "per_sample_image_hashes": {
            item["sample_id"]: item.get("image_hashes", {})
            for item in summaries
        },
        "checklist_status": checklist["status"],
    }
    write_json(output_dir / "index.json", index)
    write_json(output_dir / "checklist.json", checklist)
    write_json(output_dir / "parameter_records.json", parameter_records)
    write_json(output_dir / "incremental_report.json", incremental)
    write_json(output_dir / "run_manifest.json", run_manifest)
    _write_review_markdown(output_dir / "review_checklist.md", checklist)
    return {
        "checklist": checklist,
        "incremental": incremental,
        "index": index,
        "run_manifest": run_manifest,
        "exit_code": 0 if all_pass and reused_unchanged else (3 if errors else 2),
    }


def verify_outputs(output_dir: Path) -> dict[str, Any]:
    path = Path(output_dir) / "checklist.json"
    if not path.exists():
        raise BusinessError(
            E_INPUT_INVALID,
            "Checklist is missing; run processing first.",
            {"path": str(path)},
        )
    return read_json(path)

