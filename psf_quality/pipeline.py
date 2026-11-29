from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .deconvolution import compose_from_region_outputs, restore_image
from .diagnostics import (
    kernel_diagnostic_summary,
    kernel_side_by_side,
    residual_diagnostics,
    residual_maps,
)
from .errors import PipelineError
from .estimator import assess_noise, estimate_kernel
from .metrics import evaluate_region
from .project import LoadedProject, load_project, validation_payload
from .util import (
    json_ready,
    save_centered_residual,
    save_gray_image,
    sha256_array,
    sha256_file,
    write_json,
)


def _safe_id(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)


def _relative(path: Path, root: Path) -> str:
    return str(path.relative_to(root))


def _strip_kernel_arrays(comparison: dict[str, Any]) -> dict[str, Any]:
    return {
        key: json_ready(value)
        for key, value in comparison.items()
        if key
        not in {
            "truth_support_mask",
            "aligned_estimated",
            "aligned_truth",
        }
    }


def _saturation_analysis(
    project: LoadedProject, kernel: np.ndarray
) -> dict[str, Any]:
    max_code = (1 << project.bit_depth) - 1
    raw = project.observed["raw"]
    candidate = raw >= max_code
    padded = np.pad(candidate.astype(np.int16), 1, mode="constant")
    neighbor_count = np.zeros_like(candidate, dtype=np.int16)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            neighbor_count += padded[
                1 + dy : 1 + dy + raw.shape[0],
                1 + dx : 1 + dx + raw.shape[1],
            ]
    # Isolated max-code pixels are common after 8-bit noise clipping. Require a
    # 3x3 neighborhood with at least three clipped samples before treating the
    # area as an overexposed saturated region.
    saturated = candidate & (neighbor_count >= 3)
    yy, xx = np.nonzero(saturated)
    clipped_count = int(candidate.sum())
    count = int(xx.size)
    affected_regions: list[str] = []
    if count:
        radius = max(kernel.shape[0], kernel.shape[1]) // 2 + 2
        for region in project.regions:
            x0, y0, x1, y1 = region["bbox"]
            inside = (
                (xx >= x0 - radius)
                & (xx < x1 + radius)
                & (yy >= y0 - radius)
                & (yy < y1 + radius)
            )
            if bool(inside.any()):
                affected_regions.append(region["id"])
        max_samples = 200
        coordinates = [
            [int(xx[index]), int(yy[index])]
            for index in range(min(count, max_samples))
        ]
    else:
        coordinates = []
    return {
        "present": count > 0,
        "saturated_pixel_count": count,
        "isolated_clipped_pixel_count": int(clipped_count - count),
        "all_max_code_pixel_count": clipped_count,
        "threshold_code": int(max_code),
        "coordinates": coordinates,
        "coordinates_truncated": count > len(coordinates),
        "affected_regions": affected_regions,
        "policy": (
            "Regions intersecting saturated pixels or their PSF-sized halo receive "
            "status=indeterminate and no deterministic pass/fail conclusion."
        ),
    }


def _anomaly_flags(project: LoadedProject, validation: dict[str, Any]) -> dict[str, list[str]]:
    flags: dict[str, list[str]] = {region["id"]: [] for region in project.regions}
    for anomaly in validation.get("anomalies", []):
        code = str(anomaly.get("code", ""))
        if not code.startswith("KERNEL") and code not in {"INPUT_HASH_MISMATCH"}:
            continue
        affected = anomaly.get("affected_regions")
        if not affected:
            affected = [region["id"] for region in project.regions]
        for region_id in affected:
            if region_id in flags:
                flags[region_id].append(code)
    return flags


