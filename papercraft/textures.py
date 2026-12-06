from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .io_utils import write_png
from .models import Plan


@dataclass
class TextureResult:
    image_paths: dict[str, Path]
    raw_image_paths: dict[str, Path]
    seam_results: list[dict[str, Any]] = field(default_factory=list)
    contact_sheet_path: Path | None = None
    width: int = 128
    height: int = 128

    def to_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "images": {
                face_id: {"path": str(path), "raw_path": str(self.raw_image_paths.get(face_id, ""))}
                for face_id, path in self.image_paths.items()
            },
            "contact_sheet": str(self.contact_sheet_path) if self.contact_sheet_path else None,
            "seams": self.seam_results,
        }


def hex_to_rgb(value: str, default: tuple[int, int, int] = (217, 217, 217)) -> np.ndarray:
    if not isinstance(value, str):
        return np.array(default, dtype=float)
    text = value.strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) == 3:
        text = "".join(character * 2 for character in text)
    try:
        if len(text) != 6:
            raise ValueError
        return np.array([int(text[index : index + 2], 16) for index in (0, 2, 4)], dtype=float)
    except (ValueError, TypeError):
        return np.array(default, dtype=float)


def render_face_texture(face_index: int, face_color: str, texture_spec: dict[str, Any], base_seed: int, size: int = 128) -> np.ndarray:
    spec = texture_spec or {}
    seed = int(spec.get("seed", base_seed + face_index * 137))
    rng = np.random.default_rng(seed)

    u_axis, v_axis = np.meshgrid(
        np.linspace(0.0, 1.0, size),
        np.linspace(0.0, 1.0, size),
        indexing="xy",
    )
    base = hex_to_rgb(face_color)
    accent = hex_to_rgb(str(spec.get("accent", "#2f6fdb")), (47, 111, 219))
    line_color = hex_to_rgb(str(spec.get("line_color", "#263238")), (38, 50, 56))
    kind = str(spec.get("kind", "grid")).lower()
    scale = float(spec.get("scale", 4.0))
    phase = float(spec.get("phase", 0.0))
    angle_deg = float(spec.get("angle_deg", 0.0))
    line_width = float(spec.get("line_width", 0.08))
    angle_rad = np.deg2rad(angle_deg)

    rgb = np.broadcast_to(base, (size, size, 3)).copy()
    coordinate = u_axis * np.cos(angle_rad) + v_axis * np.sin(angle_rad)

    if kind == "stripes":
        wave = 0.5 + 0.5 * np.sin(2.0 * np.pi * (scale * coordinate + phase))
        mask = wave > 0.58
        rgb[mask] = accent
        highlight = np.abs(np.sin(2.0 * np.pi * (scale * coordinate + phase))) < 0.08
        rgb[highlight] = line_color * 0.55 + rgb[highlight] * 0.45
    elif kind == "grid":
        line_u = np.abs(np.sin(np.pi * (scale * u_axis + phase)))
        line_v = np.abs(np.sin(np.pi * (scale * v_axis + phase)))
        mask = (line_u < line_width) | (line_v < line_width)
        rgb[mask] = line_color
        intersections = (line_u < line_width) & (line_v < line_width)
        rgb[intersections] = accent
    elif kind == "dots":
        frac_u = (scale * u_axis + phase) % 1.0
        frac_v = (scale * v_axis + phase) % 1.0
        distance = np.sqrt((frac_u - 0.5) ** 2 + (frac_v - 0.5) ** 2)
        mask = distance < 0.18
        rgb[mask] = accent
    elif kind == "checker":
        checker = (
            np.floor(scale * u_axis + phase).astype(int) + np.floor(scale * v_axis + phase).astype(int)
        ) % 2 == 0
        rgb[checker] = accent
    elif kind == "wave":
        wave_one = np.sin(2.0 * np.pi * (scale * u_axis + phase))
        wave_two = np.sin(2.0 * np.pi * (scale * (u_axis + v_axis) + phase))
        mask = wave_one + 0.35 * wave_two > 0.82
        rgb[mask] = accent
    else:
        paper_wave = 0.5 + 0.5 * np.sin(2.0 * np.pi * (3.0 * u_axis + 2.0 * v_axis + phase))
        rgb = rgb * (0.96 + 0.04 * paper_wave[:, :, None])

    grain = rng.normal(0.0, 2.0, (size, size, 1))
    fibers = 1.2 * np.sin(2.0 * np.pi * (37.0 * u_axis + 11.0 * v_axis))[:, :, None]
    rgb = np.clip(rgb + grain + fibers, 0.0, 255.0).astype(np.uint8)
    alpha = np.full((size, size), 255, dtype=np.uint8)
    return np.dstack([rgb, alpha])


def _luminance(rgb_profile: np.ndarray) -> np.ndarray:
    values = np.asarray(rgb_profile, dtype=float)
    return 0.299 * values[:, 0] + 0.587 * values[:, 1] + 0.114 * values[:, 2]


