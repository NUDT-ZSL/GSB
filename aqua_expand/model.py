from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .codec import pad_to, sha256_hex, stable_json, xor_bytes


def _content_hash(data: bytes | None) -> str | None:
    return None if data is None else sha256_hex(data)


@dataclass
class SourceBlock:
    block_id: str
    stripe_id: int | str
    role: str
    position: int
    disk_id: int
    logical_offset: int
    length: int
    canonical_original: bytes
    stored_original: bytes
    canonical_active: bytes | None = None
    stored_active: bytes | None = None
    snapshot_ids: set[str] = field(default_factory=set)
    copy_on_write: bool = False
    missing: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.canonical_active is None:
            self.canonical_active = self.canonical_original
        if self.stored_active is None:
            self.stored_active = self.stored_original

    @property
    def original_hash(self) -> str:
        return sha256_hex(self.stored_original)

    @property
    def active_hash(self) -> str:
        return sha256_hex(self.stored_active or b"")

    @property
    def expected_active_hash(self) -> str:
        return sha256_hex(self.canonical_active or b"")

    def to_dict(self, *, include_content: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "block_id": self.block_id,
            "stripe_id": self.stripe_id,
            "role": self.role,
            "position": self.position,
            "disk_id": self.disk_id,
            "logical_offset": self.logical_offset,
            "length": self.length,
            "original_hash": self.original_hash,
            "active_hash": self.active_hash,
            "snapshot_ids": sorted(self.snapshot_ids),
            "copy_on_write": self.copy_on_write,
            "missing": self.missing,
        }
        if include_content:
            result["content_hex"] = (self.stored_active or b"").hex()
        return result


@dataclass
class SourceStripe:
    stripe_id: int | str
    data_blocks: list[SourceBlock]
    parity_block: SourceBlock | None
    width: int
    disk_ids: list[int]

    @property
    def data_width(self) -> int:
        return max(0, self.width - 1)

    def all_blocks(self) -> list[SourceBlock]:
        blocks = list(self.data_blocks)
        if self.parity_block is not None:
            blocks.append(self.parity_block)
        return blocks

    def to_dict(self, *, include_content: bool = False) -> dict[str, Any]:
        return {
            "stripe_id": self.stripe_id,
            "data_block_ids": [block.block_id for block in self.data_blocks],
            "parity_block_id": (
                self.parity_block.block_id if self.parity_block is not None else None
            ),
            "disk_ids": self.disk_ids,
            "width": self.width,
            "data_blocks": [
                block.to_dict(include_content=include_content)
                for block in self.data_blocks
            ],
            "parity_block": (
                self.parity_block.to_dict(include_content=include_content)
                if self.parity_block is not None
                else None
            ),
        }


