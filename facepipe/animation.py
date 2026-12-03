"""Self-describing fixed-header binary animation container."""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import FacePipeError

MAGIC = b"FACEBIN1"
VERSION = 1
HEADER_SIZE = 128
HEADER_STRUCT = struct.Struct("<8sIIIIIIIQQ76s")
BLOCK_STRUCT = struct.Struct("<4s4sQQII")
BLOCK_SIZE = BLOCK_STRUCT.size

BLOCK_SPECS = (
    ("JROT", "f32"),
    ("ROOT", "f32"),
    ("VERT", "f32"),
    ("SVID", "u32"),
)


@dataclass
class Readback:
    header: dict[str, Any]
    rotations: np.ndarray
    root_translations: np.ndarray
    sampled_vertices: np.ndarray
    sample_indices: np.ndarray
    checks: dict[str, Any]


def _block(
    magic: bytes,
    dtype: bytes,
    count: int,
    offset: int,
    stride: int,
) -> bytes:
    return BLOCK_STRUCT.pack(magic, dtype, int(count), int(offset), int(stride), 0)


def write_animation(
    path: Path,
    *,
    rotations: np.ndarray,
    root_translations: np.ndarray,
    sampled_vertices: np.ndarray,
    sample_indices: np.ndarray,
    fps: float,
) -> dict[str, Any]:
    rotations = np.asarray(rotations, dtype=np.float32)
    root_translations = np.asarray(root_translations, dtype=np.float32)
    sampled_vertices = np.asarray(sampled_vertices, dtype=np.float32)
    sample_indices = np.asarray(sample_indices, dtype=np.uint32)
    if rotations.ndim != 3 or rotations.shape[2] != 3:
        raise FacePipeError("E_RUN", "rotations must have shape FxJx3", {})
    if root_translations.shape != (rotations.shape[0], 3):
        raise FacePipeError("E_RUN", "root translations must have shape Fx3", {})
    if sampled_vertices.ndim != 3 or sampled_vertices.shape[2] != 3:
        raise FacePipeError("E_RUN", "sampled vertices must have shape FxSx3", {})
    if sampled_vertices.shape[0] != rotations.shape[0]:
        raise FacePipeError("E_RUN", "sampled vertices frame count mismatch", {})
    if sample_indices.ndim != 1:
        raise FacePipeError("E_RUN", "sample indices must be one-dimensional", {})
    frame_count, joint_count = rotations.shape[:2]
    sample_count = sampled_vertices.shape[1]
    block_count = len(BLOCK_SPECS)
    data_start = block_count * BLOCK_SIZE
    descriptor_bytes = []
    chunks = []
    offset = data_start

    joints_bytes = rotations.tobytes(order="C")
    descriptor_bytes.append(
        _block(b"JROT", b"f32", int(rotations.size), offset, rotations.itemsize)
    )
    chunks.append(joints_bytes)
    offset += len(joints_bytes)

    root_bytes = root_translations.tobytes(order="C")
    descriptor_bytes.append(
        _block(b"ROOT", b"f32", int(root_translations.size), offset, root_translations.itemsize)
    )
    chunks.append(root_bytes)
    offset += len(root_bytes)

    vertices_bytes = sampled_vertices.tobytes(order="C")
    descriptor_bytes.append(
        _block(b"VERT", b"f32", int(sampled_vertices.size), offset, sampled_vertices.itemsize)
    )
    chunks.append(vertices_bytes)
    offset += len(vertices_bytes)

    indices_bytes = sample_indices.tobytes(order="C")
    descriptor_bytes.append(
        _block(b"SVID", b"u32", int(sample_indices.size), offset, sample_indices.itemsize)
    )
    chunks.append(indices_bytes)
    offset += len(indices_bytes)

    payload = b"".join(descriptor_bytes) + b"".join(chunks)
    checksum = zlib.crc32(payload) & 0xFFFFFFFF
    header = HEADER_STRUCT.pack(
        MAGIC,
        VERSION,
        HEADER_SIZE,
        frame_count,
        int(round(float(fps) * 1000.0)),
        joint_count,
        sample_count,
        block_count,
        len(payload),
        checksum,
        b"\x00" * 76,
    )
    payload_bytes = header + payload
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(payload_bytes)
    temporary.replace(path)
    return {
        "path": path.name,
        "bytes": len(payload_bytes),
        "header_size": HEADER_SIZE,
        "frame_count": frame_count,
        "frame_rate": float(fps),
        "fps_milli": int(round(float(fps) * 1000.0)),
        "joint_count": joint_count,
        "sample_vertex_count": sample_count,
        "block_count": block_count,
        "payload_bytes": len(payload),
        "checksum": checksum,
    }


