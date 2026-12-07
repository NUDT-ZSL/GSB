from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import numpy as np

from .audit import audit_all_views
from .comparison import compare_run_directories
from .conditions import build_conditions
from .decoder import build_species_palette, decode_atlas, decode_selected_blocks, default_color_fn
from .errors import business_error
from .generator import write_sample
from .latent import generate_latents
from .reprojection import render_all_views
from .schema import (
    LATENT_DIM,
    canonical_json_bytes,
    load_sample,
    sha256_bytes,
    validate_sample,
    write_json,
)
from .storage import build_manifest, persist_run, read_run, verify_run


def make_generation_snapshot(
    sample: dict[str, Any],
    condition_set: dict[str, Any],
    latents: np.ndarray,
    step_summaries: list[dict[str, Any]],
    projection: np.ndarray,
    *,
    scope: str = "full",
    affected_block_ids: list[str] | None = None,
    base_run_dir: str | Path | None = None,
    atlas_rgb: np.ndarray | None = None,
    density_atlas: np.ndarray | None = None,
) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "format": "garden-texture-generation-snapshot/v1",
        "scheme_id": sample["scheme_id"],
        "seed": int(sample["seed"]),
        "total_steps": int(sample["steps"]),
        "latent_dim": int(LATENT_DIM),
        "scope": scope,
        "affected_block_ids": affected_block_ids or [],
        "base_run_dir": str(base_run_dir) if base_run_dir is not None else None,
        "algorithm": "condition_guided_deterministic_latent_iteration_v1",
        "noise_derivation": "np.random.default_rng(SeedSequence([seed_low, seed_high, step, block_index, latent_dim])).normal",
        "update_rule": "z=tanh(z + 0.35*(W_condition @ condition - z) + 0.18*derived_noise)",
        "guidance_projection_shape": list(projection.shape),
        "condition_feature_names": condition_set["feature_names"],
        "condition_vector_sha256": sha256_bytes(np.ascontiguousarray(condition_set["vectors"]).tobytes()),
        "final_latent_sha256": sha256_bytes(np.ascontiguousarray(latents).tobytes()),
        "input_snapshot_sha256": sha256_bytes(canonical_json_bytes(sample)),
        "step_summaries": step_summaries,
    }
    if atlas_rgb is not None:
        snapshot["final_atlas_color_mean_rgb"] = [float(value) for value in atlas_rgb.reshape(-1, 3).mean(axis=0)]
    if density_atlas is not None:
        snapshot["final_density_mean"] = float(density_atlas.mean())
    return snapshot


def run_full(
    sample: dict[str, Any] | str | Path,
    run_dir: str | Path | None = None,
    *,
    color_threshold: float = 18.0,
    density_threshold: float = 0.15,
    save: bool = True,
    verify_after: bool = False,
) -> dict[str, Any]:
    if isinstance(sample, (str, Path)):
        sample = load_sample(sample)
    else:
        sample = validate_sample(sample)

    condition_set = build_conditions(sample, validate=False)
    species_order = condition_set["species_order"]
    palette = build_species_palette(sample, species_order)
    color_fn = default_color_fn(palette, species_order)

    latents, step_summaries, projection = generate_latents(
        condition_set,
        int(sample["seed"]),
        int(sample["steps"]),
        color_fn=color_fn,
    )
    atlas_rgb, density_atlas, tile_metas, palette, species_order = decode_atlas(
        condition_set,
        latents,
        sample,
        palette=palette,
        species_order=species_order,
    )
    views = render_all_views(sample, atlas_rgb, density_atlas)
    report = audit_all_views(
        condition_set,
        views,
        color_threshold=color_threshold,
        density_threshold=density_threshold,
    )
    metrics_by_view = report.pop("seam_metrics_by_view")
    generation_snapshot = make_generation_snapshot(
        sample,
        condition_set,
        latents,
        step_summaries,
        projection,
        scope="full",
        atlas_rgb=atlas_rgb,
        density_atlas=density_atlas,
    )

    result = {
        "sample": sample,
        "condition_set": condition_set,
        "latents": latents,
        "atlas_rgb": atlas_rgb,
        "density_atlas": density_atlas,
        "tile_metas": tile_metas,
        "palette": palette,
        "species_order": species_order,
        "views": views,
        "report": report,
        "metrics_by_view": metrics_by_view,
        "generation_snapshot": generation_snapshot,
    }
    if save and run_dir is not None:
        result["manifest"] = persist_run(result, run_dir)
        if verify_after:
            result["verification"] = verify_run(run_dir)
    return result


