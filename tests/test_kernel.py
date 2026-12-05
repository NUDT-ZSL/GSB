from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from packaging_studio.config import KernelConfig
from packaging_studio.diagnostics import ISSUE_COLORS
from packaging_studio.generator import generate_case, generate_all_samples
from packaging_studio.geometry import build_geometry
from packaging_studio.pipeline import run_all, run_pipeline
from packaging_studio.saliency import compute_saliency
from packaging_studio.seams import find_dp_seam


@pytest.fixture(scope="module")
def config() -> KernelConfig:
    return KernelConfig.load()


@pytest.fixture(scope="module")
def full_run(config: KernelConfig) -> dict:
    return run_all(config)


def test_fixed_seed_output_is_reproducible() -> None:
    first = generate_case("edge_touch", 20261206)
    second = generate_case("edge_touch", 20261206)
    assert np.array_equal(first.pattern, second.pattern)
    assert json.dumps(first.spec, sort_keys=True, default=str) == json.dumps(
        second.spec, sort_keys=True, default=str
    )


def test_three_required_degenerate_layouts_exist() -> None:
    samples = generate_all_samples(20261206)
    assert set(samples) == {"cross_fold", "edge_touch", "corner_press"}
    kinds = {
        zone["kind"]
        for sample in samples.values()
        for zone in sample.spec["protection_zones"]
    }
    assert kinds == {"cross_fold", "edge_touch", "corner_press"}


def test_geometry_parsing_boundaries_and_zone_ownership(config: KernelConfig) -> None:
    samples = generate_all_samples(config.seed)
    expected_ownership = {
        "cross_fold": {"Z_CROSS": {"P_LEFT", "P_RIGHT"}},
        "edge_touch": {"Z_EDGE": {"P_TOP"}},
        "corner_press": {"Z_CORNER": {"P_LEFT", "P_TOP", "P_MAIN"}},
    }
    truth_centroids = {
        case_id: sample.spec["ground_truth"]["protection_centroid_truth"]
        for case_id, sample in samples.items()
    }
    for case_id, sample in samples.items():
        geometry = build_geometry(sample.spec)
        report = geometry.report
        assert report["all_fold_endpoints_inside"] is True
        assert len(report["panels"]) == len(sample.spec["panels"])
        for panel in report["panels"]:
            assert panel["boundary_pixel_count"] > 0
            assert len(panel["boundary_pixels"]) == panel["boundary_pixel_count"]
            assert set(panel["id"] for panel in report["panels"]) == {
                panel["id"] for panel in sample.spec["panels"]
            }
        for zone in report["protection_zones"]:
            owned = {item["panel_id"] for item in zone["assigned_panels"]}
            assert owned == expected_ownership[case_id][zone["id"]]
            truth = truth_centroids[case_id][zone["id"]]
            assert np.allclose(zone["centroid_unfolded"], truth, atol=1e-6)
        for fold in report["fold_lines"]:
            assert fold["all_endpoints_inside"] is True
            assert fold["length_px"] > 0


def test_saliency_strict_protection_dominance(config: KernelConfig) -> None:
    sample = generate_case("cross_fold", config.seed)
    geometry = build_geometry(sample.spec)
    saliency = compute_saliency(sample.pattern, geometry, config)
    assert saliency.saliency.shape == sample.pattern.shape[:2]
    assert saliency.stats["strict_dominance_guaranteed"] is True
    assert saliency.stats["strict_same_gradient_margin"] > 0
    assert np.all(np.isfinite(saliency.saliency))
    inside = saliency.stats["protection_inside"]
    outside = saliency.stats["protection_outside"]
    assert inside["count"] > 0 and outside["count"] > 0


