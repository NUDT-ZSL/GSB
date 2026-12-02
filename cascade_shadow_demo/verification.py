"""Deterministic acceptance checks for incremental rerendering and snapshots."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .cache import CascadeCache
from .config import AppConfig, apply_overrides, config_from_dict, config_to_dict, load_config
from .io_utils import ensure_dir, write_json
from .pipeline import run_pipeline
from .scene import build_scene
from .snapshot import SnapshotStore


def _base_incremental_config(seed: int) -> AppConfig:
    return config_from_dict(
        {
            "seed": seed,
            "frame_index": "key",
            "output_dir": "outputs/verification/base",
            "save_snapshot": False,
            "render": {
                "width": 320,
                "height": 240,
                "pcf_taps": 8,
                "pcf_radius_world": 0.020,
            },
            "light": {"normal_bias": 0.025, "bias": 0.0012},
            "cascades": {
                "count": 4,
                "min_resolution": 128,
                "max_resolution": 1024,
                "resolution_step": 1,
                "budget_mode": "per_level",
                "level_budget_pixels": [262144, 147456, 65536, 16384],
                "transition_width": 0.30,
            },
            "seams": {"luminance_tolerance": 0.08, "stripe_tolerance": 0.12},
        }
    )


def verify_incremental(seed: int = 20261203, workdir: str | Path = "outputs/verification") -> dict[str, Any]:
    root = ensure_dir(workdir)
    for name in ("base", "incremental", "full_changed", "transition_only", "full_transition"):
        path = root / name
        if path.exists():
            shutil.rmtree(path)

    base_config = _base_incremental_config(seed)
    scene = build_scene(seed)
    base_cache = CascadeCache()
    base = run_pipeline(
        base_config,
        scene=scene,
        output_dir=root / "base",
        cache=base_cache,
        save_snapshot=False,
        write_scene_input=False,
    )

    changed_dict = config_to_dict(base_config)
    changed_dict["cascades"]["level_budget_pixels"][1] = 262144
    changed_dict["cascades"]["transition_width"] = 0.55
    changed_config = config_from_dict(changed_dict)
    incremental = run_pipeline(
        changed_config,
        scene=scene,
        output_dir=root / "incremental",
        cache=base_cache,
        save_snapshot=False,
        write_scene_input=False,
    )
    full_changed = run_pipeline(
        changed_config,
        scene=build_scene(seed),
        output_dir=root / "full_changed",
        cache=CascadeCache(),
        save_snapshot=False,
        write_scene_input=False,
    )

    shadow_diff = float(np.max(np.abs(incremental.final_shadow - full_changed.final_shadow)))
    shadow_mean_diff = float(np.mean(np.abs(incremental.final_shadow - full_changed.final_shadow)))
    rgb_diff = int(np.max(np.abs(incremental.final_rgb.astype(np.int16) - full_changed.final_rgb.astype(np.int16))))
    weight_diff = float(np.max(np.abs(incremental.weights - full_changed.weights)))
    depth_diffs = []
    depth_inf_matches = []
    for inc_light, full_light in zip(incremental.light_cascades, full_changed.light_cascades):
        inc_depth = inc_light.depth_map.astype(np.float64)
        full_depth = full_light.depth_map.astype(np.float64)
        both_finite = np.isfinite(inc_depth) & np.isfinite(full_depth)
        depth_diffs.append(
            float(np.max(np.abs(inc_depth[both_finite] - full_depth[both_finite])))
            if np.any(both_finite)
            else 0.0
        )
        depth_inf_matches.append(bool(np.array_equal(np.isfinite(inc_depth), np.isfinite(full_depth))))

    transition_dict = config_to_dict(changed_config)
    transition_dict["cascades"]["transition_width"] = 0.72
    transition_config = config_from_dict(transition_dict)
    transition_only = run_pipeline(
        transition_config,
        scene=scene,
        output_dir=root / "transition_only",
        cache=base_cache,
        save_snapshot=False,
        write_scene_input=False,
    )
    full_transition = run_pipeline(
        transition_config,
        scene=build_scene(seed),
        output_dir=root / "full_transition",
        cache=CascadeCache(),
        save_snapshot=False,
        write_scene_input=False,
    )
    transition_shadow_diff = float(
        np.max(np.abs(transition_only.final_shadow - full_transition.final_shadow))
    )

    tolerance = 1e-6
    report = {
        "seed": seed,
        "declared_pixel_tolerance": tolerance,
        "budget_change": {
            "cascade_id": 1,
            "base_budget_pixels": 147456,
            "changed_budget_pixels": 262144,
            "base_resolution": 384,
            "changed_resolution": 512,
            "transition_width_base": 0.30,
            "transition_width_changed": 0.55,
        },
        "budget_incremental_cache": incremental.run_cache_stats,
        "transition_incremental_cache": transition_only.run_cache_stats,
        "budget_full_recompute": full_changed.run_cache_stats,
        "comparison": {
            "final_shadow_max_abs_diff": shadow_diff,
            "final_shadow_mean_abs_diff": shadow_mean_diff,
            "final_rgb_max_int_diff": rgb_diff,
            "weights_max_abs_diff": weight_diff,
            "depth_map_max_abs_diff_by_cascade": depth_diffs,
            "depth_finite_pattern_match_by_cascade": depth_inf_matches,
            "passes_within_tolerance": bool(shadow_diff <= tolerance and rgb_diff == 0 and weight_diff <= tolerance),
        },
        "transition_width_comparison": {
            "final_shadow_max_abs_diff": transition_shadow_diff,
            "passes_within_tolerance": bool(transition_shadow_diff <= tolerance),
        },
        "seam_all_pass": incremental.report["seam_summary"]["all_pass"],
        "seam_violations": incremental.report["seam_summary"]["violations"],
        "output_dir": str(root),
    }
    write_json(root / "incremental_check.json", report)
    return report


def verify_snapshot_roundtrip(seed: int = 20261203, workdir: str | Path = "outputs/snapshot_check") -> dict[str, Any]:
    root = ensure_dir(workdir)
    store_root = root / "snapshots"
    if store_root.exists():
        shutil.rmtree(store_root)
    store = SnapshotStore(store_root)
    config = _base_incremental_config(seed)
    config.snapshot_store = str(store_root)
    first = run_pipeline(
        config,
        output_dir=root / "run1",
        cache=CascadeCache(),
        snapshot_store=store,
        save_snapshot=True,
        write_scene_input=False,
    )
    second = run_pipeline(
        config,
        output_dir=root / "run2_same_config",
        cache=CascadeCache(),
        snapshot_store=store,
        save_snapshot=True,
        write_scene_input=False,
    )
    changed = config_from_dict(config_to_dict(config))
    changed.cascades.transition_width = 0.61
    third = run_pipeline(
        changed,
        output_dir=root / "run3_changed",
        cache=CascadeCache(),
        snapshot_store=store,
        save_snapshot=True,
        write_scene_input=False,
    )
    versions = store.list_versions()
    rollback_dir = root / "rollback_v0001"
    store.rollback("v0001", rollback_dir)
    split_rows = (rollback_dir / "split_table.csv").read_text(encoding="utf-8")
    seam_payload = json.loads((rollback_dir / "seam_metrics.json").read_text(encoding="utf-8"))
    report = {
        "version_count": len(versions),
        "version_ids": [item["version_id"] for item in versions],
        "first_version": first.snapshot_version,
        "second_same_config_version": second.snapshot_version,
        "third_changed_version": third.snapshot_version,
        "same_config_deduplicated": first.snapshot_version == second.snapshot_version,
        "changed_config_new_version": third.snapshot_version != first.snapshot_version,
        "rollback_split_table_has_rows": "cascade_id" in split_rows and "0" in split_rows,
        "rollback_seam_metric_count": len(seam_payload.get("metrics", [])),
        "rollback_dir": str(rollback_dir),
        "passes": (
            len(versions) == 2
            and first.snapshot_version == second.snapshot_version == "v0001"
            and third.snapshot_version == "v0002"
            and "cascade_id" in split_rows
            and len(seam_payload.get("metrics", [])) == 3
        ),
    }
    write_json(root / "snapshot_check.json", report)
    return report