def _zscore(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=float)
    return (values - np.mean(values)) / (np.std(values) + 1e-6)


def _corner_uv_map(face) -> dict[str, tuple[float, float]]:
    corners = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    return {vertex_id: corners[index] for index, vertex_id in enumerate(face.vertex_ids[:4])}


def sample_border_profile(
    image: np.ndarray,
    uv_start: tuple[float, float],
    uv_end: tuple[float, float],
    samples: int = 64,
    strip_width: int = 4,
) -> np.ndarray:
    height, width = image.shape[:2]
    ts = np.linspace(0.0, 1.0, samples)
    us = uv_start[0] * (1.0 - ts) + uv_end[0] * ts
    vs = uv_start[1] * (1.0 - ts) + uv_end[1] * ts
    profile = np.zeros((samples, 3), dtype=float)

    if abs(uv_start[0] - uv_end[0]) < 1e-9:
        column = int(round(uv_start[0] * (width - 1)))
        if uv_start[0] <= 0.5:
            columns = [min(width - 1, column + offset) for offset in range(strip_width)]
        else:
            columns = [max(0, column - offset) for offset in range(strip_width)]
        for index, v_value in enumerate(vs):
            row = int(round(v_value * (height - 1)))
            profile[index] = image[row, columns, :3].mean(axis=0)
    elif abs(uv_start[1] - uv_end[1]) < 1e-9:
        row = int(round(uv_start[1] * (height - 1)))
        if uv_start[1] <= 0.5:
            rows = [min(height - 1, row + offset) for offset in range(strip_width)]
        else:
            rows = [max(0, row - offset) for offset in range(strip_width)]
        for index, u_value in enumerate(us):
            column = int(round(u_value * (width - 1)))
            profile[index] = image[rows, column, :3].mean(axis=0)
    else:
        for index in range(samples):
            column = int(round(us[index] * (width - 1)))
            row = int(round(vs[index] * (height - 1)))
            profile[index] = image[row, column, :3]
    return profile


def seam_discontinuity_score(profile_a: np.ndarray, profile_b: np.ndarray) -> dict[str, float]:
    lum_a = _luminance(profile_a)
    lum_b = _luminance(profile_b)
    pattern_score = float(np.mean(np.abs(_zscore(lum_a) - _zscore(lum_b))))
    diff_a = np.diff(lum_a)
    diff_b = np.diff(lum_b)
    derivative_score = float(np.mean(np.abs(_zscore(diff_a) - _zscore(diff_b)))) if len(diff_a) else 0.0
    color_score = float(np.mean(np.abs(profile_a - profile_b)) / 255.0)
    return {
        "pattern_profile_score": pattern_score,
        "gradient_profile_score": derivative_score,
        "raw_rgb_distance": color_score,
        "combined_score": float(0.75 * pattern_score + 0.25 * derivative_score),
    }


def _blend_seam_boundary(
    image: np.ndarray,
    uv_start: tuple[float, float],
    uv_end: tuple[float, float],
    shared_profile: np.ndarray,
    strip_width: int = 8,
) -> None:
    height, width = image.shape[:2]
    profile_samples = len(shared_profile)

    def shared_color_at(t: float) -> np.ndarray:
        index = int(round(max(0.0, min(1.0, t)) * (profile_samples - 1)))
        return shared_profile[index]

    if abs(uv_start[0] - uv_end[0]) < 1e-9:
        fixed_u = uv_start[0]
        column = int(round(fixed_u * (width - 1)))
        v0, v1 = uv_start[1], uv_end[1]
        for row in range(height):
            v_value = row / (height - 1)
            t = 0.0 if abs(v1 - v0) < 1e-12 else (v_value - v0) / (v1 - v0)
            color = shared_color_at(t)
            for offset in range(strip_width):
                current_column = column + offset if fixed_u <= 0.5 else column - offset
                if 0 <= current_column < width:
                    alpha = 0.92 * (1.0 - offset / strip_width)
                    image[row, current_column, :3] = (
                        image[row, current_column, :3] * (1.0 - alpha) + color * alpha
                    ).astype(np.uint8)
    elif abs(uv_start[1] - uv_end[1]) < 1e-9:
        fixed_v = uv_start[1]
        row = int(round(fixed_v * (height - 1)))
        u0, u1 = uv_start[0], uv_end[0]
        for column in range(width):
            u_value = column / (width - 1)
            t = 0.0 if abs(u1 - u0) < 1e-12 else (u_value - u0) / (u1 - u0)
            color = shared_color_at(t)
            for offset in range(strip_width):
                current_row = row + offset if fixed_v <= 0.5 else row - offset
                if 0 <= current_row < height:
                    alpha = 0.92 * (1.0 - offset / strip_width)
                    image[current_row, column, :3] = (
                        image[current_row, column, :3] * (1.0 - alpha) + color * alpha
                    ).astype(np.uint8)


