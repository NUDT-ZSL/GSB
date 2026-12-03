"""Deterministic synthetic leaf-venation scan generation."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .util import (
    acute_angle_between_deg,
    cubic_bezier_point,
    cubic_bezier_tangent,
    digest_json,
    polyline_length,
    quadratic_bezier_points,
    read_json,
    resolve_path,
    rotate_vector,
    rounded_points,
    roubnd,
    sha256_file,
    unit_vector,
    write_json,
    write_text,
)

GENERATOR_SCHEMA_VERSION = "venation-generator-1.0"


def _main_control_pixels(
    species: dict[str, Any], image_config: dict[str, Any]
) -> list[list[float]]:
    width = int(image_config["width"])
    height = int(image_config["height"])
    return [
        [float(point[0]) * width, float(point[1]) * height]
        for point in species["venation"]["main_control_points"]
    ]


def build_ground_truth(
    species: dict[str, Any],
    image_config: dict[str, Any],
    seed: int,
) -> dict[str, Any]:
    control = _main_control_pixels(species, image_config)
    main_samples = int(species["venation"]["main_samples"])
    main_points = [
        cubic_bezier_point(control, index / (main_samples - 1))
        for index in range(main_samples)
    ]
    main_list = [[float(point[0]), float(point[1])] for point in main_points]

    secondaries: list[dict[str, Any]] = []
    secondary_paths: list[list[list[float]]] = []
    for index in range(int(species["venation"]["secondary_count"])):
        t = float(species["venation"]["secondary_t"][index])
        side = str(species["venation"]["secondary_side"][index]).lower()
        side_sign = 1.0 if side == "right" else -1.0
        branch_angle = float(species["venation"]["secondary_branch_angles_deg"][index])
        length = float(species["venation"]["secondary_length_px"][index])
        terminal_curve = float(species["venation"]["secondary_terminal_curve_deg"][index])
        main_tangent = cubic_bezier_tangent(control, t)
        start = cubic_bezier_point(control, t)
        axis_to_apex = -unit_vector(main_tangent)
        initial_direction = unit_vector(
            rotate_vector(axis_to_apex, side_sign * branch_angle)
        )
        control_point = start + initial_direction * (length * 0.53)
        terminal_direction = unit_vector(
            rotate_vector(initial_direction, terminal_curve)
        )
        endpoint = control_point + terminal_direction * (length * 0.47)
        path = quadratic_bezier_points(start, control_point, endpoint, 55)
        path_list = [[float(p[0]), float(p[1])] for p in path]
        secondary_paths.append(path_list)

        measured_angle = acute_angle_between_deg(main_tangent, initial_direction)
        secondaries.append(
            {
                "secondary_id": f"S{index + 1:02d}",
                "start_t": roubnd(t),
                "side": side,
                "start": [roubnd(start[0]), roubnd(start[1])],
                "branch_angle_deg": roubnd(measured_angle),
                "requested_branch_angle_deg": roubnd(branch_angle),
                "length_px": roubnd(polyline_length(path_list)),
                "polyline": rounded_points(path_list),
            }
        )

    noise_spurs: list[dict[str, Any]] = []
    noise_paths: list[list[list[float]]] = []
    for index, spur in enumerate(species["venation"].get("noise_spurs", [])):
        t = float(spur["t"])
        side = str(spur["side"]).lower()
        side_sign = 1.0 if side == "right" else -1.0
        angle = float(spur["angle_deg"])
        length = float(spur["length_px"])
        main_tangent = cubic_bezier_tangent(control, t)
        start = cubic_bezier_point(control, t)
        axis_to_apex = -unit_vector(main_tangent)
        direction = unit_vector(rotate_vector(axis_to_apex, side_sign * angle))
        endpoint = start + direction * length
        path = [[float(start[0]), float(start[1]),], [float(endpoint[0]), float(endpoint[1])]]
        noise_paths.append(path)
        noise_spurs.append(
            {
                "spur_id": f"N{index + 1:02d}",
                "start_t": roubnd(t),
                "side": side,
                "length_px": roubnd(length),
                "polyline": rounded_points(path),
                "is_noise": True,
            }
        )

    return {
        "schema_version": GENERATOR_SCHEMA_VERSION,
        "species_id": species["species_id"],
        "species_name": species["species_name"],
        "seed": int(seed),
        "image": {
            "width": int(image_config["width"]),
            "height": int(image_config["height"]),
            "mode": "L",
        },
        "main_vein": {
            "control_points": rounded_points(control),
            "points": rounded_points(main_list),
            "length_px": roubnd(polyline_length(main_list)),
        },
        "secondaries": secondaries,
        "noise_spurs": noise_spurs,
        "_secondary_paths": secondary_paths,
        "_noise_paths": noise_paths,
        "_main_points": main_list,
    }


def _draw_path(
    draw: ImageDraw.ImageDraw,
    points: Sequence[Sequence[float]],
    scale: int,
    width: int,
    gray: int,
) -> None:
    scaled = [(float(point[0]) * scale, float(point[1]) * scale) for point in points]
    if len(scaled) >= 2:
        draw.line(scaled, fill=gray, width=max(1, width * scale), joint="curve")


def render_scan(
    species: dict[str, Any],
    config: dict[str, Any],
    species_index: int,
    ground_truth: dict[str, Any],
) -> np.ndarray:
    image_config = config["image"]
    width = int(image_config["width"])
    height = int(image_config["height"])
    scale = int(image_config["supersample"])
    line_width = int(image_config["line_width"])
    vein_gray = int(image_config["vein_gray"])
    spur_gray = int(image_config["noise_spur_gray"])

    canvas = Image.new("L", (width * scale, height * scale), 255)
    draw = ImageDraw.Draw(canvas)
    _draw_path(
        draw,
        ground_truth["_main_points"],
        scale,
        line_width,
        vein_gray,
    )
    for path in ground_truth["_secondary_paths"]:
        _draw_path(draw, path, scale, line_width, vein_gray)
    for path in ground_truth["_noise_paths"]:
        _draw_path(draw, path, scale, max(2, line_width - 1), spur_gray)

    rng = np.random.default_rng(
        int(config["seed"]) + species_index * 104729 + 17
    )
    speck_count = 7
    for _ in range(speck_count):
        x = int(rng.integers(28, max(29, width - 28)))
        y = int(rng.integers(28, max(29, height - 28)))
        radius = int(rng.integers(1, 3))
        draw.ellipse(
            [
                (x - radius) * scale,
                (y - radius) * scale,
                (x + radius) * scale,
                (y + radius) * scale,
            ],
            fill=spur_gray + 12,
        )

    canvas = canvas.resize((width, height), Image.Resampling.LANCZOS)
    canvas = canvas.filter(ImageFilter.GaussianBlur(radius=0.45))
    vein_mask = np.asarray(canvas, dtype=np.float32) / 255.0

    yy, xx = np.mgrid[0:height, 0:width]
    background = (
        float(image_config["background_mean"])
        + float(image_config["shade_amplitude"])
        * (
            0.55 * np.sin((xx / max(1.0, width - 1)) * math.pi * 1.3)
            + 0.45 * np.sin((yy / max(1.0, height - 1)) * math.pi * 0.9 + 0.4)
        )
    )
    image = background * vein_mask + float(vein_gray) * (1.0 - vein_mask)
    noise = rng.normal(0.0, float(image_config["noise_sigma"]), size=(height, width))
    image = np.clip(image + noise, 0.0, 255.0).astype(np.uint8)
    return image


def sample_version(
    config: dict[str, Any], species: dict[str, Any], root: str | Path
) -> str:
    project_root = Path(root)
    description_path = resolve_path(project_root, species["description"])
    measurements_path = resolve_path(project_root, species["measurements"])
    payload = {
        "generator_schema": GENERATOR_SCHEMA_VERSION,
        "seed": int(config["seed"]),
        "image": config["image"],
        "venation": species["venation"],
        "description_sha256": sha256_file(description_path),
        "measurements_sha256": sha256_file(measurements_path),
    }
    return digest_json(payload)[:12]


def generate_sample(
    config: dict[str, Any],
    species: dict[str, Any],
    species_index: int,
    root: str | Path,
) -> dict[str, Any]:
    project_root = Path(root)
    version = sample_version(config, species, project_root)
    sample_dir = (
        resolve_path(project_root, config["storage"]["sample_root"])
        / species["species_id"]
        / version
    )
    ground_truth = build_ground_truth(species, config["image"], int(config["seed"]))
    image_array = render_scan(species, config, species_index, ground_truth)
    scan_path = sample_dir / "scan.png"
    scan_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(image_array, mode="L").save(scan_path, format="PNG", optimize=False)

    public_ground_truth = {
        key: value
        for key, value in ground_truth.items()
        if not key.startswith("_")
    }
    ground_truth_path = sample_dir / "ground_truth.json"
    write_json(ground_truth_path, public_ground_truth)

    description_path = resolve_path(project_root, species["description"])
    measurements_path = resolve_path(project_root, species["measurements"])
    description_text = description_path.read_text(encoding="utf-8")
    measurements = read_json(measurements_path)
    write_text(sample_dir / "description.txt", description_text)
    write_json(sample_dir / "measurements.json", measurements)

    manifest = {
        "schema_version": "sample-manifest-1.0",
        "generator_schema": GENERATOR_SCHEMA_VERSION,
        "sample_version": version,
        "species_id": species["species_id"],
        "species_name": species["species_name"],
        "seed": int(config["seed"]),
        "source_description_sha256": sha256_file(description_path),
        "source_measurements_sha256": sha256_file(measurements_path),
        "scan_sha256": sha256_file(scan_path),
        "ground_truth_sha256": sha256_file(ground_truth_path),
    }
    write_json(sample_dir / "manifest.json", manifest)
    try:
        relative_sample_path = str(sample_dir.relative_to(project_root))
    except ValueError:
        relative_sample_path = str(sample_dir)
    latest = {
        "species_id": species["species_id"],
        "sample_version": version,
        "relative_path": relative_sample_path,
        "manifest_sha256": sha256_file(sample_dir / "manifest.json"),
    }
    write_json(
        resolve_path(project_root, config["storage"]["sample_root"])
        / species["species_id"]
        / "latest.json",
        latest,
    )
    return {
        "sample_version": version,
        "sample_dir": sample_dir,
        "scan_path": scan_path,
        "ground_truth_path": ground_truth_path,
        "description_path": sample_dir / "description.txt",
        "measurements_path": sample_dir / "measurements.json",
        "manifest": manifest,
    }


def generate_all_samples(
    config: dict[str, Any],
    root: str | Path,
    only_species: str | None = None,
) -> list[dict[str, Any]]:
    generated: list[dict[str, Any]] = []
    for index, species in enumerate(config["species"]):
        if only_species is not None and species["species_id"] != only_species:
            continue
        generated.append(generate_sample(config, species, index, root))
    return generated
