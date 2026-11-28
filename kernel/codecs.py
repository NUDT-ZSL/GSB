"""列块物理编码：raw / bitpack / dict / rle。

所有编码都返回统一的分帧字节：
  [1 字节 codec_code][1 字节 has_nulls]
  [若 has_nulls: 4 字节 null 位图长度 + 位图]
  [4 字节 payload 长度 + payload]
空值通过位图描述，非空值按列顺序紧凑排列。
"""

from __future__ import annotations

import struct
from typing import Optional

CODEC_RAW = 0
CODEC_BITPACK = 1
CODEC_DICT = 2
CODEC_RLE = 3
CODEC_NAMES = {
    CODEC_RAW: "raw",
    CODEC_BITPACK: "bitpack",
    CODEC_DICT: "dict",
    CODEC_RLE: "rle",
}
NAME_TO_CODE = {value: key for key, value in CODEC_NAMES.items()}


class BitWriter:
    """LSB-first 位写入器。"""

    def __init__(self) -> None:
        self.bytes_out = bytearray()
        self.current = 0
        self.filled = 0

    def write(self, value: int, width: int) -> None:
        if width == 0:
            return
        self.current |= (value & ((1 << width) - 1)) << self.filled
        self.filled += width
        while self.filled >= 8:
            self.bytes_out.append(self.current & 0xFF)
            self.current >>= 8
            self.filled -= 8

    def finish(self) -> bytes:
        if self.filled:
            self.bytes_out.append(self.current & 0xFF)
        return bytes(self.bytes_out)


class BitReader:
    """LSB-first 位读取器。"""

    def __init__(self, blob: bytes) -> None:
        self.blob = blob
        self.byte_idx = 0
        self.current = 0
        self.available = 0

    def read(self, width: int) -> int:
        if width == 0:
            return 0
        result = 0
        produced = 0
        while produced < width:
            if self.available == 0:
                self.current = self.blob[self.byte_idx]
                self.byte_idx += 1
                self.available = 8
            take = min(self.available, width - produced)
            result |= (self.current & ((1 << take) - 1)) << produced
            self.current >>= take
            self.available -= take
            produced += take
        return result


def _sign_extend(value: int, width: int) -> int:
    """把无符号位模式还原为有符号整数（位宽打包支持负值）。"""
    if width and value >= 1 << (width - 1):
        return value - (1 << width)
    return value


def _encode_null_mask(nulls: list[bool]) -> bytes:
    writer = BitWriter()
    for flag in nulls:
        writer.write(1 if flag else 0, 1)
    return writer.finish()


def _decode_null_mask(blob: bytes, row_count: int) -> list[bool]:
    reader = BitReader(blob)
    return [bool(reader.read(1)) for _ in range(row_count)]


def _frame(codec: int, nulls: list[bool], payload: bytes) -> bytes:
    has_nulls = any(nulls)
    head = struct.pack(">BB", codec, 1 if has_nulls else 0)
    if has_nulls:
        mask = _encode_null_mask(nulls)
        head += struct.pack(">I", len(mask)) + mask
    return head + struct.pack(">I", len(payload)) + payload


def _split(values: list[Optional[int]], nulls: list[bool]) -> tuple[list[bool], list[int]]:
    present = [value for value in values if value is not None]
    return nulls, present


def encode_raw(values: list[Optional[int]], nulls: list[bool]) -> bytes:
    _, present = _split(values, nulls)
    payload = b"".join(int(v).to_bytes(8, "big", signed=True) for v in present)
    return _frame(CODEC_RAW, nulls, payload)


def _required_width(min_value: int, max_value: int) -> int:
    """容纳 [min, max] 全部有符号整数所需的最小位宽（含符号位）。"""
    if min_value >= 0:
        bits = max(max_value.bit_length(), 1) + 1
    elif max_value < 0:
        bits = max((-min_value).bit_length(), (-max_value).bit_length()) + 1
    else:
        bits = max(max_value.bit_length(), (-min_value).bit_length()) + 1
    return min(64, max(1, bits))