@dataclass
class SourceLayout:
    volume_id: str
    layout_version: int
    disk_count: int
    added_disks: int
    chunk_size: int
    stripes: list[SourceStripe]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def target_layout_version(self) -> int:
        explicit = self.metadata.get("target_layout_version")
        if explicit is not None:
            return int(explicit)
        return self.layout_version + 1

    @property
    def target_disk_count(self) -> int:
        return self.disk_count + self.added_disks

    def all_blocks(self) -> list[SourceBlock]:
        return [block for stripe in self.stripes for block in stripe.all_blocks()]

    def fingerprint_payload(self) -> dict[str, Any]:
        return {
            "volume_id": self.volume_id,
            "layout_version": self.layout_version,
            "target_layout_version": self.target_layout_version,
            "disk_count": self.disk_count,
            "added_disks": self.added_disks,
            "chunk_size": self.chunk_size,
            "faults": self.metadata.get("faults", []),
            "stripes": [
                {
                    "stripe_id": stripe.stripe_id,
                    "width": stripe.width,
                    "disk_ids": stripe.disk_ids,
                    "data_blocks": [
                        {
                            "block_id": block.block_id,
                            "position": block.position,
                            "disk_id": block.disk_id,
                            "logical_offset": block.logical_offset,
                            "length": block.length,
                            "canonical_hash": _content_hash(block.canonical_original),
                            "stored_hash": _content_hash(block.stored_original),
                        }
                        for block in stripe.data_blocks
                    ],
                    "parity_block": (
                        {
                            "block_id": stripe.parity_block.block_id,
                            "position": stripe.parity_block.position,
                            "disk_id": stripe.parity_block.disk_id,
                            "logical_offset": stripe.parity_block.logical_offset,
                            "length": stripe.parity_block.length,
                            "canonical_hash": _content_hash(
                                stripe.parity_block.canonical_original
                            ),
                            "stored_hash": _content_hash(
                                stripe.parity_block.stored_original
                            ),
                        }
                        if stripe.parity_block is not None
                        else None
                    ),
                }
                for stripe in self.stripes
            ],
        }

    def to_dict(self, *, include_content: bool = False) -> dict[str, Any]:
        return {
            "volume_id": self.volume_id,
            "layout_version": self.layout_version,
            "disk_count": self.disk_count,
            "added_disks": self.added_disks,
            "target_disk_count": self.target_disk_count,
            "chunk_size": self.chunk_size,
            "stripes": [
                stripe.to_dict(include_content=include_content)
                for stripe in self.stripes
            ],
        }


@dataclass(frozen=True)
class Snapshot:
    snapshot_id: str
    start: int
    end: int
    read_only: bool = True

    @property
    def length(self) -> int:
        return max(0, self.end - self.start)

    def overlaps(self, start: int, end: int) -> bool:
        return start < self.end and self.start < end

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot_id": self.snapshot_id,
            "start": self.start,
            "end": self.end,
            "length": self.length,
            "read_only": self.read_only,
        }


@dataclass
class WriteOperation:
    write_id: str
    sequence: int
    logical_offset: int
    length: int
    content: bytes
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def end(self) -> int:
        return self.logical_offset + self.length

    def fingerprint_payload(self) -> dict[str, Any]:
        return {
            "write_id": self.write_id,
            "sequence": self.sequence,
            "logical_offset": self.logical_offset,
            "length": self.length,
            "content_hash": sha256_hex(self.content),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "write_id": self.write_id,
            "sequence": self.sequence,
            "logical_offset": self.logical_offset,
            "length": self.length,
            "content_hash": sha256_hex(self.content),
        }


@dataclass
class InputSet:
    layout: SourceLayout
    snapshots: list[Snapshot] = field(default_factory=list)
    writes: list[WriteOperation] = field(default_factory=list)

    def fingerprint(self) -> str:
        return sha256_hex(
            stable_json(
                {
                    "protocol": 1,
                    "layout": self.layout.fingerprint_payload(),
                    "snapshots": [
                        snapshot.to_dict() for snapshot in self.snapshots
                    ],
                    "writes": [
                        write.fingerprint_payload() for write in self.writes
                    ],
                }
            ).encode("utf-8")
        )


@dataclass
class TargetBlock:
    block_id: str
    stripe_id: int | str
    role: str
    position: int
    disk_id: int
    logical_offset: int
    length: int
    canonical: bytes
    stored: bytes
    source_block_id: str | None
    source_stripe_id: int | str | None
    snapshot_ids: set[str] = field(default_factory=set)
    copy_on_write: bool = False
    missing: bool = False
    parity_recomputed: bool = False
    initial_status: str = "consistent"
    recovery_status: str = "not_needed"

    @property
    def expected_hash(self) -> str:
        return sha256_hex(self.canonical)

    @property
    def hash(self) -> str:
        return sha256_hex(self.stored)

    def to_dict(self, *, include_content: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "block_id": self.block_id,
            "stripe_id": self.stripe_id,
            "role": self.role,
            "position": self.position,
            "disk_id": self.disk_id,
            "logical_offset": self.logical_offset,
            "length": self.length,
            "hash": self.hash,
            "expected_hash": self.expected_hash,
            "source_block_id": self.source_block_id,
            "source_stripe_id": self.source_stripe_id,
            "snapshot_ids": sorted(self.snapshot_ids),
            "copy_on_write": self.copy_on_write,
            "missing": self.missing,
            "parity_recomputed": self.parity_recomputed,
            "initial_status": self.initial_status,
            "recovery_status": self.recovery_status,
        }
        if include_content:
            result["content_hex"] = self.stored.hex()
        return result