def _current_state_payload(
    project: LoadedProject,
    kernel_result: dict[str, Any],
    output_dir: Path,
    region_outputs: dict[str, np.ndarray],
    region_records: list[dict[str, Any]],
    background: np.ndarray,
    restored: np.ndarray,
    regularization: dict[str, Any],
) -> dict[str, Any]:
    patch_paths: dict[str, str] = {}
    for region in project.regions:
        region_id = region["id"]
        path = output_dir / "region_patches" / f"{_safe_id(region_id)}.npy"
        patch_paths[region_id] = _relative(path, output_dir)
    return {
        "schema_version": "1.0",
        "inputs": {
            "observed_sha256": project.observed["sha256"],
            "reference_sha256": project.reference["sha256"],
            "bit_depth": project.bit_depth,
            "image_shape": project.observed["shape"],
        },
        "versions": {
            "kernel": project.kernel_version,
            "kernel_parameter_type": (
                project.kernel_params.get("type")
                if project.kernel_params is not None
                else None
            ),
            "kernel_estimated_type": kernel_result["kernel_type"],
            "noise": project.noise_version,
            "noise_level": project.noise["level"],
            "annotations": project.annotations_version,
            "regions": {
                region["id"]: region.get("version") for region in project.regions
            },
        },
        "kernel_estimated_sha256": sha256_array(kernel_result["kernel"]),
        "kernel_support_area": kernel_result["support_area"],
        "support_mask_sha256": sha256_array(kernel_result["support_mask"]),
        "regularization": json_ready(regularization),
        "region_records": json_ready(region_records),
        "region_patches": patch_paths,
        "region_bboxes": {
            region["id"]: list(region["bbox"]) for region in project.regions
        },
        "background_path": "background.npy",
        "background_sha256": sha256_array(background),
        "restored_path": "restored.npy",
        "restored_sha256": sha256_array(restored),
    }


def _load_baseline(baseline_run: str | Path) -> dict[str, Any]:
    root = Path(baseline_run)
    state_path = root / "state.json"
    if not state_path.exists():
        raise PipelineError(
            "BASELINE_STATE_MISSING",
            "baseline_run.state",
            f"Baseline run has no state.json: {root}",
        )
    import json

    with open(state_path, "r", encoding="utf-8") as stream:
        state = json.load(stream)
    required = {"inputs", "versions", "region_patches", "background_path"}
    missing = sorted(required - set(state))
    if missing:
        raise PipelineError(
            "BASELINE_STATE_INVALID",
            "baseline_run.state",
            "Baseline state is incomplete",
            {"missing": missing},
        )
    return state