def read_animation(path: Path) -> Readback:
    try:
        payload_bytes = path.read_bytes()
    except FileNotFoundError:
        raise FacePipeError("E_INPUT", "missing animation file", {"missing": [str(path)]}) from None
    except OSError as exc:
        raise FacePipeError("E_INPUT", f"cannot read animation file: {exc}", {"entry": str(path)}) from None
    if len(payload_bytes) < HEADER_SIZE:
        raise FacePipeError("E_RUN", "animation file is shorter than its header", {"path": str(path)})
    (
        magic,
        version,
        header_size,
        frame_count,
        fps_milli,
        joint_count,
        sample_count,
        block_count,
        payload_size,
        checksum,
        _reserved,
    ) = HEADER_STRUCT.unpack(payload_bytes[:HEADER_SIZE])
    if magic != MAGIC:
        raise FacePipeError("E_RUN", "animation magic is invalid", {"path": str(path), "magic": magic.hex()})
    if version != VERSION:
        raise FacePipeError("E_RUN", "animation version is unsupported", {"path": str(path), "version": version})
    if header_size != HEADER_SIZE:
        raise FacePipeError("E_RUN", "animation header size mismatch", {"path": str(path), "header_size": header_size})
    if len(payload_bytes) != HEADER_SIZE + payload_size:
        raise FacePipeError(
            "E_RUN",
            "animation payload length does not match header declaration",
            {
                "path": str(path),
                "declared_payload_bytes": payload_size,
                "actual_payload_bytes": len(payload_bytes) - HEADER_SIZE,
            },
        )
    payload = payload_bytes[HEADER_SIZE:]
    actual_checksum = zlib.crc32(payload) & 0xFFFFFFFF
    if actual_checksum != checksum:
        raise FacePipeError(
            "E_RUN",
            "animation payload checksum mismatch",
            {"declared_checksum": checksum, "actual_checksum": actual_checksum},
        )
    if block_count != len(BLOCK_SPECS):
        raise FacePipeError(
            "E_RUN",
            "animation block count is unsupported",
            {"path": str(path), "block_count": block_count},
        )
    descriptors: dict[str, dict[str, Any]] = {}
    for index in range(block_count):
        start = index * BLOCK_SIZE
        descriptor = payload[start : start + BLOCK_SIZE]
        if len(descriptor) != BLOCK_SIZE:
            raise FacePipeError("E_RUN", "animation block descriptor is truncated", {"block_index": index})
        block_magic, dtype, count, offset, stride, block_reserved = BLOCK_STRUCT.unpack(descriptor)
        name = block_magic.decode("ascii", errors="replace")
        dtype_name = dtype.rstrip(b"\x00").decode("ascii", errors="replace")
        descriptors[name] = {
            "magic": name,
            "dtype": dtype_name,
            "element_count": int(count),
            "offset": int(offset),
            "stride": int(stride),
            "reserved": int(block_reserved),
        }
    expected = {spec[0] for spec in BLOCK_SPECS}
    if set(descriptors) != expected:
        raise FacePipeError(
            "E_RUN",
            "animation block set is incomplete or unknown",
            {"blocks": sorted(descriptors)},
        )
    expected_counts = {
        "JROT": frame_count * joint_count * 3,
        "ROOT": frame_count * 3,
        "VERT": frame_count * sample_count * 3,
        "SVID": sample_count,
    }
    for name, dtype in (("JROT", "f32"), ("ROOT", "f32"), ("VERT", "f32"), ("SVID", "u32")):
        descriptor = descriptors[name]
        if descriptor["dtype"] != dtype:
            raise FacePipeError("E_RUN", f"animation block {name} dtype mismatch", {"block": name})
        if descriptor["stride"] != 4:
            raise FacePipeError(
                "E_RUN",
                f"animation block {name} stride mismatch",
                {"block": name, "stride": descriptor["stride"]},
            )
        if descriptor["element_count"] != expected_counts[name]:
            raise FacePipeError(
                "E_RUN",
                f"animation block {name} element count mismatch",
                {
                    "block": name,
                    "declared_element_count": descriptor["element_count"],
                    "expected_element_count": expected_counts[name],
                },
            )

    def data_for(name: str) -> bytes:
        descriptor = descriptors[name]
        start = descriptor["offset"]
        size = descriptor["element_count"] * descriptor["stride"]
        if start < block_count * BLOCK_SIZE or start + size > len(payload):
            raise FacePipeError(
                "E_RUN",
                f"animation block {name} lies outside the payload",
                {"block": name, "offset": start, "size": size, "payload_bytes": len(payload)},
            )
        return payload[start : start + size]

    rotations = np.frombuffer(data_for("JROT"), dtype="<f4").reshape(frame_count, joint_count, 3)
    root_translations = np.frombuffer(data_for("ROOT"), dtype="<f4").reshape(frame_count, 3)
    sampled_vertices = np.frombuffer(data_for("VERT"), dtype="<f4").reshape(
        frame_count, sample_count, 3
    )
    sample_indices = np.frombuffer(data_for("SVID"), dtype="<u4").reshape(sample_count)
    if not np.all(np.isfinite(rotations)) or not np.all(np.isfinite(root_translations)):
        raise FacePipeError("E_RUN", "animation contains non-finite joint data", {"path": str(path)})
    if not np.all(np.isfinite(sampled_vertices)):
        raise FacePipeError("E_RUN", "animation contains non-finite vertex data", {"path": str(path)})
    checks = {
        "ok": True,
        "magic": magic.decode("ascii"),
        "header_size": header_size,
        "declared_frame_count": int(frame_count),
        "actual_frame_count": int(rotations.shape[0]),
        "declared_frame_rate_milli": int(fps_milli),
        "declared_joint_count": int(joint_count),
        "actual_joint_count": int(rotations.shape[1]),
        "declared_sample_vertex_count": int(sample_count),
        "actual_sample_vertex_count": int(sampled_vertices.shape[1]),
        "declared_block_count": int(block_count),
        "actual_block_count": len(descriptors),
        "declared_payload_bytes": int(payload_size),
        "actual_payload_bytes": len(payload),
        "declared_checksum": int(checksum),
        "actual_checksum": int(actual_checksum),
        "padding_bytes": int(sum(descriptor["reserved"] for descriptor in descriptors.values())),
        "non_finite_values": 0,
    }
    return Readback(
        header={
            "magic": magic.decode("ascii"),
            "version": int(version),
            "header_size": int(header_size),
            "frame_count": int(frame_count),
            "frame_rate_milli": int(fps_milli),
            "joint_count": int(joint_count),
            "sample_vertex_count": int(sample_count),
            "block_count": int(block_count),
            "payload_bytes": int(payload_size),
            "checksum": int(checksum),
        },
        rotations=rotations,
        root_translations=root_translations,
        sampled_vertices=sampled_vertices,
        sample_indices=sample_indices,
        checks=checks,
    )
