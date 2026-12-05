from __future__ import annotations

import hashlib
import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any


MAGIC = b"SVBLK001"
HEADER_STRUCT = struct.Struct("!8sIIQBI32s11s")
HEADER_SIZE = HEADER_STRUCT.size
RECORD_SIZE = 128
RECORD_HEADER_STRUCT = struct.Struct("!16sQII")
RECORD_HEADER_SIZE = RECORD_HEADER_STRUCT.size
RECORD_KEY_SIZE = 16


class ConfigError(ValueError):
    """Raised when a stripe layout is internally inconsistent."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def pretty_json_bytes(value: Any) -> bytes:
    return (
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
        + "\n"
    ).encode("utf-8")


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Write bytes with a same-directory replace so readers never see partial JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp.{hashlib.sha256(data).hexdigest()[:12]}")
    temporary.write_bytes(data)
    temporary.replace(path)


@dataclass(frozen=True)
class VolumeConfig:
    stripe_count: int
    data_blocks: int
    parity_position: int
    body_length: int
    record_size: int = RECORD_SIZE

    @property
    def parity_count(self) -> int:
        return 1

    @property
    def stripe_width(self) -> int:
        return self.data_blocks + self.parity_count

    @property
    def block_stride(self) -> int:
        return HEADER_SIZE + self.body_length

    @property
    def volume_size(self) -> int:
        return self.stripe_count * self.stripe_width * self.block_stride

    @property
    def data_positions(self) -> tuple[int, ...]:
        return tuple(position for position in range(self.stripe_width) if position != self.parity_position)

    def physical_offset(self, stripe_no: int, position: int) -> int:
        if not 0 <= stripe_no < self.stripe_count:
            raise ConfigError(f"stripe number out of range: {stripe_no}")
        if not 0 <= position < self.stripe_width:
            raise ConfigError(f"block position out of range: {position}")
        return ((stripe_no * self.stripe_width) + position) * self.block_stride

    def to_dict(self) -> dict[str, Any]:
        return {
            "stripe_count": self.stripe_count,
            "data_blocks": self.data_blocks,
            "parity_position": self.parity_position,
            "body_length": self.body_length,
            "record_size": self.record_size,
            "block_header_size": HEADER_SIZE,
            "block_stride": self.block_stride,
            "stripe_width": self.stripe_width,
            "volume_size": self.volume_size,
        }

    def validate(self) -> None:
        if self.stripe_count <= 0:
            raise ConfigError("stripe_count must be positive")
        if self.data_blocks <= 0:
            raise ConfigError("data_blocks must be positive")
        if self.body_length <= 0:
            raise ConfigError("body_length must be positive")
        if not 0 <= self.parity_position < self.stripe_width:
            raise ConfigError(
                f"parity_position {self.parity_position} is outside stripe width {self.stripe_width}"
            )
        if self.record_size <= RECORD_HEADER_SIZE:
            raise ConfigError("record_size must be larger than the record header")


def load_config(path: Path) -> VolumeConfig:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config root must be an object")
    try:
        config = VolumeConfig(
            stripe_count=int(raw["stripe_count"]),
            data_blocks=int(raw["data_blocks"]),
            parity_position=int(raw["parity_position"]),
            body_length=int(raw["body_length"]),
            record_size=int(raw.get("record_size", RECORD_SIZE)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"invalid config fields: {exc}") from exc
    config.validate()
    return config


@dataclass(frozen=True)
class BlockHeader:
    stripe_no: int
    block_no: int
    write_seq: int
    completed: bool
    body_length: int
    digest: str
    magic: bytes = MAGIC
    reserved: bytes = b"\x00" * 11

    @classmethod
    def unpack(cls, raw: bytes) -> "BlockHeader":
        if len(raw) < HEADER_SIZE:
            raise ValueError("short block header")
        (
            magic,
            stripe_no,
            block_no,
            write_seq,
            completed,
            body_length,
            digest,
            reserved,
        ) = HEADER_STRUCT.unpack(raw[:HEADER_SIZE])
        return cls(
            magic=magic,
            stripe_no=stripe_no,
            block_no=block_no,
            write_seq=write_seq,
            completed=bool(completed),
            body_length=body_length,
            digest=digest.hex(),
            reserved=reserved,
        )

    def pack(self) -> bytes:
        return HEADER_STRUCT.pack(
            self.magic,
            self.stripe_no,
            self.block_no,
            self.write_seq,
            1 if self.completed else 0,
            self.body_length,
            bytes.fromhex(self.digest),
            self.reserved,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "magic": self.magic.decode("ascii", errors="replace"),
            "stripe_no": self.stripe_no,
            "block_no": self.block_no,
            "write_seq": self.write_seq,
            "completed": self.completed,
            "body_length": self.body_length,
            "digest": self.digest,
        }


def make_header(
    stripe_no: int,
    block_no: int,
    write_seq: int,
    completed: bool,
    body: bytes,
) -> BlockHeader:
    return BlockHeader(
        stripe_no=stripe_no,
        block_no=block_no,
        write_seq=write_seq,
        completed=completed,
        body_length=len(body),
        digest=sha256_bytes(body),
    )


def xor_bytes(chunks: list[bytes], length: int) -> bytes:
    result = bytearray(length)
    for chunk in chunks:
        if len(chunk) != length:
            raise ValueError("all XOR operands must have the configured body length")
        for index, value in enumerate(chunk):
            result[index] ^= value
    return bytes(result)


class DeterministicStream:
    """Version-independent deterministic byte stream derived from a seed and label."""

    def __init__(self, seed: int, label: str) -> None:
        self.seed = int(seed)
        self.label = label
        self.counter = 0
        self.buffer = bytearray()

    def read(self, size: int) -> bytes:
        if size < 0:
            raise ValueError("size cannot be negative")
        while len(self.buffer) < size:
            material = f"{self.seed}\x00{self.label}\x00{self.counter}".encode("utf-8")
            self.buffer.extend(hashlib.sha256(material).digest())
            self.counter += 1
        result = bytes(self.buffer[:size])
        del self.buffer[:size]
        return result


def record_key(stripe_no: int, block_no: int, record_index: int) -> bytes:
    key = f"S{stripe_no:04d}B{block_no:04d}R{record_index:04d} ".encode("ascii")
    if len(key) != RECORD_KEY_SIZE:
        raise ValueError("record key does not fit the fixed record header")
    return key


def make_record(
    stripe_no: int,
    block_no: int,
    record_index: int,
    write_seq: int,
    record_size: int,
    seed: int,
) -> bytes:
    payload_length = record_size - RECORD_HEADER_SIZE
    key = record_key(stripe_no, block_no, record_index)
    payload = DeterministicStream(
        seed,
        f"record:{stripe_no}:{block_no}:{record_index}:{write_seq}",
    ).read(payload_length)
    return RECORD_HEADER_STRUCT.pack(
        key,
        write_seq,
        record_index,
        payload_length,
    ) + payload


def make_data_body(
    config: VolumeConfig,
    stripe_no: int,
    block_no: int,
    write_seq: int,
    seed: int,
) -> bytes:
    if config.body_length % config.record_size != 0:
        return DeterministicStream(
            seed,
            f"body:{stripe_no}:{block_no}:{write_seq}",
        ).read(config.body_length)
    records_per_block = config.body_length // config.record_size
    return b"".join(
        make_record(
            stripe_no,
            block_no,
            record_index,
            write_seq,
            config.record_size,
            seed,
        )
        for record_index in range(records_per_block)
    )


def parse_record_key(data: bytes) -> str | None:
    if len(data) < RECORD_KEY_SIZE:
        return None
    raw = data[:RECORD_KEY_SIZE]
    try:
        decoded = raw.decode("ascii").rstrip()
    except UnicodeDecodeError:
        return None
    return decoded or None


@dataclass(frozen=True)
class OffsetMapping:
    offset: int
    stripe_no: int
    block_no: int
    in_block_offset: int
    block_index: int


def map_volume_offset(offset: int, config: VolumeConfig, volume_size: int | None = None) -> OffsetMapping:
    limit = config.volume_size if volume_size is None else min(volume_size, config.volume_size)
    if offset < 0 or offset >= limit:
        raise ValueError(f"offset {offset} is outside volume [0, {limit})")
    block_index = offset // config.block_stride
    stripe_no = block_index // config.stripe_width
    block_no = block_index % config.stripe_width
    in_block_offset = offset % config.block_stride
    return OffsetMapping(
        offset=offset,
        stripe_no=stripe_no,
        block_no=block_no,
        in_block_offset=in_block_offset,
        block_index=block_index,
    )