def _load_cached_arrays(
    baseline_root: Path, state: dict[str, Any], project: LoadedProject
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    background_path = baseline_root / state["background_path"]
    if not background_path.exists():
        raise PipelineError(
            "BASELINE_STATE_INVALID",
            "baseline_run.background_path",
            f"Baseline background cache is missing: {background_path}",
        )
    background = np.load(background_path, allow_pickle=False)
    outputs: dict[str, np.ndarray] = {}
    for region in project.regions:
        region_id = region["id"]
        relative = state["region_patches"].get(region_id)
        if relative is None:
            continue
        path = baseline_root / relative
        if path.exists():
            outputs[region_id] = np.load(path, allow_pickle=False)
    return background, outputs


def _determine_affected(
    project: LoadedProject,
    kernel_result: dict[str, Any],
    state: dict[str, Any],
    baseline_root: Path,
) -> dict[str, Any]:
    previous_inputs = state.get("inputs", {})
    previous_versions = state.get("versions", {})
    changed: list[dict[str, Any]] = []
    all_regions = [region["id"] for region in project.regions]
    affected: set[str] = set()
    background_affected = False

    input_checks = {
        "observed_sha256": project.observed["sha256"],
        "reference_sha256": project.reference["sha256"],
        "bit_depth": project.bit_depth,
        "image_shape": project.observed["shape"],
    }
    for key, current in input_checks.items():
        previous = previous_inputs.get(key)
        if previous != current:
            changed.append({"parameter": f"inputs.{key}", "previous": previous, "current": current})
            if key != "reference_sha256":
                background_affected = True
                affected.update(all_regions)

    if previous_versions.get("noise") != project.noise_version or float(
        previous_versions.get("noise_level", -1.0)
    ) != float(project.noise["level"]):
        changed.append(
            {
                "parameter": "noise.version",
                "previous": previous_versions.get("noise"),
                "current": project.noise_version,
            }
        )
        affected.update(all_regions)
        background_affected = True

    if previous_versions.get("annotations") != project.annotations_version:
        changed.append(
            {
                "parameter": "annotations.version",
                "previous": previous_versions.get("annotations"),
                "current": project.annotations_version,
            }
        )
        affected.update(all_regions)

    kernel_version_changed = (
        previous_versions.get("kernel") != project.kernel_version
        or previous_versions.get("kernel_parameter_type")
        != (
            project.kernel_params.get("type")
            if project.kernel_params is not None
            else None
        )
        or previous_versions.get("kernel_estimated_type")
        != kernel_result["kernel_type"]
        or state.get("kernel_estimated_sha256")
        != sha256_array(kernel_result["kernel"])
    )
    if kernel_version_changed:
        changed.append(
            {
                "parameter": "kernel.version",
                "previous": previous_versions.get("kernel"),
                "current": project.kernel_version,
            }
        )
        for region in project.regions:
            if bool(region.get("kernel_sensitive", True)):
                affected.add(region["id"])

    previous_regions = previous_versions.get("regions", {})
    previous_bboxes = state.get("region_bboxes", {})
    for region in project.regions:
        region_id = region["id"]
        if previous_regions.get(region_id) != region.get("version"):
            changed.append(
                {
                    "parameter": f"regions.{region_id}.version",
                    "previous": previous_regions.get(region_id),
                    "current": region.get("version"),
                }
            )
            affected.add(region_id)
        if previous_bboxes.get(region_id) != list(region["bbox"]):
            changed.append(
                {
                    "parameter": f"regions.{region_id}.bbox",
                    "previous": previous_bboxes.get(region_id),
                    "current": list(region["bbox"]),
                }
            )
            affected.add(region_id)
        relative = state.get("region_patches", {}).get(region_id)
        if relative is None or not (baseline_root / relative).exists():
            affected.add(region_id)
    if previous_versions.get("regions") != {
        region["id"]: region.get("version") for region in project.regions
    }:
        # A changed set of regions invalidates the composite even if individual
        # versions happen to match.
        affected.update(all_regions)

    reason_by_region = {
        region_id: (
            "background_or_observation_changed"
            if background_affected
            else "kernel_version_changed"
            if region_id in affected
            else "annotations_or_region_changed"
        )
        for region_id in affected
    }
    return {
        "affected_region_ids": [
            region["id"] for region in project.regions if region["id"] in affected
        ],
        "reused_region_ids": [
            region["id"] for region in project.regions if region["id"] not in affected
        ],
        "background_affected": bool(background_affected),
        "changed_parameters": changed,
        "reason_by_region": reason_by_region,
    }


def _evaluate_regions(
    project: LoadedProject,
    restored: np.ndarray,
    saturation: dict[str, Any],
    anomaly_flags: dict[str, list[str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    regions: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    indeterminate: list[dict[str, Any]] = []
    saturated_regions = set(saturation.get("affected_regions", []))
    for region in project.regions:
        if not bool(region.get("evaluate", True)):
            continue
        reason = (
            "SATURATION_AFFECTED_REGION"
            if region["id"] in saturated_regions
            else None
        )
        result = evaluate_region(
            region,
            project.reference["array"],
            restored,
            project.tolerances,
            indeterminate_reason=reason,
        )
        result["anomaly_flags"] = anomaly_flags.get(region["id"], [])
        regions.append(result)
        if result["status"] == "fail":
            failed.append(
                {
                    "id": result["id"],
                    "name": result["name"],
                    "bbox": result["bbox"],
                    "failures": result["failures"],
                }
            )
        elif result["status"] == "indeterminate":
            indeterminate.append(
                {
                    "id": result["id"],
                    "name": result["name"],
                    "bbox": result["bbox"],
                    "reason": result["indeterminate_reason"],
                }
            )
    return regions, failed, indeterminate


def _summary(regions: list[dict[str, Any]], failed: list[dict[str, Any]], indeterminate: list[dict[str, Any]]) -> dict[str, Any]:
    passed = sum(1 for region in regions if region["status"] == "pass")
    if failed:
        conclusion = "fail"
    elif indeterminate:
        conclusion = "indeterminate"
    else:
        conclusion = "pass"
    return {
        "regions_total": len(regions),
        "regions_passed": passed,
        "regions_failed": len(failed),
        "regions_indeterminate": len(indeterminate),
        "overall_conclusion": conclusion,
        "overall_pass": conclusion == "pass",
        "has_deterministic_conclusion": len(indeterminate) == 0,
    }


def _write_result_files(
    project: LoadedProject,
    output_dir: Path,
    kernel_result: dict[str, Any],
    restored: np.ndarray,
    background: np.ndarray,
    region_outputs: dict[str, np.ndarray],
    region_records: list[dict[str, Any]],
    regularization: dict[str, Any],
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    patch_dir = output_dir / "region_patches"
    if patch_dir.exists():
        shutil.rmtree(patch_dir)
    patch_dir.mkdir(parents=True, exist_ok=True)
    np.save(output_dir / "restored.npy", restored.astype(np.float64))
    np.save(output_dir / "background.npy", background.astype(np.float64))
    for region in project.regions:
        region_id = region["id"]
        np.save(patch_dir / f"{_safe_id(region_id)}.npy", region_outputs[region_id].astype(np.float64))
    save_gray_image(output_dir / "restored.png", restored, project.bit_depth)

    np.save(output_dir / "kernel_estimated.npy", kernel_result["kernel"].astype(np.float64))
    estimate_peak = max(float(kernel_result["kernel"].max()), 1e-12)
    save_gray_image(
        output_dir / "kernel_estimated.png",
        kernel_result["kernel"] / estimate_peak,
        8,
    )
    save_gray_image(
        output_dir / "kernel_support.png",
        kernel_result["support_mask"].astype(np.float64),
        8,
    )
    truth = project.kernel_truth
    comparison = kernel_result["truth_comparison"]
    if truth is not None:
        np.save(output_dir / "kernel_truth.npy", truth.astype(np.float64))
    summary, difference = kernel_diagnostic_summary(
        kernel_result["kernel"], truth, kernel_result["support_mask"], comparison
    )
    np.save(output_dir / "kernel_difference.npy", difference.astype(np.float64))
    side_by_side = kernel_side_by_side(kernel_result["kernel"], truth, comparison)
    save_gray_image(output_dir / "kernel_side_by_side.png", side_by_side / 255.0, 8)
    comparison_payload = {
        "estimated": {
            "type": kernel_result["kernel_type"],
            "size": kernel_result["size"],
            "shape": kernel_result["shape"],
            "angle_deg": kernel_result["angle_deg"],
            "support_area": kernel_result["support_area"],
            "support_bbox": kernel_result["support_bbox"],
        },
        "truth": _strip_kernel_arrays(comparison),
        "diagnostic_files": summary,
    }
    write_json(output_dir / "kernel_comparison.json", json_ready(comparison_payload))

    maps = residual_maps(restored, project.reference["array"])
    np.save(output_dir / "residual.npy", maps["residual"].astype(np.float64))
    save_gray_image(output_dir / "residual_absolute.png", maps["absolute"], 8)
    save_centered_residual(output_dir / "residual_signed.png", maps["residual"], 8)
    diagnostics = residual_diagnostics(
        project.reference["array"],
        project.observed["array"],
        restored,
        [region for region in project.regions if bool(region.get("evaluate", True))],
        noise_level=float(project.noise["level"]),
    )
    diagnostics["kernel"] = summary
    diagnostics["residual_amplitude"] = float(maps["amplitude"])
    write_json(output_dir / "diagnostics.json", json_ready(diagnostics))

    state = _current_state_payload(
        project,
        kernel_result,
        output_dir,
        region_outputs,
        region_records,
        background,
        restored,
        regularization,
    )
    write_json(output_dir / "state.json", json_ready(state))
    return {
        "restored_sha256": sha256_array(restored),
        "restored_png_sha256": sha256_file(output_dir / "restored.png"),
        "residual_sha256": sha256_array(maps["residual"]),
        "kernel_estimated_sha256": sha256_array(kernel_result["kernel"]),
        "diagnostics": diagnostics,
        "state": state,
        "kernel_diagnostic_summary": summary,
    }


def _execute_loaded(
    project: LoadedProject,
    output_dir: Path,
    *,
    baseline_run: str | Path | None,
) -> dict[str, Any]:
    validation = validation_payload(project)
    write_json(output_dir / "validation.json", json_ready(validation))
    noise_assessment = assess_noise(project.noise, project.bit_depth)
    kernel_result = estimate_kernel(
        project.observed["array"],
        project.reference["array"],
        project.fiducials,
        truth=project.kernel_truth,
        truth_params=project.kernel_params,
        tolerances=project.tolerances["kernel"],
        noise=project.noise,
        bit_depth=project.bit_depth,
    )
    if kernel_result["saturated_fiducials"]:
        if "saturated_fiducial" not in kernel_result["untrusted_reasons"]:
            kernel_result["untrusted_reasons"].append("saturated_fiducial")
        kernel_result["trusted"] = False
        kernel_result["angle_stability"]["trust_decision"] = "untrusted"
        kernel_result["angle_stability"]["reason"] = (
            "One or more point-source patches contain saturated pixels"
        )

    saturation = _saturation_analysis(project, kernel_result["kernel"])
    anomaly_flags = _anomaly_flags(project, validation)
    baseline_root = Path(baseline_run) if baseline_run is not None else None
    baseline_state = _load_baseline(baseline_root) if baseline_root is not None else None

    if baseline_root is None or baseline_state is None:
        restoration = restore_image(
            project.observed["array"],
            kernel_result["kernel"],
            project.regions,
            noise=project.noise,
            support_area=kernel_result["support_area"],
        )
        background = restoration["background"]
        region_outputs = restoration["region_outputs"]
        region_records = restoration["region_records"]
        regularization = restoration["regularization"]
        incremental = {
            "enabled": False,
            "affected_region_ids": [region["id"] for region in project.regions],
            "reused_region_ids": [],
            "background_affected": True,
            "changed_parameters": [],
            "reason_by_region": {
                region["id"]: "full_run" for region in project.regions
            },
        }
        solver_record = restoration["solver_record"]
    else:
        assert baseline_state is not None
        incremental = _determine_affected(
            project, kernel_result, baseline_state, baseline_root
        )
        incremental["enabled"] = True
        cached_background, cached_outputs = _load_cached_arrays(
            baseline_root, baseline_state, project
        )
        affected = set(incremental["affected_region_ids"])
        regions_to_compute = [
            region for region in project.regions if region["id"] in affected
        ]
        if incremental["background_affected"]:
            computed = restore_image(
                project.observed["array"],
                kernel_result["kernel"],
                regions_to_compute,
                noise=project.noise,
                support_area=kernel_result["support_area"],
            )
            background = computed["background"]
            computed_outputs = computed["region_outputs"]
            computed_records = computed["region_records"]
            regularization = computed["regularization"]
            computed_solver = computed["solver_record"]
        else:
            background = cached_background
            if regions_to_compute:
                computed = restore_image(
                    project.observed["array"],
                    kernel_result["kernel"],
                    regions_to_compute,
                    noise=project.noise,
                    support_area=kernel_result["support_area"],
                    background_override=background,
                )
                computed_outputs = computed["region_outputs"]
                computed_records = computed["region_records"]
                regularization = computed["regularization"]
                computed_solver = computed["solver_record"]
            else:
                computed_outputs = {}
                computed_records = []
                regularization = baseline_state.get("regularization", {})
                computed_solver = {
                    "method": "cached_region_outputs",
                    "solve_count_total": 0,
                    "iteration_count_total": 0,
                    "termination_criterion": "no_affected_region",
                    "regularization_lambda": regularization.get("lambda"),
                    "region_records": [],
                }
        previous_records = {
            record["region_id"]: record
            for record in baseline_state.get("region_records", [])
        }
        region_outputs = {}
        region_records = []
        for region in project.regions:
            region_id = region["id"]
            if region_id in affected:
                region_outputs[region_id] = computed_outputs[region_id]
                record = next(
                    item for item in computed_records if item["region_id"] == region_id
                )
                record["recomputed"] = True
                region_records.append(record)
            else:
                region_outputs[region_id] = cached_outputs[region_id]
                record = dict(previous_records.get(region_id, {}))
                record.update(
                    {
                        "region_id": region_id,
                        "recomputed": False,
                        "reuse_reason": "parameter_version_unchanged",
                    }
                )
                region_records.append(record)
        solver_record = dict(computed_solver)
        solver_record["region_records"] = region_records
        solver_record["recomputed_region_count"] = len(affected)
        solver_record["reused_region_count"] = len(
            incremental["reused_region_ids"]
        )
        solver_record["background_recomputed"] = bool(
            incremental["background_affected"]
        )

    restored = compose_from_region_outputs(
        project.observed["array"].shape,
        background,
        region_outputs,
        project.regions,
    )
    region_results, failed_regions, indeterminate_regions = _evaluate_regions(
        project, restored, saturation, anomaly_flags
    )
    summary = _summary(region_results, failed_regions, indeterminate_regions)
    files = _write_result_files(
        project,
        output_dir,
        kernel_result,
        restored,
        background,
        region_outputs,
        region_records,
        regularization,
    )

    comparison_report = _strip_kernel_arrays(kernel_result["truth_comparison"])
    report = {
        "schema_version": "1.0",
        "project_id": project.manifest.get(
            "project_id", project.manifest_path.parent.name
        ),
        "status": (
            "degraded"
            if project.anomalies or saturation.get("present", False)
            else "ok"
        ),
        "inputs": {
            "manifest": str(project.manifest_path),
            "reference": {
                "path": str(project.reference["path"]),
                "sha256": project.reference["sha256"],
                "shape": project.reference["shape"],
                "bit_depth": project.bit_depth,
            },
            "observed": {
                "path": str(project.observed["path"]),
                "sha256": project.observed["sha256"],
                "shape": project.observed["shape"],
                "bit_depth": project.bit_depth,
                "min_code": project.observed["min_code"],
                "max_code": project.observed["max_code"],
            },
            "noise": json_ready(project.noise),
            "versions": {
                "kernel": project.kernel_version,
                "noise": project.noise_version,
                "annotations": project.annotations_version,
            },
        },
        "validation": validation,
        "noise_assessment": noise_assessment,
        "kernel": {
            "estimation": {
                "method": kernel_result["method"],
                "type": kernel_result["kernel_type"],
                "size": kernel_result["size"],
                "shape": kernel_result["shape"],
                "angle_deg": kernel_result["angle_deg"],
                "support_area": kernel_result["support_area"],
                "support_bbox": kernel_result["support_bbox"],
                "support_width": kernel_result["support_width"],
                "support_height": kernel_result["support_height"],
                "anisotropy": kernel_result["anisotropy"],
                "sigma_equivalent": kernel_result["sigma_equivalent"],
                "motion_length_equivalent": kernel_result[
                    "motion_length_equivalent"
                ],
                "model_correlations": kernel_result["model_correlations"],
                "patch_count": kernel_result["patch_count"],
                "used_fiducials": kernel_result["used_fiducials"],
                "rejected_fiducials": kernel_result["rejected_fiducials"],
                "saturated_fiducials": kernel_result["saturated_fiducials"],
                "support_threshold": kernel_result["support_threshold"],
                "warning": kernel_result["warning"],
            },
            "truth_comparison": {
                **comparison_report,
                "diagnostic_files": files["kernel_diagnostic_summary"],
            },
            "angle_stability": kernel_result["angle_stability"],
            "trusted": kernel_result["trusted"],
            "untrusted_reasons": kernel_result["untrusted_reasons"],
        },
        "deconvolution": {
            "regularization": json_ready(regularization),
            "regularization_lambda": json_ready(regularization.get("lambda")),
            "solver_record": json_ready(solver_record),
            "solve_count": json_ready(solver_record.get("solve_count_total")),
            "iteration_count": json_ready(solver_record.get("iteration_count_total")),
            "termination_criterion": solver_record.get("termination_criterion"),
            "objective": "min ||Hx-b||_2^2 + lambda ||Lx||_2^2",
            "boundary_mode": "reflect",
            "restored_path": "restored.png",
            "restored_array_path": "restored.npy",
        },
        "incremental": json_ready(incremental),
        "regions": region_results,
        "failed_regions": failed_regions,
        "indeterminate_regions": indeterminate_regions,
        "anomalies": json_ready(project.anomalies),
        "saturation": saturation,
        "diagnostics": {
            "residual": "diagnostics.json",
            "residual_absolute": "residual_absolute.png",
            "residual_signed": "residual_signed.png",
            "kernel_comparison": "kernel_comparison.json",
            "kernel_side_by_side": "kernel_side_by_side.png",
        },
        "summary": summary,
        "files": {
            "report": "report.json",
            "validation": "validation.json",
            "state": "state.json",
            "restored": "restored.png",
            "restored_array": "restored.npy",
            "residual_absolute": "residual_absolute.png",
            "residual_signed": "residual_signed.png",
            "kernel_estimated": "kernel_estimated.npy",
            "kernel_side_by_side": "kernel_side_by_side.png",
        },
        "hashes": {
            "restored_array": files["restored_sha256"],
            "restored_png": files["restored_png_sha256"],
            "residual": files["residual_sha256"],
            "estimated_kernel": files["kernel_estimated_sha256"],
        },
    }
    write_json(output_dir / "report.json", json_ready(report))
    return report


def execute_pipeline(
    project_path: str | Path,
    output_dir: str | Path,
    *,
    overrides: dict[str, Any] | None = None,
    baseline_run: str | Path | None = None,
) -> dict[str, Any]:
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    try:
        project = load_project(project_path, overrides=overrides)
    except PipelineError as exc:
        validation = {
            "valid": False,
            "status": "rejected",
            "checked": {},
            "errors": [exc.as_dict()],
            "anomalies": [],
        }
        report = {
            "schema_version": "1.0",
            "status": "rejected",
            "validation": validation,
            "error": exc.as_dict(),
            "summary": {
                "overall_conclusion": "rejected",
                "overall_pass": False,
                "has_deterministic_conclusion": False,
            },
        }
        write_json(destination / "validation.json", validation)
        write_json(destination / "report.json", report)
        return report
    try:
        return _execute_loaded(project, destination, baseline_run=baseline_run)
    except PipelineError as exc:
        report = {
            "schema_version": "1.0",
            "status": "rejected",
            "validation": {
                "valid": False,
                "status": "rejected",
                "checked": {},
                "errors": [exc.as_dict()],
                "anomalies": [],
            },
            "error": exc.as_dict(),
            "summary": {
                "overall_conclusion": "rejected",
                "overall_pass": False,
                "has_deterministic_conclusion": False,
            },
        }
        write_json(destination / "report.json", report)
        return report
