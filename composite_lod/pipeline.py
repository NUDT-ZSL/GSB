from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .camera import Camera
from .damage import compute_all_damage_coverage
from .diagnostics import write_diagnostic_html
from .lod import build_all_lod_hierarchies
from .morph import build_morph_mesh
from .paths import load_json, resolve_project_path, write_json_atomic
from .persistence import (
    RoundSnapshotWriter,
    atomic_write_json,
    now_utc_iso,
    relative_to_project,
)
from .render import (
    RenderMesh,
    composite_overlay,
    grid_edge_pairs,
    mesh_from_lod_level,
    render_damage_overlay,
    render_scene,
)
from .reporting import (
    build_comparison,
    comparison_csv,
    comparison_markdown,
    compute_round_statistics,
    records_to_csv,
    render_round_markdown,
)
from .sample import load_composite_sample
from .sample_build import generate_and_save_sample
from .selection import apply_damage_override, evaluate_layer_screen_errors


def stack_rgba_overlays(overlays: list[np.ndarray]) -> np.ndarray:
    if not overlays:
        raise ValueError("at least one overlay is required")
    combined = np.zeros_like(overlays[0])
    for overlay in overlays:
        src_alpha = overlay[:, :, 3:4].astype(np.float64) / 255.0
        dst_alpha = combined[:, :, 3:4].astype(np.float64) / 255.0
        out_alpha = src_alpha + dst_alpha * (1.0 - src_alpha)
        src_rgb = overlay[:, :, :3].astype(np.float64)
        dst_rgb = combined[:, :, :3].astype(np.float64)
        safe_alpha = np.maximum(out_alpha, 1e-12)
        out_rgb = (
            src_rgb * src_alpha
            + dst_rgb * dst_alpha * (1.0 - src_alpha)
        ) / safe_alpha
        combined[:, :, :3] = np.clip(np.round(out_rgb), 0, 255).astype(np.uint8)
        combined[:, :, 3] = np.clip(np.round(out_alpha[:, :, 0] * 255), 0, 255).astype(np.uint8)
    return combined


def load_or_build_sample(config: dict[str, Any]):
    sample_path = resolve_project_path(config["sample_file"])
    if sample_path.exists():
        sample = load_composite_sample(sample_path)
        lod_hierarchies = build_all_lod_hierarchies(sample, config)
        return sample, lod_hierarchies, sample_path, False
    sample, lod_hierarchies, path = generate_and_save_sample(config)
    return sample, lod_hierarchies, path, True


def build_cameras(config: dict[str, Any], sequence: dict[str, Any]) -> list[Camera]:
    width = int(sequence.get("image_width", config["image"]["width"]))
    height = int(sequence.get("image_height", config["image"]["height"]))
    return [
        Camera.from_frame(frame, sequence, width, height)
        for frame in sequence["frames"]
    ]


def render_frame_overlays(
    cameras: list[Camera],
    sample,
    coverages: dict[str, Any],
    config: dict[str, Any],
) -> list[np.ndarray]:
    overlays_by_frame: list[np.ndarray] = []
    for camera in cameras:
        marker_overlays = [
            render_damage_overlay(
                camera,
                sample.layer(marker.layer_id),
                marker,
                coverages[marker.marker_id],
                config["damage"],
            )
            for marker in sample.markers
        ]
        overlays_by_frame.append(stack_rgba_overlays(marker_overlays))
    return overlays_by_frame


