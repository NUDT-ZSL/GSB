from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import __version__
from .format import (
    VolumeConfig,
    canonical_json_bytes,
    pretty_json_bytes,
    sha256_bytes,
    write_bytes_atomic,
)


STATE_SCHEMA = "station-volume-state-v1"


def state_fingerprint(
    config: VolumeConfig,
    damaged_sha256: str,
    healthy_sha256: str,
    manifest_sha256: str,
    image_size: int,
) -> dict[str, Any]:
    return {
        "config_sha256": sha256_bytes(canonical_json_bytes(config.to_dict())),
        "damaged_volume_sha256": damaged_sha256,
        "healthy_volume_sha256": healthy_sha256,
        "manifest_sha256": manifest_sha256,
        "damaged_volume_size": image_size,
    }


def load_state(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(value, dict) or value.get("schema") != STATE_SCHEMA:
        return None
    return value


def state_match(existing: dict[str, Any] | None, fingerprint: dict[str, Any]) -> bool:
    if not existing:
        return False
    return existing.get("image") == fingerprint


def write_state(path: Path, state: dict[str, Any]) -> None:
    write_bytes_atomic(path, pretty_json_bytes(state))


def blank_verification(request_count: int = 0) -> dict[str, Any]:
    return {
        "request_count": request_count,
        "result_counts": {
            "matched": 0,
            "inconsistent": 0,
            "unexpected_degraded_failure": 0,
            "expected_degraded_failure": 0,
        },
        "source_counts": {
            "original": 0,
            "rebuilt": 0,
            "degraded_failure": 0,
        },
        "successful_content_mismatch_count": 0,
        "successful_key_mismatch_count": 0,
        "unexpected_degraded_failure_count": 0,
        "expected_degraded_failure_count": 0,
        "read_content_unchanged_for_all_served_records": False,
        "baseline_key_sequence": [],
        "redirected_key_sequence": [],
        "key_sequence_mismatches": [],
        "content_inconsistencies": [],
        "unexpected_failures": [],
        "expected_degraded_failures": [],
        "mapping_boundary_checks": [],
        "mapping_boundary_checks_ok": False,
        "request_checks": [],
    }


def build_state(
    config: VolumeConfig,
    fingerprint: dict[str, Any],
    analysis: dict[str, Any],
    attempts: list[dict[str, Any]],
    redirect_table: list[dict[str, Any]],
    verification: dict[str, Any],
    *,
    complete: bool,
    checked_stripe_numbers: list[int],
    pending_repair_stripe_numbers: list[int],
) -> dict[str, Any]:
    rebuilt = [item for item in attempts if item["status"] == "rebuilt"]
    failed = [item for item in attempts if item["status"] != "rebuilt"]
    requested_bytes = sum(int(item["length"]) for item in redirect_table)
    served_bytes = sum(int(item["served_bytes"]) for item in redirect_table)
    reconstruction_read_bytes = sum(
        int(item["reconstruction_read_bytes"]) for item in attempts
    )
    reconstruction_write_bytes = sum(
        int(item["reconstruction_write_bytes"]) for item in attempts
    )
    rebuilt_body_bytes = len(rebuilt) * config.body_length
    rebuilt_stripe_numbers = sorted({item["stripe_no"] for item in rebuilt})
    damaged_block_count = analysis["summary"]["silent_corruption_blocks"] + analysis[
        "summary"
    ]["layout_invalid_blocks"]
    physical_read_bytes = (
        analysis["image_size"] + reconstruction_read_bytes + served_bytes
    )
    read_amplification = (
        round(physical_read_bytes / requested_bytes, 6) if requested_bytes else 0.0
    )
    write_amplification = (
        round(reconstruction_write_bytes / rebuilt_body_bytes, 6)
        if rebuilt_body_bytes
        else 0.0
    )
    repair_to_full_volume_ratio = (
        round(reconstruction_write_bytes / config.volume_size, 6)
        if config.volume_size
        else 0.0
    )
    stats = {
        "damage_list_count": damaged_block_count,
        "silent_corruption_block_count": analysis["summary"][
            "silent_corruption_blocks"
        ],
        "layout_invalid_block_count": analysis["summary"]["layout_invalid_blocks"],
        "incomplete_write_stripe_count": analysis["summary"][
            "incomplete_write_stripes"
        ],
        "single_block_stripe_count": analysis["summary"]["single_block_stripes"],
        "multi_block_stripe_count": analysis["summary"]["multi_block_stripes"],
        "unrecoverable_stripe_count": analysis["summary"]["unrecoverable_stripes"],
        "rebuild_attempt_count": len(attempts),
        "successful_rebuild_count": len(rebuilt),
        "failed_rebuild_count": len(failed),
        "rebuilt_block_count": len(rebuilt),
        "unrecovered_damaged_block_count": max(
            0,
            damaged_block_count - len(rebuilt),
        ),
        "rebuilt_stripe_numbers": rebuilt_stripe_numbers,
        "read_request_count": len(verification["request_checks"]),
        "read_success_count": verification["result_counts"]["matched"]
        + verification["result_counts"]["inconsistent"],
        "read_original_count": verification["source_counts"]["original"],
        "read_rebuilt_count": verification["source_counts"]["rebuilt"],
        "read_degraded_failure_count": verification["source_counts"][
            "degraded_failure"
        ],
        "expected_degraded_failure_count": verification[
            "expected_degraded_failure_count"
        ],
        "successful_content_mismatch_count": verification[
            "successful_content_mismatch_count"
        ],
        "successful_key_mismatch_count": verification[
            "successful_key_mismatch_count"
        ],
        "mapping_boundary_checks_ok": verification["mapping_boundary_checks_ok"],
        "logical_requested_read_bytes": requested_bytes,
        "served_read_bytes": served_bytes,
        "volume_scan_bytes": analysis["image_size"],
        "reconstruction_read_bytes": reconstruction_read_bytes,
        "reconstruction_write_bytes": reconstruction_write_bytes,
        "physical_read_bytes": physical_read_bytes,
        "rebuilt_body_bytes": rebuilt_body_bytes,
        "read_amplification": read_amplification,
        "write_amplification": write_amplification,
        "full_volume_rewrite_bytes": config.volume_size,
        "local_repair_write_bytes": reconstruction_write_bytes,
        "repair_to_full_volume_write_ratio": repair_to_full_volume_ratio,
    }
    state: dict[str, Any] = {
        "schema": STATE_SCHEMA,
        "tool_version": __version__,
        "config": config.to_dict(),
        "image": fingerprint,
        "layout": {
            "stripe_width": config.stripe_width,
            "data_blocks": config.data_blocks,
            "parity_position": config.parity_position,
            "block_header_size": config.to_dict()["block_header_size"],
            "block_stride": config.block_stride,
            "volume_size": config.volume_size,
            "actual_image_size": analysis["image_size"],
            "size_matches_config": analysis["size_matches_config"],
        },
        "summary": analysis["summary"],
        "blocks": analysis["blocks"],
        "stripes": analysis["stripes"],
        "incomplete_write_stripes": analysis["incomplete_write_stripes"],
        "write_sequence_view": analysis["sequence_view"],
        "reconstruction_attempts": sorted(
            attempts,
            key=lambda item: (item["stripe_no"], item["block_no"]),
        ),
        "rebuilt_blocks": sorted(
            rebuilt,
            key=lambda item: (item["stripe_no"], item["block_no"]),
        ),
        "failed_rebuilds": sorted(
            failed,
            key=lambda item: (item["stripe_no"], item["block_no"]),
        ),
        "read_redirect_table": redirect_table,
        "read_verification": verification,
        "stats": stats,
        "progress": {
            "status": "complete" if complete else "in_progress",
            "checked_stripe_numbers": checked_stripe_numbers,
            "pending_repair_stripe_numbers": pending_repair_stripe_numbers,
            "repaired_stripe_numbers": rebuilt_stripe_numbers,
        },
    }
    return state

