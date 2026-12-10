"""Shared byte-format constants and small helpers for tools.

This module defines only the public TVR1 layout.  The oracle keeps its own
independent parser and does not import the C++ implementation.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from typing import Iterable

RECORD_MAGIC = b"TVR1"
TRAILER_MAGIC = b"TVE1"
VERSION = 1
HEADER_SIZE = 64
CORE_SIZE = 16
TRAILER_SIZE = 8

PARAM_LOAD_RATE = 1 << 0
PARAM_VACUUM = 1 << 1
PARAM_TEMPERATURE = 1 << 2
PARAM_HOLD_DURATION = 1 << 3
PARAM_ALL = (
    PARAM_LOAD_RATE
    | PARAM_VACUUM
    | PARAM_TEMPERATURE
    | PARAM_HOLD_DURATION
)

EXT_U32 = 1
EXT_I32 = 2
EXT_TEXT = 3
EXT_U64 = 4


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def u16(value: int) -> bytes:
    return int(value).to_bytes(2, "little", signed=False)


def u32(value: int) -> bytes:
    return int(value).to_bytes(4, "little", signed=False)


def i32(value: int) -> bytes:
    return int(value).to_bytes(4, "little", signed=True)


def u64(value: int) -> bytes:
    return int(value).to_bytes(8, "little", signed=False)


def pack_extensions(fields: Iterable[tuple[int, int, object]]) -> bytes:
    result = bytearray()
    for field_id, field_type, value in fields:
        if field_type == EXT_U32:
            payload = u32(int(value))
        elif field_type == EXT_I32:
            payload = i32(int(value))
        elif field_type == EXT_U64:
            payload = u64(int(value))
        elif field_type == EXT_TEXT:
            payload = str(value).encode("utf-8")
        else:
            raise ValueError(f"unknown extension type {field_type}")
        result.extend(bytes((field_id & 0xFF, field_type & 0xFF)))
        result.extend(u16(0))
        result.extend(u32(len(payload)))
        result.extend(payload)
    return bytes(result)


@dataclass
class RecordOptions:
    record_sequence: int = 0
    length_delta: int = 0
    extension_count_override: int | None = None
    extension_length_override: int | None = None
    overrun_extension: bool = False


def build_record(
    device_id: bytes,
    step_no: int,
    load_rate_milli: int,
    vacuum_milli_pa: int,
    temperature_centi_c: int,
    hold_seconds: int,
    presence_mask: int,
    extension_fields: list[tuple[int, int, object]],
    options: RecordOptions | None = None,
) -> bytes:
    options = options or RecordOptions(record_sequence=step_no)
    extension_bytes = bytearray(pack_extensions(extension_fields))
    extension_count = len(extension_fields)
    extension_length = len(extension_bytes)
    if options.extension_count_override is not None:
        extension_count = options.extension_count_override
    if options.extension_length_override is not None:
        extension_length = options.extension_length_override
        if extension_length == 0:
            extension_bytes.clear()

    actual_length = (
        HEADER_SIZE + len(device_id) + CORE_SIZE + len(extension_bytes) + TRAILER_SIZE
    )
    declared_length = actual_length + options.length_delta
    header = bytearray(HEADER_SIZE)
    header[0:4] = RECORD_MAGIC
    header[4:6] = u16(VERSION)
    header[6:8] = u16(HEADER_SIZE)
    header[8:12] = u32(declared_length)
    header[12:16] = u32(0)
    header[16:18] = u16(len(device_id))
    header[18:20] = u16(extension_count)
    header[20:24] = u32(step_no)
    header[28:32] = u32(extension_length)
    header[32:36] = u32(presence_mask)
    header[36:40] = u32(0)
    header[40:48] = u64(options.record_sequence)

    core = bytearray(CORE_SIZE)
    core[0:4] = i32(load_rate_milli)
    core[4:8] = i32(vacuum_milli_pa)
    core[8:12] = i32(temperature_centi_c)
    core[12:16] = u32(hold_seconds)

    if options.overrun_extension and len(extension_bytes) >= 8:
        extension_bytes[4:8] = u32(len(extension_bytes) + 200)

    payload = device_id + bytes(core) + bytes(extension_bytes)
    header[24:28] = u32(crc32(payload))
    header[48:52] = u32(crc32(bytes(header[0:48])))

    body = bytes(header) + payload
    trailer = TRAILER_MAGIC + u32(crc32(body))
    return body + trailer


PADDING_PERIOD = b"\x00\x00\n\r \t\x7f\xaa"


def padding_bytes(size: int) -> bytes:
    if size <= 0:
        return b""
    repeats = (size + len(PADDING_PERIOD) - 1) // len(PADDING_PERIOD)
    return (PADDING_PERIOD * repeats)[:size]