def _make_contact_sheet(images: list[tuple[str, np.ndarray]], columns: int = 3, padding: int = 12) -> np.ndarray:
    size = images[0][1].shape[0]
    rows = int(np.ceil(len(images) / columns))
    sheet_width = columns * size + (columns + 1) * padding
    sheet_height = rows * size + (rows + 1) * padding
    sheet = np.full((sheet_height, sheet_width, 4), 245, dtype=np.uint8)
    for index, (_face_id, image) in enumerate(images):
        row = index // columns
        column = index % columns
        y0 = padding + row * (size + padding)
        x0 = padding + column * (size + padding)
        sheet[y0 : y0 + size, x0 : x0 + size] = image
    return sheet


def generate_textures(
    plan: Plan,
    out_dir: str | Path,
    *,
    size: int = 128,
    break_threshold: float = 0.42,
    blend_width: int = 8,
) -> TextureResult:
    out_path = Path(out_dir)
    raw_dir = out_path / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    raw_arrays: dict[str, np.ndarray] = {}
    raw_paths: dict[str, Path] = {}
    final_arrays: dict[str, np.ndarray] = {}
    image_paths: dict[str, Path] = {}
    uv_maps = {face.id: _corner_uv_map(face) for face in plan.faces}

    for face in plan.faces:
        image = render_face_texture(face.index, face.color, face.texture, int(plan.seed or 0), size=size)
        raw_arrays[face.id] = image
        raw_path = raw_dir / f"face_{face.index:02d}_{face.id}.png"
        write_png(raw_path, image)
        raw_paths[face.id] = raw_path
        final_arrays[face.id] = image.copy()

    seam_results: list[dict[str, Any]] = []
    for connection in plan.connections:
        face_a = plan.faces[connection.face_a]
        face_b = plan.faces[connection.face_b]
        uv_a_map = uv_maps[face_a.id]
        uv_b_map = uv_maps[face_b.id]

        uv_pairs: list[tuple[tuple[float, float], tuple[float, float], str, str]] = []
        for vertex_a, vertex_b in connection.endpoint_pairs:
            uv_a = uv_a_map.get(vertex_a)
            uv_b = uv_b_map.get(vertex_b)
            if uv_a is None or uv_b is None:
                break
            uv_pairs.append((uv_a, uv_b, vertex_a, vertex_b))
        if len(uv_pairs) != len(connection.endpoint_pairs) or len(uv_pairs) < 2:
            seam_results.append(
                {
                    "connection_id": connection.id,
                    "status": "uv_mapping_unavailable",
                    "raw_break": True,
                    "combined_score": 999.0,
                }
            )
            continue

        (uv_a0, uv_b0, va0, vb0), (uv_a1, uv_b1, va1, vb1) = uv_pairs[:2]
        profile_a = sample_border_profile(raw_arrays[face_a.id], uv_a0, uv_a1)
        profile_b = sample_border_profile(raw_arrays[face_b.id], uv_b0, uv_b1)
        scores = seam_discontinuity_score(profile_a, profile_b)
        raw_break = scores["combined_score"] > break_threshold

        shared_profile = (profile_a + profile_b) / 2.0
        _blend_seam_boundary(final_arrays[face_a.id], uv_a0, uv_a1, shared_profile, blend_width)
        _blend_seam_boundary(final_arrays[face_b.id], uv_b0, uv_b1, shared_profile, blend_width)

        post_profile_a = sample_border_profile(final_arrays[face_a.id], uv_a0, uv_a1)
        post_profile_b = sample_border_profile(final_arrays[face_b.id], uv_b0, uv_b1)
        post_scores = seam_discontinuity_score(post_profile_a, post_profile_b)
        corrected = post_scores["combined_score"] <= break_threshold

        seam_results.append(
            {
                "connection_id": connection.id,
                "crease_id": connection.crease_id,
                "face_a_id": face_a.id,
                "face_b_id": face_b.id,
                "face_ids": [face_a.id, face_b.id],
                "edge_a_vertices": connection.edge_a,
                "edge_b_vertices": connection.edge_b,
                "endpoint_pairs": connection.endpoint_pairs,
                "raw_scores": scores,
                "post_correction_scores": post_scores,
                "break_threshold": break_threshold,
                "raw_texture_break": raw_break,
                "continuity_corrected": corrected,
                "status": "break_detected_and_blended" if raw_break else ("continuous_after_blend" if corrected else "continuous"),
            }
        )

    contact_images: list[tuple[str, np.ndarray]] = []
    for face in plan.faces:
        final_path = out_path / f"face_{face.index:02d}_{face.id}.png"
        write_png(final_path, final_arrays[face.id])
        image_paths[face.id] = final_path
        contact_images.append((face.id, final_arrays[face.id]))

    contact_sheet_path = out_path / "texture_contact_sheet.png"
    write_png(contact_sheet_path, _make_contact_sheet(contact_images))

    return TextureResult(
        image_paths=image_paths,
        raw_image_paths=raw_paths,
        seam_results=seam_results,
        contact_sheet_path=contact_sheet_path,
        width=size,
        height=size,
    )
