from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .textutil import sha256_bytes, stable_seed


def _blur(field: np.ndarray, passes: int = 2) -> np.ndarray:
    result = field.astype(np.float32, copy=True)
    for _ in range(passes):
        result = (
            4.0 * result
            + np.roll(result, 1, axis=0)
            + np.roll(result, -1, axis=0)
            + np.roll(result, 1, axis=1)
            + np.roll(result, -1, axis=1)
        ) / 8.0
    return result


def _normalise(field: np.ndarray) -> np.ndarray:
    standard = float(field.std())
    if standard < 1e-12:
        return np.zeros_like(field)
    return (field - float(field.mean())) / standard


def _pattern_field(
    pattern: str,
    frame_seed: int,
    width: int,
    height: int,
) -> tuple[np.ndarray, np.ndarray]:
    pattern_seed = stable_seed(frame_seed, "pattern", pattern)
    rng = np.random.Generator(np.random.PCG64(pattern_seed))
    yy, xx = np.mgrid[0:height, 0:width]
    x = xx.astype(np.float32) / max(1, width - 1)
    y = yy.astype(np.float32) / max(1, height - 1)
    phase = (pattern_seed % 10000) / 10000.0 * math.tau
    low = _normalise(_blur(rng.standard_normal((height, width)), passes=2))

    if pattern == "冰裂纹":
        first = np.sin((x * 6.5 + 0.35 * np.sin(y * 5.0 + phase)) * math.pi)
        second = np.sin((y * 7.5 + 0.30 * np.sin(x * 6.0 - phase)) * math.pi)
        mask = np.exp(-np.square((first + second) / 0.25))
        tint = np.array([-16.0, -16.0, -16.0], dtype=np.float32)
    elif pattern == "开片":
        first = np.sin((x * 12.0 + 0.55 * low + phase) * math.pi)
        second = np.sin((y * 11.0 + 0.45 * np.roll(low, 3, axis=1)) * math.pi)
        mask = np.exp(-np.square((first * second) / 0.16))
        tint = np.array([-12.0, -12.0, -12.0], dtype=np.float32)
    elif pattern == "兔毫":
        streak = np.sin((y * 16.0 + x * 2.5 + 0.85 * low + phase) * math.pi)
        mask = np.power(0.5 + 0.5 * streak, 7.0)
        tint = np.array([-23.0, -23.0, -23.0], dtype=np.float32)
    elif pattern == "鹧鸪斑":
        broad = _normalise(_blur(rng.standard_normal((height, width)), passes=1))
        spots = np.clip((broad - 0.35) * 4.0, 0.0, 1.0)
        mask = np.clip(spots + 0.25 * np.square(low), 0.0, 1.0)
        tint = np.array([-25.0, -25.0, -25.0], dtype=np.float32)
    elif pattern == "流釉":
        flow = np.sin((y * 3.5 + 0.9 * low + 0.15 * np.sin(x * 7.0 + phase)) * math.pi)
        mask = 0.5 + 0.5 * flow
        tint = np.array([5.0, 5.0, 5.0], dtype=np.float32)
    else:
        mask = np.clip(np.abs(low) * 0.75, 0.0, 1.0)
        tint = np.array([-8.0, -8.0, -8.0], dtype=np.float32)
    return mask.astype(np.float32), tint


