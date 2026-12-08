from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image

from dental_morph.common import (
    project_canonical_coverage,
    read_json,
    stable_float,
    write_json,
)
from dental_morph.pipeline import run_pipeline
from dental_morph.synthetic import generate_sample


EXPECTED_CATEGORY_MAP = {
    "auto": "auto_complete",
    "manual": "manual_inpaint",
    "remold": "remold_required",
}


def _compare_trees(first_root: Path, second_root: Path) -> dict[str, Any]:
    first_files = sorted(
        str(path.relative_to(first_root))
        for path in first_root.rglob("*")
        if path.is_file()
    )
    second_files = sorted(
        str(path.relative_to(second_root))
        for path in second_root.rglob("*")
        if path.is_file()
    )
    mismatches = []
    if first_files != second_files:
        mismatches.append(
            {
                "reason": "file_list_mismatch",
                "first_only": sorted(set(first_files) - set(second_files)),
                "second_only": sorted(set(second_files) - set(first_files)),
            }
        )
    for relative_path in sorted(set(first_files) & set(second_files)):
        first_bytes = (first_root / relative_path).read_bytes()
        second_bytes = (second_root / relative_path).read_bytes()
        if first_bytes != second_bytes:
            mismatches.append({"reason": "byte_mismatch", "path": relative_path})
    return {
        "identical": not mismatches,
        "file_count": len(first_files),
        "mismatches": mismatches,
    }


def _mask_from_missing_inputs(
    batch_dir: Path,
    manifest: dict[str, Any],
) -> np.ndarray:
    canonical_width = int(manifest["layout"]["canonical_width"])
    canonical_height = int(manifest["layout"]["canonical_height"])
    coverage = np.zeros((canonical_height, canonical_width), dtype=bool)
    for view_spec in manifest["views"]:
        calibration = read_json(batch_dir / view_spec["calibration"])
        homography = np.asarray(calibration["homography"], dtype=float)
        with Image.open(batch_dir / view_spec["missing_mask"]) as mask_image:
            missing_mask = np.asarray(mask_image.convert("L")) > 0
        visible_mask = ~missing_mask
        view_coverage, _ = project_canonical_coverage(
            homography,
            visible_mask,
            canonical_width,
            canonical_height,
        )
        coverage |= view_coverage
    return coverage


def _boundary_deviation(predicted: Sequence[Sequence[float]], truth: Sequence[Sequence[float]]) -> float:
    predicted_array = np.asarray(predicted, dtype=float)
    truth_array = np.asarray(truth, dtype=float)
    predicted_to_truth = np.mean(
        [np.min(np.linalg.norm(truth_array - point, axis=1)) for point in predicted_array]
    )
    truth_to_predicted = np.mean(
        [np.min(np.linalg.norm(predicted_array - point, axis=1)) for point in truth_array]
    )
    return float((predicted_to_truth + truth_to_predicted) / 2.0)


def _contact_deviation(predicted_contacts: Sequence[dict[str, Any]], truth_contacts: Sequence[Sequence[float]]) -> float:
    if not predicted_contacts or not truth_contacts:
        return 999.0
    predicted_points = np.asarray(
        [[contact["arch_x"], contact["arch_y"]] for contact in predicted_contacts],
        dtype=float,
    )
    truth_points = np.asarray(truth_contacts, dtype=float)
    greedy_distances = []
    remaining_truth = list(range(len(truth_points)))
    for point in predicted_points:
        nearest_index = min(
            remaining_truth,
            key=lambda index: float(np.linalg.norm(truth_points[index] - point)),
        )
        greedy_distances.append(float(np.linalg.norm(truth_points[nearest_index] - point)))
        remaining_truth.remove(nearest_index)
    return float(np.mean(greedy_distances))


def _check_categories(
    reference: dict[str, Any],
    analysis: dict[str, Any],
) -> tuple[bool, dict[str, Any]]:
    expected_by_tooth = {
        site["tooth_id"]: EXPECTED_CATEGORY_MAP[site["expected_category"]]
        for site in reference["design_sites"]
    }
    actual_by_tooth = {
        recommendation["tooth_id"]: recommendation["category"]
        for recommendation in analysis["recommendations"]
    }
    category_lists = analysis["category_lists"]
    all_listed = []
    for category in ("auto_complete", "manual_inpaint", "remold_required"):
        all_listed.extend(category_lists.get(category, []))
    no_duplicates = len(all_listed) == len(set(all_listed))
    observed_categories = set(actual_by_tooth.values())
    expected_categories = set(expected_by_tooth.values())
    matches = {
        tooth_id: {
            "expected": expected_by_tooth.get(tooth_id),
            "actual": actual_by_tooth.get(tooth_id),
            "match": expected_by_tooth.get(tooth_id) == actual_by_tooth.get(tooth_id),
        }
        for tooth_id in sorted(set(expected_by_tooth) | set(actual_by_tooth))
    }
    passed = (
        set(expected_by_tooth) == set(actual_by_tooth)
        and all(item["match"] for item in matches.values())
        and no_duplicates
        and observed_categories == expected_categories
        and observed_categories
        == {"auto_complete", "manual_inpaint", "remold_required"}
    )
    return passed, {
        "expected_by_tooth": expected_by_tooth,
        "actual_by_tooth": actual_by_tooth,
        "matches": matches,
        "mutually_exclusive": no_duplicates,
        "observed_categories": sorted(observed_categories),
        "expected_categories": sorted(expected_categories),
    }


