from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from .config import Config
from .image_ops import mask_boundary
from .io_utils import array_fingerprint, ensure_dir, write_csv, write_json, write_png


def _polyline_distance_squared(x: np.ndarray, y: np.ndarray, points: np.ndarray) -> np.ndarray:
    distance_sq = np.full(x.shape, np.inf, dtype=np.float64)
    for start, end in zip(points[:-1], points[1:]):
        vx = float(end[0] - start[0])
        vy = float(end[1] - start[1])
        length_sq = vx * vx + vy * vy
        if length_sq <= 1e-12:
            continue
        tx = x - float(start[0])
        ty = y - float(start[1])
        t = (tx * vx + ty * vy) / length_sq
        np.clip(t, 0.0, 1.0, out=t)
        projected_x = float(start[0]) + t * vx
        projected_y = float(start[1]) + t * vy
        segment_d2 = (x - projected_x) ** 2 + (y - projected_y) ** 2
        np.minimum(distance_sq, segment_d2, out=distance_sq)
    return distance_sq


def _sample_boundary_truth(
    stroke: dict[str, Any],
    sigma: float,
    core_alpha: float,
    boundary_threshold: float,
    step_px: float = 4.0,
) -> list[dict[str, Any]]:
    points = np.asarray(stroke["points_xy"], dtype=np.float64)
    width = float(stroke["width_px"])
    half_width = width / 2.0
    samples: list[dict[str, Any]] = []
    for segment_index, (start, end) in enumerate(zip(points[:-1], points[1:])):
        vector = end - start
        length = float(np.hypot(vector[0], vector[1]))
        if length <= 1e-9:
            continue
        tangent_x = vector[0] / length
        tangent_y = vector[1] / length
        normal_x = -tangent_y
        normal_y = tangent_x
        count = max(2, int(math.ceil(length / step_px)) + 1)
        parameters = np.linspace(0.0, 1.0, count, endpoint=(segment_index == len(points) - 2))
        for t in parameters:
            center_x = float(start[0] + t * vector[0])
            center_y = float(start[1] + t * vector[1])
            for side in (-1, 1):
                outward_x = normal_x * side
                outward_y = normal_y * side
                nominal_x = center_x + outward_x * half_width
                nominal_y = center_y + outward_y * half_width
                contour_offset = sigma * np.sqrt(
                    max(0.0, 2.0 * np.log(core_alpha / boundary_threshold))
                )
                samples.append(
                    {
                        "stroke_id": int(stroke["id"]),
                        "segment_index": int(segment_index),
                        "side": int(side),
                        "sample_x": round(center_x, 4),
                        "sample_y": round(center_y, 4),
                        "nominal_boundary_x": round(nominal_x, 4),
                        "nominal_boundary_y": round(nominal_y, 4),
                        "normal_x": round(outward_x, 6),
                        "normal_y": round(outward_y, 6),
                        "gradient_offset_truth_px": round(float(sigma), 4),
                        "contour_offset_truth_px": round(float(contour_offset), 4),
                    }
                )
    return samples