def test_dp_seam_paths_are_valid_and_cost_trace_is_complete(full_run: dict) -> None:
    for case_id, case in full_run["cases"].items():
        result = case["result"]
        geometry = result.geometry
        for pid, record in result.seams["seams_by_panel"].items():
            for orientation in ("vertical", "horizontal"):
                seam = record[orientation]
                assert seam["status"] == "ok", (case_id, pid, orientation, seam.get("failure"))
                validation = seam["validation"]
                assert validation["valid"] is True
                assert validation["protection_crossings"] == 0
                assert validation["mask_violations"] == 0
                assert validation["transition_violations"] == 0
                path = seam["path"]
                assert len(path) == len(seam["cost_trace"])
                assert path == [item["coordinate"] for item in seam["cost_trace"]]
                assert np.isclose(
                    seam["cost_trace"][-1]["cumulative_cost"],
                    seam["total_cost"],
                    atol=1e-6,
                )
                for index, (x, y) in enumerate(path):
                    assert geometry.panel_masks[pid][y, x]
                    assert not geometry.protection_mask[y, x]
                    if index:
                        px, py = path[index - 1]
                        if orientation == "vertical":
                            assert y == py + 1 and abs(x - px) <= config_seam_transition(result)
                        else:
                            assert x == px + 1 and abs(y - py) <= config_seam_transition(result)
            selected = record["selected"]
            assert selected["status"] == "ok"
            assert record["primary_seam_id"] == f"{pid}:{record['primary_orientation']}"
        assert result.diagnostics["seam_safety"]["all_dp_paths_avoid_protection"] is True


def config_seam_transition(result) -> int:
    return result.config.seam_transition


def test_blocked_seam_returns_locatable_failure() -> None:
    height = width = 40
    face_mask = np.ones((height, width), dtype=bool)
    cost = np.zeros((height, width), dtype=np.float64)
    blocked = np.zeros((height, width), dtype=bool)
    blocked[20, :] = True
    seam = find_dp_seam("TEST_PANEL", "vertical", face_mask, cost, blocked, KernelConfig())
    assert seam["status"] == "failed"
    assert seam["path"] == []
    failure = seam["failure"]
    assert failure["code"] == "disconnected_path"
    assert "TEST_PANEL" in failure["reason"]
    location = failure["location"]
    assert location["first_unreachable_coordinate"] == 21
    assert location["bottlenecks"]
    assert location["bottlenecks"][0]["protected_cell_count"] >= width


def test_folding_mapping_matches_embedded_analytic_baseline(full_run: dict) -> None:
    for case_id, case in full_run["cases"].items():
        result = case["result"]
        verification = result.ground_truth_verification
        assert verification["all_passed"] is True, (case_id, verification)
        for check in verification["fold_mapping_baseline_checks"]:
            assert check["passed"] is True, check
            assert check["measured_vs_analytic_error_px"] <= result.config.center_tolerance_px
        for pid, panel_map in result.panel_maps.items():
            assert panel_map["pattern"].shape == (
                panel_map["target_height"], panel_map["target_width"], 3
            )
            for center in panel_map["protection_centers"]:
                assert center["within_tolerance"] is True, center


def test_phase_and_displacement_diagnostics_match_truth(full_run: dict) -> None:
    edge = full_run["cases"]["edge_touch"]["result"]
    phase_check = edge.ground_truth_verification["phase_truth_checks"][0]
    assert phase_check["passed"] is True
    assert phase_check["detected_global_shift_px"] == pytest.approx(14.0, abs=0.1)
    edge_phase_issues = [i for i in edge.diagnostics["issues"] if i["category"] == "phase_excess"]
    assert edge_phase_issues
    assert any(abs(i["region"]["measured_shift_px"] - 14.0) <= 2.0 for i in edge_phase_issues)

    corner = full_run["cases"]["corner_press"]["result"]
    displacement = [i for i in corner.diagnostics["issues"]
                    if i["category"] == "displacement_excess"]
    assert len(displacement) == 1
    assert displacement[0]["metric"]["key_to_protection_offset_norm_px"] > 12.0

    cross = full_run["cases"]["cross_fold"]["result"]
    assert cross.diagnostics["category_counts"]["phase_excess"] == 0

    expected_crossings = {
        "cross_fold": 1,
        "edge_touch": 1,
        "corner_press": 2,
    }
    for case_id, expected in expected_crossings.items():
        result = full_run["cases"][case_id]["result"]
        assert result.diagnostics["category_counts"]["protection_crossing"] == expected

    all_actions = {
        recommendation["type"]
        for case in full_run["cases"].values()
        for recommendation in case["result"].diagnostics["adjustment_menu"]
    }
    assert {"move_seam", "translate_pattern", "shrink_protection"} <= all_actions


