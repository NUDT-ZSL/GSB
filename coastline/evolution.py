from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .analysis import build_condition_vector, sample_section_curve
from .constants import (
    CHANGE_CODES,
    CHANGE_COLORS,
    IMAGE_HEIGHT,
    IMAGE_WIDTH,
    MIN_CLASS_REGION_PIXELS,
    MORPHOLOGY_CLASSES,
    OFFSET_TOLERANCE_PX,
    SHORELINE_COLOR,
    SIGNIFICANT_EROSION_PX,
    SKETCH_LINE_COLOR,
    STABLE_ABS_PX,
    ZONE_HALF_WIDTH_PX,
)
from .io_utils import rng_for
from .models import (
    CoastSection,
    Observations,
    SectionConstraint,
    SketchParseResult,
)


MORPHOLOGY_BASE_PX = {
    "tidal_flat": -1.8,
    "salt_marsh": -0.3,
    "beach": -3.2,
    "mudflat": 2.2,
}

TIDE_COEFFICIENT_PX = {
    "tidal_flat": -1.4,
    "salt_marsh": -1.0,
    "beach": -1.9,
    "mudflat": 1.2,
}

WAVE_COEFFICIENT_PX = {
    "tidal_flat": -2.8,
    "salt_marsh": -1.8,
    "beach": -5.5,
    "mudflat": -1.2,
}

MORPHOLOGY_TINTS = {
    "tidal_flat": (167, 177, 131),
    "salt_marsh": (103, 143, 111),
    "beach": (205, 192, 145),
    "mudflat": (145, 164, 156),
}


@dataclass
class SectionEvolution:
    section_id: str
    offset_px: float
    offset_direction: str
    offset_magnitude_px: float
    change_class: str
    allowed_min_px: float
    allowed_max_px: float
    wave_attack: float
    mean_wave_incidence_deg: float
    constraint_conflict: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.section_id,
            "offset_px": round(self.offset_px, 6),
            "offset_direction": self.offset_direction,
            "offset_magnitude_px": round(self.offset_magnitude_px, 6),
            "class": self.change_class,
            "allowed_offset_px": [
                round(self.allowed_min_px, 6),
                round(self.allowed_max_px, 6),
            ],
            "wave_attack": round(self.wave_attack, 6),
            "mean_wave_incidence_deg": round(self.mean_wave_incidence_deg, 6),
            "constraint_conflict": self.constraint_conflict,
        }


@dataclass
class EvolutionArtifacts:
    seed: int
    evolution_image: np.ndarray
    change_image: np.ndarray
    offset_raster: np.ndarray
    class_raster: np.ndarray
    zone_id: np.ndarray
    shoreline_mask: np.ndarray
    section_evolutions: list[SectionEvolution]
    extracted_offsets: dict[str, float | None]
    latent: dict[str, np.ndarray]
    condition_vector: np.ndarray
    constraint_samples: dict[str, np.ndarray]
    generated_constraints: list[SectionConstraint]
    connectivity: dict[str, Any]


def classify_offset(offset_px: float) -> str:
    if abs(offset_px) < STABLE_ABS_PX:
        return "stable"
    if offset_px >= STABLE_ABS_PX:
        return "accretion"
    if offset_px <= SIGNIFICANT_EROSION_PX:
        return "significant_erosion"
    return "slight_erosion"


def offset_direction(offset_px: float) -> str:
    if abs(offset_px) < 1e-9:
        return "none"
    return "seaward" if offset_px > 0.0 else "landward"


def _section_allowed_intersection(
    constraint: SectionConstraint,
) -> tuple[float, float, bool]:
    low = float(np.max(constraint.allowed_min))
    high = float(np.min(constraint.allowed_max))
    if low > high:
        midpoint_low = float(np.median(constraint.allowed_min))
        midpoint_high = float(np.median(constraint.allowed_max))
        midpoint = (midpoint_low + midpoint_high) / 2.0
        return midpoint, midpoint, True
    return low, high, False


def _wave_attack(
    constraint: SectionConstraint,
    section: CoastSection,
    observations: Observations,
) -> tuple[float, float]:
    if "wave" not in section.response_channels:
        return 0.0, float(np.mean(constraint.local_wave_incidence_deg))
    cosine = np.cos(np.radians(constraint.local_wave_incidence_deg))
    attack = observations.wave_energy * float(np.mean(np.maximum(cosine, 0.0)))
    return attack, float(np.mean(constraint.local_wave_incidence_deg))


