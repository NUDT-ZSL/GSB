from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .bsdf import cosine_pdf, sample_cosine_hemisphere
from .geometry import normalize, orthonormal_frame


STRATEGY_ORDER = ("bsdf", "light", "cosine")


@dataclass
class LightTable:
    lights: list[dict[str, Any]]
    probabilities: np.ndarray
    cumulative: np.ndarray
    sphere_indices: list[int]
    area_indices: list[int]

    @classmethod
    def from_scene(cls, scene: Any) -> "LightTable":
        lights = list(scene.lights)
        weights = np.array(
            [float(light.get("power_weight", light.get("power", 1.0))) for light in lights],
            dtype=float,
        )
        weights = np.maximum(weights, 1e-12)
        probabilities = weights / weights.sum()
        cumulative = np.cumsum(probabilities)
        sphere_indices = [i for i, light in enumerate(lights) if light["type"] == "sphere"]
        area_indices = [i for i, light in enumerate(lights) if light["type"] == "area"]
        return cls(lights, probabilities, cumulative, sphere_indices, area_indices)

    def choose(self, count: int, rng: np.random.Generator) -> np.ndarray:
        u = rng.random(count)
        chosen = np.searchsorted(self.cumulative, u, side="left")
        return np.clip(chosen, 0, len(self.lights) - 1)


def sample_cosine_strategy(normal: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    n = len(normal)
    return sample_cosine_hemisphere(normal, rng.random(n), rng.random(n))


def sample_light_strategy(
    points: np.ndarray, table: LightTable, rng: np.random.Generator
) -> np.ndarray:
    count = len(points)
    chosen = table.choose(count, rng)
    directions = np.zeros((count, 3), dtype=float)
    randoms = rng.random((count, 2))

    for light_index, light in enumerate(table.lights):
        mask = chosen == light_index
        if not np.any(mask):
            continue
        p = points[mask]
        if light["type"] == "sphere":
            center = np.asarray(light["position"], dtype=float)
            radius = float(light["radius"])
            to_center = center[None, :] - p
            distance = np.linalg.norm(to_center, axis=1)
            axis = normalize(to_center)
            ratio = np.clip(radius / np.maximum(distance, radius + 1e-6), 0.0, 1.0 - 1e-7)
            cos_alpha = np.sqrt(np.maximum(1.0 - ratio * ratio, 0.0))
            z = 1.0 - randoms[mask, 1] * (1.0 - cos_alpha)
            radial = np.sqrt(np.maximum(1.0 - z * z, 0.0))
            phi = 2.0 * np.pi * randoms[mask, 0]
            tangent, bitangent = orthonormal_frame(axis)
            wi = (
                z[:, None] * axis
                + radial[:, None]
                * (np.cos(phi)[:, None] * tangent + np.sin(phi)[:, None] * bitangent)
            )
            directions[mask] = normalize(wi)
        else:
            center = np.asarray(light["position"], dtype=float)
            half_u = np.asarray(light["half_u"], dtype=float)
            half_v = np.asarray(light["half_v"], dtype=float)
            su = randoms[mask, 0] - 0.5
            sv = randoms[mask, 1] - 0.5
            sample_point = (
                center[None, :]
                + (2.0 * su)[:, None] * half_u[None, :]
                + (2.0 * sv)[:, None] * half_v[None, :]
            )
            directions[mask] = normalize(sample_point - p)
    return directions


def light_pdf_batch(points: np.ndarray, directions: np.ndarray, table: LightTable) -> np.ndarray:
    count = len(points)
    pdf = np.zeros(count, dtype=float)
    for light_index, light in enumerate(table.lights):
        selection_probability = float(table.probabilities[light_index])
        if light["type"] == "sphere":
            center = np.asarray(light["position"], dtype=float)
            radius = float(light["radius"])
            to_center = center[None, :] - points
            distance = np.linalg.norm(to_center, axis=1)
            axis = normalize(to_center)
            ratio = np.clip(radius / np.maximum(distance, radius + 1e-6), 0.0, 1.0 - 1e-7)
            sin_alpha = ratio
            cos_alpha = np.sqrt(np.maximum(1.0 - ratio * ratio, 0.0))
            solid_angle = 2.0 * np.pi * (1.0 - cos_alpha)
            angle_cos = np.sum(normalize(directions) * axis, axis=1)
            inside = (distance > radius * 1.001) & (angle_cos >= cos_alpha - 1e-8)
            pdf[inside] += selection_probability / np.maximum(solid_angle[inside], 1e-12)
        else:
            center = np.asarray(light["position"], dtype=float)
            half_u = np.asarray(light["half_u"], dtype=float)
            half_v = np.asarray(light["half_v"], dtype=float)
            light_normal = normalize(np.cross(half_u, half_v))
            area = 4.0 * np.linalg.norm(half_u) * np.linalg.norm(half_v)
            denom = np.sum(directions * light_normal[None, :], axis=1)
            plane_t = np.sum(center[None, :] - points, axis=1) * 0.0
            t = np.sum((center[None, :] - points) * light_normal[None, :], axis=1) / np.where(
                np.abs(denom) > 1e-12, denom, 1e-12
            )
            valid_t = t > 1e-5
            q = points + directions * np.where(valid_t, t, 0.0)[:, None]
            offset = q - center[None, :]
            u_len = np.linalg.norm(half_u)
            v_len = np.linalg.norm(half_v)
            u_axis = half_u / max(u_len, 1e-12)
            v_axis = half_v / max(v_len, 1e-12)
            u_coord = np.sum(offset * u_axis[None, :], axis=1)
            v_coord = np.sum(offset * v_axis[None, :], axis=1)
            on_rect = valid_t & (np.abs(u_coord) <= u_len + 1e-5) & (np.abs(v_coord) <= v_len + 1e-5)
            cos_light = -np.sum((q - points) * light_normal[None, :], axis=1) / np.maximum(t, 1e-12)
            # q-points = t * direction; cos(light normal, light->point) = -dot(direction,n).
            cos_light = np.maximum(-np.sum(directions * light_normal[None, :], axis=1), 0.0)
            p_cond = (t * t) / np.maximum(area * cos_light, 1e-12)
            pdf[on_rect] += selection_probability * p_cond[on_rect]
    return np.maximum(pdf, 0.0)


def mis_weights_from_pdfs(
    pdf_table: np.ndarray, ratios: np.ndarray | list[float] | tuple[float, float, float]
) -> tuple[np.ndarray, np.ndarray]:
    ratios_array = np.asarray(ratios, dtype=float).reshape(1, 3)
    weighted = pdf_table * ratios_array
    fused_pdf = np.sum(weighted, axis=1)
    weights = weighted / np.maximum(fused_pdf[:, None], 1e-12)
    return weights, fused_pdf
