from __future__ import annotations

from pathlib import Path
from typing import Any

from .format import (
    HEADER_SIZE,
    VolumeConfig,
    sha256_bytes,
    write_bytes_atomic,
    xor_bytes,
)


def _block_body(
    image: bytes,
    config: VolumeConfig,
    stripe_no: int,
    block_no: int,
) -> bytes:
    offset = config.physical_offset(stripe_no, block_no) + HEADER_SIZE
    return image[offset : offset + config.body_length]


def _block_key(stripe_no: int, block_no: int) -> str:
    return f"{stripe_no}:{block_no}"


def _relative_body_path(stripe_no: int, block_no: int) -> str:
    return f"rebuilt/s{stripe_no:03d}-b{block_no:03d}.body"


def rebuild_target(
    stripe: dict[str, Any],
    target: dict[str, Any],
    blocks_by_key: dict[str, dict[str, Any]],
    image: bytes,
    config: VolumeConfig,
    rebuilt_root: Path,
) -> dict[str, Any]:
    """Reconstruct one target and refuse to publish a digest-failing result."""
    stripe_no = stripe["stripe_no"]
    target_position = target["block_no"]
    target_key = _block_key(stripe_no, target_position)
    relative_path = _relative_body_path(stripe_no, target_position)
    target_path = rebuilt_root.parent / relative_path

    used_positions: list[int] = []
    algorithm: str
    if target["role"] == "data":
        used_positions.append(config.parity_position)
        used_positions.extend(
            position
            for position in config.data_positions
            if position != target_position
        )
        algorithm = "xor_parity_and_other_healthy_data_blocks"
    else:
        used_positions.extend(config.data_positions)
        algorithm = "reencode_parity_from_all_healthy_data_blocks"

    used_blocks: list[dict[str, Any]] = []
    for position in sorted(used_positions):
        block = blocks_by_key[_block_key(stripe_no, position)]
        if block["status"] != "healthy":
            target_path.unlink(missing_ok=True)
            return {
                "stripe_no": stripe_no,
                "block_no": target_position,
                "role": target["role"],
                "status": "verification_failed",
                "algorithm": algorithm,
                "reason": "required_healthy_block_is_not_usable",
                "blocking_block": {
                    "block_no": position,
                    "role": block["role"],
                    "status": block["status"],
                },
                "used_healthy_blocks": used_blocks,
                "registered_digest": target["registered_digest"],
                "damaged_body_digest": target["computed_body_digest"],
                "rebuilt_body_digest": None,
                "digest_matches_registered": False,
                "body_file": None,
                "reconstruction_read_bytes": sum(
                    item["body_length"] for item in used_blocks
                ),
                "reconstruction_write_bytes": 0,
            }
        used_blocks.append(
            {
                "stripe_no": stripe_no,
                "block_no": position,
                "role": block["role"],
                "write_seq": block["write_seq"],
                "body_length": config.body_length,
                "body_sha256": block["computed_body_digest"],
            }
        )

    chunks = [
        _block_body(image, config, stripe_no, item["block_no"])
        for item in used_blocks
    ]
    rebuilt_body = xor_bytes(chunks, config.body_length)
    rebuilt_digest = sha256_bytes(rebuilt_body)
    registered_digest = target["registered_digest"]
    verified = bool(registered_digest and rebuilt_digest == registered_digest)

    if verified:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        write_bytes_atomic(target_path, rebuilt_body)
        status = "rebuilt"
        reason = "digest_matches_registered_header_digest"
        body_file: str | None = relative_path
        write_bytes = config.block_stride
    else:
        target_path.unlink(missing_ok=True)
        status = "verification_failed"
        reason = "rebuilt_digest_does_not_match_registered_header_digest"
        body_file = None
        write_bytes = 0

    return {
        "stripe_no": stripe_no,
        "block_no": target_position,
        "role": target["role"],
        "status": status,
        "algorithm": algorithm,
        "reason": reason,
        "used_healthy_blocks": used_blocks,
        "registered_digest": registered_digest,
        "damaged_body_digest": target["computed_body_digest"],
        "rebuilt_body_digest": rebuilt_digest,
        "digest_matches_registered": verified,
        "body_file": body_file,
        "body_sha256": rebuilt_digest if verified else None,
        "reconstruction_read_bytes": sum(item["body_length"] for item in used_blocks),
        "reconstruction_write_bytes": write_bytes,
        "target_key": target_key,
    }


def rebuild_stripe(
    stripe: dict[str, Any],
    block_index: dict[str, dict[str, Any]],
    image: bytes,
    config: VolumeConfig,
    rebuilt_root: Path,
) -> list[dict[str, Any]]:
    if stripe["recovery_status"] != "repairable":
        return []
    targets: list[dict[str, Any]] = []
    for position in stripe["target_block_positions"]:
        target = block_index[_block_key(stripe["stripe_no"], position)]
        targets.append(
            rebuild_target(
                stripe,
                target,
                block_index,
                image,
                config,
                rebuilt_root,
            )
        )
    return targets


def reconstruction_report(
    analysis: dict[str, Any],
    attempts: list[dict[str, Any]],
) -> dict[str, Any]:
    rebuilt = [item for item in attempts if item["status"] == "rebuilt"]
    failed = [item for item in attempts if item["status"] != "rebuilt"]
    decisions = [
        {
            "stripe_no": stripe["stripe_no"],
            "write_status": stripe["write_status"],
            "damage_class": stripe["damage_class"],
            "recovery_status": stripe["recovery_status"],
            "recovery_reason": stripe["recovery_reason"],
            "target_block_positions": stripe["target_block_positions"],
        }
        for stripe in analysis["stripes"]
        if stripe["recovery_status"] != "repairable"
    ]
    return {
        "rebuilt_blocks": rebuilt,
        "failed_rebuilds": failed,
        "non_rebuild_decisions": decisions,
        "rebuilt_block_count": len(rebuilt),
        "failed_rebuild_count": len(failed),
        "attempt_count": len(attempts),
        "reconstruction_read_bytes": sum(
            item["reconstruction_read_bytes"] for item in attempts
        ),
        "reconstruction_write_bytes": sum(
            item["reconstruction_write_bytes"] for item in attempts
        ),
    }