def reference_offsets(
    constraints: list[SectionConstraint],
    observations: Observations,
    seed: int,
) -> list[SectionEvolution]:
    tide_min, tide_max = observations.tide_range_m
    tide_normalized = (observations.tide_level_m - tide_min) / (tide_max - tide_min)
    results: list[SectionEvolution] = []
    for constraint in constraints:
        section = constraint.section
        if not section.generated or section.morphology not in MORPHOLOGY_CLASSES:
            continue
        low, high, conflict = _section_allowed_intersection(constraint)
        wave_attack, incidence = _wave_attack(constraint, section, observations)
        morphology = section.morphology
        value = MORPHOLOGY_BASE_PX[morphology] + section.process_bias_px
        if "tide" in section.response_channels:
            value += TIDE_COEFFICIENT_PX[morphology] * (tide_normalized - 0.45)
        if "wave" in section.response_channels:
            value += WAVE_COEFFICIENT_PX[morphology] * wave_attack
        noise_rng = rng_for(seed, "offset-noise", section.id)
        value += float(noise_rng.uniform(-0.38, 0.38))
        value = float(np.clip(value, low, high))
        results.append(
            SectionEvolution(
                section_id=section.id,
                offset_px=value,
                offset_direction=offset_direction(value),
                offset_magnitude_px=abs(value),
                change_class=classify_offset(value),
                allowed_min_px=low,
                allowed_max_px=high,
                wave_attack=wave_attack,
                mean_wave_incidence_deg=incidence,
                constraint_conflict=conflict,
            )
        )
    return results


def expected_direction(
    section: CoastSection,
    observations: Observations,
    mean_incidence_deg: float,
) -> tuple[str, str]:
    tide_min, tide_max = observations.tide_range_m
    tide_norm = (observations.tide_level_m - tide_min) / (tide_max - tide_min)
    wave_attack = 0.0
    if "wave" in section.response_channels:
        wave_attack = observations.wave_energy * max(
            0.0, math.cos(math.radians(mean_incidence_deg))
        )
    morphology = section.morphology or ""
    if morphology == "beach":
        if wave_attack >= 0.5:
            return "erosion", "显著侵蚀"
        if wave_attack >= 0.25:
            return "erosion", "轻微侵蚀"
        return "accretion", "淤涨"
    if morphology == "tidal_flat":
        if tide_norm >= 0.45 and wave_attack >= 0.2:
            return "erosion", "潮滩受浪侵蚀"
        if tide_norm < 0.3:
            return "accretion", "低潮期潮滩淤积"
        return "stable", "稳定"
    if morphology == "salt_marsh":
        if wave_attack >= 0.5 and tide_norm >= 0.55:
            return "erosion", "盐沼前缘受浪侵蚀"
        if tide_norm >= 0.75:
            return "erosion", "高潮位盐沼前缘退蚀"
        return "stable", "盐沼受保护"
    if morphology == "mudflat":
        if tide_norm >= 0.55 and wave_attack >= 0.7:
            return "erosion", "泥滩受高能浪侵蚀"
        if tide_norm >= 0.35:
            return "accretion", "中高潮位泥滩淤涨"
        return "stable", "稳定"
    return "stable", "未知"


def _build_zone_field(
    size: tuple[int, int],
    constraints: list[SectionConstraint],
) -> np.ndarray:
    width, height = size
    best_distance = np.full((height, width), np.inf, dtype=np.float64)
    zone = np.full((height, width), -1, dtype=np.int16)
    radius = ZONE_HALF_WIDTH_PX
    for section_index, constraint in enumerate(constraints):
        for x, y in zip(constraint.baseline_x, constraint.baseline_y):
            center_x = int(round(float(x)))
            center_y = int(round(float(y)))
            x0 = max(0, center_x - radius)
            x1 = min(width - 1, center_x + radius)
            y0 = max(0, center_y - radius)
            y1 = min(height - 1, center_y + radius)
            if x0 > x1 or y0 > y1:
                continue
            yy, xx = np.mgrid[y0 : y1 + 1, x0 : x1 + 1]
            distance = (xx - x) ** 2 + (yy - y) ** 2
            better = distance < best_distance[y0 : y1 + 1, x0 : x1 + 1]
            best_distance[y0 : y1 + 1, x0 : x1 + 1][better] = distance[better]
            zone[y0 : y1 + 1, x0 : x1 + 1][better] = section_index
    zone[best_distance > radius * radius] = -1
    return zone


