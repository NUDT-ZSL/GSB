"""Deterministic, standard-library-only content codecs.

Python's standard library has no Brotli codec.  The simulation therefore uses a
clearly marked, reversible bz2-backed stand-in for the ``br`` content-coding
label.  No external package, command, or shared library is required.
"""

from __future__ import annotations

import bz2
import zlib
from typing import Any

from .constants import BR_SIMULATION_BACKEND, BR_SIMULATION_MAGIC


class CodecError(ValueError):
    """Raised when a deterministic codec operation cannot be completed."""


def codec_backend(encoding: str) -> str:
    if encoding == "gzip":
        return "zlib_gzip"
    if encoding == "deflate":
        return "zlib_deflate"
    if encoding == "br":
        return f"{BR_SIMULATION_BACKEND}_brotli_standin"
    if encoding == "identity":
        return "identity"
    raise CodecError(f"unsupported encoding: {encoding}")


def _normalize_level(encoding: str, level: Any) -> int:
    if isinstance(level, bool) or not isinstance(level, int):
        raise CodecError(f"compression level must be an integer for {encoding}")
    if encoding in {"gzip", "deflate"}:
        if not 0 <= level <= 9:
            raise CodecError(f"compression level out of range for {encoding}: {level}")
        return level
    if encoding == "br":
        if not 1 <= level <= 9:
            raise CodecError(f"compression level out of range for br stand-in: {level}")
        return level
    raise CodecError(f"{encoding} does not accept a compression level")


def compress_payload(encoding: str, payload: bytes, level: int) -> bytes:
    """Compress bytes with a deterministic codec for the requested label."""

    normalized = _normalize_level(encoding, level)
    if encoding == "gzip":
        compressor = zlib.compressobj(
            normalized, zlib.DEFLATED, 16 + zlib.MAX_WBITS
        )
        return compressor.compress(payload) + compressor.flush()
    if encoding == "deflate":
        compressor = zlib.compressobj(
            normalized, zlib.DEFLATED, zlib.MAX_WBITS
        )
        return compressor.compress(payload) + compressor.flush()
    if encoding == "br":
        return BR_SIMULATION_MAGIC + bz2.compress(payload, compresslevel=normalized)
    raise CodecError(f"cannot compress with encoding: {encoding}")


def decompress_payload(encoding: str, encoded: bytes) -> bytes:
    """Decode bytes using the declared client capability."""

    if encoding == "gzip":
        return zlib.decompress(encoded, wbits=16 + zlib.MAX_WBITS)
    if encoding == "deflate":
        return zlib.decompress(encoded)
    if encoding == "br":
        if not encoded.startswith(BR_SIMULATION_MAGIC):
            raise CodecError("invalid br simulation stream preamble")
        return bz2.decompress(encoded[len(BR_SIMULATION_MAGIC) :])
    if encoding == "identity":
        return encoded
    raise CodecError(f"unsupported encoding: {encoding}")


def codec_capabilities() -> dict[str, dict[str, str]]:
    return {
        "gzip": {"backend": "zlib", "wire_format": "RFC 1952 gzip"},
        "deflate": {"backend": "zlib", "wire_format": "RFC 1950 zlib"},
        "br": {
            "backend": "bz2",
            "wire_format": "offline reversible BR01+bz2 stand-in (no libbrotli)",
        },
        "identity": {"backend": "none", "wire_format": "plain bytes"},
    }
