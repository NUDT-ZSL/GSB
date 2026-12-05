from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .geometry import normalize, orthonormal_frame, reflect_direction, refract_direction


def fresnel_dielectric(cos_theta: np.ndarray | float, ior: np.ndarray | float) -> np.ndarray | float:
    cos_theta = np.clip(np.asarray(cos_theta, dtype=float), 0.0, 1.0)
    ior = np.asarray(ior, dtype=float)
    f0 = ((1.0 - ior) / (1.0 + ior)) ** 2
    return f0 + (1.0 - f0) * np.power(1.0 - cos_theta, 5.0)


def sample_cosine_hemisphere(
    normal: np.ndarray, r1: np.ndarray, r2: np.ndarray
) -> np.ndarray:
    n = normalize(normal)
    tangent, bitangent = orthonormal_frame(n)
    cos_theta = np.sqrt(np.clip(1.0 - r2, 0.0, 1.0))
    sin_theta = np.sqrt(np.clip(r2, 0.0, 1.0))
    phi = 2.0 * np.pi * r1
    directions = (
        cos_theta[:, None] * n
        + sin_theta[:, None] * (np.cos(phi)[:, None] * tangent + np.sin(phi)[:, None] * bitangent)
    )
    return normalize(directions)


def cosine_pdf(directions: np.ndarray, normal: np.ndarray) -> np.ndarray:
    return np.maximum(np.sum(directions * normalize(normal), axis=1), 0.0) / np.pi


def sample_lobe(
    axis: np.ndarray, exponent: np.ndarray | float, r1: np.ndarray, r2: np.ndarray
) -> np.ndarray:
    axis = normalize(axis)
    tangent, bitangent = orthonormal_frame(axis)
    k = np.asarray(exponent, dtype=float)
    if k.ndim == 0:
        k_value = float(k)
        z = np.power(np.clip(r2, 1e-12, 1.0), 1.0 / (k_value + 1.0))
    else:
        z = np.power(np.clip(r2, 1e-12, 1.0), 1.0 / (k + 1.0))
    radial = np.sqrt(np.maximum(1.0 - z * z, 0.0))
    phi = 2.0 * np.pi * r1
    directions = (
        z[:, None] * axis
        + radial[:, None] * (np.cos(phi)[:, None] * tangent + np.sin(phi)[:, None] * bitangent)
    )
    return normalize(directions)


def lobe_pdf(directions: np.ndarray, axis: np.ndarray, exponent: np.ndarray | float) -> np.ndarray:
    cos_delta = np.sum(normalize(directions) * normalize(axis), axis=1)
    k = np.asarray(exponent, dtype=float)
    if k.ndim == 0:
        return (float(k) + 1.0) / (2.0 * np.pi) * np.power(np.maximum(cos_delta, 0.0), float(k))
    return (k + 1.0) / (2.0 * np.pi) * np.power(np.maximum(cos_delta, 0.0), k)


@dataclass
class MaterialTable:
    names: list[str]
    type_code: np.ndarray
    albedo: np.ndarray
    base_color: np.ndarray
    ior: np.ndarray
    roughness: np.ndarray
    transmission: np.ndarray

    @classmethod
    def from_scene(cls, scene: Any) -> "MaterialTable":
        names = list(scene.material_names)
        type_code = np.zeros(len(names), dtype=int)
        albedo = np.ones((len(names), 3), dtype=float)
        base_color = np.ones((len(names), 3), dtype=float)
        ior = np.ones(len(names), dtype=float) * 1.5
        roughness = np.full(len(names), 0.5, dtype=float)
        transmission = np.ones(len(names), dtype=float)
        for index, name in enumerate(names):
            mat = scene.materials[name]
            mat_type = str(mat.get("type", "diffuse")).lower()
            albedo[index] = mat.get("albedo", mat.get("color", [0.8, 0.8, 0.8]))
            base_color[index] = mat.get("base_color", mat.get("color", [0.95, 0.98, 1.0]))
            ior[index] = float(mat.get("ior", 1.5))
            roughness[index] = float(mat.get("roughness", 0.2))
            transmission[index] = float(mat.get("transmission", 1.0))
            if mat_type in {"dielectric", "glass", "water"}:
                type_code[index] = 1
        return cls(names, type_code, albedo, base_color, ior, roughness, transmission)

    def gather(self, material_index: np.ndarray) -> dict[str, np.ndarray]:
        idx = np.asarray(material_index, dtype=int)
        return {
            "type": self.type_code[np.clip(idx, 0, max(len(self.names) - 1, 0))],
            "albedo": self.albedo[np.clip(idx, 0, max(len(self.names) - 1, 0))],
            "color": self.base_color[np.clip(idx, 0, max(len(self.names) - 1, 0))],
            "ior": self.ior[np.clip(idx, 0, max(len(self.names) - 1, 0))],
            "roughness": self.roughness[np.clip(idx, 0, max(len(self.names) - 1, 0))],
            "transmission": self.transmission[np.clip(idx, 0, max(len(self.names) - 1, 0))],
        }


