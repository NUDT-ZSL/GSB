"""Acceptance checks for convergence, attribution, and incremental equality."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .attribution import connected_components
from .errors import E_SCENE_HASH_MISMATCH, E_INPUT_MISSING, BusinessError
from .generation import generate_scene, replace_scene_lights, save_scene
from .pipeline import diagnose_scene, incremental_light_update
from .storage import load_snapshot, write_json


def _check(check_id: str, description: str, passed: bool, evidence: dict[str, Any]) -> dict[str, Any]:
    return {
        "check_id": check_id,
        "description": description,
        "passed": bool(passed),
        "evidence": evidence,
    }


def run_verification(
    output_root: str | Path,
    seed: int = 20261206,
    width: int = 64,
    height: int = 64,
    mesh_grid_n: int = 49,
    view_index: int = 0,
    light_index: int = 5,
    delta: tuple[float, float, float] = (0.05, 0.0, 0.0),
    intensity_delta: float = 0.08,
) -> dict[str, Any]:
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)

    scene = generate_scene(
        seed=seed,
        width=width,
        height=height,
        mesh_grid_n=mesh_grid_n,
        defect_count=3,
    )
    scene_path = save_scene(scene, output_root / "scene.npz")
    repeat = generate_scene(
        seed=seed,
        width=width,
        height=height,
        mesh_grid_n=mesh_grid_n,
        defect_count=3,
    )
    deterministic = (
        scene.geometry_hash == repeat.geometry_hash
        and scene.scene_hash == repeat.scene_hash
        and np.array_equal(
            scene.arrays["reference_irradiance"], repeat.arrays["reference_irradiance"]
        )
    )
    checks: list[dict[str, Any]] = [
        _check(
            "deterministic_generation",
            "fixed integer seed reproduces geometry, light set, and analytic reference",
            deterministic,
            {
                "seed": seed,
                "geometry_hash": scene.geometry_hash,
                "scene_hash": scene.scene_hash,
                "scene_path": str(scene_path),
            },
        )
    ]

    full_report = diagnose_scene(scene, view_index, output_root, store_initial_directions=True)
    convergence = full_report["convergence"]
    sampling = full_report["sampling"]
    checks.append(
        _check(
            "normal_field_and_sampling",
            "per-pixel interpolated normals, normal-difference statistics, variance, standard error, and sample counts are present",
            bool(full_report["normal_field"]["normal_difference_magnitude"]["max"] > 0.0)
            and sampling["sampling_insufficient_pixels"] > 0
            and sampling["resampled_pixels"] > 0,
            {
                "normal_diff": full_report["normal_field"]["normal_difference_magnitude"],
                "sampling": sampling,
            },
        )
    )
    checks.append(
        _check(
            "analytic_convergence",
            "resampled irradiance is compared with the analytic per-pixel reference and tolerance is reported",
            convergence["converged_fraction"] >= 0.99
            and convergence["mean_absolute_error"] <= 0.01,
            {
                "converged_pixels": convergence["converged_pixels"],
                "valid_pixels": convergence["valid_pixels"],
                "converged_fraction": convergence["converged_fraction"],
                "mean_absolute_error": convergence["mean_absolute_error"],
                "rms_error": convergence["rms_error"],
                "max_absolute_error": convergence["max_absolute_error"],
                "unconverged_pixel_count": convergence["unconverged_pixel_count"],
                "tolerance": convergence["tolerance"],
            },
        )
    )

    known_aberration_components = connected_components(
        scene.arrays["known_aberration_mask"][view_index], min_pixels=1
    )
    true_regions = full_report["attribution"]["true_aberration_regions"]
    peak_covered = []
    for component in known_aberration_components:
        ys, xs = component[:, 0], component[:, 1]
        peak_covered.append(
            any(
                int(xs.min()) <= region["bbox_xy"][2]
                and int(xs.max()) >= region["bbox_xy"][0]
                and int(ys.min()) <= region["bbox_xy"][3]
                and int(ys.max()) >= region["bbox_xy"][1]
                for region in true_regions
            )
        )
    noise_region_pixels = np.zeros_like(scene.arrays["known_noise_mask"][view_index], dtype=bool)
    for region in full_report["attribution"]["sampling_noise_regions"]:
        x0, y0, x1, y1 = region["bbox_xy"]
        noise_region_pixels[y0 : y1 + 1, x0 : x1 + 1] = True
    noise_overlap = float(
        np.mean(noise_region_pixels[scene.arrays["known_noise_mask"][view_index]])
    )
    checks.append(
        _check(
            "aberration_attribution",
            "constructed true aberration spots are detected as true_aberration; constructed low-sample zones are attributed as sampling_noise",
            bool(true_regions)
            and bool(known_aberration_components)
            and all(peak_covered)
            and noise_overlap >= 0.5,
            {
                "known_aberration_components": len(known_aberration_components),
                "true_aberration_regions": len(true_regions),
                "component_peak_coverage": peak_covered,
                "known_noise_zone_coverage_by_noise_regions": noise_overlap,
                "attribution_summary": full_report["attribution"]["summary"],
            },
        )
    )

    moved_scene = replace_scene_lights(
        scene,
        scene.lights.changed(
            light_index,
            delta=delta,
            intensity_delta=intensity_delta,
        ),
    )
    moved_path = save_scene(moved_scene, output_root / "scene_moved.npz")
    incremental = incremental_light_update(
        moved_scene,
        view_index,
        full_report["snapshot"]["snapshot_npz"],
        output_root,
        light_index=light_index,
        run_full_check=True,
    )
    local_full = incremental["incremental_update"]["local_vs_full"]
    checks.append(
        _check(
            "incremental_pixel_consistency",
            "single-light update recomputes only affected pixels and merges results; local result matches full recompute pixel by pixel",
            bool(local_full["exact_pixel_consistency"])
            and local_full["pixel_mismatch_count"] == 0
            and local_full["first_difference_xy"] is None,
            {
                **local_full,
                "affected_pixels": incremental["incremental_update"]["affected_pixels"],
                "moved_scene_path": str(moved_path),
            },
        )
    )

    try:
        load_snapshot(
            full_report["snapshot"]["snapshot_npz"],
            expected_geometry_hash="0" * 64,
            expected_view_index=view_index,
        )
        incompatible_error_code = None
    except BusinessError as exc:
        incompatible_error_code = exc.code
    try:
        load_snapshot(output_root / "snapshots" / "does_not_exist" / "snapshot.npz")
        missing_error_code = None
    except BusinessError as exc:
        missing_error_code = exc.code
    checks.append(
        _check(
            "business_error_codes",
            "missing and incompatible snapshot inputs return explicit business error codes",
            incompatible_error_code == E_SCENE_HASH_MISMATCH
            and missing_error_code == E_INPUT_MISSING,
            {
                "incompatible_snapshot_code": incompatible_error_code,
                "missing_snapshot_code": missing_error_code,
            },
        )
    )

    passed = all(item["passed"] for item in checks)
    verification = {
        "schema_version": "1.0",
        "status": "passed" if passed else "failed",
        "passed": passed,
        "seed": seed,
        "scene": {
            "scene_path": str(scene_path),
            "moved_scene_path": str(moved_path),
            "geometry_hash": scene.geometry_hash,
            "scene_hash": scene.scene_hash,
            "moved_scene_hash": moved_scene.scene_hash,
        },
        "view_index": view_index,
        "light_change": {
            "light_index": light_index,
            "light_id": scene.lights.ids[light_index],
            "delta": list(delta),
            "intensity_delta": intensity_delta,
        },
        "checks": checks,
        "reports": {
            "full": full_report["report_path"],
            "incremental": incremental["report_path"],
            "verification": str(output_root / "verification.json"),
            "diagnostics": full_report["diagnostics"],
            "incremental_diagnostics": incremental["diagnostics"],
        },
    }
    write_json(output_root / "verification.json", verification)
    return verification
