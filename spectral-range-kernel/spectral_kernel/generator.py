"""Deterministic local sample generator for the spectral range kernel."""

from __future__ import annotations

import hashlib
import json
import math
import random
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import (
    SCHEMA_CORRUPTION,
    SCHEMA_EXPECTED,
    SCHEMA_IMAGE_LAYOUT,
    SCHEMA_REFERENCE,
)
from .codec import build_block_bytes, read_block_index, sha256_file, write_block

DEFAULT_SEED = 20261207
KEY_MIN = 400
KEY_MAX = 700
CHUNK_SIZE = 40


@dataclass(frozen=True)
class SampleSpec:
    sample_id: str
    prefix: str
    instrument_id: str


@dataclass(frozen=True)
class VersionSpec:
    sample: SampleSpec
    version: int
    revision: str
    coverage: tuple[tuple[int, int], ...]
    holes: tuple[tuple[int, int], ...] = ()
    tombstone: bool = False


SAMPLES = (
    SampleSpec("SMP-AURORA-01", "SMPA", "SPEC-ALPHA-01"),
    SampleSpec("SMP-BOREALIS-02", "SMPB", "SPEC-BETA-07"),
    SampleSpec("SMP-CIRRUS-03", "SMPC", "SPEC-GAMMA-12"),
)


def version_specs() -> list[VersionSpec]:
    a, b, c = SAMPLES
    return [
        VersionSpec(a, 1, "REV-A-2023-V1", ((400, 520), (560, 620)), tombstone=True),
        VersionSpec(a, 2, "REV-A-2024-V2", ((430, 600),), ((470, 474),)),
        VersionSpec(a, 3, "REV-A-2025-V3", ((400, 700),), ((650, 652),)),
        VersionSpec(b, 1, "REV-B-2023-V1", ((410, 610),), tombstone=True),
        VersionSpec(b, 2, "REV-B-2025-V2", ((400, 700),), ((500, 502),)),
        VersionSpec(b, 3, "REV-B-2025-V3-DELETED", ((400, 700),), tombstone=True),
        VersionSpec(c, 1, "REV-C-2024-V1", ((420, 680),)),
        VersionSpec(c, 2, "REV-C-2025-V2", ((400, 700),), ((455, 458), (610, 612))),
    ]


