"""Deterministic binary block codec and selective fragment decoding.

A block consists of a fixed header, UTF-8 identity strings, a sorted index,
and concatenated canonical-JSON value frames.  Range reads use the index to
seek only the frames whose keys are needed; bytes for unrelated fragments are
never decoded.
"""

from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

from .errors import InputBundleError

MAGIC = b"SPKBLK01"
FORMAT_VERSION = 1

HEADER_STRUCT = struct.Struct("<8sHHHHIIQIQQ")
INDEX_ENTRY_STRUCT = struct.Struct("<qQIH")
HEADER_SIZE = HEADER_STRUCT.size
INDEX_ENTRY_SIZE = INDEX_ENTRY_STRUCT.size


@dataclass(frozen=True)
class IndexEntry:
    wavelength_key: int
    frame_offset: int
    frame_length: int
    flags: int


@dataclass(frozen=True)
class BlockIndex:
    block_id: str
    sample_id: str
    revision: str
    version: int
    entries: tuple[IndexEntry, ...]
    index_offset: int
    payload_offset: int
    payload_length: int


@dataclass(frozen=True)
class Fragment:
    wavelength_key: int
    value: dict[str, Any]
    frame_bytes: int


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_file(path: Path | str, chunk_size: int = 1 << 16) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def build_block_bytes(
    *,
    block_id: str,
    sample_id: str,
    revision: str,
    version: int,
    items: Iterable[tuple[int, dict[str, Any]]],
) -> bytes:
    ordered = sorted((int(key), value) for key, value in items)
    block_id_bytes = block_id.encode("utf-8")
    sample_id_bytes = sample_id.encode("utf-8")
    revision_bytes = revision.encode("utf-8")

    index_offset = HEADER_SIZE + len(block_id_bytes) + len(sample_id_bytes) + len(revision_bytes)
    index_length = len(ordered) * INDEX_ENTRY_SIZE
    payload_offset = index_offset + index_length

    index_parts = bytearray()
    payload_parts = bytearray()
    cursor = payload_offset
    for wavelength_key, value in ordered:
        frame = canonical_json(value)
        index_parts.extend(
            INDEX_ENTRY_STRUCT.pack(wavelength_key, cursor, len(frame), 0)
        )
        payload_parts.extend(frame)
        cursor += len(frame)

    header = HEADER_STRUCT.pack(
        MAGIC,
        FORMAT_VERSION,
        len(block_id_bytes),
        len(sample_id_bytes),
        len(revision_bytes),
        int(version),
        len(ordered),
        index_offset,
        index_length,
        payload_offset,
        len(payload_parts),
    )
    return (
        header
        + block_id_bytes
        + sample_id_bytes
        + revision_bytes
        + bytes(index_parts)
        + bytes(payload_parts)
    )


