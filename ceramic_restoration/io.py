from __future__ import annotations

from pathlib import Path

import numpy as np

from .util import ensure_dir, read_json, sha256_file, write_json


VERTEX_DTYPE = np.dtype("<f4")
FACE_DTYPE = np.dtype("<i4")
DEPTH_DTYPE = np.dtype("<f4")


def write_binary_array(path: str | Path, array: np.ndarray, dtype: np.dtype | str) -> Path:
    path = Path(path)
    ensure_dir(path.parent)
    target_dtype = np.dtype(dtype)
    contiguous = np.ascontiguousarray(array, dtype=target_dtype)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("wb") as handle:
        handle.write(contiguous.tobytes(order="C"))
    tmp.replace(path)
    return path


def read_binary_array(
    path: str | Path,
    dtype: np.dtype | str,
    shape: tuple[int, ...] | list[int] | None = None,
) -> np.ndarray:
    target_dtype = np.dtype(dtype)
    data = np.fromfile(Path(path), dtype=target_dtype)
    if shape is not None:
        expected = int(np.prod(shape))
        if data.size != expected:
            raise ValueError(f"{path}: expected {expected} elements, found {data.size}")
        data = data.reshape(tuple(shape))
    return data


def write_mesh_binary(
    directory: str | Path,
    stem: str,
    vertices: np.ndarray,
    faces: np.ndarray,
    *,
    extra: dict | None = None,
) -> dict:
    directory = ensure_dir(directory)
    vertices = np.asarray(vertices, dtype=np.float32)
    faces = np.asarray(faces, dtype=np.int32)
    vertex_path = directory / f"{stem}_vertices.f32"
    face_path = directory / f"{stem}_faces.i32"
    write_binary_array(vertex_path, vertices, VERTEX_DTYPE)
    write_binary_array(face_path, faces, FACE_DTYPE)
    descriptor = {
        "stem": stem,
        "vertex_file": vertex_path.name,
        "face_file": face_path.name,
        "vertex_count": int(vertices.shape[0]),
        "face_count": int(faces.shape[0]),
        "vertex_dtype": "little-endian float32",
        "face_dtype": "little-endian int32",
        "vertex_shape": [int(vertices.shape[0]), 3],
        "face_shape": [int(faces.shape[0]), 3],
        "vertex_sha256": sha256_file(vertex_path),
        "face_sha256": sha256_file(face_path),
    }
    if extra:
        descriptor.update(extra)
    write_json(directory / f"{stem}_mesh.json", descriptor)
    return descriptor


def load_mesh_descriptor(path: str | Path) -> tuple[np.ndarray, np.ndarray, dict]:
    path = Path(path)
    descriptor = read_json(path)
    directory = path.parent
    vertices = read_binary_array(
        directory / descriptor["vertex_file"],
        VERTEX_DTYPE,
        tuple(descriptor.get("vertex_shape", [descriptor["vertex_count"], 3])),
    ).astype(np.float64)
    faces = read_binary_array(
        directory / descriptor["face_file"],
        FACE_DTYPE,
        tuple(descriptor.get("face_shape", [descriptor["face_count"], 3])),
    ).astype(np.int64)
    return vertices, faces, descriptor


def write_displacement_map(
    directory: str | Path,
    resolution: int,
    values: np.ndarray,
) -> dict:
    directory = ensure_dir(directory)
    values = np.asarray(values, dtype=np.float32)
    if values.shape != (resolution, resolution):
        raise ValueError(f"displacement map must be {(resolution, resolution)}, got {values.shape}")
    path = directory / f"displacement_{resolution}.f32"
    write_binary_array(path, values, "<f4")
    return {
        "resolution": int(resolution),
        "file": path.name,
        "rows": int(resolution),
        "cols": int(resolution),
        "dtype": "little-endian float32",
        "sha256": sha256_file(path),
    }


def load_displacement_map(directory: str | Path, descriptor: dict) -> np.ndarray:
    path = Path(directory) / descriptor["file"]
    shape = (int(descriptor["rows"]), int(descriptor["cols"]))
    return read_binary_array(path, "<f4", shape).astype(np.float64)
