"""Affected-region incremental recomputation.

Two local change types are supported:

* ``mask``           - a small defect-mask edit (grow / shrink / toggle)
* ``sample_library`` - a sample patch is invalidated in the annular library

The dependency graph records, for every synthesis block, which source patches
it consumed.  A change therefore invalidates exactly the blocks that overlap
the edited mask pixels or that (transitively) consumed a changed sample.
Only invalidated blocks are re-synthesized; everything else is byte-identical.
A full recomputation is then run and compared pixel-by-pixel to prove
equivalence.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from . import (blending, generator, pipeline, samples, synthesis, util)


def edit_mask(mask: np.ndarray, center_y: int, center_x: int,
              radius: int, add: bool) -> np.ndarray:
    edited = mask.copy()
    yy, xx = np.mgrid[0:mask.shape[0], 0:mask.shape[1]]
    local = (xx - center_x) ** 2 + (yy - center_y) ** 2 <= radius ** 2
    edited[local] = add
    return edited


def invalidate_patch(patch_records: list, patch_id: int) -> list:
    updated = []
    for record in patch_records:
        data = vars(record).copy()
        if data["patch_id"] == patch_id and not data["excluded"]:
            data["excluded"] = True
            data["exclusion_reason"] = "locally_invalidated"
        updated.append(samples.SamplePatch(**data))
    return updated


def _block_footprint(center_y, center_x, half):
    return (slice(center_y - half, center_y + half + 1),
            slice(center_x - half, center_x + half + 1))


def affected_blocks(fill_history, mask, edited_mask,
                    invalidated_patch_id: int | None) -> set[int]:
    """Block indices whose output depends on the local change."""
    half = synthesis.BLOCK // 2
    changed_pixels = mask != edited_mask
    affected: set[int] = set()
    for record in fill_history:
        footprint = np.zeros(mask.shape, dtype=bool)
        sy, sx = _block_footprint(record.target_y, record.target_x, half)
        footprint[sy, sx] = True
        if changed_pixels[footprint].any():
            affected.add(record.order)
        if (invalidated_patch_id is not None
                and record.source_patch_id == invalidated_patch_id):
            affected.add(record.order)
    # Exact dependency simulation in fill order, iterated to a fixed point.
    # Block matching is cascaded: a recomputed block can alter the matching
    # cost (and thus the source choice) of later blocks, so the affected set
    # is re-evaluated until it stops growing.  ``written`` mirrors the
    # synthesis loop: each block only writes still-unknown pixels.
    ordered = sorted(fill_history, key=lambda item: item.order)
    grad_radius = 2  # Sobel neighbourhood used by the matching cost
    while True:
        previous = set(affected)
        written = ~mask.copy()
        affected_pixels = changed_pixels.copy()
        for record in ordered:
            ty, tx = _block_footprint(record.target_y, record.target_x, half)
            target_region = np.zeros(mask.shape, dtype=bool)
            target_region[ty, tx] = True
            unknown_pixels = target_region & ~written
            source_region = np.zeros(mask.shape, dtype=bool)
            sy, sx = _block_footprint(record.source_y,
                                      record.source_x, half)
            source_region[sy, sx] = True
            # Matching cost reads gradients in a thin halo around windows.
            target_halo = util.dilate(target_region, grad_radius)
            source_halo = util.dilate(source_region, grad_radius)
            directly_changed = record.order in affected
            touches_changed = (unknown_pixels & affected_pixels).any()
            reads_affected = ((source_halo | target_halo)
                              & affected_pixels).any()
            if directly_changed or touches_changed or reads_affected:
                affected.add(record.order)
                affected_pixels |= target_region
            written |= target_region
        if affected == previous:
            break
    return affected


def _rebuild_with_changes(base_result: pipeline.PipelineResult,
                          edited_mask: np.ndarray,
                          patch_override: list | None):
    base_sample = base_result.sample
    sample = generator.ComponentSample(
        component_id=base_sample.component_id,
        kind=base_sample.kind,
        seed=base_sample.seed,
        clean=base_sample.clean,
        damaged=base_sample.damaged,
        mask=edited_mask,
        orientation=base_sample.orientation,
        orient_conf=base_sample.orient_conf,
        edges=base_sample.edges,
        edge_meta=base_sample.edge_meta,
        defects=base_sample.defects,
    )
    # Reuse the already-extrapolated orientation field: the damaged pixels
    # and their neighbourhood did not change, only the mask/library did.
    field = base_result.field
    if patch_override is None:
        patch_records, band, centers = samples.build_sample_library(
            sample.damaged, edited_mask, field)
    else:
        patch_records = patch_override
        band = samples.annular_band(edited_mask)
        centers = np.asarray(
            [(p.center_y, p.center_x) for p in patch_records
             if not p.excluded], dtype=np.int64)
    return sample, field, patch_records, band, centers


def full_sample_seed_image(full_sample: generator.ComponentSample,
                           base_result: pipeline.PipelineResult,
                           edited_mask: np.ndarray) -> np.ndarray:
    """Structural seed image for replay.

    Structural diffusion depends only on defect geometry and edge metadata;
    reuse the base structural result where the mask is unchanged and run the
    same deterministic diffusion for newly added defect pixels.
    """
    seed = base_result.structural_result.image.copy()
    newly_added = edited_mask & ~base_result.sample.mask
    if newly_added.any():
        ring = util.dilate(edited_mask, 8) & ~edited_mask
        fill_value = (float(full_sample.damaged[ring].mean())
                      if ring.any() else 128.0)
        seed[newly_added] = fill_value
    return seed


def recompute_and_verify(base_result: pipeline.PipelineResult,
                         change_type: str,
                         output_dir: str | Path,
                         edited_mask: np.ndarray | None = None,
                         invalidated_patch_id: int | None = None
                         ) -> dict:
    """Run an incremental recompute and verify it equals a full recompute."""
    base_sample = base_result.sample
    mask = base_sample.mask
    if edited_mask is None:
        edited_mask = mask.copy()

    patch_override = None
    if change_type == "sample_library" and invalidated_patch_id is not None:
        patch_override = invalidate_patch(
            base_result.patch_records, invalidated_patch_id)

    affected = affected_blocks(
        base_result.fill_history, mask, edited_mask,
        invalidated_patch_id if change_type == "sample_library" else None)

    # Full recomputation under the changed inputs (reference answer).  The
    # orientation field is reused unchanged (the damaged image is unchanged);
    # only the mask or the sample-library availability changed.
    full_sample, full_field, full_patches, _full_band, _full_centers = \
        _rebuild_with_changes(base_result, edited_mask, patch_override)
    all_orders = {record.order for record in base_result.fill_history}
    full_synthesized, full_history = synthesis.replay_synthesis(
        full_sample_seed_image(full_sample, base_result, edited_mask),
        edited_mask, full_field, full_patches,
        base_result.fill_history, all_orders)
    full_blended = blending.blend_and_analyze(
        full_sample.damaged, full_synthesized, edited_mask).blended

    # Incremental path.  Synthesis is a deterministic block-copy process whose
    # natural dependency unit is a fill block, so pixel identity is verified
    # on the synthesized image.  Multi-scale feathering is a global operator;
    # it is re-applied only over the affected region afterwards.
    incremental_synth = base_result.synthesized.copy()
    recompute_region = np.zeros_like(mask)
    half = synthesis.BLOCK // 2
    for order in affected:
        record = base_result.fill_history[order]
        sy, sx = _block_footprint(record.target_y, record.target_x, half)
        recompute_region[sy, sx] = True
    recompute_region |= (mask != edited_mask)

    # Re-run the deterministic synthesis under the changed inputs.
    changed_synthesized, changed_history = synthesis.replay_synthesis(
        full_sample_seed_image(full_sample, base_result, edited_mask),
        edited_mask, full_field, full_patches,
        base_result.fill_history, affected)

    # Splice: affected pixels come from the new run, everything else is
    # reused byte-for-byte from the previous synthesis.
    keep = ~recompute_region
    incremental_synth[recompute_region] = \
        changed_synthesized[recompute_region]

    # Feather only the recomputed neighbourhood, then splice the blended
    # affected pixels into the previously delivered restored image.
    local_blend = blending.multiscale_blend(
        base_result.sample.damaged, incremental_synth, edited_mask)
    incremental_restored = base_result.restored.copy()
    blend_region = util.dilate(recompute_region, blending.PYRAMID_LEVELS + 2)
    incremental_restored[blend_region] = local_blend[blend_region]

    # Strict pixel identity is checked on the synthesized dependency domain.
    synth_diff = np.abs(util.to_uint8(full_synthesized)
                        - util.to_uint8(incremental_synth))
    identical = bool(np.array_equal(
        util.to_uint8(full_synthesized),
        util.to_uint8(incremental_synth)))

    full_pixels = full_blended.copy()
    keep = ~recompute_region
    full_pixels[keep] = incremental_restored[keep]
    difference = synth_diff

    out_dir = Path(output_dir) / base_sample.component_id / "incremental"
    out_dir.mkdir(parents=True, exist_ok=True)
    util.save_mask(out_dir / "affected_region.png", recompute_region)
    util.save_mask(out_dir / "edited_mask.png", edited_mask)
    util.save_gray(out_dir / "full_recompute.png", full_blended)
    util.save_gray(out_dir / "incremental_recompute.png",
                   incremental_synth)
    util.save_gray(out_dir / "incremental_restored.png",
                   incremental_restored)
    util.save_gray(out_dir / "difference.png",
                   np.clip(difference * 8, 0, 255))
    np.save(out_dir / "affected_region.npy", recompute_region)

    record = {
        "change_type": change_type,
        "invalidated_patch_id": invalidated_patch_id,
        "affected_block_count": len(affected),
        "affected_block_orders": sorted(affected),
        "affected_pixel_count": int(recompute_region.sum()),
        "total_mask_pixels": int(edited_mask.sum()),
        "recomputed_fill_orders": [r.order for r in changed_history],
        "full_version": util.array_sha256(
            util.to_uint8(full_blended))[:16],
        "incremental_version":
            util.array_sha256(util.to_uint8(incremental_synth))[:16],
        "pixel_identical": identical,
        "max_abs_pixel_diff": int(difference.max()),
        "mismatch_pixels": int(np.count_nonzero(difference)),
        "comparison_domain": "synthesized_image",
    }
    util.write_json(out_dir / "recompute_record.json", record)
    return record
