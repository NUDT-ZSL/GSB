from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image

from dental_morph.common import (
    SCHEMA_VERSION,
    rasterize_polygon,
    project_canonical_coverage,
    resample_polyline,
    sha256_file,
    stable_float,
    stable_points,
    write_json,
)
from dental_morph.layout import FDI_ORDER, default_layout, slot_by_index


VIEW_PREFIXES = ("V00", "V01", "V02", "V03", "V04", "V05", "V06", "V07")
VIEW_INTERVALS = (
    (0.0, 575.0),
    (285.0, 960.0),
    (650.0, 1260.0),
    (990.0, 1600.0),
    (80.0, 1520.0),
    (415.0, 1130.0),
    (0.0, 790.0),
    (775.0, 1600.0),
)
VIEW_POSES = (
    (-18.0, -6.0, 2.4),
    (-9.0, 3.0, -1.6),
    (1.0, 8.0, 1.1),
    (16.0, -4.0, -2.8),
    (0.0, 12.0, 0.3),
    (-4.0, -9.0, -1.2),
    (-14.0, 2.0, 1.9),
    (12.0, -7.0, -2.1),
)


def _rng_for(seed: int, stream: int) -> np.random.Generator:
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence([abs(seed), int(seed < 0), stream])))


def _ellipse_points(center_x: float, center_y: float, radius_x: float, radius_y: float, count: int = 20) -> np.ndarray:
    angles = np.linspace(0.0, 2.0 * math.pi, count, endpoint=False)
    return np.column_stack(
        (center_x + radius_x * np.cos(angles), center_y + radius_y * np.sin(angles))
    )


def _tooth_geometry(
    slot: dict[str, Any],
    layout: dict[str, Any],
    slot_random: np.random.Generator,
) -> dict[str, Any]:
    spacing = float(layout["slot_spacing"])
    center_x = float(slot["center_x"]) + float(slot_random.uniform(-2.5, 2.5))
    arch_curve = 12.0 * math.cos((slot["slot_index"] - (len(FDI_ORDER) - 1) / 2.0) / (len(FDI_ORDER) - 1) * math.pi)
    half_width = spacing * float(slot_random.uniform(0.405, 0.435))
    top_y = 129.0 + arch_curve + float(slot_random.uniform(-4.0, 4.0))
    crown_height = float(slot_random.uniform(252.0, 274.0))
    bottom_y = top_y + crown_height
    phase = float(slot_random.uniform(0.0, 2.0 * math.pi))
    radial_asymmetry = float(slot_random.uniform(0.94, 1.06))
    angles = np.linspace(0.0, 2.0 * math.pi, 128, endpoint=False)
    cosine = np.cos(angles)
    sine = np.sin(angles)
    x_radius = half_width * (1.0 + 0.035 * np.sin(3.0 * angles + phase))
    y_radius = crown_height / 2.0
    outline_x = center_x + x_radius * np.sign(cosine) * np.abs(cosine) ** 0.48
    outline_y = top_y + y_radius + y_radius * np.sign(sine) * np.abs(sine) ** 0.46
    outline_x = center_x + (outline_x - center_x) * radial_asymmetry
    cusp_modulation = np.where(sine > 0.55, 4.5 * np.abs(np.sin(5.0 * angles + phase)), 0.0)
    outline_y = outline_y + cusp_modulation
    polygon = np.column_stack((outline_x, outline_y))
    left_profile: list[list[float]] = []
    right_profile: list[list[float]] = []
    for sample_index in range(25):
        fraction = sample_index / 24.0
        row_y = top_y + 18.0 + fraction * (crown_height - 36.0)
        normalized_y = (row_y - (top_y + crown_height / 2.0)) / (crown_height / 2.0)
        x_extent = half_width * (1.0 + 0.025 * math.sin(3.0 * math.acos(max(-1.0, min(1.0, normalized_y))) + phase))
        x_extent *= max(0.56, (1.0 - abs(normalized_y) ** 2.8) ** 0.36)
        left_profile.append([center_x - x_extent, row_y])
        right_profile.append([center_x + x_extent, row_y])
    contacts = [
        [center_x - half_width * 0.30, bottom_y - 5.0],
        [center_x + half_width * 0.30, bottom_y - 5.0],
    ]
    return {
        "center": [stable_float(center_x), stable_float((top_y + bottom_y) / 2.0)],
        "center_x": stable_float(center_x),
        "top_y": stable_float(top_y),
        "bottom_y": stable_float(bottom_y),
        "half_width": stable_float(half_width),
        "outline": stable_points(resample_polyline(polygon, 80, closed=True)),
        "proximal_boundaries": {
            "left": stable_points(left_profile),
            "right": stable_points(right_profile),
        },
        "contacts": stable_points(contacts),
        "texture_phase": phase,
    }


