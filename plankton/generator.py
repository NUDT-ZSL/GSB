"""Fixed-seed synthetic microscope image sequence generator.

Renders plankton-like elongated ellipsoids fixed in the slide/world frame
while the microscope stage translates along a known physical distance.
Only NumPy and Pillow are used.
"""

from __future__ import annotations

import json
import os

import numpy as np
from PIL import Image, ImageDraw

from .geometry import camera_matrix, project_points, rotation_z

SCENARIOS = ("nominal", "weak_texture", "overlap")


def _world_keypoints(centre: np.ndarray, half_axes: np.ndarray, yaw: float,
                     rng: np.random.Generator) -> np.ndarray:
    """Dense surface-ish keypoint set on a tri-axial ellipsoid (body frame samples)."""
    samples = []
    for x in (-1.0, -0.5, 0.0, 0.5, 1.0):
        for y in (-0.8, 0.0, 0.8):
            for z in (-0.8, 0.0, 0.8):
                residual = max(0.0, 1.0 - x * x - y * y * 0.4 - z * z * 0.4)
                if residual < 0.05:
                    continue
                samples.append((x, y * np.sqrt(residual + 0.2), z * np.sqrt(residual + 0.2)))
    for _ in range(30):
        direction = rng.normal(size=3)
        direction /= np.linalg.norm(direction)
        samples.append(tuple(direction * np.array([1.0, 0.55, 0.55])))
    local = np.asarray(samples, dtype=np.float64) * half_axes.reshape(1, 3)
    return local @ rotation_z(yaw).T + centre.reshape(1, 3)


def _make_individual(rng: np.random.Generator, index: int, overlap: bool,
                     bounds: dict) -> dict:
    x = rng.uniform(bounds["x"][0], bounds["x"][1])
    y = rng.uniform(bounds["y"][0], bounds["y"][1])
    z = rng.uniform(bounds["z"][0], bounds["z"][1])
    centre = np.array([x, y, z])
    length_mm = float(rng.uniform(0.45, 0.85))
    width_mm = float(rng.uniform(0.12, 0.2))
    half_axes = np.array([length_mm * 0.5, width_mm * 0.5, width_mm * 0.5])
    yaw = float(rng.uniform(0.0, np.pi))
    # Distinct per-individual body tint and speckle palette keep overlapping
    # bodies distinguishable in local image descriptors.
    body_tint = int(rng.integers(140, 205))
    speckle_tone_bias = int(rng.integers(-20, 25))
    if overlap:
        # Every overlap-scene individual belongs to an explicit pair whose
        # centroids are close in the image plane but separated along the
        # optical Z axis: indistinguishable in a single 2-D frame, separable
        # once the 3-D point cloud is reconstructed.
        pair_index = index // 2
        is_second = index % 2
        base_x = bounds["x"][0] + 0.35 + 1.2 * (pair_index % 3)
        base_y = bounds["y"][0] + 0.5
        base_z = bounds["z"][0] + 0.45
        centre = np.array([
            base_x + (0.06 if is_second else 0.0),
            base_y + (0.05 if is_second else 0.0),
            base_z + (0.5 if is_second else 0.0),
        ])
    keypoints = _world_keypoints(centre, half_axes, yaw, rng)
    # Fixed per-speckle appearance (radius + tone) makes each texture point
    # distinctive across frames while remaining attached to the individual.
    speckle_appearance = [
        {
            "radius": int(rng.integers(1, 3)),
            "tone": int(np.clip(rng.integers(35, 110) + speckle_tone_bias, 20, 150)),
            "offset": (float(rng.uniform(-0.3, 0.3)), float(rng.uniform(-0.3, 0.3))),
        }
        for _ in keypoints
    ]
    return {
        "id": index,
        "centre_mm": [float(v) for v in centre],
        "half_axes_mm": [float(v) for v in half_axes],
        "body_length_mm": float(2.0 * half_axes[0]),
        "yaw_rad": yaw,
        "texture_rich": True,
        "keypoints_world_mm": [[float(v) for v in p] for p in keypoints],
        "speckle_appearance": speckle_appearance,
        "body_tint": body_tint,
        "speckle_tone_bias": speckle_tone_bias,
    }