def modify_vegetation_entry(sample: dict[str, Any], entry_id: str, **changes: Any) -> dict[str, Any]:
    updated = copy.deepcopy(sample)
    for entry in updated.get("vegetation", []):
        if str(entry.get("id")) == entry_id:
            entry.update(changes)
            return updated
    raise business_error("LT-E1002", {"entry_id": entry_id}, f"植被条目不存在：{entry_id}")


def determine_affected_blocks(
    base_sample: dict[str, Any],
    modified_sample: dict[str, Any],
    *,
    base_condition_set: dict[str, Any] | None = None,
    modified_condition_set: dict[str, Any] | None = None,
) -> dict[str, Any]:
    base_cs = base_condition_set or build_conditions(base_sample)
    modified_cs = modified_condition_set or build_conditions(modified_sample)
    if base_cs["block_grid"] != modified_cs["block_grid"]:
        raise business_error(
            "LT-E1006",
            {"base_grid": base_cs["block_grid"], "modified_grid": modified_cs["block_grid"]},
            "纹理块网格发生变化，无法沿用旧块索引，请执行全量重生成。",
        )

    base_entries = {str(entry["id"]): entry for entry in base_sample["vegetation"]}
    modified_entries = {str(entry["id"]): entry for entry in modified_sample["vegetation"]}
    changed_entry_ids: list[str] = []
    for entry_id in sorted(set(base_entries).union(modified_entries)):
        base_bytes = canonical_json_bytes(base_entries[entry_id]) if entry_id in base_entries else b""
        modified_bytes = canonical_json_bytes(modified_entries[entry_id]) if entry_id in modified_entries else b""
        if base_bytes != modified_bytes:
            changed_entry_ids.append(entry_id)

    affected_indices: set[int] = set()
    dependency_changes = []
    for entry_id in changed_entry_ids:
        base_links = base_cs["dependency"]["entry_to_blocks"].get(entry_id, [])
        modified_links = modified_cs["dependency"]["entry_to_blocks"].get(entry_id, [])
        for link in base_links + modified_links:
            affected_indices.add(int(link["block_index"]))
        dependency_changes.append(
            {
                "entry_id": entry_id,
                "base_block_ids": [link["block_id"] for link in base_links],
                "modified_block_ids": [link["block_id"] for link in modified_links],
            }
        )

    global_changed: list[str] = []
    for key in ["seed", "steps", "tile_size", "texture_style", "species_vocabulary"]:
        if base_sample.get(key) != modified_sample.get(key):
            global_changed.append(key)
    if canonical_json_bytes(base_sample.get("terrain")) != canonical_json_bytes(modified_sample.get("terrain")):
        global_changed.append("terrain")
    if canonical_json_bytes(base_sample.get("sun")) != canonical_json_bytes(modified_sample.get("sun")):
        global_changed.append("sun")

    if global_changed:
        affected_indices = set(range(modified_cs["block_count"]))
        reason = "global_input_changed"
    elif changed_entry_ids:
        reason = "vegetation_dependency"
    else:
        reason = "no_vegetation_change"

    affected = sorted(affected_indices)
    affected_ids = [modified_cs["block_ids"][index] for index in affected]
    return {
        "reason": reason,
        "changed_entry_ids": changed_entry_ids,
        "dependency_changes": dependency_changes,
        "global_changed_fields": global_changed,
        "affected_indices": affected,
        "affected_block_ids": affected_ids,
        "regenerated_block_count": len(affected),
    }