def write_block(path: Path | str, block_bytes: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(block_bytes)


def read_block_index(path: Path | str) -> BlockIndex:
    target = Path(path)
    try:
        with target.open("rb") as handle:
            header = handle.read(HEADER_SIZE)
            if len(header) != HEADER_SIZE:
                raise InputBundleError(
                    f"块文件头部不完整: {target}", code="E_BLOCK_HEADER_TRUNCATED"
                )
            (
                magic,
                format_version,
                block_id_len,
                sample_id_len,
                revision_len,
                version,
                key_count,
                index_offset,
                index_length,
                payload_offset,
                payload_length,
            ) = HEADER_STRUCT.unpack(header)
            if magic != MAGIC:
                raise InputBundleError(f"块魔数无效: {target}", code="E_BLOCK_MAGIC")
            if format_version != FORMAT_VERSION:
                raise InputBundleError(
                    f"不支持的块格式版本: {format_version}", code="E_BLOCK_VERSION"
                )

            identity = handle.read(block_id_len + sample_id_len + revision_len)
            if len(identity) != block_id_len + sample_id_len + revision_len:
                raise InputBundleError(f"块身份字符串不完整: {target}", code="E_BLOCK_IDENTITY")
            offset = 0
            block_id = identity[offset : offset + block_id_len].decode("utf-8")
            offset += block_id_len
            sample_id = identity[offset : offset + sample_id_len].decode("utf-8")
            offset += sample_id_len
            revision = identity[offset : offset + revision_len].decode("utf-8")

            if index_length != key_count * INDEX_ENTRY_SIZE:
                raise InputBundleError(f"块索引长度与条目数不一致: {target}", code="E_BLOCK_INDEX")
            handle.seek(index_offset)
            index_raw = handle.read(index_length)
            if len(index_raw) != index_length:
                raise InputBundleError(f"块索引不完整: {target}", code="E_BLOCK_INDEX_TRUNCATED")
    except OSError as exc:
        raise InputBundleError(f"无法读取块文件 {target}: {exc}", code="E_BLOCK_READ") from exc

    entries: list[IndexEntry] = []
    for position in range(0, index_length, INDEX_ENTRY_SIZE):
        key, frame_offset, frame_length, flags = INDEX_ENTRY_STRUCT.unpack_from(
            index_raw, position
        )
        entries.append(IndexEntry(key, frame_offset, frame_length, flags))
    keys = [entry.wavelength_key for entry in entries]
    if keys != sorted(keys):
        raise InputBundleError(f"块索引按键未排序: {target}", code="E_BLOCK_INDEX_ORDER")

    return BlockIndex(
        block_id=block_id,
        sample_id=sample_id,
        revision=revision,
        version=version,
        entries=tuple(entries),
        index_offset=index_offset,
        payload_offset=payload_offset,
        payload_length=payload_length,
    )


def select_index_entries(
    index: BlockIndex,
    *,
    start_key: int | None = None,
    end_key: int | None = None,
    keys: Iterable[int] | None = None,
) -> list[IndexEntry]:
    entries = list(index.entries)
    if keys is not None:
        wanted = {int(key) for key in keys}
        selected = [entry for entry in entries if entry.wavelength_key in wanted]
    else:
        selected = entries
    if start_key is not None:
        selected = [entry for entry in selected if entry.wavelength_key >= int(start_key)]
    if end_key is not None:
        selected = [entry for entry in selected if entry.wavelength_key <= int(end_key)]
    return selected


def read_fragments(
    path: Path | str,
    *,
    start_key: int | None = None,
    end_key: int | None = None,
    keys: Iterable[int] | None = None,
) -> list[Fragment]:
    """Decode only index-selected frames inside the requested closed key range."""

    index = read_block_index(path)
    entries = select_index_entries(
        index, start_key=start_key, end_key=end_key, keys=keys
    )
    fragments: list[Fragment] = []
    target = Path(path)
    with target.open("rb") as handle:
        for entry in entries:
            handle.seek(entry.frame_offset)
            frame = handle.read(entry.frame_length)
            if len(frame) != entry.frame_length:
                raise InputBundleError(
                    f"片段帧不完整: block={index.block_id} key={entry.wavelength_key}",
                    code="E_FRAME_TRUNCATED",
                )
            try:
                value = json.loads(frame.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise InputBundleError(
                    f"片段 JSON 解码失败: block={index.block_id} key={entry.wavelength_key}",
                    code="E_FRAME_DECODE",
                ) from exc
            if not isinstance(value, dict):
                raise InputBundleError(
                    f"片段值必须是 JSON 对象: block={index.block_id} key={entry.wavelength_key}",
                    code="E_FRAME_VALUE_TYPE",
                )
            fragments.append(
                Fragment(
                    wavelength_key=entry.wavelength_key,
                    value=value,
                    frame_bytes=entry.frame_length,
                )
            )
    return fragments


def read_all_fragments(path: Path | str) -> list[Fragment]:
    return read_fragments(path)


def iter_fragments(
    path: Path | str, *, start_key: int, end_key: int
) -> Iterator[Fragment]:
    yield from read_fragments(path, start_key=start_key, end_key=end_key)
