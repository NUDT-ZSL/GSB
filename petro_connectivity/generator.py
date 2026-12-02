from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .config import InjectionGap, ThinSectionConfig
from .io_utils import (
    array_fingerprint,
    canonical_json_bytes,
    ensure_dir,
    save_binary_png,
    save_rgb_png,
    sha256_bytes,
    write_json,
)
from .masks import sample_polyline


PORE_LAYOUT: dict[str, tuple[float, float, float]] = {
    "P1": (0.100, 0.250, 0.060),
    "P2": (0.400, 0.140, 0.058),
    "P3": (0.100, 0.700, 0.060),
    "P4": (0.400, 0.810, 0.058),
    "P5": (0.760, 0.300, 0.060),
    "P6": (0.900, 0.680, 0.060),
}

THROAT_LAYOUT: dict[str, tuple[list[tuple[float, float]], list[str]]] = {
    "T1": (
        [(0.105, 0.235), (0.200, 0.330), (0.300, 0.310), (0.392, 0.150)],
        ["P1", "P2"],
    ),
    "T2": (
        [(0.772, 0.335), (0.842, 0.470), (0.822, 0.555), (0.890, 0.660)],
        ["P5", "P6"],
    ),
    "T3": (
        [(0.105, 0.715), (0.200, 0.380), (0.300, 0.360), (0.392, 0.800)],
        ["P3", "P4"],
    ),
}

ROUTES = [
    ("R1", "T1", "P1", "P2"),
    ("R2", "T3", "P3", "P4"),
    ("R3", "T2", "P5", "P6"),
]

TRUTH_COMPONENTS = [
    {"component_id": "TC1", "pores": ["P1", "P2"], "throats": ["T1"]},
    {"component_id": "TC2", "pores": ["P3", "P4"], "throats": ["T3"]},
    {"component_id": "TC3", "pores": ["P5", "P6"], "throats": ["T2"]},
]


@dataclass
class GeneratedSample:
    config: ThinSectionConfig
    mask: np.ndarray
    signal_mask: np.ndarray
    truth_structural_mask: np.ndarray
    truth_labels: np.ndarray
    noise_mask: np.ndarray
    gap_cut_mask: np.ndarray
    connections: dict[str, Any]
    manifest: dict[str, Any]
    data_dir: Path


def _polyline_px(
    points: list[tuple[float, float]], width: int, height: int
) -> list[tuple[float, float]]:
    return [(round(x * width, 3), round(y * height, 3)) for x, y in points]


def _irregular_pore_mask(
    shape: tuple[int, int],
    center_xy: tuple[float, float],
    radius: float,
    phase: float,
) -> np.ndarray:
    height, width = shape
    yy, xx = np.mgrid[0:height, 0:width]
    cx, cy = center_xy
    dx = xx - cx
    dy = yy - cy
    angle = np.arctan2(dy, dx)
    wobble = (
        1.0
        + 0.075 * np.sin(3.0 * angle + phase)
        + 0.035 * np.sin(5.0 * angle + phase * 0.61)
        + 0.020 * np.cos(7.0 * angle - phase * 0.37)
    )
    return (np.hypot(dx, dy) <= radius * wobble)


def _paint_disk(
    canvas: np.ndarray,
    center_xy: tuple[float, float],
    radius: float,
    value: bool = True,
) -> None:
    height, width = canvas.shape
    cx, cy = center_xy
    x0 = max(0, int(math.floor(cx - radius - 1)))
    x1 = min(width - 1, int(math.ceil(cx + radius + 1)))
    y0 = max(0, int(math.floor(cy - radius - 1)))
    y1 = min(height - 1, int(math.ceil(cy + radius + 1)))
    yy, xx = np.mgrid[y0 : y1 + 1, x0 : x1 + 1]
    target = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius * radius
    if value:
        canvas[y0 : y1 + 1, x0 : x1 + 1] |= target
    else:
        canvas[y0 : y1 + 1, x0 : x1 + 1] &= ~target


def _paint_polyline(
    canvas: np.ndarray,
    polyline_xy: list[tuple[float, float]],
    radius: float,
    value: bool = True,
) -> None:
    for x, y in sample_polyline(polyline_xy, step=0.35):
        _paint_disk(canvas, (x, y), radius, value=value)


