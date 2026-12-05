from __future__ import annotations

from typing import Any

from .format import (
    HEADER_SIZE,
    MAGIC,
    BlockHeader,
    VolumeConfig,
    pretty_json_bytes,
    sha256_bytes,
    write_bytes_atomic,
)


def _header_errors(
    header: BlockHeader,
    expected_stripe: int,
    expected_position: int,
    config: VolumeConfig,
) -> list[str]:
    errors: list[str] = []
    if header.magic != MAGIC:
        errors.append("bad_magic")
    if header.stripe_no != expected_stripe:
        errors.append("stripe_number_mismatch")
    if header.block_no != expected_position:
        errors.append("block_number_mismatch")
    if header.body_length != config.body_length:
        errors.append("body_length_mismatch")
    if header.reserved != b"\x00" * 11:
        errors.append("reserved_bytes_nonzero")
    try:
        if len(bytes.fromhex(header.digest)) != 32:
            errors.append("digest_length_mismatch")
    except ValueError:
        errors.append("digest_not_hex")
    return errors


def analyze_volume(image: bytes, config: VolumeConfig) -> dict[str, Any]:
    """Parse every physical block and return deterministic block/stripe evidence."""
    config.validate()
    actual_size = len(image)
    blocks: list[dict[str, Any]] = []
    by_key: dict[tuple[int, int], dict[str, Any]] = {}

    for stripe_no in range(config.stripe_count):
        for position in range(config.stripe_width):
            physical_offset = config.physical_offset(stripe_no, position)
            header_start = physical_offset
            body_start = physical_offset + HEADER_SIZE
            header_end = body_start
            body_end = physical_offset + config.block_stride
            have_header = have_body = False
            header: BlockHeader | None = None
            layout_errors: list[str] = []
            if header_end <= actual_size:
                raw_header = image[header_start:header_end]
                try:
                    header = BlockHeader.unpack(raw_header)
                    have_header = True
                except ValueError:
                    layout_errors.append("short_or_invalid_header")
            else:
                layout_errors.append("missing_header")
            if have_header and body_end <= actual_size:
                have_body = True
            elif have_header:
                layout_errors.append("missing_body")
            else:
                layout_errors.append("missing_body")

            body = image[body_start:body_end] if have_body else b""
            header_valid = have_header and not _header_errors(
                header,
                stripe_no,
                position,
                config,
            )
            if header is not None:
                layout_errors.extend(_header_errors(header, stripe_no, position, config))
            computed_digest = sha256_bytes(body) if have_body else None
            digest_matches = bool(
                have_header
                and have_body
                and header is not None
                and computed_digest == header.digest
            )

            if header_valid and have_body and digest_matches and header is not None and header.completed:
                status = "healthy"
            elif header_valid and have_body and digest_matches and header is not None:
                status = "uncommitted"
            elif header_valid and have_body and header is not None:
                status = "silent_corruption"
            elif not have_header or not have_body:
                status = "missing"
            else:
                status = "layout_invalid"

            role = "parity" if position == config.parity_position else "data"
            block = {
                "stripe_no": stripe_no,
                "block_no": position,
                "role": role,
                "physical_offset": physical_offset,
                "block_stride": config.block_stride,
                "header_present": have_header,
                "body_present": have_body,
                "header_valid": header_valid,
                "layout_errors": sorted(set(layout_errors)),
                "header": header.to_dict() if header is not None else None,
                "write_seq": header.write_seq if header is not None else None,
                "completed": header.completed if header is not None else None,
                "registered_digest": header.digest if header is not None else None,
                "computed_body_digest": computed_digest,
                "digest_matches": digest_matches,
                "status": status,
                "silently_damaged": bool(
                    header_valid and have_body and have_header and not digest_matches
                ),
                "damaged": status in {"silent_corruption", "layout_invalid", "missing"},
                "usable": status == "healthy",
                "damage_in_incomplete_stripe": False,
            }
            blocks.append(block)
            by_key[(stripe_no, position)] = block

    stripes: list[dict[str, Any]] = []
    incomplete_stripes: list[int] = []
    for stripe_no in range(config.stripe_count):
        stripe_blocks = [
            by_key[(stripe_no, position)] for position in range(config.stripe_width)
        ]
        data_blocks = [block for block in stripe_blocks if block["role"] == "data"]
        parity_blocks = [block for block in stripe_blocks if block["role"] == "parity"]
        completion_count = sum(1 for block in data_blocks if block["completed"] is True)
        incomplete = completion_count != config.data_blocks
        if incomplete:
            incomplete_stripes.append(stripe_no)
            for block in stripe_blocks:
                if block["damaged"]:
                    block["damage_in_incomplete_stripe"] = True

        layout_consistent = all(block["header_valid"] and block["body_present"] for block in stripe_blocks)
        silent_blocks = [block for block in stripe_blocks if block["silently_damaged"]]
        abnormal_blocks = [block for block in stripe_blocks if block["damaged"]]
        healthy_data_blocks = [
            block for block in data_blocks if block["status"] == "healthy"
        ]
        healthy_parity_blocks = [
            block for block in parity_blocks if block["status"] == "healthy"
        ]
        uncommitted_blocks = [
            block
            for block in stripe_blocks
            if block["header_valid"] and block["completed"] is False
        ]

        target_blocks: list[dict[str, Any]] = []
        recovery_status = "not_needed"
        recovery_reason = "no_repair_required"
        damage_class = "healthy" if not incomplete and not abnormal_blocks else ""

        if not layout_consistent:
            damage_class = "layout_inconsistent"
            recovery_status = "unrecoverable"
            recovery_reason = "stripe_layout_not_self_consistent"
        elif not abnormal_blocks:
            damage_class = "write_incomplete" if incomplete else "healthy"
            recovery_status = "unrecoverable" if incomplete else "not_needed"
            recovery_reason = (
                "completion_flags_do_not_match_data_block_count"
                if incomplete
                else "no_repair_required"
            )
        elif len(abnormal_blocks) == 1:
            target = abnormal_blocks[0]
            target_blocks = [target]
            damage_class = "single_block"
            parity_usable = bool(healthy_parity_blocks)
            if target["role"] == "data":
                other_data_healthy = all(
                    block["status"] == "healthy"
                    for block in data_blocks
                    if block["block_no"] != target["block_no"]
                )
                can_repair = parity_usable and other_data_healthy
                if can_repair:
                    recovery_status = "repairable"
                    recovery_reason = "one_data_erasure_solved_by_xor_parity"
                else:
                    recovery_status = "unrecoverable"
                    if not parity_usable:
                        recovery_reason = "parity_block_not_usable"
                    else:
                        recovery_reason = "another_data_block_is_not_healthy"
            else:
                all_data_healthy = len(healthy_data_blocks) == config.data_blocks
                if all_data_healthy:
                    recovery_status = "repairable"
                    recovery_reason = "parity_reencoded_from_all_healthy_data_blocks"
                else:
                    recovery_status = "unrecoverable"
                    recovery_reason = "not_all_data_blocks_are_healthy"
        else:
            damage_class = "multi_block"
            target_blocks = abnormal_blocks
            corrupted_data_count = sum(1 for block in abnormal_blocks if block["role"] == "data")
            parity_damaged = any(block["role"] == "parity" for block in abnormal_blocks)
            if corrupted_data_count <= config.parity_count and healthy_parity_blocks and not parity_damaged:
                recovery_status = "repairable"
                recovery_reason = "joint_xor_solution_within_parity_capacity"
            else:
                recovery_status = "unrecoverable"
                if parity_damaged:
                    recovery_reason = "parity_block_is_unusable_for_joint_solution"
                else:
                    recovery_reason = "data_erasures_exceed_single_parity_capacity"

        if incomplete and damage_class == "healthy":
            damage_class = "write_incomplete"
            recovery_status = "unrecoverable"
            recovery_reason = "completion_flags_do_not_match_data_block_count"

        stripe = {
            "stripe_no": stripe_no,
            "write_status": "incomplete" if incomplete else "complete",
            "incomplete_write_candidate": incomplete,
            "data_completion_count": completion_count,
            "expected_data_completion_count": config.data_blocks,
            "layout_consistent": layout_consistent,
            "damage_class": damage_class,
            "recovery_status": recovery_status,
            "recovery_reason": recovery_reason,
            "healthy_data_block_count": len(healthy_data_blocks),
            "data_block_count": config.data_blocks,
            "parity_healthy": bool(healthy_parity_blocks),
            "silent_corruption_block_count": len(silent_blocks),
            "abnormal_block_count": len(abnormal_blocks),
            "uncommitted_block_positions": [block["block_no"] for block in uncommitted_blocks],
            "damaged_block_positions": [block["block_no"] for block in abnormal_blocks],
            "target_block_positions": [block["block_no"] for block in target_blocks],
        }
        stripes.append(stripe)

    sequence_view = sorted(
        (
            {
                "stripe_no": block["stripe_no"],
                "block_no": block["block_no"],
                "role": block["role"],
                "write_seq": block["write_seq"],
                "completed": block["completed"],
                "status": block["status"],
                "registered_digest": block["registered_digest"],
                "computed_body_digest": block["computed_body_digest"],
            }
            for block in blocks
        ),
        key=lambda item: (
            item["write_seq"] if item["write_seq"] is not None else -1,
            item["stripe_no"],
            item["block_no"],
        ),
    )

    summary = {
        "stripes": len(stripes),
        "blocks": len(blocks),
        "healthy_blocks": sum(1 for block in blocks if block["status"] == "healthy"),
        "silent_corruption_blocks": sum(1 for block in blocks if block["silently_damaged"]),
        "layout_invalid_blocks": sum(
            1 for block in blocks if block["status"] in {"layout_invalid", "missing"}
        ),
        "uncommitted_blocks": sum(1 for block in blocks if block["status"] == "uncommitted"),
        "incomplete_write_stripes": len(incomplete_stripes),
        "single_block_stripes": sum(
            1 for stripe in stripes if stripe["damage_class"] == "single_block"
        ),
        "multi_block_stripes": sum(
            1 for stripe in stripes if stripe["damage_class"] == "multi_block"
        ),
        "layout_inconsistent_stripes": sum(
            1 for stripe in stripes if stripe["damage_class"] == "layout_inconsistent"
        ),
        "repairable_stripes": sum(
            1 for stripe in stripes if stripe["recovery_status"] == "repairable"
        ),
        "unrecoverable_stripes": sum(
            1 for stripe in stripes if stripe["recovery_status"] == "unrecoverable"
        ),
    }
    return {
        "image_size": actual_size,
        "config_volume_size": config.volume_size,
        "size_matches_config": actual_size == config.volume_size,
        "blocks": blocks,
        "block_index": {
            f"{block['stripe_no']}:{block['block_no']}": block
            for block in blocks
        },
        "stripes": stripes,
        "incomplete_write_stripes": incomplete_stripes,
        "sequence_view": sequence_view,
        "summary": summary,
    }


def write_block_inventory_report(path: Any, analysis: dict[str, Any]) -> None:
    report = {
        "summary": analysis["summary"],
        "blocks_by_stripe": _blocks_by_stripe(analysis["blocks"]),
        "write_sequence_view": analysis["sequence_view"],
        "incomplete_write_stripes": analysis["incomplete_write_stripes"],
    }
    write_bytes_atomic(path, pretty_json_bytes(report))


def _blocks_by_stripe(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for block in blocks:
        if current is None or current["stripe_no"] != block["stripe_no"]:
            current = {"stripe_no": block["stripe_no"], "blocks": []}
            grouped.append(current)
        current["blocks"].append(
            {
                "block_no": block["block_no"],
                "role": block["role"],
                "physical_offset": block["physical_offset"],
                "write_seq": block["write_seq"],
                "completed": block["completed"],
                "registered_digest": block["registered_digest"],
                "computed_body_digest": block["computed_body_digest"],
                "digest_matches": block["digest_matches"],
                "status": block["status"],
                "silently_damaged": block["silently_damaged"],
                "damage_in_incomplete_stripe": block["damage_in_incomplete_stripe"],
                "layout_errors": block["layout_errors"],
            }
        )
    return grouped

