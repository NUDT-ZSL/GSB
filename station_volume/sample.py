from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .format import (
    HEADER_SIZE,
    BlockHeader,
    ConfigError,
    DeterministicStream,
    VolumeConfig,
    make_data_body,
    make_header,
    map_volume_offset,
    parse_record_key,
    pretty_json_bytes,
    record_key,
    sha256_bytes,
    write_bytes_atomic,
    xor_bytes,
)


SAMPLE_SCHEMA = "station-volume-sample-v1"
SAMPLE_FILES = {
    "healthy": "volume-healthy.img",
    "damaged": "volume-damaged.img",
    "config": "config.json",
    "manifest": "manifest.json",
}
BASE_WRITE_SEQUENCE = 10_000


class SampleError(RuntimeError):
    pass


@dataclass
class BuiltSample:
    config: VolumeConfig
    healthy_image: bytes
    damaged_image: bytes
    manifest: dict[str, Any]


def _target_sequence(stripe_no: int) -> int:
    return BASE_WRITE_SEQUENCE + stripe_no * 100


def _old_sequence(stripe_no: int) -> int:
    return _target_sequence(stripe_no) - 1


def _write_block(
    image: bytearray,
    config: VolumeConfig,
    stripe_no: int,
    position: int,
    header: BlockHeader,
    body: bytes,
) -> None:
    if len(body) != config.body_length:
        raise SampleError("block body length does not match config")
    offset = config.physical_offset(stripe_no, position)
    image[offset : offset + HEADER_SIZE] = header.pack()
    image[offset + HEADER_SIZE : offset + config.block_stride] = body


def _read_block_header(image: bytes, config: VolumeConfig, stripe_no: int, position: int) -> BlockHeader:
    offset = config.physical_offset(stripe_no, position)
    return BlockHeader.unpack(image[offset : offset + HEADER_SIZE])


def _with_header(
    header: BlockHeader,
    *,
    completed: bool | None = None,
    write_seq: int | None = None,
    block_no: int | None = None,
    body: bytes | None = None,
) -> BlockHeader:
    return BlockHeader(
        magic=header.magic,
        stripe_no=header.stripe_no,
        block_no=header.block_no if block_no is None else block_no,
        write_seq=header.write_seq if write_seq is None else write_seq,
        completed=header.completed if completed is None else completed,
        body_length=header.body_length if body is None else len(body),
        digest=header.digest if body is None else sha256_bytes(body),
        reserved=header.reserved,
    )


def _corrupt_body(body: bytes, positions: tuple[int, ...], mask: int = 0xA5) -> bytes:
    if not positions:
        raise SampleError("at least one corruption offset is required")
    mutable = bytearray(body)
    for offset in positions:
        if not 0 <= offset < len(mutable):
            raise SampleError(f"body corruption offset {offset} is outside [0, {len(mutable)})")
        mutable[offset] ^= mask
    return bytes(mutable)


def _partial_body(body: bytes, retain_fraction: float = 0.5) -> bytes:
    retained = max(1, int(len(body) * retain_fraction))
    return body[:retained] + b"\x00" * (len(body) - retained)


def _read_requests(
    config: VolumeConfig,
    healthy_image: bytes,
) -> list[dict[str, Any]]:
    if config.body_length % config.record_size != 0:
        return []
    records_per_block = config.body_length // config.record_size
    requests: list[dict[str, Any]] = []
    for stripe_no in range(config.stripe_count):
        for position in config.data_positions:
            for record_index in range(records_per_block):
                body_offset = record_index * config.record_size
                physical_offset = config.physical_offset(stripe_no, position) + HEADER_SIZE + body_offset
                expected = healthy_image[physical_offset : physical_offset + config.record_size]
                mapping = map_volume_offset(physical_offset, config, len(healthy_image))
                expected_key = parse_record_key(expected)
                requests.append(
                    {
                        "request_id": f"r{stripe_no:02d}-b{position:02d}-{record_index:03d}",
                        "offset": physical_offset,
                        "length": config.record_size,
                        "stripe_hint": mapping.stripe_no,
                        "block_hint": mapping.block_no,
                        "in_block_offset": mapping.in_block_offset,
                        "body_offset": body_offset,
                        "record_index": record_index,
                        "expected_key": expected_key,
                        "expected_content_sha256": sha256_bytes(expected),
                    }
                )
    return requests


