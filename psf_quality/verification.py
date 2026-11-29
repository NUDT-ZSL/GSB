from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .generator import generate_project
from .pipeline import execute_pipeline
from .project import load_project
from .util import save_gray_image, sha256_array, write_json


def _check(check_list: list[dict[str, Any]], name: str, passed: bool, **details: Any) -> None:
    check_list.append({"name": name, "passed": bool(passed), "details": details})


def _independent_ssim(reference: np.ndarray, test: np.ndarray, window: int = 11) -> float:
    x = reference.astype(np.float64)
    y = test.astype(np.float64)
    pad = window // 2
    xp = np.pad(x, ((pad, pad), (pad, pad)), mode="reflect")
    yp = np.pad(y, ((pad, pad), (pad, pad)), mode="reflect")
    windows_x = np.lib.stride_tricks.sliding_window_view(xp, (window, window))
    windows_y = np.lib.stride_tricks.sliding_window_view(yp, (window, window))
    ux = windows_x.mean(axis=(-2, -1))
    uy = windows_y.mean(axis=(-2, -1))
    vx = (windows_x * windows_x).mean(axis=(-2, -1)) - ux * ux
    vy = (windows_y * windows_y).mean(axis=(-2, -1)) - uy * uy
    cxy = (windows_x * windows_y).mean(axis=(-2, -1)) - ux * uy
    c1 = 0.01**2
    c2 = 0.03**2
    values = ((2.0 * ux * uy + c1) * (2.0 * cxy + c2)) / (
        (ux * ux + uy * uy + c1) * (vx + vy + c2)
    )
    return float(np.clip(values.mean(), -1.0, 1.0))


def _independent_sobel(image: np.ndarray) -> np.ndarray:
    p = np.pad(image.astype(np.float64), 1, mode="reflect")
    gx = (
        -p[:-2, :-2]
        + p[:-2, 2:]
        - 2.0 * p[1:-1, :-2]
        + 2.0 * p[1:-1, 2:]
        - p[2:, :-2]
        + p[2:, 2:]
    )
    gy = (
        -p[:-2, :-2]
        - 2.0 * p[:-2, 1:-1]
        - p[:-2, 2:]
        + p[2:, :-2]
        + 2.0 * p[2:, 1:-1]
        + p[2:, 2:]
    )
    return 0.25 * np.hypot(gx, gy)


def _independent_metrics(reference: np.ndarray, restored: np.ndarray) -> dict[str, Any]:
    error = reference.astype(np.float64) - restored.astype(np.float64)
    mse = float(np.mean(error * error))
    psnr_db = 99.0 if mse <= 0.0 else float(10.0 * math.log10(1.0 / mse))
    ref_edges = _independent_sobel(reference)
    rec_edges = _independent_sobel(restored)
    positive = ref_edges[ref_edges > 1e-6]
    if positive.size < 8:
        sharpness = 1.0
        applicable = False
    else:
        threshold = max(float(np.percentile(positive, 90.0)), 0.015)
        mask = ref_edges >= threshold
        applicable = bool(mask.sum() >= 8)
        sharpness = (
            float(rec_edges[mask].mean() / max(ref_edges[mask].mean(), 1e-12))
            if applicable
            else 1.0
        )
    return {
        "psnr_db": psnr_db,
        "ssim": _independent_ssim(reference, restored),
        "edge_sharpness": sharpness,
        "edge_sharpness_applicable": applicable,
        "mse": mse,
    }


