"""固定种子的陶瓷多光源样本生成器。

生成器先解析构造反射率、漫反射辐亮度与镜面辐亮度真值，再经过失焦和
传感器噪声渲染图像。分析模块只读取最终 PNG、掩码和配方表，不接触真值。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image

from .color import lab_to_linear_rgb, linear_to_srgb
from .models import (
    LIGHT_NAMES,
    GeneratedSample,
    RegionSpec,
)

DEFAULT_WIDTH = 640
DEFAULT_HEIGHT = 480
DEFAULT_SEED = 42

WARM_COLOR = np.array([1.095, 0.945, 0.765], dtype=np.float64)
COOL_COLOR = np.array([0.825, 0.975, 1.115], dtype=np.float64)
NEUTRAL_COLOR = np.array([1.0, 1.0, 1.0], dtype=np.float64)
LIGHT_COLORS = {"warm": WARM_COLOR, "cool": COOL_COLOR, "neutral": NEUTRAL_COLOR}
LIGHT_INTENSITIES = {"warm": 1.035, "cool": 0.985, "neutral": 1.0}

BODY_SRGB8 = np.array([185, 173, 156], dtype=np.float64)


def _ellipse_mask(
    width: int,
    height: int,
    center: tuple[float, float],
    radii: tuple[float, float],
    exponent: float = 2.0,
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    cx, cy = center
    rx, ry = radii
    return (np.abs((xx - cx) / rx) ** exponent + np.abs((yy - cy) / ry) ** exponent) <= 1.0


def _gaussian_blur(array: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0:
        return array.copy()
    radius = max(1, int(np.ceil(3.0 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(x**2) / (2.0 * sigma**2))
    kernel /= kernel.sum()
    out = np.asarray(array, dtype=np.float64).copy()
    for axis in (0, 1):
        pad_width = [(0, 0)] * out.ndim
        pad_width[axis] = (radius, radius)
        padded = np.pad(out, pad_width, mode="reflect")
        accum = np.zeros_like(out)
        for offset, weight in enumerate(kernel):
            slicer = [slice(None)] * out.ndim
            slicer[axis] = slice(offset, offset + out.shape[axis])
            accum += weight * padded[tuple(slicer)]
        out = accum
    return out


def _sha256_array(array: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def _region_specs(width: int, height: int) -> list[RegionSpec]:
    sx = width / 640.0
    sy = height / 480.0

    def scaled(x: float, y: float, rx: float, ry: float) -> tuple[tuple[float, float], tuple[float, float]]:
        return (x * sx, y * sy), (rx * sx, ry * sy)

    specs = [
        RegionSpec(1, "月白", *scaled(142, 155, 78, 58), (87.0, -1.5, 4.0), "normal"),
        RegionSpec(
            2,
            "天青",
            *scaled(320, 155, 92, 68),
            (60.0, -17.0, -8.0),
            "recipe",
            recipe_shift=(-3.5, 12.0, 10.0),
        ),
        RegionSpec(3, "赭石", *scaled(498, 155, 84, 60), (50.0, 18.0, 29.0), "thickness"),
        RegionSpec(4, "黛蓝", *scaled(142, 330, 96, 70), (39.0, 2.5, -25.0), "reflection"),
        RegionSpec(
            5,
            "朱砂",
            *scaled(320, 330, 76, 62),
            (49.0, 39.0, 27.0),
            "recipe",
            recipe_shift=(2.0, 7.0, -8.0),
        ),
        RegionSpec(6, "豆青", *scaled(498, 330, 91, 64), (75.0, -13.0, 11.0), "normal"),
    ]
    return specs


def _thickness_profile(region_mask: np.ndarray) -> np.ndarray:
    """分区内按纵向位置构造的 0..1 厚度代理。"""
    yy, _ = np.mgrid[0 : region_mask.shape[0], 0 : region_mask.shape[1]]
    valid = region_mask > 0
    if not np.any(valid):
        return np.zeros_like(yy, dtype=np.float64)
    y0, y1 = np.percentile(yy[valid], [2.0, 98.0])
    if y1 <= y0:
        return np.full_like(yy, 0.5, dtype=np.float64)
    return np.clip((yy - y0) / (y1 - y0), 0.0, 1.0).astype(np.float64)


def _build_reflectance(
    width: int,
    height: int,
    object_mask: np.ndarray,
    region_mask: np.ndarray,
    specs: list[RegionSpec],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[int, np.ndarray]]:
    """构造线性反射率、厚度代理和逐区实际平均 Lab 真值。"""
    body_linear = np.array([0.485, 0.418, 0.337], dtype=np.float64)
    reflectance = np.zeros((height, width, 3), dtype=np.float64)
    background = np.array([0.012, 0.014, 0.018], dtype=np.float64)
    reflectance[:] = background
    reflectance[object_mask] = body_linear

    yy, xx = np.mgrid[0:height, 0:width]
    body_texture = (
        1.0
        + 0.012 * np.sin(xx / 17.0) * np.cos(yy / 23.0)
        + 0.006 * np.sin((xx + 3.0 * yy) / 31.0)
    )
    reflectance[object_mask] *= body_texture[object_mask][:, None]

    thickness = _thickness_profile(region_mask)
    actual_mean_labs: dict[int, np.ndarray] = {}
    for spec in specs:
        region = region_mask == spec.id
        if not np.any(region):
            continue
        local_t = thickness[region]
        local_t = (local_t - float(local_t.min())) / max(float(local_t.max() - local_t.min()), 1e-6)
        design = np.asarray(spec.design_lab, dtype=np.float64)
        delta = np.zeros((region.sum(), 3), dtype=np.float64)
        delta += (local_t[:, None] - 0.5) * np.array([1.1, 0.2, 0.7])

        if spec.fault_type == "recipe":
            delta += np.asarray(spec.recipe_shift, dtype=np.float64)
        elif spec.fault_type == "thickness":
            delta += np.array([6.0, 1.0, 4.0])
            delta += (local_t[:, None] - 0.5) * np.array([10.0, 1.4, 7.0])

        pixel_lab = design + delta
        pixel_linear = lab_to_linear_rgb(pixel_lab)
        reflectance[region] = pixel_linear
        actual_mean_labs[spec.id] = pixel_lab.mean(axis=0)

    return reflectance, thickness, body_linear, actual_mean_labs


def _highlight_field(
    width: int,
    height: int,
    spec: RegionSpec,
    light_name: str,
) -> np.ndarray:
    cx, cy = spec.center
    rx, ry = spec.radii
    offsets = {
        "warm": (-0.37, -0.28),
        "cool": (0.31, -0.34),
        "neutral": (-0.04, -0.43),
    }
    ox, oy = offsets[light_name]

    strength = 0.025 if spec.fault_type != "reflection" else 0.205
    if spec.id == 1:
        strength = 0.016
    elif spec.id == 3:
        strength = 0.035

    yy, xx = np.mgrid[0:height, 0:width]
    field = np.zeros((height, width), dtype=np.float64)
    for arc_offset, arc_weight in ((-0.28, 0.60), (0.0, 1.0), (0.28, 0.60)):
        hx = cx + (ox + arc_offset) * rx
        hy = cy + (oy + 0.11 * arc_offset**2) * ry
        sx = max(8.0, 0.105 * rx)
        sy = max(5.0, 0.060 * ry)
        g = np.exp(-0.5 * (((xx - hx) / sx) ** 2 + ((yy - hy) / sy) ** 2))
        field += strength * arc_weight * g

    common = np.exp(
        -0.5
        * (
            ((xx - (cx - 0.05 * rx)) / max(8.0, 0.12 * rx)) ** 2
            + ((yy - (cy - 0.43 * ry)) / max(5.0, 0.035 * ry)) ** 2
        )
    )
    field += strength * 0.12 * common
    return field


def _build_specular(
    width: int,
    height: int,
    object_mask: np.ndarray,
    specs: list[RegionSpec],
) -> dict[str, np.ndarray]:
    specular = {name: np.zeros((height, width), dtype=np.float64) for name in LIGHT_NAMES}
    for spec in specs:
        for light_name in LIGHT_NAMES:
            specular[light_name] += _highlight_field(width, height, spec, light_name)
    for name in LIGHT_NAMES:
        specular[name] *= object_mask.astype(np.float64)
    return specular


def _quantize_srgb(rgb: np.ndarray) -> np.ndarray:
    return np.rint(np.clip(rgb, 0.0, 1.0) * 255.0).astype(np.uint8)


def generate_sample(
    seed: int = DEFAULT_SEED,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
    sample_id: str | None = None,
) -> GeneratedSample:
    if width < 240 or height < 180:
        raise ValueError("样本尺寸至少为 240×180。")
    sample_id = sample_id or f"ceramic-seed-{seed}"
    specs = _region_specs(width, height)

    object_mask = _ellipse_mask(width, height, (width / 2.0, height / 2.0), (width * 0.46875, height * 0.46875), exponent=4.0)
    region_mask = np.zeros((height, width), dtype=np.uint8)
    for spec in specs:
        patch = _ellipse_mask(width, height, spec.center, spec.radii, exponent=2.35)
        region_mask[patch & object_mask] = spec.id
    glaze_mask = region_mask > 0

    reflectance, thickness, body_linear, actual_mean_labs = _build_reflectance(
        width, height, object_mask, region_mask, specs
    )
    specular_amplitude = _build_specular(width, height, glaze_mask, specs)

    bg_rgb = linear_to_srgb(np.array([0.014, 0.016, 0.021]))
    images_linear: dict[str, np.ndarray] = {}
    images_srgb: dict[str, np.ndarray] = {}
    diffuse_linear: dict[str, np.ndarray] = {}
    specular_linear: dict[str, np.ndarray] = {}
    specular_masks: dict[str, np.ndarray] = {}
    specular_truth_mask = np.zeros((height, width), dtype=bool)

    for light_name in LIGHT_NAMES:
        light = LIGHT_COLORS[light_name] * LIGHT_INTENSITIES[light_name]
        diffuse = reflectance * light[None, None, :]
        specular = specular_amplitude[light_name][:, :, None] * light[None, None, :]
        scene = diffuse + specular

        # 轻微失焦：固定 σ，避免不同光源得到不同清晰度。
        scene = _gaussian_blur(scene, sigma=0.62)
        scene[~object_mask] = bg_rgb[None, :] * LIGHT_INTENSITIES[light_name]

        sensor_rng = np.random.default_rng((int(seed) * 1009 + LIGHT_NAMES.index(light_name) * 7919) & 0xFFFFFFFF)
        shot = sensor_rng.normal(0.0, 1.0, size=(height, width, 3)) * np.sqrt(np.maximum(scene, 0.0))
        shot *= 0.0045
        read = sensor_rng.normal(0.0, 0.0018, size=(height, width, 3))
        noisy = np.clip(scene + shot + read, 0.0, None)

        images_linear[light_name] = noisy.astype(np.float32)
        images_srgb[light_name] = _quantize_srgb(linear_to_srgb(noisy))
        diffuse_linear[light_name] = diffuse.astype(np.float32)
        specular_linear[light_name] = specular.astype(np.float32)
        spec_mask = specular_amplitude[light_name] > 0.010
        specular_masks[light_name] = spec_mask
        specular_truth_mask |= spec_mask

    design_labs = {spec.id: np.asarray(spec.design_lab, dtype=np.float64) for spec in specs}
    truth_mean_labs = {rid: lab for rid, lab in actual_mean_labs.items()}
    fault_types = {spec.id: spec.fault_type for spec in specs}

    manifest = {
        "schema_version": 1,
        "sample_id": sample_id,
        "seed": int(seed),
        "width": int(width),
        "height": int(height),
        "light_order": list(LIGHT_NAMES),
        "light_labels": {"warm": "暖光", "cool": "冷光", "neutral": "中性光"},
        "light_color_truth": {name: [float(v) for v in LIGHT_COLORS[name]] for name in LIGHT_NAMES},
        "light_intensity_truth": dict(LIGHT_INTENSITIES),
        "body_srgb8": [int(v) for v in BODY_SRGB8],
        "regions": [
            {
                "id": spec.id,
                "name": spec.name,
                "center": [float(v) for v in spec.center],
                "radii": [float(v) for v in spec.radii],
                "design_lab": [float(v) for v in spec.design_lab],
                "fault_type": spec.fault_type,
                "recipe_shift": [float(v) for v in spec.recipe_shift],
            }
            for spec in specs
        ],
        "truth": {
            "actual_mean_lab": {
                str(rid): [float(v) for v in lab] for rid, lab in truth_mean_labs.items()
            },
            "fault_types": {str(rid): fault for rid, fault in fault_types.items()},
            "analysis_independent": True,
            "description": "反射率、漫/镜面分量与配方偏差在渲染前解析构造。",
        },
        "hashes": {
            "object_mask": _sha256_array(object_mask.astype(np.uint8)),
            "region_mask": _sha256_array(region_mask),
            "thickness_proxy": _sha256_array(thickness.astype(np.float32)),
            "warm": _sha256_array(images_srgb["warm"]),
            "cool": _sha256_array(images_srgb["cool"]),
            "neutral": _sha256_array(images_srgb["neutral"]),
        },
    }

    return GeneratedSample(
        sample_id=sample_id,
        seed=int(seed),
        width=int(width),
        height=int(height),
        images_srgb=images_srgb,
        images_linear=images_linear,
        object_mask=object_mask,
        region_mask=region_mask,
        region_specs=specs,
        diffuse_linear=diffuse_linear,
        specular_linear=specular_linear,
        specular_mask=specular_masks,
        specular_truth_mask=specular_truth_mask,
        thickness_proxy=thickness.astype(np.float32),
        light_color_truth={name: LIGHT_COLORS[name].copy() for name in LIGHT_NAMES},
        light_intensity_truth=dict(LIGHT_INTENSITIES),
        truth_region_labs=design_labs,
        truth_actual_mean_lab=truth_mean_labs,
        truth_fault_types=fault_types,
        manifest=manifest,
    )


def _write_gray(path: Path, array: np.ndarray) -> None:
    Image.fromarray(array.astype(np.uint8), mode="L").save(path)


def save_generated_sample(sample: GeneratedSample, output_dir: str | Path) -> Path:
    root = Path(output_dir)
    (root / "images").mkdir(parents=True, exist_ok=True)
    (root / "masks").mkdir(parents=True, exist_ok=True)
    (root / "truth").mkdir(parents=True, exist_ok=True)

    for light_name in LIGHT_NAMES:
        Image.fromarray(sample.images_srgb[light_name], mode="RGB").save(
            root / "images" / f"{light_name}.png"
        )

    _write_gray(root / "masks" / "object_mask.png", sample.object_mask.astype(np.uint8) * 255)
    _write_gray(root / "masks" / "glaze_region_mask.png", sample.region_mask)

    np.savez_compressed(
        root / "truth" / "components.npz",
        object_mask=sample.object_mask.astype(np.uint8),
        region_mask=sample.region_mask,
        thickness_proxy=sample.thickness_proxy,
        specular_truth_mask=sample.specular_truth_mask.astype(np.uint8),
        **{f"diffuse_{name}": sample.diffuse_linear[name] for name in LIGHT_NAMES},
        **{f"specular_{name}": sample.specular_linear[name] for name in LIGHT_NAMES},
        **{f"specular_mask_{name}": sample.specular_mask[name].astype(np.uint8) for name in LIGHT_NAMES},
    )

    with (root / "manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(sample.manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")

    return root


def image_hash(array: np.ndarray) -> str:
    return _sha256_array(np.asarray(array))


def region_truth_table(sample: GeneratedSample) -> dict[int, dict[str, object]]:
    table: dict[int, dict[str, object]] = {}
    for spec in sample.region_specs:
        design = np.asarray(spec.design_lab)
        actual = sample.truth_actual_mean_lab[spec.id]
        table[spec.id] = {
            "fault_type": spec.fault_type,
            "design_lab": design,
            "actual_mean_lab": actual,
            "recipe_shift": np.asarray(spec.recipe_shift),
        }
    return table


def iter_regions(sample: GeneratedSample) -> Iterable[RegionSpec]:
    return iter(sample.region_specs)