def encode_bitpack(values: list[Optional[int]], nulls: list[bool], width: int | None = None) -> bytes:
    _, present = _split(values, nulls)
    if not present:
        width = 0
    elif width is None:
        width = _required_width(min(present), max(present))
    if width >= 64:
        return encode_raw(values, nulls)
    writer = BitWriter()
    for value in present:
        writer.write(value, width)
    payload = struct.pack(">B", width) + writer.finish()
    return _frame(CODEC_BITPACK, nulls, payload)


def encode_dict(values: list[Optional[int]], nulls: list[bool]) -> bytes:
    _, present = _split(values, nulls)
    dictionary = sorted(set(present))
    index_of = {value: idx for idx, value in enumerate(dictionary)}
    idx_width = _required_width(0, max(len(dictionary) - 1, 0)) if dictionary else 0
    writer = BitWriter()
    for value in present:
        writer.write(index_of[value], idx_width)
    table = b"".join(int(v).to_bytes(8, "big", signed=True) for v in dictionary)
    payload = struct.pack(">IIB", len(dictionary), idx_width, 0) + table + writer.finish()
    return _frame(CODEC_DICT, nulls, payload)


def _rle_runs(present: list[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for value in present:
        if runs and runs[-1][0] == value:
            runs[-1] = (value, runs[-1][1] + 1)
        else:
            runs.append((value, 1))
    return runs


def encode_rle(values: list[Optional[int]], nulls: list[bool]) -> bytes:
    _, present = _split(values, nulls)
    runs = _rle_runs(present)
    parts = [struct.pack(">I", len(runs))]
    for value, length in runs:
        parts.append(int(value).to_bytes(8, "big", signed=True))
        parts.append(struct.pack(">I", length))
    return _frame(CODEC_RLE, nulls, b"".join(parts))


def encode(codec_name: str, values: list[Optional[int]], nulls: list[bool]) -> bytes:
    codec = NAME_TO_CODE[codec_name]
    if codec == CODEC_RAW:
        return encode_raw(values, nulls)
    if codec == CODEC_BITPACK:
        return encode_bitpack(values, nulls)
    if codec == CODEC_DICT:
        return encode_dict(values, nulls)
    return encode_rle(values, nulls)


def decode(blob: bytes, row_count: int) -> list[Optional[int]]:
    offset = 0
    codec, has_nulls = struct.unpack_from(">BB", blob, offset)
    offset += 2
    nulls: list[bool] = [False] * row_count
    if has_nulls:
        (mask_len,) = struct.unpack_from(">I", blob, offset)
        offset += 4
        nulls = _decode_null_mask(blob[offset:offset + mask_len], row_count)
        offset += mask_len
    (payload_len,) = struct.unpack_from(">I", blob, offset)
    offset += 4
    payload = blob[offset:offset + payload_len]

    present: list[int]
    if codec == CODEC_RAW:
        present = [
            struct.unpack_from(">q", payload, idx * 8)[0]
            for idx in range(payload_len // 8)
        ]
    elif codec == CODEC_BITPACK:
        width = payload[0]
        reader = BitReader(payload[1:])
        present = [
            _sign_extend(reader.read(width), width)
            for _ in range(row_count - sum(nulls))
        ]
    elif codec == CODEC_DICT:
        dict_size, idx_width, _flags = struct.unpack_from(">IIB", payload, 0)
        table_start = 9
        table = [
            struct.unpack_from(">q", payload, table_start + idx * 8)[0]
            for idx in range(dict_size)
        ]
        reader = BitReader(payload[table_start + dict_size * 8:])
        present = [table[reader.read(idx_width)] for _ in range(row_count - sum(nulls))]
    else:
        (run_count,) = struct.unpack_from(">I", payload, 0)
        cursor = 4
        present = []
        for _ in range(run_count):
            value = struct.unpack_from(">q", payload, cursor)[0]
            (length,) = struct.unpack_from(">I", payload, cursor + 8)
            cursor += 12
            present.extend([value] * length)

    values: list[Optional[int]] = []
    present_idx = 0
    for flag in nulls:
        if flag:
            values.append(None)
        else:
            values.append(present[present_idx])
            present_idx += 1
    return values
