"""Self-contained layer bitstreams with parameter sets and integer transforms."""

from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .transform import block_coordinates, dequantize, forward_wht, inverse_wht, quantize
from .util import sha256_bytes

MAGIC = b"WPL1"


@dataclass
class DecodedLayer:
    image: np.ndarray
    mask: np.ndarray
    pps: dict[str, Any]
    stream_bytes: int


@dataclass
class ParsedStream:
    pps: dict[str, Any]
    mask_blob: bytes
    payload_blob: bytes
    raw: bytes


def _palette_array(palette: Iterable[dict[str, Any]]) -> np.ndarray:
    return np.asarray([entry["rgb"] for entry in palette], dtype=np.int16)


def _best_palette_index(block: np.ndarray, block_mask: np.ndarray, palette: np.ndarray) -> int:
    pixels = block[block_mask].astype(np.int32)
    if pixels.size == 0:
        return 0
    penalties = []
    for color in palette:
        diff = pixels - color
        penalties.append(int(np.sum(diff * diff)))
    return int(np.argmin(penalties))


def encode_layer_stream(
    *,
    layer_id: int,
    layer_name: str,
    frame_index: int,
    timestamp_ms: int,
    shot_id: int,
    image: np.ndarray,
    mask: np.ndarray,
    palette: list[dict[str, Any]],
    palette_version: int,
    blend_version: int,
    blend_alpha: float,
    background_rgb: list[int],
    layer_order: list[int],
    qstep: int,
    revision_id: int,
    block_size: int = 8,
) -> bytes:
    values = np.asarray(image, dtype=np.uint8)
    mask_values = np.asarray(mask, dtype=bool)
    if values.ndim != 3 or values.shape[2] != 3:
        raise ValueError("layer image must have shape HxWx3")
    if values.shape[:2] != mask_values.shape:
        raise ValueError("mask and image dimensions differ")
    if values.shape[0] % block_size or values.shape[1] % block_size:
        raise ValueError("image dimensions must be divisible by block size")

    palette_values = _palette_array(palette)
    coordinates = block_coordinates(mask_values, block_size)
    palette_indices = bytearray()
    coefficient_blocks = np.empty(
        (len(coordinates), 3, block_size, block_size), dtype=np.int16
    )
    for block_index, (y, x) in enumerate(coordinates):
        block = values[y : y + block_size, x : x + block_size].astype(np.int16)
        block_mask = mask_values[y : y + block_size, x : x + block_size]
        palette_index = _best_palette_index(block, block_mask, palette_values)
        palette_indices.append(palette_index)
        predictor = palette_values[palette_index]
        residual = block.astype(np.int32) - predictor[None, None, :]
        for channel in range(3):
            coefficients = forward_wht(residual[..., channel])
            coefficient_blocks[block_index, channel] = quantize(coefficients, qstep)

    raw_payload = bytes(palette_indices) + coefficient_blocks.astype("<i2").tobytes()
    payload_blob = zlib.compress(raw_payload, level=9)
    packed_mask = np.packbits(mask_values.reshape(-1)).tobytes()
    mask_blob = zlib.compress(packed_mask, level=9)

    pps: dict[str, Any] = {
        "codec": "WPL1",
        "layer_id": int(layer_id),
        "layer_name": layer_name,
        "frame_index": int(frame_index),
        "timestamp_ms": int(timestamp_ms),
        "shot_id": int(shot_id),
        "width": int(values.shape[1]),
        "height": int(values.shape[0]),
        "block_size": int(block_size),
        "qstep": int(qstep),
        "palette_version": int(palette_version),
        "blend_version": int(blend_version),
        "revision_id": int(revision_id),
        "palette": palette,
        "blend_alpha": float(blend_alpha),
        "background_rgb": [int(value) for value in background_rgb],
        "layer_order": [int(value) for value in layer_order],
        "mask_encoding": "packbits-flat+zlib",
        "coefficient_encoding": "int16-le interleaved palette-index bytes then Bx3x8x8",
        "mask_pixels": int(np.count_nonzero(mask_values)),
        "block_count": len(coordinates),
        "mask_blob_bytes": len(mask_blob),
        "payload_blob_bytes": len(payload_blob),
        "mask_crc32": f"{zlib.crc32(mask_blob) & 0xFFFFFFFF:08x}",
        "payload_crc32": f"{zlib.crc32(payload_blob) & 0xFFFFFFFF:08x}",
    }
    header = json.dumps(
        pps, separators=(",", ":"), sort_keys=True, ensure_ascii=False
    ).encode("utf-8")
    return MAGIC + struct.pack("<I", len(header)) + header + mask_blob + payload_blob


