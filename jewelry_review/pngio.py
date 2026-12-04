"""仅依赖标准库 zlib/struct 的 8-bit PNG 读写。

写入口输出 RGB（color type 2）PNG，并可把缺陷真值以 ``tEXt`` 块内嵌；
读取入口支持灰度/RGB/RGBA 与 PNG 全部五种扫描线滤波，保证组件不依赖
Pillow 等第三方图像库。
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Dict, Optional, Tuple

import numpy as np

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(chunk_type: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + chunk_type
        + data
        + struct.pack(">I", zlib.crc32(chunk_type + data) & 0xFFFFFFFF)
    )


def write_png(path: str | Path, rgb: np.ndarray, text: Optional[Dict[str, str]] = None) -> Path:
    """把 HxWx3 的 uint8 RGB 数组写成 PNG；``text`` 写入 tEXt 块。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    array = np.asarray(rgb, dtype=np.uint8)
    if array.ndim != 3 or array.shape[2] != 3:
        raise ValueError("write_png 仅支持 HxWx3 RGB uint8 数组")
    height, width, _ = array.shape
    raw = bytearray()
    for row in array:
        raw.append(0)  # filter type 0 (None)
        raw.extend(row.tobytes())
    idat = zlib.compress(bytes(raw), level=6)
    chunks = [
        _PNG_SIGNATURE,
        _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)),
    ]
    for keyword, value in (text or {}).items():
        keyword_bytes = keyword.encode("latin-1", errors="strict")[:79]
        value_bytes = str(value).encode("latin-1", errors="replace")
        chunks.append(_chunk(b"tEXt", keyword_bytes + b"\x00" + value_bytes))
    chunks.append(_chunk(b"IDAT", idat))
    chunks.append(_chunk(b"IEND", b""))
    path.write_bytes(b"".join(chunks))
    return path


def _parse_chunks(data: bytes):
    if data[:8] != _PNG_SIGNATURE:
        raise ValueError("不是合法 PNG 文件")
    offset = 8
    chunks = []
    while offset < len(data):
        (length,) = struct.unpack(">I", data[offset : offset + 4])
        chunk_type = data[offset + 4 : offset + 8]
        chunk_data = data[offset + 8 : offset + 8 + length]
        offset += 12 + length
        chunks.append((chunk_type, chunk_data))
        if chunk_type == b"IEND":
            break
    return chunks


def read_png(path: str | Path) -> np.ndarray:
    """读取 PNG 为 HxWx3 uint8 RGB（灰度/ RGBA 会转换）。"""
    array, _ = read_png_with_text(path)
    return array


def read_png_with_text(path: str | Path) -> Tuple[np.ndarray, Dict[str, str]]:
    data = Path(path).read_bytes()
    chunks = _parse_chunks(data)
    text: Dict[str, str] = {}
    width = height = bit_depth = color_type = None
    idat_parts = []
    for chunk_type, chunk_data in chunks:
        if chunk_type == b"IHDR":
            width, height, bit_depth, color_type, _comp, _filt, _inter = struct.unpack(">IIBBBBB", chunk_data)
        elif chunk_type == b"IDAT":
            idat_parts.append(chunk_data)
        elif chunk_type == b"tEXt":
            keyword, value = chunk_data.split(b"\x00", 1)
            text[keyword.decode("latin-1")] = value.decode("latin-1", errors="replace")
    if bit_depth != 8:
        raise ValueError(f"仅支持 8-bit PNG，收到 bit_depth={bit_depth}")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ValueError(f"不支持的 PNG color type={color_type}")
    raw = zlib.decompress(b"".join(idat_parts))
    stride = width * channels
    rows = []
    previous = np.zeros(stride, dtype=np.int16)
    pos = 0
    for _ in range(height):
        filter_type = raw[pos]
        pos += 1
        line = np.frombuffer(raw[pos : pos + stride], dtype=np.uint8).astype(np.int16)
        pos += stride
        reconstructed = _unfilter_line(filter_type, line, previous, channels)
        rows.append(reconstructed.astype(np.uint8).reshape(width, channels))
        previous = reconstructed
    image = np.stack(rows, axis=0)  # H x W x C
    if color_type == 0:  # 灰度 -> RGB
        image = np.repeat(image[:, :, :1], 3, axis=2)
    elif color_type == 4:  # 灰度+alpha -> RGB
        image = np.repeat(image[:, :, :1], 3, axis=2)
    elif color_type == 6:  # RGBA -> RGB（直接丢弃 alpha，合成图为不透明）
        image = image[:, :, :3]
    return np.ascontiguousarray(image), text


def _unfilter_line(filter_type: int, line: np.ndarray, previous: np.ndarray, channels: int) -> np.ndarray:
    result = line.copy()
    if filter_type == 0:
        return result
    bpp = channels
    if filter_type == 1:  # Sub
        for i in range(len(result)):
            left = result[i - bpp] if i >= bpp else 0
            result[i] = (result[i] + left) & 0xFF
        return result
    if filter_type == 2:  # Up
        result = (result + previous) & 0xFF
        return result
    if filter_type == 3:  # Average
        for i in range(len(result)):
            left = result[i - bpp] if i >= bpp else 0
            result[i] = (result[i] + (left + previous[i]) // 2) & 0xFF
        return result
    if filter_type == 4:  # Paeth
        for i in range(len(result)):
            left = result[i - bpp] if i >= bpp else 0
            up = previous[i]
            up_left = previous[i - bpp] if i >= bpp else 0
            predictor = left + up - up_left
            pa = abs(predictor - left)
            pb = abs(predictor - up)
            pc = abs(predictor - up_left)
            if pa <= pb and pa <= pc:
                selected = left
            elif pb <= pc:
                selected = up
            else:
                selected = up_left
            result[i] = (result[i] + selected) & 0xFF
        return result
    raise ValueError(f"未知 PNG 滤波类型: {filter_type}")
