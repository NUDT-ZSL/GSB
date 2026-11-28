
"""Influence-domain analysis and incremental recomputation."""

from __future__ import annotations

import numpy as np

from .render import Renderer

RESULT_KEYS = (
    "color",
    "intensity",
    "visibility",
    "path_length",
    "first_path_length",
    "first_hit",
    "first_hit_point",
    "hop_pixels",
)


def save_result(path, outputs):
    arrays = {key: outputs[key] for key in RESULT_KEYS}
    with open(path, "wb") as handle:
        np.savez_compressed(handle, **arrays)


def load_result(path):
    with np.load(path) as data:
        return {key: data[key] for key in RESULT_KEYS}


def _gbuffer_diff_mask(old_gbuffer, new_gbuffer):
    mask = np.zeros(old_gbuffer["depth"].shape, dtype=bool)
    mask |= old_gbuffer["depth"] != new_gbuffer["depth"]
    mask |= np.any(old_gbuffer["normal"] != new_gbuffer["normal"], axis=-1)
    mask |= np.any(old_gbuffer["albedo"] != new_gbuffer["albedo"], axis=-1)
    mask |= old_gbuffer["reflect"] != new_gbuffer["reflect"]
    mask |= old_gbuffer["obj_id"] != new_gbuffer["obj_id"]
    mask |= old_gbuffer["hit_mask"] != new_gbuffer["hit_mask"]
    return mask


def _antenna_changed(scene_old, scene_new):
    return scene_old["antenna"] != scene_new["antenna"]


def influence_mask(scene_old, scene_new, old_outputs):
    """Compute the screen-space mask of pixels affected by a scene edit.

    The mask contains every pixel whose reflection color, intensity or
    visibility may change between the two scene versions:

    - every pixel whose G-buffer content changed (geometry/layout edits);
    - every pixel whose ray march (in either scene version) queries a
      Hi-Z cell that contains a changed pixel. The march is
      deterministic given the pyramid, so pixels outside this set
      produce bit-identical results in both versions;
    - all pixels when antenna parameters changed (position, frequency,
      pattern or power feed the intensity of every pixel).
    """
    height = scene_old["resolution"]["height"]
    width = scene_old["resolution"]["width"]
    if _antenna_changed(scene_old, scene_new):
        return np.ones((height, width), dtype=bool)

    old_renderer = Renderer(scene_old)
    new_renderer = Renderer(scene_new)
    mask = _gbuffer_diff_mask(old_renderer.gbuffer, new_renderer.gbuffer)
    if not np.any(mask):
        return mask

    old_probe = old_renderer.render(
        other_min_levels=new_renderer.pyramid.min_levels, changed0=mask
    )
    new_probe = new_renderer.render(
        other_min_levels=old_renderer.pyramid.min_levels, changed0=mask
    )
    mask |= old_probe["touched"]
    mask |= new_probe["touched"]
    return mask


def incremental_render(scene_new, old_outputs, mask):
    """Recompute only masked pixels and merge with stored results."""
    renderer = Renderer(scene_new)
    fresh = renderer.render(mask=mask)
    merged = {}
    for key in RESULT_KEYS:
        old = old_outputs[key]
        new = fresh[key]
        if new.ndim > 2:
            shape = mask.shape + (1,) * (new.ndim - 2)
            merged[key] = np.where(mask.reshape(shape), new, old)
        else:
            merged[key] = np.where(mask, new, old)
    return merged
