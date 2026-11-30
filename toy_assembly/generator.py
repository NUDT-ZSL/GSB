from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from .utils import save_gray, save_rgb, save_rgba, write_json


CANVAS_WIDTH = 480
CANVAS_HEIGHT = 360
SUPERSAMPLE = 3


PART_SPECS: list[dict[str, Any]] = [
    {
        "id": "base_plate",
        "name": "蓝色底板",
        "step": 1,
        "color_hint": [42, 103, 184],
        "material": "opaque",
        "kind": "block",
        "opacity": 1.0,
        "shape": ("rounded_rect", (64, 151, 331, 276, 8)),
        "dependencies": [],
    },
    {
        "id": "red_brick",
        "name": "红色积木",
        "step": 2,
        "color_hint": [205, 66, 58],
        "material": "opaque",
        "kind": "block",
        "opacity": 1.0,
        "shape": ("rounded_rect", (94, 91, 226, 207, 7)),
        "dependencies": ["base_plate"],
    },
    {
        "id": "yellow_brick",
        "name": "黄色积木",
        "step": 3,
        "color_hint": [236, 176, 45],
        "material": "opaque",
        "kind": "block",
        "opacity": 1.0,
        "shape": ("rounded_rect", (201, 86, 337, 207, 7)),
        "dependencies": ["base_plate", "red_brick"],
    },
    {
        "id": "green_brick",
        "name": "绿色积木",
        "step": 4,
        "color_hint": [41, 148, 93],
        "material": "opaque",
        "kind": "block",
        "opacity": 1.0,
        "shape": ("rounded_rect", (277, 181, 421, 271, 8)),
        "dependencies": ["base_plate", "yellow_brick"],
    },
    {
        "id": "clear_clamp",
        "name": "半透明卡扣",
        "step": 5,
        "color_hint": [71, 215, 231],
        "material": "translucent",
        "kind": "clip",
        "opacity": 0.58,
        "shape": ("clip", (68, 24, 309, 87, 0.42)),
        "dependencies": ["red_brick", "yellow_brick"],
    },
    {
        "id": "sticker_star",
        "name": "贴纸高光",
        "step": 6,
        "color_hint": [255, 226, 98],
        "material": "translucent_highlight",
        "kind": "sticker",
        "opacity": 0.72,
        "shape": ("star", (395, 84, 45, 19)),
        "dependencies": [],
    },
]


VIEW_SPECS = [
    {"id": "front", "shift": (0.0, 0.0), "scale": 1.0, "rotation_deg": 0.0},
    {"id": "oblique_left", "shift": (-13.0, 10.0), "scale": 0.955, "rotation_deg": -2.2},
    {"id": "oblique_right", "shift": (16.0, -7.0), "scale": 1.025, "rotation_deg": 2.4},
]


def _rounded_rect_mask(
    width: int, height: int, box: tuple[float, float, float, float, float]
) -> np.ndarray:
    x0, y0, x1, y1, radius = box
    scale = SUPERSAMPLE
    image = Image.new("L", (width * scale, height * scale), 0)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        tuple(int(round(value * scale)) for value in (x0, y0, x1, y1)),
        radius=int(round(radius * scale)),
        fill=255,
    )
    return _downsample_mask(image, width, height)


def _star_mask(
    width: int, height: int, shape: tuple[float, float, float, float]
) -> np.ndarray:
    cx, cy, outer, inner = shape
    scale = SUPERSAMPLE
    points: list[tuple[float, float]] = []
    for index in range(10):
        radius = outer if index % 2 == 0 else inner
        angle = -math.pi / 2.0 + index * math.pi / 5.0
        points.append(
            ((cx + radius * math.cos(angle)) * scale, (cy + radius * math.sin(angle)) * scale)
        )
    image = Image.new("L", (width * scale, height * scale), 0)
    draw = ImageDraw.Draw(image)
    draw.polygon(points, fill=255)
    return _downsample_mask(image, width, height)


