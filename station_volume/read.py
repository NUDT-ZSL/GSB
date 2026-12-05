from __future__ import annotations

from typing import Any

from .format import (
    HEADER_SIZE,
    VolumeConfig,
    map_volume_offset,
    parse_record_key,
    sha256_bytes,
)


def _key(stripe_no: int, block_no: int) -> str:
    return f"{stripe_no}:{block_no}"


def _mapping_dict(mapping: Any) -> dict[str, int]:
    return {
        "stripe_no": mapping.stripe_no,
        "block_no": mapping.block_no,
        "in_block_offset": mapping.in_block_offset,
        "block_index": mapping.block_index,
    }


def _failure(
    request: dict[str, Any],
    reason: str,
    *,
    mapping: dict[str, int] | None = None,
    source: str = "degraded_failure",
) -> dict[str, Any]:
    return {
        "request_id": request["request_id"],
        "offset": request["offset"],
        "length": request["length"],
        "mapping": mapping,
        "source": source,
        "status": "degraded_failure",
        "failure_reason": reason,
        "redirect_path": f"degraded_failure:{reason}",
        "content_sha256": None,
        "record_key": None,
        "served_bytes": 0,
    }


def redirect_read(
    request: dict[str, Any],
    image: bytes,
    config: VolumeConfig,
    block_index: dict[str, dict[str, Any]],
    rebuilt_bodies: dict[str, bytes],
    rebuilt_entries: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    offset = int(request["offset"])
    length = int(request["length"])
    if length <= 0:
        return _failure(request, "non_positive_read_length")
    if offset < 0 or offset + length > len(image):
        return _failure(request, "read_outside_volume")
    if offset + length > config.volume_size:
        return _failure(request, "read_beyond_configured_volume")

    try:
        first = map_volume_offset(offset, config, len(image))
        last = map_volume_offset(offset + length - 1, config, len(image))
    except ValueError:
        return _failure(request, "offset_mapping_outside_volume")
    mapping = _mapping_dict(first)
    if (first.stripe_no, first.block_no, first.block_index) != (
        last.stripe_no,
        last.block_no,
        last.block_index,
    ):
        return _failure(request, "read_crosses_block_boundary", mapping=mapping)
    if first.in_block_offset < HEADER_SIZE:
        return _failure(request, "read_starts_in_block_header", mapping=mapping)
    if last.in_block_offset >= config.block_stride:
        return _failure(request, "read_extends_beyond_block_body", mapping=mapping)

    block = block_index[_key(first.stripe_no, first.block_no)]
    body_offset = first.in_block_offset - HEADER_SIZE
    body_end = body_offset + length
    if body_end > config.body_length:
        return _failure(request, "read_extends_beyond_block_body", mapping=mapping)
    key = _key(first.stripe_no, first.block_no)

    if block["status"] == "healthy":
        start = block["physical_offset"] + HEADER_SIZE + body_offset
        content = image[start : start + length]
        return {
            "request_id": request["request_id"],
            "offset": offset,
            "length": length,
            "mapping": mapping,
            "source": "original",
            "status": "ok",
            "failure_reason": None,
            "redirect_path": f"original:{start}:{length}",
            "content_sha256": sha256_bytes(content),
            "record_key": parse_record_key(content),
            "served_bytes": length,
        }

    if key in rebuilt_bodies:
        content = rebuilt_bodies[key][body_offset:body_end]
        if len(content) != length:
            return _failure(request, "rebuilt_body_short_read", mapping=mapping)
        entry = rebuilt_entries[key]
        path = entry.get("body_file")
        return {
            "request_id": request["request_id"],
            "offset": offset,
            "length": length,
            "mapping": mapping,
            "source": "rebuilt",
            "status": "ok",
            "failure_reason": None,
            "redirect_path": f"{path}@{body_offset}:{length}",
            "content_sha256": sha256_bytes(content),
            "record_key": parse_record_key(content),
            "served_bytes": length,
        }

    reason = (
        "block_silently_corrupted_and_not_rebuilt"
        if block["silently_damaged"]
        else f"block_not_healthy_{block['status']}_and_not_rebuilt"
    )
    return _failure(request, reason, mapping=mapping)


def _expected_mapping(request: dict[str, Any], config: VolumeConfig) -> tuple[int, int, int]:
    first = map_volume_offset(int(request["offset"]), config, config.volume_size)
    return first.stripe_no, first.block_no, first.in_block_offset


def _mapping_matches_hints(
    request: dict[str, Any],
    mapping: dict[str, int] | None,
) -> bool:
    if mapping is None:
        return False
    if "stripe_hint" in request and mapping["stripe_no"] != request["stripe_hint"]:
        return False
    if "block_hint" in request and mapping["block_no"] != request["block_hint"]:
        return False
    if "in_block_offset" in request and mapping["in_block_offset"] != request["in_block_offset"]:
        return False
    return True


def _compare_request(
    request: dict[str, Any],
    redirect: dict[str, Any],
    healthy_image: bytes,
    config: VolumeConfig,
    block_index: dict[str, dict[str, Any]],
    rebuilt_entries: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    offset = int(request["offset"])
    length = int(request["length"])
    expected = healthy_image[offset : offset + length]
    expected_key = request.get("expected_key") or parse_record_key(expected)
    expected_digest = sha256_bytes(expected)
    expected_mapping = _expected_mapping(request, config)
    mapping_ok = _mapping_matches_hints(request, redirect.get("mapping"))
    actual_key = redirect.get("record_key")
    content_matches: bool | None
    key_matches: bool | None
    attribution: str | None = None
    result: str

    if redirect["status"] == "ok":
        content_matches = redirect["content_sha256"] == expected_digest
        key_matches = actual_key == expected_key
        if not mapping_ok:
            attribution = "redirect_mapping_error"
        elif not content_matches or not key_matches:
            if redirect["source"] == "rebuilt":
                attribution = "rebuilt_content_error"
            elif redirect["source"] == "original":
                attribution = "damage_localization_error"
            else:
                attribution = "redirect_mapping_error"
        result = "matched" if content_matches and key_matches and mapping_ok else "inconsistent"
    else:
        content_matches = None
        key_matches = None
        key: str | None = None
        if redirect.get("mapping") is not None:
            key = _key(redirect["mapping"]["stripe_no"], redirect["mapping"]["block_no"])
        target_entry = rebuilt_entries.get(key) if key is not None else None
        target_is_rebuilt = bool(
            target_entry is not None and target_entry.get("status") == "rebuilt"
        )
        target_was_attempted = target_entry is not None
        block = block_index.get(key) if key is not None else None
        expected_failure = bool(
            block is not None
            and block["status"] != "healthy"
            and not target_is_rebuilt
            and not target_was_attempted
            and mapping_ok
        )
        if expected_failure:
            result = "expected_degraded_failure"
        else:
            result = "unexpected_degraded_failure"
            if not mapping_ok:
                attribution = "redirect_mapping_error"
            elif target_was_attempted:
                attribution = "rebuilt_content_error"
            else:
                attribution = "damage_localization_error"

    return {
        "request_id": request["request_id"],
        "offset": offset,
        "length": length,
        "expected_mapping": {
            "stripe_no": expected_mapping[0],
            "block_no": expected_mapping[1],
            "in_block_offset": expected_mapping[2],
        },
        "actual_mapping": redirect.get("mapping"),
        "mapping_matches": mapping_ok,
        "source": redirect["source"],
        "status": redirect["status"],
        "failure_reason": redirect.get("failure_reason"),
        "redirect_path": redirect["redirect_path"],
        "expected_key": expected_key,
        "actual_key": actual_key,
        "key_matches": key_matches,
        "expected_content_sha256": expected_digest,
        "actual_content_sha256": redirect.get("content_sha256"),
        "content_matches": content_matches,
        "result": result,
        "attribution": attribution,
    }


def mapping_boundary_checks(
    image_size: int,
    config: VolumeConfig,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def add(name: str, offset: int, expected: tuple[int, int, int] | None) -> None:
        check: dict[str, Any] = {
            "name": name,
            "offset": offset,
            "expected": (
                {
                    "stripe_no": expected[0],
                    "block_no": expected[1],
                    "in_block_offset": expected[2],
                }
                if expected is not None
                else "out_of_range"
            ),
            "actual": None,
            "ok": False,
        }
        if expected is None:
            try:
                map_volume_offset(offset, config, image_size)
            except ValueError:
                check["ok"] = True
                check["actual"] = "out_of_range"
            else:
                check["actual"] = "unexpectedly_in_range"
            checks.append(check)
            return
        try:
            mapping = map_volume_offset(offset, config, image_size)
        except ValueError as exc:
            check["actual"] = f"error:{exc}"
            checks.append(check)
            return
        actual = (
            mapping.stripe_no,
            mapping.block_no,
            mapping.in_block_offset,
        )
        check["actual"] = {
            "stripe_no": actual[0],
            "block_no": actual[1],
            "in_block_offset": actual[2],
        }
        check["ok"] = actual == expected
        checks.append(check)

    if config.stripe_count > 1:
        add(
            "first_byte_of_second_stripe",
            config.stripe_width * config.block_stride,
            (1, 0, 0),
        )
    if config.stripe_width > 1:
        add("first_byte_of_second_block", config.block_stride, (0, 1, 0))
    add("first_byte_of_volume", 0, (0, 0, 0))
    add("first_body_byte_of_first_block", HEADER_SIZE, (0, 0, HEADER_SIZE))
    add(
        "first_byte_of_final_stripe",
        (config.stripe_count - 1) * config.stripe_width * config.block_stride,
        (config.stripe_count - 1, 0, 0),
    )
    add(
        "last_byte_of_volume",
        config.volume_size - 1,
        (
            config.stripe_count - 1,
            config.stripe_width - 1,
            config.block_stride - 1,
        ),
    )
    add("exact_volume_end", config.volume_size, None)
    return checks


def build_redirect_table_and_verification(
    requests: list[dict[str, Any]],
    image: bytes,
    healthy_image: bytes,
    config: VolumeConfig,
    analysis: dict[str, Any],
    rebuilt_bodies: dict[str, bytes],
    rebuilt_entries: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    redirect_table: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    block_index = analysis["block_index"]
    for request in requests:
        redirect = redirect_read(
            request,
            image,
            config,
            block_index,
            rebuilt_bodies,
            rebuilt_entries,
        )
        redirect_table.append(redirect)
        checks.append(
            _compare_request(
                request,
                redirect,
                healthy_image,
                config,
                block_index,
                rebuilt_entries,
            )
        )

    ordered = sorted(checks, key=lambda item: (item["offset"], item["request_id"]))
    baseline_keys = [item["expected_key"] for item in ordered]
    redirected_keys = [
        item["actual_key"] if item["status"] == "ok" else None for item in ordered
    ]
    key_mismatches = [
        {
            "request_id": item["request_id"],
            "offset": item["offset"],
            "expected_key": item["expected_key"],
            "actual_key": item["actual_key"],
            "attribution": item.get("attribution") or "redirect_mapping_error",
        }
        for item in ordered
        if item["status"] == "ok" and not item["key_matches"]
    ]
    content_inconsistencies = [
        {
            "request_id": item["request_id"],
            "offset": item["offset"],
            "source": item["source"],
            "attribution": item.get("attribution") or "redirect_mapping_error",
            "expected_content_sha256": item["expected_content_sha256"],
            "actual_content_sha256": item["actual_content_sha256"],
        }
        for item in ordered
        if item["result"] == "inconsistent"
    ]
    unexpected_failures = [
        {
            "request_id": item["request_id"],
            "offset": item["offset"],
            "failure_reason": item["failure_reason"],
            "attribution": item.get("attribution") or "damage_localization_error",
        }
        for item in ordered
        if item["result"] == "unexpected_degraded_failure"
    ]
    expected_failures = [
        {
            "request_id": item["request_id"],
            "offset": item["offset"],
            "stripe_no": item["actual_mapping"]["stripe_no"],
            "block_no": item["actual_mapping"]["block_no"],
            "failure_reason": item["failure_reason"],
        }
        for item in ordered
        if item["result"] == "expected_degraded_failure"
    ]
    boundary_checks = mapping_boundary_checks(len(image), config)
    mapping_checks_ok = all(check["ok"] for check in boundary_checks)
    sources = {
        "original": sum(1 for item in ordered if item["source"] == "original"),
        "rebuilt": sum(1 for item in ordered if item["source"] == "rebuilt"),
        "degraded_failure": sum(
            1 for item in ordered if item["source"] == "degraded_failure"
        ),
    }
    verification = {
        "request_count": len(ordered),
        "result_counts": {
            "matched": sum(1 for item in ordered if item["result"] == "matched"),
            "inconsistent": len(content_inconsistencies),
            "unexpected_degraded_failure": len(unexpected_failures),
            "expected_degraded_failure": len(expected_failures),
        },
        "source_counts": sources,
        "successful_content_mismatch_count": len(content_inconsistencies),
        "successful_key_mismatch_count": len(key_mismatches),
        "unexpected_degraded_failure_count": len(unexpected_failures),
        "expected_degraded_failure_count": len(expected_failures),
        "read_content_unchanged_for_all_served_records": (
            not content_inconsistencies and not key_mismatches
        ),
        "baseline_key_sequence": baseline_keys,
        "redirected_key_sequence": redirected_keys,
        "key_sequence_mismatches": key_mismatches,
        "content_inconsistencies": content_inconsistencies,
        "unexpected_failures": unexpected_failures,
        "expected_degraded_failures": expected_failures,
        "mapping_boundary_checks": boundary_checks,
        "mapping_boundary_checks_ok": mapping_checks_ok,
        "request_checks": ordered,
    }
    return redirect_table, verification