def incremental_update(
    base_run_dir: str | Path,
    modified_sample: dict[str, Any] | str | Path,
    output_dir: str | Path,
    *,
    color_threshold: float = 18.0,
    density_threshold: float = 0.15,
) -> dict[str, Any]:
    base_bundle = read_run(base_run_dir, verify=False)
    base_sample = base_bundle["input_snapshot"]
    if isinstance(modified_sample, (str, Path)):
        modified_sample = load_sample(modified_sample)
    else:
        modified_sample = validate_sample(copy.deepcopy(modified_sample))

    modified_condition_set = build_conditions(modified_sample, validate=False)
    plan = determine_affected_blocks(base_sample, modified_sample, modified_condition_set=modified_condition_set)
    affected_indices = plan["affected_indices"]
    if not affected_indices:
        raise business_error("LT-E1006", {"base_run": str(base_run_dir)}, "未发现植被依赖变化，无需增量重生成。")

    species_order = modified_condition_set["species_order"]
    palette = build_species_palette(modified_sample, species_order)
    color_fn = default_color_fn(palette, species_order)
    new_latents, step_summaries, projection = generate_latents(
        modified_condition_set,
        int(modified_sample["seed"]),
        int(modified_sample["steps"]),
        block_indices=affected_indices,
        color_fn=color_fn,
    )
    decoded_blocks = decode_selected_blocks(
        modified_condition_set,
        new_latents,
        modified_sample,
        affected_indices,
        palette=palette,
        species_order=species_order,
    )

    block_cols = int(modified_condition_set["block_grid"][1])
    tile_size = int(modified_sample["tile_size"])
    latents = base_bundle["latents"].copy()
    atlas_rgb = base_bundle["atlas_rgb"].copy()
    density_atlas = base_bundle["density_atlas"].copy()
    for index in affected_indices:
        latents[index] = new_latents[index]
        tile_rgb, tile_density, _ = decoded_blocks[int(index)]
        row, col = divmod(int(index), block_cols)
        y0, x0 = row * tile_size, col * tile_size
        atlas_rgb[y0 : y0 + tile_size, x0 : x0 + tile_size, :] = tile_rgb
        density_atlas[y0 : y0 + tile_size, x0 : x0 + tile_size] = tile_density

    decoded_metas = {index: decoded_blocks[int(index)][2] for index in affected_indices}
    tile_metas: list[dict[str, Any]] = []
    for meta in base_bundle["tile_index"]["tiles"]:
        index = int(meta["block_index"])
        tile_metas.append(decoded_metas.get(index, meta))
    for index in affected_indices:
        if not any(int(meta["block_index"]) == int(index) for meta in tile_metas):
            tile_metas.append(decoded_metas[int(index)])
    tile_metas.sort(key=lambda meta: int(meta["block_index"]))

    views = render_all_views(modified_sample, atlas_rgb, density_atlas)
    report = audit_all_views(
        modified_condition_set,
        views,
        color_threshold=color_threshold,
        density_threshold=density_threshold,
    )
    metrics_by_view = report.pop("seam_metrics_by_view")
    generation_snapshot = make_generation_snapshot(
        modified_sample,
        modified_condition_set,
        latents,
        step_summaries,
        projection,
        scope="incremental",
        affected_block_ids=plan["affected_block_ids"],
        base_run_dir=base_run_dir,
        atlas_rgb=atlas_rgb,
        density_atlas=density_atlas,
    )
    incremental_plan = {
        "format": "garden-texture-incremental-plan/v1",
        "base_run_dir": str(base_run_dir),
        "output_dir": str(output_dir),
        **plan,
    }
    result = {
        "sample": modified_sample,
        "condition_set": modified_condition_set,
        "latents": latents,
        "atlas_rgb": atlas_rgb,
        "density_atlas": density_atlas,
        "tile_metas": tile_metas,
        "palette": palette,
        "species_order": species_order,
        "views": views,
        "report": report,
        "metrics_by_view": metrics_by_view,
        "generation_snapshot": generation_snapshot,
        "incremental_plan": incremental_plan,
    }
    result["manifest"] = persist_run(result, output_dir)
    return result


def run_incremental_comparison(
    base_run_dir: str | Path,
    modified_sample: dict[str, Any] | str | Path,
    incremental_dir: str | Path,
    full_dir: str | Path,
    *,
    color_threshold: float = 18.0,
    density_threshold: float = 0.15,
) -> dict[str, Any]:
    incremental_result = incremental_update(
        base_run_dir,
        modified_sample,
        incremental_dir,
        color_threshold=color_threshold,
        density_threshold=density_threshold,
    )
    full_result = run_full(
        modified_sample,
        full_dir,
        color_threshold=color_threshold,
        density_threshold=density_threshold,
        save=True,
    )
    comparison = compare_run_directories(incremental_dir, full_dir, incremental_result["incremental_plan"]["affected_block_ids"])
    write_json(Path(incremental_dir) / "incremental_comparison.json", comparison)
    write_json(Path(full_dir) / "incremental_comparison.json", comparison)
    write_json(Path(incremental_dir) / "manifest.json", build_manifest(incremental_dir))
    write_json(Path(full_dir) / "manifest.json", build_manifest(full_dir))
    incremental_result["comparison"] = comparison
    full_result["comparison"] = comparison
    return {"incremental": incremental_result, "full": full_result, "comparison": comparison}


def generate_and_save_sample(kind: str, path: str | Path, seed: int = 20261208, scheme_id: str | None = None) -> dict[str, Any]:
    from .generator import generate_sample

    sample = generate_sample(kind=kind, seed=seed, scheme_id=scheme_id)
    write_sample(sample, path)
    return sample