def dielectric_axes(
    direction: np.ndarray, normal: np.ndarray, params: dict[str, np.ndarray]
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    d = normalize(direction)
    n = normalize(normal)
    cos_i = np.clip(-np.sum(d * n, axis=1), 0.0, 1.0)
    ior = params["ior"]
    fresnel = fresnel_dielectric(cos_i, ior)
    reflect_axis = reflect_direction(d, n)
    eta = 1.0 / np.maximum(ior, 1.0001)
    refract_axis = refract_direction(d, n, eta)
    if refract_axis is None:
        refract_axis = reflect_axis.copy()
        valid_refract = np.zeros(len(d), dtype=bool)
    else:
        refract_axis = np.asarray(refract_axis)
        eta_sq = eta * eta
        k = 1.0 - eta_sq * (1.0 - cos_i * cos_i)
        valid_refract = k >= 0.0
    fresnel = np.where(valid_refract, fresnel, 1.0)
    exponent = np.maximum(2.0, 1.0 / np.maximum(params["roughness"], 1e-3) ** 2)
    return reflect_axis, refract_axis, fresnel, exponent


def sample_bsdf_batch(
    direction: np.ndarray,
    normal: np.ndarray,
    material_index: np.ndarray,
    table: MaterialTable,
    rng: np.random.Generator,
) -> np.ndarray:
    n = len(direction)
    params = table.gather(material_index)
    r1 = rng.random(n)
    r2 = rng.random(n)
    wi = sample_cosine_hemisphere(normal, r1, r2)
    dielectric = params["type"] == 1
    if np.any(dielectric):
        reflect_axis, refract_axis, fresnel, exponent = dielectric_axes(direction, normal, params)
        branch_u = rng.random(n)
        wi_reflect = sample_lobe(reflect_axis, exponent, r1, r2)
        wi_refract = sample_lobe(refract_axis, exponent, r1, r2)
        use_reflect = (branch_u < fresnel) | (params["roughness"] <= 0.0)
        wi_dielectric = np.where(use_reflect[:, None], wi_reflect, wi_refract)
        wi[dielectric] = wi_dielectric[dielectric]
    return normalize(wi)


def bsdf_pdf_batch(
    direction: np.ndarray,
    normal: np.ndarray,
    outgoing: np.ndarray,
    material_index: np.ndarray,
    table: MaterialTable,
) -> np.ndarray:
    params = table.gather(material_index)
    pdf = cosine_pdf(outgoing, normal)
    dielectric = params["type"] == 1
    if np.any(dielectric):
        reflect_axis, refract_axis, fresnel, exponent = dielectric_axes(direction, normal, params)
        p_reflect = lobe_pdf(outgoing, reflect_axis, exponent)
        p_refract = lobe_pdf(outgoing, refract_axis, exponent)
        p_dielectric = fresnel * p_reflect + (1.0 - fresnel) * p_refract
        pdf[dielectric] = p_dielectric[dielectric]
    return np.maximum(pdf, 0.0)


def bsdf_cos_energy_batch(
    direction: np.ndarray,
    normal: np.ndarray,
    outgoing: np.ndarray,
    material_index: np.ndarray,
    table: MaterialTable,
) -> np.ndarray:
    """Return f(wo, wi) * cos(theta_n) as an RGB transport weight density."""
    params = table.gather(material_index)
    n = normalize(normal)
    cos_n = np.maximum(np.sum(normalize(outgoing) * n, axis=1), 0.0)
    energy = params["albedo"] * (cos_n / np.pi)[:, None]
    dielectric = params["type"] == 1
    if np.any(dielectric):
        reflect_axis, refract_axis, fresnel, exponent = dielectric_axes(direction, normal, params)
        p_reflect = lobe_pdf(outgoing, reflect_axis, exponent)
        p_refract = lobe_pdf(outgoing, refract_axis, exponent)
        density = fresnel * p_reflect + (1.0 - fresnel) * params["transmission"] * p_refract
        dielectric_energy = params["color"] * density[:, None]
        energy[dielectric] = dielectric_energy[dielectric]
    return energy