@dataclass
class TargetStripe:
    stripe_id: int | str
    data_blocks: list[TargetBlock]
    parity_block: TargetBlock | None
    disk_ids: list[int]
    source_stripe_ids: set[int | str] = field(default_factory=set)

    def all_blocks(self) -> list[TargetBlock]:
        blocks = list(self.data_blocks)
        if self.parity_block is not None:
            blocks.append(self.parity_block)
        return blocks

    def to_dict(self, *, include_content: bool = False) -> dict[str, Any]:
        parity_length = (
            self.parity_block.length
            if self.parity_block is not None
            else max(
                (
                    max(len(block.canonical), len(block.stored))
                    for block in self.data_blocks
                ),
                default=0,
            )
        )
        actual_recovered = xor_bytes(
            (
                pad_to(block.stored, parity_length)
                for block in self.data_blocks
            ),
            parity_length,
        )
        expected_recovered = xor_bytes(
            (
                pad_to(block.canonical, parity_length)
                for block in self.data_blocks
            ),
            parity_length,
        )
        parity_relation_valid = (
            self.parity_block is not None
            and pad_to(self.parity_block.stored, parity_length)
            == actual_recovered
        )
        expected_parity_relation_valid = (
            self.parity_block is not None
            and pad_to(self.parity_block.canonical, parity_length)
            == expected_recovered
        )
        return {
            "stripe_id": self.stripe_id,
            "source_stripe_ids": sorted(
                self.source_stripe_ids,
                key=lambda item: (0, item) if isinstance(item, int) else (1, item),
            ),
            "data_block_ids": [block.block_id for block in self.data_blocks],
            "parity_block_id": (
                self.parity_block.block_id if self.parity_block is not None else None
            ),
            "disk_ids": self.disk_ids,
            "parity_relation_valid": parity_relation_valid,
            "expected_parity_relation_valid": expected_parity_relation_valid,
            "data_blocks": [
                block.to_dict(include_content=include_content)
                for block in self.data_blocks
            ],
            "parity_block": (
                self.parity_block.to_dict(include_content=include_content)
                if self.parity_block is not None
                else None
            ),
        }


@dataclass
class TargetLayout:
    volume_id: str
    source_layout_version: int
    layout_version: int
    disk_count: int
    data_width: int
    chunk_size: int
    stripes: list[TargetStripe]

    @property
    def width(self) -> int:
        return self.data_width + 1

    def all_blocks(self) -> list[TargetBlock]:
        return [block for stripe in self.stripes for block in stripe.all_blocks()]

    def data_blocks(self) -> list[TargetBlock]:
        return [block for stripe in self.stripes for block in stripe.data_blocks]

    def to_dict(self, *, include_content: bool = False) -> dict[str, Any]:
        stripe_payloads: list[dict[str, Any]] = []
        for stripe in self.stripes:
            payload = stripe.to_dict(include_content=include_content)
            empty_slots = [
                {
                    "position": position,
                    "disk_id": stripe.disk_ids[position],
                    "length": self.chunk_size,
                }
                for position in range(len(stripe.data_blocks), self.data_width)
            ]
            payload["empty_data_slots"] = empty_slots
            payload["empty_data_slot_count"] = len(empty_slots)
            stripe_payloads.append(payload)
        return {
            "volume_id": self.volume_id,
            "source_layout_version": self.source_layout_version,
            "layout_version": self.layout_version,
            "disk_count": self.disk_count,
            "stripe_width": self.width,
            "data_width": self.data_width,
            "chunk_size": self.chunk_size,
            "stripes": stripe_payloads,
        }

