"""JPEG / PNG / WebP 编码解码与真实体积统计。

所有体积均来自实际写入磁盘的编码文件；解码结果通过重新打开
该文件回读，确保报告与编码器实际产物一致。
"""

from __future__ import annotations

import io
import os
from dataclasses import dataclass

import numpy as np
from PIL import Image

from .errors import ERR_CODEC, ERR_PARAM_RANGE, require

BLOCK = 8  # JPEG 4:4:4 最小编码单元


@dataclass
class CodecResult:
    combo_id: str
    fmt: str
    params: dict
    path: str
    byte_size: int
    decoded: np.ndarray
    pixel_errors: np.ndarray   # 与底图同尺寸的逐像素有符号误差
    mse: float
    max_abs_error: int


def validate_encoding_spec(spec: dict) -> None:
    fmt = spec.get("format")
    require(fmt in {"jpeg", "png", "webp"}, ERR_PARAM_RANGE,
            f"不支持的编码格式 {fmt!r}")
    if fmt == "jpeg":
        quality = int(spec.get("quality", -1))
        require(1 <= quality <= 95, ERR_PARAM_RANGE,
                f"JPEG quality 须在 [1,95]，收到 {quality}")
    if fmt == "webp":
        quality = int(spec.get("quality", -1))
        require(1 <= quality <= 100, ERR_PARAM_RANGE,
                f"WebP quality 须在 [1,100]，收到 {quality}")
    if fmt == "png":
        compress_level = int(spec.get("compress_level", 6))
        require(0 <= compress_level <= 9, ERR_PARAM_RANGE,
                f"PNG compress_level 须在 [0,9]，收到 {compress_level}")


def combo_label(spec: dict) -> str:
    fmt = spec["format"]
    if fmt == "jpeg":
        return f"jpeg_q{int(spec['quality']):02d}"
    if fmt == "webp":
        return f"webp_q{int(spec['quality']):02d}"
    return f"png_l{int(spec.get('compress_level', 6))}"


def _pil_kwargs(spec: dict) -> dict:
    fmt = spec["format"]
    if fmt == "jpeg":
        return {"quality": int(spec["quality"]), "subsampling": 0,
                "optimize": False}
    if fmt == "webp":
        return {"quality": int(spec["quality"]), "method": 6,
                "lossless": False}
    return {"compress_level": int(spec.get("compress_level", 6)),
            "optimize": False}


def encode_to_bytes(image: np.ndarray, spec: dict) -> bytes:
    validate_encoding_spec(spec)
    pil = Image.fromarray(image, mode="RGB")
    buffer = io.BytesIO()
    try:
        pil.save(buffer, format=spec["format"].upper().replace("JPEG", "JPEG"),
                 **_pil_kwargs(spec))
    except (OSError, ValueError) as exc:
        raise ArchiveCodecError(f"编码失败 {spec}: {exc}") from exc
    return buffer.getvalue()


class ArchiveCodecError(Exception):
    pass


def decode_bytes(blob: bytes, fmt: str) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(blob)).convert("RGB"), dtype=np.uint8)


def encode_decode(image: np.ndarray, spec: dict, out_dir: str) -> CodecResult:
    """真实写盘后重新打开回读，并计算逐像素误差与 MSE。"""
    blob = encode_to_bytes(image, spec)
    label = combo_label(spec)
    ext = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}[spec["format"]]
    path = os.path.join(out_dir, f"archive_{label}{ext}")
    with open(path, "wb") as handle:
        handle.write(blob)
    on_disk = os.path.getsize(path)
    require(on_disk == len(blob), ERR_CODEC,
            f"{label} 磁盘字节数与编码缓冲不一致")

    with open(path, "rb") as handle:
        decoded = decode_bytes(handle.read(), spec["format"])
    require(decoded.shape == image.shape, ERR_CODEC,
            f"{label} 解码尺寸 {decoded.shape} 与底图 {image.shape} 不符")
    errors = decoded.astype(np.int16) - image.astype(np.int16)
    return CodecResult(
        combo_id=label,
        fmt=spec["format"],
        params={k: v for k, v in spec.items() if k != "format"},
        path=path,
        byte_size=on_disk,
        decoded=decoded,
        pixel_errors=errors,
        mse=float(np.mean(errors.astype(np.float64) ** 2)),
        max_abs_error=int(np.max(np.abs(errors))),
    )
