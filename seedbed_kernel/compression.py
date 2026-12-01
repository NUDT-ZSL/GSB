"""Standard-library codecs and codec name normalization."""

from __future__ import annotations

import bz2
from dataclasses import dataclass
import lzma
import zlib


@dataclass(frozen=True, slots=True)
class Codec:
    name: str
    family: str
    level: int | None


_ALIASES = {
    "none": "store",
    "raw": "store",
    "uncompressed": "store",
    "zlib": "zlib-6",
    "bz2": "bz2-9",
    "lzma": "lzma-6",
    "xz": "lzma-6",
}


def resolve_codec(name: str) -> Codec:
    normalized = _ALIASES.get(name.strip().lower(), name.strip().lower())
    if normalized == "store":
        return Codec("store", "store", None)
    if "-" not in normalized:
        raise ValueError(f"unknown compression algorithm: {name!r}")
    family, level_text = normalized.rsplit("-", 1)
    try:
        level = int(level_text)
    except ValueError as exc:
        raise ValueError(f"invalid compression level in {name!r}") from exc
    if family == "zlib" and 0 <= level <= 9:
        return Codec(f"zlib-{level}", "zlib", level)
    if family == "bz2" and 1 <= level <= 9:
        return Codec(f"bz2-{level}", "bz2", level)
    if family == "lzma" and 0 <= level <= 9:
        return Codec(f"lzma-{level}", "lzma", level)
    raise ValueError(f"unsupported compression algorithm: {name!r}")


def compress_bytes(data: bytes, algorithm: str) -> bytes:
    codec = resolve_codec(algorithm)
    if codec.family == "store":
        return data
    if codec.family == "zlib":
        return zlib.compress(data, level=codec.level)
    if codec.family == "bz2":
        return bz2.compress(data, compresslevel=codec.level)
    if codec.family == "lzma":
        return lzma.compress(data, format=lzma.FORMAT_XZ, preset=codec.level)
    raise AssertionError(f"unhandled codec family: {codec.family}")


def decompress_bytes(data: bytes, algorithm: str) -> bytes:
    codec = resolve_codec(algorithm)
    if codec.family == "store":
        return data
    if codec.family == "zlib":
        return zlib.decompress(data)
    if codec.family == "bz2":
        return bz2.decompress(data)
    if codec.family == "lzma":
        return lzma.decompress(data)
    raise AssertionError(f"unhandled codec family: {codec.family}")


def verify_roundtrip(data: bytes, algorithm: str) -> bytes:
    compressed = compress_bytes(data, algorithm)
    restored = decompress_bytes(compressed, algorithm)
    if restored != data:
        raise RuntimeError(f"lossless round-trip failed for {algorithm}")
    return compressed