def _render_ellipsoid(draw: ImageDraw.ImageDraw, K: np.ndarray, R: np.ndarray, t: np.ndarray,
                      individual: dict, rng: np.random.Generator, weak_texture: bool) -> None:
    def point_in_polygon(point: np.ndarray, polygon: np.ndarray) -> bool:
        x, y = point
        inside = False
        j = polygon.shape[0] - 1
        for i in range(polygon.shape[0]):
            xi, yi = polygon[i]
            xj, yj = polygon[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi:
                inside = not inside
            j = i
        return inside

    centre = np.asarray(individual["centre_mm"])
    half = np.asarray(individual["half_axes_mm"])
    yaw = individual["yaw_rad"]
    # Project centre and the body-axis tips to get an oriented projected ellipse.
    tips_world = np.vstack(
        [
            centre,
            centre + rotation_z(yaw).T @ np.array([half[0], 0.0, 0.0]),
            centre - rotation_z(yaw).T @ np.array([half[0], 0.0, 0.0]),
            centre + rotation_z(yaw).T @ np.array([0.0, half[1], 0.0]),
            centre - rotation_z(yaw).T @ np.array([0.0, half[1], 0.0]),
        ]
    )
    proj, depth = project_points(tips_world, K, R, t)
    if np.any(depth <= 0.05):
        return
    c = proj[0]
    major = 0.5 * (proj[1] - proj[2])
    minor = 0.5 * (proj[3] - proj[4])
    rx = max(2.0, float(np.linalg.norm(major)))
    ry = max(2.0, float(np.linalg.norm(minor)))
    shade = int(individual.get("body_tint", rng.integers(150, 210)))
    theta = np.linspace(0.0, 2.0 * np.pi, 24, endpoint=False)
    outline = np.array([
        tuple(c + major * np.cos(a) + minor * np.sin(a)) for a in theta
    ])
    draw.polygon([tuple(p) for p in outline], fill=(shade, shade, shade + 10),
                 outline=(235, 235, 240))
    # Oriented major axis line gives a strong, stable feature.
    draw.line([tuple(proj[1]), tuple(proj[2])], fill=(90, 90, 100), width=1)
    if not weak_texture:
        kp_world = np.asarray(individual["keypoints_world_mm"])
        kp_uv, kp_depth = project_points(kp_world, K, R, t)
        # Visibility: in front of the camera and inside the projected body
        # polygon, so texture never leaks outside the plankton outline.
        visible = np.array([
            d > 0.05 and point_in_polygon(uv, outline)
            for uv, d in zip(kp_uv, kp_depth)
        ])
        appearance = individual["speckle_appearance"]
        for point_index in np.where(visible)[0]:
            u, v = kp_uv[point_index]
            spec = appearance[point_index]
            r = spec["radius"]
            tone = spec["tone"]
            draw.ellipse(
                [u - r, v - r, u + r, v + r],
                fill=(tone, tone, min(255, tone + 8)),
            )


def _render_marker(draw: ImageDraw.ImageDraw, K: np.ndarray, R: np.ndarray, t: np.ndarray,
                   cfg: dict) -> dict:
    marker = cfg["reference_marker"]
    side = marker["side_mm"]
    x0, y0 = marker["world_xy_mm"]
    z = marker["world_z_mm"]
    corners = np.array(
        [
            [x0, y0, z],
            [x0 + side, y0, z],
            [x0 + side, y0 + side, z],
            [x0, y0 + side, z],
        ]
    )
    proj, depth = project_points(corners, K, R, t)
    if np.all(depth > 0.05):
        draw.polygon([tuple(p) for p in proj], outline=(250, 250, 250), width=2)
        draw.line([tuple(proj[0]), tuple(proj[2])], fill=(250, 250, 250), width=1)
    return {"corner_uv": proj.tolist(), "depth_mm": [float(v) for v in depth]}


def generate_sequence(out_dir: str, scenario: str, seed: int, cfg: dict,
                      num_frames: int = 5) -> dict:
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}, expected one of {SCENARIOS}")
    rng = np.random.default_rng(seed)
    os.makedirs(out_dir, exist_ok=True)
    K = camera_matrix(cfg)
    cam = cfg["camera"]
    weak_texture = scenario == "weak_texture"
    overlap = scenario == "overlap"

    if weak_texture:
        num_individuals = 3
    elif overlap:
        num_individuals = 6
    else:
        num_individuals = 7

    bounds = {"x": (-1.9, 1.0), "y": (-1.1, 1.1), "z": (1.6, 2.6)}
    individuals = []
    min_separation_mm = 1.1
    for idx in range(num_individuals):
        ind = _make_individual(rng, idx, overlap, bounds)
        if not overlap:
            # Nominal / weak-texture scenes keep bodies separable in 3-D;
            # explicit overlap pairs only occur in the overlap scenario.
            for _attempt in range(400):
                centres = [np.asarray(other["centre_mm"]) for other in individuals]
                if not centres or all(
                    np.linalg.norm(np.asarray(ind["centre_mm"]) - c) >= min_separation_mm
                    for c in centres
                ):
                    break
                ind = _make_individual(rng, idx, overlap, bounds)
            else:
                raise RuntimeError(
                    f"could not place individual {idx} with min separation {min_separation_mm}mm"
                )
        if weak_texture:
            ind["texture_rich"] = False
        individuals.append(ind)

    stage_step = np.asarray(cfg["stage_translation_mm"], dtype=np.float64)
    frames_meta = []
    for frame_id in range(num_frames):
        # Stage moves +X in the world; camera optical axis stays along +Z.
        t = stage_step * frame_id
        R = np.eye(3)
        img = Image.new("RGB", (cam["width"], cam["height"]), (18, 22, 28))
        draw = ImageDraw.Draw(img)
        # Static background texture (world-fixed specks).
        bg_specks = rng.uniform(-2.6, 2.0, size=(140, 2))
        bg_z = 2.9
        bg_world = np.hstack([bg_specks, np.full((140, 1), bg_z)])
        bg_uv, bg_depth = project_points(bg_world, K, R, t)
        visible = (bg_depth > 0.05)
        for u, v in bg_uv[visible]:
            if 0 <= u < cam["width"] and 0 <= v < cam["height"]:
                tone = int(rng.integers(28, 48))
                draw.point((u, v), fill=(tone, tone, tone + 4))
        marker_info = _render_marker(draw, K, R, t, cfg)
        for ind in individuals:
            _render_ellipsoid(draw, K, R, t, ind, rng, weak_texture)
        img_path = os.path.join(out_dir, f"frame_{frame_id:03d}.png")
        img.save(img_path)
        frames_meta.append(
            {
                "frame_id": frame_id,
                "image": os.path.basename(img_path),
                "R": R.tolist(),
                "t_mm": [float(v) for v in t],
                "marker_projection": marker_info,
            }
        )

    metadata = {
        "scenario": scenario,
        "seed": seed,
        "camera": cfg["camera"],
        "frame_interval_s": cfg["frame_interval_s"],
        "stage_translation_mm": cfg["stage_translation_mm"],
        "reference_marker": cfg["reference_marker"],
        "frames": frames_meta,
        "individuals": individuals,
    }
    with open(os.path.join(out_dir, "ground_truth.json"), "w", encoding="utf-8") as fh:
        json.dump(metadata, fh, indent=2)
    return metadata