def _condition_target_latent(condition: dict[str, Any], params: dict[str, Any]) -> np.ndarray:
    semantic = condition["semantic"]
    stats = semantic["reference_stats"]
    width, height = params["latent_resolution"]
    base = (
        np.asarray(stats["dominant_rgb"], dtype=np.float32) * 0.78
        + np.asarray(stats["mean_rgb"], dtype=np.float32) * 0.22
    )

    oxides = semantic["oxide_values"]
    fe = float(oxides.get("Fe2O3", 0.03))
    al = float(oxides.get("Al2O3", 0.13))
    mg = float(oxides.get("MgO", 0.18))
    ca = float(oxides.get("CaO", 0.20))
    si = float(oxides.get("SiO2", 0.46))
    oxide_shift = np.array(
        [
            34.0 * (fe - 0.03) + 7.0 * (si - 0.46) - 5.0 * (al - 0.13),
            12.0 * (fe - 0.03) + 4.0 * (si - 0.46) + 4.0 * (ca - 0.20),
            -18.0 * (fe - 0.03) + 26.0 * (mg - 0.18) + 2.0 * (al - 0.13),
        ],
        dtype=np.float32,
    )
    temperature_delta = (float(semantic["kiln_temp"]) - 1280.0) / 100.0
    temperature_shift = np.array(
        [3.2 * temperature_delta, 1.6 * temperature_delta, -2.4 * temperature_delta],
        dtype=np.float32,
    )
    saturation_response = max(0.18, min(1.0, float(stats.get("mean_saturation", 0.4)) * 2.8))
    base = base + (
        np.clip(oxide_shift, -24.0, 24.0) + temperature_shift
    ) * saturation_response

    rng = np.random.Generator(np.random.PCG64(int(semantic["frame_seed"]) ^ 0x51A2E))
    low = rng.standard_normal((height, width, 1)).astype(np.float32)
    low = _blur(low, passes=2)
    low = _normalise(low)
    amplitude = 3.2 + 1.8 * float(stats.get("mean_saturation", 0.4))
    texture = np.repeat(low, 3, axis=2) * amplitude

    pattern_rgb = np.zeros((height, width, 3), dtype=np.float32)
    total_pattern_energy = 0.0
    for pattern, raw_strength in sorted(semantic["patterns"].items()):
        strength = max(0.0, min(1.0, float(raw_strength)))
        mask, tint = _pattern_field(pattern, int(semantic["frame_seed"]), width, height)
        energy = strength * (0.65 + 0.35 * float(np.mean(mask)))
        pattern_rgb += mask[..., None] * tint[None, None, :] * energy
        total_pattern_energy += energy

    yy, xx = np.mgrid[0:height, 0:width]
    vignette = ((xx / max(1, width - 1) - 0.5) ** 2 + (yy / max(1, height - 1) - 0.5) ** 2)
    vignette = (vignette * -5.0)[..., None]
    target = base[None, None, :] + texture + pattern_rgb + vignette
    return np.clip(target / 255.0, 0.0, 1.0).astype(np.float32)


def _epsilon_for_step(
    seed: int, frame_id: str, step: int, shape: tuple[int, int, int]
) -> tuple[int, np.ndarray]:
    derived_seed = stable_seed(seed, frame_id, step, "noise-epsilon")
    rng = np.random.Generator(np.random.PCG64(derived_seed))
    epsilon = rng.standard_normal(shape).astype(np.float32)
    return derived_seed, epsilon


def _array_sha256(array: np.ndarray) -> str:
    return sha256_bytes(np.ascontiguousarray(array, dtype=np.float32).tobytes())