def generate_sample(config: Config) -> Path:
    raw = config.raw
    height = config.height
    width = config.width
    seed = config.seed
    sample_dir = config.sample_dir
    ensure_dir(sample_dir)
    ensure_dir(sample_dir / "layers")
    ensure_dir(sample_dir / "strokes")

    rng = np.random.default_rng(seed)
    y_grid, x_grid = np.mgrid[0:height, 0:width].astype(np.float64)

    paper_cfg = raw["paper"]
    shading = float(paper_cfg["shading_amplitude"]) * (
        0.62 * np.sin(2.0 * np.pi * (0.0061 * x_grid + 0.0043 * y_grid) + seed * 0.013)
        + 0.38 * np.cos(2.0 * np.pi * (0.0037 * x_grid - 0.0051 * y_grid) + 1.7)
    )
    paper_float = (
        float(paper_cfg["base_gray"])
        + shading
        + rng.normal(0.0, float(paper_cfg["noise_sigma"]), size=(height, width))
    )
    paper_layer = np.clip(np.rint(paper_float), 0, 255).astype(np.uint8)

    fiber_cfg = raw["fiber"]
    period = float(fiber_cfg["period_px"])
    direction_deg = float(fiber_cfg["direction_deg"])
    direction_rad = np.deg2rad(direction_deg)
    stripe_direction_x = np.cos(direction_rad)
    stripe_direction_y = np.sin(direction_rad)
    normal_x = -stripe_direction_y
    normal_y = stripe_direction_x
    phase_field = (
        2.0 * np.pi * (x_grid * normal_x + y_grid * normal_y) / period
        + float(fiber_cfg["phase_rad"])
    )
    fiber_modulation = float(fiber_cfg["amplitude"]) * np.sin(phase_field)
    for harmonic in fiber_cfg.get("harmonics", []):
        multiplier = float(harmonic["multiplier"])
        fiber_modulation += float(harmonic["amplitude"]) * np.sin(
            multiplier * phase_field + float(harmonic.get("phase_rad", 0.0))
        )
    fiber_modulation += rng.normal(0.0, float(fiber_cfg["noise_sigma"]), size=(height, width))
    fiber_layer = np.clip(np.rint(128.0 + fiber_modulation), 0, 255).astype(np.uint8)

    ink_cfg = raw["ink"]
    core_alpha = float(ink_cfg["core_alpha"])
    bleed_sigma = float(ink_cfg["bleed_sigma_px"])
    boundary_threshold = float(ink_cfg["boundary_threshold"])

    stroke_fields: list[dict[str, Any]] = []
    all_boundary_samples: list[dict[str, Any]] = []
    for stroke in raw["strokes"]:
        points = np.asarray(stroke["points_xy"], dtype=np.float64)
        distance_sq = _polyline_distance_squared(x_grid, y_grid, points)
        distance = np.sqrt(distance_sq)
        half_width = float(stroke["width_px"]) / 2.0
        mask = (distance <= half_width).astype(np.uint8)
        outside_distance = np.maximum(distance - half_width, 0.0)
        bleed_profile = np.exp(-(outside_distance * outside_distance) / (2.0 * bleed_sigma * bleed_sigma))
        alpha = core_alpha * bleed_profile
        bleed_region = (alpha >= boundary_threshold).astype(np.uint8)
        samples = _sample_boundary_truth(
            stroke, bleed_sigma, core_alpha, boundary_threshold
        )
        all_boundary_samples.extend(samples)
        stroke_fields.append(
            {
                "id": int(stroke["id"]),
                "order": int(stroke["order"]),
                "render_rank": int(stroke.get("render_rank", stroke["order"])),
                "width_px": float(stroke["width_px"]),
                "ink_gray": int(stroke["ink_gray"]),
                "mask": mask,
                "alpha": alpha,
                "bleed_region": bleed_region,
                "distance": distance,
                "boundary_sample_count": len(samples),
            }
        )

    paper_with_fiber = paper_layer.astype(np.float64) + (fiber_layer.astype(np.float64) - 128.0)
    scan_float = paper_with_fiber.copy()
    ink_canvas = np.full((height, width), 255.0, dtype=np.float64)
    for stroke in sorted(stroke_fields, key=lambda item: item["render_rank"]):
        alpha = stroke["alpha"]
        ink_gray = float(stroke["ink_gray"])
        scan_float = scan_float * (1.0 - alpha) + ink_gray * alpha
        ink_canvas = ink_canvas * (1.0 - alpha) + ink_gray * alpha

    scan_float += rng.normal(0.0, float(ink_cfg.get("scan_noise_sigma", 0.0)), size=(height, width))
    scan = np.clip(np.rint(scan_float), 0, 255).astype(np.uint8)
    ink_layer = np.clip(np.rint(ink_canvas), 0, 255).astype(np.uint8)

    ordered_by_id = sorted(stroke_fields, key=lambda item: item["id"])
    stroke_masks = np.stack([item["mask"] for item in ordered_by_id], axis=0).astype(np.uint8)
    stroke_order = np.asarray([item["order"] for item in ordered_by_id], dtype=np.int64)
    bleed_boundary_mask = np.maximum.reduce([item["bleed_region"] for item in stroke_fields]).astype(np.uint8)
    bleed_contour_mask = mask_boundary(bleed_boundary_mask).astype(np.uint8)

    write_png(sample_dir / "layers" / "paper_base.png", paper_layer)
    write_png(sample_dir / "layers" / "fiber_texture.png", fiber_layer)
    write_png(sample_dir / "layers" / "ink_layer.png", ink_layer)
    write_png(sample_dir / "layers" / "scan.png", scan)
    write_png(sample_dir / "layers" / "bleed_region_mask.png", bleed_boundary_mask * 255)
    write_png(sample_dir / "layers" / "bleed_boundary_mask.png", bleed_contour_mask * 255)
    write_png(sample_dir / "layers" / "bleed_contour.png", bleed_contour_mask * 255)
    for item in ordered_by_id:
        stroke_id = item["id"]
        write_png(
            sample_dir / "strokes" / f"stroke_{stroke_id:02d}_mask.png",
            item["mask"] * 255,
        )

    np.savez_compressed(
        sample_dir / "sample_bundle.npz",
        paper_layer=paper_layer,
        fiber_layer=fiber_layer,
        ink_layer=ink_layer,
        scan=scan,
        stroke_masks=stroke_masks,
        bleed_boundary_mask=bleed_boundary_mask,
        bleed_contour_mask=bleed_contour_mask,
        stroke_order=stroke_order,
        texture_period_px=np.asarray(period, dtype=np.float64),
        texture_direction_deg=np.asarray(direction_deg, dtype=np.float64),
        seed=np.asarray(seed, dtype=np.int64),
    )

    write_csv(
        sample_dir / "bleed_boundary_samples.csv",
        all_boundary_samples,
        fields=[
            "stroke_id",
            "segment_index",
            "side",
            "sample_x",
            "sample_y",
            "nominal_boundary_x",
            "nominal_boundary_y",
            "normal_x",
            "normal_y",
            "gradient_offset_truth_px",
            "contour_offset_truth_px",
        ],
    )

    annotation_sequence = [
        int(stroke["id"])
        for stroke in sorted(raw["strokes"], key=lambda item: int(item["order"]))
    ]
    render_sequence = [
        int(stroke["id"])
        for stroke in sorted(raw["strokes"], key=lambda item: int(item.get("render_rank", item["order"])))
    ]
    reversed_check = raw.get("known_order_check", {})
    ground_truth = {
        "sample_id": raw["sample_id"],
        "seed": seed,
        "conventions": {
            "coordinates": "x is column to the right; y is row downward",
            "direction_deg": "fiber stripe orientation measured from +x axis, folded to [0,180)",
            "mask_labels": {"0": "paper", "1": "ink"},
            "offset_positive_direction": "outward normal from nominal stroke boundary into bleed",
        },
        "texture": {
            "period_px": period,
            "direction_deg": direction_deg,
            "wavevector_xy_cycles_per_px": [normal_x / period, normal_y / period],
            "harmonics": fiber_cfg.get("harmonics", []),
        },
        "bleed": {
            "sigma_px": bleed_sigma,
            "core_alpha": core_alpha,
            "boundary_threshold": boundary_threshold,
            "per_stroke": {
                str(item["id"]): {
                    "gradient_offset_truth_px": bleed_sigma,
                    "contour_offset_truth_px": float(
                        bleed_sigma * np.sqrt(2.0 * np.log(core_alpha / boundary_threshold))
                    ),
                    "boundary_sample_count": item["boundary_sample_count"],
                }
                for item in stroke_fields
            },
        },
        "strokes": [
            {
                "id": int(stroke["id"]),
                "order": int(stroke["order"]),
                "render_rank": int(stroke.get("render_rank", stroke["order"])),
                "width_px": float(stroke["width_px"]),
                "ink_gray": int(stroke["ink_gray"]),
                "points_xy": stroke["points_xy"],
            }
            for stroke in raw["strokes"]
        ],
        "order_truth": {
            "annotation_sequence": annotation_sequence,
            "render_sequence": render_sequence,
            "injected_reversed_pairs": reversed_check.get("injected_reversed_pairs", []),
            "expected_reversed_stroke_ids": reversed_check.get("expected_reversed_stroke_ids", []),
        },
    }
    write_json(sample_dir / "ground_truth.json", ground_truth)
    write_json(sample_dir / "stroke_order.json", {
        "annotation_sequence": annotation_sequence,
        "labels": [
            {"stroke_id": int(stroke["id"]), "order": int(stroke["order"])}
            for stroke in sorted(raw["strokes"], key=lambda item: int(item["order"]))
        ],
    })
    write_json(sample_dir / "generation_config.json", raw)

    manifest = {
        "sample_id": raw["sample_id"],
        "generated_by": "calligraphy_pipeline.synthetic.generate_sample",
        "seed": seed,
        "width": width,
        "height": height,
        "deterministic": True,
        "files": {
            "bundle": "sample_bundle.npz",
            "paper_layer": "layers/paper_base.png",
            "fiber_layer": "layers/fiber_texture.png",
            "ink_layer": "layers/ink_layer.png",
            "scan": "layers/scan.png",
            "bleed_boundary_mask": "layers/bleed_boundary_mask.png",
            "bleed_region_mask": "layers/bleed_region_mask.png",
            "boundary_truth_csv": "bleed_boundary_samples.csv",
            "ground_truth": "ground_truth.json",
            "stroke_order": "stroke_order.json",
        },
        "label_convention": {
            "npz_masks": {0: "paper", 1: "ink"},
            "png_masks": {0: "paper", 255: "ink"},
        },
        "layer_fingerprints": {
            "paper_layer_sha256": array_fingerprint(paper_layer),
            "fiber_layer_sha256": array_fingerprint(fiber_layer),
            "ink_layer_sha256": array_fingerprint(ink_layer),
            "scan_sha256": array_fingerprint(scan),
            "stroke_masks_sha256": array_fingerprint(stroke_masks),
        },
    }
    write_json(sample_dir / "sample_manifest.json", manifest)
    return sample_dir
