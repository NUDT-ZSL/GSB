from __future__ import annotations

import hashlib
import json
import math
import os
import struct
import tempfile
import zlib
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from .constants import EXIT_DATA_ERROR, EXIT_MISSING_INPUT


class BusinessError(Exception):
    def __init__(self, message: str, exit_code: int = EXIT_DATA_ERROR):
        super().__init__(message)
        self.exit_code = exit_code


class MissingInputError(BusinessError):
    def __init__(self, message: str):
        super().__init__(message, EXIT_MISSING_INPUT)


def ensure_dir(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def require_file(path: str | Path, description: str | None = None) -> Path:
    file_path = Path(path)
    if not file_path.is_file():
        label = description or str(file_path)
        raise MissingInputError(f"缺少必要输入文件: {label}")
    return file_path


def read_json(path: str | Path, description: str | None = None) -> Any:
    file_path = require_file(path, description)
    try:
        with file_path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise BusinessError(f"JSON 格式错误 {file_path}: {exc}") from exc


def write_json(path: str | Path, payload: Any) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=target.parent, delete=False
    ) as handle:
        handle.write(data)
        handle.write("\n")
        temp_name = handle.name
    os.replace(temp_name, target)
    return target


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fingerprint(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:16]


def project_path(base: str | Path, relative: str | Path) -> Path:
    return Path(base) / Path(relative)


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def box_iou(box_a: Sequence[float], box_b: Sequence[float]) -> float:
    ax1, ay1, ax2, ay2 = (float(value) for value in box_a)
    bx1, by1, bx2, by2 = (float(value) for value in box_b)
    inter_x1 = max(ax1, bx1)
    inter_y1 = max(ay1, by1)
    inter_x2 = min(ax2, bx2)
    inter_y2 = min(ay2, by2)
    inter_width = max(0.0, inter_x2 - inter_x1)
    inter_height = max(0.0, inter_y2 - inter_y1)
    intersection = inter_width * inter_height
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - intersection
    if union <= 0.0:
        return 0.0
    return intersection / union


def best_match(
    candidate_box: Sequence[float],
    annotations: Iterable[dict[str, Any]],
    candidate_class: str,
) -> tuple[dict[str, Any] | None, float]:
    best_annotation = None
    best_iou = 0.0
    for annotation in annotations:
        if annotation.get("class") != candidate_class:
            continue
        iou = box_iou(candidate_box, annotation["bbox"])
        if iou > best_iou:
            best_iou = iou
            best_annotation = annotation
    return best_annotation, best_iou


def bbox_center(box: Sequence[float]) -> tuple[float, float]:
    x1, y1, x2, y2 = (float(value) for value in box)
    return (x1 + x2) / 2.0, (y1 + y2) / 2.0


def bbox_shift(box_a: Sequence[float], box_b: Sequence[float]) -> float:
    ax, ay = bbox_center(box_a)
    bx, by = bbox_center(box_b)
    return math.hypot(bx - ax, by - ay)


def sigmoid(value: np.ndarray | float) -> np.ndarray | float:
    return 1.0 / (1.0 + np.exp(-np.clip(value, -60.0, 60.0)))


def logit(probability: float) -> float:
    clipped = clamp(float(probability), 1e-6, 1.0 - 1e-6)
    return math.log(clipped / (1.0 - clipped))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    )


def write_png(path: str | Path, image: np.ndarray) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    array = np.asarray(image)
    if array.ndim != 3 or array.shape[2] != 3:
        raise BusinessError("PNG 图像必须为 H×W×3 RGB 数组")
    if array.dtype != np.uint8:
        array = np.clip(array, 0, 255).astype(np.uint8)
    height, width, _ = array.shape
    raw = bytearray()
    for row in array:
        raw.extend(b"\x00")
        raw.extend(row.tobytes())
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    data = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", header)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _png_chunk(b"IEND", b"")
    )
    with tempfile.NamedTemporaryFile("wb", dir=target.parent, delete=False) as handle:
        handle.write(data)
        temp_name = handle.name
    os.replace(temp_name, target)
    return target


def read_png(path: str | Path) -> np.ndarray:
    file_path = require_file(path, "PNG 图像")
    data = file_path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise BusinessError(f"不是有效 PNG 文件: {file_path}")
    offset = 8
    width = height = bit_depth = color_type = None
    idat_parts: list[bytes] = []
    while offset < len(data):
        if offset + 8 > len(data):
            raise BusinessError(f"PNG 数据截断: {file_path}")
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        kind = data[offset + 4 : offset + 8]
        payload_start = offset + 8
        payload_end = payload_start + length
        payload = data[payload_start:payload_end]
        offset = payload_end + 4
        if kind == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", payload[:10])
        elif kind == b"IDAT":
            idat_parts.append(payload)
        elif kind == b"IEND":
            break
    if width is None or height is None or bit_depth != 8 or color_type != 2:
        raise BusinessError(f"仅支持 8 位 RGB PNG: {file_path}")
    raw = zlib.decompress(b"".join(idat_parts))
    stride = width * 3
    expected = height * (stride + 1)
    if len(raw) != expected:
        raise BusinessError(f"PNG 像素数据长度异常: {file_path}")
    rows = []
    for row_index in range(height):
        start = row_index * (stride + 1)
        filter_type = raw[start]
        row = np.frombuffer(raw[start + 1 : start + 1 + stride], dtype=np.uint8)
        if filter_type == 0:
            rows.append(row.reshape(width, 3))
        elif filter_type == 2:
            previous = rows[-1] if rows else np.zeros((width, 3), dtype=np.uint8)
            restored = row.astype(np.int16) + previous.astype(np.int16)
            rows.append(np.clip(restored, 0, 255).astype(np.uint8))
        else:
            raise BusinessError(
                f"当前读取器仅支持 PNG filter 0/2，得到 {filter_type}: {file_path}"
            )
    return np.stack(rows, axis=0)


def mean_or_zero(values: Sequence[float]) -> float:
    return float(sum(values) / len(values)) if values else 0.0
