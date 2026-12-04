"""Fabric texture loading, surface sampling and seam continuity checks."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
import math

import numpy as np
from PIL import Image

from .errors import TextureError
from .mesh import Edge, Mesh, UnwrapConstraints, canonical_edge
from .parametric import UnwrapResult
from .topology import build_edge_faces


@dataclass
class Texture:
    pixels: np.ndarray
    wrap: str = "clamp"

    def __post_init__(self) -> None:
        pixels = np.asarray(self.pixels)
        if pixels.ndim != 3 or pixels.shape[2] not in (3, 4):
            raise TextureError(
                "E_TEXTURE",
                "texture must have shape (height, width, 3 or 4)",
                {"shape": list(pixels.shape)},
            )
        if pixels.shape[2] == 4:
            alpha = pixels[..., 3:4].astype(np.float64) / 255.0
            pixels = (
                pixels[..., :3].astype(np.float64) * alpha
                + 255.0 * (1.0 - alpha)
            )
        if pixels.dtype != np.uint8:
            pixels = np.clip(np.rint(pixels), 0, 255).astype(np.uint8)
        self.pixels = pixels
        if self.wrap not in {"clamp", "repeat"}:
            raise TextureError(
                "E_TEXTURE",
                "texture wrap mode must be clamp or repeat",
                {"wrap": self.wrap},
            )

    @property
    def width(self) -> int:
        return int(self.pixels.shape[1])

    @property
    def height(self) -> int:
        return int(self.pixels.shape[0])

    @classmethod
    def from_path(cls, path: str | Path, wrap: str = "clamp") -> "Texture":
        try:
            with Image.open(path) as image:
                pixels = np.asarray(image.convert("RGB"), dtype=np.uint8).copy()
        except (OSError, ValueError) as exc:
            raise TextureError(
                "E_TEXTURE",
                "could not read texture image",
                {"path": str(path), "exception": str(exc)},
            )
        return cls(pixels=pixels, wrap=wrap)

    @classmethod
    def from_array(cls, pixels: np.ndarray, wrap: str = "clamp") -> "Texture":
        return cls(pixels=np.asarray(pixels), wrap=wrap)

    def uv_in_bounds(self, uv: np.ndarray) -> np.ndarray:
        uv = np.asarray(uv, dtype=np.float64)
        if self.wrap == "repeat":
            return np.ones(uv.shape[:-1], dtype=bool)
        return np.all((uv >= -1e-12) & (uv <= 1.0 + 1e-12), axis=-1)

    def sample(self, uv: np.ndarray) -> np.ndarray:
        """Bilinearly sample texture at UV coordinates.

        UV ``v`` follows the common garment convention: v=0 is the bottom row
        of the image and v=1 is the top row.
        """

        uv = np.asarray(uv, dtype=np.float64)
        scalar = uv.ndim == 1
        if scalar:
            uv = uv[None, :]
        if uv.ndim != 2 or uv.shape[1] != 2:
            raise TextureError(
                "E_TEXTURE",
                "UV sample input must have shape (n, 2)",
                {"shape": list(uv.shape)},
            )
        u = uv[:, 0]
        v = uv[:, 1]
        if self.wrap == "repeat":
            u = np.mod(u, 1.0)
            v = np.mod(v, 1.0)
            x = u * self.width - 0.5
            y = (1.0 - v) * self.height - 0.5
        else:
            u = np.clip(u, 0.0, 1.0)
            v = np.clip(v, 0.0, 1.0)
            x = u * (self.width - 1)
            y = (1.0 - v) * (self.height - 1)

        x0 = np.floor(x).astype(np.int64)
        y0 = np.floor(y).astype(np.int64)
        tx = x - x0
        ty = y - y0
        x1 = x0 + 1
        y1 = y0 + 1
        if self.wrap == "repeat":
            x0 %= self.width
            x1 %= self.width
            y0 %= self.height
            y1 %= self.height
        else:
            x0 = np.clip(x0, 0, self.width - 1)
            x1 = np.clip(x1, 0, self.width - 1)
            y0 = np.clip(y0, 0, self.height - 1)
            y1 = np.clip(y1, 0, self.height - 1)
        c00 = self.pixels[y0, x0].astype(np.float64)
        c10 = self.pixels[y0, x1].astype(np.float64)
        c01 = self.pixels[y1, x0].astype(np.float64)
        c11 = self.pixels[y1, x1].astype(np.float64)
        tx = tx[:, None]
        ty = ty[:, None]
        result = (
            c00 * (1.0 - tx) * (1.0 - ty)
            + c10 * tx * (1.0 - ty)
            + c01 * (1.0 - tx) * ty
            + c11 * tx * ty
        )
        result = np.clip(np.rint(result), 0, 255).astype(np.uint8)
        return result[0] if scalar else result


def _face_signed_area_uv(unwrap: UnwrapResult, face: int) -> float:
    p0, p1, p2 = unwrap.face_uv[face]
    return float(
        0.5
        * (
            (p1[0] - p0[0]) * (p2[1] - p0[1])
            - (p1[1] - p0[1]) * (p2[0] - p0[0])
        )
    )


def _edge_local_corners(face: np.ndarray, edge: Edge) -> tuple[int, int, int]:
    u, v = edge
    for i in range(3):
        a, b = int(face[i]), int(face[(i + 1) % 3])
        if canonical_edge(a, b) == edge:
            return i, (i + 1) % 3, (i + 2) % 3
    raise ValueError("edge is not part of face")


def _sample_pair_for_seam(
    mesh: Mesh,
    unwrap: UnwrapResult,
    texture: Texture,
    edge: Edge,
    face_a: int,
    face_b: int,
    sample_count: int,
    zigzag: float,
) -> dict:
    ts = np.linspace(0.05, 0.95, sample_count, dtype=np.float64)
    u_index, v_index, w_index = _edge_local_corners(mesh.faces[face_a], edge)
    a_index_b, b_index_b, c_index_b = _edge_local_corners(mesh.faces[face_b], edge)
    # Pick the vertex opposite the seam consistently for both adjacent faces.
    third_a = int(mesh.faces[face_a, w_index])
    third_b = int(mesh.faces[face_b, c_index_b])
    inside_a = np.zeros(sample_count, dtype=np.float64)
    inside_b = np.zeros(sample_count, dtype=np.float64)
    base = float(np.clip(zigzag, 0.01, 0.45))
    for k in range(sample_count):
        modulation = 1.0 + (0.65 if k % 2 == 0 else -0.55)
        delta = float(np.clip(base * modulation, 0.005, 0.48))
        inside_a[k] = delta
        inside_b[k] = delta

    weights_a = np.stack(
        [
            (1.0 - inside_a) * (1.0 - ts),
            (1.0 - inside_a) * ts,
            inside_a,
        ],
        axis=1,
    )
    weights_b = np.stack(
        [
            (1.0 - inside_b) * (1.0 - ts),
            (1.0 - inside_b) * ts,
            inside_b,
        ],
        axis=1,
    )
    # Face B may list the seam edge in the opposite direction.  Use its own
    # local edge corners rather than assuming a global ordering.
    edge_endpoints_b = (
        int(mesh.faces[face_b, a_index_b]),
        int(mesh.faces[face_b, b_index_b]),
    )
    if edge_endpoints_b[0] != edge[0]:
        weights_b = weights_b[:, [1, 0, 2]]

    uv_a = weights_a @ unwrap.face_uv[face_a]
    uv_b = weights_b @ unwrap.face_uv[face_b]
    xyz_a = weights_a @ mesh.vertices[mesh.faces[face_a]]
    xyz_b = weights_b @ mesh.vertices[mesh.faces[face_b]]
    colors_a = texture.sample(uv_a)
    colors_b = texture.sample(uv_b)
    in_bounds_a = texture.uv_in_bounds(uv_a)
    in_bounds_b = texture.uv_in_bounds(uv_b)
    difference = np.max(
        np.abs(colors_a.astype(np.int32) - colors_b.astype(np.int32)), axis=1
    ).astype(np.float64)
    area_a = _face_signed_area_uv(unwrap, face_a)
    area_b = _face_signed_area_uv(unwrap, face_b)
    uv_flip = area_a <= 1e-15 or area_b <= 1e-15
    out_of_bounds = not (np.all(in_bounds_a) and np.all(in_bounds_b))
    return {
        "samples": sample_count,
        "parameter_values": [float(x) for x in ts],
        "uv_side_a": uv_a,
        "uv_side_b": uv_b,
        "xyz_side_a": xyz_a,
        "xyz_side_b": xyz_b,
        "colors_side_a": colors_a,
        "colors_side_b": colors_b,
        "differences": difference,
        "mean_difference": float(np.mean(difference)),
        "max_difference": float(np.max(difference)),
        "rms_difference": float(math.sqrt(np.mean(np.square(difference)) )),
        "uv_flip": bool(uv_flip),
        "sample_out_of_bounds": bool(out_of_bounds),
        "third_vertices": [third_a, third_b],
    }


def seam_texture_report(
    mesh: Mesh,
    unwrap: UnwrapResult,
    texture: Texture,
    constraints: UnwrapConstraints | None = None,
    seam_edges: Iterable[Edge] | None = None,
) -> dict:
    constraints = constraints or unwrap.constraints
    texture.wrap = constraints.texture_wrap
    edges = frozenset(unwrap.cut_edges if seam_edges is None else seam_edges)
    edge_faces = build_edge_faces(mesh.faces)
    records: list[dict] = []
    exceeded: list[dict] = []
    for edge in sorted(edges):
        incident = edge_faces.get(edge, [])
        if len(incident) != 2:
            records.append(
                {
                    "edge": list(edge),
                    "length": float(
                        np.linalg.norm(mesh.vertices[edge[0]] - mesh.vertices[edge[1]])
                    ),
                    "status": "skipped",
                    "reason": "seam edge is not interior to two faces",
                    "incident_faces": incident,
                }
            )
            continue
        sample = _sample_pair_for_seam(
            mesh,
            unwrap,
            texture,
            edge,
            int(incident[0]),
            int(incident[1]),
            constraints.texture_samples_per_seam,
            constraints.texture_zigzag,
        )
        length = float(
            np.linalg.norm(mesh.vertices[edge[0]] - mesh.vertices[edge[1]])
        )
        record = {
            "edge": list(edge),
            "length": length,
            "incident_faces": [int(incident[0]), int(incident[1])],
            "status": "compared",
            "samples": int(sample["samples"]),
            "mean_pixel_difference": sample["mean_difference"],
            "max_pixel_difference": sample["max_difference"],
            "rms_pixel_difference": sample["rms_difference"],
            "uv_flip": sample["uv_flip"],
            "sample_out_of_bounds": sample["sample_out_of_bounds"],
            "parameter_values": sample["parameter_values"],
            "uv_side_a": sample["uv_side_a"].tolist(),
            "uv_side_b": sample["uv_side_b"].tolist(),
            "position_side_a": sample["xyz_side_a"].tolist(),
            "position_side_b": sample["xyz_side_b"].tolist(),
            "pixel_side_a": sample["colors_side_a"].tolist(),
            "pixel_side_b": sample["colors_side_b"].tolist(),
            "pixel_differences": sample["differences"].tolist(),
            "causes": [],
        }
        if sample["max_difference"] > constraints.texture_difference_threshold:
            causes: list[str] = []
            if sample["uv_flip"]:
                causes.append("uv_flip")
            if sample["sample_out_of_bounds"]:
                causes.append("sample_out_of_bounds")
            if not causes:
                causes.append("texture_content_difference")
            record["causes"] = causes
            exceeded.append(
                {
                    "edge": list(edge),
                    "max_pixel_difference": sample["max_difference"],
                    "mean_pixel_difference": sample["mean_difference"],
                    "causes": causes,
                }
            )
        records.append(record)

    compared = [record for record in records if record["status"] == "compared"]
    return {
        "texture_size": [texture.width, texture.height],
        "texture_wrap": texture.wrap,
        "threshold": float(constraints.texture_difference_threshold),
        "seam_edge_count": len(edges),
        "compared_edge_count": len(compared),
        "skipped_edge_count": len(records) - len(compared),
        "max_pixel_difference": max(
            (record["max_pixel_difference"] for record in compared), default=0
        ),
        "mean_edge_difference": float(
            np.mean([record["mean_pixel_difference"] for record in compared])
        )
        if compared
        else 0.0,
        "exceeded_edges": exceeded,
        "exceeded_edge_count": len(exceeded),
        "uv_flip_edge_count": sum(1 for record in compared if record["uv_flip"]),
        "out_of_bounds_edge_count": sum(
            1 for record in compared if record["sample_out_of_bounds"]
        ),
        "edges": records,
    }


def map_texture_to_surface(
    mesh: Mesh,
    unwrap: UnwrapResult,
    texture: Texture,
    *,
    include_samples: bool = False,
) -> dict:
    """Sample the texture at each face center using its per-face UV mapping."""

    face_uv = unwrap.face_uv
    uv = np.mean(face_uv, axis=1)
    in_bounds = texture.uv_in_bounds(uv)
    colors = texture.sample(uv)
    positions = np.mean(mesh.vertices[mesh.faces], axis=1)
    report = {
        "face_count": mesh.n_faces,
        "sampled_face_count": int(np.count_nonzero(in_bounds)),
        "out_of_bounds_face_count": int(np.count_nonzero(~in_bounds)),
        "unique_colors": int(len(np.unique(colors, axis=0))) if len(colors) else 0,
    }
    if include_samples:
        report["samples"] = [
            {
                "face": int(face),
                "position": positions[face].tolist(),
                "uv": uv[face].tolist(),
                "pixel": colors[face].tolist(),
                "in_bounds": bool(in_bounds[face]),
            }
            for face in range(mesh.n_faces)
        ]
    return report
