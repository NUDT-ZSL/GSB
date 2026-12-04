"""分块差值编码与变长字节压缩（ULEB128）。

每个固定块独立可解码，块内差值序列约定为::

    delta[0] = 块内第一个档案号（相对 0 的绝对基值）
    delta[i] = docs[i] - docs[i - 1]   (i >= 1，严格正)

这样跳跃访问只解压候选块时，不需要先解码前序块即可还原文档号。

“原始字节”核算口径：差值序列的定长 uint32 大端编码（每差值 4 字节），
``raw_bytes = 4 * 差值个数``；压缩帧为 ULEB128 变长字节流。解码后可
重新生成定长原始字节并用 CRC32 逐块对齐校验。
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Sequence

from .errors import BlockDecodeError

CODEC_NAME = "uleb128-delta-v1"
RAW_WIDTH = 4
_UINT32_MAX = (1 << 32) - 1
_UINT64_MAX = (1 << 64) - 1


def crc32_hex(data: bytes) -> str:
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"


def delta_encode_block(docs: Sequence[int]) -> list[int]:
    """块内文档号 -> 块内差值序列（首值为绝对首文档号）。"""
    if not docs:
        return []
    values: list[int] = []
    previous = 0
    for index, doc_id in enumerate(docs):
        doc_id = int(doc_id)
        if doc_id <= 0:
            raise ValueError(f"档案号必须为正整数，收到 {doc_id}")
        delta = doc_id - previous
        if index > 0 and delta <= 0:
            raise ValueError("倒排序列必须严格升序且去重")
        if delta > _UINT32_MAX:
            raise ValueError(f"差值 {delta} 超出 uint32 核算口径")
        values.append(delta)
        previous = doc_id
    return values


def restore_docs(deltas: Sequence[int]) -> list[int]:
    """差值序列 -> 还原文档号序列（累加）。"""
    docs: list[int] = []
    accumulator = 0
    for delta in deltas:
        accumulator += int(delta)
        docs.append(accumulator)
    return docs


def uvarint_encode(value: int) -> bytes:
    """无符号 LEB128 变长整数编码。"""
    value = int(value)
    if value < 0 or value > _UINT64_MAX:
        raise ValueError(f"ULEB128 无法编码 {value}")
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def uvarint_decode(buffer: bytes, position: int = 0) -> tuple[int, int]:
    """从 ``position`` 解码一个 ULEB128，返回 (值, 新位置)。"""
    result = 0
    shift = 0
    start = position
    while True:
        if position >= len(buffer):
            raise BlockDecodeError(
                "ULEB128 帧截断：读取超出压缩块末尾",
                details={"start": start, "position": position},
            )
        byte = buffer[position]
        position += 1
        result |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            if result > _UINT64_MAX:
                raise BlockDecodeError("ULEB128 值超出 uint64")
            return result, position
        shift += 7
        if shift > 63:
            raise BlockDecodeError("ULEB128 编码过长（超过 10 字节）")


def compress_deltas(deltas: Sequence[int]) -> bytes:
    return b"".join(uvarint_encode(delta) for delta in deltas)


def decompress_deltas(frame: bytes) -> list[int]:
    """解压整个压缩帧为差值序列；帧尾有残留或截断即报错。"""
    deltas: list[int] = []
    position = 0
    while position < len(frame):
        delta, position = uvarint_decode(frame, position)
        deltas.append(delta)
    return deltas


def encode_raw_deltas(deltas: Sequence[int]) -> bytes:
    """差值序列的定长 uint32 大端原始字节（字节核算基准）。"""
    if not deltas:
        return b""
    return struct.pack(f">{len(deltas)}I", *[int(d) for d in deltas])


@dataclass(frozen=True)
class BlockPayload:
    """一个块压缩产物与核算字节。"""

    deltas: tuple[int, ...]
    frame: bytes
    raw: bytes
    comp_bytes: int
    raw_bytes: int
    frame_crc32: str
    raw_crc32: str


def build_block_payload(docs: Sequence[int]) -> BlockPayload:
    """文档号块 -> 差值 -> 变长压缩，同时产出原始字节与双 CRC。"""
    deltas = tuple(delta_encode_block(docs))
    frame = compress_deltas(deltas)
    raw = encode_raw_deltas(deltas)
    return BlockPayload(
        deltas=deltas,
        frame=frame,
        raw=raw,
        comp_bytes=len(frame),
        raw_bytes=len(raw),
        frame_crc32=crc32_hex(frame),
        raw_crc32=crc32_hex(raw),
    )


@dataclass(frozen=True)
class DecodedBlock:
    deltas: tuple[int, ...]
    docs: tuple[int, ...]
    raw: bytes
    raw_crc32: str


def decode_block_frame(
    frame: bytes,
    *,
    expected_count: int | None = None,
    expected_raw_crc: str | None = None,
    expected_frame_crc: str | None = None,
) -> DecodedBlock:
    """解压并回归校验一个块帧。

    依次校验：帧 CRC（压缩字节是否被篡改/损坏）、差值个数、定长原始字节
    CRC（解压回归原始字节是否逐块对齐）。
    """
    if expected_frame_crc is not None and crc32_hex(frame) != expected_frame_crc:
        raise BlockDecodeError(
            "压缩帧 CRC32 不符，压缩字节已损坏或被篡改",
            details={"expected": expected_frame_crc, "actual": crc32_hex(frame)},
        )
    deltas = tuple(decompress_deltas(frame))
    if expected_count is not None and len(deltas) != expected_count:
        raise BlockDecodeError(
            "解压差值个数与块文档数不符",
            details={"expected_count": expected_count, "actual_count": len(deltas)},
        )
    docs = tuple(restore_docs(deltas))
    raw = encode_raw_deltas(deltas)
    actual_raw_crc = crc32_hex(raw)
    if expected_raw_crc is not None and actual_raw_crc != expected_raw_crc:
        raise BlockDecodeError(
            "解压回归原始字节 CRC32 不符，差值解码未对齐原始核算字节",
            details={"expected": expected_raw_crc, "actual": actual_raw_crc},
        )
    return DecodedBlock(deltas=deltas, docs=docs, raw=raw, raw_crc32=actual_raw_crc)
