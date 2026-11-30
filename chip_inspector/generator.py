"""Deterministic synthetic package cross-section generator."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from .imaging import bilinear_sample, dilate_binary, gaussian_blur, smoothstep
from .io_utils import write_json, write_png_rgb, write_png_u16

GENERATOR_VERSION = "fixed-seed-package-v1"
DEFAULT_WIDTH = 512
DEFAULT_HEIGHT = 512

MARKER_LAYOUT = {
    "TL": (72.0, 72.0),
    "TR": (440.0, 72.0),
    "BL": (72.0, 440.0),
    "BR": (440.0, 440.0),
}

BALL_LAYOUT = [
    ("B1", 128.0, 158.0, 20.0),
    ("B2", 256.0, 148.0, 21.5),
    ("B3", 384.0, 158.0, 20.0),
    ("B4", 256.0, 346.0, 22.5),
]

WIRE_LAYOUT = [
    ("W1", [(92.0, 282.0), (102.0, 226.0), (128.0, 188.0)]),
    ("W2", [(420.0, 282.0), (410.0, 226.0), (384.0, 188.0)]),
    ("W3", [(218.0, 252.0), (218.0, 204.0), (256.0, 176.0)]),
]


def _quadratic_curve(points: list[tuple[float, float]], count: int) -> np.ndarray:
    p0, p1, p2 = (np.asarray(point, dtype=np.float64) for point in points)
    t = np.linspace(0.0, 1.0, count, dtype=np.float64)[:, None]
    return (1.0 - t) ** 2 * p0 + 2.0 * (1.0 - t) * t * p1 + t**2 * p2


def _polyline_normals(points: np.ndarray) -> np.ndarray:
    tangent = np.empty_like(points)
    tangent[1:-1] = points[2:] - points[:-2]
    tangent[0] = points[1] - points[0]
    tangent[-1] = points[-1] - points[-2]
    norm = np.hypot(tangent[:, 0], tangent[:, 1])
    norm = np.maximum(norm, 1e-9)
    return np.column_stack((-tangent[:, 1] / norm, tangent[:, 0] / norm))


def _polygon_mask(
    polygons: list[list[list[float]]], width: int, height: int, supersample: int = 2
) -> np.ndarray:
    canvas = Image.new("L", (width * supersample, height * supersample), 0)
    draw = ImageDraw.Draw(canvas)
    for polygon in polygons:
        points = [
            (float(point[0]) * supersample, float(point[1]) * supersample)
            for point in polygon
        ]
        if len(points) >= 3:
            draw.polygon(points, fill=255)
    canvas = canvas.resize((width, height), Image.Resampling.LANCZOS)
    return np.asarray(canvas, dtype=np.float64) / 255.0


def _segment_distance(
    x: np.ndarray,
    y: np.ndarray,
    start: np.ndarray,
    end: np.ndarray,
) -> np.ndarray:
    vx = end[0] - start[0]
    vy = end[1] - start[1]
    denom = vx * vx + vy * vy
    if denom <= 1e-12:
        return np.hypot(x - start[0], y - start[1])
    t = np.clip(((x - start[0]) * vx + (y - start[1]) * vy) / denom, 0.0, 1.0)
    return np.hypot(x - (start[0] + t * vx), y - (start[1] + t * vy))


def _curve_distance(
    x: np.ndarray,
    y: np.ndarray,
    points: np.ndarray,
) -> np.ndarray:
    distance = np.full_like(x, np.inf, dtype=np.float64)
    for start, end in zip(points[:-1], points[1:]):
        distance = np.minimum(distance, _segment_distance(x, y, start, end))
    return distance


def _draw_ring_marker(
    scene: np.ndarray,
    center: tuple[float, float],
    radius: float,
    ring_sigma: float,
    amplitude: float,
) -> np.ndarray:
    height, width = scene.shape
    x = np.arange(width, dtype=np.float64)[None, :]
    y = np.arange(height, dtype=np.float64)[:, None]
    radial = np.hypot(x - center[0], y - center[1])
    ring = np.exp(-0.5 * ((radial - radius) / ring_sigma) ** 2)
    dot = np.exp(-0.5 * (radial / (ring_sigma * 1.15)) ** 2)
    pattern = np.clip(0.78 * ring + 0.95 * dot, 0.0, 1.0)
    arm = (
        (np.abs(x - center[0]) <= ring_sigma * 0.9)
        & (np.abs(y - center[1]) <= radius + ring_sigma)
    ) | (
        (np.abs(y - center[1]) <= ring_sigma * 0.9)
        & (np.abs(x - center[0]) <= radius + ring_sigma)
    )
    pattern = np.maximum(pattern, arm.astype(np.float64) * 0.88)
    return scene + amplitude * pattern * (1.0 - scene)


def _layout_definition(width: int, height: int) -> dict[str, Any]:
    layers = [
        {
            "name": "M1_ground",
            "layer_no": 1,
            "z_order": 10,
            "color": "#2A6F97",
            "opacity": 0.24,
            "polygons": [
                [[42.0, 304.0], [470.0, 304.0], [470.0, 474.0], [42.0, 474.0]]
            ],
        },
        {
            "name": "M2_pad",
            "layer_no": 2,
            "z_order": 20,
            "color": "#1B998B",
            "opacity": 0.34,
            "polygons": [
                [[101.0, 130.0], [155.0, 130.0], [155.0, 184.0], [101.0, 184.0]],
                [[230.0, 120.0], [282.0, 120.0], [282.0, 172.0], [230.0, 172.0]],
                [[357.0, 130.0], [411.0, 130.0], [411.0, 184.0], [357.0, 184.0]],
                [[230.0, 320.0], [282.0, 320.0], [282.0, 372.0], [230.0, 372.0]],
                [[77.0, 266.0], [108.0, 266.0], [108.0, 298.0], [77.0, 298.0]],
                [[404.0, 266.0], [435.0, 266.0], [435.0, 298.0], [404.0, 298.0]],
            ],
        },
        {
            "name": "M3_route",
            "layer_no": 3,
            "z_order": 30,
            "color": "#F4A261",
            "opacity": 0.44,
            "polygons": [
                [[91.0, 282.0], [101.0, 282.0], [131.0, 193.0], [123.0, 190.0]],
                [[421.0, 282.0], [411.0, 282.0], [381.0, 193.0], [389.0, 190.0]],
                [[218.0, 252.0], [226.0, 252.0], [258.0, 182.0], [250.0, 178.0]],
                [[151.0, 352.0], [230.0, 352.0], [230.0, 360.0], [151.0, 360.0]],
                [[282.0, 352.0], [361.0, 352.0], [361.0, 360.0], [282.0, 360.0]],
            ],
        },
        {
            "name": "M4_via",
            "layer_no": 4,
            "z_order": 40,
            "color": "#E76F51",
            "opacity": 0.58,
            "polygons": [
                [[119.0, 149.0], [137.0, 149.0], [137.0, 167.0], [119.0, 167.0]],
                [[247.0, 139.0], [265.0, 139.0], [265.0, 157.0], [247.0, 157.0]],
                [[375.0, 149.0], [393.0, 149.0], [393.0, 167.0], [375.0, 167.0]],
                [[247.0, 337.0], [265.0, 337.0], [265.0, 355.0], [247.0, 355.0]],
            ],
        },
        {
            "name": "PASSIVATION",
            "layer_no": 9,
            "z_order": 90,
            "color": "#8E7DBE",
            "opacity": 0.12,
            "polygons": [
                [[24.0, 24.0], [488.0, 24.0], [488.0, 488.0], [24.0, 488.0]]
            ],
        },
    ]
    markers = [
        {"id": marker_id, "x": point[0], "y": point[1]}
        for marker_id, point in MARKER_LAYOUT.items()
    ]
    return {
        "schema_version": 1,
        "canvas": {"width": width, "height": height},
        "coordinate_system": "canonical layout pixels",
        "calibration_markers": markers,
        "layers": sorted(layers, key=lambda layer: layer["z_order"]),
        "fusion_rule": "ascending z_order; source-over with declared opacity",
    }


def _make_reference(
    width: int,
    height: int,
    layout: dict[str, Any],
    rng: np.random.Generator,
    ball_radii: list[float],
    wire_widths: list[float],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[dict[str, Any]]]:
    x = np.arange(width, dtype=np.float64)[None, :]
    y = np.arange(height, dtype=np.float64)[:, None]
    texture = (
        0.008 * np.sin(x / 23.0 + 0.7)
        + 0.006 * np.cos(y / 31.0 - 0.4)
        + 0.004 * np.sin((x + y) / 17.0)
    )
    scene = 0.165 + texture

    layer_gray = {
        "M1_ground": 0.215,
        "M2_pad": 0.275,
        "M3_route": 0.325,
        "M4_via": 0.395,
        "PASSIVATION": 0.19,
    }
    for layer in layout["layers"]:
        mask = _polygon_mask(layer["polygons"], width, height)
        target = layer_gray.get(layer["name"], 0.25)
        if layer["name"] == "PASSIVATION":
            edge = np.abs(np.gradient(mask)[0]) + np.abs(np.gradient(mask)[1])
            scene = np.maximum(scene, edge * 0.05)
        else:
            scene = scene * (1.0 - 0.72 * mask) + target * (0.72 * mask)

    ball_labels = np.zeros((height, width), dtype=np.uint8)
    object_contours: list[dict[str, Any]] = []
    ball_alpha_total = np.zeros((height, width), dtype=np.float64)
    for index, ((ball_id, bx, by, _), radius) in enumerate(
        zip(BALL_LAYOUT, ball_radii), start=1
    ):
        radial = np.hypot(x - bx, y - by)
        alpha = smoothstep(radius + 1.2, radius - 1.2, radial)
        ball_labels[alpha > 0.5] = index
        highlight = np.exp(
            -0.5
            * (
                ((x - bx + 0.28 * radius) ** 2 + (y - by + 0.34 * radius) ** 2)
                / (0.34 * radius) ** 2
            )
        )
        rim = np.exp(-0.5 * ((radial - 0.88 * radius) / (0.065 * radius)) ** 2)
        ball_value = 0.58 + 0.33 * highlight + 0.16 * rim
        shaded = ball_value * (1.0 - 0.08 * radial / max(radius, 1.0))
        scene = scene * (1.0 - alpha) + shaded * alpha
        ball_alpha_total = np.maximum(ball_alpha_total, alpha)
        count = 96
        theta = np.linspace(0.0, 2.0 * math.pi, count, endpoint=False)
        contour = np.column_stack(
            (bx + radius * np.cos(theta), by + radius * np.sin(theta))
        )
        object_contours.append(
            {
                "id": ball_id,
                "category": "solder_ball",
                "center": [bx, by],
                "radius": radius,
                "closed": True,
                "points": contour.tolist(),
            }
        )

    wire_labels = np.zeros((height, width), dtype=np.uint8)
    wire_alpha_total = np.zeros((height, width), dtype=np.float64)
    for index, ((wire_id, control), width_value) in enumerate(
        zip(WIRE_LAYOUT, wire_widths), start=1
    ):
        centerline = _quadratic_curve(control, 72)
        normals = _polyline_normals(centerline)
        half = width_value / 2.0
        padding = int(math.ceil(half + 4.0))
        xmin = max(0, int(np.floor(centerline[:, 0].min())) - padding)
        xmax = min(width, int(np.ceil(centerline[:, 0].max())) + padding + 1)
        ymin = max(0, int(np.floor(centerline[:, 1].min())) - padding)
        ymax = min(height, int(np.ceil(centerline[:, 1].max())) + padding + 1)
        yy, xx = np.mgrid[ymin:ymax, xmin:xmax]
        distance = _curve_distance(
            xx.astype(np.float64), yy.astype(np.float64), centerline
        )
        alpha = smoothstep(half + 1.0, half - 1.0, distance)
        local = scene[ymin:ymax, xmin:xmax]
        wire_value = 0.82 + 0.10 * np.exp(
            -0.5 * ((distance - half * 0.45) / max(half * 0.4, 0.8)) ** 2
        )
        scene[ymin:ymax, xmin:xmax] = local * (1.0 - alpha) + wire_value * alpha
        local_labels = wire_labels[ymin:ymax, xmin:xmax]
        local_labels[alpha > 0.5] = index
        wire_labels[ymin:ymax, xmin:xmax] = local_labels
        local_total = wire_alpha_total[ymin:ymax, xmin:xmax]
        wire_alpha_total[ymin:ymax, xmin:xmax] = np.maximum(local_total, alpha)

        left = centerline + normals * half
        right = centerline - normals * half
        polygon = np.vstack((left, right[::-1]))
        object_contours.append(
            {
                "id": wire_id,
                "category": "bond_wire",
                "centerline": centerline.tolist(),
                "width": width_value,
                "closed": True,
                "points": polygon.tolist(),
            }
        )

    marker_mask = np.zeros((height, width), dtype=np.float64)
    for marker_id, center in MARKER_LAYOUT.items():
        scene = _draw_ring_marker(scene, center, 5.0, 1.05, 0.82)
        marker_mask = np.maximum(
            marker_mask,
            np.exp(
                -0.5
                * (
                    (np.hypot(x - center[0], y - center[1]) - 5.0) ** 2
                    + (x - center[0]) ** 2
                    + (y - center[1]) ** 2
                )
                / 12.0
            ),
        )
    scene = np.clip(scene, 0.0, 1.0)
    structure_mask = np.maximum.reduce(
        [ball_alpha_total > 0.04, wire_alpha_total > 0.04, marker_mask > 0.08]
    )
    return scene, ball_labels, wire_labels, structure_mask, object_contours


def _make_gain(
    width: int,
    height: int,
    center: tuple[float, float],
    coefficient_2: float,
    coefficient_4: float,
) -> np.ndarray:
    x = np.arange(width, dtype=np.float64)[None, :]
    y = np.arange(height, dtype=np.float64)[:, None]
    sx = (x - center[0]) / (0.62 * width)
    sy = (y - center[1]) / (0.62 * height)
    radius_squared = sx * sx + sy * sy
    gain = 1.0 + coefficient_2 * radius_squared + coefficient_4 * radius_squared**2
    return np.clip(gain, 1.0, None).astype(np.float64)


def distort_points(
    points: np.ndarray,
    center: tuple[float, float],
    coefficient: float,
    width: int,
    height: int,
) -> np.ndarray:
    points = np.asarray(points, dtype=np.float64)
    radius_norm = 0.5 * math.hypot(width, height)
    dx = points[:, 0] - center[0]
    dy = points[:, 1] - center[1]
    r2 = (dx * dx + dy * dy) / (radius_norm * radius_norm)
    scale = 1.0 + coefficient * r2
    return np.column_stack((center[0] + dx * scale, center[1] + dy * scale))


def undistort_points(
    points: np.ndarray,
    center: tuple[float, float],
    coefficient: float,
    width: int,
    height: int,
    iterations: int = 12,
) -> np.ndarray:
    points = np.asarray(points, dtype=np.float64)
    radius_norm = 0.5 * math.hypot(width, height)
    corrected = points.copy()
    for _ in range(iterations):
        dx = corrected[:, 0] - center[0]
        dy = corrected[:, 1] - center[1]
        r2 = (dx * dx + dy * dy) / (radius_norm * radius_norm)
        corrected = np.column_stack(
            (
                center[0] + (points[:, 0] - center[0]) / (1.0 + coefficient * r2),
                center[1] + (points[:, 1] - center[1]) / (1.0 + coefficient * r2),
            )
        )
    return corrected


def _similarity_matrix(
    scale: float, angle_degrees: float, tx: float, ty: float
) -> np.ndarray:
    angle = math.radians(angle_degrees)
    cosine = math.cos(angle) * scale
    sine = math.sin(angle) * scale
    return np.array(
        [[cosine, -sine, tx], [sine, cosine, ty], [0.0, 0.0, 1.0]],
        dtype=np.float64,
    )


def _apply_homography(points: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    points = np.asarray(points, dtype=np.float64)
    homogeneous = np.column_stack((points, np.ones(len(points))))
    transformed = homogeneous @ matrix.T
    return transformed[:, :2] / transformed[:, 2:3]


def _warp_to_raw(
    canonical: np.ndarray,
    inverse_similarity: np.ndarray,
    distortion_center: tuple[float, float],
    distortion_k: float,
) -> np.ndarray:
    height, width = canonical.shape
    yy, xx = np.mgrid[0:height, 0:width]
    raw_points = np.column_stack((xx.ravel().astype(np.float64), yy.ravel().astype(np.float64)))
    camera_points = undistort_points(
        raw_points, distortion_center, distortion_k, width, height
    )
    layout_points = _apply_homography(camera_points, inverse_similarity)
    padding = 40
    padded = np.pad(np.asarray(canonical, dtype=np.float64), padding, mode="edge")
    sampled = bilinear_sample(
        padded,
        layout_points[:, 0] + padding,
        layout_points[:, 1] + padding,
    )
    return sampled.reshape(height, width)


def _circle_band(
    width: int,
    height: int,
    center: tuple[float, float],
    radius: float,
    thickness: float,
) -> np.ndarray:
    x = np.arange(width, dtype=np.float64)[None, :]
    y = np.arange(height, dtype=np.float64)[:, None]
    radial = np.hypot(x - center[0], y - center[1])
    return np.abs(radial - radius) <= thickness


def _wire_band(
    width: int,
    height: int,
    control: list[tuple[float, float]],
    wire_width: float,
    thickness: float,
) -> np.ndarray:
    centerline = _quadratic_curve(control, 72)
    padding = int(math.ceil(wire_width + thickness + 5.0))
    xmin = max(0, int(np.floor(centerline[:, 0].min())) - padding)
    xmax = min(width, int(np.ceil(centerline[:, 0].max())) + padding + 1)
    ymin = max(0, int(np.floor(centerline[:, 1].min())) - padding)
    ymax = min(height, int(np.ceil(centerline[:, 1].max())) + padding + 1)
    yy, xx = np.mgrid[ymin:ymax, xmin:xmax]
    distance = _curve_distance(
        xx.astype(np.float64), yy.astype(np.float64), centerline
    )
    band = np.zeros((height, width), dtype=bool)
    local = np.abs(distance - wire_width / 2.0) <= thickness
    band[ymin:ymax, xmin:xmax] = local
    return band


def generate_dataset(
    output_dir: Path,
    seed: int,
    sample_count: int = 5,
    width: int = DEFAULT_WIDTH,
    height: int = DEFAULT_HEIGHT,
) -> dict[str, Any]:
    if sample_count <= 0:
        raise ValueError("sample_count must be positive")
    if width < 256 or height < 256:
        raise ValueError("canvas must be at least 256 x 256")

    root = Path(output_dir)
    samples_dir = root / "samples"
    samples_dir.mkdir(parents=True, exist_ok=True)
    layout = _layout_definition(width, height)
    write_json(root / "layout.json", layout)

    samples: list[dict[str, Any]] = []
    for sample_index in range(sample_count):
        sample_id = f"sample_{sample_index + 1:04d}"
        sample_seed = int(seed) + 1009 * (sample_index + 1)
        rng = np.random.default_rng(sample_seed)
        sample_dir = samples_dir / sample_id
        sample_dir.mkdir(parents=True, exist_ok=True)

        ball_radii = [
            float(base_radius + rng.uniform(-0.9, 0.9))
            for _, _, _, base_radius in BALL_LAYOUT
        ]
        wire_widths = [float(rng.uniform(2.25, 2.75)) for _ in WIRE_LAYOUT]
        reference, ball_labels, wire_labels, structure_mask, contours = _make_reference(
            width, height, layout, rng, ball_radii, wire_widths
        )

        distortion_center = (0.5 * width, 0.5 * height)
        distortion_k = float(rng.uniform(-0.075, 0.075))
        semantic_scale = float(rng.uniform(0.988, 1.012))
        semantic_angle = float(rng.uniform(-1.35, 1.35))
        semantic_tx = float(rng.uniform(-5.5, 5.5))
        semantic_ty = float(rng.uniform(-5.5, 5.5))
        raw_to_canonical = _similarity_matrix(
            semantic_scale, semantic_angle, semantic_tx, semantic_ty
        )
        canonical_to_raw = np.linalg.inv(raw_to_canonical)

        warped = _warp_to_raw(
            reference, raw_to_canonical, distortion_center, distortion_k
        )
        defocus_sigma = float(rng.uniform(0.85, 1.35))
        sensor_sigma = float(rng.uniform(0.012, 0.020))
        blurred = gaussian_blur(warped, defocus_sigma)

        vignette_center = (
            float(0.5 * width + rng.uniform(-20.0, 20.0)),
            float(0.5 * height + rng.uniform(-16.0, 16.0)),
        )
        gain_truth = _make_gain(
            width,
            height,
            vignette_center,
            coefficient_2=float(rng.uniform(0.35, 0.50)),
            coefficient_4=float(rng.uniform(0.10, 0.20)),
        )
        noisy = blurred / gain_truth + rng.normal(
            0.0, sensor_sigma, size=blurred.shape
        )
        raw = np.clip(noisy, 0.0, 1.0)

        marker_layout_points = np.asarray(
            [MARKER_LAYOUT[marker_id] for marker_id in ("TL", "TR", "BL", "BR")],
            dtype=np.float64,
        )
        marker_camera_points = _apply_homography(
            marker_layout_points, canonical_to_raw
        )
        marker_raw_points = distort_points(
            marker_camera_points,
            distortion_center,
            distortion_k,
            width,
            height,
        )
        marker_raw = {
            marker_id: marker_raw_points[index].tolist()
            for index, marker_id in enumerate(("TL", "TR", "BL", "BR"))
        }
        marker_canonical = {
            marker_id: list(MARKER_LAYOUT[marker_id])
            for marker_id in ("TL", "TR", "BL", "BR")
        }

        contour_band = np.zeros((height, width), dtype=bool)
        for (_, bx, by, _), radius in zip(BALL_LAYOUT, ball_radii):
            contour_band |= _circle_band(width, height, (bx, by), radius, 2.2)
        for (_, control), wire_width in zip(WIRE_LAYOUT, wire_widths):
            contour_band |= _wire_band(
                width, height, control, wire_width, thickness=2.2
            )

        x = np.arange(width, dtype=np.float64)[None, :]
        y = np.arange(height, dtype=np.float64)[:, None]
        marker_support = np.zeros((height, width), dtype=bool)
        for marker_id, point in MARKER_LAYOUT.items():
            marker_support |= (x - point[0]) ** 2 + (y - point[1]) ** 2 <= 10.0**2
        metal_support = np.zeros((height, width), dtype=bool)
        for layer in layout["layers"]:
            if layer["name"] == "PASSIVATION":
                continue
            mask = _polygon_mask(layer["polygons"], width, height, supersample=1)
            metal_support |= mask > 0.02
        border = np.zeros((height, width), dtype=bool)
        border[20:-20, 20:-20] = True
        flat_mask = (
            border
            & ~contour_band
            & ~dilate_binary(structure_mask, 3)
            & ~dilate_binary(contour_band, 2)
            & ~dilate_binary(marker_support, 3)
            & ~dilate_binary(metal_support, 4)
        )
        reference_gradient = np.hypot(
            np.gradient(reference, axis=0), np.gradient(reference, axis=1)
        )
        flat_mask &= reference_gradient < float(
            np.percentile(reference_gradient[border], 58.0)
        )
        flat_mask &= gaussian_blur(structure_mask.astype(np.float64), 3.0) < 0.01
        flat_mask &= gaussian_blur(metal_support.astype(np.float64), 3.0) < 0.01

        ball_region = ball_labels > 0
        truth = {
            "schema_version": 1,
            "sample_id": sample_id,
            "markers": {
                "raw": marker_raw,
                "canonical": marker_canonical,
                "layout": marker_canonical,
            },
            "geometry": {
                "raw_to_canonical_homography": raw_to_canonical.tolist(),
                "canonical_to_raw_homography": canonical_to_raw.tolist(),
                "radial_distortion": {
                    "center": list(distortion_center),
                    "coefficient": distortion_k,
                    "model": "p_raw=c+(p_cam-c)*(1+k*r2)",
                },
            },
            "degradation": {
                "defocus_sigma": defocus_sigma,
                "sensor_noise_sigma": sensor_sigma,
                "vignette_center": list(vignette_center),
            },
            "structures": {
                "balls": [
                    {
                        "id": ball_id,
                        "center": [bx, by],
                        "radius": radius,
                    }
                    for (ball_id, bx, by, _), radius in zip(BALL_LAYOUT, ball_radii)
                ],
                "wires": [
                    {
                        "id": wire_id,
                        "control_points": control,
                        "width": wire_width,
                    }
                    for (wire_id, control), wire_width in zip(WIRE_LAYOUT, wire_widths)
                ],
            },
            "contours": contours,
        }
        truth_arrays_path = sample_dir / "truth_arrays.npz"
        np.savez_compressed(
            truth_arrays_path,
            gain_truth=gain_truth.astype(np.float32),
            flat_mask=flat_mask.astype(np.uint8),
            ball_labels=ball_labels,
            wire_labels=wire_labels,
            contour_band=contour_band.astype(np.uint8),
            marker_support=marker_support.astype(np.uint8),
        )

        reference_u16 = np.clip(np.rint(reference * 65535.0), 0, 65535).astype(
            np.uint16
        )
        raw_u16 = np.clip(np.rint(raw * 65535.0), 0, 65535).astype(np.uint16)
        write_png_u16(sample_dir / "raw.png", raw_u16)
        write_png_u16(sample_dir / "reference.png", reference_u16)
        np.save(sample_dir / "gain_truth.npy", gain_truth.astype(np.float32))
        debug_rgb = np.repeat(
            np.clip(
                (raw - raw.min()) / max(float(raw.max() - raw.min()), 1e-9), 0.0, 1.0
            )[..., None],
            3,
            axis=2,
        )
        write_png_rgb(sample_dir / "raw_preview.png", debug_rgb)
        write_json(sample_dir / "truth.json", truth)

        samples.append(
            {
                "id": sample_id,
                "seed": sample_seed,
                "raw": f"samples/{sample_id}/raw.png",
                "reference": f"samples/{sample_id}/reference.png",
                "gain_truth": f"samples/{sample_id}/gain_truth.npy",
                "truth": f"samples/{sample_id}/truth.json",
                "truth_arrays": f"samples/{sample_id}/truth_arrays.npz",
                "preview": f"samples/{sample_id}/raw_preview.png",
            }
        )

    manifest = {
        "schema_version": 1,
        "generator_version": GENERATOR_VERSION,
        "seed": int(seed),
        "canvas": {"width": width, "height": height},
        "layout": "layout.json",
        "samples": samples,
        "notes": {
            "truth_scope": "Truth files are for verification only; processing never reads truth.",
            "gain_definition": "Multiplicative flat-field correction gain; raw = clean/gain + noise.",
        },
    }
    write_json(root / "manifest.json", manifest)
    return manifest

