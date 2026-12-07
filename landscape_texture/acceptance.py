from __future__ import annotations

import copy
import platform
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np

from .conditions import build_conditions
from .errors import BusinessError
from .generator import generate_analytic_sample, generate_occluder_sample, generate_regular_sample
from .pipeline import modify_vegetation_entry, run_full, run_incremental_comparison
from .schema import array_sha256, canonical_json_bytes, ensure_dir, write_json
from .storage import read_run, verify_run


def _tiny_determinism_sample() -> dict[str, Any]:
    sample = generate_analytic_sample(seed=7, scheme_id="acceptance-determinism")
    sample["texture_style"] = "procedural"
    sample["steps"] = 4
    sample["tile_size"] = 8
    sample["block_grid"] = [4, 4]
    sample["description"] = "用于两次生成逐像素一致性的小型过程纹理样本。"
    return sample


def _error_case(mutator) -> dict[str, Any]:
    sample = generate_analytic_sample()
    mutator(sample)
    try:
        build_conditions(sample)
    except BusinessError as exc:
        return {"raised": True, "code": exc.code, "message": exc.message, "details": exc.details}
    return {"raised": False, "code": None, "message": "未抛出业务错误", "details": {}}


def run_acceptance(output_root: str | Path = "outputs/acceptance") -> dict[str, Any]:
    started = time.perf_counter()
    root = ensure_dir(output_root)
    samples_dir = ensure_dir(root / "samples")
    runs_root = ensure_dir(root / "runs")
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, details: Any = None) -> bool:
        item = {"name": name, "passed": bool(ok), "details": details}
        checks.append(item)
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
        if details is not None:
            print(f"       {details}")
        return bool(ok)

    env = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "numpy": np.__version__,
    }
    try:
        import PIL

        env["pillow"] = PIL.__version__
    except ImportError:
        env["pillow"] = None
    check("environment_numpy_available", "numpy" in sys.modules and tuple(int(x) for x in np.__version__.split(".")[:2]) >= (1, 26), env)

    # 1. Hand-built single vegetation analytic case.
    analytic_sample = generate_analytic_sample()
    analytic_dir = runs_root / "analytic_single_vegetation"
    analytic_result = run_full(analytic_sample, analytic_dir, verify_after=True)
    analytic_record = analytic_result["condition_set"]["records"][0]
    expected_color = np.array([42, 110, 64], dtype=np.uint8)
    expected_atlas = np.full((4, 4, 3), expected_color, dtype=np.uint8)
    analytic_view = analytic_result["views"]["overhead"]["rgb_texture"]
    check(
        "analytic_aspect_component",
        abs(analytic_record["aspect_deg"] - 90.0) < 1e-9
        and abs(analytic_record["aspect_component"][0] - 1.0) < 1e-9
        and abs(analytic_record["aspect_component"][1]) < 1e-12,
        {"aspect_deg": analytic_record["aspect_deg"], "component": analytic_record["aspect_component"]},
    )
    check(
        "analytic_sun_component",
        abs(analytic_record["sun_azimuth_deg"] - 90.0) < 1e-9
        and abs(analytic_record["sun_component"][0] - 1.0) < 1e-9
        and abs(analytic_record["sun_component"][1]) < 1e-12
        and abs(analytic_record["sun_intensity"] - 1.0) < 1e-12,
        {"sun_azimuth_deg": analytic_record["sun_azimuth_deg"], "component": analytic_record["sun_component"], "intensity": analytic_record["sun_intensity"]},
    )
    check("analytic_vegetation_density", analytic_record["vegetation_density"] == 1.0, analytic_record["vegetation_density"])
    check(
        "analytic_atlas_exact_color",
        np.array_equal(analytic_result["atlas_rgb"], expected_atlas),
        {"unique_colors": np.unique(analytic_result["atlas_rgb"].reshape(-1, 3), axis=0).tolist()},
    )
    check(
        "analytic_reprojection_exact_color",
        np.array_equal(analytic_view, expected_atlas),
        {"unique_view_colors": np.unique(analytic_view.reshape(-1, 3), axis=0).tolist(), "valid_fraction": float(analytic_result["views"]["overhead"]["valid_mask"].mean())},
    )
    repeat_conditions = build_conditions(generate_analytic_sample())
    check(
        "condition_encoding_bitwise_repeat",
        np.array_equal(analytic_result["condition_set"]["vectors"], repeat_conditions["vectors"])
        and canonical_json_bytes(analytic_result["condition_set"]["records"]) == canonical_json_bytes(repeat_conditions["records"]),
        {"vector_sha256": array_sha256(analytic_result["condition_set"]["vectors"])},
    )
    check("analytic_persistence_readback", bool(analytic_result.get("verification", {}).get("integrity_ok")), analytic_result.get("verification", {}))

    # 2. Two independent generations are pixel-identical.
    determinism_sample = _tiny_determinism_sample()
    determinism_first = run_full(determinism_sample, save=False)
    determinism_second = run_full(copy.deepcopy(determinism_sample), save=False)
    determinism_equal = (
        np.array_equal(determinism_first["latents"], determinism_second["latents"])
        and np.array_equal(determinism_first["atlas_rgb"], determinism_second["atlas_rgb"])
        and np.array_equal(determinism_first["density_atlas"], determinism_second["density_atlas"])
        and all(
            np.array_equal(determinism_first["views"][view_id]["rgb_texture"], determinism_second["views"][view_id]["rgb_texture"])
            and np.array_equal(determinism_first["views"][view_id]["density"], determinism_second["views"][view_id]["density"])
            for view_id in determinism_first["views"]
        )
    )
    check("two_generation_pixel_identical", determinism_equal, {"blocks": determinism_sample["block_grid"][0] * determinism_sample["block_grid"][1], "steps": determinism_sample["steps"]})

    # 3. Regular thousands-block sample and local vegetation edit incremental check.
    regular_sample = generate_regular_sample(seed=20261208, scheme_id="garden-regular")
    regular_sample_path = samples_dir / "garden-regular.json"
    write_json(regular_sample_path, regular_sample)
    regular_base_dir = runs_root / "garden-regular" / "seed_20261208" / "base"
    regular_base = run_full(regular_sample, regular_base_dir, verify_after=True)
    check(
        "regular_thousands_blocks_generated",
        regular_base["condition_set"]["block_count"] == 3600
        and len(regular_base["tile_metas"]) == 3600
        and len(regular_base["report"]["views"]) == 4,
        {
            "block_count": regular_base["condition_set"]["block_count"],
            "file_count": regular_base["manifest"]["file_count"],
            "violations": regular_base["report"]["total_violations"],
        },
    )
    check("regular_base_readback_integrity", bool(regular_base.get("verification", {}).get("integrity_ok")), regular_base.get("verification", {}))

    modified_sample = modify_vegetation_entry(regular_sample, "V_EDGE_FOREST_01", density=0.92)
    modified_path = samples_dir / "garden-regular__edge-density-0.92.json"
    write_json(modified_path, modified_sample)
    incremental_dir = runs_root / "garden-regular" / "seed_20261208" / "incremental_edge"
    full_modified_dir = runs_root / "garden-regular" / "seed_20261208" / "full_edge"
    incremental_outcome = run_incremental_comparison(
        regular_base_dir,
        modified_path,
        incremental_dir,
        full_modified_dir,
    )
    comparison = incremental_outcome["comparison"]
    check(
        "incremental_affected_dependency_closure",
        comparison["regenerated_block_count"] == 34
        and comparison["affected_block_ids"] == incremental_outcome["incremental"]["incremental_plan"]["affected_block_ids"],
        {"affected_count": comparison["regenerated_block_count"], "affected_block_ids": comparison["affected_block_ids"]},
    )
    check(
        "incremental_matches_full_pixel_by_pixel",
        comparison["exact_match"] and comparison["total_inconsistent_pixels"] == 0,
        {
            "total_inconsistent_pixels": comparison["total_inconsistent_pixels"],
            "core_raster_mismatch_pixels": comparison["core_raster_mismatch_pixels"],
            "tile_raster_mismatch_pixels": comparison["tile_raster_mismatch_pixels"],
            "overlay_mismatch_pixels": comparison["overlay_mismatch_pixels"],
            "byte_identical_documents": comparison["byte_identical_documents"],
        },
    )
    incremental_readback = verify_run(incremental_dir, check_pixels=False)
    check("incremental_run_manifest_readback", incremental_readback["integrity_ok"], incremental_readback)

    # 4. Occluder close-view sample.
    occluder_sample = generate_occluder_sample(seed=20261208, scheme_id="garden-occluder-close")
    occluder_path = samples_dir / "garden-occluder-close.json"
    write_json(occluder_path, occluder_sample)
    occluder_dir = runs_root / "garden-occluder-close" / "seed_20261208" / "base"
    occluder_result = run_full(occluder_sample, occluder_dir, verify_after=False)
    occluder_verify = verify_run(occluder_dir, check_pixels=False)
    front_occlusion_pixels = int(occluder_result["views"]["front"]["occlusion_mask"].sum())
    overlay_exists = (occluder_dir / "overlays" / "review_front.png").exists()
    contact_exists = (occluder_dir / "overlays" / "review_overview.png").exists()
    html_exists = (occluder_dir / "review.html").exists()
    check(
        "occluder_close_sample_and_overlay",
        occluder_result["condition_set"]["block_count"] == 576
        and front_occlusion_pixels > 1000
        and overlay_exists
        and contact_exists
        and html_exists
        and occluder_verify["integrity_ok"],
        {
            "block_count": occluder_result["condition_set"]["block_count"],
            "front_occlusion_pixels": front_occlusion_pixels,
            "violations": occluder_result["report"]["total_violations"],
            "overlay_exists": overlay_exists,
            "contact_exists": contact_exists,
            "html_exists": html_exists,
        },
    )

    # 5. Business error codes.
    missing_aspect = _error_case(lambda sample: sample["terrain"].__setitem__("aspect", None))
    def make_vegetation_out_of_bounds(sample: dict[str, Any]) -> None:
        entry = sample["vegetation"][0]
        entry.pop("bounds", None)
        entry.pop("shape", None)
        entry["x"] = 999.0
        entry["y"] = 2.0

    out_of_bounds = _error_case(make_vegetation_out_of_bounds)
    bad_camera = _error_case(lambda sample: sample["cameras"][0].__setitem__("intrinsic_matrix", [[1.0, 2.0], [3.0, 4.0]]))
    check("error_missing_aspect_code", missing_aspect["code"] == "LT-E1001", missing_aspect)
    check("error_vegetation_out_of_bounds_code", out_of_bounds["code"] == "LT-E1002", out_of_bounds)
    check("error_camera_dimension_code", bad_camera["code"] == "LT-E1003", bad_camera)

    elapsed = time.perf_counter() - started
    report = {
        "format": "garden-texture-acceptance-report/v1",
        "passed": all(item["passed"] for item in checks),
        "elapsed_seconds": round(elapsed, 3),
        "environment": env,
        "checks": checks,
        "artifacts": {
            "analytic_run": str(analytic_dir),
            "regular_sample": str(regular_sample_path),
            "regular_base_run": str(regular_base_dir),
            "modified_sample": str(modified_path),
            "incremental_run": str(incremental_dir),
            "full_modified_run": str(full_modified_dir),
            "occluder_sample": str(occluder_path),
            "occluder_run": str(occluder_dir),
        },
        "regular_summary": {
            "base_violations": regular_base["report"]["total_violations"],
            "incremental_comparison": comparison,
        },
        "occluder_summary": {
            "front_occlusion_pixels": front_occlusion_pixels,
            "violations": occluder_result["report"]["total_violations"],
        },
    }
    report_path = write_json(root / "acceptance_report.json", report)
    print(f"\n验收报告：{report_path}")
    print(f"总体结果：{'PASS' if report['passed'] else 'FAIL'}（{len(checks)} 项，{elapsed:.1f}s）")
    return report
