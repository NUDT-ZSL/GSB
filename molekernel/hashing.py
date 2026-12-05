"""定长分块哈希与字节计数。

哈希算法使用标准库 ``hashlib.sha256``，与模型训练框架常用的校验方式一致；
NumPy 负责把文件读入的字节流按固定块切分并完成字节数与逐块求和，
保证“哈希分块与字节计数”由 NumPy 承担且结果确定。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CHUNK_DEFAULT = 64 * 1024


@dataclass(frozen=True)
class ByteAudit:
    """分片字节审计结果。

    ``block_count`` 为 NumPy 分块后的块数（含末块），``byte_sum`` 为
    所有字节的无符号整数和，可用于复盘时的辅助指纹，不参与哈希结论。
    """

    sha256: str
    byte_count: int
    block_count: int
    byte_sum: int


def _numpy_blocks(data: bytes, chunk_size: int) -> np.ndarray:
    """把字节流按固定块切分为二维 ``uint8`` 数组。

    末块不足 ``chunk_size`` 时保留实际长度，绝不补零，避免污染哈希与计数。
    """

    if chunk_size <= 0:
        raise ValueError("chunk_size 必须为正整数")
    stream = np.frombuffer(data, dtype=np.uint8)
    if stream.size == 0:
        return np.empty((0, 0), dtype=np.uint8)
    block_count = int(np.ceil(stream.size / chunk_size))
    trimmed = stream[: block_count * chunk_size]
    return trimmed.reshape(block_count, -1)


def audit_bytes(data: bytes, chunk_size: int = CHUNK_DEFAULT) -> ByteAudit:
    """对内存字节执行分块哈希、字节计数与逐块求和。"""

    blocks = _numpy_blocks(data, chunk_size)
    digest = hashlib.sha256()
    if blocks.size:
        for block in blocks:
            digest.update(block.tobytes())
    byte_count = int(blocks.size)
    block_count = int(blocks.shape[0])
    byte_sum = int(blocks.sum(dtype=np.uint64)) if block_count else 0
    return ByteAudit(
        sha256=digest.hexdigest(),
        byte_count=byte_count,
        block_count=block_count,
        byte_sum=byte_sum,
    )


def audit_file(path: str | Path, chunk_size: int = CHUNK_DEFAULT) -> ByteAudit:
    """对本地分片文件执行与 :func:`audit_bytes` 相同的审计。

    文件不存在时抛出 :class:`FileNotFoundError`，由上层映射为 E_REF。
    """

    return audit_bytes(Path(path).read_bytes(), chunk_size=chunk_size)


def sha256_hex(data: bytes) -> str:
    """便捷接口：仅返回 SHA256 十六进制摘要。"""

    return audit_bytes(data).sha256
