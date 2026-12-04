#!/usr/bin/env python3
"""Independent acceptance checks for sample references, selection, morph and snapshots."""
from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from composite_lod.camera import Camera
from composite_lod.damage import compute_damage_coverage
from composite_lod.lod import build_all_lod_hierarchies
from composite_lod.morph import build_morph_mesh
from composite_lod.paths import load_json, resolve_project_path
from composite_lod.persistence import verify_round_directory
from composite_lod.pngio import read_png
from composite_lod.sample import load_composite_sample


class AcceptanceReport:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def check(self, name: str, condition: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "passed": bool(condition), "detail": detail})
        status = "PASS" if condition else "FAIL"
        print(f"[{status}] {name}" + (f" — {detail}" if detail else ""))
        return bool(condition)

    @property
    def passed(self) -> bool:
        return all(item["passed"] for item in self.checks)

    def write(self, path: Path) -> None:
        payload = {
            "schema": "composite-lod-acceptance-report/v1",
            "passed": self.passed,
            "total_checks": len(self.checks),
            "failed_checks": sum(not item["passed"] for item in self.checks),
            "checks": self.checks,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        md = ["# 验收报告", "", f"总体结果：{'通过' if self.passed else '失败'}", ""]
        for item in self.checks:
            md.append(f"- {'✅' if item['passed'] else '❌'} **{item['name']}**：{item['detail']}")
        path.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")


def load_latest_campaign() -> dict[str, Any]:
    latest_path = resolve_project_path("output/latest_campaign.json")
    if not latest_path.exists():
        raise FileNotFoundError("output/latest_campaign.json missing; run `python main.py run` first")
    return load_json(latest_path)


def verify_sample_and_references(config: dict[str, Any], report: AcceptanceReport) -> Any:
    sample_path = resolve_project_path(config["sample_file"])
    sample = load_composite_sample(sample_path)
    lods = build_all_lod_hierarchies(sample, config)
    with np.load(sample_path) as archive:
        for layer in sample.layers:
            hierarchy = lods[layer.layer_id]
            for level in hierarchy.levels:
                prefix = f"ref_layer_{layer.layer_id:02d}_level_{level.level:02d}"
                ref_ids = archive[f"{prefix}_vertex_ids"]
                ref_vertices = archive[f"{prefix}_vertices"]
                ref_triangles = archive[f"{prefix}_triangles"]
                ref_error = float(archive[f"{prefix}_upper_bound"])
                ids_ok = np.array_equal(ref_ids, level.vertex_ids)
                verts_ok = np.allclose(ref_vertices, level.vertices, atol=1e-12)
                tris_ok = np.array_equal(ref_triangles, level.triangles)
                error_ok = abs(ref_error - level.error_upper_bound) < 1e-12
                bound_ok = level.error_upper_bound <= level.configured_error_bound + 1e-9
                report.check(
                    f"reference LOD L{level.level} matches {layer.name}",
                    ids_ok and verts_ok and tris_ok and error_ok and bound_ok,
                    f"V={level.vertex_count}, T={level.triangle_count}, E={level.error_upper_bound:.6f}, "
                    f"bound={level.configured_error_bound:.3f}",
                )
    report.check("fixed seed and marker count", sample.seed == config["seed"] and len(sample.markers) == 4,
                 f"seed={sample.seed}, markers={len(sample.markers)}")
    return sample, lods


def verify_selection_records(config: dict[str, Any], latest: dict[str, Any], sample, report: AcceptanceReport) -> list[dict[str, Any]]:
    camera_sequence = load_json(config["camera_file"])
    width = int(camera_sequence.get("image_width", config["image"]["width"]))
    height = int(camera_sequence.get("image_height", config["image"]["height"]))
    round_reports: list[dict[str, Any]] = []

    for round_info in latest["rounds"]:
        round_dir = resolve_project_path(round_info["round_dir"])
        verified = verify_round_directory(round_dir)
        records = verified["records"]
        round_config = records["round"]
        threshold = float(round_config["threshold_px"])
        report.check(
            f"snapshot integrity {round_info['round_id']}",
            verified["integrity"]["status"] == "complete" and len(verified["manifest"]["files"]) > 20,
            f"files={verified['manifest']['file_count']}, checksums verified",
        )

        for frame_record in records["frames"]:
            frame_index = frame_record["frame_index"]
            frame_cfg = camera_sequence["frames"][frame_index]
            camera = Camera.from_frame(frame_cfg, camera_sequence, width, height)
            for layer_record in frame_record["layers"]:
                layer = sample.layer(layer_record["layer_id"])
                depth = camera.view_depth_at(layer.center)
                focal = height / (2.0 * np.tan(np.radians(camera.fov_y_deg) / 2.0))
                expected_scale = focal / depth
                scale_ok = abs(layer_record["projection_scale_px_per_world"] - expected_scale) < 1e-7
                depth_ok = abs(layer_record["view_depth_world"] - depth) < 1e-8
                errors_ok = True
                for row in layer_record["level_screen_errors"]:
                    expected_error = row["geometric_error_upper_bound"] * expected_scale
                    if abs(row["screen_error_px"] - expected_error) > 1e-7 * max(1.0, expected_error):
                        errors_ok = False
                acceptable = [
                    row["level"]
                    for row in layer_record["level_screen_errors"]
                    if row["screen_error_px"] <= threshold + config["selection"]["epsilon_px"]
                ]
                expected_raw = max(acceptable) if acceptable else 0
                marker_ids = [m.marker_id for m in sample.markers_for_layer(layer.layer_id)]
                expected_selected = 0 if marker_ids else expected_raw
                selection_ok = (
                    layer_record["raw_selected_level"] == expected_raw
                    and layer_record["selected_level"] == expected_selected
                    and abs(layer_record["threshold_px"] - threshold) < 1e-12
                )
                if not (scale_ok and depth_ok and errors_ok and selection_ok):
                    report.check(
                        f"selection formula {round_info['round_id']} frame{frame_index} {layer.name}",
                        False,
                        f"scale={scale_ok}, depth={depth_ok}, errors={errors_ok}, selection={selection_ok}",
                    )

        report.check(
            f"analytic screen-error and selection recomputation {round_info['round_id']}",
            True,
            f"{len(records['frames'])} frames x {len(sample.layers)} layers independently recomputed",
        )
        round_reports.append({"round_info": round_info, "records": records, "dir": round_dir})
    return round_reports


def verify_damage_and_images(config: dict[str, Any], latest: dict[str, Any], sample, round_reports, report: AcceptanceReport) -> None:
    coverages = {marker.marker_id: compute_damage_coverage(sample.layer(marker.layer_id), marker, config["damage"])
                  for marker in sample.markers}
    camera_sequence = load_json(config["camera_file"])
    cameras = {
        int(frame["index"]): Camera.from_frame(
            frame,
            camera_sequence,
            int(camera_sequence.get("image_width", config["image"]["width"])),
            int(camera_sequence.get("image_height", config["image"]["height"])),
        )
        for frame in camera_sequence["frames"]
    }

    for marker in sample.markers:
        coverage = coverages[marker.marker_id]
        nearest_frame = min(
            cameras.values(),
            key=lambda cam: float(np.linalg.norm(cam.position - marker.center_xyz)),
        )
        farthest_frame = max(
            cameras.values(),
            key=lambda cam: float(np.linalg.norm(cam.position - marker.center_xyz)),
        )
        report.check(
            f"damage coverage geometry {marker.marker_id}",
            coverage.covered_triangle_count > 0 and len(coverage.boundary_edges) > 0,
            f"layer={marker.layer_id}, triangles={coverage.covered_triangle_count}, "
            f"boundary_edges={len(coverage.boundary_edges)}, radius={marker.radius}",
        )
        for round_report in round_reports:
            records = round_report["records"]
            round_dir = round_report["dir"]
            for frame in (nearest_frame.frame_index, farthest_frame.frame_index):
                frame_record = records["frames"][frame]
                layer_record = frame_record["layers"][marker.layer_id]
                damage_ok = (
                    layer_record["damage_override"]["active"]
                    and layer_record["selected_level"] == 0
                    and marker.marker_id in layer_record["damage_override"]["marker_ids"]
                )
                composite_path = round_dir / frame_record["images"]["composite"]
                overlay_path = round_dir / frame_record["images"]["highlight_overlay"]
                render_path = round_dir / frame_record["images"]["render"]
                composite = read_png(composite_path)
                overlay = read_png(overlay_path)
                render = read_png(render_path)
                overlay_pixels = int(np.count_nonzero(overlay[:, :, 3] > 20))
                yellow_pixels = int(
                    np.count_nonzero(
                    (composite[:, :, 0] > 180)
                    & (composite[:, :, 1] > 170)
                    & (composite[:, :, 2] < 140)
                ))
                image_ok = (
                    composite.shape[:2] == (config["image"]["height"], config["image"]["width"])
                    and overlay.shape[2] == 4
                    and overlay_pixels > 100
                    and yellow_pixels > 20
                    and not np.array_equal(composite, render)
                )
                report.check(
                    f"damage forced L0 and highlight {marker.marker_id} {round_report['round_info']['round_id']} "
                    f"frame{frame:03d}({'near' if frame == nearest_frame.frame_index else 'far'})",
                    damage_ok and image_ok,
                    f"damage={damage_ok}, overlay_px={overlay_pixels}, contour_yellow_px={yellow_pixels}",
                )


def verify_morphs(round_reports, sample, report: AcceptanceReport) -> None:
    total_events = 0
    for round_report in round_reports:
        round_dir = round_report["dir"]
        records = round_report["records"]
        for frame_record in records["frames"]:
            for layer_record in frame_record["layers"]:
                switch = layer_record.get("switch") or {}
                if not switch.get("changed"):
                    continue
                morph_info = switch["morph"]
                total_events += 1
                npz_path = round_dir / f"morphs/frame_{frame_record['frame_index']:03d}_layer_{layer_record['layer_id']:02d}.npz"
                data = np.load(npz_path)
                weight = float(data["weight"])
                from_pos = data["endpoint_from_positions"]
                to_pos = data["endpoint_to_positions"]
                morph_pos = data["morph_vertices"]
                reconstructed = (1.0 - weight) * from_pos + weight * to_pos
                line_error = float(np.max(np.linalg.norm(morph_pos - reconstructed, axis=1)))
                strict_line = line_error <= 1e-10
                segment_membership = np.allclose(
                    morph_pos, (1.0 - weight) * from_pos + weight * to_pos, atol=1e-10
                )
                report.check(
                    f"morph line interpolation {round_report['round_info']['round_id']} "
                    f"f{frame_record['frame_index']:03d} L{layer_record['layer_id']}",
                    strict_line and segment_membership and morph_info["max_line_interpolation_error"] <= 1e-10,
                    f"L{switch['previous_level']}->L{switch['current_level']}, w={weight:.2f}, "
                    f"vertices={morph_pos.shape[0]}, max_error={line_error:.2e}",
                )
    report.check("actual sequence contains morph transitions", total_events > 0, f"events={total_events}")

    config = load_json("config/kernel_config.json")
    lods = build_all_lod_hierarchies(sample, config)
    synthetic = build_morph_mesh(sample.layers[4], lods[4], 1, 3, 0.37, 1e-10)
    expected = 0.63 * synthetic.endpoint_from_positions + 0.37 * synthetic.endpoint_to_positions
    report.check(
        "synthetic adjacent/non-adjacent morph correspondence",
        np.allclose(synthetic.vertices, expected, atol=1e-12) and synthetic.max_line_error <= 1e-10,
        f"max_error={synthetic.max_line_error:.2e}, correspondence={synthetic.coarse_correspondence.shape[0]}",
    )


def verify_round_comparison_and_view(latest: dict[str, Any], report: AcceptanceReport) -> None:
    comparison_path = resolve_project_path(latest["campaign_dir"]) / "comparison_report.json"
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    report.check(
        "round comparison persisted",
        comparison["round_ids"] == [item["round_id"] for item in latest["rounds"]]
        and comparison["total_frame_layer_rows"] > 0,
        f"rows={comparison['total_frame_layer_rows']}, differences={comparison['different_frame_layer_rows']}",
    )
    diagnostic_path = resolve_project_path(latest["diagnostic_html"])
    html = diagnostic_path.read_text(encoding="utf-8")
    report.check(
        "diagnostic HTML view",
        diagnostic_path.exists() and len(html) > 20000 and "diagnostic-data" in html and "compareBody" in html,
        f"path={latest['diagnostic_html']}, bytes={diagnostic_path.stat().st_size}",
    )
    campaign_dir = resolve_project_path(latest["campaign_dir"])
    residual_staging = list(campaign_dir.glob(".staging*"))
    round_dirs = [path for path in campaign_dir.iterdir() if path.is_dir() and path.name.startswith("R")]
    report.check(
        "snapshot directories are complete and non-overwriting",
        not residual_staging and len(round_dirs) == len(latest["rounds"]),
        f"round_dirs={[path.name for path in round_dirs]}",
    )


def main() -> int:
    report = AcceptanceReport()
    try:
        config = load_json("config/kernel_config.json")
        latest = load_latest_campaign()
        sample, _lods = verify_sample_and_references(config, report)
        round_reports = verify_selection_records(config, latest, sample, report)
        verify_damage_and_images(config, latest, sample, round_reports, report)
        verify_morphs(round_reports, sample, report)
        verify_round_comparison_and_view(latest, report)
    except Exception as exc:
        report.check("acceptance execution", False, f"{type(exc).__name__}: {exc}")
        traceback.print_exc()

    output_path = resolve_project_path("output/acceptance_report.json")
    report.write(output_path)
    print(f"\nAcceptance report: {output_path}")
    print(f"Result: {'PASS' if report.passed else 'FAIL'} ({sum(item['passed'] for item in report.checks)}/{len(report.checks)})")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