def run_acceptance(
    *,
    seed: int = 20261208,
    work_root: str | Path = "output/acceptance",
    verbose: bool = True,
) -> dict[str, Any]:
    work_root = Path(work_root) / f"seed_{seed}"
    work_root.mkdir(parents=True, exist_ok=True)
    sample_a_root = work_root / "samples_a"
    sample_b_root = work_root / "samples_b"
    for sample_root in (sample_a_root, sample_b_root):
        if sample_root.exists():
            shutil.rmtree(sample_root)
    batch_id = f"acceptance_{seed}"
    generate_sample(sample_a_root, seed=seed, batch_id=batch_id, verbose=False)
    generate_sample(sample_b_root, seed=seed, batch_id=batch_id, verbose=False)
    determinism = _compare_trees(sample_a_root / batch_id, sample_b_root / batch_id)
    batch_dir = sample_a_root / batch_id
    reference = read_json(batch_dir / reference_path(batch_dir))
    output_dir = work_root / "analysis"
    database_path = work_root / "dental_analysis.sqlite3"
    first_analysis = run_pipeline(
        batch_dir,
        output_dir,
        database_path,
        verbose=False,
    )
    first_snapshot = read_json(Path(first_analysis["output_dir"]) / "readback_snapshot.json")
    second_analysis = run_pipeline(
        batch_dir,
        output_dir,
        database_path,
        verbose=False,
    )
    second_snapshot = read_json(Path(second_analysis["output_dir"]) / "readback_snapshot.json")
    rerun_identical = first_snapshot == second_snapshot
    rerun_status = second_analysis["rerun_comparison"]["status"]
    output_batch_dir = Path(second_analysis["output_dir"])

    coverage_from_masks = _mask_from_missing_inputs(batch_dir, second_analysis["manifest"])
    coverage_output = np.asarray(Image.open(output_batch_dir / "coverage_union.png")) > 127
    coverage_truth = np.asarray(Image.open(batch_dir / "truth" / "coverage_reference.png")) > 127
    mask_intersection = int(np.count_nonzero(coverage_from_masks & coverage_output))
    mask_union = int(np.count_nonzero(coverage_from_masks | coverage_output))
    coverage_iou = mask_intersection / max(1, mask_union)
    truth_intersection = int(np.count_nonzero(coverage_truth & coverage_output))
    truth_union = int(np.count_nonzero(coverage_truth | coverage_output))
    truth_coverage_iou = truth_intersection / max(1, truth_union)
    coverage_passed = coverage_iou >= 0.98 and truth_coverage_iou >= 0.98

    predictions_by_tooth = {
        prediction["tooth_id"]: prediction
        for prediction in second_analysis["predictions"]
    }
    prediction_metrics = {}
    boundary_deviations = []
    contact_deviations = []
    for truth_site in reference["design_sites"]:
        tooth_id = truth_site["tooth_id"]
        prediction = predictions_by_tooth.get(tooth_id)
        if prediction is None:
            prediction_metrics[tooth_id] = {"present": False}
            continue
        site_boundary_deviations = {}
        for side in ("left", "right"):
            predicted_points = prediction["predicted_boundaries"].get(side, [])
            truth_points = truth_site["target_proximal_boundaries"][side]
            deviation = _boundary_deviation(predicted_points, truth_points)
            site_boundary_deviations[side] = stable_float(deviation, 5)
            boundary_deviations.append(deviation)
        contact_deviation = _contact_deviation(
            prediction["predicted_contacts"],
            truth_site["target_contacts"],
        )
        contact_deviations.append(contact_deviation)
        prediction_metrics[tooth_id] = {
            "present": True,
            "boundary_deviation": site_boundary_deviations,
            "contact_deviation": stable_float(contact_deviation, 5),
            "confidence": prediction["confidence"],
            "low_confidence": prediction["low_confidence"],
        }
    boundary_max = max(boundary_deviations) if boundary_deviations else 999.0
    contact_max = max(contact_deviations) if contact_deviations else 999.0
    prediction_passed = boundary_max <= 12.0 and contact_max <= 25.0
    categories_passed, category_details = _check_categories(reference, second_analysis)
    view_error_passed, view_error_details = _check_view_error(
        batch_dir,
        work_root,
    )
    input_change_passed, input_change_details = _check_input_change(
        batch_dir,
        output_batch_dir,
        work_root,
    )

    report = {
        "seed": seed,
        "batch_id": batch_id,
        "passed": bool(
            determinism["identical"]
            and rerun_identical
            and rerun_status == "same_input_field_identical"
            and coverage_passed
            and prediction_passed
            and categories_passed
            and view_error_passed
            and input_change_passed
        ),
        "checks": {
            "deterministic_generation_byte_identical": {
                "passed": determinism["identical"],
                **determinism,
            },
            "rerun_readback_field_identical": {
                "passed": rerun_identical and rerun_status == "same_input_field_identical",
                "status": rerun_status,
                "snapshot_sha256": second_snapshot["readback_sha256"],
            },
            "coverage": {
                "passed": coverage_passed,
                "iou_against_embedded_missing_masks": stable_float(coverage_iou, 6),
                "iou_against_reference_coverage": stable_float(truth_coverage_iou, 6),
                "generated_covered_pixels": int(np.count_nonzero(coverage_output)),
            },
            "prediction": {
                "passed": prediction_passed,
                "boundary_mean_deviation_max_px": stable_float(boundary_max, 5),
                "contact_mean_deviation_max_px": stable_float(contact_max, 5),
                "sites": prediction_metrics,
            },
            "classification": {
                "passed": categories_passed,
                **category_details,
            },
            "e_view": view_error_details,
            "input_change_recomputed": input_change_details,
        },
        "outputs": {
            "sample_dir": str(batch_dir.resolve()),
            "analysis_dir": str(output_batch_dir.resolve()),
            "database_path": str(Path(database_path).resolve()),
        },
    }
    write_json(work_root / "acceptance_report.json", report)
    if verbose:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return report