def run_round(
    round_config: dict[str, Any],
    config: dict[str, Any],
    cameras: list[Camera],
    frame_overlays: list[np.ndarray],
    sample,
    lod_hierarchies,
    coverages: dict[str, Any],
    campaign_dir: Path,
) -> dict[str, Any]:
    writer = RoundSnapshotWriter(campaign_dir, round_config)
    try:
        frames_records: list[dict[str, Any]] = []
        previous_levels: dict[int, int | None] = {layer.layer_id: None for layer in sample.layers}

        for camera in cameras:
            frame_index = camera.frame_index
            layer_records: list[dict[str, Any]] = []
            render_meshes: list[RenderMesh] = []

            for layer in sample.layers:
                layer_lod = lod_hierarchies[layer.layer_id]
                selection = evaluate_layer_screen_errors(
                    layer,
                    layer_lod,
                    camera,
                    float(round_config["threshold_px"]),
                    float(config["selection"].get("epsilon_px", 1e-9)),
                )
                marker_records = [
                    coverages[marker.marker_id].to_record()
                    for marker in sample.markers_for_layer(layer.layer_id)
                ]
                apply_damage_override(selection, marker_records)
                current_level = int(selection["selected_level"])
                previous_level = previous_levels[layer.layer_id]
                switch_record: dict[str, Any] | None = None

                morph_mesh = None
                if previous_level is not None and previous_level != current_level:
                    if config.get("morph", {}).get("enabled", True):
                        weight = float(
                            round_config.get("morph_weight", config["morph"].get("default_weight", 0.5))
                        )
                        morph_mesh = build_morph_mesh(
                            layer,
                            layer_lod,
                            previous_level,
                            current_level,
                            weight,
                            float(config["morph"].get("line_tolerance", 1e-10)),
                        )
                        morph_record = morph_mesh.to_record()
                        writer.write_npz(
                            f"morphs/frame_{frame_index:03d}_layer_{layer.layer_id:02d}.npz",
                            morph_vertices=morph_mesh.vertices,
                            morph_normals=morph_mesh.normals,
                            endpoint_from_positions=morph_mesh.endpoint_from_positions,
                            endpoint_to_positions=morph_mesh.endpoint_to_positions,
                            correspondence=morph_mesh.coarse_correspondence,
                            triangles=morph_mesh.triangles,
                            weight=np.asarray(morph_mesh.weight, dtype=np.float64),
                        )
                        topology_level = layer_lod.get(morph_mesh.topology_level)
                        render_meshes.append(
                            RenderMesh(
                                name=f"{layer.name}-morph",
                                vertices=morph_mesh.vertices,
                                normals=morph_mesh.normals,
                                triangles=morph_mesh.triangles,
                                color=layer.color,
                                grid_edge_pairs=grid_edge_pairs(topology_level.coarse_grid_size),
                            )
                        )
                        switch_record = {
                            "changed": True,
                            "initial": False,
                            "previous_level": previous_level,
                            "current_level": current_level,
                            "morph": morph_record,
                        }
                    else:
                        render_meshes.append(mesh_from_lod_level(layer, layer_lod.get(current_level)))
                        switch_record = {
                            "changed": True,
                            "initial": False,
                            "previous_level": previous_level,
                            "current_level": current_level,
                            "morph": None,
                        }
                else:
                    render_meshes.append(mesh_from_lod_level(layer, layer_lod.get(current_level)))
                    switch_record = {
                        "changed": False,
                        "initial": previous_level is None,
                        "previous_level": previous_level,
                        "current_level": current_level,
                        "morph": None,
                    }

                previous_levels[layer.layer_id] = current_level
                selection["switch"] = switch_record
                layer_records.append(selection)

            base_rgb, _depth_buffer = render_scene(camera, render_meshes, config["image"])
            overlay_rgba = frame_overlays[frame_index]
            composite_rgb = composite_overlay(base_rgb, overlay_rgba)

            render_rel = f"renders/frame_{frame_index:03d}.png"
            highlight_rel = f"highlights/frame_{frame_index:03d}.png"
            composite_rel = f"composites/frame_{frame_index:03d}.png"
            writer.write_png(render_rel, base_rgb)
            writer.write_png(highlight_rel, overlay_rgba)
            writer.write_png(composite_rel, composite_rgb)

            frames_records.append(
                {
                    "frame_index": frame_index,
                    "name": camera.name,
                    "camera": {
                        "position": camera.position.tolist(),
                        "target": camera.target.tolist(),
                        "fov_y_deg": camera.fov_y_deg,
                        "width": camera.width,
                        "height": camera.height,
                        "near": camera.near,
                        "far": camera.far,
                        "focus_marker": camera.focus_marker,
                    },
                    "images": {
                        "render": render_rel,
                        "highlight_overlay": highlight_rel,
                        "composite": composite_rel,
                    },
                    "layers": layer_records,
                }
            )

        statistics = compute_round_statistics(round_config, frames_records)
        records_payload = {
            "schema": "composite-lod-selection-records/v1",
            "generated_at_utc": now_utc_iso(),
            "seed": int(config.get("seed", 0)),
            "round": round_config,
            "threshold_px": float(round_config["threshold_px"]),
            "frame_count": len(frames_records),
            "frames": frames_records,
        }
        writer.write_json("selection_records.json", records_payload)
        writer.write_json("frame_statistics.json", statistics)
        writer.write_text("selection_report.csv", records_to_csv(round_config, frames_records))
        writer.write_text(
            "selection_report.md",
            render_round_markdown(round_config, frames_records, statistics),
        )
        lod_report = {
            "schema": "composite-lod-hierarchy-report/v1",
            "layers": [
                {
                    "layer_id": hierarchy.layer_id,
                    "layer_name": hierarchy.layer_name,
                    "levels": hierarchy.records(
                        len(sample.layers[hierarchy.layer_id].vertices),
                        len(sample.layers[hierarchy.layer_id].triangles),
                    ),
                }
                for hierarchy in lod_hierarchies
            ],
        }
        writer.write_json("lod_hierarchy_report.json", lod_report)

        final_dir = writer.finalize(
            extra_manifest={
                "frame_count": len(frames_records),
                "layer_count": len(sample.layers),
                "switch_count": statistics["switch_count"],
                "damage_forced_layer_frame_count": statistics["damage_forced_layer_frame_count"],
            }
        )
        return {
            "round_config": round_config,
            "frames": frames_records,
            "stats": statistics,
            "round_dir": final_dir,
            "records_path": final_dir / "selection_records.json",
        }
    except Exception:
        writer.discard()
        raise