def _label_polyline(
    labels: np.ndarray,
    polyline_xy: list[tuple[float, float]],
    radius: float,
    label: int,
) -> None:
    height, width = labels.shape
    for x, y in sample_polyline(polyline_xy, step=0.35):
        x0 = max(0, int(math.floor(x - radius - 1)))
        x1 = min(width - 1, int(math.ceil(x + radius + 1)))
        y0 = max(0, int(math.floor(y - radius - 1)))
        y1 = min(height - 1, int(math.ceil(y + radius + 1)))
        yy, xx = np.mgrid[y0 : y1 + 1, x0 : x1 + 1]
        target = (xx - x) ** 2 + (yy - y) ** 2 <= radius * radius
        sub = labels[y0 : y1 + 1, x0 : x1 + 1]
        sub[target & (sub == 0)] = label


def _closest_point_pair(
    a: list[tuple[float, float]], b: list[tuple[float, float]]
) -> tuple[tuple[float, float], tuple[float, float], float]:
    best: tuple[float, float] | None = None
    best_b: tuple[float, float] | None = None
    best_distance = float("inf")
    for point_a in sample_polyline(a, step=1.0):
        for point_b in sample_polyline(b, step=1.0):
            distance = math.hypot(point_a[0] - point_b[0], point_a[1] - point_b[1])
            if distance < best_distance:
                best, best_b, best_distance = point_a, point_b, distance
    assert best is not None and best_b is not None
    return best, best_b, best_distance


def _draw_noise_bridge(
    shape: tuple[int, int],
    point_a: tuple[float, float],
    point_b: tuple[float, float],
    width_px: int = 4,
) -> np.ndarray:
    bridge = np.zeros(shape, dtype=bool)
    height, width = shape
    ax, ay = point_a
    bx, by = point_b
    dx, dy = bx - ax, by - ay
    if abs(dy) >= abs(dx):
        center_x = (ax + bx) / 2.0
        x0 = int(round(center_x - (width_px - 1) / 2.0))
        x1 = x0 + width_px - 1
        y0 = max(0, int(math.floor(min(ay, by)) - 1))
        y1 = min(height - 1, int(math.ceil(max(ay, by)) + 1))
        x0 = max(0, x0)
        x1 = min(width - 1, x1)
        bridge[y0 : y1 + 1, x0 : x1 + 1] = True
    else:
        center_y = (ay + by) / 2.0
        y0 = int(round(center_y - (width_px - 1) / 2.0))
        y1 = y0 + width_px - 1
        x0 = max(0, int(math.floor(min(ax, bx)) - 1))
        x1 = min(width - 1, int(math.ceil(max(ax, bx)) + 1))
        y0 = max(0, y0)
        y1 = min(height - 1, y1)
        bridge[y0 : y1 + 1, x0 : x1 + 1] = True
    return bridge


