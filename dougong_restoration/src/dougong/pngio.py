"""极简 PNG 读写（仅标准库 zlib/struct），支持 8-bit 灰度/RGB/RGBA。

写入时所有扫描行使用 filter type 0；读取时支持 PNG 规范的 0..4 滤波，
因此本模块写出的法线贴图与预览图可被任意图像软件打开，也可被本包读回。
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def write_png(path: str | Path, image: np.ndarray) -> None:
    """把 uint8 数组（H,W）/（H,W,3）/（H,W,4）写为 PNG。"""
    arr = np.asarray(image)
    if arr.dtype != np.uint8:
        raise ValueError("write_png 仅接受 uint8 数组")
    if arr.ndim == 2:
        height, width = arr.shape
        channels = 1
        color_type = 0
    elif arr.ndim == 3 and arr.shape[2] in (1, 3, 4):
        height, width, channels = arr.shape
        color_type = {1: 0, 3: 2, 4: 6}[channels]
        if channels == 1:
            arr = arr[:, :, 0]
    else:
        raise ValueError(f"不支持的图像形状: {arr.shape}")

    if channels == 1:
        raw = b"".join(b"\x00" + np.ascontiguousarray(arr[i]).tobytes()
                       for i in range(height))
    else:
        raw = b"".join(b"\x00" + np.ascontiguousarray(arr[i]).tobytes()
                       for i in range(height))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    png = (_PNG_SIG + _chunk(b"IHDR", ihdr)
           + _chunk(b"IDAT", zlib.compress(raw, level=6))
           + _chunk(b"IEND", b""))
    Path(path).write_bytes(png)


def _unfilter(scan: np.ndarray, prev: np.ndarray, filter_type: int,
              bpp: int) -> np.ndarray:
    """对单行字节应用 PNG 反滤波。scan/prev 为 uint8 一维数组。"""
    out = scan.copy()
    if filter_type == 0:
        return out
    if filter_type == 1:  # Sub
        for i in range(bpp, out.shape[0]):
            out[i] = (out[i] + out[i - bpp]) & 0xFF
    elif filter_type == 2:  # Up
        out = (out + prev) & 0xFF
    elif filter_type == 3:  # Average
        for i in range(out.shape[0]):
            left = out[i - bpp] if i >= bpp else 0
            out[i] = (out[i] + ((int(left) + int(prev[i])) // 2)) & 0xFF
    elif filter_type == 4:  # Paeth
        for i in range(out.shape[0]):
            left = out[i - bpp] if i >= bpp else 0
            up = int(prev[i])
            up_left = int(prev[i - bpp]) if i >= bpp else 0
            p = int(left) + up - up_left
            pa = abs(p - int(left))
            pb = abs(p - up)
            pc = abs(p - up_left)
            if pa <= pb and pa <= pc:
                predictor = left
            elif pb <= pc:
                predictor = up
            else:
                predictor = up_left
            out[i] = (out[i] + predictor) & 0xFF
    return out


def read_png(path: str | Path) -> np.ndarray:
    """读取 8-bit PNG，返回 uint8 数组（灰度 H,W；RGB H,W,3；RGBA H,W,4）。"""
    data = Path(path).read_bytes()
    if data[:8] != _PNG_SIG:
        raise ValueError(f"不是合法 PNG: {path}")
    pos = 8
    width = height = bit_depth = color_type = None
    idat = bytearray()
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        chunk_data = data[pos + 8:pos + 8 + length]
        if tag == b"IHDR":
            width, height, bit_depth, color_type, _, _, _ = struct.unpack(
                ">IIBBBBB", chunk_data)
        elif tag == b"IDAT":
            idat.extend(chunk_data)
        elif tag == b"IEND":
            break
        pos += 12 + length
    if bit_depth != 8:
        raise ValueError(f"仅支持 8-bit PNG，得到 bit_depth={bit_depth}")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ValueError(f"不支持的 PNG color_type={color_type}")
    bpp = channels
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    rows = np.frombuffer(raw, dtype=np.uint8).reshape(height, stride + 1)
    image = np.zeros((height, stride), dtype=np.uint8)
    prev = np.zeros(stride, dtype=np.uint8)
    for r in range(height):
        ftype = int(rows[r, 0])
        line = _unfilter(rows[r, 1:], prev, ftype, bpp)
        image[r] = line
        prev = line
    if channels == 1:
        return image.reshape(height, width)
    return image.reshape(height, width, channels)


def read_png_float_rgb(path: str | Path) -> np.ndarray:
    """读取 RGB(A) PNG 并返回 float64 H,W,3、取值 [0,1]（RGBA 丢弃 alpha）。"""
    img = read_png(path)
    if img.ndim == 2:
        img = np.repeat(img[:, :, None], 3, axis=2)
    elif img.shape[2] == 4:
        img = img[:, :, :3]
    return img.astype(np.float64) / 255.0


def encode_normal_map_png(nmap: np.ndarray, path: str | Path) -> None:
    """把切线空间法线 float 数组（H,W,3，分量约 [-1,1]）编码为 RGB PNG。"""
    n = np.asarray(nmap, dtype=np.float64)
    n = n / (np.linalg.norm(n, axis=-1, keepdims=True) + 1e-12)
    rgb = np.clip((n * 0.5 + 0.5) * 255.0, 0, 255).astype(np.uint8)
    write_png(path, rgb)


def decode_normal_map_png(path: str | Path) -> np.ndarray:
    """读回法线贴图并还原为切线空间单位法线 float 数组（H,W,3）。"""
    rgb = read_png_float_rgb(path)
    n = rgb * 2.0 - 1.0
    return n / (np.linalg.norm(n, axis=-1, keepdims=True) + 1e-12)