def _fixed_base_image(
    size: tuple[int, int],
    points: list[Any],
    seed: int,
) -> np.ndarray:
    width, height = size
    rng = rng_for(seed, "background")
    base = np.empty((height, width, 3), dtype=np.uint8)
    base[:, :, 0] = 36
    base[:, :, 1] = 101
    base[:, :, 2] = 139
    # A fixed, simple boundary is sufficient for rendering; measurements use vectors.
    xy = sorted(((float(point.x), float(point.y)) for point in points))
    if xy:
        x_values: list[float] = []
        y_values: list[float] = []
        for x, y in xy:
            if x_values and abs(x - x_values[-1]) <= 1e-9:
                y_values[-1] = (y_values[-1] + y) / 2.0
            else:
                x_values.append(x)
                y_values.append(y)
        xs = np.arange(width, dtype=np.float64)
        if len(x_values) == 1:
            boundary = np.full(width, y_values[0], dtype=np.float64)
        else:
            boundary = np.interp(xs, np.asarray(x_values), np.asarray(y_values))
        yy, _ = np.mgrid[0:height, 0:width]
        land = yy < boundary[None, :]
        base[land] = np.asarray((208, 196, 160), dtype=np.uint8)
        tidal_band = (yy >= boundary[None, :]) & (
            yy < boundary[None, :] + 24
        )
        base[tidal_band] = np.asarray((158, 177, 142), dtype=np.uint8)
    noise = rng.integers(-5, 6, size=(height, width, 1), dtype=np.int16)
    base = np.clip(base.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    return base


def _polyline_mask(
    size: tuple[int, int],
    x_values: np.ndarray,
    y_values: np.ndarray,
    *,
    width: int = 3,
) -> np.ndarray:
    width_px, height_px = size
    image = Image.new("L", (width_px, height_px), 0)
    draw = ImageDraw.Draw(image)
    coordinates = [
        (int(round(float(x))), int(round(float(y))))
        for x, y in zip(x_values, y_values)
    ]
    if len(coordinates) >= 2:
        draw.line(coordinates, fill=255, width=width)
    elif coordinates:
        draw.ellipse(
            (
                coordinates[0][0] - width,
                coordinates[0][1] - width,
                coordinates[0][0] + width,
                coordinates[0][1] + width,
            ),
            fill=255,
        )
    return np.asarray(image, dtype=np.uint8) > 0


def _draw_dashed_sketch(
    size: tuple[int, int],
    points: list[Any],
) -> np.ndarray:
    mask = np.zeros((size[1], size[0]), dtype=bool)
    for first, second in zip(points, points[1:]):
        distance = math.hypot(second.x - first.x, second.y - first.y)
        count = max(1, int(math.ceil(distance / 9.0)))
        for dash in range(count):
            if dash % 2 == 1:
                continue
            t0 = dash / count
            t1 = min(1.0, (dash + 1) / count)
            ax = first.x + (second.x - first.x) * t0
            ay = first.y + (second.y - first.y) * t0
            bx = first.x + (second.x - first.x) * t1
            by = first.y + (second.y - first.y) * t1
            mask |= _polyline_mask(
                size,
                np.asarray((ax, bx), dtype=np.float64),
                np.asarray((ay, by), dtype=np.float64),
                width=1,
            )
    return mask


def _blend_color(base: np.ndarray, color: tuple[int, int, int], alpha: float) -> np.ndarray:
    return np.clip(
        base.astype(np.float64) * (1.0 - alpha) + np.asarray(color, dtype=np.float64) * alpha,
        0.0,
        255.0,
    ).astype(np.uint8)


def _decode_images(
    size: tuple[int, int],
    points: list[Any],
    constraints: list[SectionConstraint],
    evolutions: list[SectionEvolution],
    zone_id: np.ndarray,
    seed: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    base = _fixed_base_image(size, points, seed)
    evolution_image = base.copy()
    change_image = base.copy()
    shoreline_mask = np.zeros((size[1], size[0]), dtype=bool)
    evolution_map = {item.section_id: item for item in evolutions}

    sketch_mask = _draw_dashed_sketch(size, points)
    evolution_image[sketch_mask] = np.asarray(SKETCH_LINE_COLOR, dtype=np.uint8)
    change_image[sketch_mask] = np.asarray(SKETCH_LINE_COLOR, dtype=np.uint8)

    for section_index, constraint in enumerate(constraints):
        section = constraint.section
        evolution = evolution_map[section.id]
        zone = zone_id == section_index
        if not np.any(zone):
            continue
        texture_rng = rng_for(seed, "section-texture", section.id)
        texture = texture_rng.integers(-13, 14, size=(size[1], size[0], 1), dtype=np.int16)
        tint = np.asarray(MORPHOLOGY_TINTS.get(section.morphology, (160, 160, 150)))

        evolution_zone = _blend_color(evolution_image[zone], tint, 0.34)
        evolution_zone = np.clip(
            evolution_zone.astype(np.int16) + texture[zone], 0, 255
        ).astype(np.uint8)
        evolution_image[zone] = evolution_zone

        change_color = CHANGE_COLORS[evolution.change_class]
        change_zone = _blend_color(change_image[zone], change_color, 0.55)
        height_grid, width_grid = np.mgrid[0 : size[1], 0 : size[0]]
        hatch = (height_grid + width_grid) % 13 <= 4
        hatch &= zone
        change_image[zone] = np.clip(
            change_zone.astype(np.int16) + texture[zone], 0, 255
        ).astype(np.uint8)
        change_image[hatch] = _blend_color(change_image[hatch], change_color, 0.30)

        evolved_x = constraint.baseline_x + constraint.normal_x * evolution.offset_px
        evolved_y = constraint.baseline_y + constraint.normal_y * evolution.offset_px
        line_mask = _polyline_mask(size, evolved_x, evolved_y, width=3)
        line_mask &= zone
        evolution_image[line_mask] = np.asarray(SHORELINE_COLOR, dtype=np.uint8)
        shoreline_mask |= line_mask

    return evolution_image, change_image, shoreline_mask


def extract_offsets_from_image(
    evolution_image: np.ndarray,
    constraints: list[SectionConstraint],
    zone_id: np.ndarray,
) -> dict[str, float | None]:
    magic = np.asarray(SHORELINE_COLOR, dtype=np.uint8)
    line_mask = np.all(evolution_image == magic[None, None, :], axis=2)
    offsets: dict[str, float | None] = {}
    height, width = line_mask.shape
    for section_index, constraint in enumerate(constraints):
        zone = zone_id == section_index
        candidates = line_mask & zone
        ys, xs = np.nonzero(candidates & (np.indices(line_mask.shape)[0] < height))
        # The bounds expression above is intentional: np.nonzero already guarantees bounds.
        if xs.size == 0:
            offsets[constraint.section.id] = None
            continue
        baseline_x = constraint.baseline_x
        baseline_y = constraint.baseline_y
        normal_x = constraint.normal_x
        normal_y = constraint.normal_y
        pixel_x = xs.astype(np.float64)
        pixel_y = ys.astype(np.float64)
        distance = (
            (pixel_x[:, None] - baseline_x[None, :]) ** 2
            + (pixel_y[:, None] - baseline_y[None, :]) ** 2
        )
        nearest = np.argmin(distance, axis=1)
        projected = (
            (pixel_x - baseline_x[nearest]) * normal_x[nearest]
            + (pixel_y - baseline_y[nearest]) * normal_y[nearest]
        )
        offsets[constraint.section.id] = float(
            np.float32(np.median(projected))
        )
    return offsets


def validate_connectivity(class_raster: np.ndarray) -> dict[str, Any]:
    height, width = class_raster.shape
    visited = np.zeros_like(class_raster, dtype=bool)
    components: list[dict[str, Any]] = []
    for y in range(height):
        for x in range(width):
            code = int(class_raster[y, x])
            if code < 0 or visited[y, x]:
                continue
            stack = [(y, x)]
            visited[y, x] = True
            size = 0
            min_y = max_y = y
            min_x = max_x = x
            while stack:
                current_y, current_x = stack.pop()
                size += 1
                min_y = min(min_y, current_y)
                max_y = max(max_y, current_y)
                min_x = min(min_x, current_x)
                max_x = max(max_x, current_x)
                for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    neighbor_y = current_y + dy
                    neighbor_x = current_x + dx
                    if (
                        0 <= neighbor_y < height
                        and 0 <= neighbor_x < width
                        and not visited[neighbor_y, neighbor_x]
                        and int(class_raster[neighbor_y, neighbor_x]) == code
                    ):
                        visited[neighbor_y, neighbor_x] = True
                        stack.append((neighbor_y, neighbor_x))
            components.append(
                {
                    "class_code": code,
                    "size_px": size,
                    "bbox": [min_x, min_y, max_x, max_y],
                }
            )
    too_small = [
        item for item in components if item["size_px"] < MIN_CLASS_REGION_PIXELS
    ]
    return {
        "component_count": len(components),
        "minimum_component_px": min(
            (item["size_px"] for item in components), default=0
        ),
        "too_small_components": too_small,
        "has_isolated_pixel": any(item["size_px"] == 1 for item in components),
        "continuous_regions": not too_small,
        "components": components,
    }


def generate_evolution(
    parsed: SketchParseResult,
    constraints: list[SectionConstraint],
    observations: Observations,
    seed: int,
    *,
    image_size: tuple[int, int] = (IMAGE_WIDTH, IMAGE_HEIGHT),
) -> EvolutionArtifacts:
    generated_constraints = [
        constraint for constraint in constraints if constraint.section.generated
    ]
    if not generated_constraints:
        raise ValueError("没有可进入生成的岸段：请检查轮廓、零间距、自交与地貌标注")
    width, height = image_size
    evolutions = reference_offsets(generated_constraints, observations, seed)
    zone_id = _build_zone_field((width, height), generated_constraints)
    evolution_image, change_image, shoreline_mask = _decode_images(
        (width, height),
        parsed.points,
        generated_constraints,
        evolutions,
        zone_id,
        seed,
    )
    extracted = extract_offsets_from_image(
        evolution_image, generated_constraints, zone_id
    )
    class_changed = False
    for evolution in evolutions:
        measured = extracted.get(evolution.section_id)
        if measured is None:
            continue
        measured_class = classify_offset(measured)
        if measured_class != evolution.change_class:
            class_changed = True
        evolution.change_class = measured_class
        evolution.offset_direction = offset_direction(measured)
        evolution.offset_magnitude_px = abs(measured)
    if class_changed:
        evolution_image, change_image, shoreline_mask = _decode_images(
            (width, height),
            parsed.points,
            generated_constraints,
            evolutions,
            zone_id,
            seed,
        )
        extracted = extract_offsets_from_image(
            evolution_image, generated_constraints, zone_id
        )

    offset_raster = np.full((height, width), np.nan, dtype=np.float32)
    class_raster = np.full((height, width), -1, dtype=np.int8)
    morphology_latent = np.full((height, width), -1, dtype=np.int8)
    morphology_codes = {name: index for index, name in enumerate(MORPHOLOGY_CLASSES)}
    for section_index, constraint in enumerate(generated_constraints):
        section = constraint.section
        evolution = evolutions[section_index]
        extracted_value = extracted.get(section.id)
        raster_value = evolution.offset_px if extracted_value is None else extracted_value
        zone = zone_id == section_index
        offset_raster[zone] = np.float32(raster_value)
        class_raster[zone] = np.int8(CHANGE_CODES[evolution.change_class])
        morphology_latent[zone] = np.int8(morphology_codes.get(section.morphology, -1))

    latent_offset = np.full((height, width), np.nan, dtype=np.float32)
    for section_index, evolution in enumerate(evolutions):
        zone = zone_id == section_index
        latent_offset[zone] = np.float32(evolution.offset_px)
    latent = {
        "shoreline_offset": latent_offset,
        "morphology_code": morphology_latent,
        "zone_id": zone_id,
    }
    condition_vector = np.asarray(
        build_condition_vector(observations).as_list(), dtype=np.float64
    )
    constraint_samples = {}
    for constraint in generated_constraints:
        constraint_samples[constraint.section.id] = np.column_stack(
            (
                constraint.baseline_x,
                constraint.baseline_y,
                constraint.normal_x,
                constraint.normal_y,
                constraint.allowed_min,
                constraint.allowed_max,
            )
        )
    connectivity = validate_connectivity(class_raster)
    return EvolutionArtifacts(
        seed=seed,
        evolution_image=evolution_image,
        change_image=change_image,
        offset_raster=offset_raster,
        class_raster=class_raster,
        zone_id=zone_id,
        shoreline_mask=shoreline_mask,
        section_evolutions=evolutions,
        extracted_offsets=extracted,
        latent=latent,
        condition_vector=condition_vector,
        constraint_samples=constraint_samples,
        generated_constraints=generated_constraints,
        connectivity=connectivity,
    )


def compare_offsets_to_truth(
    parsed: SketchParseResult,
    evolutions: list[SectionEvolution],
    extracted_offsets: dict[str, float | None],
    truth: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if not isinstance(truth, dict):
        return None
    truth_control_ids = truth.get("control_vertex_ids")
    parsed_control_ids = [point.id for point in parsed.points]
    control_vertices_match = (
        None
        if truth_control_ids is None
        else list(truth_control_ids) == parsed_control_ids
    )
    truth_segments = truth.get("segments", [])
    truth_map = {
        str(item.get("segment_id")): item
        for item in truth_segments
        if isinstance(item, dict)
    }
    evolution_map = {item.section_id: item for item in evolutions}
    per_segment: list[dict[str, Any]] = []
    failed: list[str] = []
    class_mismatches: list[str] = []
    for section in parsed.sections:
        truth_item = truth_map.get(section.id)
        if truth_item is None:
            continue
        expected = truth_item.get("offset_px")
        if not section.generated or expected is None:
            per_segment.append(
                {
                    "segment_id": section.id,
                    "generated": section.generated,
                    "truth_offset_px": expected,
                    "measured_offset_px": None,
                    "absolute_error_px": None,
                    "within_tolerance": False if section.generated else None,
                    "reason": "segment_not_generated",
                }
            )
            if section.generated:
                failed.append(section.id)
            continue
        measured = extracted_offsets.get(section.id)
        evolution = evolution_map.get(section.id)
        if measured is None:
            measured = evolution.offset_px if evolution is not None else None
        if measured is None:
            per_segment.append(
                {
                    "segment_id": section.id,
                    "generated": True,
                    "truth_offset_px": round(float(expected), 6),
                    "measured_offset_px": None,
                    "absolute_error_px": None,
                    "within_tolerance": False,
                    "reason": "offset_extraction_failed",
                }
            )
            failed.append(section.id)
            continue
        error = abs(float(measured) - float(expected))
        within = error <= OFFSET_TOLERANCE_PX
        truth_class = truth_item.get("class")
        measured_class = evolution.change_class if evolution is not None else None
        class_matches = (
            None
            if truth_class is None or measured_class is None
            else str(truth_class) == str(measured_class)
        )
        if not within:
            failed.append(section.id)
        if class_matches is False:
            class_mismatches.append(section.id)
        per_segment.append(
            {
                "segment_id": section.id,
                "generated": True,
                "truth_offset_px": round(float(expected), 6),
                "measured_offset_px": round(float(measured), 6),
                "absolute_error_px": round(error, 6),
                "within_tolerance": within,
                "reason": None if within else "offset_out_of_tolerance",
                "truth_class": truth_class,
                "measured_class": measured_class,
                "class_matches": class_matches,
            }
        )
    return {
        "applicable": True,
        "tolerance_px": OFFSET_TOLERANCE_PX,
        "per_segment": per_segment,
        "failed_segment_ids": failed,
        "class_mismatch_segment_ids": class_mismatches,
        "all_classes_match": not class_mismatches,
        "control_vertex_ids_truth": truth_control_ids,
        "control_vertex_ids_parsed": parsed_control_ids,
        "control_vertices_match": control_vertices_match,
        "valid": not failed
        and not class_mismatches
        and control_vertices_match is not False,
        "all_within_tolerance": not failed,
        "aggregation": "per_segment_only_no_mean_suppression",
    }


def truth_not_applicable(reason: str) -> dict[str, Any]:
    return {
        "applicable": False,
        "valid": True,
        "all_within_tolerance": None,
        "all_classes_match": None,
        "control_vertices_match": None,
        "failed_segment_ids": [],
        "class_mismatch_segment_ids": [],
        "per_segment": [],
        "reason": reason,
        "aggregation": "per_segment_only_no_mean_suppression",
    }