def build_standard_sample(
    seed: int,
    config: VolumeConfig,
) -> BuiltSample:
    config.validate()
    if config.body_length % config.record_size != 0:
        raise SampleError("the standard sample requires body_length to be divisible by record_size")
    if config.body_length < config.record_size:
        raise SampleError("the standard sample requires at least one complete record per block")
    if config.data_blocks < 2:
        raise SampleError("the standard sample requires at least two data blocks")
    if config.stripe_count < 11:
        raise SampleError("the standard sample requires at least 11 stripes")

    data_positions = list(config.data_positions)
    healthy = bytearray(config.volume_size)
    block_meta: dict[tuple[int, int], tuple[BlockHeader, bytes]] = {}
    injections: list[dict[str, Any]] = []
    write_sequence_view: list[dict[str, Any]] = []

    for stripe_no in range(config.stripe_count):
        target_seq = _target_sequence(stripe_no)
        bodies: dict[int, bytes] = {}
        for position in data_positions:
            body = make_data_body(config, stripe_no, position, target_seq, seed)
            bodies[position] = body
            header = make_header(stripe_no, position, target_seq, True, body)
            _write_block(healthy, config, stripe_no, position, header, body)
            block_meta[(stripe_no, position)] = (header, body)
        parity_body = xor_bytes([bodies[position] for position in data_positions], config.body_length)
        parity_header = make_header(
            stripe_no,
            config.parity_position,
            target_seq,
            True,
            parity_body,
        )
        _write_block(healthy, config, stripe_no, config.parity_position, parity_header, parity_body)
        block_meta[(stripe_no, config.parity_position)] = (parity_header, parity_body)

        for position in range(config.stripe_width):
            header, _ = block_meta[(stripe_no, position)]
            write_sequence_view.append(
                {
                    "stripe_no": stripe_no,
                    "block_no": position,
                    "role": "parity" if position == config.parity_position else "data",
                    "write_seq": header.write_seq,
                    "completed": header.completed,
                    "body_digest": header.digest,
                }
            )

    damaged = bytearray(healthy)
    expected_silent_damage: list[dict[str, Any]] = []
    expected_layout_damage: list[dict[str, Any]] = []
    expected_incomplete: list[int] = []
    expected_rebuilt: list[dict[str, Any]] = []

    def record_injection(
        injection_id: str,
        kind: str,
        stripe_no: int,
        position: int,
        description: str,
        *,
        body_offsets: list[int] | None = None,
    ) -> None:
        injections.append(
            {
                "injection_id": injection_id,
                "kind": kind,
                "stripe_no": stripe_no,
                "block_no": position,
                "role": "parity" if position == config.parity_position else "data",
                "description": description,
                "body_offsets": body_offsets or [],
            }
        )

    def corrupt_single_data(stripe_no: int, position: int, injection_id: str) -> None:
        header, body = block_meta[(stripe_no, position)]
        offsets = (5, 37, 73)
        damaged_body = _corrupt_body(body, offsets)
        _write_block(damaged, config, stripe_no, position, header, damaged_body)
        record_injection(
            injection_id,
            "silent_body_corruption",
            stripe_no,
            position,
            "silent single data-block corruption with the registered digest left unchanged",
            body_offsets=list(offsets),
        )
        expected_silent_damage.append(
            {
                "stripe_no": stripe_no,
                "block_no": position,
                "role": "data",
                "reason": "body_digest_mismatch",
            }
        )
        expected_rebuilt.append(
            {
                "stripe_no": stripe_no,
                "block_no": position,
                "role": "data",
                "body_sha256": sha256_bytes(body),
            }
        )

    # Stripe 1: one corrupted data block, recoverable with the intact parity block.
    corrupt_single_data(1, data_positions[1], "silent_single_data")

    # Stripe 2: one corrupted parity block, recomputable from all healthy data blocks.
    parity_body = block_meta[(2, config.parity_position)][1]
    parity_header = block_meta[(2, config.parity_position)][0]
    parity_offsets = (11, 47)
    damaged_parity = _corrupt_body(parity_body, parity_offsets)
    _write_block(damaged, config, 2, config.parity_position, parity_header, damaged_parity)
    record_injection(
        "silent_single_parity",
        "silent_body_corruption",
        2,
        config.parity_position,
        "silent single parity-block corruption with the registered digest left unchanged",
        body_offsets=list(parity_offsets),
    )
    expected_silent_damage.append(
        {
            "stripe_no": 2,
            "block_no": config.parity_position,
            "role": "parity",
            "reason": "body_digest_mismatch",
        }
    )
    expected_rebuilt.append(
        {
            "stripe_no": 2,
            "block_no": config.parity_position,
            "role": "parity",
            "body_sha256": sha256_bytes(parity_body),
        }
    )

    # Stripe 3: two corrupted data blocks exceed the one-parity correction capacity.
    multi_positions = data_positions[:2]
    for index, position in enumerate(multi_positions):
        header, body = block_meta[(3, position)]
        offsets = (9 + index * 19, 41 + index * 17)
        damaged_body = _corrupt_body(body, offsets)
        _write_block(damaged, config, 3, position, header, damaged_body)
        record_injection(
            f"silent_multi_data_{index + 1}",
            "silent_body_corruption",
            3,
            position,
            "silent corruption; multiple data losses cannot be solved by one XOR parity equation",
            body_offsets=list(offsets),
        )
        expected_silent_damage.append(
            {
                "stripe_no": 3,
                "block_no": position,
                "role": "data",
                "reason": "body_digest_mismatch",
            }
        )

    # Stripe 4: a partial write left one data block uncommitted with its old body.
    position = data_positions[-1]
    old_seq = _old_sequence(4)
    old_body = make_data_body(config, 4, position, old_seq, seed)
    old_header = make_header(4, position, old_seq, False, old_body)
    _write_block(damaged, config, 4, position, old_header, old_body)
    record_injection(
        "partial_uncommitted_data",
        "partial_write",
        4,
        position,
        "one data block retains an earlier sequence and lacks the completion flag",
    )
    expected_incomplete.append(4)

    # Stripe 5: an interrupted write plus body corruption. The parity is also
    # uncommitted, so no repair is attempted.
    position = data_positions[1] if len(data_positions) > 1 else data_positions[0]
    target_header, target_body = block_meta[(5, position)]
    partial_body = _partial_body(target_body, 0.6)
    partial_header = _with_header(target_header, completed=False)
    _write_block(damaged, config, 5, position, partial_header, partial_body)
    parity_position = config.parity_position
    old_parity_seq = _old_sequence(5)
    old_parity_body = xor_bytes(
        [
            make_data_body(config, 5, data_position, old_parity_seq, seed)
            for data_position in data_positions
        ],
        config.body_length,
    )
    old_parity_header = make_header(5, parity_position, old_parity_seq, False, old_parity_body)
    _write_block(damaged, config, 5, parity_position, old_parity_header, old_parity_body)
    record_injection(
        "partial_with_corruption",
        "partial_write_and_silent_corruption",
        5,
        position,
        "interrupted data block has a torn body while parity remains uncommitted",
        body_offsets=[max(1, config.body_length // 2)],
    )
    expected_incomplete.append(5)
    expected_silent_damage.append(
        {
            "stripe_no": 5,
            "block_no": position,
            "role": "data",
            "reason": "body_digest_mismatch_in_incomplete_stripe",
        }
    )

    # Stripe 6: physically valid bytes but the block header points to the wrong block.
    position = data_positions[0]
    header, body = block_meta[(6, position)]
    broken_header = _with_header(header, block_no=(position + 1) % config.stripe_width)
    _write_block(damaged, config, 6, position, broken_header, body)
    record_injection(
        "layout_block_number_mismatch",
        "layout_inconsistency",
        6,
        position,
        "header block number disagrees with its physical position",
    )
    expected_layout_damage.append(
        {
            "stripe_no": 6,
            "block_no": position,
            "role": "data",
            "reason": "header_layout_mismatch",
        }
    )

    # Stripe 7: every data block remains at the previous generation.
    old_seq = _old_sequence(7)
    for position in data_positions:
        old_body = make_data_body(config, 7, position, old_seq, seed)
        old_header = make_header(7, position, old_seq, False, old_body)
        _write_block(damaged, config, 7, position, old_header, old_body)
    old_parity_body = xor_bytes(
        [
            make_data_body(config, 7, position, old_seq, seed)
            for position in data_positions
        ],
        config.body_length,
    )
    old_parity_header = make_header(7, parity_position, old_seq, False, old_parity_body)
    _write_block(damaged, config, 7, parity_position, old_parity_header, old_parity_body)
    record_injection(
        "write_interruption_all_data",
        "partial_write",
        7,
        data_positions[0],
        "all data blocks and parity remain at the previous write generation",
    )
    expected_incomplete.append(7)

    # Stripe 8: a second recoverable single-block corruption in a complete stripe.
    corrupt_single_data(8, data_positions[0], "silent_single_data_tail")

    # Stripe 9: another multi-data-loss stripe, proving no approximate repair.
    if len(data_positions) >= 3:
        multi_positions = (data_positions[0], data_positions[2])
    else:
        multi_positions = (data_positions[0], data_positions[1])
    for index, position in enumerate(multi_positions):
        header, body = block_meta[(9, position)]
        offsets = (23 + index, 89 + index)
        damaged_body = _corrupt_body(body, offsets)
        _write_block(damaged, config, 9, position, header, damaged_body)
        record_injection(
            f"silent_multi_second_{index + 1}",
            "silent_body_corruption",
            9,
            position,
            "second multi-loss stripe",
            body_offsets=list(offsets),
        )
        expected_silent_damage.append(
            {
                "stripe_no": 9,
                "block_no": position,
                "role": "data",
                "reason": "body_digest_mismatch",
            }
        )

    # Stripe 10: a data block and the parity block are both damaged.
    position = data_positions[0]
    header, body = block_meta[(10, position)]
    damaged_body = _corrupt_body(body, (13, 57))
    _write_block(damaged, config, 10, position, header, damaged_body)
    record_injection(
        "silent_data_plus_parity",
        "silent_body_corruption",
        10,
        position,
        "data loss plus parity loss; the parity equation itself is unusable",
        body_offsets=[13, 57],
    )
    expected_silent_damage.append(
        {
            "stripe_no": 10,
            "block_no": position,
            "role": "data",
            "reason": "body_digest_mismatch",
        }
    )
    parity_body = block_meta[(10, parity_position)][1]
    parity_header = block_meta[(10, parity_position)][0]
    damaged_parity = _corrupt_body(parity_body, (31, 101))
    _write_block(damaged, config, 10, parity_position, parity_header, damaged_parity)
    record_injection(
        "silent_data_plus_parity_check",
        "silent_body_corruption",
        10,
        parity_position,
        "silent parity corruption accompanying the data loss",
        body_offsets=[31, 101],
    )
    expected_silent_damage.append(
        {
            "stripe_no": 10,
            "block_no": parity_position,
            "role": "parity",
            "reason": "body_digest_mismatch",
        }
    )

    expected_incomplete = sorted(set(expected_incomplete))
    expected_silent_damage = sorted(
        expected_silent_damage,
        key=lambda item: (item["stripe_no"], item["block_no"]),
    )
    expected_layout_damage = sorted(
        expected_layout_damage,
        key=lambda item: (item["stripe_no"], item["block_no"]),
    )
    expected_rebuilt = sorted(
        expected_rebuilt,
        key=lambda item: (item["stripe_no"], item["block_no"]),
    )

    read_requests = _read_requests(config, bytes(healthy))
    manifest: dict[str, Any] = {
        "schema": SAMPLE_SCHEMA,
        "seed": seed,
        "files": {
            "healthy_volume": SAMPLE_FILES["healthy"],
            "damaged_volume": SAMPLE_FILES["damaged"],
            "config": SAMPLE_FILES["config"],
        },
        "config": config.to_dict(),
        "generation": {
            "write_sequence_base": BASE_WRITE_SEQUENCE,
            "write_sequence_step": 100,
            "parity_algorithm": "xor-all-data-blocks",
            "record_size": config.record_size,
        },
        "injections": injections,
        "write_sequence_view": write_sequence_view,
        "read_requests": read_requests,
        "expected_results": {
            "incomplete_write_stripes": expected_incomplete,
            "silent_damage_blocks": expected_silent_damage,
            "layout_invalid_blocks": expected_layout_damage,
            "rebuilt_blocks": expected_rebuilt,
            "unrecoverable_stripes": [3, 4, 5, 6, 7, 9, 10],
            "recoverable_stripes": [1, 2, 8],
        },
        "hashes": {
            "healthy_volume_sha256": sha256_bytes(bytes(healthy)),
            "damaged_volume_sha256": sha256_bytes(bytes(damaged)),
        },
        "file_sizes": {
            "healthy_volume": len(healthy),
            "damaged_volume": len(damaged),
        },
    }
    return BuiltSample(
        config=config,
        healthy_image=bytes(healthy),
        damaged_image=bytes(damaged),
        manifest=manifest,
    )


def generate_sample(seed: int, out_dir: Path, config: VolumeConfig) -> BuiltSample:
    built = build_standard_sample(seed, config)
    out_dir.mkdir(parents=True, exist_ok=True)
    write_bytes_atomic(out_dir / SAMPLE_FILES["healthy"], built.healthy_image)
    write_bytes_atomic(out_dir / SAMPLE_FILES["damaged"], built.damaged_image)
    write_bytes_atomic(out_dir / SAMPLE_FILES["config"], pretty_json_bytes(config.to_dict()))
    write_bytes_atomic(out_dir / SAMPLE_FILES["manifest"], pretty_json_bytes(built.manifest))
    return built


def load_manifest(path: Path) -> dict[str, Any]:
    import json

    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SampleError(f"cannot read manifest {path}: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("schema") != SAMPLE_SCHEMA:
        raise SampleError("unsupported sample manifest schema")
    return manifest


def default_config() -> VolumeConfig:
    return VolumeConfig(
        stripe_count=12,
        data_blocks=4,
        parity_position=4,
        body_length=1024,
    )