def chunk_ranges(
    low: int = KEY_MIN, high: int = KEY_MAX, size: int = CHUNK_SIZE
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    start = low
    while start <= high:
        end = min(start + size - 1, high)
        ranges.append((start, end))
        start = end + 1
    return ranges


def covered_keys(spec: VersionSpec) -> list[int]:
    keys: set[int] = set()
    for start, end in spec.coverage:
        if start > end:
            raise ValueError(f"覆盖区间反向: {spec.revision} [{start},{end}]")
        keys.update(range(start, end + 1))
    for start, end in spec.holes:
        keys.difference_update(range(start, end + 1))
    return sorted(keys)


def make_measurement(
    seed: int,
    sample_id: str,
    instrument_id: str,
    version: int,
    revision: str,
    wavelength_key: int,
) -> dict[str, Any]:
    material = "|".join(
        [str(seed), sample_id, instrument_id, str(version), revision, str(wavelength_key)]
    ).encode("utf-8")
    digest = hashlib.sha256(material).digest()
    rng = random.Random(int.from_bytes(digest[:8], "little"))
    wave = float(wavelength_key)
    smooth = (
        420.0
        + 230.0 * (0.5 + 0.5 * math.sin((wavelength_key - 400) / 27.0))
        + 42.0 * math.sin(wave / 6.5)
    )
    return {
        "intensity": round(smooth + rng.uniform(-4.0, 4.0), 6),
        "uncertainty": round(0.08 + rng.random() * 0.42, 6),
        "quality": 1 + rng.randrange(4),
        "detector_gain": round(rng.uniform(0.9, 1.1), 6),
    }


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(
                json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
                + "\n"
            )


def request_specs() -> list[dict[str, Any]]:
    return [
        {
            "request_id": "REQ-001-A-REPLICA-CROSS",
            "sample_id": "SMP-AURORA-01",
            "start_key": 430,
            "end_key": 490,
            "scenario": "cross_block_replica_fallback",
        },
        {
            "request_id": "REQ-002-A-VERSION-HOLE",
            "sample_id": "SMP-AURORA-01",
            "start_key": 630,
            "end_key": 660,
            "scenario": "selected_version_gap",
        },
        {
            "request_id": "REQ-003-A-PIN-TOMBSTONE",
            "sample_id": "SMP-AURORA-01",
            "start_key": 400,
            "end_key": 420,
            "version": 1,
            "scenario": "pinned_tombstoned_version",
        },
        {
            "request_id": "REQ-004-A-PIN-V2",
            "sample_id": "SMP-AURORA-01",
            "start_key": 450,
            "end_key": 500,
            "version": 2,
            "scenario": "pinned_same_version_cross_blocks",
        },
        {
            "request_id": "REQ-005-B-CORRUPT-NO-REPLICA",
            "sample_id": "SMP-BOREALIS-02",
            "start_key": 510,
            "end_key": 570,
            "scenario": "unrecoverable_block_corruption",
        },
        {
            "request_id": "REQ-006-B-BROAD-MIXED",
            "sample_id": "SMP-BOREALIS-02",
            "start_key": 460,
            "end_key": 620,
            "scenario": "mixed_version_gap_and_block_corruption",
        },
        {
            "request_id": "REQ-007-C-CROSS-MISSING",
            "sample_id": "SMP-CIRRUS-03",
            "start_key": 440,
            "end_key": 480,
            "scenario": "cross_block_whole_key_gap",
        },
        {
            "request_id": "REQ-008-C-FULL-RANGE",
            "sample_id": "SMP-CIRRUS-03",
            "start_key": 400,
            "end_key": 700,
            "scenario": "full_sample_cross_all_blocks",
        },
        {
            "request_id": "REQ-009-UNKNOWN-SAMPLE",
            "sample_id": "SMP-UNKNOWN-99",
            "start_key": 400,
            "end_key": 500,
            "scenario": "unknown_sample_version_gap",
        },
        {
            "request_id": "REQ-010-A-FULL-REPLICA",
            "sample_id": "SMP-AURORA-01",
            "start_key": 400,
            "end_key": 700,
            "scenario": "full_range_replica_fallback",
        },
    ]


def faulty_request_lines() -> list[str]:
    return [
        json.dumps(
            {
                "request_id": "REQ-FAULTY-OK",
                "sample_id": "SMP-CIRRUS-03",
                "start_key": 400,
                "end_key": 410,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        json.dumps(
            {
                "request_id": "REQ-BAD-RANGE-ORDER",
                "sample_id": "SMP-AURORA-01",
                "start_key": 500,
                "end_key": 400,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        json.dumps(
            {"request_id": "REQ-BAD-MISSING-SAMPLE", "start_key": 1, "end_key": 2},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ),
        '{"request_id": "REQ-BAD-MALFORMED-JSON", "sample_id": "SMP-AURORA-01", "start_key":',
    ]


def expected_acceptance() -> dict[str, Any]:
    return {
        "schema": SCHEMA_EXPECTED,
        "seed": DEFAULT_SEED,
        "requests": {
            "REQ-001-A-REPLICA-CROSS": {
                "selected_version": 3,
                "result_count": 61,
                "decoded_block_count": 3,
                "hit_block_ids": [
                    "BLK-SMPA-V3-C400",
                    "BLK-SMPA-V3-C440",
                    "BLK-SMPA-V3-C480",
                ],
                "block_status": {
                    "BLK-SMPA-V3-C400": "USABLE",
                    "BLK-SMPA-V3-C440": "CORRUPT",
                    "BLK-SMPA-V3-C440-R1": "REPLICA_USABLE",
                    "BLK-SMPA-V3-C480": "USABLE",
                },
                "replacement": {
                    "BLK-SMPA-V3-C440": "BLK-SMPA-V3-C440-R1",
                },
                "unreadable": [],
            },
            "REQ-002-A-VERSION-HOLE": {
                "selected_version": 3,
                "result_count": 28,
                "decoded_block_count": 2,
                "hit_block_ids": ["BLK-SMPA-V3-C600", "BLK-SMPA-V3-C640"],
                "block_status": {
                    "BLK-SMPA-V3-C600": "USABLE",
                    "BLK-SMPA-V3-C640": "USABLE",
                },
                "replacement": {},
                "unreadable": [
                    {
                        "start_key": 650,
                        "end_key": 652,
                        "reason_code": "VERSION_NOT_COVERED",
                        "subreason": "SELECTED_VERSION_GAP",
                    }
                ],
            },
            "REQ-003-A-PIN-TOMBSTONE": {
                "selected_version": 1,
                "result_count": 0,
                "decoded_block_count": 0,
                "hit_block_ids": [],
                "block_status": {},
                "replacement": {},
                "unreadable": [
                    {
                        "start_key": 400,
                        "end_key": 420,
                        "reason_code": "VERSION_NOT_COVERED",
                        "subreason": "TOMBSTONE_COVERED",
                    }
                ],
            },
            "REQ-004-A-PIN-V2": {
                "selected_version": 2,
                "result_count": 46,
                "decoded_block_count": 2,
                "hit_block_ids": ["BLK-SMPA-V2-C440", "BLK-SMPA-V2-C480"],
                "block_status": {
                    "BLK-SMPA-V2-C440": "USABLE",
                    "BLK-SMPA-V2-C480": "USABLE",
                },
                "replacement": {},
                "unreadable": [
                    {
                        "start_key": 470,
                        "end_key": 474,
                        "reason_code": "VERSION_NOT_COVERED",
                        "subreason": "SELECTED_VERSION_GAP",
                    }
                ],
            },
            "REQ-005-B-CORRUPT-NO-REPLICA": {
                "selected_version": 2,
                "result_count": 21,
                "decoded_block_count": 2,
                "hit_block_ids": [
                    "BLK-SMPB-V2-C480",
                    "BLK-SMPB-V2-C520",
                    "BLK-SMPB-V2-C560",
                ],
                "block_status": {
                    "BLK-SMPB-V2-C480": "USABLE",
                    "BLK-SMPB-V2-C520": "CORRUPT",
                    "BLK-SMPB-V2-C560": "USABLE",
                },
                "replacement": {},
                "unreadable": [
                    {
                        "start_key": 520,
                        "end_key": 559,
                        "reason_code": "BLOCK_CORRUPT",
                        "subreason": "UNRECOVERABLE_BLOCK",
                        "source_block_ids": ["BLK-SMPB-V2-C520"],
                    }
                ],
            },
            "REQ-006-B-BROAD-MIXED": {
                "selected_version": 2,
                "result_count": 118,
                "decoded_block_count": 4,
                "hit_block_ids": [
                    "BLK-SMPB-V2-C440",
                    "BLK-SMPB-V2-C480",
                    "BLK-SMPB-V2-C520",
                    "BLK-SMPB-V2-C560",
                    "BLK-SMPB-V2-C600",
                ],
                "block_status": {
                    "BLK-SMPB-V2-C440": "USABLE",
                    "BLK-SMPB-V2-C480": "USABLE",
                    "BLK-SMPB-V2-C520": "CORRUPT",
                    "BLK-SMPB-V2-C560": "USABLE",
                    "BLK-SMPB-V2-C600": "USABLE",
                },
                "replacement": {},
                "unreadable": [
                    {
                        "start_key": 500,
                        "end_key": 502,
                        "reason_code": "VERSION_NOT_COVERED",
                        "subreason": "SELECTED_VERSION_GAP",
                    },
                    {
                        "start_key": 520,
                        "end_key": 559,
                        "reason_code": "BLOCK_CORRUPT",
                        "subreason": "UNRECOVERABLE_BLOCK",
                        "source_block_ids": ["BLK-SMPB-V2-C520"],
                    },
                ],
            },
            "REQ-007-C-CROSS-MISSING": {
                "selected_version": 2,
                "result_count": 37,
                "decoded_block_count": 2,
                "hit_block_ids": ["BLK-SMPC-V2-C440", "BLK-SMPC-V2-C480"],
                "block_status": {
                    "BLK-SMPC-V2-C440": "USABLE",
                    "BLK-SMPC-V2-C480": "USABLE",
                },
                "replacement": {},
                "unreadable": [
                    {
                        "start_key": 455,
                        "end_key": 458,
                        "reason_code": "VERSION_NOT_COVERED",
                        "subreason": "SELECTED_VERSION_GAP",
                    }
                ],
            },
            "REQ-008-C-FULL-RANGE": {
                "selected_version": 2,
                "result_count": 294,
                "decoded_block_count": 8,
                "hit_block_ids": [
                    "BLK-SMPC-V2-C400",
                    "BLK-SMPC-V2-C440",
                    "BLK-SMPC-V2-C480",
                    "BLK-SMPC-V2-C520",
                    "BLK-SMPC-V2-C560",
                    "BLK-SMPC-V2-C600",
                    "BLK-SMPC-V2-C640",
                    "BLK-SMPC-V2-C680",
                ],
                "block_status": {
                    f"BLK-SMPC-V2-C{start:03d}": "USABLE"
                    for start in (400, 440, 480, 520, 560, 600, 640, 680)
                },
                "replacement": {},
                "unreadable": [
                    {
                        "start_key": 455,
                        "end_key": 458,
                        "reason_code": "VERSION_NOT_COVERED",
                        "subreason": "SELECTED_VERSION_GAP",
                    },
                    {
                        "start_key": 610,
                        "end_key": 612,
                        "reason_code": "VERSION_NOT_COVERED",
                        "subreason": "SELECTED_VERSION_GAP",
                    },
                ],
            },
            "REQ-009-UNKNOWN-SAMPLE": {
                "selected_version": None,
                "result_count": 0,
                "decoded_block_count": 0,
                "hit_block_ids": [],
                "block_status": {},
                "replacement": {},
                "unreadable": [
                    {
                        "start_key": 400,
                        "end_key": 500,
                        "reason_code": "VERSION_NOT_COVERED",
                        "subreason": "NO_VERSION_RECORD",
                    }
                ],
            },
            "REQ-010-A-FULL-REPLICA": {
                "selected_version": 3,
                "result_count": 298,
                "decoded_block_count": 8,
                "hit_block_ids": [
                    "BLK-SMPA-V3-C400",
                    "BLK-SMPA-V3-C440",
                    "BLK-SMPA-V3-C480",
                    "BLK-SMPA-V3-C520",
                    "BLK-SMPA-V3-C560",
                    "BLK-SMPA-V3-C600",
                    "BLK-SMPA-V3-C640",
                    "BLK-SMPA-V3-C680",
                ],
                "block_status": {
                    "BLK-SMPA-V3-C400": "USABLE",
                    "BLK-SMPA-V3-C440": "CORRUPT",
                    "BLK-SMPA-V3-C440-R1": "REPLICA_USABLE",
                    "BLK-SMPA-V3-C480": "USABLE",
                    "BLK-SMPA-V3-C520": "USABLE",
                    "BLK-SMPA-V3-C560": "USABLE",
                    "BLK-SMPA-V3-C600": "USABLE",
                    "BLK-SMPA-V3-C640": "USABLE",
                    "BLK-SMPA-V3-C680": "USABLE",
                },
                "replacement": {
                    "BLK-SMPA-V3-C440": "BLK-SMPA-V3-C440-R1",
                },
                "unreadable": [
                    {
                        "start_key": 650,
                        "end_key": 652,
                        "reason_code": "VERSION_NOT_COVERED",
                        "subreason": "SELECTED_VERSION_GAP",
                    }
                ],
            },
        },
    }


def _inject_corruption(
    image_dir: Path,
    block_id: str,
    original_sha256: str,
    injection_id: str,
    description: str,
) -> dict[str, Any]:
    block_path = image_dir / "blocks" / f"{block_id}.blk"
    index = read_block_index(block_path)
    offset = index.payload_offset + 12
    data = bytearray(block_path.read_bytes())
    if offset >= len(data) - 1:
        offset = max(HEADER_FALLBACK_OFFSET, len(data) - 16)
    original_byte = data[offset]
    mask = 0xA5
    data[offset] ^= mask
    block_path.write_bytes(data)
    corrupted_sha256 = sha256_file(block_path)
    return {
        "injection_id": injection_id,
        "block_id": block_id,
        "kind": "byte_xor",
        "offset": offset,
        "mask": mask,
        "original_byte": original_byte,
        "corrupted_byte": data[offset],
        "original_sha256": original_sha256,
        "corrupted_sha256": corrupted_sha256,
        "description": description,
    }


HEADER_FALLBACK_OFFSET = 64


def generate_sample_bundle(
    output_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    corruption_profile: str = "demo",
) -> dict[str, Any]:
    if corruption_profile not in {"demo", "none"}:
        raise ValueError("corruption_profile 必须是 demo 或 none")
    output_root = Path(output_dir).expanduser().resolve()
    image_dir = output_root / "image"
    if image_dir.exists():
        shutil.rmtree(image_dir)
    (image_dir / "blocks").mkdir(parents=True, exist_ok=True)

    layout_blocks: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    version_references: dict[str, dict[str, Any]] = {}
    coverage_entries: list[dict[str, Any]] = []
    block_items: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    primary_block_by_key_chunk: dict[tuple[str, int, int], str] = {}

    for spec in version_specs():
        keys = covered_keys(spec)
        values_by_key: dict[int, dict[str, Any]] = {}
        for key in keys:
            values_by_key[key] = make_measurement(
                seed,
                spec.sample.sample_id,
                spec.sample.instrument_id,
                spec.version,
                spec.revision,
                key,
            )
        version_key = f"{spec.sample.sample_id}|v{spec.version}"
        version_references[version_key] = {
            "sample_id": spec.sample.sample_id,
            "instrument_id": spec.sample.instrument_id,
            "version": spec.version,
            "revision": spec.revision,
            "tombstoned": spec.tombstone,
            "coverage_ranges": [list(range_pair) for range_pair in spec.coverage],
            "holes": [list(hole) for hole in spec.holes],
            "values": {str(key): values_by_key[key] for key in sorted(values_by_key)},
        }
        coverage_entries.append(
            {
                "sample_id": spec.sample.sample_id,
                "version": spec.version,
                "revision": spec.revision,
                "tombstone": spec.tombstone,
                "coverage_ranges": [list(pair) for pair in spec.coverage],
                "holes": [list(hole) for hole in spec.holes],
            }
        )

        for chunk_start, chunk_end in chunk_ranges():
            chunk_keys = [key for key in keys if chunk_start <= key <= chunk_end]
            if not chunk_keys:
                continue
            block_id = f"BLK-{spec.sample.prefix}-V{spec.version}-C{chunk_start:03d}"
            segment_id = f"SEG-{spec.sample.prefix}-V{spec.version}-{chunk_start:03d}"
            items = [(key, values_by_key[key]) for key in chunk_keys]
            block_bytes = build_block_bytes(
                block_id=block_id,
                sample_id=spec.sample.sample_id,
                revision=spec.revision,
                version=spec.version,
                items=items,
            )
            block_path = image_dir / "blocks" / f"{block_id}.blk"
            write_block(block_path, block_bytes)
            block_items[block_id] = items
            primary_block_by_key_chunk[(spec.sample.prefix, spec.version, chunk_start)] = block_id
            layout_blocks.append(
                {
                    "block_id": block_id,
                    "path": f"blocks/{block_id}.blk",
                    "sample_id": spec.sample.sample_id,
                    "instrument_id": spec.sample.instrument_id,
                    "version": spec.version,
                    "revision": spec.revision,
                    "segment_id": segment_id,
                    "copy_role": "primary",
                    "replica_of": None,
                    "key_start": min(chunk_keys),
                    "key_end": max(chunk_keys),
                    "entry_count": len(chunk_keys),
                }
            )
            for key in chunk_keys:
                records.append(
                    {
                        "record_id": f"REC-{spec.sample.prefix}-V{spec.version}-K{key}",
                        "sample_id": spec.sample.sample_id,
                        "wavelength_key": key,
                        "version": spec.version,
                        "block_id": block_id,
                        "tombstone": spec.tombstone,
                        "revision": spec.revision,
                    }
                )

            if corruption_profile == "demo" and block_id == "BLK-SMPA-V3-C440":
                replica_id = "BLK-SMPA-V3-C440-R1"
                replica_bytes = build_block_bytes(
                    block_id=replica_id,
                    sample_id=spec.sample.sample_id,
                    revision=spec.revision,
                    version=spec.version,
                    items=items,
                )
                write_block(image_dir / "blocks" / f"{replica_id}.blk", replica_bytes)
                block_items[replica_id] = items
                layout_blocks.append(
                    {
                        "block_id": replica_id,
                        "path": f"blocks/{replica_id}.blk",
                        "sample_id": spec.sample.sample_id,
                        "instrument_id": spec.sample.instrument_id,
                        "version": spec.version,
                        "revision": spec.revision,
                        "segment_id": segment_id,
                        "copy_role": "replica",
                        "replica_of": block_id,
                        "key_start": min(chunk_keys),
                        "key_end": max(chunk_keys),
                        "entry_count": len(chunk_keys),
                    }
                )

    records.sort(key=lambda row: (row["sample_id"], row["wavelength_key"], row["version"], row["block_id"]))
    write_jsonl(image_dir / "version_records.jsonl", records)

    layout = {
        "schema": SCHEMA_IMAGE_LAYOUT,
        "volume_id": "SHARED-SPECTRAL-BLOCK-VOLUME-01",
        "seed": seed,
        "block_format": "spectral-block-v1",
        "key_unit": "integer_nanometer",
        "chunk_size_nm": CHUNK_SIZE,
        "blocks": layout_blocks,
        "version_coverage": coverage_entries,
    }
    write_json(image_dir / "volume_layout.json", layout)

    checksums: dict[str, dict[str, Any]] = {}
    for block in layout_blocks:
        block_path = image_dir / block["path"]
        checksums[block["block_id"]] = {
            "sha256": sha256_file(block_path),
            "size": block_path.stat().st_size,
        }
    write_json(
        image_dir / "checksums.json",
        {"schema": "spectral-checksum-manifest/v1", "algorithm": "sha256", "blocks": checksums},
    )

    injections: list[dict[str, Any]] = []
    if corruption_profile == "demo":
        injection_plan = [
            (
                "BLK-SMPA-V3-C440",
                "INJ-A-REPLICA-001",
                "Aurora v3 跨块区间主块损坏，但存在同版本健康副本",
            ),
            (
                "BLK-SMPB-V2-C520",
                "INJ-B-NO-REPLICA-002",
                "Borealis v2 关键块损坏且未配置同版本副本",
            ),
        ]
        for block_id, injection_id, description in injection_plan:
            original_digest = checksums[block_id]["sha256"]
            injections.append(
                _inject_corruption(image_dir, block_id, original_digest, injection_id, description)
            )
    write_json(
        image_dir / "corruption_injections.json",
        {
            "schema": SCHEMA_CORRUPTION,
            "seed": seed,
            "profile": corruption_profile,
            "injections": injections,
        },
    )

    requests = request_specs()
    write_jsonl(output_root / "requests.jsonl", requests)
    faulty_path = output_root / "requests_faulty.jsonl"
    faulty_path.write_text("\n".join(faulty_request_lines()) + "\n", encoding="utf-8")

    reference = {
        "schema": SCHEMA_REFERENCE,
        "seed": seed,
        "key_unit": "integer_nanometer",
        "generated_by": "spectral_kernel.generator",
        "version_references": version_references,
    }
    write_json(image_dir / "reference_reads.json", reference)

    expected = expected_acceptance()
    expected["seed"] = seed
    write_json(image_dir / "expected_acceptance.json", expected)

    report = {
        "schema": "spectral-generation-report/v1",
        "seed": seed,
        "corruption_profile": corruption_profile,
        "output_dir": str(output_root),
        "image_dir": str(image_dir),
        "request_file": str(output_root / "requests.jsonl"),
        "faulty_request_file": str(faulty_path),
        "block_count": len(layout_blocks),
        "record_count": len(records),
        "injection_count": len(injections),
        "request_count": len(requests),
    }
    write_json(output_root / "generation_report.json", report)
    return report
