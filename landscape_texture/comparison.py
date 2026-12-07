from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .schema import read_json


def count_different_pixels(left: np.ndarray, right: np.ndarray) -> int:
    left_array = np.asarray(left)
    right_array = np.asarray(right)
    if left_array.shape != right_array.shape:
        return -1
    if left_array.ndim == 3:
        return int(np.any(left_array != right_array, axis=-1).sum())
    return int(np.count_nonzero(left_array != right_array))


def _compare_npy_files(dir_a: Path, dir_b: Path, relative_paths: list[str]) -> dict[str, Any]:
    results: dict[str, Any] = {}
    total = 0
    for relative in relative_paths:
        path_a = dir_a / relative
        path_b = dir_b / relative
        if not path_a.exists() or not path_b.exists():
            results[relative] = {"status": "missing", "mismatch_pixels": -1}
            continue
        left = np.load(path_a)
        right = np.load(path_b)
        mismatch = count_different_pixels(left, right)
        results[relative] = {"shape_a": list(left.shape), "shape_b": list(right.shape), "mismatch_pixels": mismatch, "exact": mismatch == 0}
        if mismatch > 0:
            total += mismatch
    return {"artifacts": results, "mismatch_pixel_total": total}


def compare_run_directories(
    incremental_dir: str | Path,
    full_dir: str | Path,
    affected_block_ids: list[str] | None = None,
) -> dict[str, Any]:
    root_a = Path(incremental_dir)
    root_b = Path(full_dir)
    affected = set(affected_block_ids or [])

    core_paths = [
        "condition_vectors.npy",
        "latents.npy",
        "atlas_rgb.npy",
        "density_atlas.npy",
        "views/view_front_texture.npy",
        "views/view_front_composite.npy",
        "views/view_front_density.npy",
        "views/view_front_occlusion.npy",
        "views/view_left_oblique_texture.npy",
        "views/view_left_oblique_composite.npy",
        "views/view_left_oblique_density.npy",
        "views/view_left_oblique_occlusion.npy",
        "views/view_right_oblique_texture.npy",
        "views/view_right_oblique_composite.npy",
        "views/view_right_oblique_density.npy",
        "views/view_right_oblique_occlusion.npy",
        "views/view_overhead_texture.npy",
        "views/view_overhead_composite.npy",
        "views/view_overhead_density.npy",
        "views/view_overhead_occlusion.npy",
    ]
    core = _compare_npy_files(root_a, root_b, core_paths)

    tile_index = read_json(root_a / "tile_index.json")["tiles"]
    tile_results: dict[str, dict[str, Any]] = {}
    affected_mismatch: dict[str, int] = {}
    tile_total = 0
    for meta in tile_index:
        bid = meta["block_id"]
        relative = meta["files"]["rgb_npy"]
        comparison = _compare_npy_files(root_a, root_b, [relative])["artifacts"][relative]
        mismatch = int(comparison.get("mismatch_pixels", -1))
        tile_results[bid] = comparison
        tile_total += max(0, mismatch)
        if bid in affected:
            affected_mismatch[bid] = max(0, mismatch)

    overlay_results: dict[str, Any] = {}
    overlay_total = 0
    for overlay_path in sorted((root_a / "overlays").glob("*.png")) if (root_a / "overlays").exists() else []:
        relative = overlay_path.relative_to(root_a).as_posix()
        other = root_b / relative
        if not other.exists():
            overlay_results[relative] = {"status": "missing_in_full", "mismatch_pixels": -1}
            continue
        left = np.asarray(Image.open(overlay_path).convert("RGB"))
        right = np.asarray(Image.open(other).convert("RGB"))
        mismatch = count_different_pixels(left, right)
        overlay_results[relative] = {"mismatch_pixels": mismatch, "exact": mismatch == 0}
        overlay_total += max(0, mismatch)

    byte_comparisons = {}
    for relative in ["input_snapshot.json", "conditions.json", "audits/consistency_report.json", "audits/seam_metrics.jsonl", "tile_index.json"]:
        path_a = root_a / relative
        path_b = root_b / relative
        if path_a.exists() and path_b.exists():
            byte_comparisons[relative] = path_a.read_bytes() == path_b.read_bytes()

    core_total = int(core["mismatch_pixel_total"])
    total_inconsistent_pixels = core_total + tile_total + overlay_total
    exact_match = (
        total_inconsistent_pixels == 0
        and all(item.get("exact", False) for item in core["artifacts"].values())
        and all(item.get("exact", False) for item in tile_results.values())
        and all(item.get("exact", False) for item in overlay_results.values())
        and all(byte_comparisons.values())
    )
    return {
        "format": "garden-texture-incremental-comparison/v1",
        "incremental_run": str(root_a),
        "full_run": str(root_b),
        "affected_block_ids": sorted(affected),
        "regenerated_block_count": len(affected),
        "total_block_count": len(tile_index),
        "affected_block_mismatch_pixels": affected_mismatch,
        "core_raster_mismatch_pixels": core_total,
        "tile_raster_mismatch_pixels": tile_total,
        "overlay_mismatch_pixels": overlay_total,
        "total_inconsistent_pixels": total_inconsistent_pixels,
        "byte_identical_documents": byte_comparisons,
        "exact_match": exact_match,
        "core_artifacts": core["artifacts"],
        "tile_artifacts": tile_results,
        "overlay_artifacts": overlay_results,
    }