def _clip_mask(
    width: int, height: int, shape: tuple[float, float, float, float, float]
) -> np.ndarray:
    x0, y0, x1, y1, bar_fraction = shape
    bar_height = max(14.0, (y1 - y0) * bar_fraction)
    left_width = max(20.0, (x1 - x0) * 0.12)
    right_width = left_width
    scale = SUPERSAMPLE
    image = Image.new("L", (width * scale, height * scale), 0)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        tuple(int(round(value * scale)) for value in (x0, y0, x1, y0 + bar_height)),
        radius=int(round(8 * scale)),
        fill=255,
    )
    draw.rounded_rectangle(
        tuple(
            int(round(value * scale))
            for value in (x0 + 5, y0 + bar_height - 7, x0 + 5 + left_width, y1)
        ),
        radius=int(round(7 * scale)),
        fill=255,
    )
    draw.rounded_rectangle(
        tuple(
            int(round(value * scale))
            for value in (x1 - 5 - right_width, y0 + bar_height - 7, x1 - 5, y1)
        ),
        radius=int(round(7 * scale)),
        fill=255,
    )
    return _downsample_mask(image, width, height)


def _downsample_mask(image: Image.Image, width: int, height: int) -> np.ndarray:
    resized = image.resize((width, height), resample=Image.Resampling.LANCZOS)
    return np.asarray(resized, dtype=np.float32) / 255.0


def _part_coverage(part: dict[str, Any]) -> np.ndarray:
    shape_name, parameters = part["shape"]
    if shape_name == "rounded_rect":
        return _rounded_rect_mask(CANVAS_WIDTH, CANVAS_HEIGHT, parameters)
    if shape_name == "clip":
        return _clip_mask(CANVAS_WIDTH, CANVAS_HEIGHT, parameters)
    if shape_name == "star":
        return _star_mask(CANVAS_WIDTH, CANVAS_HEIGHT, parameters)
    raise ValueError(f"Unsupported shape: {shape_name}")


def _affine_inverse(view: dict[str, Any]) -> tuple[float, float, float, float, float, float]:
    cx = CANVAS_WIDTH / 2.0
    cy = CANVAS_HEIGHT / 2.0
    angle = math.radians(view["rotation_deg"])
    scale = view["scale"]
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    tx = view["shift"][0]
    ty = view["shift"][1]

    # Forward transform: destination = R * scale * (source - center) + center + shift.
    a = scale * cos_a
    b = -scale * sin_a
    c = cx + tx - a * cx - b * cy
    d = scale * sin_a
    e = scale * cos_a
    f = cy + ty - d * cx - e * cy
    determinant = a * e - b * d
    inv_a = e / determinant
    inv_b = -b / determinant
    inv_d = -d / determinant
    inv_e = a / determinant
    inv_c = -(inv_a * c + inv_b * f)
    inv_f = -(inv_d * c + inv_e * f)
    return inv_a, inv_b, inv_c, inv_d, inv_e, inv_f


def _transform_coverage(coverage: np.ndarray, view: dict[str, Any]) -> np.ndarray:
    image = Image.fromarray(np.clip(coverage * 255.0, 0, 255).astype(np.uint8), mode="L")
    transformed = image.transform(
        (CANVAS_WIDTH, CANVAS_HEIGHT),
        Image.Transform.AFFINE,
        _affine_inverse(view),
        resample=Image.Resampling.BILINEAR,
        fillcolor=0,
    )
    result = np.asarray(transformed, dtype=np.float32) / 255.0
    # A gentle threshold removes bilinear trails one pixel beyond the support.
    result[result < 0.008] = 0.0
    return result