def reference_path(batch_dir: Path) -> Path:
    manifest = read_json(batch_dir / "manifest.json")
    return Path(manifest["truth"])


def _check_view_error(
    batch_dir: Path,
    work_root: Path,
) -> tuple[bool, dict[str, Any]]:
    error_root = work_root / "view_error_case"
    if error_root.exists():
        shutil.rmtree(error_root)
    shutil.copytree(batch_dir, error_root)
    calibration_path = error_root / "calibration" / "view_03.json"
    calibration = read_json(calibration_path)
    calibration["image_width"] = int(calibration["image_width"]) + 1
    write_json(calibration_path, calibration)
    error_analysis = run_pipeline(
        error_root,
        work_root / "error_analysis",
        work_root / "error.sqlite3",
        verbose=False,
    )
    errors = error_analysis["view_errors"]
    target_error = next((error for error in errors if error["view_id"] == "V03"), None)
    report_text = (Path(error_analysis["output_dir"]) / "report.md").read_text(encoding="utf-8")
    passed = bool(
        target_error
        and target_error["code"] == "E_VIEW"
        and target_error["view_id"] == "V03"
        and "V03" in report_text
    )
    return passed, {
        "passed": passed,
        "view_id": "V03",
        "error": target_error,
        "report_contains_view_id": "V03" in report_text,
    }


def _check_input_change(
    batch_dir: Path,
    output_batch_dir: Path,
    work_root: Path,
) -> tuple[bool, dict[str, Any]]:
    changed_root = work_root / "input_change_case"
    if changed_root.exists():
        shutil.rmtree(changed_root)
    shutil.copytree(batch_dir, changed_root)
    calibration_path = changed_root / "calibration" / "view_03.json"
    calibration = read_json(calibration_path)
    homography = np.asarray(calibration["homography"], dtype=float)
    homography[0, 2] += 3.0
    inverse_homography = np.linalg.inv(homography)
    calibration["homography"] = [[stable_float(value, 10) for value in row] for row in homography.tolist()]
    calibration["inverse_homography"] = [
        [stable_float(value, 10) for value in row]
        for row in inverse_homography.tolist()
    ]
    write_json(calibration_path, calibration)
    change_output_dir = work_root / "input_change_analysis"
    previous_target_dir = change_output_dir / output_batch_dir.name
    previous_target_dir.mkdir(parents=True, exist_ok=True)
    write_json(
        previous_target_dir / "readback_snapshot.json",
        read_json(output_batch_dir / "readback_snapshot.json"),
    )
    changed_analysis = run_pipeline(
        changed_root,
        change_output_dir,
        work_root / "input_change.sqlite3",
        verbose=False,
    )
    comparison = changed_analysis["rerun_comparison"]
    differing_sections = sorted(
        section_name
        for section_name, section in comparison["sections"].items()
        if not section["identical"]
    )
    passed = bool(
        comparison["input_changed"]
        and comparison["field_identical"] is False
        and differing_sections
        and comparison["status"] == "input_changed_recomputed_differences_recorded"
    )
    return passed, {
        "passed": passed,
        "input_changed": comparison["input_changed"],
        "field_identical": comparison["field_identical"],
        "status": comparison["status"],
        "differing_sections": differing_sections,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run deterministic synthetic acceptance checks.")
    parser.add_argument("--seed", type=int, default=20261208)
    parser.add_argument("--work-root", default="output/acceptance")
    parser.add_argument("--quiet", action="store_true")
    arguments = parser.parse_args(argv)
    report = run_acceptance(
        seed=arguments.seed,
        work_root=arguments.work_root,
        verbose=not arguments.quiet,
    )
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
