"""Reflection-direction preparation and analytic irradiance references."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geometry import orthonormal_direction_frames, reflect
from .lights import LightSet, projected_light_terms


@dataclass(frozen=True)
class DirectionConfig:
    base_sigma: float = 0.010
    normal_gain: float = 0.95
    min_sigma: float = 0.014
    max_sigma: float = 0.052

    def as_dict(self) -> dict[str, float]:
        return {
            "base_sigma": self.base_sigma,
            "normal_gain": self.normal_gain,
            "min_sigma": self.min_sigma,
            "max_sigma": self.max_sigma,
        }


@dataclass
class PixelOptics:
    points: np.ndarray
    normals: np.ndarray
    valid: np.ndarray
    camera_rays: np.ndarray
    reflected: np.ndarray
    e1: np.ndarray
    e2: np.ndarray
    sigma: np.ndarray
    normal_diff: np.ndarray
    light_terms: dict[str, np.ndarray]


def direction_sigma(normal_diff: np.ndarray, valid: np.ndarray, config: DirectionConfig) -> np.ndarray:
    sigma = config.base_sigma + config.normal_gain * normal_diff
    sigma = np.clip(sigma, config.min_sigma, config.max_sigma)
    return np.where(valid, sigma, 1.0)


def prepare_pixel_optics(
    points: np.ndarray,
    normals: np.ndarray,
    valid: np.ndarray,
    camera_rays: np.ndarray,
    normal_diff: np.ndarray,
    lights: LightSet,
    direction_config: DirectionConfig,
) -> PixelOptics:
    reflected = reflect(camera_rays, normals)
    e1, e2 = orthonormal_direction_frames(reflected)
    sigma = direction_sigma(normal_diff, valid, direction_config)
    terms = projected_light_terms(points, reflected, e1, e2, lights)
    return PixelOptics(
        points=points,
        normals=normals,
        valid=valid,
        camera_rays=camera_rays,
        reflected=reflected,
        e1=e1,
        e2=e2,
        sigma=sigma,
        normal_diff=normal_diff,
        light_terms=terms,
    )


def _erf_approx(z: np.ndarray) -> np.ndarray:
    """Abramowitz-Stegun 7.1.26, abs(error) below 1.5e-7."""

    sign = np.sign(z)
    az = np.abs(z)
    t = 1.0 / (1.0 + 0.3275911 * az)
    poly = (((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t)
    return sign * (1.0 - poly * np.exp(-az * az))


def normal_cdf(z: np.ndarray) -> np.ndarray:
    return 0.5 * (1.0 + _erf_approx(z / np.sqrt(2.0)))


def rectangle_probability(
    cx: np.ndarray,
    cy: np.ndarray,
    hx: np.ndarray,
    hy: np.ndarray,
    sigma: np.ndarray,
    front: np.ndarray,
) -> np.ndarray:
    """Closed-form probability that a 2-D Gaussian falls in a rectangle."""

    safe_sigma = np.maximum(sigma, 1e-9)
    px = normal_cdf((cx + hx) / safe_sigma) - normal_cdf((cx - hx) / safe_sigma)
    py = normal_cdf((cy + hy) / safe_sigma) - normal_cdf((cy - hy) / safe_sigma)
    return np.where(front, np.clip(px * py, 0.0, 1.0), 0.0)


def analytic_reference(optics: PixelOptics, lights: LightSet) -> np.ndarray:
    terms = optics.light_terms
    probability = rectangle_probability(
        terms["cx"], terms["cy"], terms["hx"], terms["hy"], optics.sigma[..., None], terms["front"]
    )
    reference = np.sum(probability * lights.intensity[None, None, :], axis=-1)
    return np.where(optics.valid, reference, 0.0)


def single_light_reference(
    points: np.ndarray,
    reflected: np.ndarray,
    e1: np.ndarray,
    e2: np.ndarray,
    sigma: np.ndarray,
    valid: np.ndarray,
    light_index: int,
    lights: LightSet,
) -> np.ndarray:
    terms = projected_light_terms(points, reflected, e1, e2, lights)
    selected = {key: value[..., light_index] for key, value in terms.items()}
    p = rectangle_probability(
        selected["cx"], selected["cy"], selected["hx"], selected["hy"], sigma, selected["front"]
    )
    return np.where(valid, p * lights.intensity[light_index], 0.0)