def _paper_background(rng: np.random.Generator, view_index: int) -> np.ndarray:
    yy, xx = np.mgrid[0:CANVAS_HEIGHT, 0:CANVAS_WIDTH].astype(np.float32)
    phase = view_index * 0.71
    base = np.empty((CANVAS_HEIGHT, CANVAS_WIDTH, 3), dtype=np.float32)
    base[..., 0] = 0.845 + 0.030 * (xx / CANVAS_WIDTH) + 0.012 * np.sin(xx / 81.0 + phase)
    base[..., 1] = 0.800 + 0.025 * (yy / CANVAS_HEIGHT) + 0.010 * np.sin(yy / 67.0 - phase)
    base[..., 2] = 0.735 + 0.018 * ((xx + yy) / (CANVAS_WIDTH + CANVAS_HEIGHT))

    wrinkle = (
        0.014 * np.sin(xx / 31.0 + yy / 77.0 + phase)
        + 0.010 * np.sin(yy / 23.0 - xx / 109.0 + 1.7 * phase)
        + 0.006 * np.cos((xx + 2.0 * yy) / 18.0 + 0.9)
    )
    base += wrinkle[..., None]

    noise = ndimage.gaussian_filter(rng.normal(0.0, 0.018, (CANVAS_HEIGHT, CANVAS_WIDTH)), 1.15)
    base += noise[..., None]

    radius = np.sqrt(((xx - CANVAS_WIDTH * 0.48) / CANVAS_WIDTH) ** 2 + ((yy - CANVAS_HEIGHT * 0.48) / CANVAS_HEIGHT) ** 2)
    vignette = np.clip((radius - 0.38) * 0.12, 0.0, 0.045)
    base -= vignette[..., None]
    return np.clip(base, 0.0, 1.0)


def _bbox_from_mask(mask: np.ndarray, margin: int) -> list[int]:
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return [0, 0, 1, 1]
    x0 = max(0, int(xs.min()) - margin)
    y0 = max(0, int(ys.min()) - margin)
    x1 = min(CANVAS_WIDTH - 1, int(xs.max()) + margin)
    y1 = min(CANVAS_HEIGHT - 1, int(ys.max()) + margin)
    return [x0, y0, x1, y1]


def _rgb_bytes(color: list[float]) -> np.ndarray:
    return np.clip(np.rint(np.asarray(color, dtype=np.float32) * 255.0), 0, 255).astype(np.uint8)