def _contact_ellipse_mask(
    center_x: float,
    center_y: float,
    radius_x: float = 8.0,
    radius_y: float = 8.0,
) -> np.ndarray:
    return rasterize_polygon(_ellipse_points(center_x, center_y, radius_x, radius_y, 24), 1600, 560)


def _canonical_base_image(
    layout: dict[str, Any],
    geometries: dict[str, dict[str, Any]],
    missing_slots: set[int],
    random_stream: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    width = int(layout["canonical_width"])
    height = int(layout["canonical_height"])
    y_grid, x_grid = np.mgrid[0:height, 0:width]
    background_noise = random_stream.normal(0.0, 4.0, size=(height, width))
    gum_lines = 3.0 * np.sin(x_grid / 31.0 + 0.7) * np.sin(y_grid / 23.0)
    background = np.stack(
        (
            74.0 + background_noise + gum_lines,
            34.0 + 0.45 * background_noise + 0.35 * gum_lines,
            44.0 + 0.5 * background_noise,
        ),
        axis=-1,
    )
    image = np.clip(background, 18.0, 96.0).astype(np.uint8)
    tooth_mask = np.zeros((height, width), dtype=bool)
    contact_mask = np.zeros((height, width), dtype=bool)
    target_mask = np.zeros((height, width), dtype=bool)
    for slot in layout["slots"]:
        slot_index = int(slot["slot_index"])
        if slot_index in missing_slots:
            continue
        geometry = geometries[slot["tooth_id"]]
        mask = rasterize_polygon(geometry["outline"], width, height)
        if not np.any(mask):
            continue
        tooth_mask |= mask
        center_x = float(geometry["center_x"])
        phase = float(geometry["texture_phase"])
        vertical_position = (y_grid - float(geometry["top_y"])) / max(1.0, float(geometry["bottom_y"] - geometry["top_y"]))
        enamel_stripe = 7.5 * np.sin((x_grid - center_x) / 13.0 + phase) + 4.0 * np.sin(y_grid / 18.0 + phase * 1.7)
        vertical_light = 18.0 - 28.0 * np.clip(vertical_position, 0.0, 1.0)
        red_channel = 224.0 + enamel_stripe + vertical_light
        green_channel = 211.0 + 0.8 * enamel_stripe + 0.9 * vertical_light
        blue_channel = 177.0 + 0.45 * enamel_stripe + 0.55 * vertical_light
        tooth_colors = np.stack((red_channel, green_channel, blue_channel), axis=-1)
        image[mask] = np.clip(tooth_colors[mask], 0.0, 255.0).astype(np.uint8)
        for contact_x, contact_y in geometry["contacts"]:
            contact = _contact_ellipse_mask(contact_x, contact_y)
            contact &= mask
            contact_mask |= contact
            image[contact] = np.array([118, 151, 202], dtype=np.uint8)
        center_outline = np.asarray(geometry["outline"], dtype=float)
        target = rasterize_polygon(center_outline, width, height) & mask
        target_mask |= target
    return image, tooth_mask, contact_mask, target_mask


def _build_homography(
    interval: tuple[float, float],
    image_width: int,
    image_height: int,
    canonical_width: int,
    canonical_height: int,
    yaw_degrees: float,
    pitch_degrees: float,
    roll_degrees: float,
) -> np.ndarray:
    interval_width = interval[1] - interval[0]
    center_x = (interval[0] + interval[1]) / 2.0
    center_y = canonical_height / 2.0
    scale_x = image_width * 0.78 / interval_width
    scale_y = image_height * 0.72 / canonical_height
    shear = 0.10 * math.tan(math.radians(yaw_degrees))
    shear_y = 0.025 * math.sin(math.radians(pitch_degrees))
    roll_radians = math.radians(roll_degrees)
    cosine = math.cos(roll_radians)
    sine = math.sin(roll_radians)
    linear = np.array(
        [
            [scale_x * cosine - shear_y * sine, shear * cosine - scale_y * sine],
            [scale_x * sine + shear_y * cosine, shear * sine + scale_y * cosine],
        ],
        dtype=float,
    )
    perspective_x = 0.00014 * math.sin(math.radians(pitch_degrees))
    perspective_y = 0.00004 * math.cos(math.radians(yaw_degrees))
    output_center_x = image_width / 2.0
    output_center_y = image_height / 2.0
    denominator_at_center = perspective_x * center_x + perspective_y * center_y + 1.0
    linear_center = linear @ np.array([center_x, center_y])
    translation_x = output_center_x * denominator_at_center - linear_center[0]
    translation_y = output_center_y * denominator_at_center - linear_center[1]
    matrix = np.array(
        [
            [linear[0, 0], linear[0, 1], translation_x],
            [linear[1, 0], linear[1, 1], translation_y],
            [perspective_x, perspective_y, 1.0],
        ],
        dtype=float,
    )
    return matrix


def _bilinear_sample(image: np.ndarray, x_values: np.ndarray, y_values: np.ndarray) -> np.ndarray:
    height, width = image.shape[:2]
    x_clipped = np.clip(x_values, 0.0, width - 1.001)
    y_clipped = np.clip(y_values, 0.0, height - 1.001)
    x0 = np.floor(x_clipped).astype(int)
    y0 = np.floor(y_clipped).astype(int)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    weight_x = (x_clipped - x0)[..., None]
    weight_y = (y_clipped - y0)[..., None]
    top = image[y0, x0] * (1.0 - weight_x) + image[y0, x1] * weight_x
    bottom = image[y1, x0] * (1.0 - weight_x) + image[y1, x1] * weight_x
    return top * (1.0 - weight_y) + bottom * weight_y


def _site_occlusion_box(
    site: dict[str, Any],
    layout: dict[str, Any],
) -> dict[str, Any]:
    slot = slot_by_index(layout, int(site["slot_index"]))
    spacing = float(layout["slot_spacing"])
    top_y, bottom_y = layout["nominal_crown_y"]
    center_x = float(slot["center_x"])
    half_span = spacing * 0.45
    box = {
        "left": center_x - half_span,
        "right": center_x + half_span,
        "top": float(top_y),
        "bottom": float(bottom_y),
    }
    category = site["expected_category"]
    if category == "manual":
        box["occluded_bottom"] = box["top"] + 0.42 * (box["bottom"] - box["top"])
    elif category == "remold":
        box["occluded_bottom"] = box["bottom"]
    else:
        box["occluded_bottom"] = box["top"]
    return box


def _render_views(
    base_image: np.ndarray,
    layout: dict[str, Any],
    seed: int,
    image_width: int,
    image_height: int,
    design_sites: Sequence[dict[str, Any]],
    batch_root: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], np.ndarray]:
    canonical_height = int(layout["canonical_height"])
    canonical_width = int(layout["canonical_width"])
    views = []
    view_payloads = []
    truth_coverage = np.zeros((canonical_height, canonical_width), dtype=bool)
    occlusion_boxes = [_site_occlusion_box(site, layout) for site in design_sites]
    for view_index, view_id in enumerate(VIEW_PREFIXES):
        interval = VIEW_INTERVALS[view_index]
        yaw, pitch, roll = VIEW_POSES[view_index]
        rng = _rng_for(seed, 100 + view_index)
        yaw += float(rng.uniform(-2.0, 2.0))
        pitch += float(rng.uniform(-1.5, 1.5))
        roll += float(rng.uniform(-0.8, 0.8))
        homography = _build_homography(
            interval,
            image_width,
            image_height,
            canonical_width,
            canonical_height,
            yaw,
            pitch,
            roll,
        )
        inverse = np.linalg.inv(homography)
        output_y, output_x = np.mgrid[0:image_height, 0:image_width]
        pixel_x = output_x.astype(float) + 0.5
        pixel_y = output_y.astype(float) + 0.5
        ones = np.ones_like(pixel_x)
        homogeneous = np.stack((pixel_x, pixel_y, ones), axis=-1)
        mapped = homogeneous @ inverse.T
        denominator = mapped[..., 2]
        safe_denominator = np.where(np.abs(denominator) < 1e-12, 1.0, denominator)
        canonical_x = mapped[..., 0] / safe_denominator
        canonical_y = mapped[..., 1] / safe_denominator
        inside_canvas = (
            (canonical_x >= 0.0)
            & (canonical_x < canonical_width)
            & (canonical_y >= 0.0)
            & (canonical_y < canonical_height)
            & (denominator > 1e-8)
        )
        inside_capture = (
            (canonical_x >= interval[0])
            & (canonical_x <= interval[1])
            & (canonical_y >= 0.0)
            & (canonical_y <= canonical_height)
        )
        occluded = np.zeros_like(inside_canvas, dtype=bool)
        for box in occlusion_boxes:
            occluded |= (
                (canonical_x >= box["left"])
                & (canonical_x <= box["right"])
                & (canonical_y >= box["top"])
                & (canonical_y <= box["occluded_bottom"])
            )
        visible = inside_canvas & inside_capture & ~occluded
        sampled = _bilinear_sample(base_image, canonical_x, canonical_y)
        image_array = np.zeros((image_height, image_width, 3), dtype=np.uint8)
        image_array[visible] = np.clip(sampled[visible], 0.0, 255.0).astype(np.uint8)
        missing_mask = (~visible).astype(np.uint8) * 255
        view_coverage, _ = project_canonical_coverage(
            homography,
            np.max(image_array, axis=2) > 8,
            canonical_width,
            canonical_height,
        )
        truth_coverage |= view_coverage
        image_path = f"images/view_{view_index:02d}.png"
        mask_path = f"masks/missing_view_{view_index:02d}.png"
        calibration_path = f"calibration/view_{view_index:02d}.json"
        Image.fromarray(image_array, mode="RGB").save(batch_root / image_path)
        Image.fromarray(missing_mask, mode="L").save(batch_root / mask_path)
        capture_polygon = [
            [interval[0], 0.0],
            [interval[1], 0.0],
            [interval[1], float(canonical_height)],
            [interval[0], float(canonical_height)],
        ]
        calibration = {
            "schema_version": SCHEMA_VERSION,
            "view_id": view_id,
            "image": f"../{image_path}",
            "missing_mask": f"../{mask_path}",
            "image_width": image_width,
            "image_height": image_height,
            "canonical_width": canonical_width,
            "canonical_height": canonical_height,
            "pixel_grid": {"origin": "upper_left_pixel_center", "sample_offset": 0.5},
            "pose": {
                "yaw_deg": stable_float(yaw),
                "pitch_deg": stable_float(pitch),
                "roll_deg": stable_float(roll),
            },
            "homography": [[stable_float(value, 10) for value in row] for row in homography.tolist()],
            "inverse_homography": [[stable_float(value, 10) for value in row] for row in inverse.tolist()],
            "capture_polygon": stable_points(capture_polygon, 4),
        }
        write_json(batch_root / calibration_path, calibration)
        view_payloads.append(calibration)
        views.append(
            {
                "view_id": view_id,
                "image": image_path,
                "calibration": calibration_path,
                "missing_mask": mask_path,
                "image_width": image_width,
                "image_height": image_height,
            }
        )
    return views, view_payloads, truth_coverage


