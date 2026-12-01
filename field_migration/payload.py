"""Deterministic virtual payload generation and checksum verification."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Iterator


BLOCK_SIZE = 64 * 1024


def _virtual_block(chunk_id: str, offset: int, length: int) -> bytes:
    seed = f"{chunk_id}:{offset}:{length}".encode("utf-8")
    material = hashlib.sha256(seed).digest()
    repetitions = (length + len(material) - 1) // len(material)
    return (material * repetitions)[:length]


def iter_virtual_payload(chunk: dict) -> Iterator[bytes]:
    remaining = int(chunk["size_bytes"])
    offset = 0
    while remaining:
        size = min(BLOCK_SIZE, remaining)
        yield _virtual_block(str(chunk["id"]), offset, size)
        offset += size
        remaining -= size


def iter_payload(chunk: dict, start: int = 0) -> Iterator[bytes]:
    """Yield chunk bytes from an optional real payload or virtual storage."""

    size = int(chunk["size_bytes"])
    payload_path = chunk.get("payload_path")
    if payload_path and os.path.isfile(payload_path):
        with open(payload_path, "rb") as handle:
            handle.seek(start)
            remaining = size - start
            while remaining > 0:
                block = handle.read(min(BLOCK_SIZE, remaining))
                if not block:
                    break
                remaining -= len(block)
                yield block
        return

    offset = start
    remaining = size - start
    while remaining > 0:
        length = min(BLOCK_SIZE, remaining)
        yield _virtual_block(str(chunk["id"]), offset, length)
        offset += length
        remaining -= length


def payload_sha256(chunk: dict) -> str:
    hasher = hashlib.sha256()
    for block in iter_payload(chunk):
        hasher.update(block)
    return hasher.hexdigest()


def install_virtual_payload(chunk_id: str, size_bytes: int) -> str:
    """Compute the checksum of a virtual chunk without materializing it."""

    hasher = hashlib.sha256()
    remaining = int(size_bytes)
    offset = 0
    while remaining:
        length = min(BLOCK_SIZE, remaining)
        hasher.update(_virtual_block(chunk_id, offset, length))
        offset += length
        remaining -= length
    return hasher.hexdigest()


def resolve_payload_path(chunk: dict, source_root: str | None) -> str | None:
    if chunk.get("payload_path"):
        candidate = Path(str(chunk["payload_path"]))
        if candidate.is_file():
            return str(candidate)
    if source_root:
        candidate = Path(source_root) / str(chunk["id"])
        if candidate.is_file():
            return str(candidate)
    return None

