from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Set

import numpy as np

from .attributes import build_component_table, transfer_support_attributes, assign_structure
from .config import PipelineConfig
from .diagnostics import build_diagnostic_items
from .field import build_cameras, build_ray_mesh, build_sdf_grid, trace_all_views
from .metrics import deviation_report, detect_structure_actions
from .reporting import write_run_outputs
from .voxel import (
    build_voxel_data,
    evaluate_voxel_normal_accuracy,
    restore_cached_layers,
    save_layer_artifacts,
)


def parse_layer_range(text: Optional[str]) -> Set[int]:
    if text is None or str(text).strip() == "":
        return set()
    layers: Set[int] = set()
    for part in str(text).split(","):
        part = part.strip()
        if not part:
            continue
        if ":" in part:
            start_text, end_text = part.split(":", 1)
            start, end = int(start_text), int(end_text)
            layers.update(range(min(start, end), max(start, end) + 1))
        else:
            layers.add(int(part))
    return layers


def run_pipeline(
    sample: Dict[str, Any],
    cfg: PipelineConfig,
    output_dir: Path | str | None = None,
    mode: str = "full",
    base_snapshot: Path | str | None = None,
    affected_layers: Optional[Set[int] | Sequence[int] | str] = None,
    write_files: bool = True,
) -> Dict[str, Any]:
    if isinstance(affected_layers, str):
        recompute_layers = parse_layer_range(affected_layers)
    elif affected_layers is None:
        recompute_layers = set()
    else:
        recompute_layers = set(int(value) for value in affected_layers)

    output_path = Path(output_dir) if output_dir is not None else None
    cache_dir = output_path / "layer_cache" if output_path is not None else None

    vox = build_voxel_data(sample, cfg)
    restored_layers: list[int] = []
    cache_signature = cfg.config_signature
    if mode == "incremental" and base_snapshot is not None:
        base_cache = Path(base_snapshot) / "layer_cache"
        restored_layers = restore_cached_layers(vox, base_cache, cache_signature, recompute_layers)

    normal_report = evaluate_voxel_normal_accuracy(vox, sample, cfg)
    if cache_dir is not None:
        save_layer_artifacts(cache_dir, vox, cache_signature)

    grid = build_sdf_grid(vox, sample, cfg)
    cameras = build_cameras(sample["bounds"][0], sample["bounds"][1], sample["cameras"], cfg)
    ray_bundle = trace_all_views(grid, cameras, cfg)
    mesh = build_ray_mesh(ray_bundle, cfg, cfg.layer_height)
    assign_structure(mesh, sample["primitives"])
    component_table = build_component_table(mesh)

    n_layers = int(sample["manifest"]["layer_count"])
    support_segments = sorted(
        {str(primitive["segment_id"]) for primitive in sample["primitives"] if primitive["role"] == "support"}
    )
    atlas_bundle = transfer_support_attributes(mesh, ray_bundle, cfg, n_layers, support_segments)
    deviation = deviation_report(mesh, cfg, n_layers)
    actions_report = detect_structure_actions(mesh, vox, sample, cfg)

    ray_summary = {
        "ray_count": ray_bundle["ray_count"],
        "hit_ray_count": ray_bundle["hit_ray_count"],
        "missed_ray_count": ray_bundle["missed_ray_count"],
        "truncated_ray_count": ray_bundle["truncated_ray_count"],
        "mean_steps": ray_bundle["mean_steps"],
        "max_steps": int(max(int(np.max(view_map["steps"])) for view_map in ray_bundle["maps"])),
    }

    result: Dict[str, Any] = {
        "cfg": cfg.to_dict(),
        "cfg_object": cfg,
        "sample_manifest": sample["manifest"],
        "mesh": mesh,
        "vox": vox,
        "ray_rows": ray_bundle["rows"],
        "ray_summary": ray_summary,
        "component_table": component_table,
        "atlas_bundle": atlas_bundle,
        "deviation": deviation,
        "actions_report": actions_report,
        "normal_report": normal_report,
        "sparse_layers": list(vox.sparse_layers),
        "flip_regions": list(vox.flip_regions),
        "incremental": {
            "mode": mode,
            "base_snapshot": str(base_snapshot) if base_snapshot is not None else None,
            "recompute_layers": sorted(recompute_layers),
            "restored_cache_layers": restored_layers,
            "cache_signature": cache_signature,
        },
    }
    result["diagnostic_items"] = build_diagnostic_items(result)
    if output_path is not None and write_files:
        write_run_outputs(output_path, result, result["diagnostic_items"])
    return result