def test_incremental_recompute_is_pixel_identical_to_full(full_run: dict) -> None:
    for case_id, case in full_run["cases"].items():
        assert case["event_verifications"]
        for verification in case["event_verifications"]:
            comparison = verification["comparison"]
            assert comparison["acceptance"] == "PASS", (case_id, verification)
            assert comparison["overall_pixel_and_structure_exact"] is True
            assert comparison["mismatches"] == []
            assert comparison["panel_comparison"]["total_pixel_diff_count"] == 0
            for panel, panel_check in comparison["panel_comparison"]["panels"].items():
                assert panel_check["image_exact"] is True, (case_id, panel, panel_check)
            for panel, seam_check in comparison["seam_comparison"]["panels"].items():
                assert seam_check["exact"] is True, (case_id, panel, seam_check)


def test_written_artifacts_exist_and_are_readable(full_run: dict, config: KernelConfig) -> None:
    for case_id, case in full_run["cases"].items():
        directory = Path(case["directory"])
        required = [
            "sample.json", "pattern.png", "geometry.json", "seams.json",
            "mapping.json", "diagnostics.json", "ground_truth_verification.json",
            "incremental_verification.json", "unfolded_overlay.png", "mapping_sheet.png",
            "saliency/saliency_heatmap.png",
                {
                    "cross_fold": "face_drafts/P_LEFT_pattern.png",
                    "edge_touch": "face_drafts/P_TOP_pattern.png",
                    "corner_press": "face_drafts/P_MAIN_pattern.png",
                }[case_id],
        ]
        for relative in required:
            path = directory / relative
            assert path.exists(), path
        with Image.open(directory / "unfolded_overlay.png") as image:
            assert image.width > 0 and image.height > 0
        report = json.loads((config.output_dir / "verification_report.json").read_text(encoding="utf-8"))
        assert report["overall_acceptance"] is True


def test_mismatch_attribution_locates_recomputation_step() -> None:
    from packaging_studio.incremental import attribute_mismatch

    scope = {"panels": ["P_MAIN"], "folds": ["F_C1"]}
    panel_comparison = {
        "panels": {
            "P_MAIN": {
                "image_exact": False,
                "pixel_diff_count": 17,
                "max_abs_diff": 8,
                "protection_center_records_exact": True,
            }
        }
    }
    seam_comparison = {"panels": {"P_MAIN": {"exact": True}}}
    mismatches = attribute_mismatch(scope, panel_comparison, seam_comparison, True)
    assert any(item["step"] == "fold_mapping_resample" for item in mismatches)
    assert any(item["outside_tolerance"] is True for item in mismatches)

    seam_comparison["panels"]["P_MAIN"]["exact"] = False
    mismatches = attribute_mismatch(scope, panel_comparison, seam_comparison, False)
    assert any(item["step"] == "dp_seam_search" for item in mismatches)
    assert any(item["step"] == "phase_and_diagnostic_refresh" for item in mismatches)


def test_gui_module_can_build_without_mainloop(config: KernelConfig) -> None:
    tkinter = pytest.importorskip("tkinter")
    import tkinter as tk
    from packaging_studio.gui import PackagingStudioGUI

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display is unavailable in this environment")
    root.withdraw()
    try:
        app = PackagingStudioGUI(root, config, initial_case="corner_press")
        root.update_idletasks()
        root.update()
        children = app.issue_tree.get_children()
        assert children
        app.issue_tree.selection_set(children[0])
        root.update()
        assert app.location_var.get()
    finally:
        root.destroy()