def generate_dataset(
    output_dir: str | Path,
    seed: int = 20261130,
    color_overrides: dict[str, list[int]] | None = None,
) -> dict[str, Any]:
    """Generate a deterministic synthetic toy assembly dataset.

    The returned dictionary is also persisted as ``dataset.json``.  All paths in
    that file are relative to the dataset directory.
    """

    color_overrides = color_overrides or {}
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)

    parts = [dict(part) for part in PART_SPECS]
    for part in parts:
        if part["id"] in color_overrides:
            override = [int(value) for value in color_overrides[part["id"]]]
            if len(override) != 3 or any(value < 0 or value > 255 for value in override):
                raise ValueError(f"Invalid RGB override for {part['id']}: {override}")
            part["color_hint"] = override

    steps = [{"step": part["step"], "part_id": part["id"]} for part in parts]
    manifest: dict[str, Any] = {
        "format": "toy-assembly-v1",
        "seed": int(seed),
        "generator": "toy_assembly.generator",
        "generation": {"color_overrides": color_overrides},
        "canvas": {"width": CANVAS_WIDTH, "height": CANVAS_HEIGHT},
        "steps": steps,
        "parts": [
            {
                "id": part["id"],
                "name": part["name"],
                "step": part["step"],
                "color_hint": list(part["color_hint"]),
                "material": part["material"],
                "kind": part["kind"],
                "opacity": float(part["opacity"]),
                "dependencies": list(part["dependencies"]),
            }
            for part in parts
        ],
        "views": [],
    }

    base_coverages = {part["id"]: _part_coverage(part) for part in parts}
    for view_index, view in enumerate(VIEW_SPECS):
        view_dir = output / view["id"]
        truth_dir = view_dir / "truth"
        truth_dir.mkdir(parents=True, exist_ok=True)

        coverages = {
            part["id"]: _transform_coverage(base_coverages[part["id"]], view) for part in parts
        }
        rng = np.random.default_rng(seed + 1009 * view_index + 17)
        background = _paper_background(rng, view_index)

        union = np.clip(np.sum([coverages[part["id"]] for part in parts], axis=0), 0.0, 1.0)
        shadow_source = ndimage.gaussian_filter(
            np.asarray(
                Image.fromarray(np.clip(union * 255.0, 0, 255).astype(np.uint8), mode="L").transform(
                    (CANVAS_WIDTH, CANVAS_HEIGHT),
                    Image.Transform.AFFINE,
                    (1.0, 0.0, -4.0, 0.0, 1.0, -7.0),
                    resample=Image.Resampling.BILINEAR,
                    fillcolor=0,
                ),
                dtype=np.float32,
            )
            / 255.0,
            sigma=6.5,
        )
        shadow_strength = 0.22 * np.clip(shadow_source * 2.5, 0.0, 1.0)
        background = np.clip(background * (1.0 - shadow_strength[..., None]), 0.0, 1.0)

        sample = background.copy()
        effective_alphas: dict[str, np.ndarray] = {}
        for index, part in enumerate(parts):
            later_opaque = [candidate for candidate in parts[index + 1 :] if candidate["opacity"] >= 0.999]
            occlusion = np.ones((CANVAS_HEIGHT, CANVAS_WIDTH), dtype=np.float32)
            for occluder in later_opaque:
                occlusion *= 1.0 - coverages[occluder["id"]]
            intrinsic = np.clip(coverages[part["id"]] * float(part["opacity"]), 0.0, 1.0)
            effective_alphas[part["id"]] = intrinsic * occlusion

        # Render in assembly order.  Effective alphas make occluded lower layers vanish;
        # translucent upper layers still blend with the already assembled content.
        for part in parts:
            color = np.asarray(part["color_hint"], dtype=np.float32) / 255.0
            alpha = effective_alphas[part["id"]][..., None]
            sample = color[None, None, :] * alpha + sample * (1.0 - alpha)

        save_rgb(view_dir / "sample.png", sample)
        save_rgb(view_dir / "background.png", background)

        view_parts: dict[str, Any] = {}
        for part_index, part in enumerate(parts):
            part_id = part["id"]
            coverage = coverages[part_id]
            effective_alpha = effective_alphas[part_id]
            visible = (coverage > 0.5) & (effective_alpha > 0.29 * float(part["opacity"]))
            contour = coverage > 0.5
            part_truth_dir = truth_dir / part_id
            part_truth_dir.mkdir(parents=True, exist_ok=True)
            save_gray(part_truth_dir / "mask.png", visible.astype(np.float32))
            save_gray(part_truth_dir / "contour.png", contour.astype(np.float32))
            np.save(part_truth_dir / "alpha.npy", effective_alpha.astype(np.float32))
            rgba = np.empty((CANVAS_HEIGHT, CANVAS_WIDTH, 4), dtype=np.float32)
            rgba[..., :3] = np.asarray(part["color_hint"], dtype=np.float32) / 255.0
            rgba[..., 3] = effective_alpha
            save_rgba(part_truth_dir / "rgba.png", rgba)

            margin = 9 + ((seed + view_index * 31 + part_index * 13) % 10)
            bbox = _bbox_from_mask(contour, margin)
            view_parts[part_id] = {
                "bbox": bbox,
                "truth": {
                    "mask": f"{view['id']}/truth/{part_id}/mask.png",
                    "contour_mask": f"{view['id']}/truth/{part_id}/contour.png",
                    "alpha": f"{view['id']}/truth/{part_id}/alpha.npy",
                    "rgba": f"{view['id']}/truth/{part_id}/rgba.png",
                },
            }

        manifest["views"].append(
            {
                "id": view["id"],
                "image": f"{view['id']}/sample.png",
                "background": f"{view['id']}/background.png",
                "parts": view_parts,
            }
        )

    write_json(output / "dataset.json", manifest)
    return manifest