def _choose_design_slots(seed: int) -> dict[str, int]:
    rng = _rng_for(seed, 7)
    auto_candidates = np.array([2, 3, 10, 11], dtype=int)
    manual_candidates = np.array([7, 8, 9], dtype=int)
    remold_candidates = np.array([1, 5, 6, 12], dtype=int)
    for _attempt in range(100):
        auto_slot = int(rng.choice(auto_candidates))
        manual_slot = int(rng.choice(manual_candidates))
        remold_slot = int(rng.choice(remold_candidates))
        selected = {auto_slot, manual_slot, remold_slot}
        separated = all(abs(first - second) > 1 for first in selected for second in selected if first != second)
        if len(selected) == 3 and separated:
            break
    else:
        raise RuntimeError("could not choose three separated design slots")
    return {"auto": auto_slot, "manual": manual_slot, "remold": remold_slot}


def _write_checksums(root: Path, relative_paths: Sequence[str]) -> str:
    lines = []
    for relative_path in sorted(relative_paths):
        digest = sha256_file(root / relative_path)
        lines.append(f"{digest}  {relative_path}")
    checksum_text = "\n".join(lines) + "\n"
    (root / "checksums.sha256").write_text(checksum_text, encoding="utf-8", newline="\n")
    return checksum_text


def generate_sample(
    output_root: str | Path,
    *,
    seed: int,
    batch_id: str | None = None,
    image_width: int = 700,
    image_height: int = 420,
    clean: bool = False,
    verbose: bool = True,
) -> dict[str, Any]:
    output_root = Path(output_root)
    batch_id = batch_id or f"seed_{seed}"
    batch_root = output_root / batch_id
    batch_root.mkdir(parents=True, exist_ok=True)
    if clean:
        for existing in sorted(batch_root.rglob("*"), reverse=True):
            if existing.is_file():
                existing.unlink()
            elif existing.is_dir():
                existing.rmdir()
    for directory in ("images", "masks", "calibration", "truth"):
        (batch_root / directory).mkdir(parents=True, exist_ok=True)

    canonical_width = 1600
    canonical_height = 560
    layout = default_layout(canonical_width, canonical_height)
    geometries = {}
    for slot in layout["slots"]:
        local_rng = _rng_for(seed, 20 + int(slot["slot_index"]))
        geometries[slot["tooth_id"]] = _tooth_geometry(slot, layout, local_rng)
    chosen_slots = _choose_design_slots(seed)
    missing_slot_indices = set(chosen_slots.values())
    missing_tooth_ids = [slot_by_index(layout, index)["tooth_id"] for index in sorted(missing_slot_indices)]
    design_sites = []
    for category in ("auto", "manual", "remold"):
        slot_index = chosen_slots[category]
        slot = slot_by_index(layout, slot_index)
        geometry = geometries[slot["tooth_id"]]
        spacing = float(layout["slot_spacing"])
        site_half_width = spacing * 0.45
        box = _site_occlusion_box(
            {"slot_index": slot_index, "expected_category": category},
            layout,
        )
        site_id = f"site_{slot['tooth_id']}"
        design_sites.append(
            {
                "site_id": site_id,
                "slot_index": slot_index,
                "tooth_id": slot["tooth_id"],
                "expected_category": category,
                "bbox": {
                    "left": stable_float(geometry["center_x"] - site_half_width),
                    "right": stable_float(geometry["center_x"] + site_half_width),
                    "top": box["top"],
                    "bottom": box["bottom"],
                },
                "target_outline": geometry["outline"],
                "target_proximal_boundaries": geometry["proximal_boundaries"],
                "target_contacts": geometry["contacts"],
            }
        )

    base_random = _rng_for(seed, 31)
    base_image, tooth_mask, contact_mask, target_mask = _canonical_base_image(
        layout,
        geometries,
        missing_slot_indices,
        base_random,
    )
    Image.fromarray(base_image, mode="RGB").save(batch_root / "truth" / "canonical_cast.png")
    Image.fromarray((tooth_mask.astype(np.uint8) * 255), mode="L").save(
        batch_root / "truth" / "tooth_mask.png"
    )
    Image.fromarray((contact_mask.astype(np.uint8) * 255), mode="L").save(
        batch_root / "truth" / "contact_mask.png"
    )
    views, _, truth_coverage = _render_views(
        base_image,
        layout,
        seed,
        image_width,
        image_height,
        design_sites,
        batch_root,
    )
    Image.fromarray((truth_coverage.astype(np.uint8) * 255), mode="L").save(
        batch_root / "truth" / "coverage_reference.png"
    )
    reference = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "seed": int(seed),
        "canonical_size": [canonical_width, canonical_height],
        "missing_slot_indices": sorted(missing_slot_indices),
        "missing_tooth_ids": missing_tooth_ids,
        "teeth": [
            {
                "slot_index": int(slot["slot_index"]),
                "tooth_id": slot["tooth_id"],
                "tooth_type": slot["tooth_type"],
                "present": int(slot["slot_index"]) not in missing_slot_indices,
                "center": geometries[slot["tooth_id"]]["center"],
                "outline": geometries[slot["tooth_id"]]["outline"],
                "proximal_boundaries": geometries[slot["tooth_id"]]["proximal_boundaries"],
                "contacts": geometries[slot["tooth_id"]]["contacts"],
            }
            for slot in layout["slots"]
        ],
        "design_sites": design_sites,
        "truth_files": {
            "canonical_cast": "truth/canonical_cast.png",
            "tooth_mask": "truth/tooth_mask.png",
            "contact_mask": "truth/contact_mask.png",
            "coverage_reference": "truth/coverage_reference.png",
        },
    }
    write_json(batch_root / "truth" / "reference.json", reference)

    manifest = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "seed": int(seed),
        "generator": {
            "name": "deterministic_arch_surface_2_5d",
            "image_width": image_width,
            "image_height": image_height,
            "canonical_width": canonical_width,
            "canonical_height": canonical_height,
            "view_count": len(VIEW_PREFIXES),
            "missing_rule": "auto_site_unmasked_manual_site_top42pct_remold_site_full",
        },
        "layout": layout,
        "views": views,
        "truth": "truth/reference.json",
        "input_contract": {
            "coordinate_system": "arch_surface_2d",
            "mask_value": 255,
            "mask_convention": "white means not captured",
        },
    }
    content_paths = sorted(
        str(path.relative_to(batch_root))
        for path in batch_root.rglob("*")
        if path.is_file() and path.name not in {"manifest.json", "checksums.sha256"}
    )
    checksum_text = _write_checksums(batch_root, content_paths)
    manifest["input_checksums_sha256"] = __import__("hashlib").sha256(checksum_text.encode("utf-8")).hexdigest()
    write_json(batch_root / "manifest.json", manifest)
    if verbose:
        print(f"generated batch: {batch_root}")
        print(f"seed={seed} views={len(views)} sites={[site['site_id'] for site in design_sites]}")
        print(f"expected categories={[site['expected_category'] for site in design_sites]}")
    return {
        "batch_id": batch_id,
        "batch_dir": str(batch_root),
        "seed": int(seed),
        "views": len(views),
        "design_sites": design_sites,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a deterministic synthetic dental multi-view batch.")
    parser.add_argument("--seed", type=int, default=20261208, help="fixed integer seed")
    parser.add_argument("--out", "--output-dir", dest="out", default="output/samples", help="sample output root")
    parser.add_argument("--batch-id", "--batch", dest="batch_id", default="demo", help="batch directory name")
    parser.add_argument("--image-width", type=int, default=700)
    parser.add_argument("--image-height", type=int, default=420)
    parser.add_argument("--clean", action="store_true", help="replace all files in the target batch")
    arguments = parser.parse_args(argv)
    generate_sample(
        arguments.out,
        seed=arguments.seed,
        batch_id=arguments.batch_id,
        image_width=arguments.image_width,
        image_height=arguments.image_height,
        clean=arguments.clean,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