def run_diffusion(
    condition: dict[str, Any], params: dict[str, Any]
) -> dict[str, Any]:
    steps = int(params["steps"])
    latent_width, latent_height = params["latent_resolution"]
    shape = (latent_height, latent_width, 3)
    seed = int(condition["seed"])
    frame_id = str(condition["frame_id"])
    target = _condition_target_latent(condition, params)

    betas = np.linspace(
        float(params["beta_start"]),
        float(params["beta_end"]),
        steps,
        dtype=np.float64,
    )
    alphas = 1.0 - betas
    alpha_cumprod = np.cumprod(alphas)
    guidance = float(params["condition_guidance"])

    noise_records: list[dict[str, Any]] = []
    epsilons: list[np.ndarray] = []
    for step in range(steps):
        derived_seed, epsilon = _epsilon_for_step(seed, frame_id, step, shape)
        epsilons.append(epsilon)
        noise_records.append(
            {
                "frame_id": frame_id,
                "seed": seed,
                "frame_seed": int(condition["frame_seed"]),
                "step": step,
                "derived_seed": derived_seed,
                "beta": float(betas[step]),
                "alpha": float(alphas[step]),
                "alpha_cumprod": float(alpha_cumprod[step]),
                "sigma": float(math.sqrt(max(0.0, 1.0 - alpha_cumprod[step]))),
                "epsilon_sha256": _array_sha256(epsilon),
                "epsilon_mean": float(epsilon.mean()),
                "epsilon_rms": float(np.sqrt(np.mean(np.square(epsilon, dtype=np.float64))),
                )
            }
        )

    forward: list[np.ndarray] = []
    for step, epsilon in enumerate(epsilons):
        alpha_bar = float(alpha_cumprod[step])
        forward_array = (
            math.sqrt(alpha_bar) * target
            + math.sqrt(max(0.0, 1.0 - alpha_bar)) * epsilon
        ).astype(np.float32)
        forward.append(forward_array)
        noise_records[step]["latent_sha256"] = _array_sha256(forward_array)

    denoise: list[np.ndarray] = []
    latent = forward[-1].copy()
    denoise_step_records: list[dict[str, Any]] = []
    for step in range(steps - 1, -1, -1):
        epsilon = epsilons[step]
        alpha_bar = float(alpha_cumprod[step])
        denominator = max(1e-8, math.sqrt(alpha_bar))
        x0_estimate = (latent - math.sqrt(max(0.0, 1.0 - alpha_bar)) * epsilon) / denominator
        x0_estimate = np.clip(x0_estimate, 0.0, 1.0)
        guided = guidance * target + (1.0 - guidance) * x0_estimate
        if step > 0:
            previous_alpha_bar = float(alpha_cumprod[step - 1])
            latent = (
                math.sqrt(previous_alpha_bar) * guided
                + math.sqrt(max(0.0, 1.0 - previous_alpha_bar)) * epsilon
            ).astype(np.float32)
        else:
            latent = guided.astype(np.float32)
        denoise.append(latent.copy())
        denoise_step_records.append(
            {
                "frame_id": frame_id,
                "step": step,
                "x0_rms": float(np.sqrt(np.mean(np.square(x0_estimate, dtype=np.float64))),
                ),
                "latent_sha256": _array_sha256(latent),
            }
        )

    return {
        "target": target,
        "forward": np.stack(forward, axis=0),
        "denoise": np.stack(denoise, axis=0),
        "noise_records": noise_records,
        "denoise_records": denoise_step_records,
        "final_latent": denoise[-1],
    }


def decode_latent_to_rgb(
    latent: np.ndarray, condition: dict[str, Any], params: dict[str, Any]
) -> np.ndarray:
    width, height = params["resolution"]
    low = np.clip(latent, 0.0, 1.0)
    low_uint8 = (low * 255.0 + 0.5).astype(np.uint8)
    image = Image.fromarray(low_uint8, mode="RGB")
    resized = image.resize((width, height), resample=Image.Resampling.BICUBIC)
    rgb = np.asarray(resized, dtype=np.float64)

    rng = np.random.Generator(
        np.random.PCG64(int(condition["frame_seed"]) ^ 0xDEC0DE)
    )
    grain = rng.standard_normal((height, width), dtype=np.float32) * 1.1
    yy, xx = np.mgrid[0:height, 0:width]
    micro = (
        np.sin(xx * 0.31 + yy * 0.17 + float(condition["frame_phase"]) * math.tau)
        * 0.45
    )
    rgb = rgb + grain[..., None] + micro[..., None]
    return np.clip(rgb, 0.0, 255.0).astype(np.uint8)


def write_png(rgb: np.ndarray, path: str | Path, compress_level: int = 6) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    Image.fromarray(rgb, mode="RGB").save(
        temporary,
        format="PNG",
        compress_level=int(compress_level),
        optimize=False,
    )
    os.replace(temporary, target)


def generate_frame_arrays(
    condition: dict[str, Any], params: dict[str, Any]
) -> dict[str, Any]:
    diffusion = run_diffusion(condition, params)
    rgb = decode_latent_to_rgb(diffusion["final_latent"], condition, params)
    diffusion["rgb"] = rgb
    diffusion["rgb_sha256"] = sha256_bytes(np.ascontiguousarray(rgb).tobytes())
    diffusion["final_latent_sha256"] = _array_sha256(diffusion["final_latent"])
    diffusion["target_sha256"] = _array_sha256(diffusion["target"])
    diffusion["forward_sha256"] = _array_sha256(diffusion["forward"])
    diffusion["denoise_sha256"] = _array_sha256(diffusion["denoise"])
    return diffusion


def save_trajectory_npz(
    diffusion: dict[str, Any],
    path: str | Path,
    compress: bool = True,
) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    arrays = {
        "target": diffusion["target"],
        "forward": diffusion["forward"],
        "denoise": diffusion["denoise"],
        "final_latent": diffusion["final_latent"],
    }
    if compress:
        np.savez_compressed(target, **arrays)
    else:
        np.savez(target, **arrays)