def run_campaign(config: dict[str, Any] | None = None, config_path: str | Path | None = None) -> dict[str, Any]:
    if config is None:
        config = load_json(config_path or "config/kernel_config.json")
    rounds_config = load_json(config["rounds_file"])
    camera_sequence = load_json(config["camera_file"])
    sample, lod_hierarchies, sample_path, sample_was_generated = load_or_build_sample(config)
    coverages = compute_all_damage_coverage(sample, config)
    cameras = build_cameras(config, camera_sequence)
    frame_overlays = render_frame_overlays(cameras, sample, coverages, config)

    campaign_id = datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%SZ") + "_" + uuid.uuid4().hex[:6]
    campaign_dir = resolve_project_path(config["campaign_root"]) / campaign_id
    campaign_dir.mkdir(parents=True, exist_ok=False)

    round_results: list[dict[str, Any]] = []
    for round_config in rounds_config["rounds"]:
        result = run_round(
            round_config,
            config,
            cameras,
            frame_overlays,
            sample,
            lod_hierarchies,
            coverages,
            campaign_dir,
        )
        round_results.append(result)
        print(
            f"[round] {round_config['round_id']}: threshold={round_config['threshold_px']:.2f}px "
            f"switches={result['stats']['switch_count']} snapshot={relative_to_project(result['round_dir'])}"
        )

    comparison = build_comparison(round_results)
    atomic_write_json(campaign_dir / "comparison_report.json", comparison)
    (campaign_dir / "comparison_report.md").write_text(comparison_markdown(comparison), encoding="utf-8")
    (campaign_dir / "comparison_report.csv").write_text(comparison_csv(comparison), encoding="utf-8")

    diagnostic_data = {
        "schema": "composite-lod-diagnostic-data/v1",
        "campaign_id": campaign_id,
        "campaign_dir": relative_to_project(campaign_dir),
        "sample_file": config["sample_file"],
        "sample_was_generated": sample_was_generated,
        "web_prefix": f"campaigns/{campaign_id}",
        "frames": [{"index": camera.frame_index, "name": camera.name} for camera in cameras],
        "rounds": [
            {
                "round_id": result["round_config"]["round_id"],
                "label": result["round_config"].get("label", result["round_config"]["round_id"]),
                "threshold_px": float(result["round_config"]["threshold_px"]),
                "round_dir": relative_to_project(result["round_dir"]),
                "frames": result["frames"],
                "stats": result["stats"],
            }
            for result in round_results
        ],
        "comparison": comparison,
    }
    diagnostic_path = resolve_project_path(config["diagnostic_html"])
    write_diagnostic_html(diagnostic_path, diagnostic_data)
    latest_payload = {
        "schema": "composite-lod-latest-campaign/v1",
        "updated_at_utc": now_utc_iso(),
        "campaign_id": campaign_id,
        "campaign_dir": relative_to_project(campaign_dir),
        "diagnostic_html": config["diagnostic_html"],
        "comparison_markdown": relative_to_project(campaign_dir / "comparison_report.md"),
        "rounds": [
            {
                "round_id": result["round_config"]["round_id"],
                "label": result["round_config"].get("label", result["round_config"]["round_id"]),
                "threshold_px": float(result["round_config"]["threshold_px"]),
                "round_dir": relative_to_project(result["round_dir"]),
                "records": relative_to_project(result["records_path"]),
            }
            for result in round_results
        ],
    }
    write_json_atomic(resolve_project_path(config["latest_campaign_file"]), latest_payload)
    atomic_write_json(resolve_project_path("output/latest_comparison.json"), comparison)
    (resolve_project_path("output/comparison_report.md")).write_text(
        comparison_markdown(comparison), encoding="utf-8"
    )

    print(f"[campaign] {relative_to_project(campaign_dir)}")
    print(f"[diagnostic] {config['diagnostic_html']}")
    return {
        "campaign_dir": campaign_dir,
        "campaign_id": campaign_id,
        "round_results": round_results,
        "comparison": comparison,
        "diagnostic_path": diagnostic_path,
    }