def parse_stream(source: str | Path | bytes) -> ParsedStream:
    raw = source if isinstance(source, bytes) else Path(source).read_bytes()
    if len(raw) < 12 or raw[:4] != MAGIC:
        raise ValueError("not a WPL1 layer stream")
    header_len = struct.unpack("<I", raw[4:8])[0]
    header_start = 8
    header_end = header_start + header_len
    pps = json.loads(raw[header_start:header_end].decode("utf-8"))
    mask_len = int(pps["mask_blob_bytes"])
    payload_len = int(pps["payload_blob_bytes"])
    mask_start = header_end
    payload_start = mask_start + mask_len
    stream_end = payload_start + payload_len
    if stream_end != len(raw):
        raise ValueError(
            f"stream length mismatch: header says {stream_end}, file has {len(raw)}"
        )
    mask_blob = raw[mask_start:payload_start]
    payload_blob = raw[payload_start:stream_end]
    if f"{zlib.crc32(mask_blob) & 0xFFFFFFFF:08x}" != pps["mask_crc32"]:
        raise ValueError("mask blob checksum mismatch")
    if f"{zlib.crc32(payload_blob) & 0xFFFFFFFF:08x}" != pps["payload_crc32"]:
        raise ValueError("payload blob checksum mismatch")
    return ParsedStream(pps=pps, mask_blob=mask_blob, payload_blob=payload_blob, raw=raw)


def decode_layer_stream(source: str | Path | bytes) -> DecodedLayer:
    """Decode one stream without consulting any project file or sibling stream."""

    parsed = parse_stream(source)
    pps = parsed.pps
    width = int(pps["width"])
    height = int(pps["height"])
    block_size = int(pps["block_size"])
    packed_mask = np.frombuffer(zlib.decompress(parsed.mask_blob), dtype=np.uint8)
    mask = np.unpackbits(packed_mask)[: height * width].reshape(height, width).astype(bool)
    coordinates = block_coordinates(mask, block_size)
    if len(coordinates) != int(pps["block_count"]):
        raise ValueError("block count does not match embedded mask")
    palette = _palette_array(pps["palette"])
    raw_payload = zlib.decompress(parsed.payload_blob)
    index_bytes = len(coordinates)
    palette_indices = np.frombuffer(raw_payload[:index_bytes], dtype=np.uint8)
    coefficient_count = len(coordinates) * 3 * block_size * block_size
    coefficient_bytes = coefficient_count * 2
    if len(raw_payload) != index_bytes + coefficient_bytes:
        raise ValueError("payload size does not match block count")
    coefficient_blocks = np.frombuffer(
        raw_payload[index_bytes:], dtype="<i2", count=coefficient_count
    ).reshape(len(coordinates), 3, block_size, block_size)
    image = np.zeros((height, width, 3), dtype=np.uint8)
    qstep = int(pps["qstep"])
    for block_index, (y, x) in enumerate(coordinates):
        predictor = palette[int(palette_indices[block_index])]
        for channel in range(3):
            coefficients = dequantize(coefficient_blocks[block_index, channel], qstep)
            residual = inverse_wht(coefficients)
            block = np.rint(residual + predictor[channel]).astype(np.int32)
            image[y : y + block_size, x : x + block_size, channel] = np.clip(
                block, 0, 255
            ).astype(np.uint8)
    image = image * mask[..., None].astype(np.uint8)
    return DecodedLayer(image=image, mask=mask, pps=pps, stream_bytes=len(parsed.raw))


def compose_layers(layers: Iterable[DecodedLayer]) -> np.ndarray:
    records = sorted(layers, key=lambda item: int(item.pps["layer_id"]))
    if not records:
        raise ValueError("no layers to compose")
    background = np.asarray(records[0].pps["background_rgb"], dtype=np.float64)
    for record in records[1:]:
        if list(record.pps["background_rgb"]) != list(records[0].pps["background_rgb"]):
            raise ValueError("layer parameter sets disagree on background colour")
    height = int(records[0].pps["height"])
    width = int(records[0].pps["width"])
    image = np.broadcast_to(background, (height, width, 3)).copy()
    for record in records:
        if int(record.pps["width"]) != width or int(record.pps["height"]) != height:
            raise ValueError("layer resolution mismatch")
        alpha = float(record.pps["blend_alpha"])
        alpha_map = record.mask.astype(np.float64) * alpha
        alpha_rgb = alpha_map[..., None]
        image = image * (1.0 - alpha_rgb) + record.image.astype(np.float64) * alpha_rgb
    return np.clip(np.rint(image), 0, 255).astype(np.uint8)


def stream_path(stream_dir: str | Path, layer_id: int, timestamp_ms: int) -> Path:
    return Path(stream_dir) / f"layer_{layer_id:02d}" / f"{timestamp_ms:06d}.wpl"


def write_stream(path: str | Path, data: bytes) -> dict[str, Any]:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    pps = parse_stream(data).pps
    return {
        "path": str(target),
        "bytes": len(data),
        "sha256": sha256_bytes(data),
        "layer_id": int(pps["layer_id"]),
        "frame_index": int(pps["frame_index"]),
        "timestamp_ms": int(pps["timestamp_ms"]),
        "shot_id": int(pps["shot_id"]),
        "qstep": int(pps["qstep"]),
        "palette_version": int(pps["palette_version"]),
        "blend_version": int(pps["blend_version"]),
        "revision_id": int(pps["revision_id"]),
    }