def _align_kernel(kernel: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    kernel = np.asarray(kernel, dtype=np.float64)
    kernel = kernel / max(float(kernel.sum()), 1e-12)
    output = np.zeros(shape, dtype=np.float64)
    kh, kw = kernel.shape
    y0 = (shape[0] - kh) // 2
    x0 = (shape[1] - kw) // 2
    target_y0 = max(0, y0)
    target_x0 = max(0, x0)
    source_y0 = max(0, -y0)
    source_x0 = max(0, -x0)
    copy_h = min(kh - source_y0, shape[0] - target_y0)
    copy_w = min(kw - source_x0, shape[1] - target_x0)
    output[target_y0 : target_y0 + copy_h, target_x0 : target_x0 + copy_w] = kernel[
        source_y0 : source_y0 + copy_h, source_x0 : source_x0 + copy_w
    ]
    return output


def _independent_kernel_similarity(
    estimated: np.ndarray, truth: np.ndarray
) -> dict[str, float]:
    height = max(estimated.shape[0], truth.shape[0])
    width = max(estimated.shape[1], truth.shape[1])
    height += 1 if height % 2 == 0 else 0
    width += 1 if width % 2 == 0 else 0
    a = _align_kernel(estimated, (height, width))
    b = _align_kernel(truth, (height, width))
    cosine = float(
        np.sum(a * b) / max(np.sqrt(np.sum(a * a) * np.sum(b * b)), 1e-12)
    )
    mse = float(np.mean((a - b) ** 2))
    return {"similarity": cosine, "mse": mse}


def _manifest_tolerances(project_path: Path) -> dict[str, Any]:
    with open(project_path / "manifest.json", "r", encoding="utf-8") as stream:
        manifest = json.load(stream)
    return manifest["tolerances"]


def _verify_region_metrics(
    checks: list[dict[str, Any]],
    scenario: str,
    project_path: Path,
    run_path: Path,
    report: dict[str, Any],
) -> None:
    project = load_project(project_path)
    restored = np.load(run_path / "restored.npy", allow_pickle=False)
    reference = project.reference["array"]
    tolerances = project.tolerances
    by_id = {region["id"]: region for region in report["regions"]}
    independent: dict[str, Any] = {}
    max_metric_delta = 0.0
    status_mismatches: list[str] = []
    for region in project.regions:
        if not region.get("evaluate", True):
            continue
        x0, y0, x1, y1 = region["bbox"]
        metrics = _independent_metrics(
            reference[y0:y1, x0:x1], restored[y0:y1, x0:x1]
        )
        independent[region["id"]] = metrics
        reported = by_id[region["id"]]
        for key in ("psnr_db", "ssim", "edge_sharpness"):
            max_metric_delta = max(
                max_metric_delta, abs(float(metrics[key]) - float(reported["metrics"][key]))
            )
        limits = dict(tolerances.get("global", {}))
        limits.update(tolerances.get("region_overrides", {}).get(region["id"], {}))
        expected_failures = []
        if metrics["psnr_db"] < float(limits["psnr_db_min"]):
            expected_failures.append("psnr_db")
        if metrics["ssim"] < float(limits["ssim_min"]):
            expected_failures.append("ssim")
        if (
            metrics["edge_sharpness_applicable"]
            and metrics["edge_sharpness"] < float(limits["edge_sharpness_min"])
        ):
            expected_failures.append("edge_sharpness")
        if reported["status"] == "indeterminate":
            continue
        reported_failures = [item["metric"] for item in reported["failures"]]
        if expected_failures != reported_failures:
            status_mismatches.append(
                f"{region['id']}: expected {expected_failures}, got {reported_failures}"
            )
    _check(
        checks,
        f"{scenario}:independent_image_metrics_match_report",
        max_metric_delta < 1e-9 and not status_mismatches,
        max_abs_metric_delta=max_metric_delta,
        status_mismatches=status_mismatches,
        independent_metrics=independent,
    )
    expected_failed = {
        region_id
        for region_id, metrics in independent.items()
        if (
            metrics["psnr_db"] < float(
                {
                    **tolerances["global"],
                    **tolerances.get("region_overrides", {}).get(region_id, {}),
                }["psnr_db_min"]
            )
            or metrics["ssim"]
            < float(
                {
                    **tolerances["global"],
                    **tolerances.get("region_overrides", {}).get(region_id, {}),
                }["ssim_min"]
            )
            or (
                metrics["edge_sharpness_applicable"]
                and metrics["edge_sharpness"]
                < float(
                    {
                        **tolerances["global"],
                        **tolerances.get("region_overrides", {}).get(region_id, {}),
                    }["edge_sharpness_min"]
                )
            )
        )
    }
    reported_failed = {
        item["id"]
        for item in report["failed_regions"]
        if item["id"] not in {
            region["id"]
            for region in report["indeterminate_regions"]
        }
    }
    _check(
        checks,
        f"{scenario}:failed_region_list_matches_independent_metrics",
        expected_failed == reported_failed,
        expected=sorted(expected_failed),
        reported=sorted(reported_failed),
    )


def _copy_project_for_fault(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for name in (
        "reference.png",
        "observed.png",
        "kernel_truth.npy",
        "kernel_params.json",
        "regions.json",
        "manifest.json",
    ):
        shutil.copyfile(source / name, destination / name)


def _rewrite_manifest(path: Path, mutate: Any) -> None:
    with open(path, "r", encoding="utf-8") as stream:
        manifest = json.load(stream)
    mutate(manifest)
    write_json(path, manifest)


def run_verification(
    output_dir: str | Path,
    *,
    seed: int = 20261129,
    force: bool = False,
) -> dict[str, Any]:
    root = Path(output_dir)
    if root.exists() and any(root.iterdir()) and not force:
        raise FileExistsError(
            f"Verification output directory is not empty: {root}; use --force"
        )
    root.mkdir(parents=True, exist_ok=True)
    samples = root / "samples"
    runs = root / "runs"
    invalid = root / "invalid"
    for directory in (samples, runs, invalid):
        if directory.exists() and force:
            shutil.rmtree(directory)
        directory.mkdir(parents=True, exist_ok=True)

    scenarios = [
        ("gaussian16_low", "gaussian", 0.015, 16),
        ("motion16_low", "motion", 0.020, 16),
        ("motion8_low", "motion", 0.020, 8),
        ("motion8_noisy", "motion", 0.040, 8),
    ]
    scenario_paths: dict[str, Path] = {}
    reports: dict[str, dict[str, Any]] = {}
    for name, kernel_type, noise_level, bit_depth in scenarios:
        project_path = samples / name
        generate_project(
            project_path,
            seed=seed,
            kernel_type=kernel_type,
            noise_level=noise_level,
            bit_depth=bit_depth,
            force=True,
        )
        scenario_paths[name] = project_path
        reports[name] = execute_pipeline(project_path, runs / name)

    checks: list[dict[str, Any]] = []
    for name, kernel_type, _noise_level, _bit_depth in scenarios:
        report = reports[name]
        project_path = scenario_paths[name]
        project = load_project(project_path)
        _check(
            checks,
            f"{name}:pipeline_completed",
            report.get("status") in {"ok", "degraded"}
            and report.get("project_id") is not None,
            status=report.get("status"),
        )
        estimation = report["kernel"]["estimation"]
        comparison = report["kernel"]["truth_comparison"]
        kernel_tolerance = project.tolerances["kernel"]
        _check(
            checks,
            f"{name}:kernel_type",
            estimation.get("type") == kernel_type,
            expected=kernel_type,
            actual=estimation.get("type"),
        )
        _check(
            checks,
            f"{name}:kernel_similarity",
            float(comparison.get("similarity", -1.0))
            >= float(kernel_tolerance["similarity_min"]),
            similarity=comparison.get("similarity"),
            minimum=kernel_tolerance["similarity_min"],
        )
        _check(
            checks,
            f"{name}:kernel_size_and_support_inside_tolerance",
            bool(comparison.get("checks", {}).get("size_in_range"))
            and bool(comparison.get("checks", {}).get("support_area_in_range"))
            and bool(comparison.get("checks", {}).get("area_ratio_in_range")),
            estimated_size=comparison.get("estimated_size"),
            estimated_area=comparison.get("estimated_support_area"),
            checks=comparison.get("checks"),
        )
        estimated_kernel = np.load(
            runs / name / "kernel_estimated.npy", allow_pickle=False
        )
        truth = np.load(project_path / "kernel_truth.npy", allow_pickle=False)
        independent_kernel = _independent_kernel_similarity(estimated_kernel, truth)
        _check(
            checks,
            f"{name}:independent_kernel_comparison",
            abs(independent_kernel["similarity"] - comparison["similarity"]) < 1e-12
            and abs(independent_kernel["mse"] - comparison["mse"]) < 1e-12,
            reported=comparison,
            independent=independent_kernel,
        )
        _verify_region_metrics(
            checks, name, project_path, runs / name, report
        )
        if kernel_type == "motion" and name != "motion8_noisy":
            _check(
                checks,
                f"{name}:direction_stability",
                report["kernel"]["angle_stability"].get("angle_range_deg") is not None
                and report["kernel"]["angle_stability"]["angle_range_deg"]
                <= float(kernel_tolerance["angle_stability_max_deg"]),
                angle_stability=report["kernel"]["angle_stability"],
            )
            if comparison.get("angle_error_deg") is not None:
                _check(
                    checks,
                    f"{name}:direction_truth_error",
                    comparison["angle_error_deg"]
                    <= float(kernel_tolerance["angle_tolerance_deg"]),
                    angle_error_deg=comparison["angle_error_deg"],
                )
        if name == "motion8_noisy":
            _check(
                checks,
                "motion8_noisy:untrusted_when_direction_unstable",
                report["kernel"]["trusted"] is False
                and bool(report["kernel"]["untrusted_reasons"]),
                trusted=report["kernel"]["trusted"],
                reasons=report["kernel"]["untrusted_reasons"],
                angle_stability=report["kernel"]["angle_stability"],
            )

    # Repeat the same run to confirm deterministic inputs and outputs.
    repeat_report = execute_pipeline(
        scenario_paths["gaussian16_low"], runs / "gaussian16_low_repeat"
    )
    first = np.load(runs / "gaussian16_low" / "restored.npy", allow_pickle=False)
    second = np.load(
        runs / "gaussian16_low_repeat" / "restored.npy", allow_pickle=False
    )
    _check(
        checks,
        "deterministic_full_run",
        np.array_equal(first, second)
        and reports["gaussian16_low"]["hashes"]["restored_array"]
        == repeat_report["hashes"]["restored_array"],
        first_sha256=sha256_array(first),
        second_sha256=sha256_array(second),
    )

    baseline = runs / "gaussian16_low"
    baseline_project = scenario_paths["gaussian16_low"]
    kernel_incremental = execute_pipeline(
        baseline_project,
        runs / "incremental_kernel_version",
        overrides={"kernel_version": "verification-kernel-v2"},
        baseline_run=baseline,
    )
    kernel_full = execute_pipeline(
        baseline_project,
        runs / "full_kernel_version",
        overrides={"kernel_version": "verification-kernel-v2"},
    )
    incremental_array = np.load(
        runs / "incremental_kernel_version" / "restored.npy", allow_pickle=False
    )
    full_array = np.load(
        runs / "full_kernel_version" / "restored.npy", allow_pickle=False
    )
    _check(
        checks,
        "incremental_kernel_version_pixel_identity",
        np.array_equal(incremental_array, full_array)
        and kernel_incremental["hashes"]["restored_array"]
        == kernel_full["hashes"]["restored_array"]
        and kernel_incremental["hashes"]["restored_png"]
        == kernel_full["hashes"]["restored_png"]
        and kernel_incremental["incremental"]["reused_region_ids"] == ["R_FLAT"],
        affected=kernel_incremental["incremental"]["affected_region_ids"],
        reused=kernel_incremental["incremental"]["reused_region_ids"],
        sha256=sha256_array(incremental_array),
    )

    noise_incremental = execute_pipeline(
        baseline_project,
        runs / "incremental_noise_level",
        overrides={"noise_level": 0.055},
        baseline_run=baseline,
    )
    noise_full = execute_pipeline(
        baseline_project,
        runs / "full_noise_level",
        overrides={"noise_level": 0.055},
    )
    noise_incremental_array = np.load(
        runs / "incremental_noise_level" / "restored.npy", allow_pickle=False
    )
    noise_full_array = np.load(
        runs / "full_noise_level" / "restored.npy", allow_pickle=False
    )
    _check(
        checks,
        "incremental_noise_level_pixel_identity",
        np.array_equal(noise_incremental_array, noise_full_array)
        and noise_incremental["hashes"]["restored_array"]
        == noise_full["hashes"]["restored_array"]
        and noise_incremental["hashes"]["restored_png"]
        == noise_full["hashes"]["restored_png"]
        and len(noise_incremental["incremental"]["affected_region_ids"]) == 6
        and noise_incremental["incremental"]["reused_region_ids"] == [],
        affected=noise_incremental["incremental"]["affected_region_ids"],
        sha256=sha256_array(noise_incremental_array),
    )

    observed_incremental = execute_pipeline(
        scenario_paths["motion16_low"],
        runs / "incremental_observed_change",
        baseline_run=baseline,
    )
    observed_motion_array = np.load(
        runs / "incremental_observed_change" / "restored.npy", allow_pickle=False
    )
    observed_full_array = np.load(
        runs / "motion16_low" / "restored.npy", allow_pickle=False
    )
    _check(
        checks,
        "incremental_observed_change_pixel_identity",
        np.array_equal(observed_motion_array, observed_full_array)
        and observed_incremental["hashes"]["restored_array"]
        == reports["motion16_low"]["hashes"]["restored_array"]
        and observed_incremental["hashes"]["restored_png"]
        == reports["motion16_low"]["hashes"]["restored_png"]
        and len(observed_incremental["incremental"]["affected_region_ids"]) == 6,
        affected=observed_incremental["incremental"]["affected_region_ids"],
        changed_parameters=observed_incremental["incremental"]["changed_parameters"],
    )

    # Saturation: one region has no deterministic decision, others still run.
    saturation_project = samples / "saturation16"
    generate_project(
        saturation_project,
        seed=seed,
        kernel_type="gaussian",
        noise_level=0.020,
        bit_depth=16,
        inject_saturation=True,
        force=True,
    )
    saturation_report = execute_pipeline(saturation_project, runs / "saturation16")
    saturation_region = next(
        region
        for region in saturation_report["regions"]
        if region["id"] == "R_EDGE"
    )
    _check(
        checks,
        "saturation_region_is_indeterminate",
        saturation_report["saturation"]["present"]
        and saturation_region["status"] == "indeterminate"
        and saturation_region["passed"] is None
        and saturation_region["indeterminate_reason"]
        == "SATURATION_AFFECTED_REGION"
        and saturation_report["summary"]["has_deterministic_conclusion"] is False,
        affected_regions=saturation_report["saturation"]["affected_regions"],
        summary=saturation_report["summary"],
    )

    # Malformed kernel metadata must be recorded, but estimation continues.
    malformed_project = samples / "malformed_kernel"
    malformed_project.mkdir(parents=True, exist_ok=True)
    for name in ("reference.png", "observed.png", "kernel_truth.npy", "regions.json", "manifest.json"):
        shutil.copyfile(scenario_paths["gaussian16_low"] / name, malformed_project / name)
    (malformed_project / "kernel_params.json").write_text("{ malformed", encoding="utf-8")
    malformed_report = execute_pipeline(malformed_project, runs / "malformed_kernel")
    malformed_codes = [item["code"] for item in malformed_report["anomalies"]]
    malformed_anomaly = next(
        (
            item
            for item in malformed_report["anomalies"]
            if item["code"] == "KERNEL_FORMAT_INVALID"
        ),
        None,
    )
    _check(
        checks,
        "malformed_kernel_continues_and_flags_regions",
        malformed_report["status"] == "degraded"
        and "KERNEL_FORMAT_INVALID" in malformed_codes
        and malformed_report.get("summary", {}).get("regions_total") == 6
        and malformed_anomaly is not None
        and len(malformed_anomaly.get("affected_regions", [])) > 0,
        status=malformed_report["status"],
        anomaly_codes=malformed_codes,
        kernel_trusted=malformed_report.get("kernel", {}).get("trusted"),
    )

    # Fatal validation cases must be rejected before estimation.
    fault_cases: list[tuple[str, str, str, Any]] = []
    size_project = invalid / "size_mismatch"
    _copy_project_for_fault(scenario_paths["gaussian16_low"], size_project)
    save_gray_image(
        size_project / "reference.png",
        np.zeros((256, 256), dtype=np.float64),
        16,
    )
    fault_cases.append(("size_mismatch", "IMAGE_SIZE_MISMATCH", "images.observed.shape", None))

    bit_project = invalid / "bit_depth_mismatch"
    _copy_project_for_fault(scenario_paths["gaussian16_low"], bit_project)
    _rewrite_manifest(
        bit_project / "manifest.json",
        lambda manifest: manifest.__setitem__("bit_depth", 8),
    )
    fault_cases.append(
        ("bit_depth_mismatch", "BIT_DEPTH_RANGE_MISMATCH", "images.reference", None)
    )

    noise_project = invalid / "noise_missing"
    _copy_project_for_fault(scenario_paths["gaussian16_low"], noise_project)
    _rewrite_manifest(
        noise_project / "manifest.json",
        lambda manifest: manifest.pop("noise", None),
    )
    fault_cases.append(("noise_missing", "NOISE_PARAM_MISSING", "noise", None))

    fault_reports: dict[str, Any] = {}
    for name, expected_code, expected_field, _ in fault_cases:
        report = execute_pipeline(invalid / name, runs / f"invalid_{name}")
        fault_reports[name] = report
        error = report.get("error", {})
        _check(
            checks,
            f"validation_{name}_rejected_with_field",
            report.get("status") == "rejected"
            and error.get("code") == expected_code
            and str(error.get("field", "")).startswith(expected_field),
            expected_code=expected_code,
            expected_field=expected_field,
            actual=error,
        )

    result = {
        "schema_version": "1.0",
        "status": "passed" if all(check["passed"] for check in checks) else "failed",
        "passed": all(check["passed"] for check in checks),
        "seed": int(seed),
        "scenario_projects": {
            name: str(path.relative_to(root)) for name, path in scenario_paths.items()
        },
        "runs": {
            name: str((runs / name).relative_to(root)) for name in reports
        },
        "checks": checks,
        "summary": {
            "checks_total": len(checks),
            "checks_passed": sum(1 for check in checks if check["passed"]),
            "checks_failed": sum(1 for check in checks if not check["passed"]),
        },
    }
    write_json(root / "verification.json", result)
    (root / "verification_report.md").write_text(
        _markdown_report(result), encoding="utf-8"
    )
    return result


def _markdown_report(result: dict[str, Any]) -> str:
    lines = [
        "# PSF Imaging-Quality Verification",
        "",
        f"- Status: **{result['status']}**",
        f"- Seed: `{result['seed']}`",
        f"- Checks: {result['summary']['checks_passed']} / {result['summary']['checks_total']} passed",
        "",
        "## Checks",
        "",
    ]
    for check in result["checks"]:
        mark = "PASS" if check["passed"] else "FAIL"
        lines.append(f"- `{mark}` {check['name']}")
        if not check["passed"]:
            lines.append(
                "  ```json\n  "
                + json.dumps(check["details"], ensure_ascii=False, indent=2).replace(
                    "\n", "\n  "
                )
                + "\n  ```"
            )
    lines.append("")
    return "\n".join(lines)


def run_demo(
    output_dir: str | Path,
    *,
    seed: int = 20261129,
    force: bool = False,
) -> dict[str, Any]:
    root = Path(output_dir)
    if root.exists() and any(root.iterdir()) and not force:
        raise FileExistsError(f"Demo output directory is not empty: {root}; use --force")
    root.mkdir(parents=True, exist_ok=True)
    project_path = root / "samples" / "main"
    generate_project(
        project_path,
        seed=seed,
        kernel_type="gaussian",
        noise_level=0.020,
        bit_depth=16,
        force=True,
    )
    report = execute_pipeline(project_path, root / "runs" / "main")
    verification = run_verification(root / "verification", seed=seed, force=True)
    # The demo keeps the machine-readable acceptance summary and report, while
    # the standalone `verify` command retains every scenario array for audit.
    for work_directory in ("samples", "runs", "invalid"):
        candidate = root / "verification" / work_directory
        if candidate.exists():
            shutil.rmtree(candidate)
    verification_json = root / "verification" / "verification.json"
    if verification_json.exists():
        with open(verification_json, "r", encoding="utf-8") as stream:
            verification_payload = json.load(stream)
        verification_payload["demo_work_artifacts_retained"] = False
        verification_payload["demo_note"] = (
            "Per-scenario arrays were removed by demo mode; run `verify` to retain them."
        )
        write_json(verification_json, verification_payload)
    return {
        "status": "passed" if verification["passed"] else "failed",
        "project": str(project_path),
        "run": str(root / "runs" / "main"),
        "summary": report.get("summary"),
        "verification": {
            "status": verification["status"],
            "passed": verification["passed"],
            "checks": verification["summary"],
            "path": str(root / "verification" / "verification.json"),
        },
    }
