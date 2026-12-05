from __future__ import annotations

from typing import Any

import numpy as np

from .bsdf import (
    MaterialTable,
    bsdf_cos_energy_batch,
    bsdf_pdf_batch,
    sample_bsdf_batch,
)
from .geometry import intersect_scene
from .sampling import (
    STRATEGY_ORDER,
    LightTable,
    cosine_pdf,
    light_pdf_batch,
    mis_weights_from_pdfs,
    sample_cosine_strategy,
    sample_light_strategy,
)

LUMINANCE = np.array([0.2126, 0.7152, 0.0722], dtype=float)


def luminance(rgb: np.ndarray) -> np.ndarray:
    return np.sum(np.asarray(rgb, dtype=float) * LUMINANCE, axis=-1)


class PathTracer:
    def __init__(self, scene: Any):
        self.scene = scene
        self.materials = MaterialTable.from_scene(scene)
        self.lights = LightTable.from_scene(scene)
        self.ratios = np.array([0.45, 0.35, 0.20], dtype=float)
        self.background = np.asarray(
            scene.data.get("background_radiance", [0.0, 0.0, 0.0]), dtype=float
        )

    def trace_view(
        self,
        camera: dict[str, Any],
        config: dict[str, Any],
        seed: int,
        *,
        samples: int | None = None,
        mode: str = "mixed",
        force_strategy: str | None = None,
    ) -> dict[str, Any]:
        from .geometry import camera_rays

        width = int(camera.get("width", config["width"]))
        height = int(camera.get("height", config["height"]))
        sample_count = int(samples if samples is not None else config["samples_per_round"])
        max_depth = int(config["max_depth"])
        if mode == "mixed":
            self.ratios = np.array(
                [config["strategy_ratios"][key] for key in STRATEGY_ORDER], dtype=float
            )
        elif mode == "single":
            if force_strategy not in STRATEGY_ORDER:
                raise ValueError(f"未知单策略: {force_strategy}")
        else:
            raise ValueError(f"未知追踪模式: {mode}")

        cam_origins, cam_directions, pixel_coords = camera_rays(camera, width, height)
        pixel_count = width * height
        count = pixel_count * sample_count
        origins = np.repeat(cam_origins, sample_count, axis=0)
        directions = np.repeat(cam_directions, sample_count, axis=0)

        rng = np.random.default_rng(int(seed))
        current_origin = origins.copy()
        current_direction = directions.copy()
        throughput = np.ones((count, 3), dtype=float)
        radiance = np.zeros((count, 3), dtype=float)
        alive = np.ones(count, dtype=bool)
        scatter_count = np.zeros(count, dtype=int)
        recorded = np.zeros(count, dtype=bool)

        first_weights = np.full((count, 3), np.nan, dtype=float)
        first_pdfs = np.full((count, 3), np.nan, dtype=float)
        first_selected = np.full(count, -1, dtype=int)
        first_fused_pdf = np.full(count, np.nan, dtype=float)

        forced_code = STRATEGY_ORDER.index(force_strategy) if mode == "single" else -1

        for _step in range(max_depth + 2):
            if not np.any(alive):
                break
            hit = intersect_scene(self.scene, current_origin[alive], current_direction[alive])
            active_indices = np.nonzero(alive)[0]
            hit_t = np.full(count, np.inf)
            hit_point = np.zeros((count, 3))
            hit_normal = np.zeros((count, 3))
            hit_material = np.full(count, -1, dtype=int)
            hit_emission = np.zeros((count, 3))
            hit_flag = np.zeros(count, dtype=bool)
            hit_t[active_indices] = hit["t"]
            hit_point[active_indices] = hit["point"]
            hit_normal[active_indices] = hit["normal"]
            hit_material[active_indices] = hit["material"]
            hit_emission[active_indices] = hit["emission"]
            hit_flag[active_indices] = hit["hit"]

            emitter_mask = alive & hit_flag & (hit_material == -1)
            if np.any(emitter_mask):
                radiance[emitter_mask] += throughput[emitter_mask] * hit_emission[emitter_mask]
                alive[emitter_mask] = False

            miss_mask = alive & ~hit_flag
            if np.any(miss_mask):
                radiance[miss_mask] += throughput[miss_mask] * self.background[None, :]
                alive[miss_mask] = False

            surface_mask = alive & hit_flag & (hit_material >= 0)
            depth_cut_mask = surface_mask & (scatter_count >= max_depth)
            alive[depth_cut_mask] = False

            scatter_mask = surface_mask & (scatter_count < max_depth)
            scatter_indices = np.nonzero(scatter_mask)[0]
            if len(scatter_indices) == 0:
                continue

            ray_d = current_direction[scatter_indices]
            normal = hit_normal[scatter_indices]
            point = hit_point[scatter_indices]
            material_index = hit_material[scatter_indices]
            local_count = len(scatter_indices)

            wi_bsdf = sample_bsdf_batch(ray_d, normal, material_index, self.materials, rng)
            wi_light = sample_light_strategy(point, self.lights, rng)
            wi_cosine = sample_cosine_strategy(normal, rng)

            if mode == "mixed":
                select_u = rng.random(local_count)
                cumulative = np.cumsum(self.ratios)
                selected_code = np.searchsorted(cumulative, select_u, side="left")
                selected_code = np.clip(selected_code, 0, 2)
            else:
                selected_code = np.full(local_count, forced_code, dtype=int)

            candidate_directions = np.stack([wi_bsdf, wi_light, wi_cosine], axis=1)
            outgoing = candidate_directions[np.arange(local_count), selected_code]

            pdf_bsdf = bsdf_pdf_batch(ray_d, normal, outgoing, material_index, self.materials)
            pdf_light = light_pdf_batch(point, outgoing, self.lights)
            pdf_cosine = cosine_pdf(outgoing, normal)
            pdf_table = np.stack([pdf_bsdf, pdf_light, pdf_cosine], axis=1)

            bsdf_energy = bsdf_cos_energy_batch(
                ray_d, normal, outgoing, material_index, self.materials
            )

            if mode == "mixed":
                weights, fused_pdf = mis_weights_from_pdfs(pdf_table, self.ratios)
                pdf_used = fused_pdf
            else:
                weights = np.zeros((local_count, 3), dtype=float)
                weights[np.arange(local_count), selected_code] = 1.0
                pdf_used = pdf_table[np.arange(local_count), selected_code]

            safe_pdf = np.maximum(pdf_used, 1e-12)
            throughput[scatter_indices] *= bsdf_energy / safe_pdf[:, None]
            current_origin[scatter_indices] = point + outgoing * 1.0e-4
            current_direction[scatter_indices] = outgoing
            scatter_count[scatter_indices] += 1

            new_record_local = ~recorded[scatter_indices]
            new_global = scatter_indices[new_record_local]
            new_local = np.nonzero(new_record_local)[0]
            first_weights[new_global] = weights[new_local]
            first_pdfs[new_global] = pdf_table[new_local]
            first_selected[new_global] = selected_code[new_local]
            first_fused_pdf[new_global] = pdf_used[new_local]
            recorded[new_global] = True

        alive[:] = False

        samples_rgb = radiance.reshape(height, width, sample_count, 3)
        mean_rgb = samples_rgb.mean(axis=2)
        path_luminance = luminance(radiance).reshape(height, width, sample_count)
        return {
            "camera_id": camera.get("id", "camera"),
            "width": width,
            "height": height,
            "sample_count": sample_count,
            "origins": cam_origins,
            "directions": cam_directions,
            "pixel_coords": pixel_coords,
            "samples_rgb": samples_rgb,
            "mean_rgb": mean_rgb,
            "path_luminance": path_luminance,
            "path_rgb": radiance,
            "first_weights": first_weights.reshape(height, width, sample_count, 3),
            "first_pdfs": first_pdfs.reshape(height, width, sample_count, 3),
            "first_selected": first_selected.reshape(height, width, sample_count),
            "first_fused_pdf": first_fused_pdf.reshape(height, width, sample_count),
            "pixel_count": pixel_count,
        }


def trace_view(
    scene: Any,
    camera: dict[str, Any],
    config: dict[str, Any],
    seed: int,
    **kwargs: Any,
) -> dict[str, Any]:
    return PathTracer(scene).trace_view(camera, config, seed, **kwargs)