def _cut_throat_gap(
    throat_mask: np.ndarray,
    labels: np.ndarray,
    throat_label: int,
    centerline: list[tuple[float, float]],
    gap: InjectionGap,
    throat_width: int,
) -> tuple[np.ndarray, dict[str, Any]]:
    radius = (throat_width - 1) / 2.0
    sampled = sample_polyline(centerline, step=0.35)
    arc = [0.0]
    for a, b in zip(sampled, sampled[1:]):
        arc.append(arc[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    total = arc[-1]
    target = gap.center_fraction * total
    half_clear = gap.length_px / 2.0
    cut = np.zeros_like(throat_mask)
    for point, position in zip(sampled, arc):
        if abs(position - target) <= half_clear:
            _paint_disk(cut, point, radius + 1.0, True)

    throat_mask &= ~cut
    labels[labels == throat_label] = 0
    labels[~cut & throat_mask & (labels == 0)] = throat_label

    center = _point_on_sampled(sampled, arc, target)
    before = _point_on_sampled(sampled, arc, max(0.0, target - half_clear - radius))
    after = _point_on_sampled(
        sampled, arc, min(total, target + half_clear + radius)
    )
    return cut, {
        "gap_id": gap.gap_id,
        "throat_id": gap.throat_id,
        "center_fraction": gap.center_fraction,
        "length_px": gap.length_px,
        "center": [round(center[0], 2), round(center[1], 2)],
        "expected_endpoint_before": [round(before[0], 2), round(before[1], 2)],
        "expected_endpoint_after": [round(after[0], 2), round(after[1], 2)],
    }


def _point_on_sampled(
    sampled: list[tuple[float, float]], arc: list[float], target: float
) -> tuple[float, float]:
    if target <= 0:
        return sampled[0]
    if target >= arc[-1]:
        return sampled[-1]
    lo, hi = 0, len(arc) - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if arc[mid] <= target:
            lo = mid
        else:
            hi = mid
    segment = arc[hi] - arc[lo]
    if segment == 0:
        return sampled[lo]
    t = (target - arc[lo]) / segment
    a, b = sampled[lo], sampled[hi]
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def _add_gap_fillers(
    noise: np.ndarray,
    gap_info: dict[str, Any],
    throat_width: int,
) -> int:
    cx, cy = gap_info["center"]
    bx, by = gap_info["expected_endpoint_before"]
    ax, ay = gap_info["expected_endpoint_after"]
    vx, vy = ax - bx, ay - by
    length = math.hypot(vx, vy)
    if length == 0:
        return 0
    tx, ty = vx / length, vy / length
    nx, ny = -ty, tx
    added = 0
    offset = throat_width / 2.0 + 1.0
    for sign_along, sign_normal in ((-1, 1), (1, -1), (-1, -1), (1, 1)):
        px = cx + sign_along * tx * (gap_info["length_px"] / 4.0) + sign_normal * nx * offset
        py = cy + sign_along * ty * (gap_info["length_px"] / 4.0) + sign_normal * ny * offset
        for dy in (0, 1):
            for dx in (0, 1):
                x = int(round(px)) + dx
                y = int(round(py)) + dy
                if 0 <= y < noise.shape[0] and 0 <= x < noise.shape[1]:
                    if not noise[y, x]:
                        added += 1
                    noise[y, x] = True
    return added


PARTICLE_TEMPLATES = (
    ((0, 0),),
    ((0, 0), (0, 1)),
    ((0, 0), (1, 0)),
    ((0, 0), (0, 1), (1, 0)),
    ((0, 0), (1, 0), (1, 1)),
    ((0, 0), (0, 1), (1, 1)),
    ((0, 1), (1, 0), (1, 1)),
    ((0, 0), (0, 1), (1, 0), (1, 1)),
)


def _scatter_noise(
    rng: np.random.Generator,
    shape: tuple[int, int],
    target_pixels: int,
    occupied: np.ndarray,
    structural_buffer: np.ndarray,
) -> tuple[np.ndarray, int]:
    height, width = shape
    noise = np.zeros(shape, dtype=bool)
    if target_pixels <= 0:
        return noise, 0
    actual = 0
    particle_count = 0
    max_attempts = max(4000, target_pixels * 40)
    attempt = 0
    while actual < target_pixels and attempt < max_attempts:
        attempt += 1
        template = PARTICLE_TEMPLATES[int(rng.integers(0, len(PARTICLE_TEMPLATES)))]
        if rng.random() < 0.5:
            template = tuple((dy, -dx) for dy, dx in template)
        ys = [point[0] for point in template]
        xs = [point[1] for point in template]
        oy = int(rng.integers(1, max(2, height - max(ys) - 1)))
        ox = int(rng.integers(1, max(2, width - max(xs) - 1)))
        pys = [oy + y for y in ys]
        pxs = [ox + x for x in xs]
        if any(structural_buffer[y, x] for y, x in zip(pys, pxs)):
            continue
        y0, y1 = min(pys) - 1, max(pys) + 1
        x0, x1 = min(pxs) - 1, max(pxs) + 1
        y0, x0 = max(0, y0), max(0, x0)
        y1, x1 = min(height - 1, y1), min(width - 1, x1)
        if np.any(occupied[y0 : y1 + 1, x0 : x1 + 1]):
            continue
        for y, x in zip(pys, pxs):
            noise[y, x] = True
        occupied[y0 : y1 + 1, x0 : x1 + 1] = True
        actual += len(pys)
        particle_count += 1
    return noise, particle_count


def _truth_rgb(
    config: ThinSectionConfig,
    pores: list[dict[str, Any]],
    throats: list[dict[str, Any]],
    gaps: list[dict[str, Any]],
) -> np.ndarray:
    height, width = config.height, config.width
    footer_height = 58
    image = Image.new("RGB", (width, height + footer_height), (13, 20, 28))
    draw = ImageDraw.Draw(image)
    for pore in pores:
        cx, cy = pore["center_px"]
        radius = pore["radius_px"]
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            fill=(47, 115, 220),
            outline=(110, 175, 255),
        )
    for throat in throats:
        points = [tuple(point) for point in throat["centerline_px"]]
        draw.line(points, fill=(42, 176, 118), width=3, joint="curve")
        for x, y in (points[0], points[-1]):
            draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(125, 235, 170))
    for gap in gaps:
        cx, cy = gap["center"]
        radius = max(6, int(gap["length_px"] / 2))
        draw.ellipse(
            (cx - radius, cy - radius, cx + radius, cy + radius),
            outline=(243, 188, 65),
            width=2,
        )
        draw.line((cx - radius, cy, cx + radius, cy), fill=(243, 88, 78), width=1)
        draw.line((cx, cy - radius, cx, cy + radius), fill=(243, 88, 78), width=1)
    for pore in pores:
        cx, cy = pore["center_px"]
        draw.text((cx + 4, cy - 4), pore["pore_id"], fill=(240, 248, 255))
    for throat in throats:
        points = throat["centerline_px"]
        mid_a = points[len(points) // 2 - 1]
        mid_b = points[len(points) // 2]
        mx = (mid_a[0] + mid_b[0]) / 2
        my = (mid_a[1] + mid_b[1]) / 2
        draw.text((mx + 4, my - 12), throat["throat_id"], fill=(210, 255, 225))
    for gap in gaps:
        cx, cy = gap["center"]
        draw.text((cx + 8, cy + 5), gap["gap_id"], fill=(255, 224, 140))

    band_top = height
    draw.rectangle(
        (0, band_top, width - 1, height + footer_height - 1),
        fill=(8, 13, 18),
    )
    draw.line((0, band_top, width - 1, band_top), fill=(90, 105, 120))
    draw.rectangle((10, band_top + 12, 23, band_top + 22), fill=(47, 115, 220))
    draw.text((30, band_top + 11), "PORE", fill=(225, 235, 245))
    draw.line(
        (92, band_top + 17, 105, band_top + 17),
        fill=(42, 176, 118),
        width=3,
    )
    draw.text((112, band_top + 11), "THROAT", fill=(225, 235, 245))
    draw.ellipse(
        (194, band_top + 11, 207, band_top + 21),
        outline=(243, 188, 65),
        width=2,
    )
    draw.text((214, band_top + 11), "GAP", fill=(225, 235, 245))
    return np.asarray(image)


def generate_sample(config: ThinSectionConfig, data_root: Path) -> GeneratedSample:
    height, width = config.height, config.width
    rng = np.random.default_rng(config.seed)
    structural = np.zeros((height, width), dtype=bool)
    labels = np.zeros((height, width), dtype=np.int32)
    throat_masks: dict[str, np.ndarray] = {}
    throat_masks_full: dict[str, np.ndarray] = {}

    pores: list[dict[str, Any]] = []
    for index, (pore_id, (fx, fy, fr)) in enumerate(PORE_LAYOUT.items(), start=1):
        cx, cy = fx * width, fy * height
        min_dim = min(width, height)
        border_margin = min(cx, cy, width - 1 - cx, height - 1 - cy)
        radius = min(
            max(config.throat_width * 2.0, fr * min_dim),
            max(3.0, border_margin / 1.15 - 1.0),
        )
        phase = float(rng.uniform(0.0, 2.0 * math.pi))
        pore_mask = _irregular_pore_mask((height, width), (cx, cy), radius, phase)
        structural |= pore_mask
        labels[pore_mask & (labels == 0)] = index
        pores.append(
            {
                "pore_id": pore_id,
                "truth_label": index,
                "center_px": [round(cx, 2), round(cy, 2)],
                "radius_px": round(radius, 2),
                "area_px": int(np.count_nonzero(pore_mask)),
                "boundary_phase": round(phase, 6),
            }
        )

    throats: list[dict[str, Any]] = []
    throat_radius = (config.throat_width - 1) / 2.0
    for index, (throat_id, (layout_points, end_pores)) in enumerate(
        THROAT_LAYOUT.items(), start=1
    ):
        label = 100 + index
        centerline = _polyline_px(layout_points, width, height)
        full_mask = np.zeros((height, width), dtype=bool)
        _paint_polyline(full_mask, centerline, throat_radius)
        mask = full_mask.copy()
        structural |= mask
        _label_polyline(labels, centerline, throat_radius, label)
        throat_masks_full[throat_id] = full_mask
        throat_masks[throat_id] = mask
        throats.append(
            {
                "throat_id": throat_id,
                "truth_label": label,
                "width_px": config.throat_width,
                "centerline_px": [[round(x, 2), round(y, 2)] for x, y in centerline],
                "end_pores": end_pores,
                "area_px": int(np.count_nonzero(full_mask)),
            }
        )

    gap_infos: list[dict[str, Any]] = []
    gap_cut = np.zeros((height, width), dtype=bool)
    for gap in config.injection_gaps:
        throat_entry = next(item for item in throats if item["throat_id"] == gap.throat_id)
        centerline = [tuple(point) for point in throat_entry["centerline_px"]]
        cut, info = _cut_throat_gap(
            throat_masks[gap.throat_id],
            labels,
            throat_entry["truth_label"],
            centerline,
            gap,
            config.throat_width,
        )
        gap_cut |= cut
        gap_infos.append(info)

    signal = structural & ~gap_cut
    # Recompute exact throat masks after cuts for later truth/evidence calculations.
    for throat_entry in throats:
        tid = throat_entry["throat_id"]
        throat_masks[tid] = structural & ~gap_cut & throat_masks_full[tid]

    noise = np.zeros((height, width), dtype=bool)
    t1_points = [tuple(p) for p in next(t for t in throats if t["throat_id"] == "T1")["centerline_px"]]
    t3_points = [tuple(p) for p in next(t for t in throats if t["throat_id"] == "T3")["centerline_px"]]
    bridge_a, bridge_b, bridge_distance = _closest_point_pair(t1_points, t3_points)
    noise_bridge = _draw_noise_bridge((height, width), bridge_a, bridge_b, width_px=4)
    noise |= noise_bridge

    gap_filler_pixels = 0
    for gap_info in gap_infos:
        gap_filler_pixels += _add_gap_fillers(noise, gap_info, config.throat_width)

    structural_buffer = structural.copy()
    # Prevent generic particles from touching the structural skeleton or bridge.
    for _ in range(2):
        expanded = structural_buffer.copy()
        expanded[1:] |= structural_buffer[:-1]
        expanded[:-1] |= structural_buffer[1:]
        expanded[:, 1:] |= structural_buffer[:, :-1]
        expanded[:, :-1] |= structural_buffer[:, 1:]
        structural_buffer = expanded
    occupied = noise.copy()

    target_total_noise = int(round(config.noise_density * width * height))
    targeted_pixels = int(np.count_nonzero(noise))
    generic_target = max(0, target_total_noise - targeted_pixels)
    generic_noise, particle_count = _scatter_noise(
        rng, (height, width), generic_target, occupied, structural_buffer
    )
    noise |= generic_noise

    mask = signal | noise
    actual_noise_pixels = int(np.count_nonzero(mask & ~structural))
    actual_noise_density = actual_noise_pixels / float(width * height)

    route_payloads = []
    for route_id, throat_id, pore_a, pore_b in ROUTES:
        route_payloads.append(
            {
                "route_id": route_id,
                "throat_id": throat_id,
                "pore_a": pore_a,
                "pore_b": pore_b,
                "expected_connected": True,
                "truth_component": next(
                    component["component_id"]
                    for component in TRUTH_COMPONENTS
                    if throat_id in component["throats"]
                ),
            }
        )

    connections = {
        "schema_version": "1.0",
        "sample_id": config.sample_id,
        "width": width,
        "height": height,
        "throat_width_px": config.throat_width,
        "pores": pores,
        "throats": throats,
        "routes": route_payloads,
        "expected_route_count": len(route_payloads),
        "truth_components": TRUTH_COMPONENTS,
        "injection_gaps": gap_infos,
        "declared_noise_density": config.noise_density,
        "actual_noise_density": round(actual_noise_density, 8),
        "noise_generation": {
            "target_total_noise_pixels": target_total_noise,
            "actual_noise_pixels": actual_noise_pixels,
            "generic_noise_particles": particle_count,
            "generic_noise_pixels": int(np.count_nonzero(generic_noise & ~structural)),
            "targeted_gap_filler_pixels": gap_filler_pixels,
            "noise_bridge": {
                "throats": ["T1", "T3"],
                "width_px": 4,
                "centerline_distance_px": round(bridge_distance, 2),
                "endpoint_a_px": [round(bridge_a[0], 2), round(bridge_a[1], 2)],
                "endpoint_b_px": [round(bridge_b[0], 2), round(bridge_b[1], 2)],
                "midpoint_px": [
                    round((bridge_a[0] + bridge_b[0]) / 2.0, 2),
                    round((bridge_a[1] + bridge_b[1]) / 2.0, 2),
                ],
            },
        },
    }

    truth_rgb = _truth_rgb(config, pores, throats, gap_infos)
    connection_bytes = canonical_json_bytes(connections)
    mask_hash = array_fingerprint(mask)
    truth_labels_hash = array_fingerprint(labels)
    truth_image_hash = array_fingerprint(truth_rgb)
    combined = sha256_bytes(
        canonical_json_bytes(config.to_dict())
        + connection_bytes
        + mask_hash.encode("ascii")
        + truth_labels_hash.encode("ascii")
        + truth_image_hash.encode("ascii")
    )

    truth_manifest = {
        "schema_version": "1.0",
        "sample_id": config.sample_id,
        "config": config.to_dict(),
        "fingerprint": combined,
        "component_fingerprints": {
            "mask_sha256": mask_hash,
            "truth_labels_sha256": truth_labels_hash,
            "truth_structure_sha256": truth_image_hash,
            "connections_sha256": sha256_bytes(connection_bytes),
        },
        "dimensions": {"width": width, "height": height},
        "structure_counts": {
            "pores": len(pores),
            "throats": len(throats),
            "routes": len(route_payloads),
            "injection_gaps": len(gap_infos),
        },
        "noise": connections["noise_generation"],
        "truth_structure_legend": {
            "pore_rgb": [47, 115, 220],
            "throat_rgb": [42, 176, 118],
            "injected_gap_rgb": [243, 188, 65],
            "background_rgb": [13, 20, 28],
        },
    }

    sample_dir = ensure_dir(data_root / config.sample_id)
    save_binary_png(sample_dir / "mask.png", mask)
    save_binary_png(sample_dir / "signal_truth.png", signal)
    save_binary_png(sample_dir / "noise_only.png", noise)
    save_binary_png(sample_dir / "injected_gap.png", gap_cut)
    save_rgb_png(sample_dir / "truth_structure.png", truth_rgb)
    write_json(sample_dir / "connections.json", connections)
    write_json(sample_dir / "manifest.json", truth_manifest)

    return GeneratedSample(
        config=config,
        mask=mask,
        signal_mask=signal,
        truth_structural_mask=structural,
        truth_labels=labels,
        noise_mask=noise,
        gap_cut_mask=gap_cut,
        connections=connections,
        manifest=truth_manifest,
        data_dir=sample_dir,
    )


def load_generated_sample(
    sample_id: str, data_root: Path
) -> tuple[np.ndarray, dict[str, Any], dict[str, Any], np.ndarray, np.ndarray, np.ndarray]:
    from .io_utils import load_binary_png, read_json

    sample_dir = data_root / sample_id
    mask = load_binary_png(sample_dir / "mask.png")
    connections = read_json(sample_dir / "connections.json")
    manifest = read_json(sample_dir / "manifest.json")
    signal = load_binary_png(sample_dir / "signal_truth.png")
    noise = load_binary_png(sample_dir / "noise_only.png")
    gap = load_binary_png(sample_dir / "injected_gap.png")
    return mask, connections, manifest, signal, noise, gap
